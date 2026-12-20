/**
 * Shared deterministic 2.5D isometric city layout, boulevard road graph,
 * and purposeful citizen locomotion engine for the Living Civilization Map.
 *
 * Single source of truth for BOTH rendering (streets, blocks, canal, park,
 * building footprints) AND citizen navigation so agents always walk drawn
 * streets and pause naturally at real venues instead of endlessly orbiting.
 */

export type IsoPoint = { x: number; y: number };
export type GridPoint = { gx: number; gy: number };

export const MAP_VIEW_W = 1120;
export const MAP_VIEW_H = 590;

// Isometric projection mathematically centered so grid (0.4..13.6, 0.4..10.95)
// fills x ∈ [74, 1047] (center = 560) and y ∈ [69, 581] (center = 325) with zero void!
export const ISO_ORIGIN_X = 506;
export const ISO_ORIGIN_Y = 52;
export const ISO_TILE_W = 41;
export const ISO_TILE_H = 21.5;

export function isoProject(gx: number, gy: number, gz = 0): IsoPoint {
  return {
    x: ISO_ORIGIN_X + (gx - gy) * ISO_TILE_W,
    y: ISO_ORIGIN_Y + (gx + gy) * ISO_TILE_H - gz,
  };
}

export function isoRectPolygon(
  gx: number,
  gy: number,
  w: number,
  d: number,
  gz = 0,
): string {
  const p0 = isoProject(gx, gy, gz);
  const p1 = isoProject(gx + w, gy, gz);
  const p2 = isoProject(gx + w, gy + d, gz);
  const p3 = isoProject(gx, gy + d, gz);
  return `${p0.x.toFixed(1)},${p0.y.toFixed(1)} ${p1.x.toFixed(1)},${p1.y.toFixed(1)} ${p2.x.toFixed(1)},${p2.y.toFixed(1)} ${p3.x.toFixed(1)},${p3.y.toFixed(1)}`;
}

// Explicit boulevard axes — roads are rendered AND routed from these exact coordinates.
export const ROAD_X = [1.0, 5.0, 9.0, 13.0] as const;
export const ROAD_Y = [1.0, 5.0, 9.0] as const;
export const ROAD_HALF_WIDTH = 0.36;

export const CITY_GRID_MIN_X = 0.4;
export const CITY_GRID_MAX_X = 13.6;
export const CITY_GRID_MIN_Y = 0.4;
export const CITY_GRID_MAX_Y = 9.6;

// Central Founders Civic Park & Fountain Plaza (occupies the center block around gx=7, gy=3..5).
export const PARK_PLAZA_CENTER: GridPoint = { gx: 7.0, gy: 3.1 };

export type LotSlot = {
  id: string;
  gx: number;
  gy: number;
  w: number;
  d: number;
  /** Safe outdoor sidewalk waypoint strictly on an adjacent boulevard. */
  entrance: GridPoint;
  district: "civic" | "commercial" | "industrial" | "residential";
  preferredTypes: string[];
};

/**
 * 20 carefully spaced, non-overlapping building lots strictly inside the 6 city blocks
 * defined by ROAD_X = [1, 5, 9, 13] and ROAD_Y = [1, 5, 9].
 * Every entrance sits directly on a ROAD_X or ROAD_Y centerline so street paths
 * never clip through any building footprint!
 */
export const CITY_LOT_SLOTS: LotSlot[] = [
  // Civic & Academic Block (center-north, gx 5.55..8.45, gy 1.55..4.45) — leaves south side open for Park Plaza
  { id: "civic-nw", gx: 5.58, gy: 1.58, w: 1.25, d: 1.05, entrance: { gx: 6.2, gy: 1.0 }, district: "civic", preferredTypes: ["university"] },
  { id: "civic-ne", gx: 7.18, gy: 1.58, w: 1.25, d: 1.05, entrance: { gx: 7.8, gy: 1.0 }, district: "civic", preferredTypes: ["hospital"] },
  { id: "civic-sw", gx: 5.58, gy: 3.45, w: 1.15, d: 0.95, entrance: { gx: 5.0, gy: 3.9 }, district: "civic", preferredTypes: ["public_commons", "civic_hall"] },
  { id: "civic-se", gx: 7.25, gy: 3.45, w: 1.15, d: 0.95, entrance: { gx: 9.0, gy: 3.9 }, district: "civic", preferredTypes: ["licensing_office", "courthouse"] },

  // Northwest Commercial & Media Block (gx 1.55..4.45, gy 1.55..4.45)
  { id: "nw-1", gx: 1.62, gy: 1.62, w: 1.12, d: 1.02, entrance: { gx: 2.18, gy: 1.0 }, district: "commercial", preferredTypes: ["retail", "food"] },
  { id: "nw-2", gx: 3.22, gy: 1.62, w: 1.12, d: 1.02, entrance: { gx: 3.78, gy: 1.0 }, district: "commercial", preferredTypes: ["media_house", "office", "firm_workplace"] },
  { id: "nw-3", gx: 1.62, gy: 3.28, w: 1.12, d: 1.02, entrance: { gx: 1.0, gy: 3.78 }, district: "commercial", preferredTypes: ["retail", "food"] },
  { id: "nw-4", gx: 3.22, gy: 3.28, w: 1.12, d: 1.02, entrance: { gx: 5.0, gy: 3.78 }, district: "commercial", preferredTypes: ["office", "firm_workplace"] },

  // Northeast Industrial & Tech Skyline Block (gx 9.55..12.45, gy 1.55..4.45)
  { id: "ne-1", gx: 9.62, gy: 1.62, w: 1.12, d: 1.02, entrance: { gx: 10.18, gy: 1.0 }, district: "industrial", preferredTypes: ["office", "firm_workplace"] },
  { id: "ne-2", gx: 11.22, gy: 1.62, w: 1.12, d: 1.02, entrance: { gx: 11.78, gy: 1.0 }, district: "industrial", preferredTypes: ["firm_workplace", "factory"] },
  { id: "ne-3", gx: 9.62, gy: 3.28, w: 1.12, d: 1.02, entrance: { gx: 9.0, gy: 3.78 }, district: "industrial", preferredTypes: ["office", "retail", "firm_workplace"] },
  { id: "ne-4", gx: 11.22, gy: 3.28, w: 1.12, d: 1.02, entrance: { gx: 13.0, gy: 3.78 }, district: "industrial", preferredTypes: ["firm_workplace", "factory"] },

  // Southwest Residential Quarter (gx 1.55..4.45, gy 5.55..8.45)
  { id: "sw-1", gx: 1.62, gy: 5.62, w: 1.12, d: 1.05, entrance: { gx: 2.18, gy: 5.0 }, district: "residential", preferredTypes: ["residential_district", "housing"] },
  { id: "sw-2", gx: 3.22, gy: 5.62, w: 1.12, d: 1.05, entrance: { gx: 3.78, gy: 5.0 }, district: "residential", preferredTypes: ["residential_district", "housing"] },
  { id: "sw-3", gx: 1.62, gy: 7.26, w: 1.12, d: 1.05, entrance: { gx: 2.18, gy: 9.0 }, district: "residential", preferredTypes: ["residential_district", "housing"] },
  { id: "sw-4", gx: 3.22, gy: 7.26, w: 1.12, d: 1.05, entrance: { gx: 3.78, gy: 9.0 }, district: "residential", preferredTypes: ["residential_district", "housing"] },

  // South-Central Waterfront Commerce & Exchange Block (gx 5.55..8.45, gy 5.55..8.45)
  { id: "sc-1", gx: 5.62, gy: 5.62, w: 1.15, d: 1.05, entrance: { gx: 6.2, gy: 5.0 }, district: "commercial", preferredTypes: ["office", "bank", "firm_workplace"] },
  { id: "sc-2", gx: 7.22, gy: 5.62, w: 1.15, d: 1.05, entrance: { gx: 7.8, gy: 5.0 }, district: "commercial", preferredTypes: ["office", "retail", "firm_workplace"] },
  { id: "sc-3", gx: 5.62, gy: 7.26, w: 1.15, d: 1.05, entrance: { gx: 6.2, gy: 9.0 }, district: "commercial", preferredTypes: ["firm_workplace", "retail"] },
  { id: "sc-4", gx: 7.22, gy: 7.26, w: 1.15, d: 1.05, entrance: { gx: 7.8, gy: 9.0 }, district: "commercial", preferredTypes: ["firm_workplace", "office"] },

  // Southeast Riverfront Quarter (gx 9.55..12.45, gy 5.55..8.45)
  { id: "se-1", gx: 9.62, gy: 5.62, w: 1.12, d: 1.05, entrance: { gx: 10.18, gy: 5.0 }, district: "commercial", preferredTypes: ["firm_workplace", "retail", "office"] },
  { id: "se-2", gx: 11.22, gy: 5.62, w: 1.12, d: 1.05, entrance: { gx: 11.78, gy: 5.0 }, district: "industrial", preferredTypes: ["firm_workplace", "factory"] },
  { id: "se-3", gx: 9.62, gy: 7.26, w: 1.12, d: 1.05, entrance: { gx: 10.18, gy: 9.0 }, district: "commercial", preferredTypes: ["firm_workplace", "office"] },
  { id: "se-4", gx: 11.22, gy: 7.26, w: 1.12, d: 1.05, entrance: { gx: 11.78, gy: 9.0 }, district: "residential", preferredTypes: ["residential_district", "housing"] },
];

export type PlacedBuilding<T> = {
  data: T;
  lot: LotSlot;
  center: GridPoint;
  screenCenter: IsoPoint;
  heightPx: number;
  depthKey: number;
};

export type BuildingLike = {
  id: string;
  place_id: number | null;
  building_type: string;
  firm_status?: string | null;
  is_university?: boolean;
  last_price_cents?: number | null;
  zone_key: string;
};

function buildingHeightPx(b: BuildingLike): number {
  const t = b.building_type.toLowerCase();
  if (b.is_university || t === "university") return 46;
  if (t === "hospital") return 42;
  if (t === "courthouse" || t === "civic_hall" || t === "licensing_office") return 34;
  if (t === "public_commons") return 10;
  if (t === "residential_district" || t === "housing") return 22;
  if (b.firm_status === "listed") return 56;
  if (b.firm_status === "bankrupt") return 24;
  if (t === "retail") return 26;
  if (t === "media_house") return 44;
  return 34;
}

/**
 * Deterministically assign every building in the active city to a dedicated
 * non-overlapping urban block lot, prioritizing semantic district fit
 * (civic core, market square, skyline, residential townhouses).
 */
export function assignBuildingsToLots<T extends BuildingLike>(
  buildings: T[],
): {
  placed: PlacedBuilding<T>[];
  byPlaceId: Map<number, PlacedBuilding<T>>;
  byId: Map<string, PlacedBuilding<T>>;
} {
  const used = new Set<string>();
  const placed: PlacedBuilding<T>[] = [];
  const byPlaceId = new Map<number, PlacedBuilding<T>>();
  const byId = new Map<string, PlacedBuilding<T>>();

  // Sort high-profile landmarks first so they claim their architectural centerpiece lots.
  const priority = (b: T): number => {
    if (b.is_university || b.building_type === "university") return 0;
    if (b.building_type === "hospital") return 1;
    if (b.building_type === "public_commons") return 2;
    if (b.building_type === "licensing_office" || b.building_type === "courthouse" || b.building_type === "civic_hall") return 3;
    if (b.firm_status === "listed") return 4;
    if (b.firm_status === "bankrupt") return 5;
    if (b.building_type === "residential_district" || b.building_type === "housing") return 6;
    return 7;
  };
  const ordered = [...buildings].sort((a, b) => priority(a) - priority(b) || a.id.localeCompare(b.id));

  for (const b of ordered) {
    const typeKey = b.is_university ? "university" : b.building_type.toLowerCase();
    // 1. Exact preferred type match on an unused lot
    let slot = CITY_LOT_SLOTS.find(s => !used.has(s.id) && s.preferredTypes.includes(typeKey));
    // 2. Listed towers prefer the waterfront commercial / exchange block
    if (!slot && b.firm_status === "listed") {
      slot = CITY_LOT_SLOTS.find(s => !used.has(s.id) && s.district === "commercial");
    }
    // 3. Matching district fallback
    if (!slot) {
      const targetDistrict =
        b.zone_key === "residential"
          ? "residential"
          : b.zone_key === "civic"
            ? "civic"
            : "commercial";
      slot = CITY_LOT_SLOTS.find(s => !used.has(s.id) && s.district === targetDistrict);
    }
    // 4. Any free lot
    if (!slot) {
      slot = CITY_LOT_SLOTS.find(s => !used.has(s.id));
    }
    if (!slot) continue;
    used.add(slot.id);
    const center = { gx: slot.gx + slot.w / 2, gy: slot.gy + slot.d / 2 };
    const pb: PlacedBuilding<T> = {
      data: b,
      lot: slot,
      center,
      screenCenter: isoProject(center.gx, center.gy),
      heightPx: buildingHeightPx(b),
      depthKey: center.gx + center.gy,
    };
    placed.push(pb);
    if (b.place_id !== null) byPlaceId.set(b.place_id, pb);
    byId.set(b.id, pb);
  }

  // Painter's algorithm sort: back-to-front by isometric depth (gx + gy).
  placed.sort((a, b) => a.depthKey - b.depthKey);
  return { placed, byPlaceId, byId };
}

/** Snap an arbitrary point onto the nearest road centerline (preserving axis). */
function nearestRoadX(gx: number): number {
  let best: number = ROAD_X[0];
  for (const rx of ROAD_X) {
    if (Math.abs(rx - gx) < Math.abs(best - gx)) best = rx;
  }
  return best;
}

function nearestRoadY(gy: number): number {
  let best: number = ROAD_Y[0];
  for (const ry of ROAD_Y) {
    if (Math.abs(ry - gy) < Math.abs(best - gy)) best = ry;
  }
  return best;
}

/**
 * Deterministic street-following polyline from `from` to `to` staying strictly
 * on the drawn boulevard grid (ROAD_X × ROAD_Y). Zero diagonal building crossings!
 */
export function shortestStreetPath(from: GridPoint, to: GridPoint): GridPoint[] {
  const onH = (p: GridPoint) => ROAD_Y.some(ry => Math.abs(p.gy - ry) < 0.05);
  const onV = (p: GridPoint) => ROAD_X.some(rx => Math.abs(p.gx - rx) < 0.05);

  const pts: GridPoint[] = [from];
  const pushUnique = (pt: GridPoint) => {
    const prev = pts[pts.length - 1];
    if (Math.hypot(prev.gx - pt.gx, prev.gy - pt.gy) > 0.02) {
      pts.push(pt);
    }
  };

  if (Math.abs(from.gx - to.gx) < 0.05 && onV(from)) {
    pushUnique(to);
    return pts;
  }
  if (Math.abs(from.gy - to.gy) < 0.05 && onH(from)) {
    pushUnique(to);
    return pts;
  }

  // Pick shortest corner path via drawn intersections.
  const sx = onV(from) ? from.gx : nearestRoadX(from.gx);
  const sy = onH(from) ? from.gy : nearestRoadY(from.gy);
  const tx = onV(to) ? to.gx : nearestRoadX(to.gx);
  const ty = onH(to) ? to.gy : nearestRoadY(to.gy);

  if (onH(from) && onH(to)) {
    // Choose vertical road minimizing horizontal travel.
    let bestRx: number = ROAD_X[0];
    let bestDist = Infinity;
    for (const rx of ROAD_X) {
      const d = Math.abs(from.gx - rx) + Math.abs(rx - to.gx);
      if (d < bestDist) {
        bestDist = d;
        bestRx = rx;
      }
    }
    pushUnique({ gx: bestRx, gy: from.gy });
    pushUnique({ gx: bestRx, gy: to.gy });
    pushUnique(to);
    return pts;
  }

  if (onV(from) && onV(to)) {
    let bestRy: number = ROAD_Y[0];
    let bestDist = Infinity;
    for (const ry of ROAD_Y) {
      const d = Math.abs(from.gy - ry) + Math.abs(ry - to.gy);
      if (d < bestDist) {
        bestDist = d;
        bestRy = ry;
      }
    }
    pushUnique({ gx: from.gx, gy: bestRy });
    pushUnique({ gx: to.gx, gy: bestRy });
    pushUnique(to);
    return pts;
  }

  // General case: exit start onto nearest intersection -> travel along roads -> enter target street.
  if (onH(from)) {
    pushUnique({ gx: tx, gy: sy });
    pushUnique(to);
  } else if (onV(from)) {
    pushUnique({ gx: sx, gy: ty });
    pushUnique(to);
  } else {
    pushUnique({ gx: sx, gy: sy });
    pushUnique({ gx: tx, gy: sy });
    pushUnique({ gx: tx, gy: ty });
    pushUnique(to);
  }
  return pts;
}

export function samplePolyline(path: GridPoint[], t: number): { point: GridPoint; moving: boolean; facing: -1 | 1 } {
  if (path.length === 0) return { point: PARK_PLAZA_CENTER, moving: false, facing: 1 };
  if (path.length === 1) return { point: path[0], moving: false, facing: 1 };
  const clamped = Math.max(0, Math.min(1, t));
  let total = 0;
  const segs: number[] = [];
  for (let i = 1; i < path.length; i++) {
    const len = Math.hypot(path[i].gx - path[i - 1].gx, path[i].gy - path[i - 1].gy);
    segs.push(len);
    total += len;
  }
  if (total < 0.001) return { point: path[0], moving: false, facing: 1 };
  let target = clamped * total;
  for (let i = 0; i < segs.length; i++) {
    if (target <= segs[i] || i === segs.length - 1) {
      const ratio = segs[i] > 0.001 ? target / segs[i] : 0;
      const a = path[i];
      const b = path[i + 1];
      const pt = { gx: a.gx + (b.gx - a.gx) * ratio, gy: a.gy + (b.gy - a.gy) * ratio };
      const sx = isoProject(b.gx, b.gy).x - isoProject(a.gx, a.gy).x;
      return { point: pt, moving: true, facing: sx < 0 ? -1 : 1 };
    }
    target -= segs[i];
  }
  return { point: path[path.length - 1], moving: false, facing: 1 };
}

/** Deterministic pseudo-random offset in [0, 1) keyed by integer ID. */
export function stableUnit(id: number, salt = 0): number {
  const x = Math.sin(id * 12.9898 + salt * 78.233) * 43758.5453;
  return x - Math.floor(x);
}

/** Subtle street sidewalk jitter so multiple workers at one building stand naturally in a small cluster. */
export function entranceStandPoint(entrance: GridPoint, citizenId: number): GridPoint {
  const onH = ROAD_Y.some(ry => Math.abs(entrance.gy - ry) < 0.05);
  const spread = (stableUnit(citizenId, 3) - 0.5) * 0.62;
  const side = (citizenId % 2 === 0 ? 1 : -1) * 0.14;
  return onH
    ? { gx: entrance.gx + spread, gy: entrance.gy + side }
    : { gx: entrance.gx + side, gy: entrance.gy + spread };
}

/** Concise, collision-free label for isometric map buildings at default zoom. */
export function shortBuildingLabel(rawName: string, buildingType: string, isUniversity?: boolean): string {
  if (isUniversity || buildingType === "university") return "Foundersburg U.";
  if (buildingType === "hospital") return "Hospital";
  if (buildingType === "public_commons") return "Civic Park";
  if (buildingType === "licensing_office") return "Permit Office";
  const cleaned = String(rawName || "")
    .replace(/\s+Workplace$/i, "")
    .replace(/^Foundersburg\s+/i, "")
    .replace(/^Manufacturing\s+/i, "Mfg ")
    .replace(/^Services\s+/i, "Svc ")
    .replace(/^Residential District\s*/i, "Homes ")
    .trim();
  return cleaned.length > 16 ? `${cleaned.slice(0, 15)}…` : cleaned || "Building";
}

/** Lane-offset street vehicles that glide smoothly along drawn boulevards. */
export type StreetVehicleSpec = {
  id: string;
  axis: "x" | "y";
  road: number;
  laneOffset: number;
  direction: 1 | -1;
  speed: number;
  offset: number;
  kind: "sedan" | "shuttle" | "van";
};

export const STREET_VEHICLES: StreetVehicleSpec[] = [
  { id: "v1", axis: "y", road: 1.0, laneOffset: 0.14, direction: 1, speed: 0.068, offset: 0.1, kind: "sedan" },
  { id: "v2", axis: "y", road: 5.0, laneOffset: -0.14, direction: -1, speed: 0.056, offset: 0.42, kind: "shuttle" },
  { id: "v3", axis: "y", road: 9.0, laneOffset: 0.14, direction: 1, speed: 0.062, offset: 0.72, kind: "van" },
  { id: "v4", axis: "x", road: 5.0, laneOffset: -0.14, direction: 1, speed: 0.052, offset: 0.28, kind: "sedan" },
  { id: "v5", axis: "x", road: 9.0, laneOffset: 0.14, direction: -1, speed: 0.064, offset: 0.65, kind: "shuttle" },
];

export function computeVehiclePosition(v: StreetVehicleSpec, animSec: number): { point: GridPoint; facing: "x" | "y" } {
  const phase = (animSec * v.speed + v.offset) % 1;
  const u = v.direction === 1 ? phase : 1 - phase;
  if (v.axis === "y") {
    const gx = CITY_GRID_MIN_X + 0.15 + u * (CITY_GRID_MAX_X - CITY_GRID_MIN_X - 0.3);
    return { point: { gx, gy: v.road + v.laneOffset }, facing: "x" };
  }
  const gy = CITY_GRID_MIN_Y + 0.15 + u * (CITY_GRID_MAX_Y - CITY_GRID_MIN_Y - 0.3);
  return { point: { gx: v.road + v.laneOffset, gy }, facing: "y" };
}

/** Named scenic gathering spots in Founders Civic Park for conversing citizen pairs. */
export const CONVERSATION_SPOTS: Array<{ gx: number; gy: number }> = [
  { gx: 6.45, gy: 3.05 },
  { gx: 7.55, gy: 3.05 },
  { gx: 7.0, gy: 2.78 },
  { gx: 7.0, gy: 4.18 },
  { gx: 5.0, gy: 2.8 },
  { gx: 9.0, gy: 2.8 },
  { gx: 5.0, gy: 6.8 },
  { gx: 9.0, gy: 6.8 },
];

export type CitizenMotionFrame = {
  id: number;
  point: GridPoint;
  screen: IsoPoint;
  moving: boolean;
  facing: -1 | 1;
  stride: number;
  conversing: boolean;
  phaseLabel: "talking" | "at_venue" | "commuting" | "home";
};

/**
 * Compute one citizen's current position and posture:
 * - Active conversation participants stand calmly facing each other!
 * - Other citizens spend ~74% of their day stationed naturally at their real
 *   workplace/university/home entrance, and ~26% walking strictly along drawn roads.
 */
export function computeCitizenMotion<T extends BuildingLike>(
  citizen: {
    id: number;
    current_place_id?: number | null;
    work_place_id?: number | null;
    home_place_id?: number | null;
  },
  byPlaceId: Map<number, PlacedBuilding<T>>,
  conversationAnchor: { point: GridPoint; facing: -1 | 1 } | undefined,
  animSec: number,
  motionEnabled: boolean,
): CitizenMotionFrame {
  if (conversationAnchor) {
    const screen = isoProject(conversationAnchor.point.gx, conversationAnchor.point.gy);
    return {
      id: citizen.id,
      point: conversationAnchor.point,
      screen,
      moving: false,
      facing: conversationAnchor.facing,
      stride: 0,
      conversing: true,
      phaseLabel: "talking",
    };
  }

  const fallbackEntrance = { gx: 7.0, gy: 5.0 };
  const workBuilding =
    (citizen.current_place_id != null ? byPlaceId.get(citizen.current_place_id) : undefined)
    ?? (citizen.work_place_id != null ? byPlaceId.get(citizen.work_place_id) : undefined);
  const homeBuilding =
    citizen.home_place_id != null ? byPlaceId.get(citizen.home_place_id) : undefined;

  const workPt = entranceStandPoint(workBuilding?.lot.entrance ?? fallbackEntrance, citizen.id);
  const homePt = entranceStandPoint(homeBuilding?.lot.entrance ?? { gx: 3.1, gy: 5.0 }, citizen.id + 17);

  if (!motionEnabled || Math.hypot(workPt.gx - homePt.gx, workPt.gy - homePt.gy) < 0.25) {
    return {
      id: citizen.id,
      point: workPt,
      screen: isoProject(workPt.gx, workPt.gy),
      moving: false,
      facing: citizen.id % 2 === 0 ? 1 : -1,
      stride: 0,
      conversing: false,
      phaseLabel: "at_venue",
    };
  }

  // Personal 38-second day cycle: long calm dwell times at work & home, brief purposeful walks.
  const cycleSec = 38 + (citizen.id % 9) * 2.5;
  const phase = ((animSec / cycleSec) + stableUnit(citizen.id, 11)) % 1;

  if (phase < 0.56) {
    return {
      id: citizen.id,
      point: workPt,
      screen: isoProject(workPt.gx, workPt.gy),
      moving: false,
      facing: citizen.id % 2 === 0 ? 1 : -1,
      stride: 0,
      conversing: false,
      phaseLabel: "at_venue",
    };
  }
  if (phase < 0.72) {
    const t = (phase - 0.56) / 0.16;
    const roadStart = workBuilding?.lot.entrance ?? fallbackEntrance;
    const roadEnd = homeBuilding?.lot.entrance ?? { gx: 3.1, gy: 5.0 };
    const sample = samplePolyline(shortestStreetPath(roadStart, roadEnd), t);
    return {
      id: citizen.id,
      point: sample.point,
      screen: isoProject(sample.point.gx, sample.point.gy),
      moving: true,
      facing: sample.facing,
      stride: Math.sin(animSec * 9.5 + citizen.id),
      conversing: false,
      phaseLabel: "commuting",
    };
  }
  if (phase < 0.86) {
    return {
      id: citizen.id,
      point: homePt,
      screen: isoProject(homePt.gx, homePt.gy),
      moving: false,
      facing: citizen.id % 2 === 0 ? -1 : 1,
      stride: 0,
      conversing: false,
      phaseLabel: "home",
    };
  }
  const t = (phase - 0.86) / 0.14;
  const roadStart = homeBuilding?.lot.entrance ?? { gx: 3.1, gy: 5.0 };
  const roadEnd = workBuilding?.lot.entrance ?? fallbackEntrance;
  const sample = samplePolyline(shortestStreetPath(roadStart, roadEnd), t);
  return {
    id: citizen.id,
    point: sample.point,
    screen: isoProject(sample.point.gx, sample.point.gy),
    moving: true,
    facing: sample.facing,
    stride: Math.sin(animSec * 9.5 + citizen.id),
    conversing: false,
    phaseLabel: "commuting",
  };
}
