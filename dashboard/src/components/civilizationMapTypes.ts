import type { MutableRefObject } from "react";
import type { IsoPoint } from "./cityIsoLayout";

export type CivCity = {
  id: number;
  region_key: string;
  name: string;
  currency_code: string;
  x: number;
  y: number;
  population: number;
  firms_count: number;
  hospitals_count: number;
  universities_count: number;
  buildings_count: number;
  parcels_total: number;
  parcels_occupied: number;
  max_ring: number;
};

export type CivCorridor = {
  id: number;
  origin_region_id: number;
  destination_region_id: number;
  origin_name: string;
  destination_name: string;
  corridor_kind: string;
  capacity: number;
  status: string;
};

export type CivBuilding = {
  id: string;
  project_id: number | null;
  place_id: number | null;
  parcel_id: number | null;
  region_id: number;
  building_type: string;
  name: string;
  display_name?: string;
  subtitle?: string;
  firm_id: number | null;
  firm_name: string | null;
  firm_status?: string | null;
  firm_sector?: string | null;
  firm_inventory?: number | null;
  last_price_cents?: number | null;
  is_university?: boolean;
  status: string;
  auction_id?: number | null;
  auction_ends_tick?: number | null;
  reserve_price_cents?: number | null;
  highest_bid_cents?: number | null;
  requested_tick?: number | null;
  completion_tick?: number | null;
  construction_progress?: number | null;
  zone_key: string;
  ring: number;
  slot_index: number;
  x: number;
  y: number;
  occupant_count?: number;
  occupant_ids?: number[];
};

export type CivCitizen = {
  id: number;
  name: string;
  occupation: string;
  role: string;
  age: number;
  health: string;
  alive: boolean;
  region_id: number;
  city_name: string;
  model_tier: "local" | "flash" | "premium";
  assigned_model?: string | null;
  model_cohort?: string | null;
  net_worth_cents?: number | null;
  employer_id?: number | null;
  employer_name: string | null;
  degrees: string[];
  degree_count?: number;
  is_legislator: boolean;
  is_external: boolean;
  firms_founded?: number;
  home_place_id?: number | null;
  work_place_id?: number | null;
  current_place_id?: number | null;
  presence_source?: string;
  activity_state?: string;
  last_quote?: {
    text: string;
    tick: number;
    partner_id: number | null;
    partner_name: string | null;
    source: "conversation" | "direct_message";
  } | null;
};

export type CivCommParticipant = {
  id: number;
  name: string;
  tier: string;
  occupation: string;
  model?: string;
  cohort?: string;
};

export type CivCommTurn = {
  id: number;
  agent_id: number;
  name: string;
  tier: string;
  occupation: string;
  model?: string;
  cohort?: string;
  text: string;
  excerpt: string;
  tick: number;
  seq: number;
};

export type CivConversation = {
  id: string;
  source: "conversation" | "direct_message";
  tick: number;
  topic: string;
  visibility: string;
  participants: CivCommParticipant[];
  turns: CivCommTurn[];
  excerpt: string;
};

export type Palette = {
  skyTop: string;
  skyMid: string;
  skyBottom: string;
  islandGlow: string;
  slabSideL: string;
  slabSideR: string;
  slabStrata: string;
  grass: string;
  grassAlt: string;
  parkGrass: string;
  plazaStone: string;
  sidewalk: string;
  road: string;
  roadLine: string;
  crosswalk: string;
  water: string;
  waterDeep: string;
  waterHighlight: string;
  bridge: string;
  shadow: string;
  treeTop: string;
  treeMid: string;
  treeShade: string;
  trunk: string;
  windowLit: string;
  windowCool: string;
  windowDim: string;
  labelBg: string;
  labelInk: string;
  labelBorder: string;
  districtInk: string;
  arcPublic: string;
  arcDm: string;
  outline: string;
  lampGlow: string;
};

export type CraneRefEntry = {
  rc: IsoPoint;
  slotIndex: number;
  jib: SVGLineElement | null;
  stay: SVGLineElement | null;
  cable: SVGLineElement | null;
  hook: SVGRectElement | null;
};

export type SmokeRefEntry = {
  el: SVGCircleElement;
  sx: number;
  rcY: number;
  sIdx: number;
};

export type CommArcEntry = {
  id: string;
  idx: number;
  a: IsoPoint;
  b: IsoPoint;
  ctrl: IsoPoint;
  source: "conversation" | "direct_message";
  isActive: boolean;
};

export type CivMapAnimRefs = {
  shimmerRefs: MutableRefObject<Map<number, SVGLineElement>>;
  boatRef: MutableRefObject<SVGGElement | null>;
  fountainRippleRef: MutableRefObject<SVGEllipseElement | null>;
  vehicleRefs: MutableRefObject<Map<string, SVGGElement>>;
  craneRefs: MutableRefObject<Map<string, CraneRefEntry>>;
  beaconRefs: MutableRefObject<Map<string, SVGCircleElement>>;
  smokeRefs: MutableRefObject<Map<string, SmokeRefEntry>>;
  citizenTriggerRefs: MutableRefObject<Map<number, SVGGElement>>;
  citizenLegLRefs: MutableRefObject<Map<number, SVGLineElement>>;
  citizenLegRRefs: MutableRefObject<Map<number, SVGLineElement>>;
  citizenLivePosRef: MutableRefObject<Map<number, IsoPoint>>;
  commPulseRefs: MutableRefObject<Map<string, SVGCircleElement>>;
};

export const DARK_PALETTE: Palette = {
  skyTop: "#09111d",
  skyMid: "#0e1a2b",
  skyBottom: "#14243b",
  islandGlow: "rgba(56, 189, 248, 0.14)",
  slabSideL: "#17263a",
  slabSideR: "#0f1a2a",
  slabStrata: "#253a54",
  grass: "#1b362a",
  grassAlt: "#172d23",
  parkGrass: "#224a36",
  plazaStone: "#33465c",
  sidewalk: "#2c3d52",
  road: "#19222f",
  roadLine: "#506b8d",
  crosswalk: "#cbd5e1",
  water: "#134e6f",
  waterDeep: "#0d364d",
  waterHighlight: "#7dd3fc",
  bridge: "#475c77",
  shadow: "rgba(2, 6, 14, 0.48)",
  treeTop: "#3d8b5c",
  treeMid: "#2c6c45",
  treeShade: "#1c4a2e",
  trunk: "#59412e",
  windowLit: "#fbbf24",
  windowCool: "#7dd3fc",
  windowDim: "#1f2e42",
  labelBg: "rgba(9, 17, 29, 0.92)",
  labelInk: "#f8fafc",
  labelBorder: "rgba(148, 163, 184, 0.55)",
  districtInk: "rgba(203, 213, 225, 0.72)",
  arcPublic: "#38bdf8",
  arcDm: "#c4b5fd",
  outline: "#070e18",
  lampGlow: "rgba(251, 191, 36, 0.24)",
};

export const LIGHT_PALETTE: Palette = {
  skyTop: "#cfe3ea",
  skyMid: "#e3eef0",
  skyBottom: "#f1f6f3",
  islandGlow: "rgba(14, 116, 144, 0.08)",
  slabSideL: "#8d9fa8",
  slabSideR: "#6e828c",
  slabStrata: "#a8b8c0",
  grass: "#c6deb9",
  grassAlt: "#b7d3a9",
  parkGrass: "#9fcb91",
  plazaStone: "#e9ece6",
  sidewalk: "#d8dfdb",
  road: "#435060",
  roadLine: "#e2e8f0",
  crosswalk: "#f8fafc",
  water: "#4c9dbb",
  waterDeep: "#387f9b",
  waterHighlight: "#e0f2fe",
  bridge: "#d5ddd9",
  shadow: "rgba(18, 35, 63, 0.19)",
  treeTop: "#5aa05e",
  treeMid: "#43844a",
  treeShade: "#2f6135",
  trunk: "#6e4e34",
  windowLit: "#e0f2fe",
  windowCool: "#bae6fd",
  windowDim: "#64748b",
  labelBg: "rgba(255, 255, 255, 0.96)",
  labelInk: "#0f2035",
  labelBorder: "rgba(18, 35, 63, 0.45)",
  districtInk: "rgba(18, 35, 63, 0.65)",
  arcPublic: "#0369a1",
  arcDm: "#6d28d9",
  outline: "#ffffff",
  lampGlow: "rgba(251, 191, 36, 0.08)",
};

export function tierColor(tier: string, theme: "dark" | "light"): string {
  if (tier === "premium") return theme === "dark" ? "#34d399" : "#047857";
  if (tier === "flash") return theme === "dark" ? "#fbbf24" : "#b45309";
  return theme === "dark" ? "#60a5fa" : "#1d4ed8";
}

export function buildingColors(
  b: CivBuilding,
  theme: "dark" | "light",
): { roof: string; left: string; right: string; accent: string } {
  const dark = theme === "dark";
  if (b.status === "auction") {
    return dark
      ? { roof: "#593b1a", left: "#422b12", right: "#2e1d0c", accent: "#fbbf24" }
      : { roof: "#e6c38d", left: "#c99f62", right: "#a67d43", accent: "#b45309" };
  }
  if (b.firm_status === "bankrupt") {
    return dark
      ? { roof: "#3f262a", left: "#301d20", right: "#241417", accent: "#f87171" }
      : { roof: "#c9b0b3", left: "#a8898d", right: "#87696d", accent: "#b91c1c" };
  }
  const t = b.is_university ? "university" : b.building_type.toLowerCase();
  if (t === "university") {
    return dark
      ? { roof: "#856a41", left: "#5d4a2d", right: "#40321d", accent: "#fbbf24" }
      : { roof: "#dcc399", left: "#bfa175", right: "#9c8056", accent: "#92400e" };
  }
  if (t === "hospital") {
    return dark
      ? { roof: "#45637c", left: "#30485e", right: "#213344", accent: "#fb7185" }
      : { roof: "#f8fafc", left: "#d5dfe9", right: "#aebdce", accent: "#b91c1c" };
  }
  if (t === "public_commons") {
    return dark
      ? { roof: "#2b5e46", left: "#1f4533", right: "#173325", accent: "#4ade80" }
      : { roof: "#b1d9a7", left: "#8cb682", right: "#6e9865", accent: "#15803d" };
  }
  if (t === "licensing_office" || t === "courthouse" || t === "civic_hall") {
    return dark
      ? { roof: "#587190", left: "#3e536d", right: "#2c3d52", accent: "#7dd3fc" }
      : { roof: "#d4e2ee", left: "#a4bacf", right: "#7e99b3", accent: "#1d4ed8" };
  }
  if (t === "residential_district" || t === "housing") {
    return dark
      ? { roof: "#8c513e", left: "#553b36", right: "#3d2925", accent: "#f59e0b" }
      : { roof: "#cf7d61", left: "#f3ebe1", right: "#d8c7b5", accent: "#9a3412" };
  }
  if (b.firm_status === "listed") {
    return dark
      ? { roof: "#2e6496", left: "#1f4870", right: "#153352", accent: "#34d399" }
      : { roof: "#7fa8d4", left: "#5480b0", right: "#3a5f88", accent: "#047857" };
  }
  if (t === "retail" || t === "food") {
    return dark
      ? { roof: "#2e6b70", left: "#205054", right: "#173b3e", accent: "#5eead4" }
      : { roof: "#7ebbc0", left: "#56969c", right: "#3c747a", accent: "#0f766e" };
  }
  if (t === "media_house") {
    return dark
      ? { roof: "#5d4e8c", left: "#423666", right: "#2f264a", accent: "#c4b5fd" }
      : { roof: "#b5a8db", left: "#8a7ab8", right: "#695a94", accent: "#6d28d9" };
  }
  return dark
    ? { roof: "#42556e", left: "#2d3c52", right: "#1f2a3b", accent: "#93c5fd" }
    : { roof: "#c3cfdd", left: "#93a5bb", right: "#6b7f96", accent: "#1e40af" };
}

export function fmtMoneyShort(cents: number): string {
  const dollars = cents / 100;
  if (dollars >= 1000) return `$${(dollars / 1000).toFixed(1)}k`;
  return `$${dollars.toFixed(0)}`;
}

const COHORT_PALETTE = ["#38bdf8", "#22c55e", "#f59e0b", "#a78bfa", "#fb7185", "#14b8a6", "#f97316", "#60a5fa"];

export function cohortColorDot(index: number): string {
  return COHORT_PALETTE[Math.abs(index) % COHORT_PALETTE.length];
}

/** Draw skewed isometric window parallelograms aligned cleanly to left or right wall plane. */
export function isoWindowQuad(
  origin: IsoPoint,
  along: IsoPoint,
  h: number,
  u0: number,
  u1: number,
  z0: number,
  z1: number,
): string {
  const x0 = origin.x + (along.x - origin.x) * u0;
  const y0 = origin.y + (along.y - origin.y) * u0;
  const x1 = origin.x + (along.x - origin.x) * u1;
  const y1 = origin.y + (along.y - origin.y) * u1;
  const zb = h * z0;
  const zt = h * z1;
  return `${x0.toFixed(1)},${(y0 - zb).toFixed(1)} ${x1.toFixed(1)},${(y1 - zb).toFixed(1)} ${x1.toFixed(1)},${(y1 - zt).toFixed(1)} ${x0.toFixed(1)},${(y0 - zt).toFixed(1)}`;
}
