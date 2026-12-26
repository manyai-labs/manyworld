/*
 * Recorded-day payload normalization and crowd census for LiveCity.
 */
import { asArray, cityBounds, DAY_SLOTS, finite } from "./liveCityGeometry.js";

function placementFromRow(row) {
  const x = finite(row.x);
  const y = finite(row.y);
  if (x === null || y === null) return null;
  return {
    slot: row.slot,
    placeId: row.place_id,
    placeName: row.place_name || null,
    placeKind: row.place_kind || null,
    sourceType: row.source_type || null,
    x,
    y,
  };
}

/**
 * The anchor an agent occupies during beat `index`.
 */
function anchorAt(placements, index) {
  const slot = DAY_SLOTS[index];
  const recorded = placements[slot];
  if (recorded) return { ...recorded, slot, recorded: true };
  for (let back = 1; back < DAY_SLOTS.length; back += 1) {
    const earlier = placements[DAY_SLOTS[(index - back + DAY_SLOTS.length) % DAY_SLOTS.length]];
    if (earlier) return { ...earlier, slot, recorded: false };
  }
  return null;
}

/**
 * Turn `/api/v2/map` into the city's recorded day.
 *
 * Nothing is derived that the payload does not carry. Agents come only from
 * presence rows that have an id, a known slot, and both coordinates; a row
 * missing any of those is dropped rather than repaired.
 */
export function normalizeLiveCity(map) {
  const presence = asArray(map?.presence);
  const byAgent = new Map();
  const anonymousByPlace = new Map();

  const places = asArray(map?.places)
    .map(place => {
      const x = finite(place.x);
      const y = finite(place.y);
      if (x === null || y === null) return null;
      return {
        id: place.id,
        name: place.name || `Place ${place.id}`,
        kind: place.kind || "place",
        regionId: place.region_id ?? null,
        capacity: finite(place.capacity),
        x,
        y,
        occupancy: place.occupancy && typeof place.occupancy === "object" ? place.occupancy : null,
      };
    })
    .filter(Boolean);
  const regionOfPlace = new Map(places.map(place => [String(place.id), place.regionId]));

  for (const row of presence) {
    if (!row || !DAY_SLOTS.includes(row.slot)) continue;
    const placement = placementFromRow(row);
    if (!placement) continue;
    if (row.agent_id === null || row.agent_id === undefined) {
      /* Anonymised occupancy. A count at a place in a slot, never a person. */
      const key = String(placement.placeId);
      const occupancy = finite(row.occupancy) ?? 1;
      const current = anonymousByPlace.get(key) || {
        placeId: placement.placeId,
        placeName: placement.placeName,
        placeKind: placement.placeKind,
        x: placement.x,
        y: placement.y,
        slots: Object.fromEntries(DAY_SLOTS.map(slot => [slot, 0])),
        occupancy: 0,
      };
      current.slots[row.slot] += occupancy;
      current.occupancy += occupancy;
      anonymousByPlace.set(key, current);
      continue;
    }
    const key = String(row.agent_id);
    const agent = byAgent.get(key) || {
      id: row.agent_id,
      name: row.name || `Agent ${row.agent_id}`,
      role: row.role || null,
      occupation: row.occupation || null,
      placements: {},
    };
    agent.name = row.name || agent.name;
    agent.role = agent.role || row.role || null;
    agent.occupation = agent.occupation || row.occupation || null;
    agent.placements[row.slot] = placement;
    byAgent.set(key, agent);
  }

  const agents = [...byAgent.values()]
    .map(agent => {
      const anchors = DAY_SLOTS.map((_, index) => anchorAt(agent.placements, index))
        .map(anchor => (anchor
          ? { ...anchor, regionId: regionOfPlace.get(String(anchor.placeId)) ?? null }
          : anchor));
      if (anchors.some(anchor => anchor === null)) return null;
      const missingSlots = DAY_SLOTS.filter(slot => !agent.placements[slot]);
      const moves = anchors.some((anchor, index) =>
        anchor.placeId !== anchors[(index + 1) % anchors.length].placeId);
      const regions = new Set(anchors.map(anchor => anchor.regionId).filter(id => id !== null));
      return { ...agent, anchors, missingSlots, moves, longHaul: moves && regions.size > 1 };
    })
    .filter(Boolean)
    .sort((left, right) => Number(left.id) - Number(right.id));

  const regions = asArray(map?.regions)
    .map(region => {
      const x = finite(region.x);
      const y = finite(region.y);
      if (x === null || y === null) return null;
      return {
        id: region.id,
        name: region.name || `Region ${region.id}`,
        currency: region.currency_code || null,
        population: finite(region.population),
        firms: finite(region.firms),
        x,
        y,
      };
    })
    .filter(Boolean);

  const anonymous = [...anonymousByPlace.values()];
  const slotCounts = Object.fromEntries(DAY_SLOTS.map(slot => [
    slot, agents.filter(agent => agent.placements[slot]).length,
  ]));
  const sourceCounts = {};
  for (const agent of agents) {
    for (const slot of DAY_SLOTS) {
      const placement = agent.placements[slot];
      if (!placement?.sourceType) continue;
      sourceCounts[placement.sourceType] = (sourceCounts[placement.sourceType] || 0) + 1;
    }
  }

  return {
    enabled: map?.enabled !== false,
    tick: finite(map?.civic?.tick) ?? finite(presence[0]?.tick),
    agents,
    places,
    regions,
    anonymous,
    crowds: crowdCensus(agents, places),
    civic: map?.civic || null,
    bounds: cityBounds(places, agents),
    counts: {
      agents: agents.length,
      places: places.length,
      recordedPlacements: agents.reduce(
        (total, agent) => total + DAY_SLOTS.filter(slot => agent.placements[slot]).length, 0),
      commuters: agents.filter(agent => agent.moves).length,
      longHaul: agents.filter(agent => agent.longHaul).length,
      withoutFullDay: agents.filter(agent => agent.missingSlots.length > 0).length,
      anonymised: anonymous.reduce((total, item) => total + item.occupancy, 0),
      slots: slotCounts,
      sources: sourceCounts,
    },
  };
}

/**
 * How many people the recorded data puts at each place, in each slot.
 */
export function crowdCensus(agents = [], places = []) {
  const byPlace = new Map();
  for (const agent of agents) {
    for (const slot of DAY_SLOTS) {
      const placement = agent.placements?.[slot];
      if (!placement) continue;
      const key = String(placement.placeId);
      const entry = byPlace.get(key) || {
        placeId: placement.placeId,
        name: placement.placeName,
        kind: placement.placeKind,
        x: placement.x,
        y: placement.y,
        slots: Object.fromEntries(DAY_SLOTS.map(item => [item, 0])),
        peak: 0,
      };
      entry.slots[slot] += 1;
      entry.peak = Math.max(entry.peak, entry.slots[slot]);
      byPlace.set(key, entry);
    }
  }
  const named = new Map(places.map(place => [String(place.id), place]));
  return [...byPlace.values()]
    .map(entry => ({ ...entry, name: entry.name || named.get(String(entry.placeId))?.name || null }))
    .sort((left, right) => right.peak - left.peak);
}
