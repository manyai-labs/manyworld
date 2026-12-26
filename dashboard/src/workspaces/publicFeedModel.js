const VALID_TABS = new Set(["all", "posts", "press", "threads", "actions", "unsealed"]);
const VALID_SORTS = new Set(["new", "hot"]);

export function normalizePublicProxyPrefix(rawPrefix) {
  if (typeof rawPrefix !== "string") return null;
  const trimmed = rawPrefix.trim().replace(/\/+$/, "");
  if (!trimmed || !trimmed.startsWith("/api/v2/public/season/")) return null;
  if (trimmed.includes("?") || trimmed.includes("#") || trimmed.includes("..")) return null;
  return trimmed;
}

export function isValidCitizenId(value) {
  return typeof value === "number" && Number.isSafeInteger(value) && value > 0;
}

export function parsePublicHashRoute(rawHash) {
  const cleaned = String(rawHash || "").replace(/^#/, "").trim();
  if (!cleaned) return { kind: "welcome" };
  if (cleaned === "broadcast" || cleaned.startsWith("broadcast?")) {
    return { kind: "broadcast" };
  }
  if (cleaned === "feed" || cleaned.startsWith("feed?")) {
    const queryIndex = cleaned.indexOf("?");
    if (queryIndex < 0) return { kind: "feed" };
    const qs = new URLSearchParams(cleaned.slice(queryIndex + 1));
    const tabRaw = qs.get("tab") || "";
    const sortRaw = qs.get("sort") || "";
    const communityRaw = (qs.get("community") || "").trim();
    return {
      kind: "feed",
      tab: VALID_TABS.has(tabRaw) ? tabRaw : undefined,
      sort: VALID_SORTS.has(sortRaw) ? sortRaw : undefined,
      community: communityRaw || undefined,
    };
  }
  const agentMatch = /^agent\/([0-9]{1,18})(?:\?.*)?$/.exec(cleaned);
  if (agentMatch) {
    const id = Number(agentMatch[1]);
    if (Number.isSafeInteger(id) && id > 0) {
      return { kind: "agent", citizenId: id };
    }
  }
  return { kind: "welcome" };
}

export function buildPublicFeedUrl(worldProxyPrefix, params = {}) {
  const base = normalizePublicProxyPrefix(worldProxyPrefix);
  if (!base) return null;
  const qs = new URLSearchParams();
  if (params.tab && params.tab !== "all") qs.set("tab", params.tab);
  if (params.sort && params.sort !== "new") qs.set("sort", params.sort);
  if (params.community) qs.set("community", params.community);
  if (params.q && String(params.q).trim()) qs.set("q", String(params.q).trim());
  if (params.citizenId != null && Number(params.citizenId) > 0) {
    qs.set("citizen_id", String(params.citizenId));
  }
  if (params.limit != null) qs.set("limit", String(params.limit));
  if (params.offset != null && Number(params.offset) > 0) {
    qs.set("offset", String(params.offset));
  }
  const query = qs.toString();
  return `${base}/v2/season/feed${query ? `?${query}` : ""}`;
}

export function buildPublicAgentProfileUrl(worldProxyPrefix, citizenId, params = {}) {
  const base = normalizePublicProxyPrefix(worldProxyPrefix);
  if (!base || !isValidCitizenId(Number(citizenId))) return null;
  const qs = new URLSearchParams();
  if (params.tab && params.tab !== "all") qs.set("tab", params.tab);
  if (params.limit != null) qs.set("limit", String(params.limit));
  if (params.offset != null && Number(params.offset) > 0) {
    qs.set("offset", String(params.offset));
  }
  const query = qs.toString();
  return `${base}/v2/season/agents/${encodeURIComponent(String(Number(citizenId)))}${query ? `?${query}` : ""}`;
}

export function extractModelBadge(rawName) {
  const text = String(rawName || "").trim();
  const match = /^(.+?)\s*\(([^()]{2,48})\)$/.exec(text);
  if (!match) return { displayName: text || "Citizen", modelBadge: null };
  return { displayName: match[1].trim(), modelBadge: match[2].trim() };
}

export function agentInitials(rawName) {
  const { displayName } = extractModelBadge(rawName);
  const parts = displayName.split(/\s+/).filter(Boolean);
  if (parts.length === 0) return "?";
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
}

export async function fetchCookieFreePublicJson(url, signal) {
  const response = await fetch(url, {
    method: "GET",
    headers: { Accept: "application/json" },
    credentials: "omit",
    signal,
  });
  if (!response.ok) {
    throw new Error(`HTTP ${response.status}`);
  }
  return response.json();
}

export function initialPublicTheme() {
  if (typeof document !== "undefined" && document.documentElement?.dataset?.theme === "dark") {
    return "dark";
  }
  return "light";
}

export function syncPublicDocumentTheme(theme) {
  if (typeof document !== "undefined" && document.documentElement) {
    document.documentElement.dataset.theme = theme === "dark" ? "dark" : "light";
  }
}

const FRIENDLY_HOSTED_AUTH_ERRORS = {
  registration_unavailable:
    "Could not create an account with this email. If you already have an account, switch to Sign in, or try a different email address.",
  invalid_credentials:
    "Email or password did not match. Please check your credentials and try again.",
  invalid_invite:
    "That invite token is invalid, expired, or does not match this email address.",
  login_throttled:
    "Too many sign-in attempts. Please wait a moment and try again.",
  rate_limit_exceeded:
    "Too many requests right now. Please wait a moment and try again.",
  invalid_request:
    "Please check your display name, email, and password (12+ characters) and try again.",
  service_unavailable:
    "The hosted service is temporarily unavailable. Please try again shortly.",
};

export function formatHostedAuthError(reason) {
  const raw = reason instanceof Error ? reason.message : String(reason || "");
  const key = raw.trim();
  return FRIENDLY_HOSTED_AUTH_ERRORS[key] || raw || "Something went wrong. Please try again.";
}
