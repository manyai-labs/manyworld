/* Recorded-day renderer. The shared city supplies validated data and selection.
 * The drawing loop interpolates stored placements on its own presentation clock;
 * it neither fetches data nor advances economic time. */
import {
  useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState,
  type MouseEvent as ReactMouseEvent,
  type PointerEvent as ReactPointerEvent,
} from "react";
import {
  buildDayLegMarkers,
  seekPlayback,
  stepPlaybackToEvent,
  updatePlayback,
} from "../lib/recordedPlayback.js";
import { CityCameraControls } from "./CityCameraControls.jsx";
import { serializeCityCamera } from "../lib/cityCamera.js";
import { recordedCameraTransform, recordedPointCamera } from "../lib/recordedCamera.js";
import {
  DAY_MS,
  DAY_SLOTS,
  DENSE_COHORT,
  DETAIL_ZOOM,
  conversationPlacements,
  packBubbles,
  decollisionLayout,
  detailWindow,
  fitProjection,
  legPlan,
  normalizeLiveCity,
  placeCohorts,
} from "../lib/liveCity.js";
import { humanize } from "../ui";
import {
  BEAT_COPY,
  BUBBLE,
  CHROME_INSET,
  DETAIL_PANEL,
  EMPTY_MODEL,
  useElementSize,
  useReducedMotion,
  type CityAgent,
  type CityModel,
  type Detail,
  type Disc,
  type Offset,
  type Plan,
  type Projection,
  type RecordedDayProps,
  type Talk,
} from "./liveCityTypes";
import {
  buildLiveCityProbe,
  paintLiveCityFrame,
  type LiveCityLastFrame,
  type LiveCitySceneState,
  type PlaybackState,
} from "./liveCityRuntime";
import {
  buildAnonMarks,
  buildCorridors,
  buildCrowdMarks,
  buildDetailCrowdMarks,
  buildGraticule,
  buildTerritories,
  computeDetailSlot,
} from "./liveCityGeometryDerived";
import { LiveCityOverlayMarks, LiveCityTerrainAndTalk } from "./LiveCitySvgLayers";
import { LiveCityDetailInset, LiveCityFooterNotes } from "./LiveCityDetailOverlay";
import "./live-city.css";

/** Presentation only: the workspace owns every request and validated frame. */
export function RecordedDayCity({ frame, visibleAgentIds, selectedAgentId, onSelectAgent,
  camera: savedCamera, followId, cameraPositionRef, onCameraChange,
  onOpenEvidence, onPinDay, historical, loading, error, conversations,
  conversationsLoading, conversationsError }: RecordedDayProps) {
  const runId = frame?.run_id ?? "";
  const reducedMotion = useReducedMotion();
  const [frameRef, size] = useElementSize();
  const mapError = error ? new Error(error) : null;
  const visibleKey = visibleAgentIds.join(",");
  const model = useMemo<CityModel>(() => {
    if (!frame || error) return EMPTY_MODEL;
    const visible = new Set(visibleKey.split(","));
    const presence = Array.isArray(frame.data.presence) ? frame.data.presence : [];
    return normalizeLiveCity({ ...frame.data, civic: { tick: frame.tick },
      presence: presence.filter(row => row.agent_id == null || visible.has(String(row.agent_id))) }) as CityModel;
  }, [frame, error, visibleKey]);
  const talk = useMemo(() => conversationPlacements(
    conversations?.items || [], model.agents, { slot: "evening" }) as Talk[],
  [conversations, model.agents]);

  const offsets = useMemo<Map<string, Offset>>(
    () => decollisionLayout(model.agents) as Map<string, Offset>,
    [model.agents],
  );
  const discs = useMemo<Map<string, Disc>>(
    () => placeCohorts(model.agents) as Map<string, Disc>,
    [model.agents],
  );
  /*
   * Who spends part of the recorded day inside a crowd. The spiral fixes the
   * gap between neighbours at 8.5 px whatever the crowd size, so the only lever
   * left on whether two dots touch is the dot: these are drawn a size down and
   * the crowd resolves into countable people instead of a fused mass. It is a
   * property of the person's whole day, so no chip changes size mid-glide.
   */
  const dense = useMemo(() => {
    const ids = new Set<number>();
    for (const agent of model.agents) {
      for (const anchor of agent.anchors) {
        if ((discs.get(String(anchor.placeId))?.cohort ?? 1) >= DENSE_COHORT) {
          ids.add(agent.id);
          break;
        }
      }
    }
    return ids;
  }, [model.agents, discs]);
  /*
   * The day's shape, derived from the day itself: each leg gets the share of the
   * 45 s that matches the share of the city's movement it carries. In this run
   * nobody at all moves between their evening and morning placements — every one
   * of the 300 names the same place for both — so that leg gets no wall time and
   * the day loops without a chip changing pixel. See liveCity.js.
   */
  const plan = useMemo<Plan>(() => legPlan(model.agents) as Plan, [model.agents]);
  const requestedPerson = Array.isArray(frame?.data.agents)
    ? frame.data.agents.find(agent => Number(agent.id) === followId) : null;
  const canFollow = followId != null && requestedPerson?.alive !== false && requestedPerson?.alive !== 0
    && model.agents.some(agent => agent.id === followId);
  const cameraActive = followId != null || Boolean(serializeCityCamera(savedCamera));
  const navigationTransform = useRef<ReturnType<typeof recordedCameraTransform> | null>(null);
  const projection = useMemo<Projection | null>(
    () => (size.width > 0 && size.height > 0
      ? (fitProjection(model.bounds, size.width, size.height, CHROME_INSET) as Projection)
      : null),
    [model.bounds, size.width, size.height],
  );

  const detailSlot = useMemo(
    () => computeDetailSlot(cameraActive, projection, model.places, model.agents, size.width, size.height),
    [cameraActive, projection, model.places, model.agents, size.width, size.height],
  );

  const detail = useMemo<Detail | null>(() => {
    if (!projection || !detailSlot || !model.crowds.length) return null;
    const busiest = [...model.crowds].sort((left, right) => right.peak - left.peak)[0];
    return detailWindow(model.crowds, model.places, projection, {
      zoom: DETAIL_ZOOM,
      panel: { width: DETAIL_PANEL.width, height: DETAIL_PANEL.height },
      anchorRadiusPx: discs.get(String(busiest.placeId))?.radius ?? 0,
      bounds: model.bounds,
    }) as Detail | null;
  }, [projection, detailSlot, model.crowds, model.places, model.bounds, discs]);

  /*
   * Who can ever appear inside the panel. A chip travels the straight segment
   * between two recorded placements, so if the bounding box of that segment
   * misses the window the chip cannot enter it — and drawing a twin for all
   * three hundred to keep two hundred of them parked off-screen is a frame's
   * work spent on nothing. Over-inclusive by construction: a box that overlaps
   * gets a twin whether or not the segment itself crosses, so nobody who could
   * be in the panel is missing from it.
   */

  /*
   * Legibility is decided in screen space, not in the world's coordinates: two
   * conversations at different addresses can still land on top of each other
   * once projected, and a pile of half-covered quotes reads as a bug. Anything
   * that cannot be drawn clear of its neighbour is dropped and counted.
   */
  const drawnTalk = useMemo(() => {
    if (!projection) return { kept: [] as Array<Talk & { left: number; top: number }>, dropped: 0 };
    const projected = talk.map(item => {
      const point = projection.project(item.x, item.y);
      return { ...item, screenX: point.x, screenY: point.y - 10 - item.stackIndex * 4 };
    });
    return packBubbles(projected, {
      width: BUBBLE.width, height: BUBBLE.height, gap: BUBBLE.gap,
      bounds: {
        minX: CHROME_INSET.left - 40, minY: CHROME_INSET.top,
        maxX: size.width - CHROME_INSET.right + 40,
        maxY: size.height - CHROME_INSET.bottom,
      },
    }) as { kept: Array<Talk & { left: number; top: number }>; dropped: number };
  }, [talk, projection, size.width, size.height]);
  const detailMembers = useMemo(() => {
    if (!detail) return [] as CityAgent[];
    const box = detail.camera.window;
    return model.agents.filter(agent => agent.anchors.some((from, index) => {
      const to = agent.anchors[(index + 1) % agent.anchors.length];
      return Math.min(from.x, to.x) <= box.maxX && Math.max(from.x, to.x) >= box.minX
        && Math.min(from.y, to.y) <= box.maxY && Math.max(from.y, to.y) >= box.minY;
    }));
  }, [detail, model.agents]);

  const mapTick = model.tick;

  /* --------------------------------------------------------- the motion -- */

  const chipRefs = useRef(new Map<number, HTMLElement>());
  const wakeRefs = useRef(new Map<number, HTMLElement>());
  const detailRefs = useRef(new Map<number, HTMLElement>());
  const detailWakeRefs = useRef(new Map<number, HTMLElement>());
  const detailParked = useRef(new Set<number>());
  const chipClass = useRef(new Map<number, string>());
  const detailClass = useRef(new Map<number, string>());
  const crowdRefs = useRef(new Map<string, HTMLElement>());
  const anonRefs = useRef(new Map<string, HTMLElement>());
  const statRefs = useRef(new Map<string, HTMLElement>());
  const statText = useRef(new Map<string, string>());
  const lockRef = useRef<HTMLDivElement | null>(null);
  const fieldRef = useRef<HTMLDivElement | null>(null);
  const playback = useRef<PlaybackState>({ elapsed: 0, startedAt: null, speed: 1 });
  const [playbackSpeed, setPlaybackSpeed] = useState(1);
  const [playbackPlaying, setPlaybackPlaying] = useState(false);
  const [pageHidden, setPageHidden] = useState(() => (
    typeof document !== "undefined" ? document.hidden : false
  ));
  const scrubInputRef = useRef<HTMLInputElement | null>(null);
  const [rovingAgentId, setRovingAgentId] = useState<number | null>(null);
  const dayDurationMs = plan.dayMs ?? DAY_MS;
  const scrubMarkers = useMemo(
    () => buildDayLegMarkers(plan, mapTick ?? 0),
    [plan, mapTick],
  );
  const lastFrame = useRef<LiveCityLastFrame | null>(null);
  const scene = useRef<LiveCitySceneState>({
    agents: [], offsets: new Map(), projection: null, detail: null,
    plan: legPlan([]) as Plan, reducedMotion: false, focusId: null,
    navigation: { camera: savedCamera, followId: null, width: 0, height: 0 },
  });
  const [phase, setPhase] = useState({ legIndex: 0, nearIndex: 0 });
  const clockHand = useRef<HTMLElement | null>(null);

  /* Local highlight. Hover proposes; a click pins, so a person can
     be watched across the whole leg without keeping a cursor on a moving dot. */
  const [focus, setFocus] = useState<{ id: number; pinned: boolean } | null>(
    selectedAgentId ? { id: selectedAgentId, pinned: true } : null);
  const focusAgent = useMemo(
    () => (focus ? model.agents.find(agent => agent.id === focus.id) ?? null : null),
    [focus, model.agents],
  );
  useEffect(() => {
    setFocus(selectedAgentId ? { id: selectedAgentId, pinned: true } : null);
  }, [selectedAgentId, frame?.fork_id, mapTick, runId]);

  const paint = useCallback((now: number) => {
    paintLiveCityFrame(
      now,
      scene.current,
      playback.current,
      {
        chipRefs,
        wakeRefs,
        detailRefs,
        detailWakeRefs,
        detailParked,
        chipClass,
        detailClass,
        crowdRefs,
        anonRefs,
        statRefs,
        statText,
        lockRef,
        fieldRef,
        clockHand,
        scrubInputRef,
        navigationTransform,
        lastFrame,
      },
      setPhase,
      cameraPositionRef,
    );
  }, [cameraPositionRef]);

  useEffect(() => {
    if (typeof document === "undefined") return;
    const onVisibility = () => setPageHidden(document.hidden);
    document.addEventListener("visibilitychange", onVisibility);
    return () => document.removeEventListener("visibilitychange", onVisibility);
  }, []);

  /* Every new committed day starts paused at its first placement. */
  useLayoutEffect(() => {
    playback.current = { elapsed: 0, startedAt: null, speed: playback.current.speed };
    lastFrame.current = null;
    if (scrubInputRef.current) scrubInputRef.current.value = "0";
    setPlaybackPlaying(false);
    paint(performance.now());
  }, [runId, frame?.fork_id, mapTick, visibleKey, paint]);

  /*
   * Scene and first placement in one layout effect: the chips are written to
   * their recorded positions before the browser paints, so no frame ever shows
   * three hundred people stacked at the origin waiting for the loop to start.
   */
  useLayoutEffect(() => {
    scene.current = {
      agents: model.agents, offsets, projection, detail, plan, reducedMotion,
      focusId: focus?.id ?? null,
      navigation: { camera: savedCamera, followId: canFollow ? followId : null, width: size.width, height: size.height },
    };
    cameraPositionRef.current = savedCamera;
    paint(performance.now());
  }, [model.agents, offsets, projection, detail, plan, reducedMotion, focus, paint,
    savedCamera.x, savedCamera.y, savedCamera.zoom, canFollow, followId, size.width, size.height, cameraPositionRef]);

  useLayoutEffect(() => {
    const now = performance.now();
    playback.current = updatePlayback(playback.current, {
      playing: playbackPlaying && mapTick !== null, speed: playbackSpeed,
    }, now);
    paint(now);
  }, [playbackPlaying, playbackSpeed, mapTick === null, paint]);

  useEffect(() => {
    if (!playbackPlaying || pageHidden) { paint(performance.now()); return; }
    if (reducedMotion) {
      const timer = window.setInterval(() => paint(performance.now()), 1000);
      return () => window.clearInterval(timer);
    }
    let handle = 0;
    const step = (now: number) => {
      paint(now);
      handle = window.requestAnimationFrame(step);
    };
    handle = window.requestAnimationFrame(step);
    return () => window.cancelAnimationFrame(handle);
  }, [paint, reducedMotion, playbackPlaying, pageHidden]);

  useEffect(() => {
    if (!focus?.pinned) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setFocus(null);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [focus?.pinned]);

  /*
   * The motion-truth probe. A screenshot cannot show movement and cannot show
   * where movement came from, so the surface publishes its own numbers: the
   * camera, and for every chip the pixel it is drawn at, the de-collision
   * offset included in that pixel, and the recorded placements it is between.
   * A checker can then re-derive the answer from the validated world.map projection and disagree.
   */
  useEffect(() => {
    const probe = () => buildLiveCityProbe(
      mapTick,
      lastFrame.current,
      scene.current,
      playback.current,
      navigationTransform.current,
    );
    const host = window as unknown as { __liveCityProbe?: () => unknown };
    host.__liveCityProbe = probe;
    return () => { delete host.__liveCityProbe; };
  }, [mapTick]);

  /* ---------------------------------------------------------- the frame -- */

  const territories = useMemo(
    () => buildTerritories(model.regions, model.places, projection, size.height),
    [model.regions, model.places, projection, size.height],
  );
  const graticule = useMemo(
    () => buildGraticule(projection, model.bounds),
    [projection, model.bounds],
  );
  const crowdMarks = useMemo(
    () => buildCrowdMarks(model.crowds, model.regions, discs, projection),
    [model.crowds, model.regions, discs, projection],
  );
  const anonMarks = useMemo(
    () => buildAnonMarks(model.anonymous, projection),
    [model.anonymous, projection],
  );
  const detailCrowdMarks = useMemo(
    () => buildDetailCrowdMarks(detail, discs, crowdMarks),
    [detail, discs, crowdMarks],
  );
  const detailFrame = useMemo(() => {
    if (!detail || !projection) return null;
    const topLeft = projection.project(detail.camera.window.minX, detail.camera.window.minY);
    const bottomRight = projection.project(detail.camera.window.maxX, detail.camera.window.maxY);
    return {
      x: topLeft.x,
      y: topLeft.y,
      width: Math.max(1, bottomRight.x - topLeft.x),
      height: Math.max(1, bottomRight.y - topLeft.y),
    };
  }, [detail, projection]);
  const corridors = useMemo(
    () => buildCorridors(projection, model.agents, offsets, plan.legs, phase.legIndex),
    [projection, model.agents, offsets, plan.legs, phase.legIndex],
  );

  /* The person being followed, drawn as their whole recorded day: the closed
     path through their three placements, which is the entire itinerary. */
  const focusDay = useMemo(() => {
    if (!focusAgent || !projection) return null;
    const points = focusAgent.anchors.map(anchor => projection.project(anchor.x, anchor.y));
    return {
      path: `M ${points.map(point => `${point.x.toFixed(1)} ${point.y.toFixed(1)}`).join(" L ")} Z`,
      points,
    };
  }, [focusAgent, projection]);

  const { legIndex, nearIndex } = phase;
  const leg = plan.legs[legIndex] ?? plan.legs[0];
  const fromCopy = BEAT_COPY[leg?.fromSlot ?? "morning"] ?? BEAT_COPY.morning;
  const toCopy = BEAT_COPY[leg?.toSlot ?? "business"] ?? BEAT_COPY.business;
  const nearSlot = DAY_SLOTS[nearIndex] as string;
  const nearCopy = BEAT_COPY[nearSlot] ?? BEAT_COPY.morning;
  /* The sky follows the people: it hands over at the half-way point of each leg,
     so departure and arrival are both legible from the field alone. */
  const skyBeat = nearSlot;
  const unresolved = loading || !frame || !projection;
  const legSeconds = leg ? Math.round(leg.ms / 1000) : 0;
  /* Every move the tick records, summed over the legs — the denominator the
     clock's wall time is a share of. */
  const dayMoves = plan.movers.reduce((sum: number, movers: number) => sum + movers, 0);

  const agentUnder = (target: EventTarget | null): number | null => {
    const node = (target as HTMLElement | null)?.closest?.("[data-agent-id]") as HTMLElement | null;
    const id = Number(node?.dataset?.agentId);
    return Number.isFinite(id) ? id : null;
  };
  const onChipPointer = (event: ReactPointerEvent<HTMLDivElement>) => {
    const id = agentUnder(event.target);
    if (id === null) return;
    setFocus(current => (current?.pinned ? current : { id, pinned: false }));
  };
  const activeRovingAgentId = useMemo(() => {
    if (rovingAgentId != null && model.agents.some(agent => agent.id === rovingAgentId)) {
      return rovingAgentId;
    }
    if (focus?.id != null && model.agents.some(agent => agent.id === focus.id)) {
      return focus.id;
    }
    if (selectedAgentId != null && model.agents.some(agent => agent.id === selectedAgentId)) {
      return selectedAgentId;
    }
    return model.agents[0]?.id ?? null;
  }, [rovingAgentId, focus?.id, selectedAgentId, model.agents]);

  const moveChipFocus = useCallback((currentIdx: number, nextIdx: number) => {
    const target = model.agents[nextIdx];
    if (!target || nextIdx === currentIdx) return;
    setRovingAgentId(target.id);
    chipRefs.current.get(target.id)?.focus();
  }, [model.agents]);

  const onChipClick = (event: ReactMouseEvent<HTMLDivElement>) => {
    const id = agentUnder(event.target);
    const selected = id === null || (focus?.id === id && focus.pinned) ? null : id;
    if (id !== null) setRovingAgentId(id);
    setFocus(selected === null ? null : { id: selected, pinned: true });
    if (selected !== null) onSelectAgent(selected);
  };
  return <section className="recorded-day" aria-label="Recorded day playback">
    <header className="recorded-day__header">
      <h3>The recorded day</h3>
      <span>{historical ? "Historical view" : "Latest committed day"}</span>
      <span>Tick {mapTick ?? "—"} · {fromCopy.label} → {toCopy.label}</span>
      {!historical && frame && <button type="button" onClick={onPinDay}>Pin this day</button>}
    </header>
    <aside className="live-city__clock" ref={clockHand} aria-label="Recorded day playback controls">
      <div className="live-city__playback">
        <button type="button" className="button" disabled={unresolved || Boolean(mapError) || !model.agents.length}
          onClick={() => setPlaybackPlaying(current => !current)}
          aria-pressed={playbackPlaying}>
          {playbackPlaying ? "Pause playback" : "Play recorded day"}
        </button>
        <button type="button" className="button" disabled={unresolved || Boolean(mapError) || !model.agents.length}
          onClick={() => {
            playback.current = { elapsed: 0, startedAt: null, speed: playbackSpeed };
            if (scrubInputRef.current) scrubInputRef.current.value = "0";
            setPlaybackPlaying(false); paint(performance.now());
          }}>Restart playback</button>
        <label>Playback speed <select value={playbackSpeed} onChange={event => setPlaybackSpeed(Number(event.target.value))}>
          {[0.5, 1, 2, 4].map(speed => <option key={speed} value={speed}>{speed}×</option>)}
        </select></label>
        {model.agents.length > 0 && (
          <label className="live-city__follow">
            <span>Inspect resident</span>
            <select
              aria-label="Select a resident on the recorded city map"
              value={focus?.pinned ? focus.id : ""}
              onChange={event => {
                const raw = event.target.value;
                if (!raw) {
                  setFocus(null);
                  return;
                }
                const nextId = Number(raw);
                if (Number.isFinite(nextId)) {
                  setRovingAgentId(nextId);
                  setFocus({ id: nextId, pinned: true });
                  onSelectAgent(nextId);
                }
              }}
            >
              <option value="">All residents ({model.agents.length})</option>
              {model.agents.map(agent => (
                <option key={agent.id} value={agent.id}>
                  {agent.name || `Resident #${agent.id}`}{agent.occupation ? ` · ${agent.occupation}` : ""}
                </option>
              ))}
            </select>
          </label>
        )}
        <button type="button" className="recorded-day__open-evidence" onClick={onOpenEvidence}>Open selected evidence</button>
        <span role="status" aria-live="polite">{playbackPlaying ? "Playing" : "Paused"} · display time only</span>
      </div>
      <div className="live-city__leg-track"><i /></div>
      <div className="live-city__day-track"><i /></div>
      <div className="live-city__scrubber" role="group" aria-label="Recorded day timeline scrubber" style={{ display: "flex", alignItems: "center", gap: "0.5rem", marginTop: "0.35rem" }}>
        <button
          type="button"
          className="button"
          aria-label="Previous day event"
          disabled={unresolved || Boolean(mapError) || !model.agents.length}
          onClick={() => {
            const now = performance.now();
            playback.current = stepPlaybackToEvent(playback.current, scrubMarkers, -1, dayDurationMs, now);
            paint(now);
          }}
        >‹</button>
        <input
          ref={scrubInputRef}
          type="range"
          min={0}
          max={dayDurationMs}
          step={250}
          defaultValue={0}
          aria-label="Scrub recorded day position"
          disabled={unresolved || Boolean(mapError) || !model.agents.length}
          style={{ flex: 1 }}
          onChange={event => {
            const next = Number(event.target.value);
            const now = performance.now();
            playback.current = seekPlayback(playback.current, next, dayDurationMs, now);
            paint(now);
          }}
        />
        <button
          type="button"
          className="button"
          aria-label="Next day event"
          disabled={unresolved || Boolean(mapError) || !model.agents.length}
          onClick={() => {
            const now = performance.now();
            playback.current = stepPlaybackToEvent(playback.current, scrubMarkers, 1, dayDurationMs, now);
            paint(now);
          }}
        >›</button>
      </div>
    </aside>

    <CityCameraControls getCamera={() => cameraPositionRef.current} onCameraChange={onCameraChange}
      disabled={unresolved || Boolean(mapError)} canFocus={selectedAgentId != null && model.agents.some(agent => agent.id === selectedAgentId)}
      onFocus={() => {
        const point = selectedAgentId == null ? null : lastFrame.current?.positions.get(selectedAgentId);
        if (projection && point) onCameraChange(recordedPointCamera(projection, point, savedCamera.zoom));
      }} />
    {followId != null && <p className="recorded-day__follow-status" role="status">{canFollow
      ? `Following person #${followId} through recorded placements. Camera motion uses display time.`
      : `Follow paused for person #${followId}: no visible, living person with public recorded placements in this frame.`}</p>}
    <p className="recorded-day__truth">Routes shown are <strong>illustrative</strong> interpolations between recorded placements — not measured street travel. Playback does not advance the world.
      {!historical && " A newly committed day resets playback to paused. Pin this day to keep watching it."}</p>
    {frame && !error && <p className="recorded-day__coverage">
      <b>{model.counts.agents} of {visibleAgentIds.length}</b> visible residents have recorded placements.
      {visibleAgentIds.length > model.counts.agents && ` ${visibleAgentIds.length - model.counts.agents} unavailable or withheld.`}
    </p>}
    <div className="live-city live-city--embedded" data-beat={skyBeat} ref={frameRef}>
    <div className="live-city__field" data-beat={skyBeat} ref={fieldRef}>
      <LiveCityTerrainAndTalk
        projection={projection}
        size={size}
        graticule={graticule}
        territories={territories}
        places={model.places}
        corridors={corridors}
        detailFrame={detailFrame}
        focusDay={focusDay}
        nearIndex={phase.nearIndex}
        talk={talk}
        drawnTalk={drawnTalk}
      />

      {projection && <div
        className="live-city__chips"
        role="group"
        aria-label="Recorded residents on city map"
        onPointerOver={onChipPointer}
        onPointerLeave={() => setFocus(current => (current?.pinned ? current : null))}
        onBlur={event => {
          if (!event.currentTarget.contains(event.relatedTarget as Node | null)) {
            setFocus(current => (current?.pinned ? current : null));
          }
        }}
        onClick={onChipClick}
      >
        {model.agents.map((agent, idx) => <button
          key={agent.id}
          type="button"
          className="live-city__chip"
          data-agent-id={agent.id}
          data-haul={agent.longHaul ? "1" : undefined}
          data-dense={dense.has(agent.id) ? "1" : undefined}
          tabIndex={agent.id === activeRovingAgentId ? 0 : -1}
          aria-pressed={Boolean(focus?.pinned && focus.id === agent.id)}
          aria-label={`${agent.name || `Resident #${agent.id}`}${agent.occupation ? `, ${agent.occupation}` : ""}`}
          onFocus={() => {
            setRovingAgentId(agent.id);
            setFocus(current => (current?.pinned ? current : { id: agent.id, pinned: false }));
          }}
          onKeyDown={event => {
            if (event.key === "ArrowRight" || event.key === "ArrowDown") {
              event.preventDefault();
              event.stopPropagation();
              moveChipFocus(idx, (idx + 1) % model.agents.length);
            } else if (event.key === "ArrowLeft" || event.key === "ArrowUp") {
              event.preventDefault();
              event.stopPropagation();
              moveChipFocus(idx, (idx - 1 + model.agents.length) % model.agents.length);
            } else if (event.key === "Home") {
              event.preventDefault();
              event.stopPropagation();
              moveChipFocus(idx, 0);
            } else if (event.key === "End") {
              event.preventDefault();
              event.stopPropagation();
              moveChipFocus(idx, model.agents.length - 1);
            }
          }}
          ref={node => {
            if (node) chipRefs.current.set(agent.id, node);
            else {
              chipRefs.current.delete(agent.id);
              chipClass.current.delete(agent.id);
            }
          }}
        >
          <i
            className="live-city__wake"
            aria-hidden="true"
            ref={node => {
              if (node) wakeRefs.current.set(agent.id, node);
              else wakeRefs.current.delete(agent.id);
            }}
          />
        </button>)}
      </div>}

      <LiveCityOverlayMarks
        projection={projection}
        crowdMarks={crowdMarks}
        anonMarks={anonMarks}
        territories={territories}
        crowdRefs={crowdRefs}
        anonRefs={anonRefs}
      />

      <div
        className={`live-city__lockon${focusAgent ? " is-on" : ""}${focus?.pinned ? " is-pinned" : ""}`}
        ref={lockRef}
      >
        <i aria-hidden="true" />
        {focusAgent && <div className="live-city__lockon-plate">
          <strong>{focusAgent.name}</strong>
          <span>{humanize(focusAgent.occupation || focusAgent.role || "resident")}</span>
          <ol>
            {focusAgent.anchors.map(anchor => <li key={anchor.slot}>
              <b>{BEAT_COPY[anchor.slot]?.label ?? anchor.slot}</b>
              <span>{anchor.placeName || humanize(anchor.placeKind)}</span>
              {!anchor.recorded && <em>not recorded — held</em>}
            </li>)}
          </ol>
          <p>{focus?.pinned ? "Pinned · Esc to release" : "Click to pin"}</p>
        </div>}
      </div>
    </div>

    <LiveCityDetailInset
      detail={detail}
      detailSlot={detailSlot}
      detailMembers={detailMembers}
      detailCrowdMarks={detailCrowdMarks}
      detailRefs={detailRefs}
      detailClass={detailClass}
      detailWakeRefs={detailWakeRefs}
      detailParked={detailParked}
      crowdRefs={crowdRefs}
      unresolved={unresolved}
      mapError={mapError}
      model={model}
      mapTick={mapTick}
      leg={leg}
      nearCopy={nearCopy}
    />
    </div>
    <LiveCityFooterNotes
      statRefs={statRefs}
      statText={statText}
      conversations={conversations}
      conversationsLoading={conversationsLoading}
      conversationsError={conversationsError}
      legSeconds={legSeconds}
      leg={leg}
      dayMoves={dayMoves}
      talk={talk}
      nearIndex={phase.nearIndex}
      model={model}
      detail={detail}
      drawnTalk={drawnTalk}
      mapTick={mapTick}
      runId={runId}
      reducedMotion={reducedMotion}
    />
  </section>;
}
