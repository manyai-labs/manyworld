/**
 * Street vehicle and purposeful citizen locomotion calculations
 * for the Living Civilization Map.
 */

import { DEFAULT_CITY_GRID } from "./cityIsoGrid.js";
import {
  entranceStandPoint,
  samplePolyline,
  shortestStreetPath,
  stableUnit,
} from "./cityIsoPlacement.js";

export function computeVehiclePosition(v, animSec, grid = DEFAULT_CITY_GRID) {
  const phase = (animSec * v.speed + v.offset) % 1;
  const u = v.direction === 1 ? phase : 1 - phase;
  if (v.axis === "y") {
    const gx = grid.minX + 0.15 + u * (grid.maxX - grid.minX - 0.3);
    return { point: { gx, gy: v.road + v.laneOffset }, facing: "x" };
  }
  const gy = grid.minY + 0.15 + u * (grid.maxY - grid.minY - 0.3);
  return { point: { gx: v.road + v.laneOffset, gy }, facing: "y" };
}

/**
 * Compute one citizen's current position and posture:
 * - Active conversation participants stand calmly facing each other!
 * - Other citizens spend ~74% of their day stationed naturally at their real
 *   workplace/university/home entrance, and ~26% walking strictly along drawn roads.
 */
export function computeCitizenMotion(
  citizen,
  byPlaceId,
  conversationAnchor,
  animSec,
  motionEnabled,
  grid = DEFAULT_CITY_GRID,
) {
  if (conversationAnchor) {
    const screen = grid.project(conversationAnchor.point.gx, conversationAnchor.point.gy);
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

  const fallbackEntrance = { gx: grid.roadX[grid.civicCol] + 2.0, gy: grid.roadY[1] };
  const workBuilding =
    (citizen.current_place_id != null ? byPlaceId.get(citizen.current_place_id) : undefined)
    ?? (citizen.work_place_id != null ? byPlaceId.get(citizen.work_place_id) : undefined);
  const homeBuilding =
    citizen.home_place_id != null ? byPlaceId.get(citizen.home_place_id) : undefined;

  const fallbackHome = { gx: Math.min(3.1, grid.roadX[1] - 1.9), gy: grid.roadY[1] };
  const workPt = entranceStandPoint(workBuilding?.lot.entrance ?? fallbackEntrance, citizen.id, grid);
  const homePt = entranceStandPoint(homeBuilding?.lot.entrance ?? fallbackHome, citizen.id + 17, grid);

  if (!motionEnabled || Math.hypot(workPt.gx - homePt.gx, workPt.gy - homePt.gy) < 0.25) {
    return {
      id: citizen.id,
      point: workPt,
      screen: grid.project(workPt.gx, workPt.gy),
      moving: false,
      facing: citizen.id % 2 === 0 ? 1 : -1,
      stride: 0,
      conversing: false,
      phaseLabel: "at_venue",
    };
  }

  const cycleSec = 38 + (citizen.id % 9) * 2.5;
  const phase = ((animSec / cycleSec) + stableUnit(citizen.id, 11)) % 1;

  if (phase < 0.56) {
    return {
      id: citizen.id,
      point: workPt,
      screen: grid.project(workPt.gx, workPt.gy),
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
    const roadEnd = homeBuilding?.lot.entrance ?? fallbackHome;
    const sample = samplePolyline(shortestStreetPath(roadStart, roadEnd, grid), t, grid);
    return {
      id: citizen.id,
      point: sample.point,
      screen: grid.project(sample.point.gx, sample.point.gy),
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
      screen: grid.project(homePt.gx, homePt.gy),
      moving: false,
      facing: citizen.id % 2 === 0 ? -1 : 1,
      stride: 0,
      conversing: false,
      phaseLabel: "home",
    };
  }
  const t = (phase - 0.86) / 0.14;
  const roadStart = homeBuilding?.lot.entrance ?? fallbackHome;
  const roadEnd = workBuilding?.lot.entrance ?? fallbackEntrance;
  const sample = samplePolyline(shortestStreetPath(roadStart, roadEnd, grid), t, grid);
  return {
    id: citizen.id,
    point: sample.point,
    screen: grid.project(sample.point.gx, sample.point.gy),
    moving: true,
    facing: sample.facing,
    stride: Math.sin(animSec * 9.5 + citizen.id),
    conversing: false,
    phaseLabel: "commuting",
  };
}
