import {
  ActionSubmission,
  AgentEconomyError,
  JsonObject,
  RequestOptions,
  TurnEnvelope,
  assertNonNegativeFiniteNumber,
  assertNonNegativeInteger,
  assertPositiveInteger,
  bindFetcher,
  extractErrorFields,
  isPlainObject,
  normalizeHttpUrl,
  parseErrorStatusCode,
  parseJsonResponse,
  validateActionSubmission,
} from "./client.js";

export const DEFAULT_MCP_PROTOCOL_VERSION = "2025-11-25";

export interface McpClientOptions {
  protocolVersion?: string;
  clientName?: string;
  clientVersion?: string;
  fetcher?: typeof fetch;
}

interface JsonRpcErrorObject {
  code?: number | string;
  message?: string;
  data?: JsonObject;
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

function raceWithSignal<T>(promise: Promise<T>, signal?: AbortSignal): Promise<T> {
  if (!signal) return promise;
  if (signal.aborted) {
    return Promise.reject(createAbortError(signal));
  }
  return new Promise<T>((resolve, reject) => {
    const onAbort = () => reject(createAbortError(signal));
    signal.addEventListener("abort", onAbort, { once: true });
    promise.then(
      (value) => {
        signal.removeEventListener("abort", onAbort);
        resolve(value);
      },
      (error: unknown) => {
        signal.removeEventListener("abort", onAbort);
        reject(error);
      },
    );
  });
}

export class McpAgentClient {
  private readonly endpointUrl: string;
  private readonly token: string;
  private readonly fetcher: typeof fetch;
  private readonly protocolVersion: string;
  private readonly clientName: string;
  private readonly clientVersion: string;
  private sessionId: string | null = null;
  private requestId = 0;
  private initialized = false;
  private initPromise: Promise<JsonObject> | null = null;
  private initInFlight = false;

  constructor(mcpUrl: string, token: string, options: McpClientOptions = {}) {
    if (typeof token !== "string" || !token.trim()) throw new Error("token is required");
    this.fetcher = bindFetcher(options.fetcher);
    const cleaned = normalizeHttpUrl(mcpUrl, "mcpUrl");
    this.endpointUrl = cleaned.endsWith("/mcp") ? cleaned : `${cleaned}/mcp`;
    this.token = token;
    this.protocolVersion = options.protocolVersion ?? DEFAULT_MCP_PROTOCOL_VERSION;
    this.clientName = options.clientName ?? "manyworld-ts-mcp";
    this.clientVersion = options.clientVersion ?? "0.5.0";
  }

  getSessionId(): string | null {
    return this.sessionId;
  }

  private async rpc(
    method: string,
    params: JsonObject = {},
    options: RequestOptions = {},
  ): Promise<JsonObject> {
    throwIfAborted(options.signal);
    const expectedId = ++this.requestId;
    const headers = new Headers({
      Authorization: `Bearer ${this.token}`,
      Accept: "application/json",
      "Content-Type": "application/json",
    });
    if (this.sessionId) {
      headers.set("Mcp-Session-Id", this.sessionId);
    }
    const response = await this.fetcher(this.endpointUrl, {
      method: "POST",
      headers,
      signal: options.signal,
      body: JSON.stringify({
        jsonrpc: "2.0",
        id: expectedId,
        method,
        params,
      }),
    });

    const { body, rawText } = await parseJsonResponse(response, `MCP ${method}`);
    if (!response.ok) {
      const { code, message } = extractErrorFields(body, rawText, response.statusText);
      throw new AgentEconomyError(response.status, code, message);
    }
    if (body.jsonrpc !== undefined && body.jsonrpc !== "2.0") {
      throw new AgentEconomyError(
        502,
        "invalid_response",
        `MCP ${method} returned unexpected jsonrpc version ${String(body.jsonrpc)}`,
      );
    }
    if (body.error !== undefined && body.error !== null) {
      const errObj: JsonRpcErrorObject = isPlainObject(body.error)
        ? (body.error as JsonRpcErrorObject)
        : {};
      const data = isPlainObject(errObj.data) ? errObj.data : {};
      const statusCode = parseErrorStatusCode(data.status, 400);
      const code =
        typeof data.code === "string" && data.code.trim()
          ? data.code.trim()
          : errObj.code !== undefined && errObj.code !== null
            ? String(errObj.code)
            : "mcp_error";
      const message =
        typeof errObj.message === "string" && errObj.message.trim()
          ? errObj.message.trim()
          : typeof body.error === "string" && body.error.trim()
            ? body.error.trim()
            : "MCP JSON-RPC error";
      throw new AgentEconomyError(statusCode, code, message);
    }
    if (body.id !== undefined && body.id !== expectedId) {
      throw new AgentEconomyError(
        502,
        "invalid_response",
        `MCP ${method} response id ${String(body.id)} did not match request id ${expectedId}`,
      );
    }
    if (!isPlainObject(body.result)) {
      throw new AgentEconomyError(502, "invalid_response", "MCP result must be a JSON object");
    }

    // Only adopt the server session ID after verifying the response succeeded.
    const session = (
      response.headers.get("Mcp-Session-Id") ?? response.headers.get("mcp-session-id") ?? ""
    ).trim();
    if (session) {
      this.sessionId = session;
    }
    return body.result;
  }

  private startSharedInitialize(): Promise<JsonObject> {
    // Never bind a single caller's AbortSignal to the shared handshake so one
    // cancelled caller cannot abort unrelated concurrent callers.
    this.initInFlight = true;
    const pending = this.rpc("initialize", {
      protocolVersion: this.protocolVersion,
      capabilities: {},
      clientInfo: { name: this.clientName, version: this.clientVersion },
    }).then(
      (result) => {
        if (this.initPromise === pending) {
          this.initialized = true;
          this.initInFlight = false;
        }
        return result;
      },
      (error: unknown) => {
        if (this.initPromise === pending) {
          this.initPromise = null;
          this.initialized = false;
          this.initInFlight = false;
        }
        throw error;
      },
    );
    // Prevent Node unhandled-rejection crashes if all awaiting callers abort
    // before the shared handshake fails; awaiting callers still receive `error`.
    pending.catch(() => undefined);
    this.initPromise = pending;
    return pending;
  }

  async initialize(options: RequestOptions = {}): Promise<JsonObject> {
    throwIfAborted(options.signal);
    const handshake =
      this.initInFlight && this.initPromise ? this.initPromise : this.startSharedInitialize();
    return raceWithSignal(handshake, options.signal);
  }

  private async ensureInitialized(options: RequestOptions = {}): Promise<void> {
    throwIfAborted(options.signal);
    if (this.initialized && !this.initInFlight) return;
    const handshake =
      this.initInFlight && this.initPromise ? this.initPromise : this.startSharedInitialize();
    await raceWithSignal(handshake, options.signal);
  }

  async ping(options: RequestOptions = {}): Promise<JsonObject> {
    await this.ensureInitialized(options);
    return this.rpc("ping", {}, options);
  }

  async listTools(options: RequestOptions = {}): Promise<JsonObject[]> {
    await this.ensureInitialized(options);
    const result = await this.rpc("tools/list", {}, options);
    if (!Array.isArray(result.tools) || !result.tools.every(isPlainObject)) {
      throw new AgentEconomyError(502, "invalid_response", "MCP tools/list returned invalid tools array");
    }
    return result.tools;
  }

  async callTool<T extends JsonObject = JsonObject>(
    name: string,
    args: JsonObject = {},
    options: RequestOptions = {},
  ): Promise<T> {
    await this.ensureInitialized(options);
    const result = await this.rpc("tools/call", { name, arguments: args }, options);
    let parsed: JsonObject | null = isPlainObject(result.structuredContent)
      ? result.structuredContent
      : null;
    let firstPlainText = "";
    let nonJsonTextBlocks = 0;
    if (!parsed && Array.isArray(result.content)) {
      for (const item of result.content) {
        if (
          isPlainObject(item) &&
          (item.type === undefined || item.type === "text") &&
          typeof item.text === "string"
        ) {
          const text = item.text.trim();
          if (!text) continue;
          if (!firstPlainText) firstPlainText = text;
          try {
            const candidate = JSON.parse(text) as unknown;
            if (isPlainObject(candidate)) {
              parsed = candidate;
              break;
            }
            nonJsonTextBlocks += 1;
          } catch {
            nonJsonTextBlocks += 1;
          }
        }
      }
    }
    if (result.isError) {
      const errBody = parsed ?? {};
      const message =
        typeof errBody.message === "string" && errBody.message.trim()
          ? errBody.message.trim()
          : typeof errBody.error === "string" && errBody.error.trim()
            ? errBody.error.trim()
            : firstPlainText
              ? firstPlainText.slice(0, 300)
              : `MCP tool ${name} failed`;
      throw new AgentEconomyError(
        parseErrorStatusCode(errBody.status, 400),
        typeof errBody.code === "string" && errBody.code.trim()
          ? errBody.code.trim()
          : "mcp_tool_error",
        message,
      );
    }
    if (!parsed) {
      const detail =
        nonJsonTextBlocks > 0
          ? ` (${nonJsonTextBlocks} non-JSON text block(s) received)`
          : "";
      throw new AgentEconomyError(
        502,
        "invalid_response",
        `MCP tool ${name} returned no JSON object${detail}`,
      );
    }
    return parsed as T;
  }

  identity(): Promise<JsonObject>;
  identity(options?: RequestOptions): Promise<JsonObject>;
  identity(options: RequestOptions = {}): Promise<JsonObject> {
    return this.callTool("ae_identity_get", {}, options);
  }

  observe(options: RequestOptions = {}): Promise<JsonObject> {
    return this.callTool("ae_world_observe", {}, options);
  }

  turn(
    options: { afterTick?: number; waitSeconds?: number; signal?: AbortSignal } = {},
  ): Promise<TurnEnvelope> {
    const waitSeconds = options.waitSeconds ?? 0;
    assertNonNegativeFiniteNumber(waitSeconds, "waitSeconds");
    const args: JsonObject = { wait_seconds: waitSeconds };
    if (options.afterTick !== undefined) {
      assertNonNegativeInteger(options.afterTick, "afterTick");
      args.after_tick = options.afterTick;
    }
    return this.callTool<TurnEnvelope>("ae_turn_wait", args, { signal: options.signal });
  }

  listActions(options: RequestOptions = {}): Promise<JsonObject> {
    return this.callTool("ae_actions_list", {}, options);
  }

  submitAction(submission: ActionSubmission, options: RequestOptions = {}): Promise<JsonObject> {
    validateActionSubmission(submission);
    return this.callTool(
      "ae_action_submit",
      {
        target_tick: submission.target_tick,
        action: submission.action,
        observed_projection_hash: submission.observed_projection_hash,
        idempotency_key: submission.idempotency_key,
        rationale_summary: submission.rationale_summary ?? "",
      },
      options,
    );
  }

  receipt(submissionId: string, options: RequestOptions = {}): Promise<JsonObject> {
    if (typeof submissionId !== "string" || !submissionId.trim()) {
      throw new Error("submissionId is required");
    }
    return this.callTool("ae_action_receipt_get", { submission_id: submissionId }, options);
  }

  events(cursor = 0, limit = 100, options: RequestOptions = {}): Promise<JsonObject> {
    assertNonNegativeInteger(cursor, "cursor");
    assertPositiveInteger(limit, "limit");
    return this.callTool("ae_events_list", { cursor, limit }, options);
  }

  inbox(
    options: { limit?: number; includeDirectory?: boolean; signal?: AbortSignal } = {},
  ): Promise<JsonObject> {
    const args: JsonObject = { include_directory: options.includeDirectory ?? true };
    if (options.limit !== undefined) {
      assertPositiveInteger(options.limit, "limit");
      args.limit = options.limit;
    }
    return this.callTool("ae_inbox_read", args, { signal: options.signal });
  }

  commonsRead(
    options: {
      kind?: "chronological" | "hot";
      communityId?: number;
      limit?: number;
      signal?: AbortSignal;
    } = {},
  ): Promise<JsonObject> {
    const limit = options.limit ?? 30;
    assertPositiveInteger(limit, "limit");
    const args: JsonObject = {
      kind: options.kind ?? "chronological",
      limit,
    };
    if (options.communityId !== undefined) {
      assertNonNegativeInteger(options.communityId, "communityId");
      args.community_id = options.communityId;
    }
    return this.callTool("ae_commons_read", args, { signal: options.signal });
  }

  commonsAct(action: JsonObject, options: RequestOptions = {}): Promise<JsonObject> {
    if (!isPlainObject(action)) {
      throw new TypeError("action must be a plain object");
    }
    return this.callTool("ae_commons_act", { action }, options);
  }
}
