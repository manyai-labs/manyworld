/**
 * Building lot assignment, density scaling, street pathfinding, and sidewalk helpers
 * for the Living Civilization Map.
 */

import { DEFAULT_CITY_GRID } from "./cityIsoGrid.js";

export function residentialTier(b, avgPerResBlock = 0) {
  const density = Math.max(b.occupant_count ?? 0, avgPerResBlock);
  if (density >= 55) return "highrise";
  if (density >= 30) return "apartment";
  if (density >= 15) return "townhouse";
  return "cottage";
}

function residentialBaseHeight(tier) {
  if (tier === "highrise") return 48;
  if (tier === "apartment") return 38;
  if (tier === "townhouse") return 28;
  return 20;
}

export function isResidentialBuilding(b) {
  const t = b.building_type.toLowerCase();
  return t === "residential_district" || t === "housing";
}

export function buildingHeightPx(b, avgPerResBlock = 0) {
  const t = b.building_type.toLowerCase();
  let fullHeight;
  if (b.is_university || t === "university") fullHeight = 46;
  else if (t === "hospital") fullHeight = 42;
  else if (t === "courthouse" || t === "civic_hall" || t === "licensing_office") fullHeight = 34;
  else if (t === "public_commons") fullHeight = 10;
  else if (isResidentialBuilding(b)) fullHeight = residentialBaseHeight(residentialTier(b, avgPerResBlock));
  else if (b.firm_status === "listed") fullHeight = 56;
  else if (b.firm_status === "bankrupt") fullHeight = 24;
  else if (t === "retail") fullHeight = 26;
  else if (t === "media_house") fullHeight = 44;
  else fullHeight = 34;

  if (b.status === "building") {
    const raw = typeof b.construction_progress === "number" ? b.construction_progress : 0.35;
    const progress = Math.max(0.08, Math.min(1, raw));
    return Math.max(14, Math.round(fullHeight * (0.35 + 0.65 * progress)));
  }
  return fullHeight;
}

/**
 * Deterministically assign every building in the active city to a dedicated
 * non-overlapping urban block lot, prioritizing semantic district fit
 * (civic core, market square, skyline, residential density tiers).
 */
export function assignBuildingsToLots(buildings, grid = DEFAULT_CITY_GRID, population = 0) {
  const used = new Set();
  const placed = [];
  const byPlaceId = new Map();
  const byId = new Map();

  const resCount = buildings.filter(isResidentialBuilding).length;
  const avgPerResBlock = resCount > 0 && population > 0 ? population / resCount : 0;

  // Sort high-profile landmarks first so they claim their architectural centerpiece lots.
  const priority = (b) => {
    if (b.is_university || b.building_type === "university") return 0;
    if (b.building_type === "hospital") return 1;
    if (b.building_type === "public_commons") return 2;
    if (b.building_type === "licensing_office" || b.building_type === "courthouse" || b.building_type === "civic_hall") return 3;
    if (b.firm_status === "listed") return 4;
    if (b.status === "building") return 5;
    if (b.firm_status === "bankrupt") return 6;
    if (isResidentialBuilding(b)) return 7;
    return 8;
  };
  const ordered = [...buildings].sort((a, b) => priority(a) - priority(b) || a.id.localeCompare(b.id));

  for (const b of ordered) {
    const typeKey = b.is_university ? "university" : b.building_type.toLowerCase();
    let slot = grid.lots.find(s => !used.has(s.id) && s.preferredTypes.includes(typeKey));
    if (!slot && b.firm_status === "listed") {
      slot = grid.lots.find(s => !used.has(s.id) && s.district === "commercial");
    }
    if (!slot) {
      const targetDistrict =
        b.zone_key === "residential"
          ? "residential"
          : b.zone_key === "civic"
            ? "civic"
            : "commercial";
      slot = grid.lots.find(s => !used.has(s.id) && s.district === targetDistrict);
    }
    if (!slot) {
      slot = grid.lots.find(s => !used.has(s.id));
    }
    if (!slot) continue;
    used.add(slot.id);
    const center = { gx: slot.gx + slot.w / 2, gy: slot.gy + slot.d / 2 };
    const isRes = isResidentialBuilding(b);
    const resTier = isRes ? residentialTier(b, avgPerResBlock) : null;
    const constructionProgress =
      b.status === "building"
        ? Math.max(0.08, Math.min(0.95, typeof b.construction_progress === "number" ? b.construction_progress : 0.35))
        : null;
    const pb = {
      data: b,
      lot: slot,
      center,
      screenCenter: grid.project(center.gx, center.gy),
      heightPx: buildingHeightPx(b, avgPerResBlock),
      depthKey: center.gx + center.gy,
      resTier,
      constructionProgress,
    };
    placed.push(pb);
    if (b.place_id !== null) byPlaceId.set(b.place_id, pb);
    byId.set(b.id, pb);
  }

  placed.sort((a, b) => a.depthKey - b.depthKey);
  return { placed, byPlaceId, byId };
}

function nearestRoad(axes, val) {
  let best = axes[0];
  for (const r of axes) {
    if (Math.abs(r - val) < Math.abs(best - val)) best = r;
  }
  return best;
}

/**
 * Deterministic street-following polyline from `from` to `to` staying strictly
 * on the drawn boulevard grid (`grid.roadX` × `grid.roadY`). Zero diagonal building crossings!
 */
export function shortestStreetPath(from, to, grid = DEFAULT_CITY_GRID) {
  const onH = (p) => grid.roadY.some(ry => Math.abs(p.gy - ry) < 0.05);
  const onV = (p) => grid.roadX.some(rx => Math.abs(p.gx - rx) < 0.05);

  const pts = [from];
  const pushUnique = (pt) => {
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

  const sx = onV(from) ? from.gx : nearestRoad(grid.roadX, from.gx);
  const sy = onH(from) ? from.gy : nearestRoad(grid.roadY, from.gy);
  const tx = onV(to) ? to.gx : nearestRoad(grid.roadX, to.gx);
  const ty = onH(to) ? to.gy : nearestRoad(grid.roadY, to.gy);

  if (onH(from) && onH(to)) {
    let bestRx = grid.roadX[0];
    let bestDist = Infinity;
    for (const rx of grid.roadX) {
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
    let bestRy = grid.roadY[0];
    let bestDist = Infinity;
    for (const ry of grid.roadY) {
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

export function samplePolyline(path, t, grid = DEFAULT_CITY_GRID) {
  if (path.length === 0) return { point: grid.parkPlazaCenter, moving: false, facing: 1 };
  if (path.length === 1) return { point: path[0], moving: false, facing: 1 };
  const clamped = Math.max(0, Math.min(1, t));
  let total = 0;
  const segs = [];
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
      const sx = grid.project(b.gx, b.gy).x - grid.project(a.gx, a.gy).x;
      return { point: pt, moving: true, facing: sx < 0 ? -1 : 1 };
    }
    target -= segs[i];
  }
  return { point: path[path.length - 1], moving: false, facing: 1 };
}

/** Deterministic pseudo-random offset in [0, 1) keyed by integer ID. */
export function stableUnit(id, salt = 0) {
  const x = Math.sin(id * 12.9898 + salt * 78.233) * 43758.5453;
  return x - Math.floor(x);
}

/** Subtle street sidewalk jitter so multiple workers at one building stand naturally in a small cluster. */
export function entranceStandPoint(entrance, citizenId, grid = DEFAULT_CITY_GRID) {
  const onH = grid.roadY.some(ry => Math.abs(entrance.gy - ry) < 0.05);
  const spread = (stableUnit(citizenId, 3) - 0.5) * 0.62;
  const side = (citizenId % 2 === 0 ? 1 : -1) * 0.14;
  return onH
    ? { gx: entrance.gx + spread, gy: entrance.gy + side }
    : { gx: entrance.gx + side, gy: entrance.gy + spread };
}

/** Concise, collision-free label for isometric map buildings at default zoom. */
export function shortBuildingLabel(rawName, buildingType, isUniversity) {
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
