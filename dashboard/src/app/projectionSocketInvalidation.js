const DOMAIN_QUERY_TOKENS = {
  communications: new Set([
    "world.snapshot",
    "world-city",
    "workspace.world",
    "communications",
    "communication-thread",
    "communications-summary",
    "communications-unsealing",
    "city-information",
    "city-conversations",
    "message",
    "season-broadcast",
    "workspace.commons",
  ]),
  markets: new Set([
    "world.snapshot",
    "world-city",
    "workspace.world",
    "workspace.markets",
    "workspace.price_lab",
    "workspace.organizations",
    "season-broadcast",
  ]),
  politics: new Set([
    "world.snapshot",
    "world-city",
    "workspace.world",
    "workspace.politics-law",
    "workspace.organizations",
    "season-broadcast",
  ]),
};

const TICK_INDEX_BY_PROJECTION = {
  "world-city": 4,
  "urban-development": 4,
  communications: 4,
  "communication-thread": 4,
  "communications-unsealing": 4,
  "season-broadcast": 4,
  "investigation-events": 4,
  "city-information": 5,
  "city-delta-overlay": 6,
};

function isNumericTick(value) {
  return (typeof value === "number" && Number.isInteger(value) && value >= 0)
    || (typeof value === "string" && /^\d+$/.test(value));
}

function isHistoricalTickQuery(queryKey) {
  // Search key layout: ["world-os", runId, "search", fork, tick, ...]
  if (queryKey[2] === "search") {
    return queryKey[4] !== "live" && isNumericTick(queryKey[4]);
  }
  const projection = typeof queryKey[3] === "string" ? queryKey[3] : "";
  if (projection.startsWith("workspace.")) {
    return queryKey[5] !== "live" && isNumericTick(queryKey[5]);
  }
  const idx = TICK_INDEX_BY_PROJECTION[projection];
  if (idx !== undefined) {
    return queryKey[idx] !== "live" && isNumericTick(queryKey[idx]);
  }
  if (projection === "message") {
    return queryKey[5] !== "live" && isNumericTick(queryKey[5]);
  }
  return false;
}

/**
 * Determine whether a cached `["world-os", ...]` React Query key should be
 * invalidated for a live WebSocket event.
 *
 * Static mode/operator-session queries and immutable historical-tick queries
 * are skipped on steady-state live tick/delta frames, while full resync frames
 * (`hello`, `lineage_mismatch`, `cursor_gap`, `projection_invalidated`) refresh
 * all live projection keys.
 */
export function shouldInvalidateWorldOsQuery(queryKey, message) {
  if (!Array.isArray(queryKey) || queryKey[0] !== "world-os") return false;
  const msgType = typeof message?.type === "string" ? message.type : "";
  const isResync = (
    msgType === "hello"
    || msgType === "projection_invalidated"
    || msgType === "error"
    || Boolean(message?.forceFullResync)
  );

  // Never needlessly refetch static server mode or operator CSRF sessions on live tick deltas.
  if (queryKey[1] === "mode") return isResync;
  for (const part of queryKey) {
    if (typeof part === "string" && (part === "operator-session" || part.endsWith("-operator-session"))) {
      return false;
    }
  }

  // Immutable historical tick views (numeric tick !== "live") do not change when a new live tick lands.
  if (!isResync) {
    if (isHistoricalTickQuery(queryKey)) return false;
    const domain = typeof message?.domain === "string" ? message.domain : "";
    const allowedTokens = DOMAIN_QUERY_TOKENS[domain];
    if (allowedTokens) {
      return queryKey.some(part => typeof part === "string" && allowedTokens.has(part));
    }
  }

  return true;
}
