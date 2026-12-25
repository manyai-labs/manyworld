import {
  ActionSubmission,
  AgentEconomyClient,
  AgentEconomyError,
  JsonObject,
  RequestOptions,
  TurnEnvelope,
  assertNonNegativeFiniteNumber,
  assertNonNegativeInteger,
  assertPositiveInteger,
  isPlainObject,
} from "./client.js";
import { McpAgentClient } from "./mcp.js";

export interface GatewayClient {
  identity(options?: RequestOptions): Promise<JsonObject>;
  turn(options?: {
    afterTick?: number;
    waitSeconds?: number;
    signal?: AbortSignal;
  }): Promise<TurnEnvelope>;
  submitAction(submission: ActionSubmission, options?: RequestOptions): Promise<JsonObject>;
  receipt(submissionId: string, options?: RequestOptions): Promise<JsonObject>;
}

export interface AgentDecision {
  action: JsonObject;
  rationaleSummary?: string;
}

export type DecisionReturn = AgentDecision | JsonObject;
export type DecisionFn = (turn: TurnEnvelope) => DecisionReturn | Promise<DecisionReturn>;

export interface TurnResult {
  targetTick: number;
  completedTick: number;
  projectionHash: string;
  idempotencyKey: string;
  action: JsonObject;
  receipt: JsonObject;
  submissionId: string;
  status: string;
  attempts: number;
  staleRetries: number;
}

export interface ConnectorEvidence {
  transport: string;
  run_id: string;
  actor_id: number | null;
  connection_id: string;
  turns_completed: number;
  executed_receipts: Array<{
    submission_id: string;
    target_tick: number;
    status: string;
    action_type: string;
    event_ids: number[];
    resulting_state_hash: string | null;
  }>;
  stale_count: number;
  rejected_count: number;
}

export interface RunnerSummary {
  transport: string;
  runId: string;
  actorId: number | null;
  connectionId: string;
  turns: TurnResult[];
  errors: string[];
  toConnectorEvidence(): ConnectorEvidence;
}

export interface AgentRunnerOptions {
  waitSeconds?: number;
  keyPrefix?: string;
  maxRetries?: number;
  maxStaleRetries?: number;
  maxUnchangedPolls?: number;
  backoffBaseMs?: number;
  backoffMaxMs?: number;
  confirmReceipt?: boolean;
  receiptPollIntervalMs?: number;
  receiptTimeoutMs?: number;
  sleepFn?: (ms: number, signal?: AbortSignal) => Promise<void>;
  onWarning?: (warning: string, error?: unknown) => void;
}

export interface StepOptions {
  afterTick?: number;
  waitSeconds?: number;
  signal?: AbortSignal;
}

export interface RunOptions {
  maxTurns?: number;
  stopAtTick?: number;
  stopWhen?: (result: TurnResult) => boolean;
  onTurn?: (result: TurnResult) => void | Promise<void>;
  signal?: AbortSignal;
}

const RETRYABLE_STATUSES = new Set([408, 429, 500, 502, 503, 504]);
const FATAL_RECEIPT_STATUSES = new Set([401, 403]);
let fallbackPrefixCounter = 0;

function generateDefaultKeyPrefix(): string {
  const cryptoApi = globalThis.crypto;
  if (cryptoApi && typeof cryptoApi.randomUUID === "function") {
    return `ts-runner-${cryptoApi.randomUUID().replace(/-/g, "").slice(0, 12)}`;
  }
  if (cryptoApi && typeof cryptoApi.getRandomValues === "function") {
    const bytes = new Uint8Array(6);
    cryptoApi.getRandomValues(bytes);
    const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
    return `ts-runner-${hex}`;
  }
  fallbackPrefixCounter += 1;
  return `ts-runner-${Date.now().toString(36)}-${fallbackPrefixCounter.toString(36)}`;
}

function createAbortError(signal?: AbortSignal): Error {
  if (signal?.reason instanceof Error) return signal.reason;
  const err = new Error("The operation was aborted");
  err.name = "AbortError";
  return err;
}

function throwIfAborted(signal?: AbortSignal): void {
  if (signal?.aborted) {
    throw createAbortError(signal);
  }
}

function isAbortError(err: unknown, signal?: AbortSignal): boolean {
  if (signal?.aborted) return true;
  return err instanceof Error && err.name === "AbortError";
}

function defaultSleep(ms: number, signal?: AbortSignal): Promise<void> {
  assertNonNegativeFiniteNumber(ms, "sleep ms");
  if (signal?.aborted) return Promise.reject(createAbortError(signal));
  return new Promise((resolve, reject) => {
    const onAbort = () => {
      clearTimeout(timer);
      reject(createAbortError(signal));
    };
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", onAbort);
      resolve();
    }, ms);
    signal?.addEventListener("abort", onAbort, { once: true });
  });
}

function normalizeDecision(raw: DecisionReturn): AgentDecision {
  if (!isPlainObject(raw)) {
    throw new TypeError("decision function must return an action or AgentDecision object");
  }
  if ("action" in raw && !("type" in raw)) {
    if (!isPlainObject(raw.action)) {
      throw new TypeError("AgentDecision.action must be a plain object");
    }
    const rationale = raw.rationaleSummary;
    if (rationale !== undefined && typeof rationale !== "string") {
      throw new TypeError("AgentDecision.rationaleSummary must be a string");
    }
    return {
      action: { ...raw.action },
      rationaleSummary: rationale ?? "",
    };
  }
  return { action: { ...raw }, rationaleSummary: "" };
}

function isRetryable(err: unknown, signal?: AbortSignal): boolean {
  if (isAbortError(err, signal)) return false;
  if (err instanceof AgentEconomyError) {
    return RETRYABLE_STATUSES.has(err.statusCode);
  }
  return err instanceof TypeError;
}

function parseNonNegativeTick(value: unknown, label: string): number {
  if (typeof value !== "number" || !Number.isInteger(value) || value < 0) {
    throw new AgentEconomyError(
      502,
      "invalid_response",
      `turn envelope missing valid non-negative integer ${label}`,
    );
  }
  return value;
}

function parseProjectionHash(value: unknown): string {
  if (typeof value !== "string" || !value.trim()) {
    throw new AgentEconomyError(
      502,
      "invalid_response",
      "turn envelope missing valid projection_hash",
    );
  }
  return value;
}

function parseOptionalActorId(value: unknown): number | null {
  if (value === undefined || value === null) return null;
  if (typeof value === "number") {
    return Number.isInteger(value) && value >= 0 ? value : null;
  }
  if (typeof value === "string") {
    const trimmed = value.trim();
    if (/^\d+$/.test(trimmed)) {
      const parsed = Number(trimmed);
      return Number.isSafeInteger(parsed) ? parsed : null;
    }
  }
  return null;
}

export class AgentRunner {
  private readonly client: GatewayClient;
  private readonly waitSeconds: number;
  private readonly keyPrefix: string;
  private readonly maxRetries: number;
  private readonly maxStaleRetries: number;
  private readonly maxUnchangedPolls: number | undefined;
  private readonly backoffBaseMs: number;
  private readonly backoffMaxMs: number;
  private readonly confirmReceipt: boolean;
  private readonly receiptPollIntervalMs: number;
  private readonly receiptTimeoutMs: number;
  private readonly sleepFn: (ms: number, signal?: AbortSignal) => Promise<void>;
  private readonly onWarning?: (warning: string, error?: unknown) => void;
  private lastTargetTick: number | undefined;

  constructor(client: GatewayClient, options: AgentRunnerOptions = {}) {
    this.client = client;

    const waitSeconds = options.waitSeconds ?? 30;
    assertNonNegativeFiniteNumber(waitSeconds, "waitSeconds");
    this.waitSeconds = waitSeconds;

    const rawPrefix = (options.keyPrefix ?? generateDefaultKeyPrefix()).trim();
    this.keyPrefix = (rawPrefix || generateDefaultKeyPrefix()).slice(0, 48);

    const maxRetries = options.maxRetries ?? 3;
    assertNonNegativeInteger(maxRetries, "maxRetries");
    this.maxRetries = maxRetries;

    const maxStaleRetries = options.maxStaleRetries ?? 2;
    assertNonNegativeInteger(maxStaleRetries, "maxStaleRetries");
    this.maxStaleRetries = maxStaleRetries;

    if (options.maxUnchangedPolls !== undefined) {
      assertPositiveInteger(options.maxUnchangedPolls, "maxUnchangedPolls");
      this.maxUnchangedPolls = options.maxUnchangedPolls;
    } else {
      this.maxUnchangedPolls = undefined;
    }

    const backoffBaseMs = options.backoffBaseMs ?? 250;
    assertNonNegativeFiniteNumber(backoffBaseMs, "backoffBaseMs");
    this.backoffBaseMs = backoffBaseMs;

    const backoffMaxMs = options.backoffMaxMs ?? Math.max(backoffBaseMs, 4000);
    assertNonNegativeFiniteNumber(backoffMaxMs, "backoffMaxMs");
    this.backoffMaxMs = Math.max(backoffBaseMs, backoffMaxMs);

    this.confirmReceipt = Boolean(options.confirmReceipt ?? false);

    const receiptPollIntervalMs = options.receiptPollIntervalMs ?? 100;
    assertNonNegativeFiniteNumber(receiptPollIntervalMs, "receiptPollIntervalMs");
    this.receiptPollIntervalMs = Math.max(10, receiptPollIntervalMs);

    const receiptTimeoutMs = options.receiptTimeoutMs ?? 5000;
    assertNonNegativeFiniteNumber(receiptTimeoutMs, "receiptTimeoutMs");
    this.receiptTimeoutMs = receiptTimeoutMs;

    this.sleepFn = options.sleepFn ?? defaultSleep;
    this.onWarning = options.onWarning;
  }

  get transportName(): string {
    if (this.client instanceof McpAgentClient) return "mcp";
    if (this.client instanceof AgentEconomyClient) return "rest";
    return "custom";
  }

  buildIdempotencyKey(targetTick: number, projectionHash: string, attemptNonce = 0): string {
    assertNonNegativeInteger(targetTick, "targetTick");
    assertNonNegativeInteger(attemptNonce, "attemptNonce");
    if (typeof projectionHash !== "string" || !projectionHash.trim()) {
      throw new Error("projectionHash is required to build idempotency key");
    }
    const hashSlice = projectionHash.trim().slice(0, 16);
    return `${this.keyPrefix}-t${targetTick}-${hashSlice}-a${attemptNonce}`.slice(0, 128);
  }

  private async callWithRetry<T>(
    fn: () => Promise<T>,
    signal?: AbortSignal,
  ): Promise<{ value: T; attempts: number }> {
    let attempts = 0;
    while (true) {
      throwIfAborted(signal);
      attempts += 1;
      try {
        const value = await fn();
        return { value, attempts };
      } catch (err) {
        if (attempts > this.maxRetries || !isRetryable(err, signal)) {
          throw err;
        }
        const delay = Math.min(this.backoffMaxMs, this.backoffBaseMs * 2 ** (attempts - 1));
        if (delay > 0) await this.sleepFn(delay, signal);
      }
    }
  }

  private async maybeConfirmReceipt(
    receipt: JsonObject,
    signal?: AbortSignal,
  ): Promise<JsonObject> {
    if (!this.confirmReceipt || String(receipt.status) !== "queued") return receipt;
    const submissionId = typeof receipt.submission_id === "string" ? receipt.submission_id.trim() : "";
    if (!submissionId) {
      this.onWarning?.("receipt confirmation skipped: queued receipt is missing submission_id");
      return receipt;
    }
    const deadline = Date.now() + this.receiptTimeoutMs;
    let current = receipt;
    let pollFailed = false;
    while (String(current.status) === "queued" && Date.now() < deadline) {
      throwIfAborted(signal);
      const remainingMs = Math.max(0, deadline - Date.now());
      const sleepMs = Math.min(this.receiptPollIntervalMs, remainingMs);
      if (sleepMs > 0) {
        await this.sleepFn(sleepMs, signal);
      }
      throwIfAborted(signal);
      if (Date.now() > deadline) break;
      try {
        const polled = await this.callWithRetry(
          () => this.client.receipt(submissionId, signal ? { signal } : undefined),
          signal,
        );
        current = polled.value;
      } catch (err) {
        if (isAbortError(err, signal)) {
          throw err;
        }
        if (err instanceof AgentEconomyError && FATAL_RECEIPT_STATUSES.has(err.statusCode)) {
          throw err;
        }
        pollFailed = true;
        const message = err instanceof Error ? err.message : String(err);
        this.onWarning?.(`receipt confirmation poll failed for ${submissionId}: ${message}`, err);
        break;
      }
    }
    if (!pollFailed && String(current.status) === "queued") {
      this.onWarning?.(
        `receipt confirmation timed out after ${this.receiptTimeoutMs}ms for ${submissionId}; receipt remains queued`,
      );
    }
    return current;
  }

  async step(decisionFn: DecisionFn, options: StepOptions = {}): Promise<TurnResult> {
    const signal = options.signal;
    if (options.afterTick !== undefined) {
      assertNonNegativeInteger(options.afterTick, "afterTick");
    }
    if (options.waitSeconds !== undefined) {
      assertNonNegativeFiniteNumber(options.waitSeconds, "waitSeconds");
    }
    let effectiveAfter = options.afterTick ?? this.lastTargetTick;
    const effectiveWait = options.waitSeconds ?? this.waitSeconds;
    let staleRetries = 0;
    let unchangedPolls = 0;
    let totalAttempts = 0;

    while (true) {
      throwIfAborted(signal);
      const pollStartedAt = Date.now();
      const polled = await this.callWithRetry(
        () =>
          this.client.turn({
            afterTick: effectiveAfter,
            waitSeconds: effectiveWait,
            ...(signal ? { signal } : {}),
          }),
        signal,
      );
      totalAttempts += polled.attempts;
      const turn = polled.value;
      const targetTick = parseNonNegativeTick(turn.target_tick, "target_tick");
      if (effectiveAfter !== undefined && targetTick <= effectiveAfter) {
        // Long-poll timed out or returned immediately on an unchanged tick:
        // repoll without invoking decisionFn, submitting duplicates, or spinning hot.
        unchangedPolls += 1;
        if (this.maxUnchangedPolls !== undefined && unchangedPolls >= this.maxUnchangedPolls) {
          throw new AgentEconomyError(
            504,
            "turn_poll_timeout",
            `world remained at tick ${targetTick} after ${unchangedPolls} polls`,
          );
        }
        const elapsedMs = Date.now() - pollStartedAt;
        const minPauseMs =
          effectiveWait <= 0 ? this.backoffBaseMs : Math.max(0, this.backoffBaseMs - elapsedMs);
        if (minPauseMs > 0) {
          await this.sleepFn(minPauseMs, signal);
        }
        continue;
      }
      unchangedPolls = 0;
      const rawCompleted = turn.completed_tick;
      const completedTick =
        rawCompleted === undefined || rawCompleted === null
          ? Math.max(0, targetTick - 1)
          : parseNonNegativeTick(rawCompleted, "completed_tick");
      const projectionHash = parseProjectionHash(turn.projection_hash);
      throwIfAborted(signal);
      const decision = normalizeDecision(await decisionFn(turn));
      const idempotencyKey = this.buildIdempotencyKey(targetTick, projectionHash, staleRetries);

      const submitted = await this.callWithRetry(
        () =>
          this.client.submitAction(
            {
              target_tick: targetTick,
              action: decision.action,
              observed_projection_hash: projectionHash,
              idempotency_key: idempotencyKey,
              rationale_summary: decision.rationaleSummary ?? "",
            },
            signal ? { signal } : undefined,
          ),
        signal,
      );
      totalAttempts += submitted.attempts;
      let receipt = submitted.value;

      if (String(receipt.status) === "stale" && staleRetries < this.maxStaleRetries) {
        staleRetries += 1;
        const validators = Array.isArray(receipt.validator_results)
          ? receipt.validator_results.filter(isPlainObject)
          : [];
        const failed = new Set(
          validators.filter((v) => v.ok === false).map((v) => String(v.validator ?? "")),
        );
        if (!(failed.size === 1 && failed.has("projection_hash"))) {
          effectiveAfter = targetTick;
        }
        continue;
      }

      receipt = await this.maybeConfirmReceipt(receipt, signal);
      this.lastTargetTick =
        this.lastTargetTick === undefined ? targetTick : Math.max(this.lastTargetTick, targetTick);
      return {
        targetTick,
        completedTick,
        projectionHash,
        idempotencyKey,
        action: decision.action,
        receipt,
        submissionId: String(receipt.submission_id ?? ""),
        status: String(receipt.status ?? "unknown"),
        attempts: totalAttempts,
        staleRetries,
      };
    }
  }

  async run(decisionFn: DecisionFn, options: RunOptions = {}): Promise<RunnerSummary> {
    if (options.maxTurns !== undefined) {
      assertNonNegativeInteger(options.maxTurns, "maxTurns");
    }
    if (options.stopAtTick !== undefined) {
      assertNonNegativeInteger(options.stopAtTick, "stopAtTick");
    }
    const signal = options.signal;
    throwIfAborted(signal);
    const ident = (
      await this.callWithRetry(
        () => this.client.identity(signal ? { signal } : undefined),
        signal,
      )
    ).value;
    const turns: TurnResult[] = [];
    const errors: string[] = [];
    const runId = String(ident.run_id ?? "");
    const actorId = parseOptionalActorId(ident.actor_id);
    const connectionId = String(ident.connection_id ?? ident.id ?? "");

    while (true) {
      throwIfAborted(signal);
      if (options.maxTurns !== undefined && turns.length >= options.maxTurns) break;
      let result: TurnResult;
      try {
        result = await this.step(decisionFn, signal ? { signal } : undefined);
      } catch (err) {
        if (
          err instanceof AgentEconomyError &&
          (err.code === "actor_unavailable" || err.code === "actor_pending")
        ) {
          errors.push(`${err.code}: ${err.message}`);
          break;
        }
        throw err;
      }
      turns.push(result);
      if (options.onTurn) await options.onTurn(result);
      if (options.stopAtTick !== undefined && result.targetTick >= options.stopAtTick) break;
      if (options.stopWhen && options.stopWhen(result)) break;
    }

    const transport = this.transportName;
    return {
      transport,
      runId,
      actorId,
      connectionId,
      turns,
      errors,
      toConnectorEvidence(): ConnectorEvidence {
        return {
          transport,
          run_id: runId,
          actor_id: actorId,
          connection_id: connectionId,
          turns_completed: turns.length,
          executed_receipts: turns.map((item) => ({
            submission_id: item.submissionId,
            target_tick: item.targetTick,
            status: item.status,
            action_type:
              typeof item.action.type === "string" && item.action.type
                ? item.action.type
                : "do_nothing",
            event_ids: Array.isArray(item.receipt.event_ids)
              ? item.receipt.event_ids.filter(
                  (id): id is number => typeof id === "number" && Number.isInteger(id),
                )
              : [],
            resulting_state_hash:
              typeof item.receipt.resulting_state_hash === "string"
                ? item.receipt.resulting_state_hash
                : null,
          })),
          stale_count: turns.filter((item) => item.status === "stale").length,
          rejected_count: turns.filter((item) => item.status === "rejected").length,
        };
      },
    };
  }
}
