export type EvidenceRef = { kind: string; id: number | string; tick: number };
export type Region = { id: number; name: string };
export type VisiblePlace = {
  visibility: "public" | "region_only";
  id?: number;
  name?: string;
  kind?: string;
  region: Region | null;
};
export type RuntimeState = {
  state: string;
  active_calls: number;
  tick: number | null;
  oldest_elapsed_ms: number | null;
};
export type Skill = {
  skill_key: string;
  level: number;
  xp: number;
  last_practiced_tick: number;
  milestone_count: number;
  source: string;
  evidence_ref: EvidenceRef;
};
export type Employment = {
  id: number;
  firm_id: number;
  firm_name: string;
  title: string | null;
  wage_cents: number;
  start_tick: number;
};
export type ComputePlan = {
  tier: string;
  payer_type: string;
  price_cents: number;
  effective_tick: number | null;
  expiry_tick: number | null;
  evidence_ref: EvidenceRef | null;
};
export type ModeledResidence = {
  state: "resident" | "outside";
  since_tick: number;
  evidence_ref: EvidenceRef;
};
export type LivingAgent = {
  id: number;
  name: string;
  kind: string;
  role: string | null;
  occupation: string | null;
  population_tier: string;
  arrived_tick: number;
  died_tick: number | null;
  alive: boolean;
  region: Region | null;
  balance_cents: number | null;
  cash_by_currency?: Record<string, number>;
  modeled_residence?: ModeledResidence;
  employment: Employment | null;
  compute: ComputePlan | null;
  skills: Skill[];
  residence: VisiblePlace | null;
  workplace: VisiblePlace | null;
  latest_committed_tick: number;
  runtime: RuntimeState | null;
};
export type LivingProject = {
  project_id: string;
  kind: string;
  title: string;
  owner_agent_id: number | null;
  beneficial_owner_ids?: number[];
  steward_agent_id?: number | null;
  ownership?: {
    owners: { agent_id: number | null; name: string; numerator: string; denominator: string }[];
    operator: { agent_id: number; name: string; capacity: string } | null;
    original_owner: { id: number; name: string };
  };
  stage: string;
  status: string;
  started_tick: number;
  updated_tick: number;
  completed_tick: number | null;
  milestone_count: number;
  source: "committed" | "derived";
  evidence_refs: EvidenceRef[];
  organization: { id: number; name: string } | null;
  place: { id: number; name: string; kind: string } | null;
  region: Region | null;
  metrics: Record<string, unknown>;
  privacy: string;
};
export type Activity = {
  activity_id: string;
  tick: number;
  kind: string;
  stage: string;
  title: string;
  agent_id: number | null;
  project_id: string | null;
  source: "committed" | "derived";
  evidence_ref: EvidenceRef;
};
export type ActivityPage = {
  items: Activity[];
  next_cursor: number | null;
  total: number;
  cursor_kind: "offset";
};
export type LivingAgentsData = {
  summary: {
    tick: number;
    living_agents: number;
    resident_population?: number;
    known_living_outside?: number;
    active_employments: number;
    active_projects: number;
    completed_projects: number;
    public_outputs: number;
    runtime_active: number;
    projects_total: number;
    projects_shown: number;
  };
  agents: LivingAgent[];
  projects: LivingProject[];
  activity: ActivityPage;
  source_legend: Record<"committed" | "runtime" | "derived", string>;
  privacy: {
    private_bodies_omitted: boolean;
    peripheral_locations: string;
    civic_cases: string;
  };
};
export type AgentJourney = {
  profile: {
    id: number;
    name: string;
    kind: string;
    role: string | null;
    occupation: string | null;
    population_tier: string;
    arrived_tick: number;
    died_tick: number | null;
  };
  current_state: {
    region: Region | null;
    employment: Employment | null;
    balance_cents: number | null;
    cash_by_currency?: Record<string, number>;
    modeled_residence?: ModeledResidence;
    compute: ComputePlan | null;
    residence: VisiblePlace | null;
    workplace: VisiblePlace | null;
  };
  skills: Skill[];
  education?: {
    id: number;
    place_id: number;
    school_key: string;
    curriculum_key: string;
    version: number;
    status: string;
    delivered_minutes: number;
    required_minutes: number;
    xp: number;
    awarded_tick: number | null;
  }[];
  projects: LivingProject[];
  milestones: ActivityPage;
  public_outputs: LivingProject[];
  runtime: RuntimeState | null;
  evidence_refs: EvidenceRef[];
  source_legend: LivingAgentsData["source_legend"];
  privacy: LivingAgentsData["privacy"];
};

export function label(value: string | null | undefined, fallback = "Not recorded") {
  if (!value) return fallback;
  return value.replaceAll("_", " ").replace(/\b\w/g, letter => letter.toUpperCase());
}

export function formatCents(value: number | null) {
  return value == null ? "Unavailable" : `${value.toLocaleString()} cents`;
}

export function placeLabel(place: VisiblePlace | null) {
  if (!place) return "Not established";
  if (place.visibility === "region_only") {
    return place.region ? `${place.region.name} region (location masked)` : "Location masked";
  }
  return place.name || label(place.kind);
}

export function sourceClass(source: string) {
  return `world-os-evidence-source world-os-evidence-source--${source}`;
}

export function numberMetric(project: LivingProject | null | undefined, key: string) {
  const value = Number(project?.metrics[key] || 0);
  return Number.isFinite(value) ? value : 0;
}

export function ProgressStreamArt({ kind }: { kind: string }) {
  return (
    <svg className="world-os-progress-art" viewBox="0 0 520 230" aria-hidden="true">
      <defs>
        <linearGradient id="progress-sky" x1="0" y1="0" x2="0" y2="1">
          <stop stopColor="#102b36" />
          <stop offset="1" stopColor="#07181d" />
        </linearGradient>
        <linearGradient id="progress-road" x1="0" y1="0" x2="1" y2="1">
          <stop stopColor="#1f3638" />
          <stop offset="1" stopColor="#101f21" />
        </linearGradient>
      </defs>
      <rect width="520" height="230" rx="18" fill="url(#progress-sky)" />
      <path d="M-20 214L254 57l288 149-279 67z" fill="url(#progress-road)" stroke="#31545a" />
      <path d="M25 189L254 70l237 123M101 226L330 104M195 241L421 147" fill="none" stroke="#3a5a5c" strokeWidth="4" />
      {[[55, 138, 72], [139, 107, 86], [348, 116, 78], [414, 151, 62], [278, 141, 95]].map(([x, y, h], index) => (
        <g key={x}>
          <path d={`M${x} ${y}l34-18 35 18-35 17z`} fill={index === 2 ? "#287d82" : "#53666a"} stroke="#8ca0a1" />
          <path d={`M${x} ${y}v${h}l34 18v-${h}z`} fill={index === 2 ? "#17575d" : "#34494b"} />
          <path d={`M${x + 34} ${y + 17}v${h}l35-18v-${h}z`} fill={index === 2 ? "#123e45" : "#263a3d"} />
          <g fill="#88c7bd" opacity=".62">
            <rect x={x + 9} y={y + 24} width="7" height="8" />
            <rect x={x + 21} y={y + 30} width="7" height="8" />
          </g>
        </g>
      ))}
      <path d="M297 167l42-22 43 22-43 21z" fill="#17b8bd" opacity=".2" stroke="#2ee4e7" strokeWidth="3" />
      <circle cx="339" cy="167" r="8" fill="#2ee4e7" />
      <path d="M339 159V99" stroke="#2ee4e7" strokeWidth="2" strokeDasharray="5 5" />
      <text x="24" y="34" fill="#93a7a6" fontSize="13" fontFamily="system-ui" letterSpacing="2">
        {label(kind).toUpperCase()} EVIDENCE
      </text>
    </svg>
  );
}
