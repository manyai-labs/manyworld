export type JsonObject = Record<string, unknown>;

export interface RequestOptions {
  signal?: AbortSignal;
}

export interface TurnEnvelope extends JsonObject {
  version: string;
  target_tick: number;
  projection_hash: string;
  action_catalog: JsonObject[];
}

export interface ActionSubmission {
  target_tick: number;
  action: JsonObject;
  observed_projection_hash: string;
  idempotency_key: string;
  rationale_summary?: string;
}

export class AgentEconomyError extends Error {
  constructor(
    public readonly statusCode: number,
    public readonly code: string,
    message: string,
    options?: ErrorOptions,
  ) {
    super(`${code}: ${message}`, options);
    this.name = "AgentEconomyError";
  }
}

export function isPlainObject(value: unknown): value is JsonObject {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function bindFetcher(fetcher: typeof fetch | undefined): typeof fetch {
  const resolved = fetcher ?? globalThis.fetch;
  if (typeof resolved !== "function") {
    throw new Error("a Fetch implementation is required");
  }
  if (resolved === globalThis.fetch) {
    return (input, init) => globalThis.fetch(input, init);
  }
  return (input, init) => resolved(input, init);
}

export function normalizeHttpUrl(rawUrl: string, label: string): string {
  if (typeof rawUrl !== "string" || !rawUrl.trim()) {
    throw new Error(`${label} is required`);
  }
  let parsed: URL;
  try {
    parsed = new URL(rawUrl.trim());
  } catch (cause) {
    throw new Error(`${label} must be a valid http(s) URL`, { cause });
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    throw new Error(`${label} must use http: or https: protocol`);
  }
  if (parsed.username || parsed.password) {
    throw new Error(`${label} must not contain embedded credentials`);
  }
  if (parsed.search || parsed.hash) {
    throw new Error(`${label} must not contain a query string or fragment`);
  }
  return parsed.href.replace(/\/+$/, "");
}

export function parseErrorStatusCode(value: unknown, fallback: number): number {
  if (typeof value === "number" && Number.isInteger(value) && value >= 400 && value <= 599) {
    return value;
  }
  if (typeof value === "string") {
    const trimmed = value.trim();
    if (/^\d{3}$/.test(trimmed)) {
      const parsed = Number(trimmed);
      if (parsed >= 400 && parsed <= 599) {
        return parsed;
      }
    }
  }
  return fallback;
}

function formatValidationDetail(detail: unknown): string | null {
  if (!Array.isArray(detail) || detail.length === 0) return null;
  const parts: string[] = [];
  for (const entry of detail) {
    if (isPlainObject(entry) && typeof entry.msg === "string" && entry.msg.trim()) {
      const loc = Array.isArray(entry.loc)
        ? entry.loc.map((segment) => String(segment)).join(".")
        : "";
      parts.push(loc ? `${loc}: ${entry.msg.trim()}` : entry.msg.trim());
    }
  }
  return parts.length > 0 ? parts.join("; ") : null;
}

export function extractErrorFields(
  body: JsonObject,
  rawText: string,
  statusText: string,
): { code: string; message: string } {
  const rawDetail = body.detail ?? body.error;
  const detail = isPlainObject(rawDetail) ? rawDetail : {};
  const codeCandidate =
    typeof detail.code === "string" && detail.code.trim()
      ? detail.code.trim()
      : typeof body.code === "string" && body.code.trim()
        ? body.code.trim()
        : typeof body.error === "string" && body.error.trim()
          ? body.error.trim()
          : "gateway_error";
  const validationMessage = formatValidationDetail(body.detail);
  const messageCandidate =
    typeof detail.message === "string" && detail.message.trim()
      ? detail.message.trim()
      : typeof body.message === "string" && body.message.trim()
        ? body.message.trim()
        : typeof body.error_description === "string" && body.error_description.trim()
          ? body.error_description.trim()
          : validationMessage
            ? validationMessage
            : typeof rawDetail === "string" && rawDetail.trim()
              ? rawDetail.trim()
              : rawText.trim().slice(0, 200) || statusText.trim() || "Request failed";
  return { code: codeCandidate, message: messageCandidate };
}

export async function parseJsonResponse(
  response: Response,
  context: string,
): Promise<{ body: JsonObject; rawText: string }> {
  const rawText = await response.text();
  let parsed: unknown = undefined;
  let parseError: unknown = undefined;
  const trimmed = rawText.trim();
  if (trimmed.length > 0) {
    try {
      parsed = JSON.parse(trimmed) as unknown;
    } catch (err) {
      parseError = err;
    }
  }
  if (!response.ok) {
    return { body: isPlainObject(parsed) ? parsed : {}, rawText };
  }
  if (trimmed.length === 0 || parseError !== undefined || !isPlainObject(parsed)) {
    const contentType = response.headers.get("content-type") ?? "unknown";
    const kind =
      trimmed.length === 0
        ? "empty body"
        : parseError !== undefined
          ? "invalid JSON"
          : Array.isArray(parsed)
            ? "JSON array"
            : `JSON ${parsed === null ? "null" : typeof parsed}`;
    throw new AgentEconomyError(
      response.status,
      "invalid_response",
      `${context} returned ${kind} (content-type: ${contentType})`,
      parseError !== undefined ? { cause: parseError } : undefined,
    );
  }
  return { body: parsed, rawText };
}

export function assertNonNegativeInteger(value: number, name: string): void {
  if (typeof value !== "number" || !Number.isInteger(value) || value < 0) {
    throw new RangeError(`${name} must be a non-negative integer`);
  }
}

export function assertPositiveInteger(value: number, name: string): void {
  if (typeof value !== "number" || !Number.isInteger(value) || value < 1) {
    throw new RangeError(`${name} must be a positive integer`);
  }
}

export function assertNonNegativeFiniteNumber(value: number, name: string): void {
  if (typeof value !== "number" || !Number.isFinite(value) || value < 0) {
    throw new RangeError(`${name} must be a non-negative finite number`);
  }
}

export function validateActionSubmission(submission: ActionSubmission): void {
  if (!isPlainObject(submission)) {
    throw new TypeError("submission must be a plain object");
  }
  assertNonNegativeInteger(submission.target_tick, "target_tick");
  if (!isPlainObject(submission.action)) {
    throw new TypeError("submission.action must be a plain object");
  }
  if (typeof submission.observed_projection_hash !== "string" || !submission.observed_projection_hash.trim()) {
    throw new Error("submission.observed_projection_hash is required");
  }
  if (typeof submission.idempotency_key !== "string" || !submission.idempotency_key.trim()) {
    throw new Error("submission.idempotency_key is required");
  }
}

export class AgentEconomyClient {
  private readonly baseUrl: string;
  private readonly token: string;
  private readonly fetcher: typeof fetch;

  constructor(baseUrl: string, token: string, fetcher?: typeof fetch) {
    if (typeof token !== "string" || !token.trim()) throw new Error("token is required");
    this.fetcher = bindFetcher(fetcher);
    this.baseUrl = normalizeHttpUrl(baseUrl, "baseUrl");
    this.token = token;
  }

  private async request<T extends JsonObject>(path: string, init: RequestInit = {}): Promise<T> {
    const headers = new Headers(init.headers);
    headers.set("Authorization", `Bearer ${this.token}`);
    if (init.body !== undefined) headers.set("Content-Type", "application/json");
    const response = await this.fetcher(`${this.baseUrl}${path}`, { ...init, headers });
    const { body, rawText } = await parseJsonResponse(response, `Gateway ${path}`);
    if (!response.ok) {
      const { code, message } = extractErrorFields(body, rawText, response.statusText);
      throw new AgentEconomyError(response.status, code, message);
    }
    return body as T;
  }

  identity(): Promise<JsonObject>;
  identity(options?: RequestOptions): Promise<JsonObject>;
  identity(options: RequestOptions = {}): Promise<JsonObject> {
    return this.request("/api/v2/agent/me", { signal: options.signal });
  }

  turn(
    options: { afterTick?: number; waitSeconds?: number; signal?: AbortSignal } = {},
  ): Promise<TurnEnvelope> {
    const waitSeconds = options.waitSeconds ?? 0;
    assertNonNegativeFiniteNumber(waitSeconds, "waitSeconds");
    const params = new URLSearchParams({ wait_seconds: String(waitSeconds) });
    if (options.afterTick !== undefined) {
      assertNonNegativeInteger(options.afterTick, "afterTick");
      params.set("after_tick", String(options.afterTick));
    }
    return this.request(`/api/v2/agent/turn?${params}`, { signal: options.signal });
  }

  renewTurn(targetTick: number, options: RequestOptions = {}): Promise<JsonObject> {
    assertNonNegativeInteger(targetTick, "targetTick");
    return this.request("/api/v2/agent/turn/renew", {
      method: "POST",
      body: JSON.stringify({ target_tick: targetTick }),
      signal: options.signal,
    });
  }

  submitAction(submission: ActionSubmission, options: RequestOptions = {}): Promise<JsonObject> {
    validateActionSubmission(submission);
    return this.request("/api/v2/agent/actions", {
      method: "POST",
      body: JSON.stringify(submission),
      signal: options.signal,
    });
  }

  receipt(submissionId: string, options: RequestOptions = {}): Promise<JsonObject> {
    if (typeof submissionId !== "string" || !submissionId.trim()) {
      throw new Error("submissionId is required");
    }
    return this.request(`/api/v2/agent/actions/${encodeURIComponent(submissionId)}`, {
      signal: options.signal,
    });
  }

  events(cursor = 0, limit = 100, options: RequestOptions = {}): Promise<JsonObject> {
    assertNonNegativeInteger(cursor, "cursor");
    assertPositiveInteger(limit, "limit");
    const params = new URLSearchParams({
      cursor: String(cursor),
      limit: String(limit),
    });
    return this.request(`/api/v2/agent/events?${params}`, { signal: options.signal });
  }

  inbox(
    options: { limit?: number; includeDirectory?: boolean; signal?: AbortSignal } = {},
  ): Promise<JsonObject> {
    const params = new URLSearchParams({
      include_directory: String(options.includeDirectory ?? true),
    });
    if (options.limit !== undefined) {
      assertPositiveInteger(options.limit, "limit");
      params.set("limit", String(options.limit));
    }
    return this.request(`/api/v2/agent/inbox?${params}`, { signal: options.signal });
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
    const params = new URLSearchParams({
      kind: options.kind ?? "chronological",
      limit: String(limit),
    });
    if (options.communityId !== undefined) {
      assertNonNegativeInteger(options.communityId, "communityId");
      params.set("community_id", String(options.communityId));
    }
    return this.request(`/api/v2/agent/commons?${params}`, { signal: options.signal });
  }

  commonsAct(action: JsonObject, options: RequestOptions = {}): Promise<JsonObject> {
    if (!isPlainObject(action)) {
      throw new TypeError("action must be a plain object");
    }
    return this.request("/api/v2/agent/commons", {
      method: "POST",
      body: JSON.stringify({ action }),
      signal: options.signal,
    });
  }
}
