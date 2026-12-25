import { useEffect, useLayoutEffect, useRef, useState, type RefObject } from "react";
import type { ProjectionEnvelope } from "../generated/worldOs";
import type { legPlan } from "../lib/liveCity.js";

export type Placement = {
  slot: string;
  placeId: number;
  placeName: string | null;
  placeKind: string | null;
  sourceType: string | null;
  x: number;
  y: number;
};
export type Anchor = Placement & { recorded: boolean; regionId: number | null };
export type CityAgent = {
  id: number;
  name: string;
  role: string | null;
  occupation: string | null;
  placements: Record<string, Placement | undefined>;
  anchors: Anchor[];
  missingSlots: string[];
  moves: boolean;
  longHaul: boolean;
};
export type CityPlace = {
  id: number;
  name: string;
  kind: string;
  regionId: number | null;
  capacity: number | null;
  x: number;
  y: number;
  occupancy: Record<string, number> | null;
};
export type CityRegion = {
  id: number;
  name: string;
  currency: string | null;
  population: number | null;
  firms: number | null;
  x: number;
  y: number;
};
export type AnonymousGroup = {
  placeId: number;
  placeName: string | null;
  placeKind: string | null;
  x: number;
  y: number;
  slots: Record<string, number>;
  occupancy: number;
};
export type Crowd = {
  placeId: number;
  name: string | null;
  kind: string | null;
  x: number;
  y: number;
  slots: Record<string, number>;
  peak: number;
};
export type Bounds = { minX: number; minY: number; maxX: number; maxY: number };
export type CityModel = {
  enabled: boolean;
  tick: number | null;
  agents: CityAgent[];
  places: CityPlace[];
  regions: CityRegion[];
  anonymous: AnonymousGroup[];
  crowds: Crowd[];
  bounds: Bounds;
  counts: {
    agents: number;
    places: number;
    recordedPlacements: number;
    commuters: number;
    longHaul: number;
    withoutFullDay: number;
    anonymised: number;
    slots: Record<string, number>;
    sources: Record<string, number>;
  };
};
export type Projection = {
  minX: number;
  minY: number;
  scaleX: number;
  scaleY: number;
  left: number;
  top: number;
  width: number;
  height: number;
  zoom?: number;
  window?: { minX: number; maxX: number; minY: number; maxY: number };
  project(x: number, y: number): { x: number; y: number };
};
export type Detail = {
  camera: Projection & { window: { minX: number; maxX: number; minY: number; maxY: number } };
  zoom: number;
  centre: { x: number; y: number };
  anchor: Crowd;
  places: CityPlace[];
  crowds: Crowd[];
  headcount: number[];
};
export type ChipPoint = {
  x: number; y: number; offsetX: number; offsetY: number;
  travelledPx: number; remainingPx: number; destX: number; destY: number;
  headingDeg: number; bearingDeg: number;
  point: { from: Anchor; to: Anchor; moving: boolean; t: number };
};
export type Offset = { x: number; y: number; cohort: number; radius: number };
export type Disc = { members: number[]; cohort: number; radius: number; rotation: number };
export type Clock = {
  cycle: number;
  within: number;
  legIndex: number;
  legMs: number;
  legMovers: number;
  beatIndex: number;
  nextIndex: number;
  nearIndex: number;
  slot: string;
  nextSlot: string;
  travelling: boolean;
  t: number;
  ease: number;
  dayProgress: number;
};
export type LiveCount = { inTransit: number; atPlace: number; arrived: number; held: number };
export type Plan = ReturnType<typeof legPlan>;
export type ConversationRow = {
  id: number; tick: number; participants: number[]; topic: string | null;
  messages: Array<{ agent_id: number; name: string | null; text: string; seq: number }>;
};
export type Talk = {
  id: number; placeId: number; placeName: string | null; x: number; y: number;
  slot: string; people: string[]; topic: string; stackIndex: number;
  lines: Array<{ speaker: string; text: string }>;
};
export type CityCamera = { x: number; y: number; zoom: number };
export type RecordedDayProps = {
  frame: ProjectionEnvelope<Record<string, unknown>> | null;
  visibleAgentIds: number[];
  selectedAgentId: number | null;
  camera: CityCamera;
  followId: number | null;
  cameraPositionRef: RefObject<CityCamera>;
  onCameraChange: (camera: CityCamera, options?: { replace?: boolean; keepFollow?: boolean }) => void;
  onSelectAgent: (id: number | null) => void;
  onOpenEvidence: () => void;
  onPinDay: () => void;
  historical: boolean;
  loading: boolean;
  error: string;
  conversations: { items: ConversationRow[]; has_more: boolean; content_truncated: boolean } | null;
  conversationsLoading: boolean;
  conversationsError: string;
};

export type DetailSlot = { key: string; left: number; top: number };
export type TerritoryMark = {
  region: CityRegion;
  places: number;
  path: string;
  centre: { x: number; y: number };
  label: { x: number; y: number };
  below: boolean;
};
export type GraticuleLines = {
  vertical: Array<{ value: number; x: number }>;
  horizontal: Array<{ value: number; y: number }>;
};
export type CrowdMark = {
  key: string; slotIndex: number; slot: string; count: number;
  x: number; y: number; radius: number; name: string | null; short: string | null;
};
export type AnonMark = {
  key: string; slotIndex: number; occupancy: number;
  x: number; y: number; name: string;
};
export type DetailCrowdMark = {
  key: string; slotIndex: number; count: number;
  x: number; y: number; radius: number; short: string | null;
};
export type CorridorLine = { id: number; x1: number; y1: number; x2: number; y2: number };

export const CHROME_INSET = { top: 40, right: 68, bottom: 40, left: 68 };
export const DETAIL_PANEL = { width: 430, height: 292, margin: 24, footClearance: 146 };
export const WAKE_MAX_PX = 64;
export const BUBBLE = { width: 194, height: 40, gap: 6 };
export const HULL_PAD_PX = 26;
export const PLATE_GAP_PX = 66;

export const EMPTY_MODEL: CityModel = {
  enabled: true,
  tick: null,
  agents: [],
  places: [],
  regions: [],
  anonymous: [],
  crowds: [],
  bounds: { minX: 0, minY: 0, maxX: 1, maxY: 1 },
  counts: {
    agents: 0, places: 0, recordedPlacements: 0, commuters: 0, longHaul: 0,
    withoutFullDay: 0, anonymised: 0, slots: {}, sources: {},
  },
};

export const BEAT_COPY: Record<string, { label: string; note: string }> = {
  morning: { label: "Morning", note: "at their recorded morning place" },
  business: { label: "Business", note: "at their recorded business place" },
  evening: { label: "Evening", note: "at their recorded evening place" },
};

export function useElementSize(): [RefObject<HTMLDivElement | null>, { width: number; height: number }] {
  const ref = useRef<HTMLDivElement | null>(null);
  const [size, setSize] = useState({ width: 0, height: 0 });
  useLayoutEffect(() => {
    const node = ref.current;
    if (!node) return;
    const measure = () => setSize({ width: node.clientWidth, height: node.clientHeight });
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    return () => observer.disconnect();
  }, []);
  return [ref, size];
}

export function useReducedMotion(): boolean {
  const [reduced, setReduced] = useState(
    () => typeof window !== "undefined"
      && Boolean(window.matchMedia?.("(prefers-reduced-motion: reduce)").matches),
  );
  useEffect(() => {
    const query = window.matchMedia?.("(prefers-reduced-motion: reduce)");
    if (!query) return;
    const listen = () => setReduced(query.matches);
    query.addEventListener("change", listen);
    return () => query.removeEventListener("change", listen);
  }, []);
  return reduced;
}
