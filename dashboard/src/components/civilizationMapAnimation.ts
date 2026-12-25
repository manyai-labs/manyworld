import {
  computeCitizenMotion,
  computeVehiclePosition,
  type CityGrid,
  type GridPoint,
  type PlacedBuilding,
} from "./cityIsoLayout";
import type {
  CivBuilding,
  CivCitizen,
  CivMapAnimRefs,
  CommArcEntry,
} from "./civilizationMapTypes";

export function applyCivilizationAnimationFrame(
  sec: number,
  animated: boolean,
  deps: {
    grid: CityGrid;
    citizenFrames: Array<{ citizen: CivCitizen }>;
    byPlaceId: Map<number, PlacedBuilding<CivBuilding>>;
    conversationAnchors: Map<number, { point: GridPoint; facing: -1 | 1; convId: string }>;
    commArcs: CommArcEntry[];
    refs: CivMapAnimRefs;
  },
): void {
  const { grid, citizenFrames, byPlaceId, conversationAnchors, commArcs, refs } = deps;

  // 1. Canal shimmers
  grid.canalShimmers.forEach((wx, idx) => {
    const el = refs.shimmerRefs.current.get(idx);
    if (!el) return;
    const shift = animated ? Math.sin(sec * 1.4 + idx) * 0.25 : 0;
    const a = grid.project(wx + shift, grid.maxY + 0.36 + (idx % 2) * 0.36);
    const b = grid.project(wx + 0.9 + shift, grid.maxY + 0.36 + (idx % 2) * 0.36);
    el.setAttribute("x1", String(a.x));
    el.setAttribute("y1", String(a.y));
    el.setAttribute("x2", String(b.x));
    el.setAttribute("y2", String(b.y));
  });

  // 2. Canal water taxi
  if (refs.boatRef.current) {
    const boatU = ((sec * 0.045) % 1) * (grid.maxX - grid.minX - 1.6) + grid.minX + 0.8;
    const boatPt = grid.project(boatU, grid.maxY + 0.68, 2);
    refs.boatRef.current.setAttribute(
      "transform",
      `translate(${boatPt.x.toFixed(1)}, ${boatPt.y.toFixed(1)})`,
    );
  }

  // 3. Park fountain ripple
  if (refs.fountainRippleRef.current) {
    const ripple = animated ? (sec * 1.05) % 1 : 0.4;
    refs.fountainRippleRef.current.setAttribute("rx", String(6 + ripple * 13));
    refs.fountainRippleRef.current.setAttribute("ry", String(3 + ripple * 6.5));
    refs.fountainRippleRef.current.setAttribute("stroke-opacity", String(0.78 - ripple * 0.65));
  }

  // 4. Street vehicles
  for (const v of grid.vehicles) {
    const el = refs.vehicleRefs.current.get(v.id);
    if (!el) continue;
    const pos = computeVehiclePosition(v, animated ? sec : 0, grid);
    const pt = grid.project(pos.point.gx, pos.point.gy, 2);
    el.setAttribute("transform", `translate(${pt.x.toFixed(1)}, ${pt.y.toFixed(1)})`);
  }

  // 5. Building cranes, listed spires, and factory smokestacks
  for (const crane of refs.craneRefs.current.values()) {
    const swing = animated ? Math.sin(sec * 0.6 + crane.slotIndex) * 14 : 6;
    const tipX = String(crane.rc.x + 14 + swing * 0.4);
    const cableX = String(crane.rc.x + 10 + swing * 0.35);
    crane.jib?.setAttribute("x2", tipX);
    crane.stay?.setAttribute("x2", tipX);
    crane.cable?.setAttribute("x1", cableX);
    crane.cable?.setAttribute("x2", cableX);
    crane.hook?.setAttribute("x", String(crane.rc.x + 7.5 + swing * 0.35));
  }
  const beaconOpacity = String(animated ? 0.55 + 0.45 * Math.sin(sec * 3.5) : 1);
  for (const el of refs.beaconRefs.current.values()) {
    el.setAttribute("opacity", beaconOpacity);
  }
  for (const smoke of refs.smokeRefs.current.values()) {
    const puff = animated ? (sec * 0.4 + smoke.sIdx * 0.5) % 1 : 0.4;
    smoke.el.setAttribute("cx", String(smoke.sx + 4 + puff * 6));
    smoke.el.setAttribute("cy", String(smoke.rcY - 21 - puff * 10));
    smoke.el.setAttribute("r", String(2.5 + puff * 3.5));
    smoke.el.setAttribute("opacity", String(0.42 - puff * 0.38));
  }

  // 6. Articulated citizens (position, conversational bob, walking stride)
  for (const { citizen } of citizenFrames) {
    const g = refs.citizenTriggerRefs.current.get(citizen.id);
    if (!g) continue;
    const frame = computeCitizenMotion(
      citizen,
      byPlaceId,
      conversationAnchors.get(citizen.id),
      sec,
      animated,
      grid,
    );
    refs.citizenLivePosRef.current.set(citizen.id, frame.screen);
    const bob = frame.conversing && animated ? Math.sin(sec * 4.2 + citizen.id) * 1.1 : 0;
    g.setAttribute(
      "transform",
      `translate(${frame.screen.x.toFixed(1)}, ${(frame.screen.y + bob).toFixed(1)})`,
    );
    const legOffset = frame.moving ? frame.stride * 3 : 0;
    refs.citizenLegLRefs.current.get(citizen.id)?.setAttribute("x2", String(-1.9 - legOffset));
    refs.citizenLegRRefs.current.get(citizen.id)?.setAttribute("x2", String(1.9 + legOffset));
  }

  // 7. Communication arc pulses
  for (const arc of commArcs) {
    const el = refs.commPulseRefs.current.get(arc.id);
    if (!el) continue;
    const pulseT = animated ? (sec * 0.42 + arc.idx * 0.27) % 1 : 0.5;
    const qx = (1 - pulseT) * (1 - pulseT) * arc.a.x + 2 * (1 - pulseT) * pulseT * arc.ctrl.x + pulseT * pulseT * arc.b.x;
    const qy = (1 - pulseT) * (1 - pulseT) * (arc.a.y - 16) + 2 * (1 - pulseT) * pulseT * arc.ctrl.y + pulseT * pulseT * (arc.b.y - 16);
    el.setAttribute("cx", String(qx));
    el.setAttribute("cy", String(qy));
  }
}
