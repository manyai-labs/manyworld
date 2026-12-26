/*
 * Pacing, de-collision layout, affine camera projections, and detail-window framing
 * for LiveCity recorded-day playback.
 */
import { stableHash } from "./civicCity.js";
import {
  clamp01,
  CROWD_MIN,
  DAY_MS,
  DAY_SLOTS,
  DECOLLISION_PITCH_PX,
  DETAIL_ZOOM,
  EMPTY_OFFSET,
  finite,
  GLIDE_LINEARITY,
  GOLDEN_ANGLE,
  MAX_DECOLLISION_RADIUS_PX,
  offsetKey,
} from "./liveCityGeometry.js";

/**
 * How much of a leg's wall time each recorded slot owns, at parameter `t`.
 */
export function slotWeights(clock) {
  const weights = DAY_SLOTS.map(() => 0);
  if (!clock) return weights;
  const eased = clamp01(finite(clock.ease) ?? easeTravel(clock.t));
  const from = clock.beatIndex % DAY_SLOTS.length;
  const to = clock.nextIndex ?? (from + 1) % DAY_SLOTS.length;
  weights[from] += 1 - eased;
  weights[to] += eased;
  return weights;
}

/**
 * A stable screen-space offset per (agent, place).
 */
export function placeCohorts(agents = [], {
  pitch = DECOLLISION_PITCH_PX, maxRadius = MAX_DECOLLISION_RADIUS_PX,
} = {}) {
  const members = new Map();
  for (const agent of agents) {
    for (const slot of DAY_SLOTS) {
      const placement = agent.placements?.[slot];
      if (!placement) continue;
      const key = String(placement.placeId);
      const list = members.get(key) || [];
      if (!list.includes(agent.id)) list.push(agent.id);
      members.set(key, list);
    }
  }
  const discs = new Map();
  for (const [placeKey, list] of members) {
    const ordered = [...list].sort((left, right) =>
      stableHash(`${placeKey}:${left}`) - stableHash(`${placeKey}:${right}`) || left - right);
    const cohort = ordered.length;
    discs.set(placeKey, {
      members: ordered,
      cohort,
      radius: cohort < 2 ? 0 : Math.min(maxRadius, pitch * Math.sqrt(cohort)),
      rotation: (stableHash(`place:${placeKey}`) / 4294967296) * Math.PI * 2,
    });
  }
  return discs;
}

export function decollisionLayout(agents = [], options = {}) {
  const offsets = new Map();
  for (const [placeKey, disc] of placeCohorts(agents, options)) {
    disc.members.forEach((agentId, rank) => {
      const unit = disc.cohort < 2 ? 0 : Math.sqrt((rank + 0.5) / disc.cohort);
      const angle = disc.rotation + rank * GOLDEN_ANGLE;
      offsets.set(offsetKey(agentId, placeKey), {
        x: Math.cos(angle) * unit * disc.radius,
        y: Math.sin(angle) * unit * disc.radius,
        cohort: disc.cohort,
        radius: disc.radius,
      });
    });
  }
  return offsets;
}

export function offsetFor(offsets, agentId, placeId) {
  return offsets?.get(offsetKey(agentId, placeId)) || EMPTY_OFFSET;
}

/**
 * The day's legs, and how much wall time each one owns.
 */
export function legPlan(agents = [], { dayMs = DAY_MS } = {}) {
  const movers = DAY_SLOTS.map((_, index) => agents.filter(agent => {
    const from = agent.anchors?.[index];
    const to = agent.anchors?.[(index + 1) % DAY_SLOTS.length];
    return Boolean(from && to && from.placeId !== to.placeId);
  }).length);
  const total = movers.reduce((sum, count) => sum + count, 0);
  const share = total > 0
    ? movers.map(count => count / total)
    : DAY_SLOTS.map(() => 1 / DAY_SLOTS.length);

  let cursor = 0;
  const legs = share.map((fraction, index) => {
    const ms = fraction * dayMs;
    const leg = {
      index,
      fromIndex: index,
      toIndex: (index + 1) % DAY_SLOTS.length,
      fromSlot: DAY_SLOTS[index],
      toSlot: DAY_SLOTS[(index + 1) % DAY_SLOTS.length],
      movers: movers[index],
      ms,
      startMs: cursor,
      endMs: cursor + ms,
    };
    cursor += ms;
    return leg;
  });
  return {
    dayMs: cursor > 0 ? cursor : dayMs,
    legs,
    movers,
    walked: legs.filter(leg => leg.ms > 0),
    weighted: total > 0,
  };
}

let evenPlanCache = null;
function evenPlan() {
  if (!evenPlanCache) evenPlanCache = legPlan([], { dayMs: DAY_MS });
  return evenPlanCache;
}

/**
 * Where the recorded day has got to, `elapsedMs` after the tick's frame landed.
 */
export function dayClock(elapsedMs, plan) {
  const active = plan?.walked?.length ? plan : evenPlan();
  const dayMs = Math.max(1, active.dayMs);
  const total = Math.max(0, finite(elapsedMs) ?? 0);
  const cycle = Math.floor(total / dayMs);
  const within = total - cycle * dayMs;

  const walked = active.walked;
  let leg = walked[walked.length - 1];
  for (const candidate of walked) {
    if (within < candidate.endMs) { leg = candidate; break; }
  }
  const t = leg.ms > 0 ? clamp01((within - leg.startMs) / leg.ms) : 0;
  const ease = easeTravel(t);
  return {
    cycle,
    within,
    legIndex: leg.index,
    legMs: leg.ms,
    legMovers: leg.movers,
    beatIndex: leg.fromIndex,
    nextIndex: leg.toIndex,
    slot: leg.fromSlot,
    nextSlot: leg.toSlot,
    nearIndex: ease < 0.5 ? leg.fromIndex : leg.toIndex,
    travelling: leg.movers > 0,
    t,
    ease,
    legProgress: t,
    dayProgress: within / dayMs,
  };
}

/**
 * The glide's shape. Monotonic on [0, 1] and fixed at both ends.
 */
export function easeTravel(t) {
  const clamped = clamp01(t);
  const smooth = clamped * clamped * (3 - 2 * clamped);
  return GLIDE_LINEARITY * clamped + (1 - GLIDE_LINEARITY) * smooth;
}

/**
 * The agent's position in the map's own normalised coordinates.
 */
export function recordedPointAt(agent, clock) {
  const anchors = agent?.anchors;
  if (!anchors?.length) return null;
  const from = anchors[clock.beatIndex % anchors.length];
  const to = anchors[(clock.beatIndex + 1) % anchors.length];
  if (!from || !to) return null;
  const stationary = from.placeId === to.placeId;
  const t = stationary ? 0 : clamp01(finite(clock.ease) ?? easeTravel(clock.t));
  return {
    x: from.x + (to.x - from.x) * t,
    y: from.y + (to.y - from.y) * t,
    from,
    to,
    t,
    moving: t > 0,
    stationary,
  };
}

/**
 * The pixel the chip is drawn at: the interpolated recorded point, plus the
 * de-collision offset interpolated between the same two places.
 */
export function chipScreenPoint(agent, clock, projection, offsets) {
  const point = recordedPointAt(agent, clock);
  if (!point || !projection) return null;
  const base = projection.project(point.x, point.y);
  const spread = finite(projection.offsetScale) ?? 1;
  const raw = { from: offsetFor(offsets, agent.id, point.from.placeId), to: offsetFor(offsets, agent.id, point.to.placeId) };
  const from = { x: raw.from.x * spread, y: raw.from.y * spread };
  const to = { x: raw.to.x * spread, y: raw.to.y * spread };
  const x = base.x + from.x + (to.x - from.x) * point.t;
  const y = base.y + from.y + (to.y - from.y) * point.t;
  const origin = projection.project(point.from.x, point.from.y);
  const target = projection.project(point.to.x, point.to.y);
  const startX = origin.x + from.x;
  const startY = origin.y + from.y;
  const destX = target.x + to.x;
  const destY = target.y + to.y;
  return {
    x,
    y,
    offsetX: from.x + (to.x - from.x) * point.t,
    offsetY: from.y + (to.y - from.y) * point.t,
    travelledPx: Math.hypot(x - startX, y - startY),
    destX,
    destY,
    remainingPx: point.stationary ? 0 : Math.hypot(destX - x, destY - y),
    headingDeg: point.moving ? (Math.atan2(y - startY, x - startX) * 180) / Math.PI : 0,
    bearingDeg: point.stationary ? 0 : (Math.atan2(destY - y, destX - x) * 180) / Math.PI,
    point,
  };
}

/**
 * Fit the city's extent to the viewport (affine per axis).
 */
export function fitProjection(bounds, width, height, inset = {}) {
  const top = finite(inset.top) ?? 0;
  const right = finite(inset.right) ?? 0;
  const bottom = finite(inset.bottom) ?? 0;
  const left = finite(inset.left) ?? 0;
  const minX = finite(bounds?.minX) ?? 0;
  const minY = finite(bounds?.minY) ?? 0;
  const spanX = Math.max(1e-9, (finite(bounds?.maxX) ?? 1) - minX);
  const spanY = Math.max(1e-9, (finite(bounds?.maxY) ?? 1) - minY);
  const usableWidth = Math.max(1, width - left - right);
  const usableHeight = Math.max(1, height - top - bottom);
  const scaleX = usableWidth / spanX;
  const scaleY = usableHeight / spanY;
  return {
    minX,
    minY,
    scaleX,
    scaleY,
    left,
    top,
    width,
    height,
    project(x, y) {
      return { x: left + (x - minX) * scaleX, y: top + (y - minY) * scaleY };
    },
  };
}

/**
 * A second camera on the same recorded points.
 */
export function zoomProjection(base, centre, zoom, panel) {
  const factor = Math.max(1e-6, finite(zoom) ?? 1);
  const width = Math.max(1, finite(panel?.width) ?? 1);
  const height = Math.max(1, finite(panel?.height) ?? 1);
  const cx = finite(centre?.x) ?? 0;
  const cy = finite(centre?.y) ?? 0;
  const scaleX = base.scaleX * factor;
  const scaleY = base.scaleY * factor;
  const left = width / 2 - (cx - base.minX) * scaleX;
  const top = height / 2 - (cy - base.minY) * scaleY;
  return {
    minX: base.minX,
    minY: base.minY,
    scaleX,
    scaleY,
    left,
    top,
    width,
    height,
    zoom: factor,
    offsetScale: factor,
    window: {
      minX: cx - width / (2 * scaleX),
      maxX: cx + width / (2 * scaleX),
      minY: cy - height / (2 * scaleY),
      maxY: cy + height / (2 * scaleY),
    },
    project(x, y) {
      return { x: left + (x - base.minX) * scaleX, y: top + (y - base.minY) * scaleY };
    },
  };
}

/**
 * What the detail inset is aimed at, and what falls inside it.
 */
export function detailWindow(crowds = [], places = [], projection, {
  zoom = DETAIL_ZOOM, panel = { width: 0, height: 0 }, anchorRadiusPx = 0,
  bounds = { minX: NaN, minY: NaN, maxX: NaN, maxY: NaN },
} = {}) {
  const busiest = [...crowds].sort((left, right) => right.peak - left.peak)[0];
  const box = panel || { width: 0, height: 0 };
  if (!busiest || !projection || !(box.width > 0) || !(box.height > 0)) return null;
  const halfX = box.width / (2 * projection.scaleX * zoom);
  const halfY = box.height / (2 * projection.scaleY * zoom);
  const slide = (value, min, max, half) => {
    if (!Number.isFinite(min) || !Number.isFinite(max) || max - min <= half * 2) return value;
    return Math.min(max - half, Math.max(min + half, value));
  };
  const discX = anchorRadiusPx / projection.scaleX;
  const discY = anchorRadiusPx / projection.scaleY;
  const pin = (value, centrePoint, room) => (room <= 0
    ? centrePoint
    : Math.min(centrePoint + room, Math.max(centrePoint - room, value)));
  const centre = {
    x: pin(slide(busiest.x, finite(bounds?.minX), finite(bounds?.maxX), halfX),
      busiest.x, halfX - discX),
    y: pin(slide(busiest.y, finite(bounds?.minY), finite(bounds?.maxY), halfY),
      busiest.y, halfY - discY),
  };
  const camera = zoomProjection(projection, centre, zoom, box);
  const inside = item => item.x >= camera.window.minX && item.x <= camera.window.maxX
    && item.y >= camera.window.minY && item.y <= camera.window.maxY;
  const held = places.filter(inside);
  return {
    camera,
    zoom,
    centre,
    anchor: busiest,
    places: held,
    crowds: crowds.filter(crowd => inside(crowd) && crowd.peak >= CROWD_MIN),
    headcount: DAY_SLOTS.map(slot => crowds
      .filter(inside)
      .reduce((total, crowd) => total + (crowd.slots?.[slot] ?? 0), 0)),
  };
}

/**
 * Which of the chips on screen are between two places at this instant.
 */
export function liveCounts(agents = [], clock) {
  const counts = { inTransit: 0, atPlace: 0, arrived: 0, held: 0 };
  if (!clock) return counts;
  const eased = clamp01(finite(clock.ease) ?? easeTravel(clock.t));
  const fromIndex = clock.beatIndex ?? 0;
  const toIndex = clock.nextIndex ?? (fromIndex + 1);
  for (const agent of agents) {
    const anchors = agent?.anchors;
    if (!anchors?.length) continue;
    const from = anchors[fromIndex % anchors.length];
    const to = anchors[toIndex % anchors.length];
    if (!from || !to) continue;
    if (!from.recorded || !to.recorded) counts.held += 1;
    if (from.placeId === to.placeId) { counts.atPlace += 1; continue; }
    if (eased >= 1) { counts.atPlace += 1; counts.arrived += 1; continue; }
    if (eased <= 0) { counts.atPlace += 1; continue; }
    counts.inTransit += 1;
  }
  return counts;
}
