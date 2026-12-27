import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  MAP_VIEW_W,
  MAP_VIEW_H,
  assignBuildingsToLots,
  buildCityGrid,
  computeCitizenMotion,
  type GridPoint,
  type IsoPoint,
  type PlacedBuilding,
} from "./cityIsoLayout";
import {
  DARK_PALETTE,
  LIGHT_PALETTE,
  tierColor,
  type CivBuilding,
  type CivCitizen,
  type CivCity,
  type CivCommParticipant,
  type CivCommTurn,
  type CivConversation,
  type CivCorridor,
  type CommArcEntry,
  type CraneRefEntry,
  type SmokeRefEntry,
} from "./civilizationMapTypes";
import {
  CitizenSpriteBody,
  CityInfrastructureContent,
  CityTreesContent,
  CivilizationMapCanalAmbience,
  CivilizationMapPlazaAmbience,
  CivilizationMapSvgDefs,
  IslandGroundContent,
} from "./CivilizationMapStaticLayers";
import { applyCivilizationAnimationFrame } from "./civilizationMapAnimation";
import { CivilizationMapBuildings } from "./CivilizationMapBuildings";
import {
  CivilizationBuildingPopover,
  CivilizationMapArcsAndLabels,
  CivilizationMapDockAndFooter,
  CivilizationMapToolbar,
  CivilizationWorldAtlas,
} from "./CivilizationMapOverlays";

export type {
  CivBuilding,
  CivCitizen,
  CivCity,
  CivCommParticipant,
  CivCommTurn,
  CivConversation,
  CivCorridor,
};

const StaticIslandGround = memo(IslandGroundContent);
const StaticCityInfrastructure = memo(CityInfrastructureContent);
const StaticCityTrees = memo(CityTreesContent);

export function CivilizationMap({
  cities,
  corridors,
  buildings,
  citizens,
  conversations,
  routedModels,
  modelCohorts,
  selectedCityId,
  onSelectCity,
  selectedCitizenId,
  locateCitizenId,
  onSelectCitizen,
  spotlightConvId,
  onSpotlightConv,
  onOpenCommInConsole,
  locateCitizenNonce,
  locateConvNonce,
  paused = false,
  theme,
}: {
  cities: CivCity[];
  corridors: CivCorridor[];
  buildings: CivBuilding[];
  citizens: CivCitizen[];
  conversations: CivConversation[];
  routedModels?: Record<string, string>;
  modelCohorts?: Array<{ name: string; model?: string }>;
  selectedCityId: number;
  onSelectCity: (cityId: number) => void;
  selectedCitizenId: number | null;
  locateCitizenId?: number | null;
  onSelectCitizen: (agentId: number) => void;
  spotlightConvId: string | null;
  onSpotlightConv: (convId: string | null) => void;
  onOpenCommInConsole?: (convId: string) => void;
  locateCitizenNonce?: number;
  locateConvNonce?: number;
  paused?: boolean;
  theme: "dark" | "light";
}) {
  const pal = theme === "dark" ? DARK_PALETTE : LIGHT_PALETTE;
  const [viewMode, setViewMode] = useState<"city" | "atlas">("city");
  const [showDock, setShowDock] = useState(true);
  const [showArcs, setShowArcs] = useState(true);
  const [showLabels, setShowLabels] = useState(true);
  const [reducedMotion, setReducedMotion] = useState(() => (
    typeof window !== "undefined" && Boolean(window.matchMedia?.("(prefers-reduced-motion: reduce)").matches)
  ));
  const [motionEnabled, setMotionEnabled] = useState(() => (
    !(typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches)
  ));
  const [pageHidden, setPageHidden] = useState(() => (
    typeof document !== "undefined" ? document.hidden : false
  ));
  const [rotationPaused, setRotationPaused] = useState(() => (
    typeof window !== "undefined" && Boolean(window.matchMedia?.("(prefers-reduced-motion: reduce)").matches)
  ));
  const [dockFocusedOrHovered, setDockFocusedOrHovered] = useState(false);

  const [selectedBuildingId, setSelectedBuildingId] = useState<string | null>(null);
  const [hoveredBuildingId, setHoveredBuildingId] = useState<string | null>(null);
  const [hoveredCitizenId, setHoveredCitizenId] = useState<number | null>(null);
  const [focusedCitizenId, setFocusedCitizenId] = useState<number | null>(null);
  const [rovingCitizenId, setRovingCitizenId] = useState<number | null>(null);
  const [autoConvIndex, setAutoConvIndex] = useState(0);

  const svgRef = useRef<SVGSVGElement | null>(null);
  const buildingPopoverRef = useRef<HTMLDivElement | null>(null);
  const quotesToggleRef = useRef<HTMLButtonElement | null>(null);
  const buildingTriggerRefs = useRef(new Map<string, SVGGElement>());
  const citizenTriggerRefs = useRef(new Map<number, SVGGElement>());
  const citizenLegLRefs = useRef(new Map<number, SVGLineElement>());
  const citizenLegRRefs = useRef(new Map<number, SVGLineElement>());
  const shimmerRefs = useRef(new Map<number, SVGLineElement>());
  const boatRef = useRef<SVGGElement | null>(null);
  const fountainRippleRef = useRef<SVGEllipseElement | null>(null);
  const vehicleRefs = useRef(new Map<string, SVGGElement>());
  const craneRefs = useRef(new Map<string, CraneRefEntry>());
  const beaconRefs = useRef(new Map<string, SVGCircleElement>());
  const smokeRefs = useRef(new Map<string, SmokeRefEntry>());
  const commPulseRefs = useRef(new Map<string, SVGCircleElement>());
  const citizenLivePosRef = useRef(new Map<number, IsoPoint>());
  const closeFocusTimerRef = useRef<number | null>(null);
  const animSecRef = useRef(0);

  // Listen live to OS prefers-reduced-motion changes
  useEffect(() => {
    if (typeof window === "undefined" || !window.matchMedia) return;
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    const onChange = (e: MediaQueryListEvent) => {
      setReducedMotion(e.matches);
      if (e.matches) {
        setMotionEnabled(false);
        setRotationPaused(true);
      }
    };
    mq.addEventListener?.("change", onChange);
    return () => mq.removeEventListener?.("change", onChange);
  }, []);

  // Pause map animation whenever tab/document is backgrounded
  useEffect(() => {
    if (typeof document === "undefined") return;
    const onVisibility = () => setPageHidden(document.hidden);
    document.addEventListener("visibilitychange", onVisibility);
    return () => document.removeEventListener("visibilitychange", onVisibility);
  }, []);

  // Clean up any pending popover focus-return timer on unmount
  useEffect(() => () => {
    if (closeFocusTimerRef.current !== null) {
      window.clearTimeout(closeFocusTimerRef.current);
      closeFocusTimerRef.current = null;
    }
  }, []);

  // Camera transform (pan/zoom inside viewBox)
  const [zoom, setZoom] = useState(1.0);
  const zoomRef = useRef(zoom);
  zoomRef.current = zoom;
  const [pan, setPan] = useState<IsoPoint>({ x: 0, y: 0 });
  const dragRef = useRef<{ x: number; y: number; startPanX: number; startPanY: number } | null>(null);

  const clampPan = useCallback((x: number, y: number, z: number): IsoPoint => {
    const maxX = Math.max(0, (z - 0.85) * 380);
    const maxY = Math.max(0, (z - 0.85) * 230);
    return {
      x: Math.max(-maxX, Math.min(maxX, x)),
      y: Math.max(-maxY, Math.min(maxY, y)),
    };
  }, []);

  const closeBuildingPopover = useCallback(() => {
    const prevId = selectedBuildingId;
    setSelectedBuildingId(null);
    if (closeFocusTimerRef.current !== null) {
      window.clearTimeout(closeFocusTimerRef.current);
      closeFocusTimerRef.current = null;
    }
    if (prevId) {
      closeFocusTimerRef.current = window.setTimeout(() => {
        closeFocusTimerRef.current = null;
        buildingTriggerRefs.current.get(prevId)?.focus();
      }, 0);
    }
  }, [selectedBuildingId]);

  useEffect(() => {
    if (!selectedBuildingId) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented) return;
      if (e.key === "Escape") closeBuildingPopover();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [selectedBuildingId, closeBuildingPopover]);

  const activeCity = useMemo(
    () => cities.find(c => c.id === selectedCityId) || cities[0] || null,
    [cities, selectedCityId],
  );

  const cityBuildings = useMemo(
    () => buildings.filter(b => !activeCity || b.region_id === activeCity.id),
    [buildings, activeCity],
  );

  const cityCitizens = useMemo(
    () => citizens.filter(c => c.alive && (!activeCity || c.region_id === activeCity.id)),
    [citizens, activeCity],
  );

  const citizenById = useMemo(() => {
    const m = new Map<number, CivCitizen>();
    for (const c of cityCitizens) m.set(c.id, c);
    return m;
  }, [cityCitizens]);

  const grid = useMemo(
    () => buildCityGrid(cityBuildings.length, activeCity?.max_ring ?? 0, cityCitizens.length),
    [cityBuildings.length, activeCity?.max_ring, cityCitizens.length],
  );

  const layout = useMemo(
    () => assignBuildingsToLots(cityBuildings, grid, cityCitizens.length),
    [cityBuildings, grid, cityCitizens.length],
  );

  const stagedConversations = useMemo(() => {
    const out: CivConversation[] = [];
    for (const conv of conversations) {
      if (conv.participants.length === 0) continue;
      if (!conv.participants.some(p => citizenById.has(p.id))) continue;
      out.push(conv);
      if (out.length >= 4) break;
    }
    return out;
  }, [conversations, citizenById]);

  const pinnedConv = useMemo(
    () => (spotlightConvId ? conversations.find(c => c.id === spotlightConvId) || null : null),
    [conversations, spotlightConvId],
  );

  const displayedConvs = useMemo(() => {
    const list = [...stagedConversations];
    if (pinnedConv && !list.some(c => c.id === pinnedConv.id)) list.unshift(pinnedConv);
    return list.slice(0, 4);
  }, [stagedConversations, pinnedConv]);

  // Auto-rotate spotlight every 7s unless pinned, paused, hovered, focused, or hidden
  useEffect(() => {
    if (spotlightConvId || rotationPaused || paused || pageHidden || dockFocusedOrHovered || displayedConvs.length <= 1) return;
    const id = window.setInterval(() => {
      setAutoConvIndex(i => (i + 1) % displayedConvs.length);
    }, 7000);
    return () => window.clearInterval(id);
  }, [spotlightConvId, rotationPaused, paused, pageHidden, dockFocusedOrHovered, displayedConvs.length]);

  const activeDockConv = useMemo(() => {
    if (pinnedConv) return pinnedConv;
    if (displayedConvs.length === 0) return null;
    return displayedConvs[autoConvIndex % displayedConvs.length];
  }, [pinnedConv, displayedConvs, autoConvIndex]);

  // Place conversing pairs facing each other at scenic Civic Park / plaza spots
  const conversationAnchors = useMemo(() => {
    const anchors = new Map<number, { point: GridPoint; facing: -1 | 1; convId: string }>();
    displayedConvs.forEach((conv, idx) => {
      const spot = grid.conversationSpots[idx % grid.conversationSpots.length];
      const parts = conv.participants.slice(0, 2);
      if (parts.length === 1) {
        if (!anchors.has(parts[0].id)) anchors.set(parts[0].id, { point: spot, facing: 1, convId: conv.id });
        return;
      }
      parts.forEach((p, pidx) => {
        if (anchors.has(p.id)) return;
        const dx = pidx === 0 ? -0.24 : 0.24;
        anchors.set(p.id, { point: { gx: spot.gx + dx, gy: spot.gy }, facing: pidx === 0 ? 1 : -1, convId: conv.id });
      });
    });
    return anchors;
  }, [displayedConvs, grid.conversationSpots]);

  // Move focus into the building inspector popover when opened for keyboard users (SC 2.4.3)
  useEffect(() => {
    if (selectedBuildingId && viewMode === "city") {
      buildingPopoverRef.current?.focus();
    }
  }, [selectedBuildingId, viewMode]);

  const citizenFrames = useMemo(() => {
    return cityCitizens
      .map(cit => ({
        citizen: cit,
        frame: computeCitizenMotion(
          cit,
          layout.byPlaceId,
          conversationAnchors.get(cit.id),
          0,
          motionEnabled && !reducedMotion,
          grid,
        ),
      }))
      .sort((a, b) => (a.frame.point.gx + a.frame.point.gy) - (b.frame.point.gx + b.frame.point.gy));
  }, [cityCitizens, layout.byPlaceId, conversationAnchors, motionEnabled, reducedMotion, grid]);

  const frameByCitizenId = useMemo(() => {
    const m = new Map<number, IsoPoint>();
    for (const item of citizenFrames) m.set(item.citizen.id, item.frame.screen);
    return m;
  }, [citizenFrames]);

  useEffect(() => {
    const next = new Map<number, IsoPoint>();
    for (const item of citizenFrames) next.set(item.citizen.id, item.frame.screen);
    citizenLivePosRef.current = next;
  }, [citizenFrames]);

  const activeRovingCitizenId = useMemo(() => {
    if (rovingCitizenId != null && citizenById.has(rovingCitizenId)) return rovingCitizenId;
    if (selectedCitizenId != null && citizenById.has(selectedCitizenId)) return selectedCitizenId;
    if (locateCitizenId != null && citizenById.has(locateCitizenId)) return locateCitizenId;
    const talking = citizenFrames.find(item => item.frame.conversing)?.citizen.id;
    return talking ?? citizenFrames[0]?.citizen.id ?? null;
  }, [rovingCitizenId, selectedCitizenId, locateCitizenId, citizenById, citizenFrames]);

  const moveCitizenFocus = useCallback((currentIdx: number, nextIdx: number) => {
    const target = citizenFrames[nextIdx]?.citizen;
    if (!target || nextIdx === currentIdx) return;
    setRovingCitizenId(target.id);
    citizenTriggerRefs.current.get(target.id)?.focus();
  }, [citizenFrames]);

  const lastLocateRef = useRef({ citizen: 0, conv: 0 });
  const handleToggleBuilding = useCallback(
    (id: string) => setSelectedBuildingId(cur => (cur === id ? null : id)),
    [],
  );

  // Locate citizen camera centering (clamped neatly inside bounds; fires once per locate click)
  useEffect(() => {
    const targetId = locateCitizenId ?? selectedCitizenId;
    if (!locateCitizenNonce || locateCitizenNonce === lastLocateRef.current.citizen || targetId == null) return;
    const pt = citizenLivePosRef.current.get(targetId) ?? frameByCitizenId.get(targetId);
    if (!pt) return;
    lastLocateRef.current.citizen = locateCitizenNonce;
    setViewMode("city");
    const targetZoom = Math.max(zoomRef.current, 1.3);
    setZoom(targetZoom);
    setPan(clampPan((MAP_VIEW_W / 2 - pt.x) * targetZoom, (MAP_VIEW_H / 2 - pt.y) * targetZoom, targetZoom));
  }, [locateCitizenNonce, locateCitizenId, selectedCitizenId, selectedCityId, frameByCitizenId, clampPan]);

  // Spotlight conversation camera centering (gentle zoom; fires once per locate click)
  useEffect(() => {
    if (!locateConvNonce || locateConvNonce === lastLocateRef.current.conv || !spotlightConvId) return;
    lastLocateRef.current.conv = locateConvNonce;
    setViewMode("city");
    setShowDock(true);
    setShowArcs(true);
    const conv = conversations.find(c => c.id === spotlightConvId);
    if (!conv || conv.participants.length === 0) return;
    const p0 = citizenLivePosRef.current.get(conv.participants[0].id) ?? frameByCitizenId.get(conv.participants[0].id);
    const p1 = conv.participants[1]
      ? (citizenLivePosRef.current.get(conv.participants[1].id) ?? frameByCitizenId.get(conv.participants[1].id))
      : undefined;
    const anchor = p0 && p1 ? { x: (p0.x + p1.x) / 2, y: (p0.y + p1.y) / 2 } : (p0 ?? p1);
    if (!anchor) return;
    const curZoom = zoomRef.current;
    const targetZoom = Math.max(1.0, Math.min(1.22, curZoom < 1.1 ? 1.15 : curZoom));
    setZoom(targetZoom);
    setPan(clampPan((MAP_VIEW_W / 2 - anchor.x) * targetZoom, (MAP_VIEW_H / 2 - anchor.y) * targetZoom, targetZoom));
  }, [locateConvNonce, spotlightConvId, selectedCityId, pinnedConv?.id, conversations, frameByCitizenId, clampPan]);

  const resetCamera = useCallback(() => {
    setZoom(1.0);
    setPan({ x: 0, y: 0 });
  }, []);

  const nudgePan = useCallback((dx: number, dy: number) => {
    setPan(p => clampPan(p.x + dx, p.y + dy, Math.max(zoom, 1.05)));
  }, [clampPan, zoom]);

  const selectedBuilding: PlacedBuilding<CivBuilding> | null = useMemo(
    () => (selectedBuildingId ? layout.byId.get(selectedBuildingId) || null : null),
    [selectedBuildingId, layout.byId],
  );

  // Communication arcs (staggered pulse timings!)
  const commArcs = useMemo(() => {
    const arcs: CommArcEntry[] = [];
    displayedConvs.forEach((conv, idx) => {
      const p0 = conv.participants[0];
      const p1 = conv.participants[1];
      if (!p0 || !p1) return;
      const a = frameByCitizenId.get(p0.id);
      const b = frameByCitizenId.get(p1.id);
      if (!a || !b) return;
      const midX = (a.x + b.x) / 2;
      const dist = Math.hypot(b.x - a.x, b.y - a.y);
      const lift = Math.max(38, Math.min(86, dist * 0.42 + 30));
      arcs.push({
        id: conv.id,
        idx,
        a,
        b,
        ctrl: { x: midX, y: Math.min(a.y, b.y) - lift },
        source: conv.source,
        isActive: activeDockConv?.id === conv.id,
      });
    });
    return arcs;
  }, [displayedConvs, frameByCitizenId, activeDockConv?.id]);

  // Collapse repetitive residential building labels into ONE clean "Homes (N)" district sign at default zoom
  const residentialClusterLabel = useMemo(() => {
    const res = layout.placed.filter(pb => {
      const t = pb.data.building_type.toLowerCase();
      return t === "residential_district" || t === "housing";
    });
    if (res.length <= 1 || zoom >= 1.32) return null;
    const avgX = res.reduce((acc, r) => acc + r.screenCenter.x, 0) / res.length;
    const avgY = res.reduce((acc, r) => acc + r.screenCenter.y - r.heightPx, 0) / res.length;
    return { count: res.length, x: avgX, y: avgY - 12 };
  }, [layout.placed, zoom]);

  const cameraTransform = `translate(${(MAP_VIEW_W / 2 + pan.x).toFixed(1)}, ${(MAP_VIEW_H / 2 + pan.y).toFixed(1)}) scale(${zoom.toFixed(3)}) translate(${(-MAP_VIEW_W / 2).toFixed(1)}, ${(-MAP_VIEW_H / 2).toFixed(1)})`;

  const onPointerDown = (e: React.PointerEvent<SVGSVGElement>) => {
    if ((e.target as Element).closest?.("[data-interactive='true']")) return;
    if (zoom <= 1.02 && window.innerWidth <= 640) return;
    dragRef.current = { x: e.clientX, y: e.clientY, startPanX: pan.x, startPanY: pan.y };
    e.currentTarget.setPointerCapture(e.pointerId);
  };
  const onPointerMove = (e: React.PointerEvent<SVGSVGElement>) => {
    if (!dragRef.current) return;
    const dx = e.clientX - dragRef.current.x;
    const dy = e.clientY - dragRef.current.y;
    setPan(clampPan(dragRef.current.startPanX + dx * 1.15, dragRef.current.startPanY + dy * 1.15, zoom));
  };
  const onPointerUp = () => {
    dragRef.current = null;
  };
  // Non-passive wheel zoom listener (avoids browser passive-listener preventDefault warning)
  useEffect(() => {
    const svg = svgRef.current;
    if (!svg || viewMode !== "city") return;
    const handleWheel = (e: WheelEvent) => {
      e.preventDefault();
      const factor = e.deltaY < 0 ? 1.1 : 0.91;
      const next = Math.max(0.85, Math.min(2.3, zoomRef.current * factor));
      zoomRef.current = next;
      setZoom(next);
      setPan(p => clampPan(p.x, p.y, next));
    };
    svg.addEventListener("wheel", handleWheel, { passive: false });
    return () => svg.removeEventListener("wheel", handleWheel);
  }, [viewMode, clampPan]);
  const onSvgKeyDown = (e: React.KeyboardEvent<SVGSVGElement>) => {
    if (e.target !== e.currentTarget) return;
    if (e.key === "ArrowLeft") { e.preventDefault(); nudgePan(50, 0); }
    else if (e.key === "ArrowRight") { e.preventDefault(); nudgePan(-50, 0); }
    else if (e.key === "ArrowUp") { e.preventDefault(); nudgePan(0, 40); }
    else if (e.key === "ArrowDown") { e.preventDefault(); nudgePan(0, -40); }
  };

  // Ref-driven 60 FPS animation loop (zero React re-renders per frame; pauses when hidden/modal-covered/reduced-motion)
  const applyAnimationFrame = useCallback((sec: number, animated: boolean) => {
    applyCivilizationAnimationFrame(sec, animated, {
      grid,
      citizenFrames,
      byPlaceId: layout.byPlaceId,
      conversationAnchors,
      commArcs,
      refs: {
        shimmerRefs,
        boatRef,
        fountainRippleRef,
        vehicleRefs,
        craneRefs,
        beaconRefs,
        smokeRefs,
        citizenTriggerRefs,
        citizenLegLRefs,
        citizenLegRRefs,
        citizenLivePosRef,
        commPulseRefs,
      },
    });
  }, [grid, citizenFrames, layout.byPlaceId, conversationAnchors, commArcs]);

  const motionAllowed = motionEnabled && !reducedMotion;
  const animateActive = motionAllowed && !paused && !pageHidden && viewMode === "city";

  useEffect(() => {
    if (viewMode !== "city") return;
    if (!animateActive) {
      // Freeze cleanly at animSecRef.current when paused/hidden, or rest pose when motion is off.
      applyAnimationFrame(motionAllowed ? animSecRef.current : 0, motionAllowed);
      return;
    }
    let raf = 0;
    let prevNow = performance.now();
    const tick = (now: number) => {
      const dt = Math.min(0.1, Math.max(0, (now - prevNow) / 1000));
      prevNow = now;
      animSecRef.current += dt;
      applyAnimationFrame(animSecRef.current, true);
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [animateActive, motionAllowed, viewMode, applyAnimationFrame]);

  const dockSpeaker = activeDockConv?.turns[activeDockConv.turns.length - 1] ?? null;
  const dockRecipient = activeDockConv?.participants.find(p => p.id !== dockSpeaker?.agent_id) ?? null;

  const localModel = routedModels?.local || "local";
  const flashModel = routedModels?.flash || "flash";
  const premiumModel = routedModels?.premium || "premium";
  const duplicateTierModels = new Set([localModel, flashModel, premiumModel]).size < 3;
  const localLabel = duplicateTierModels ? `Local · ${localModel}` : localModel;
  const flashLabel = duplicateTierModels ? `Flash · ${flashModel}` : flashModel;
  const premiumLabel = duplicateTierModels ? `Premium · ${premiumModel}` : premiumModel;

  // Deterministic initial canal water taxi position (imperatively updated by rAF)
  const boatPt = grid.project(grid.minX + 0.8, grid.maxY + 0.68, 2);
  const fc = grid.project(grid.fountainCenter.gx, grid.fountainCenter.gy);

  const stageSummary = `${grid.stageLabel} · ${layout.placed.length}/${grid.lots.length} lots${grid.maxRing > 0 ? ` · Ring ${grid.maxRing}` : ""}`;

  return (
    <section className="lc-panel lc-map-panel" aria-labelledby="lc-map-heading">
      <h2 id="lc-map-heading" className="world-os-visually-hidden">Interactive City Map</h2>

      {/* Sleek Single-Row Map Toolbar */}
      <CivilizationMapToolbar
        citiesCount={cities.length}
        stageSummary={stageSummary}
        viewMode={viewMode}
        setViewMode={setViewMode}
        quotesToggleRef={quotesToggleRef}
        showDock={showDock}
        onToggleDock={() => setShowDock(v => !v)}
        showArcs={showArcs}
        onToggleArcs={() => setShowArcs(v => !v)}
        showLabels={showLabels}
        onToggleLabels={() => setShowLabels(v => !v)}
        motionEnabled={motionEnabled}
        reducedMotion={reducedMotion}
        onToggleMotion={() => setMotionEnabled(v => !v)}
        onZoomOut={() => {
          const next = Math.max(0.85, zoomRef.current / 1.18);
          zoomRef.current = next;
          setZoom(next);
          setPan(p => clampPan(p.x, p.y, next));
        }}
        onResetCamera={resetCamera}
        onZoomIn={() => {
          const next = Math.min(2.3, zoomRef.current * 1.18);
          zoomRef.current = next;
          setZoom(next);
        }}
      />

      <div className="lc-map-wrap">
        {viewMode === "city" ? (
          <svg
            ref={svgRef}
            className={`lc-map-svg ${zoom <= 1.02 ? "is-unzoomed" : ""}`}
            style={{ background: `linear-gradient(180deg, ${pal.skyTop} 0%, ${pal.skyMid} 55%, ${pal.skyBottom} 100%)` }}
            viewBox={`0 0 ${MAP_VIEW_W} ${MAP_VIEW_H}`}
            preserveAspectRatio="xMidYMid meet"
            role="group"
            tabIndex={0}
            aria-label={`Isometric ${grid.stageLabel.toLowerCase()} of ${activeCity?.name || "Foundersburg"} with ${layout.placed.length} of ${grid.lots.length} lots used and ${cityCitizens.length} citizens. Use arrow keys to pan the map, or tab into a citizen and use arrow keys to move between citizens.`}
            onPointerDown={onPointerDown}
            onPointerMove={onPointerMove}
            onPointerUp={onPointerUp}
            onPointerCancel={onPointerUp}
            onKeyDown={onSvgKeyDown}
          >
            <CivilizationMapSvgDefs pal={pal} />

            <g transform={cameraTransform}>
              <StaticIslandGround grid={grid} pal={pal} />

              <CivilizationMapCanalAmbience grid={grid} pal={pal} theme={theme} boatPt={boatPt} shimmerRefs={shimmerRefs} boatRef={boatRef} />

              <StaticCityInfrastructure grid={grid} pal={pal} theme={theme} />

              <CivilizationMapPlazaAmbience grid={grid} pal={pal} theme={theme} fc={fc} fountainRippleRef={fountainRippleRef} vehicleRefs={vehicleRefs} />

              <StaticCityTrees grid={grid} pal={pal} />

              {/* 2.5D Handcrafted Architectural Buildings (back-to-front painter's order) */}
              <CivilizationMapBuildings
                placed={layout.placed}
                grid={grid}
                pal={pal}
                theme={theme}
                selectedBuildingId={selectedBuildingId}
                hoveredBuildingId={hoveredBuildingId}
                onHoverBuilding={setHoveredBuildingId}
                onToggleBuilding={handleToggleBuilding}
                buildingTriggerRefs={buildingTriggerRefs}
                craneRefs={craneRefs}
                beaconRefs={beaconRefs}
                smokeRefs={smokeRefs}
              />

              {/* Recognizable Articulated Citizens (ref-driven animation + WCAG 2.2 roving tabindex) */}
              <g role="group" aria-label={`Citizens on city map (${citizenFrames.length}). Use arrow keys to move between citizens.`}>
              {citizenFrames.map(({ citizen, frame }, citIdx) => {
                const jacket = tierColor(citizen.model_tier, theme);
                const isSelected = selectedCitizenId === citizen.id;
                const isLocated = locateCitizenId === citizen.id;
                const isHighlighted = isSelected || isLocated;
                const isHovered = hoveredCitizenId === citizen.id;
                const isFocused = focusedCitizenId === citizen.id;
                const isTalking = frame.conversing;
                const isDistressed = citizen.activity_state === "distressed";
                const legOffset = frame.moving ? frame.stride * 3 : 0;

                return (
                  <g
                    key={citizen.id}
                    ref={el => {
                      if (el) citizenTriggerRefs.current.set(citizen.id, el);
                      else citizenTriggerRefs.current.delete(citizen.id);
                    }}
                    data-interactive="true"
                    role="button"
                    tabIndex={citizen.id === activeRovingCitizenId ? 0 : -1}
                    aria-pressed={isSelected}
                    aria-label={`${citizen.name}, ${citizen.occupation}, ${citizen.activity_state || "active"}, ${citizen.model_tier} tier`}
                    transform={`translate(${frame.screen.x.toFixed(1)}, ${frame.screen.y.toFixed(1)})`}
                    style={{ cursor: "pointer" }}
                    onFocus={() => {
                      setRovingCitizenId(citizen.id);
                      setFocusedCitizenId(citizen.id);
                    }}
                    onBlur={() => setFocusedCitizenId(cur => (cur === citizen.id ? null : cur))}
                    onMouseEnter={() => setHoveredCitizenId(citizen.id)}
                    onMouseLeave={() => setHoveredCitizenId(cur => (cur === citizen.id ? null : cur))}
                    onClick={e => {
                      e.stopPropagation();
                      setRovingCitizenId(citizen.id);
                      onSelectCitizen(citizen.id);
                    }}
                    onKeyDown={e => {
                      if (e.key === "Enter" || e.key === " ") {
                        e.preventDefault();
                        e.stopPropagation();
                        onSelectCitizen(citizen.id);
                      } else if (e.key === "ArrowRight" || e.key === "ArrowDown") {
                        e.preventDefault();
                        e.stopPropagation();
                        moveCitizenFocus(citIdx, (citIdx + 1) % citizenFrames.length);
                      } else if (e.key === "ArrowLeft" || e.key === "ArrowUp") {
                        e.preventDefault();
                        e.stopPropagation();
                        moveCitizenFocus(citIdx, (citIdx - 1 + citizenFrames.length) % citizenFrames.length);
                      } else if (e.key === "Home") {
                        e.preventDefault();
                        e.stopPropagation();
                        moveCitizenFocus(citIdx, 0);
                      } else if (e.key === "End") {
                        e.preventDefault();
                        e.stopPropagation();
                        moveCitizenFocus(citIdx, citizenFrames.length - 1);
                      }
                    }}
                  >
                    {/* Enlarged invisible hit zone (>= 24 CSS px target on desktop) */}
                    <circle cx="0" cy="-7" r="14" fill="transparent" />
                    <CitizenSpriteBody
                      citizen={citizen}
                      jacket={jacket}
                      theme={theme}
                      pal={pal}
                      legOffset={legOffset}
                      isHighlighted={isHighlighted}
                      isHovered={isHovered}
                      isFocused={isFocused}
                      isTalking={isTalking}
                      isDistressed={isDistressed}
                      citizenLegLRefs={citizenLegLRefs}
                      citizenLegRRefs={citizenLegRRefs}
                    />
                  </g>
                );
              })}
              </g>

              {/* Glowing Agent-to-Agent Communication Arcs & Hoisted Top Label Layer */}
              <CivilizationMapArcsAndLabels
                showArcs={showArcs}
                commArcs={commArcs}
                commPulseRefs={commPulseRefs}
                showLabels={showLabels}
                selectedBuildingId={selectedBuildingId}
                hoveredBuildingId={hoveredBuildingId}
                residentialClusterLabel={residentialClusterLabel}
                placed={layout.placed}
                pal={pal}
              />
            </g>
          </svg>
        ) : (
          <CivilizationWorldAtlas
            cities={cities}
            corridors={corridors}
            activeCityId={activeCity?.id}
            pal={pal}
            onOpenCity={cityId => {
              onSelectCity(cityId);
              setViewMode("city");
            }}
          />
        )}

        {selectedBuilding && viewMode === "city" && (
          <CivilizationBuildingPopover
            selectedBuilding={selectedBuilding}
            buildingPopoverRef={buildingPopoverRef}
            citizenById={citizenById}
            onClose={closeBuildingPopover}
            onSelectCitizen={onSelectCitizen}
          />
        )}
      </div>

      <CivilizationMapDockAndFooter
        showDock={showDock}
        viewMode={viewMode}
        activeDockConv={activeDockConv}
        dockSpeaker={dockSpeaker}
        dockRecipient={dockRecipient}
        displayedConvs={displayedConvs}
        autoConvIndex={autoConvIndex}
        rotationPaused={rotationPaused}
        theme={theme}
        localLabel={localLabel}
        flashLabel={flashLabel}
        premiumLabel={premiumLabel}
        modelCohorts={modelCohorts}
        onDockActiveChange={setDockFocusedOrHovered}
        onOpenCommInConsole={onOpenCommInConsole}
        onPrevConv={baseIdx => {
          const prevIdx = (baseIdx - 1 + displayedConvs.length) % displayedConvs.length;
          setAutoConvIndex(prevIdx);
          onSpotlightConv(displayedConvs[prevIdx]?.id ?? null);
        }}
        onToggleRotation={curIdx => {
          const nextPaused = !rotationPaused;
          setRotationPaused(nextPaused);
          if (!nextPaused) {
            if (curIdx >= 0) setAutoConvIndex(curIdx);
            onSpotlightConv(null);
          }
        }}
        onNextConv={baseIdx => {
          const nextIdx = (baseIdx + 1) % displayedConvs.length;
          setAutoConvIndex(nextIdx);
          onSpotlightConv(displayedConvs[nextIdx]?.id ?? null);
        }}
        onHideDock={() => {
          setShowDock(false);
          quotesToggleRef.current?.focus();
        }}
      />
    </section>
  );
}
