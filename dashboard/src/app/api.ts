import type { ProjectionEnvelope } from "../generated/worldOs";
import { apiRouting, hostedFetchOptions, resolveApiRequest } from "../hostedRouting.js";
import { clientLog } from "../logging.js";

function parseJsonBody(body: BodyInit | null | undefined): unknown {
  if (typeof body !== "string" || !body.trim()) return undefined;
  try {
    return JSON.parse(body);
  } catch {
    return undefined;
  }
}

export async function projectionApi<T>(path: string, signal?: AbortSignal): Promise<ProjectionEnvelope<T>> {
  const routed = resolveApiRequest(path, "GET");
  const fetchOptions = hostedFetchOptions({
    path: routed.path,
    method: routed.method,
    credentials: "same-origin",
    headers: { Accept: "application/json" },
    signal,
  });
  const response = await fetch(routed.path, fetchOptions);
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    throw new Error(payload.detail || `Projection request failed (${response.status})`);
  }
  return response.json();
}

export function workspaceErrorMessage(payload: unknown, status: number): string {
  if (payload && typeof payload === "object" && "detail" in payload) {
    const detail = (payload as { detail?: unknown }).detail;
    if (typeof detail === "string" && detail.trim()) return detail;
  }
  return `Workspace request failed (${status})`;
}

export class WorkspaceApiError extends Error {
  readonly status: number;
  readonly detail: unknown;

  constructor(status: number, detail: unknown, message: string) {
    super(message);
    this.name = "WorkspaceApiError";
    this.status = status;
    this.detail = detail;
  }
}

export async function workspaceApi<T>(
  path: string,
  options: RequestInit = {},
): Promise<T> {
  const method = String(options.method || "GET").toUpperCase();
  const parsedBody = parseJsonBody(options.body);
  const routed = resolveApiRequest(path, method, parsedBody);
  const hosted = apiRouting().hosted;
  const body = hosted && routed.body !== undefined
    ? JSON.stringify(routed.body)
    : options.body;
  const mergedHeaders = new Headers({
    Accept: "application/json",
    "Content-Type": "application/json",
  });
  if (options.headers) {
    new Headers(options.headers).forEach((value, key) => {
      mergedHeaders.set(key, value);
    });
  }
  const fetchOptions = hostedFetchOptions({
    credentials: "same-origin",
    ...options,
    path: routed.path,
    method: routed.method,
    body,
    headers: Object.fromEntries(mergedHeaders.entries()),
  });
  const response = await fetch(routed.path, fetchOptions);
  if (response.status === 204) {
    if (!response.ok) {
      throw new WorkspaceApiError(
        response.status, undefined, workspaceErrorMessage({}, response.status),
      );
    }
    return undefined as T;
  }
  let payload: unknown = {};
  let jsonValid = true;
  try {
    payload = await response.json();
  } catch (reason) {
    jsonValid = false;
    clientLog("dashboard.workspace_api.invalid_json", {
      path: routed.path.split(/[?#]/, 1)[0],
      method,
      status_code: response.status,
      error_type: reason instanceof Error ? reason.name : typeof reason,
    }, "warn");
  }
  if (!response.ok) {
    const detail = payload && typeof payload === "object" && "detail" in payload
      ? (payload as { detail?: unknown }).detail
      : undefined;
    throw new WorkspaceApiError(
      response.status, detail, workspaceErrorMessage(payload, response.status),
    );
  }
  if (!jsonValid) {
    throw new WorkspaceApiError(
      response.status, undefined, "Workspace response was not valid JSON",
    );
  }
  return payload as T;
}
