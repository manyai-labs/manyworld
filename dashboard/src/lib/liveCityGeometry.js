/*
 * Shared constants, primitives, geometry, hulls, and conversation bubble packing
 * for LiveCity recorded-day projections.
 */

/** The three placements the world records for an agent each tick, in order. */
export const DAY_SLOTS = ["morning", "business", "evening"];

export const DAY_MS = 45000;
export const GLIDE_LINEARITY = 0.94;

export const GOLDEN_ANGLE = Math.PI * (3 - Math.sqrt(5));
export const DECOLLISION_PITCH_PX = 4.8;
export const MAX_DECOLLISION_RADIUS_PX = 40;

export const CROWD_MIN = 4;
export const DENSE_COHORT = 16;
export const DETAIL_ZOOM = 2.6;

export const EMPTY_OFFSET = { x: 0, y: 0, cohort: 1, radius: 0 };

export function asArray(value) {
  return Array.isArray(value) ? value : [];
}

export function finite(value) {
  if (value === null || value === undefined || value === "") return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

export function clamp01(value) {
  return Math.min(1, Math.max(0, finite(value) ?? 0));
}

/** `agentId@placeId` — the key an offset is stable under. */
export function offsetKey(agentId, placeId) {
  return `${agentId}@${placeId}`;
}

/**
 * The extent the camera frames. Places are the stable geography — they outlive
 * any one tick's occupancy — so they set the bounds, with recorded agent points
 * folded in so nothing can ever fall outside the frame.
 */
export function cityBounds(places = [], agents = []) {
  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  const visit = (x, y) => {
    if (x < minX) minX = x;
    if (y < minY) minY = y;
    if (x > maxX) maxX = x;
    if (y > maxY) maxY = y;
  };
  for (const place of places) visit(place.x, place.y);
  for (const agent of agents) for (const anchor of agent.anchors || []) visit(anchor.x, anchor.y);
  if (!Number.isFinite(minX)) return { minX: 0, minY: 0, maxX: 1, maxY: 1 };
  return { minX, minY, maxX, maxY };
}

/**
 * The convex hull of a set of points, by monotone chain.
 *
 * TERRITORY IS RECORDED DATA. Every place carries a `region_id` and a
 * coordinate, so the ground a polity holds is the hull of its own places — a
 * derivation, not an invention. Nothing is drawn outside the outermost place a
 * region actually owns.
 */
export function convexHull(points = []) {
  const sorted = points
    .filter(point => Number.isFinite(point?.x) && Number.isFinite(point?.y))
    .map(point => ({ x: point.x, y: point.y }))
    .sort((left, right) => left.x - right.x || left.y - right.y);
  const unique = sorted.filter((point, index) =>
    index === 0 || point.x !== sorted[index - 1].x || point.y !== sorted[index - 1].y);
  if (unique.length < 3) return unique;

  const cross = (o, a, b) => (a.x - o.x) * (b.y - o.y) - (a.y - o.y) * (b.x - o.x);
  const lower = [];
  for (const point of unique) {
    while (lower.length >= 2 && cross(lower[lower.length - 2], lower[lower.length - 1], point) <= 0) {
      lower.pop();
    }
    lower.push(point);
  }
  const upper = [];
  for (let index = unique.length - 1; index >= 0; index -= 1) {
    const point = unique[index];
    while (upper.length >= 2 && cross(upper[upper.length - 2], upper[upper.length - 1], point) <= 0) {
      upper.pop();
    }
    upper.push(point);
  }
  lower.pop();
  upper.pop();
  return lower.concat(upper);
}

/**
 * Where a territory's name plate sits: outside the hull, on the side that faces
 * the middle of the canvas, `gap` pixels clear of the boundary.
 */
export function platePosition(hull = [], centre, { gap = 0, height = 0 } = {}) {
  if (!centre || !Number.isFinite(centre.x) || !Number.isFinite(centre.y)) return null;
  const below = centre.y < height / 2;
  const points = hull.filter(point => Number.isFinite(point?.x) && Number.isFinite(point?.y));
  if (!points.length) return { x: centre.x, y: centre.y, below };
  const top = Math.min(...points.map(point => point.y));
  const bottom = Math.max(...points.map(point => point.y));
  return { x: centre.x, y: below ? bottom + gap : top - gap, below };
}

/**
 * A closed path around a hull, pushed `pad` pixels outward from its centroid
 * and rounded at the corners.
 */
export function hullPath(points = [], { pad = 0, round = true } = {}) {
  const list = points.filter(point => Number.isFinite(point?.x) && Number.isFinite(point?.y));
  if (list.length < 3) return "";
  const cx = list.reduce((sum, point) => sum + point.x, 0) / list.length;
  const cy = list.reduce((sum, point) => sum + point.y, 0) / list.length;
  const grown = list.map(point => {
    const dx = point.x - cx;
    const dy = point.y - cy;
    const length = Math.hypot(dx, dy) || 1;
    return { x: point.x + (dx / length) * pad, y: point.y + (dy / length) * pad };
  });
  const fix = value => Math.round(value * 100) / 100;
  if (!round) return `M ${grown.map(point => `${fix(point.x)} ${fix(point.y)}`).join(" L ")} Z`;

  const mid = (a, b) => ({ x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 });
  const start = mid(grown[grown.length - 1], grown[0]);
  let path = `M ${fix(start.x)} ${fix(start.y)}`;
  for (let index = 0; index < grown.length; index += 1) {
    const corner = grown[index];
    const next = grown[(index + 1) % grown.length];
    const seam = mid(corner, next);
    path += ` Q ${fix(corner.x)} ${fix(corner.y)} ${fix(seam.x)} ${fix(seam.y)}`;
  }
  return `${path} Z`;
}

/** Shortest distance from a point to a segment, in whatever space it is given. */
export function segmentDistance(px, py, ax, ay, bx, by) {
  const dx = bx - ax;
  const dy = by - ay;
  const lengthSquared = dx * dx + dy * dy;
  if (lengthSquared === 0) return Math.hypot(px - ax, py - ay);
  const t = Math.min(1, Math.max(0, ((px - ax) * dx + (py - ay) * dy) / lengthSquared));
  return Math.hypot(px - (ax + dx * t), py - (ay + dy * t));
}

/**
 * How far a claimed position is from the closed path through the agent's
 * recorded placements. Zero means the position is a recorded placement or lies
 * on a segment between two consecutive ones.
 */
export function distanceToRecordedPath(agent, x, y) {
  const anchors = agent?.anchors || [];
  if (!anchors.length) return Infinity;
  let best = Infinity;
  for (let index = 0; index < anchors.length; index += 1) {
    const from = anchors[index];
    const to = anchors[(index + 1) % anchors.length];
    best = Math.min(best, segmentDistance(x, y, from.x, from.y, to.x, to.y));
  }
  return best;
}

/**
 * Where a recorded conversation belongs on the map, and whether it belongs
 * there at all.
 */
export function conversationPlacements(conversations = [], agents = [], options = {}) {
  const slot = options.slot || "evening";
  const slotIndex = DAY_SLOTS.indexOf(slot);
  if (slotIndex < 0) return [];
  const byId = new Map((agents || []).map(agent => [Number(agent.id), agent]));
  const placements = [];
  for (const conversation of conversations || []) {
    const ids = Array.isArray(conversation?.participants)
      ? conversation.participants.map(Number).filter(Number.isFinite)
      : [];
    if (ids.length < 2) continue;
    const people = ids.map(id => byId.get(id));
    if (people.some(person => !person)) continue;
    const anchors = people.map(person => person.anchors?.[slotIndex]);
    if (anchors.some(anchor => !anchor || anchor.recorded !== true)) continue;
    const placeId = anchors[0].placeId;
    if (anchors.some(anchor => anchor.placeId !== placeId)) continue;
    const lines = (conversation.messages || [])
      .slice()
      .sort((a, b) => (a.seq ?? 0) - (b.seq ?? 0))
      .map(message => ({
        speaker: message.name || byId.get(Number(message.agent_id))?.name || "",
        text: String(message.text ?? ""),
      }))
      .filter(line => line.speaker && line.text);
    placements.push({
      id: Number(conversation.id),
      placeId,
      placeName: anchors[0].placeName,
      x: anchors[0].x,
      y: anchors[0].y,
      slot,
      people: people.map(person => person.name),
      topic: String(conversation.topic ?? ""),
      lines,
    });
  }
  placements.sort((a, b) => (a.placeId - b.placeId) || (a.id - b.id));
  const seen = new Map();
  for (const placement of placements) {
    const rank = seen.get(placement.placeId) ?? 0;
    placement.stackIndex = rank;
    seen.set(placement.placeId, rank + 1);
  }
  return placements;
}

/**
 * Which conversations can actually be READ where they are without overlapping.
 */
export function packBubbles(items = [], options = {}) {
  const width = options.width ?? 260;
  const height = options.height ?? 54;
  const gap = options.gap ?? 6;
  const bounds = options.bounds || null;
  const kept = [];
  let dropped = 0;
  for (const item of items) {
    const left = item.screenX;
    const top = item.screenY - height;
    if (bounds && (left < bounds.minX || left + width > bounds.maxX
        || top < bounds.minY || top + height > bounds.maxY)) {
      dropped += 1;
      continue;
    }
    const clash = kept.some(other => (
      left < other.left + width + gap
      && left + width + gap > other.left
      && top < other.top + height + gap
      && top + height + gap > other.top));
    if (clash) { dropped += 1; continue; }
    kept.push({ ...item, left, top });
  }
  return { kept, dropped };
}
