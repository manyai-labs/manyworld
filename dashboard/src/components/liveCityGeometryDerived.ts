import {
  CROWD_MIN,
  DAY_SLOTS,
  MAX_DECOLLISION_RADIUS_PX,
  convexHull,
  hullPath,
  platePosition,
} from "../lib/liveCity.js";
import { humanize } from "../ui";
import {
  CHROME_INSET,
  DETAIL_PANEL,
  HULL_PAD_PX,
  PLATE_GAP_PX,
  type AnonMark,
  type AnonymousGroup,
  type Bounds,
  type CityAgent,
  type CityPlace,
  type CityRegion,
  type CorridorLine,
  type Crowd,
  type CrowdMark,
  type Detail,
  type DetailCrowdMark,
  type DetailSlot,
  type Disc,
  type GraticuleLines,
  type Offset,
  type Plan,
  type Projection,
  type TerritoryMark,
} from "./liveCityTypes";

export function computeDetailSlot(
  cameraActive: boolean,
  projection: Projection | null,
  places: CityPlace[],
  agents: CityAgent[],
  width: number,
  height: number,
): DetailSlot | null {
  if (cameraActive || !projection || !places.length || width < 1180) return null;
  const points = [
    ...places.map(place => projection.project(place.x, place.y)),
    ...agents.flatMap(agent => agent.anchors.map(
      anchor => projection.project(anchor.x, anchor.y))),
  ];
  const { width: panelW, height: panelH, margin, footClearance } = DETAIL_PANEL;
  const top = height - footClearance - panelH;
  const clearance = MAX_DECOLLISION_RADIUS_PX + 14;
  const candidates = [
    { key: "left", left: margin, top },
    { key: "right", left: width - margin - panelW, top },
  ];
  for (const candidate of candidates) {
    if (candidate.top < CHROME_INSET.top || candidate.left < 0) continue;
    if (candidate.left + panelW > width - CHROME_INSET.right) continue;
    if (candidate.top + panelH > height - CHROME_INSET.bottom) continue;
    const busy = points.some(point =>
      point.x > candidate.left - clearance && point.x < candidate.left + panelW + clearance
      && point.y > candidate.top - clearance && point.y < candidate.top + panelH + clearance);
    if (!busy) return candidate;
  }
  return null;
}

export function buildTerritories(
  regions: CityRegion[],
  places: CityPlace[],
  projection: Projection | null,
  height: number,
): TerritoryMark[] {
  if (!projection) return [];
  return regions.flatMap(region => {
    const own = places.filter(place => place.regionId === region.id);
    const hull = (convexHull(own) as { x: number; y: number }[])
      .map(point => projection.project(point.x, point.y));
    const centre = hull.length
      ? {
        x: hull.reduce((sum, point) => sum + point.x, 0) / hull.length,
        y: hull.reduce((sum, point) => sum + point.y, 0) / hull.length,
      }
      : projection.project(region.x, region.y);
    const label = platePosition(hull, centre, { gap: PLATE_GAP_PX, height }) as
      { x: number; y: number; below: boolean } | null;
    if (!label) return [];
    return [{
      region,
      places: own.length,
      path: hullPath(hull, { pad: HULL_PAD_PX }) as string,
      centre,
      label: { x: label.x, y: label.y },
      below: label.below,
    }];
  });
}

export function buildGraticule(projection: Projection | null, bounds: Bounds): GraticuleLines {
  if (!projection) return { vertical: [], horizontal: [] };
  const step = 0.1;
  const lines = (min: number, max: number) => {
    const out: number[] = [];
    for (let value = Math.ceil(min / step) * step; value < max; value += step) {
      out.push(Number(value.toFixed(2)));
    }
    return out;
  };
  return {
    vertical: lines(bounds.minX, bounds.maxX)
      .map(value => ({ value, x: projection.project(value, 0).x })),
    horizontal: lines(bounds.minY, bounds.maxY)
      .map(value => ({ value, y: projection.project(0, value).y })),
  };
}

export function buildCrowdMarks(
  crowds: Crowd[],
  regions: CityRegion[],
  discs: Map<string, Disc>,
  projection: Projection | null,
): CrowdMark[] {
  if (!projection) return [];
  const marks: CrowdMark[] = [];
  const prefixes = regions.map(region => region.name);
  const shorten = (name: string | null) => {
    if (!name) return null;
    for (const prefix of prefixes) {
      if (name.startsWith(`${prefix} `)) {
        return name.slice(prefix.length + 1).replace(/^Residential /, "");
      }
    }
    return name;
  };
  for (const crowd of crowds) {
    const disc = discs.get(String(crowd.placeId));
    const point = projection.project(crowd.x, crowd.y);
    DAY_SLOTS.forEach((slot, slotIndex) => {
      const headcount = crowd.slots[slot] ?? 0;
      if (headcount < CROWD_MIN) return;
      marks.push({
        key: `${crowd.placeId}:${slotIndex}`,
        slotIndex,
        slot,
        count: headcount,
        x: point.x,
        y: point.y,
        radius: Math.max(11, (disc?.radius ?? 0) + 7),
        name: crowd.name,
        short: shorten(crowd.name),
      });
    });
  }
  return marks;
}

export function buildAnonMarks(
  anonymous: AnonymousGroup[],
  projection: Projection | null,
): AnonMark[] {
  if (!projection) return [];
  const marks: AnonMark[] = [];
  for (const group of anonymous) {
    const point = projection.project(group.x, group.y);
    DAY_SLOTS.forEach((slot, slotIndex) => {
      const occupancy = group.slots?.[slot] ?? 0;
      if (occupancy <= 0) return;
      marks.push({
        key: `${group.placeId}:${slotIndex}`,
        slotIndex,
        occupancy,
        x: point.x,
        y: point.y,
        name: group.placeName || humanize(group.placeKind),
      });
    });
  }
  return marks;
}

export function buildDetailCrowdMarks(
  detail: Detail | null,
  discs: Map<string, Disc>,
  crowdMarks: CrowdMark[],
): DetailCrowdMark[] {
  if (!detail) return [];
  const marks: DetailCrowdMark[] = [];
  for (const crowd of detail.crowds) {
    const disc = discs.get(String(crowd.placeId));
    const point = detail.camera.project(crowd.x, crowd.y);
    DAY_SLOTS.forEach((slot, slotIndex) => {
      const headcount = crowd.slots[slot] ?? 0;
      if (headcount < CROWD_MIN) return;
      const source = crowdMarks.find(mark => mark.key === `${crowd.placeId}:${slotIndex}`);
      marks.push({
        key: `${crowd.placeId}:${slotIndex}`,
        slotIndex,
        count: headcount,
        x: point.x,
        y: point.y,
        radius: Math.max(13, (disc?.radius ?? 0) * detail.zoom + 9),
        short: source?.short ?? null,
      });
    });
  }
  return marks;
}

export function buildCorridors(
  projection: Projection | null,
  agents: CityAgent[],
  offsets: Map<string, Offset>,
  legs: Plan["legs"],
  legIndex: number,
): CorridorLine[] {
  if (!projection) return [];
  const from = legs[legIndex]?.fromIndex ?? 0;
  const to = legs[legIndex]?.toIndex ?? 1;
  return agents.flatMap(agent => {
    if (!agent.longHaul) return [];
    const start = agent.anchors[from];
    const end = agent.anchors[to];
    if (!start || !end || start.placeId === end.placeId) return [];
    const a = projection.project(start.x, start.y);
    const b = projection.project(end.x, end.y);
    const offA = offsets.get(`${agent.id}@${start.placeId}`);
    const offB = offsets.get(`${agent.id}@${end.placeId}`);
    return [{
      id: agent.id,
      x1: a.x + (offA?.x ?? 0), y1: a.y + (offA?.y ?? 0),
      x2: b.x + (offB?.x ?? 0), y2: b.y + (offB?.y ?? 0),
    }];
  });
}
