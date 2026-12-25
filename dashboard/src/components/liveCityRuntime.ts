import type { Dispatch, MutableRefObject, RefObject, SetStateAction } from "react";
import { playbackElapsed } from "../lib/recordedPlayback.js";
import { recordedCameraTransform } from "../lib/recordedCamera.js";
import {
  DAY_MS,
  MAX_DECOLLISION_RADIUS_PX,
  chipScreenPoint,
  dayClock,
  liveCounts,
  slotWeights,
} from "../lib/liveCity.js";
import {
  WAKE_MAX_PX,
  type ChipPoint,
  type CityAgent,
  type CityCamera,
  type Clock,
  type Detail,
  type LiveCount,
  type Offset,
  type Plan,
  type Projection,
} from "./liveCityTypes";

export type PlaybackState = {
  elapsed: number;
  startedAt: number | null;
  speed: number;
};

export type LiveCitySceneState = {
  agents: CityAgent[];
  offsets: Map<string, Offset>;
  projection: Projection | null;
  detail: Detail | null;
  plan: Plan;
  reducedMotion: boolean;
  focusId: number | null;
  navigation: { camera: CityCamera; followId: number | null; width: number; height: number };
};

export type LiveCityLastFrame = {
  clock: Clock;
  positions: Map<number, { x: number; y: number; offsetX: number; offsetY: number }>;
  detailPositions: Map<number, { x: number; y: number; offsetX: number; offsetY: number }>;
  live: LiveCount;
};

export type LiveCityNavigationTransform = ReturnType<typeof recordedCameraTransform>;

export type LiveCityPaintRefs = {
  chipRefs: MutableRefObject<Map<number, HTMLElement>>;
  wakeRefs: MutableRefObject<Map<number, HTMLElement>>;
  detailRefs: MutableRefObject<Map<number, HTMLElement>>;
  detailWakeRefs: MutableRefObject<Map<number, HTMLElement>>;
  detailParked: MutableRefObject<Set<number>>;
  chipClass: MutableRefObject<Map<number, string>>;
  detailClass: MutableRefObject<Map<number, string>>;
  crowdRefs: MutableRefObject<Map<string, HTMLElement>>;
  anonRefs: MutableRefObject<Map<string, HTMLElement>>;
  statRefs: MutableRefObject<Map<string, HTMLElement>>;
  statText: MutableRefObject<Map<string, string>>;
  lockRef: MutableRefObject<HTMLDivElement | null>;
  fieldRef: MutableRefObject<HTMLDivElement | null>;
  clockHand: MutableRefObject<HTMLElement | null>;
  scrubInputRef: MutableRefObject<HTMLInputElement | null>;
  navigationTransform: MutableRefObject<LiveCityNavigationTransform | null>;
  lastFrame: MutableRefObject<LiveCityLastFrame | null>;
};

export function paintLiveCityFrame(
  now: number,
  sceneState: LiveCitySceneState,
  playbackState: PlaybackState,
  refs: LiveCityPaintRefs,
  setPhase: Dispatch<SetStateAction<{ legIndex: number; nearIndex: number }>>,
  cameraPositionRef: RefObject<CityCamera>,
): void {
  const {
    agents, offsets: layout, projection: camera, detail,
    plan: legs, reducedMotion: still, focusId, navigation,
  } = sceneState;
  if (!camera || !agents.length) return;

  const writeStat = (key: string, value: string) => {
    if (refs.statText.current.get(key) === value) return;
    refs.statText.current.set(key, value);
    const node = refs.statRefs.current.get(key);
    if (node) node.textContent = value;
  };

  const elapsed = playbackElapsed(playbackState, now);
  const clock = dayClock(elapsed, legs) as Clock;
  const effective: Clock = still ? { ...clock, t: 0, ease: 0 } : clock;
  const positions = new Map<number, { x: number; y: number; offsetX: number; offsetY: number }>();
  const detailPositions = new Map<number, { x: number; y: number; offsetX: number; offsetY: number }>();

  for (const agent of agents) {
    const point = chipScreenPoint(agent, effective, camera, layout) as ChipPoint | null;
    if (!point) continue;
    positions.set(agent.id, {
      x: point.x, y: point.y, offsetX: point.offsetX, offsetY: point.offsetY,
    });

    const anchor = point.point.t < 0.5 ? point.point.from : point.point.to;
    const node = refs.chipRefs.current.get(agent.id);
    if (node) {
      node.style.transform = `translate3d(${point.x.toFixed(2)}px, ${point.y.toFixed(2)}px, 0)`;
      const className = [
        "live-city__chip",
        `live-city__chip--${anchor.sourceType || "unknown"}`,
        point.point.moving ? "is-moving" : "",
        anchor.recorded ? "" : "is-unrecorded",
        focusId === agent.id ? "is-focus" : "",
      ].filter(Boolean).join(" ");
      if (refs.chipClass.current.get(agent.id) !== className) {
        refs.chipClass.current.set(agent.id, className);
        node.className = className;
      }
      const wake = refs.wakeRefs.current.get(agent.id);
      if (wake) {
        const length = Math.min(WAKE_MAX_PX, point.travelledPx);
        wake.style.transform = length > 0.5
          ? `rotate(${(point.headingDeg + 180).toFixed(1)}deg) scaleX(${length.toFixed(1)})`
          : "scaleX(0)";
      }
    }

    const twin = refs.detailRefs.current.get(agent.id);
    if (!detail || !twin) continue;

    const zoom = detail.camera.zoom ?? 1;
    const nx = detail.camera.left + zoom * (point.x - camera.left);
    const ny = detail.camera.top + zoom * (point.y - camera.top);
    detailPositions.set(agent.id, {
      x: nx, y: ny, offsetX: point.offsetX * zoom, offsetY: point.offsetY * zoom,
    });
    const outside = nx < -40 || ny < -40
      || nx > detail.camera.width + 40 || ny > detail.camera.height + 40;
    if (!outside || !refs.detailParked.current.has(agent.id)) {
      twin.style.transform = outside
        ? "translate3d(-999px, -999px, 0)"
        : `translate3d(${nx.toFixed(2)}px, ${ny.toFixed(2)}px, 0)`;
    }
    if (outside) { refs.detailParked.current.add(agent.id); continue; }
    refs.detailParked.current.delete(agent.id);
    const twinClass = [
      "live-city__chip live-city__chip--detail",
      `live-city__chip--${anchor.sourceType || "unknown"}`,
      point.point.moving ? "is-moving" : "",
      anchor.recorded ? "" : "is-unrecorded",
      focusId === agent.id ? "is-focus" : "",
    ].filter(Boolean).join(" ");
    if (refs.detailClass.current.get(agent.id) !== twinClass) {
      refs.detailClass.current.set(agent.id, twinClass);
      twin.className = twinClass;
    }
    const twinWake = refs.detailWakeRefs.current.get(agent.id);
    if (twinWake) {
      const length = Math.min(WAKE_MAX_PX * 1.6, point.travelledPx * zoom);
      twinWake.style.transform = length > 0.5
        ? `rotate(${(point.headingDeg + 180).toFixed(1)}deg) scaleX(${length.toFixed(1)})`
        : "scaleX(0)";
    }
  }

  const weights = slotWeights(effective) as number[];
  for (const [key, node] of refs.crowdRefs.current) {
    const slotIndex = Number(key.slice(key.lastIndexOf(":") + 1));
    node.style.opacity = weights[slotIndex].toFixed(3);
  }
  for (const [key, node] of refs.anonRefs.current) {
    const slotIndex = Number(key.slice(key.lastIndexOf(":") + 1));
    node.style.opacity = weights[slotIndex].toFixed(3);
  }

  const followedPoint = navigation.followId == null ? null : positions.get(navigation.followId) ?? null;
  const transform = recordedCameraTransform(camera, navigation.width, navigation.height, navigation.camera, followedPoint);
  refs.navigationTransform.current = transform;
  cameraPositionRef.current = transform.camera;
  if (refs.fieldRef.current) {
    refs.fieldRef.current.style.transform = `translate(${transform.x}px, ${transform.y}px) scale(${transform.scale})`;
    refs.fieldRef.current.style.setProperty("--recorded-camera-inverse", String(1 / transform.scale));
  }

  if (refs.lockRef.current) {
    const held = focusId === null ? null : positions.get(focusId);
    refs.lockRef.current.style.transform = held
      ? `translate3d(${held.x.toFixed(2)}px, ${held.y.toFixed(2)}px, 0)`
      : "translate3d(-999px, -999px, 0)";
    refs.lockRef.current.classList.toggle(
      "is-flipped",
      Boolean(held && held.x > camera.width * 0.62),
    );
  }

  const live = liveCounts(agents, effective) as LiveCount;
  const remainingMs = Math.max(0, (effective.legMs ?? 0) * (1 - effective.t));
  writeStat("transit", String(live.inTransit));
  writeStat("placed", String(live.atPlace));
  writeStat("leg", `${Math.round(effective.ease * 100)}%`);
  writeStat("day", `${Math.round(clock.dayProgress * 100)}%`);
  writeStat("left", `${Math.ceil(remainingMs / 1000)}s`);

  refs.lastFrame.current = { clock: effective, positions, detailPositions, live };
  if (refs.clockHand.current) {
    refs.clockHand.current.style.setProperty("--live-city-day", String(clock.dayProgress));
    refs.clockHand.current.style.setProperty("--live-city-leg", String(effective.ease));
  }
  setPhase(current => (
    current.legIndex === effective.legIndex && current.nearIndex === effective.nearIndex
      ? current
      : { legIndex: effective.legIndex, nearIndex: effective.nearIndex }
  ));
  if (refs.scrubInputRef.current) {
    const totalMs = legs.dayMs ?? DAY_MS;
    const isPlaying = playbackState.startedAt !== null;
    const displayMs = totalMs > 0
      ? (isPlaying
        ? Math.round(elapsed % totalMs)
        : Math.min(totalMs, Math.max(0, Math.round(elapsed))))
      : 0;
    const str = String(displayMs);
    if (refs.scrubInputRef.current.value !== str) {
      refs.scrubInputRef.current.value = str;
    }
  }
}

export function buildLiveCityProbe(
  mapTick: number | null,
  frame: LiveCityLastFrame | null,
  sceneState: LiveCitySceneState,
  playbackState: PlaybackState,
  navigationTransform: LiveCityNavigationTransform | null,
) {
  const { agents, projection: camera, detail: inset, plan: legs } = sceneState;
  if (!frame || !camera) return null;
  return {
    tick: mapTick,
    playing: playbackState.startedAt !== null,
    speed: playbackState.speed,
    elapsed: playbackElapsed(playbackState, performance.now()),
    dayMs: legs.dayMs ?? DAY_MS,
    legs: legs.legs.map(leg => ({
      fromSlot: leg.fromSlot, toSlot: leg.toSlot, movers: leg.movers, ms: leg.ms,
    })),
    maxOffsetPx: MAX_DECOLLISION_RADIUS_PX,
    clock: frame.clock,
    live: frame.live,
    projection: {
      minX: camera.minX, minY: camera.minY,
      scaleX: camera.scaleX, scaleY: camera.scaleY,
      left: camera.left, top: camera.top,
    },
    viewport: {
      ...navigationTransform,
      width: sceneState.navigation.width,
      height: sceneState.navigation.height,
      trackingId: sceneState.navigation.followId,
    },
    detail: inset ? {
      zoom: inset.zoom,
      centre: inset.centre,
      window: inset.camera.window,
      projection: {
        minX: inset.camera.minX, minY: inset.camera.minY,
        scaleX: inset.camera.scaleX, scaleY: inset.camera.scaleY,
        left: inset.camera.left, top: inset.camera.top,
      },
    } : null,
    chips: agents.map(agent => {
      const position = frame.positions.get(agent.id);
      const near = frame.detailPositions.get(agent.id);
      return {
        id: agent.id,
        x: position?.x ?? null,
        y: position?.y ?? null,
        screenX: position && navigationTransform ? position.x * navigationTransform.scale + navigationTransform.x : null,
        screenY: position && navigationTransform ? position.y * navigationTransform.scale + navigationTransform.y : null,
        offsetX: position?.offsetX ?? null,
        offsetY: position?.offsetY ?? null,
        detailX: near?.x ?? null,
        detailY: near?.y ?? null,
        detailOffsetX: near?.offsetX ?? null,
        detailOffsetY: near?.offsetY ?? null,
        anchors: agent.anchors.map(anchor => ({
          slot: anchor.slot, placeId: anchor.placeId,
          x: anchor.x, y: anchor.y, recorded: anchor.recorded,
        })),
      };
    }),
  };
}
