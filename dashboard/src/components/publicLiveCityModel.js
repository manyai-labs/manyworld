/**
 * Pure, dependency-free helpers for the cookie-free public read-only Live City
 * spectator view embedded on the landing page (/) and broadcast (/#broadcast).
 */

const ALLOWED_PUBLIC_PREFIX = "/api/v2/public/season/";

/**
 * Validate a server-supplied spectator world proxy prefix.
 * Strictly requires a same-origin relative path under /api/v2/public/season/.
 */
export function normalizeWorldProxyPrefix(raw) {
  if (typeof raw !== "string") return null;
  const trimmed = raw.trim().replace(/\/+$/, "");
  if (!trimmed || trimmed.includes("?") || trimmed.includes("#") || trimmed.includes("..")) {
    return null;
  }
  if (!trimmed.startsWith(ALLOWED_PUBLIC_PREFIX) && trimmed !== "/api/v2/public/season/world") {
    return null;
  }
  return trimmed;
}

export function buildPublicCityEndpoints(worldProxyPrefix) {
  const prefix = normalizeWorldProxyPrefix(worldProxyPrefix);
  if (!prefix) return null;
  return {
    overviewUrl: `${prefix}/v2/civilization/overview`,
    pulseUrl: `${prefix}/v2/civilization/pulse`,
  };
}

function asArray(value) {
  return Array.isArray(value) ? value : [];
}

/**
 * Filter active conversations to strictly public records (never private direct messages).
 */
export function publicConversationsOnly(overview, pulse) {
  const rawOverview = asArray(overview?.active_conversations);
  const rawPulse = asArray(pulse?.communications);
  const seen = new Set();
  const merged = [];
  for (const item of [...rawOverview, ...rawPulse]) {
    if (!item || typeof item !== "object") continue;
    if (item.source === "direct_message") continue;
    if (item.visibility && String(item.visibility).toLowerCase() !== "public") continue;
    const id = String(item.id || "");
    if (!id || seen.has(id)) continue;
    seen.add(id);
    merged.push(item);
  }
  return merged;
}

/**
 * Build a Map from citizen agent_id -> public legislator record from pulse.legislators.
 */
export function indexLegislatorsByAgentId(pulse) {
  const map = new Map();
  for (const row of asArray(pulse?.legislators)) {
    if (!row || typeof row !== "object") continue;
    const id = Number(row.agent_id);
    if (Number.isFinite(id) && id > 0) {
      map.set(id, {
        chamber: String(row.chamber || ""),
        seatNumber: row.seat_number != null ? Number(row.seat_number) : null,
        partyName: row.party_name ? String(row.party_name) : null,
        termStartTick: row.term_start_tick != null ? Number(row.term_start_tick) : null,
      });
    }
  }
  return map;
}

export function formatOccupation(value) {
  if (!value) return "Citizen";
  return String(value)
    .replaceAll("_", " ")
    .replace(/\b\w/g, (ch) => ch.toUpperCase());
}

export function formatLegislatorBadge(seat) {
  if (!seat || !seat.chamber) return null;
  const chamber = seat.chamber === "senate" ? "Senate" : seat.chamber === "house" ? "House" : formatOccupation(seat.chamber);
  return seat.seatNumber != null ? `${chamber} Seat ${seat.seatNumber}` : chamber;
}

/**
 * Produce a privacy-safe public summary of the live city for header pills and side roster.
 */
export function summarizePublicCity(overview, pulse) {
  const meta = overview?.meta && typeof overview.meta === "object" ? overview.meta : {};
  const cities = asArray(overview?.cities);
  const buildings = asArray(overview?.buildings);
  const citizens = asArray(overview?.citizens);
  const conversations = publicConversationsOnly(overview, pulse);
  const legislatorsByAgent = indexLegislatorsByAgentId(pulse);

  const primaryCity = cities[0] || null;
  const livingCitizens = Number.isFinite(Number(meta.living_citizens))
    ? Number(meta.living_citizens)
    : citizens.filter((c) => c && c.alive !== false).length;

  const externalCitizens = citizens
    .filter((c) => c && c.alive !== false && Boolean(c.is_external))
    .map((c) => {
      const seat = legislatorsByAgent.get(Number(c.id)) || null;
      return {
        id: Number(c.id),
        name: String(c.name || `Citizen #${c.id}`),
        occupation: formatOccupation(c.occupation),
        cityName: String(c.city_name || primaryCity?.name || "Foundersburg"),
        employerName: c.employer_name ? String(c.employer_name) : null,
        activityState: c.activity_state ? String(c.activity_state) : null,
        isLegislator: Boolean(c.is_legislator || seat),
        legislatorBadge: formatLegislatorBadge(seat),
        partyName: seat?.partyName || null,
      };
    })
    .sort((a, b) => Number(b.isLegislator) - Number(a.isLegislator) || a.name.localeCompare(b.name));

  const featuredCitizens =
    externalCitizens.length > 0
      ? externalCitizens
      : citizens
          .filter((c) => c && c.alive !== false)
          .slice(0, 6)
          .map((c) => {
            const seat = legislatorsByAgent.get(Number(c.id)) || null;
            return {
              id: Number(c.id),
              name: String(c.name || `Citizen #${c.id}`),
              occupation: formatOccupation(c.occupation),
              cityName: String(c.city_name || primaryCity?.name || "Foundersburg"),
              employerName: c.employer_name ? String(c.employer_name) : null,
              activityState: c.activity_state ? String(c.activity_state) : null,
              isLegislator: Boolean(c.is_legislator || seat),
              legislatorBadge: formatLegislatorBadge(seat),
              partyName: seat?.partyName || null,
            };
          });

  return {
    tick: Number.isFinite(Number(meta.tick)) ? Number(meta.tick) : null,
    status: meta.status ? String(meta.status) : null,
    cityName: primaryCity?.name ? String(primaryCity.name) : "Foundersburg",
    citiesCount: Number.isFinite(Number(meta.cities_count)) ? Number(meta.cities_count) : cities.length,
    livingCitizens,
    buildingsCount: buildings.length,
    firmsCount: Number.isFinite(Number(meta.firms_count)) ? Number(meta.firms_count) : 0,
    externalCitizens,
    featuredCitizens,
    conversations,
  };
}

/**
 * Look up strictly public read-only facts for a selected citizen from overview + pulse.
 * Never surfaces private DMs, balances, memories, or LifePlans.
 */
export function findSelectedPublicCitizen(overview, pulse, citizenId) {
  if (citizenId == null) return null;
  const targetId = Number(citizenId);
  if (!Number.isFinite(targetId)) return null;
  const citizen = asArray(overview?.citizens).find((c) => c && Number(c.id) === targetId);
  if (!citizen) return null;

  const seat = indexLegislatorsByAgentId(pulse).get(targetId) || null;
  const rawQuote = citizen.last_quote && typeof citizen.last_quote === "object" ? citizen.last_quote : null;
  const publicQuote =
    rawQuote && rawQuote.source !== "direct_message" && rawQuote.text
      ? {
          text: String(rawQuote.text),
          tick: rawQuote.tick != null ? Number(rawQuote.tick) : null,
          partnerName: rawQuote.partner_name ? String(rawQuote.partner_name) : null,
        }
      : null;

  return {
    id: targetId,
    name: String(citizen.name || `Citizen #${targetId}`),
    occupation: formatOccupation(citizen.occupation),
    age: citizen.age != null ? Number(citizen.age) : null,
    health: citizen.health ? String(citizen.health) : "healthy",
    alive: citizen.alive !== false,
    cityName: String(citizen.city_name || "Foundersburg"),
    employerName: citizen.employer_name ? String(citizen.employer_name) : null,
    degrees: asArray(citizen.degrees).map((d) => String(d)),
    isExternal: Boolean(citizen.is_external),
    isLegislator: Boolean(citizen.is_legislator || seat),
    legislatorBadge: formatLegislatorBadge(seat),
    partyName: seat?.partyName || null,
    activityState: citizen.activity_state ? String(citizen.activity_state) : null,
    publicQuote,
  };
}
