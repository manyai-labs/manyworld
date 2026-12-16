import { useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";
import { projectionApi } from "../app/api";
import {
  commonObserverParamsFromState,
  projectionScopeParams,
  useObserverViewState,
} from "../app/observerViewState";
import {
  FreshnessBadge,
  useWorkspaceOutletContext,
} from "../components/FreshnessBadge";
import {
  ConstructionStageArt,
  ConstructionStoryboard,
  normalizeConstructionStage,
} from "../components/ConstructionStoryboard";
import { LivingAgentPortrait } from "../components/LivingAgentPortrait";
import { HouseholdFinances } from "./HouseholdFinances";
import {
  agentPageForSelection,
  featuredAgentId as pickFeaturedAgentId,
  resolveSelectedAgentId,
  projectInvolvesAgent,
} from "./peopleWorkspaceModel.js";

type EvidenceRef = { kind: string; id: number | string; tick: number };
type Region = { id: number; name: string };
type VisiblePlace = {
  visibility: "public" | "region_only";
  id?: number;
  name?: string;
  kind?: string;
  region: Region | null;
};
type RuntimeState = {
  state: string;
  active_calls: number;
  tick: number | null;
  oldest_elapsed_ms: number | null;
};
type Skill = {
  skill_key: string;
  level: number;
  xp: number;
  last_practiced_tick: number;
  milestone_count: number;
  source: string;
  evidence_ref: EvidenceRef;
};
type Employment = {
  id: number;
  firm_id: number;
  firm_name: string;
  title: string | null;
  wage_cents: number;
  start_tick: number;
};
type ComputePlan = {
  tier: string;
  payer_type: string;
  price_cents: number;
  effective_tick: number | null;
  expiry_tick: number | null;
  evidence_ref: EvidenceRef | null;
};
type ModeledResidence = {
  state: "resident" | "outside";
  since_tick: number;
  evidence_ref: EvidenceRef;
};
type LivingAgent = {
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
type LivingProject = {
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
type Activity = {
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
type ActivityPage = {
  items: Activity[];
  next_cursor: number | null;
  total: number;
  cursor_kind: "offset";
};
type LivingAgentsData = {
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
type AgentJourney = {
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
  education?: { id: number; place_id: number; school_key: string; curriculum_key: string; version: number;
    status: string; delivered_minutes: number; required_minutes: number; xp: number; awarded_tick: number|null }[];
  projects: LivingProject[];
  milestones: ActivityPage;
  public_outputs: LivingProject[];
  runtime: RuntimeState | null;
  evidence_refs: EvidenceRef[];
  source_legend: LivingAgentsData["source_legend"];
  privacy: LivingAgentsData["privacy"];
};

const PROJECT_KINDS = [
  ["all", "All progress"],
  ["employment", "Employment"],
  ["skill", "Learning"],
  ["firm", "Firms"],
  ["civic_case", "Civic cases"],
  ["migration", "Migration"],
  ["residence", "Residences"],
  ["workplace", "Workplaces"],
  ["construction", "Construction"],
  ["public_output", "Public outputs"],
] as const;

function label(value: string | null | undefined, fallback = "Not recorded") {
  if (!value) return fallback;
  return value.replaceAll("_", " ").replace(/\b\w/g, letter => letter.toUpperCase());
}

function formatCents(value: number | null) {
  return value == null ? "Unavailable" : `${value.toLocaleString()} cents`;
}

function placeLabel(place: VisiblePlace | null) {
  if (!place) return "Not established";
  if (place.visibility === "region_only") {
    return place.region ? `${place.region.name} region (location masked)` : "Location masked";
  }
  return place.name || label(place.kind);
}

function evidencePillStyle(source: string) {
  if (source === "committed") {
    return {
      background: "var(--ae-wash-accent, #EAF0FC)",
      color: "var(--ae-accent, #2457D6)",
      borderColor: "var(--ae-accent, #2457D6)",
      dot: "var(--ae-accent, #2457D6)",
      hollow: false,
    };
  }
  if (source === "runtime") {
    return {
      background: "var(--ae-wash-cyan, #E4F4F4)",
      color: "var(--ae-ink-cyan, #134C4E)",
      borderColor: "var(--ae-cyan, #48AEB0)",
      dot: "var(--ae-cyan, #48AEB0)",
      hollow: false,
    };
  }
  return {
    background: "var(--ae-surface-2, #E5ECE9)",
    color: "var(--ae-text-2, #4A5C6E)",
    borderColor: "var(--ae-border-soft, #C8D0D3)",
    dot: "var(--ae-text-3, #526476)",
    hollow: true,
  };
}

function EvidenceChip({ source, children, title }: { source: string; children: string; title?: string }) {
  const tone = evidencePillStyle(source);
  return <span
    title={title}
    className={`cw-pill ${source === "committed" ? "cw-pill--accent" : source === "runtime" ? "cw-pill--cyan" : "cw-pill--neutral"}`}
    style={{
      display: "inline-flex",
      alignItems: "center",
      gap: "5px",
      padding: "2px 7px",
      borderRadius: "3px",
      borderWidth: "1px",
      borderStyle: "solid",
      borderColor: tone.borderColor,
      background: tone.background,
      color: tone.color,
      fontFamily: "var(--ae-font-mono)",
      fontSize: "10px",
      fontWeight: 600,
      letterSpacing: "0.06em",
      textTransform: "uppercase",
      whiteSpace: "nowrap",
    }}
  >
    <span
      aria-hidden="true"
      style={{
        width: "6px",
        height: "6px",
        borderRadius: "50%",
        flexShrink: 0,
        background: tone.hollow ? "transparent" : tone.dot,
        border: tone.hollow ? `1.5px solid ${tone.dot}` : "none",
      }}
    />
    {children}
  </span>;
}

function numberMetric(project: LivingProject | null | undefined, key: string) {
  const value = Number(project?.metrics[key] || 0);
  return Number.isFinite(value) ? value : 0;
}

function ProgressStreamArt({ kind }: { kind: string }) {
  return <svg
    style={{ display: "block", width: "100%", height: "152px" }}
    viewBox="0 0 520 230"
    aria-hidden="true"
  >
    <rect width="520" height="230" fill="var(--ae-surface-2, #E5ECE9)" />
    <path d="M-20 214L254 57l288 149-279 67z" fill="var(--ae-surface-1, #FAFCFA)" stroke="var(--ae-border, #8FA0AA)" strokeWidth="1.5" />
    <path d="M25 189L254 70l237 123M101 226L330 104M195 241L421 147" fill="none" stroke="var(--ae-border-soft, #C8D0D3)" strokeWidth="3" />
    {[[55, 138, 72], [139, 107, 86], [348, 116, 78], [414, 151, 62], [278, 141, 95]].map(([x, y, h], index) => <g key={x}>
      <path d={`M${x} ${y}l34-18 35 18-35 17z`} fill={index === 2 ? "var(--ae-accent, #2457D6)" : "var(--ae-surface-3, #F3F6F4)"} stroke="var(--ae-border, #8FA0AA)" strokeWidth="1.2" />
      <path d={`M${x} ${y}v${h}l34 18v-${h}z`} fill={index === 2 ? "var(--ae-wash-accent, #EAF0FC)" : "var(--ae-surface-1, #FAFCFA)"} stroke="var(--ae-border-soft, #C8D0D3)" />
      <path d={`M${x + 34} ${y + 17}v${h}l35-18v-${h}z`} fill={index === 2 ? "var(--ae-surface-2, #E5ECE9)" : "var(--ae-surface-2, #E5ECE9)"} stroke="var(--ae-border-soft, #C8D0D3)" />
      <g fill="var(--ae-border, #8FA0AA)" opacity=".7">
        <rect x={x + 9} y={y + 24} width="7" height="8" /><rect x={x + 21} y={y + 30} width="7" height="8" />
      </g>
    </g>)}
    <path d="M297 167l42-22 43 22-43 21z" fill="var(--ae-wash-cyan, #E4F4F4)" stroke="var(--ae-cyan, #48AEB0)" strokeWidth="2.5" />
    <circle cx="339" cy="167" r="7" fill="var(--ae-accent, #2457D6)" />
    <path d="M339 159V99" stroke="var(--ae-accent, #2457D6)" strokeWidth="2" strokeDasharray="5 5" />
    <text x="24" y="34" fill="var(--ae-text-2, #4A5C6E)" fontSize="13" fontFamily="var(--ae-font-mono)" letterSpacing="1.6">{label(kind).toUpperCase()} EVIDENCE</text>
  </svg>;
}

export function PeopleWorkspace() {
  const { runId = "run", agentId } = useParams();
  const [searchParams, setSearchParams] = useSearchParams();
  const [observerState] = useObserverViewState();
  const { transport } = useWorkspaceOutletContext();
  const filter = searchParams.get("q") || "";
  const requestedProjectKind = searchParams.get("project_kind") || "all";
  const projectKind = PROJECT_KINDS.some(([value]) => value === requestedProjectKind)
    ? requestedProjectKind : "all";
  const requestedProjectStatus = searchParams.get("project_status") || "all";
  const projectStatus = ["all", "active", "completed", "cancelled", "paused"].includes(requestedProjectStatus)
    ? requestedProjectStatus : "all";
  const searchRevision = searchParams.toString();
  const pendingSearchParams = useRef(searchRevision);
  if (pendingSearchParams.current !== searchRevision) {
    pendingSearchParams.current = searchRevision;
  }
  const [agentPage, setAgentPage] = useState(0);
  const tick = observerState.tick;

  const patchPeopleFilter = (
    key: "q" | "project_kind" | "project_status",
    value: string,
    replace = false,
  ) => {
    const next = new URLSearchParams(pendingSearchParams.current);
    if (!value || ((key === "project_kind" || key === "project_status") && value === "all")) {
      next.delete(key);
    } else {
      next.set(key, value);
    }
    pendingSearchParams.current = next.toString();
    setSearchParams(next, { replace });
  };

  const workspaceQuery = useQuery({
    queryKey: [
      "world-os", runId, observerState.fork, "living-agents",
      tick, projectKind, projectStatus,
    ],
    queryFn: ({ signal }) => {
      const params = projectionScopeParams(observerState);
      params.set("project_kind", projectKind);
      params.set("status", projectStatus);
      params.set("limit", "200");
      return projectionApi<LivingAgentsData>(
        `/api/v2/workspaces/living-agents?${params}`,
        signal,
      );
    },
    placeholderData: previousData => previousData,
    refetchInterval: tick === "live" ? 3000 : false,
    retry: false,
  });
  const agents = workspaceQuery.data?.data.agents || [];
  const requestedId = agentId && Number.isFinite(Number(agentId)) ? Number(agentId) : null;
  const featuredId = useMemo(
    () => pickFeaturedAgentId(agents, workspaceQuery.data?.data.projects) as number | null,
    [agents, workspaceQuery.data?.data.projects],
  );
  // Without an agent in the URL the pane follows the featured agent, which the
  // 3 s live poll re-sorts under the reader. Pin the first choice for as long
  // as that agent is still listed so the journey does not switch mid-read.
  const [pinnedId, setPinnedId] = useState<number | null>(null);
  const selectedId = resolveSelectedAgentId({
    requestedId, pinnedId, featuredId, agents,
  }) as number | null;
  useEffect(() => {
    if (requestedId == null && selectedId != null && pinnedId !== selectedId) setPinnedId(selectedId);
  }, [requestedId, selectedId, pinnedId]);
  const journeyQuery = useQuery({
    queryKey: [
      "world-os", runId, observerState.fork, "agent-journey", tick, selectedId,
    ],
    queryFn: ({ signal }) => {
      const params = projectionScopeParams(observerState);
      params.set("limit", "200");
      return projectionApi<AgentJourney>(
        `/api/v2/agents/${selectedId}/journey?${params}`,
        signal,
      );
    },
    enabled: selectedId != null && Number.isFinite(selectedId),
    refetchInterval: tick === "live" ? 3000 : false,
    retry: false,
  });
  const visibleAgents = useMemo(() => {
    const needle = filter.trim().toLowerCase();
    if (!needle) return agents;
    return agents.filter(agent => [
      agent.name,
      agent.role,
      agent.occupation,
      agent.region?.name,
      agent.employment?.firm_name,
      agent.compute?.tier,
      agent.modeled_residence?.state,
      ...agent.skills.map(skill => skill.skill_key),
    ].some(value => String(value || "").toLowerCase().includes(needle)));
  }, [agents, filter]);

  const pageSize = 36;
  const lastAgentPage = Math.max(0, Math.ceil(visibleAgents.length / pageSize) - 1);
  useEffect(() => {
    setAgentPage(current => Math.min(current, lastAgentPage));
  }, [lastAgentPage]);
  // Page to the selection once per selection change, not on every poll: the
  // live refresh rebuilds `visibleAgents`, and re-paging on it snapped the list
  // back whenever the reader had paged away.
  const pagedFor = useRef<number | null>(null);
  useEffect(() => {
    const page = agentPageForSelection({
      selectedId, visibleAgents, pageSize, pagedFor: pagedFor.current,
    }) as number | null;
    if (page === null) return;
    pagedFor.current = selectedId;
    setAgentPage(page);
  }, [selectedId, visibleAgents]);
  useEffect(() => setAgentPage(0), [filter, projectKind, projectStatus]);
  const pagedAgents = visibleAgents.slice(agentPage * pageSize, (agentPage + 1) * pageSize);

  const allProjects = useMemo(() => {
    const byId = new Map<string, LivingProject>();
    for (const project of workspaceQuery.data?.data.projects || []) {
      byId.set(project.project_id, project);
    }
    for (const project of journeyQuery.data?.data.projects || []) {
      byId.set(project.project_id, project);
    }
    return [...byId.values()];
  }, [journeyQuery.data?.data.projects, workspaceQuery.data?.data.projects]);
  const requestedProjectId = searchParams.get("project");
  const selectedProject = useMemo(() => {
    const requested = allProjects.find(project => project.project_id === requestedProjectId);
    if (requested) return requested;
    const selectedConstruction = allProjects.find(project =>
      project.kind === "construction"
      && projectInvolvesAgent(project, selectedId)
      && project.status === "active",
    );
    if (selectedConstruction) return selectedConstruction;
    const activeConstruction = allProjects.find(project =>
      project.kind === "construction" && project.status === "active",
    );
    if (activeConstruction) return activeConstruction;
    const selectedProgress = allProjects.find(project =>
      projectInvolvesAgent(project, selectedId) && project.status === "active",
    );
    return selectedProgress
      || allProjects.find(project => projectInvolvesAgent(project, selectedId))
      || allProjects.find(project => project.kind === "construction")
      || allProjects[0]
      || null;
  }, [allProjects, requestedProjectId, selectedId]);
  const storyboardProject = selectedProject?.kind === "construction"
    ? selectedProject
    : allProjects.find(project => project.kind === "construction") || null;

  const routeForAgent = (id: number, projectId?: string | null) => {
    const params = commonObserverParamsFromState(observerState);
    if (filter) params.set("q", filter);
    if (projectKind !== "all") params.set("project_kind", projectKind);
    if (projectStatus !== "all") params.set("project_status", projectStatus);
    if (projectId) params.set("project", projectId);
    const suffix = params.toString();
    return `/runs/${encodeURIComponent(runId)}/people/${id}${suffix ? `?${suffix}` : ""}`;
  };
  const cityUrl = ({
    agent,
    place,
    project,
    organization,
  }: {
    agent?: number | null;
    place?: number | null;
    project?: string | null;
    organization?: string | null;
  }) => {
    const params = commonObserverParamsFromState(observerState);
    params.set("view", "atlas");
    if (project) {
      params.set("project", project);
    } else if (agent != null) {
      params.set("agent", String(agent));
      params.set("population", "all");
    }
    if (!project && place != null) params.set("place", String(place));
    if (!project && organization) {
      params.set("layer", "organizations");
      params.set("q", organization);
    }
    return `/runs/${encodeURIComponent(runId)}/world?${params}`;
  };
  const projectUrl = (project: LivingProject) => project.kind === "construction"
    ? cityUrl({ project: project.project_id.replace(/^construction:/, "") })
    : cityUrl({
      agent: project.owner_agent_id,
      place: project.place?.id,
      organization: project.organization?.name,
    });
  const workspaceProjectUrl = (project: LivingProject) => routeForAgent(
    project.owner_agent_id || selectedId || agents[0]?.id || 1,
    project.project_id,
  );

  if (workspaceQuery.isLoading) {
    return <div className="world-os-loading" aria-label="Loading Living Agents" />;
  }
  if (workspaceQuery.error) {
    return <div className="world-os-error" role="alert">{workspaceQuery.error.message}</div>;
  }
  const envelope = workspaceQuery.data!;
  const data = envelope.data;
  const journey = journeyQuery.data?.data;

  return <section
    className="world-os-people world-os-living-agents"
    aria-busy={workspaceQuery.isPlaceholderData}
    style={{
      display: "grid",
      gap: "12px",
      color: "var(--ae-text, #263A53)",
      background: "var(--ae-bg, #EEF2F0)",
    }}
  >
    {/* Sleek single-bar context & 1-line inline evidence legend (no redundant stacked modal heading) */}
    <div
      className="cw-toolbar"
      style={{
        display: "flex",
        flexWrap: "wrap",
        alignItems: "center",
        justifyContent: "space-between",
        gap: "10px 16px",
        padding: "10px 14px",
        background: "var(--ae-surface-1, #FAFCFA)",
        border: "1px solid var(--ae-border-soft, #C8D0D3)",
        borderRadius: "8px",
      }}
    >
      <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: "10px", minWidth: 0 }}>
        <FreshnessBadge
          transport={transport}
          tick={tick}
          envelope={envelope}
          sourceMode="projection"
          sourceLabel="Historical-safe Living Agents projection"
        />
        <span style={{ fontSize: "12px", color: "var(--ae-text-2, #4A5C6E)", lineHeight: 1.4 }}>
          Follow committed work and milestones. Runtime activity appears only while viewing live.
        </span>
      </div>
      <div
        aria-label="Evidence source legend"
        style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: "6px" }}
      >
        {(["committed", "runtime", "derived"] as const).map(source =>
          <EvidenceChip key={source} source={source} title={data.source_legend[source]}>
            {label(source)}
          </EvidenceChip>,
        )}
      </div>
    </div>

    {/* Compact 5-figure hairline KPI strip */}
    <dl
      className="cw-kpi-strip"
      aria-label="Living Agents summary"
      style={{
        display: "grid",
        gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))",
        gap: "1px",
        margin: 0,
        background: "var(--ae-border-soft, #C8D0D3)",
        border: "1px solid var(--ae-border-soft, #C8D0D3)",
        borderRadius: "8px",
        overflow: "hidden",
      }}
    >
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px", padding: "9px 14px", background: "var(--ae-surface-2, #E5ECE9)" }}>
        <dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", fontWeight: 600, letterSpacing: "0.08em", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}>
          Population
        </dt>
        <dd style={{ margin: 0, textAlign: "right", fontFamily: "var(--ae-font-mono)", fontSize: "13px", fontWeight: 700, fontVariantNumeric: "tabular-nums", color: "var(--ae-text-hi, #12233F)" }}>
          <span>{data.summary.living_agents} Living</span>
          {data.summary.resident_population != null && (
            <small style={{ display: "block", fontSize: "10px", fontWeight: 500, color: "var(--ae-text-3, #526476)" }}>
              {data.summary.resident_population} residents · {data.summary.known_living_outside} outside
            </small>
          )}
        </dd>
      </div>
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px", padding: "9px 14px", background: "var(--ae-surface-2, #E5ECE9)" }}>
        <dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", fontWeight: 600, letterSpacing: "0.08em", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}>
          Labor force
        </dt>
        <dd style={{ margin: 0, fontFamily: "var(--ae-font-mono)", fontSize: "13px", fontWeight: 700, fontVariantNumeric: "tabular-nums", color: "var(--ae-text-hi, #12233F)" }}>
          {data.summary.active_employments} Working
        </dd>
      </div>
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px", padding: "9px 14px", background: "var(--ae-surface-2, #E5ECE9)" }}>
        <dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", fontWeight: 600, letterSpacing: "0.08em", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}>
          Projects
        </dt>
        <dd style={{ margin: 0, fontFamily: "var(--ae-font-mono)", fontSize: "13px", fontWeight: 700, fontVariantNumeric: "tabular-nums", color: "var(--ae-accent, #2457D6)" }}>
          {data.summary.active_projects} Progressing
        </dd>
      </div>
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px", padding: "9px 14px", background: "var(--ae-surface-2, #E5ECE9)" }}>
        <dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", fontWeight: 600, letterSpacing: "0.08em", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}>
          Delivered
        </dt>
        <dd style={{ margin: 0, fontFamily: "var(--ae-font-mono)", fontSize: "13px", fontWeight: 700, fontVariantNumeric: "tabular-nums", color: "var(--ae-text-hi, #12233F)" }}>
          {data.summary.completed_projects} Completed
        </dd>
      </div>
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px", padding: "9px 14px", background: "var(--ae-surface-2, #E5ECE9)" }}>
        <dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", fontWeight: 600, letterSpacing: "0.08em", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}>
          Telemetry
        </dt>
        <dd style={{ margin: 0, display: "inline-flex", alignItems: "center", gap: "6px", fontFamily: "var(--ae-font-mono)", fontSize: "13px", fontWeight: 700, fontVariantNumeric: "tabular-nums", color: "var(--ae-text-hi, #12233F)" }}>
          <span aria-hidden="true" style={{ width: "8px", height: "8px", borderRadius: "50%", background: "var(--ae-cyan, #48AEB0)", flexShrink: 0 }} />
          {data.summary.runtime_active} Runtime active
        </dd>
      </div>
    </dl>

    {workspaceQuery.isPlaceholderData && <p
      role="status"
      style={{
        margin: 0,
        padding: "8px 12px",
        borderRadius: "4px",
        border: "1px solid var(--ae-border-soft, #C8D0D3)",
        background: "var(--ae-surface-1, #FAFCFA)",
        color: "var(--ae-text-2, #4A5C6E)",
        fontSize: "12px",
      }}
    >
      Refreshing project filters. Previous authorized results remain visible until the canonical projection arrives.
    </p>}

    {/* Main 3-Column Ruled Split */}
    <div className="grid grid-cols-1 items-start gap-4 xl:grid-cols-[270px_minmax(0,1fr)_316px]">
      {/* LEFT COLUMN (270px): Citizen Directory */}
      <aside
        className="cw-card world-os-people-list"
        style={{
          background: "var(--ae-surface-1, #FAFCFA)",
          border: "1px solid var(--ae-border-soft, #C8D0D3)",
          borderRadius: "8px",
          padding: 0,
          overflow: "hidden",
          boxShadow: "none",
          color: "var(--ae-text, #263A53)",
        }}
      >
        <label
          className="world-os-agent-search"
          style={{
            margin: "10px",
            padding: "7px 10px",
            borderRadius: "3px",
            border: "1px solid var(--ae-border-soft, #C8D0D3)",
            background: "var(--ae-surface-1, #FAFCFA)",
            color: "var(--ae-text-3, #526476)",
          }}
        >
          <span aria-hidden="true" style={{ margin: 0, fontSize: "14px", color: "var(--ae-text-3, #526476)" }}>⌕</span>
          <input
            type="search"
            value={filter}
            onChange={event => patchPeopleFilter("q", event.target.value, true)}
            placeholder="Search agents, skills, firms…"
            aria-label="Search living agents"
            style={{
              background: "transparent",
              color: "var(--ae-text-hi, #12233F)",
              fontSize: "13px",
              padding: 0,
            }}
          />
        </label>
        <header
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            padding: "7px 12px",
            borderTop: "1px solid var(--ae-border-soft, #C8D0D3)",
            borderBottom: "1px solid var(--ae-border-soft, #C8D0D3)",
            background: "var(--ae-surface-2, #E5ECE9)",
          }}
        >
          <span style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", fontWeight: 700, letterSpacing: "0.08em", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}>
            Citizen directory ({visibleAgents.length.toLocaleString()})
          </span>
          <span style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", fontWeight: 700, letterSpacing: "0.08em", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}>
            Tick
          </span>
        </header>
        <div
          className="world-os-people-scroll"
          aria-label="Active and recent agents"
          style={{ padding: 0, background: "var(--ae-surface-1, #FAFCFA)" }}
        >
          {pagedAgents.map(agent => {
            const isSelected = selectedId === agent.id;
            const dotColor = agent.runtime
              ? "var(--ae-cyan, #48AEB0)"
              : agent.employment
                ? "var(--ae-pos-dot, #B7D64A)"
                : "var(--ae-text-3, #526476)";
            return <Link
              key={agent.id}
              className={isSelected ? "selected" : ""}
              to={routeForAgent(agent.id)}
              aria-current={isSelected ? "page" : undefined}
              style={{
                display: "grid",
                gridTemplateColumns: "36px minmax(0, 1fr) auto",
                alignItems: "center",
                gap: "10px",
                padding: "9px 10px",
                borderRadius: 0,
                borderTop: 0,
                borderRight: 0,
                borderBottom: "1px solid var(--ae-divider, #DCE3E5)",
                borderLeft: isSelected ? "3px solid var(--ae-accent, #2457D6)" : "3px solid transparent",
                background: isSelected ? "var(--ae-wash-accent, #EAF0FC)" : "var(--ae-surface-1, #FAFCFA)",
                boxShadow: "none",
                minHeight: "54px",
                textDecoration: "none",
              }}
            >
              <LivingAgentPortrait agentId={agent.id} name={agent.name} />
              <span style={{ minWidth: 0, display: "grid", gap: "2px" }}>
                <strong style={{ fontSize: "13px", fontWeight: 700, color: "var(--ae-text-hi, #12233F)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                  {agent.name}
                </strong>
                <small style={{ margin: 0, fontSize: "11px", color: "var(--ae-text-2, #4A5C6E)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                  {label(agent.role || agent.occupation || agent.kind)}
                </small>
                <em style={{ margin: 0, fontStyle: "normal", fontFamily: "var(--ae-font-mono)", fontSize: "10px", color: "var(--ae-text-3, #526476)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                  {agent.modeled_residence?.state === "outside" ? "Outside the modeled economy" : agent.region?.name || "No recorded region"}
                </em>
              </span>
              <span style={{ display: "inline-flex", alignItems: "center", gap: "6px", flexShrink: 0 }}>
                <small style={{ margin: 0, fontFamily: "var(--ae-font-mono)", fontSize: "10px", fontVariantNumeric: "tabular-nums", color: "var(--ae-text-3, #526476)" }}>
                  t{agent.latest_committed_tick}
                </small>
                <i
                  aria-hidden="true"
                  style={{ width: "8px", height: "8px", borderRadius: "50%", background: dotColor, display: "inline-block" }}
                />
              </span>
            </Link>;
          })}
          {!visibleAgents.length && <p style={{ margin: "16px", textAlign: "center", fontSize: "12px", color: "var(--ae-text-3, #526476)" }}>
            No agents match this filter.
          </p>}
        </div>
        <footer
          className="world-os-agent-pagination"
          aria-label="Agent list pagination"
          style={{
            borderTop: "1px solid var(--ae-border-soft, #C8D0D3)",
            background: "var(--ae-surface-2, #E5ECE9)",
            padding: "8px 10px",
          }}
        >
          <button
            type="button"
            onClick={() => setAgentPage(page => Math.max(0, page - 1))}
            disabled={agentPage === 0}
            aria-label="Previous agents"
            style={{
              height: "32px",
              borderRadius: "3px",
              border: "1px solid var(--ae-border-soft, #C8D0D3)",
              background: agentPage === 0 ? "var(--ae-disabled-bg, #EAEFED)" : "var(--ae-surface-1, #FAFCFA)",
              color: agentPage === 0 ? "var(--ae-disabled-ink, #647485)" : "var(--ae-text-hi, #12233F)",
              opacity: 1,
            }}
          >‹</button>
          <span style={{ fontFamily: "var(--ae-font-mono)", fontSize: "11px", color: "var(--ae-text-2, #4A5C6E)", fontVariantNumeric: "tabular-nums" }}>
            {visibleAgents.length
              ? `${agentPage * pageSize + 1}–${Math.min((agentPage + 1) * pageSize, visibleAgents.length)} of ${visibleAgents.length}`
              : "0 agents"}
          </span>
          <button
            type="button"
            onClick={() => setAgentPage(page => Math.min(lastAgentPage, page + 1))}
            disabled={agentPage >= lastAgentPage}
            aria-label="Next agents"
            style={{
              height: "32px",
              borderRadius: "3px",
              border: "1px solid var(--ae-border-soft, #C8D0D3)",
              background: agentPage >= lastAgentPage ? "var(--ae-disabled-bg, #EAEFED)" : "var(--ae-surface-1, #FAFCFA)",
              color: agentPage >= lastAgentPage ? "var(--ae-disabled-ink, #647485)" : "var(--ae-text-hi, #12233F)",
              opacity: 1,
            }}
          >›</button>
        </footer>
      </aside>

      {/* CENTER COLUMN (1fr): Selected Citizen Journey */}
      <main className="world-os-person-detail" aria-live="polite" style={{ display: "grid", gap: "14px", minWidth: 0 }}>
        {journeyQuery.isLoading &&
          <div className="world-os-loading" aria-label="Loading selected agent journey" />}
        {journeyQuery.error &&
          <div className="world-os-error" role="alert">{journeyQuery.error.message}</div>}
        {journey && <>
          {/* Selected Citizen Identity Card */}
          <article
            className="cw-card world-os-person-identity"
            style={{
              display: "flex",
              flexDirection: "row",
              flexWrap: "wrap",
              alignItems: "center",
              justifyContent: "space-between",
              gap: "12px 16px",
              padding: "14px 16px",
              minHeight: 0,
              background: "var(--ae-surface-1, #FAFCFA)",
              border: "1px solid var(--ae-border-soft, #C8D0D3)",
              borderRadius: "8px",
              boxShadow: "none",
            }}
          >
            <div style={{ display: "flex", alignItems: "center", gap: "12px", minWidth: 0, flex: "1 1 220px" }}>
              <LivingAgentPortrait agentId={journey.profile.id} name={journey.profile.name} large />
              <div style={{ minWidth: 0, display: "grid", gap: "2px" }}>
                <p
                  className="world-os-kicker"
                  style={{ margin: 0, fontFamily: "var(--ae-font-mono)", fontSize: "10px", letterSpacing: "0.08em", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}
                >
                  Citizen journey · Agent #{journey.profile.id}
                </p>
                <h3 style={{ margin: 0, fontFamily: "var(--ae-font-display)", fontSize: "22px", fontWeight: 700, lineHeight: 1.05, letterSpacing: "-0.025em", color: "var(--ae-text-hi, #12233F)" }}>
                  {journey.profile.name}
                </h3>
                <p style={{ margin: 0, fontSize: "13px", fontWeight: 600, color: "var(--ae-text, #263A53)" }}>
                  {label(journey.profile.role || journey.profile.occupation || journey.profile.kind)}
                </p>
                <small style={{ margin: 0, fontFamily: "var(--ae-font-mono)", fontSize: "11px", color: "var(--ae-text-3, #526476)" }}>
                  {journey.current_state.modeled_residence?.state === "outside" ? "Outside the modeled economy" : journey.current_state.region?.name || "No recorded region"} · as of tick {envelope.tick}
                </small>
              </div>
            </div>
            <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", justifyContent: "flex-end", gap: "8px", flexShrink: 0 }}>
              {journey.runtime
                ? <EvidenceChip source="runtime">{label(journey.runtime.state)}</EvidenceChip>
                : <EvidenceChip source="committed">{tick === "live" ? "No runtime signal" : "Historical"}</EvidenceChip>}
              {journey.current_state.modeled_residence?.state !== "outside" && (
                <Link
                  to={cityUrl({ agent: journey.profile.id })}
                  className="cw-btn cw-btn--primary"
                  style={{
                    display: "inline-flex",
                    alignItems: "center",
                    minHeight: "39px",
                    padding: "0 12px",
                    borderRadius: "3px",
                    background: "var(--ae-accent, #2457D6)",
                    color: "var(--ae-accent-ink, #FAFCFA)",
                    fontSize: "13px",
                    fontWeight: 600,
                    textDecoration: "none",
                    whiteSpace: "nowrap",
                  }}
                >
                  Focus in Live City
                </Link>
              )}
            </div>
          </article>

          {journey.current_state.modeled_residence?.state === "outside" && <p
            style={{
              margin: 0,
              padding: "10px 14px",
              borderRadius: "6px",
              border: "1px solid var(--ae-caution, #B4690E)",
              background: "var(--ae-wash-caution, #FDF4E1)",
              color: "var(--ae-ink-caution, #6E3F04)",
              fontSize: "12px",
              lineHeight: 1.5,
            }}
          >
            Outside since tick {journey.current_state.modeled_residence.since_tick}. Local work, compute, and location are unavailable.
            Recorded history and retained financial interests remain inspectable.
          </p>}

          {/* Inline Collapsible Household Finances */}
          <HouseholdFinances runId={runId} fork={observerState.fork} agentId={journey.profile.id}
            asOfTick={journeyQuery.data!.tick} />

          {/* Skill Growth & Adult Education */}
          <article
            className="cw-card world-os-skill-card"
            style={{
              padding: 0,
              minHeight: 0,
              background: "var(--ae-surface-1, #FAFCFA)",
              border: "1px solid var(--ae-border-soft, #C8D0D3)",
              borderRadius: "8px",
              overflow: "hidden",
              boxShadow: "none",
            }}
          >
            <header
              style={{
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                gap: "10px",
                padding: "10px 14px",
                background: "var(--ae-surface-2, #E5ECE9)",
                borderBottom: "1px solid var(--ae-border-soft, #C8D0D3)",
              }}
            >
              <div>
                <p style={{ margin: 0, fontFamily: "var(--ae-font-mono)", fontSize: "10px", letterSpacing: "0.08em", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}>
                  Verified task ledger · Derived from committed practice
                </p>
                <h3 style={{ margin: "2px 0 0", fontSize: "14px", fontWeight: 700, color: "var(--ae-text-hi, #12233F)" }}>
                  Skill growth
                </h3>
              </div>
              <span style={{ fontFamily: "var(--ae-font-mono)", fontSize: "11px", color: "var(--ae-text-2, #4A5C6E)", whiteSpace: "nowrap" }}>
                {journey.skills.length} tracked
              </span>
            </header>
            <div style={{ padding: "12px 14px" }}>
              <ul style={{ margin: 0, padding: 0, listStyle: "none", display: "grid", gap: "12px" }}>
                {journey.skills.map(skill => {
                  const pct = Math.max(0, Math.min(5, skill.level)) * 20;
                  return <li
                    key={skill.skill_key}
                    style={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr)", gap: "6px", padding: 0, borderBottom: 0 }}
                  >
                    <div style={{ display: "flex", flexWrap: "wrap", alignItems: "baseline", justifyContent: "space-between", gap: "6px" }}>
                      <strong style={{ fontSize: "13px", fontWeight: 700, color: "var(--ae-text-hi, #12233F)" }}>
                        {label(skill.skill_key)}
                      </strong>
                      <span style={{ fontFamily: "var(--ae-font-mono)", fontSize: "11px", color: "var(--ae-text-2, #4A5C6E)", fontVariantNumeric: "tabular-nums" }}>
                        Level {skill.level} · {skill.xp} XP · {skill.milestone_count} milestones
                      </span>
                    </div>
                    <div
                      role="img"
                      aria-label={`Level ${skill.level} of 5`}
                      style={{
                        width: "100%",
                        height: "8px",
                        borderRadius: "2px",
                        background: "var(--ae-surface-2, #E5ECE9)",
                        border: "1px solid var(--ae-border-soft, #C8D0D3)",
                        overflow: "hidden",
                      }}
                    >
                      <div style={{ width: `${pct}%`, height: "100%", background: "var(--ae-accent, #2457D6)" }} />
                    </div>
                  </li>;
                })}
                {!journey.skills.length && (
                  <li style={{ display: "block", padding: 0, borderBottom: 0, fontSize: "12px", color: "var(--ae-text-2, #4A5C6E)" }}>
                    No committed skill milestones yet.
                  </li>
                )}
              </ul>
            </div>
          </article>

          {!!journey.education?.length && <article
            className="cw-card"
            aria-label="Adult education evidence"
            style={{
              background: "var(--ae-surface-1, #FAFCFA)",
              border: "1px solid var(--ae-border-soft, #C8D0D3)",
              borderRadius: "8px",
              overflow: "hidden",
            }}
          >
            <header
              style={{
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                padding: "10px 14px",
                background: "var(--ae-surface-2, #E5ECE9)",
                borderBottom: "1px solid var(--ae-border-soft, #C8D0D3)",
              }}
            >
              <div>
                <p style={{ margin: 0, fontFamily: "var(--ae-font-mono)", fontSize: "10px", letterSpacing: "0.08em", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}>
                  Recorded adult-origin study
                </p>
                <h3 style={{ margin: "2px 0 0", fontSize: "14px", fontWeight: 700, color: "var(--ae-text-hi, #12233F)" }}>
                  Education
                </h3>
              </div>
            </header>
            <ol style={{ margin: 0, padding: 0, listStyle: "none" }}>
              {journey.education.map((item, idx) => <li
                key={item.id}
                style={{
                  display: "flex",
                  flexWrap: "wrap",
                  alignItems: "center",
                  justifyContent: "space-between",
                  gap: "8px",
                  padding: "10px 14px",
                  borderTop: idx > 0 ? "1px solid var(--ae-divider, #DCE3E5)" : "none",
                }}
              >
                <div style={{ display: "grid", gap: "2px" }}>
                  <strong style={{ fontSize: "13px", color: "var(--ae-text-hi, #12233F)" }}>
                    {item.curriculum_key} v{item.version}
                  </strong>
                  <small style={{ fontFamily: "var(--ae-font-mono)", fontSize: "11px", color: "var(--ae-text-2, #4A5C6E)" }}>
                    {label(item.status)} · {item.delivered_minutes}/{item.required_minutes} min · {item.xp} XP{item.awarded_tick != null ? ` · credential at tick ${item.awarded_tick}` : ""}
                  </small>
                </div>
                <Link
                  to={cityUrl({ place: item.place_id })}
                  style={{ fontFamily: "var(--ae-font-mono)", fontSize: "11px", fontWeight: 600, color: "var(--ae-accent, #2457D6)", textDecoration: "underline", whiteSpace: "nowrap" }}
                >
                  Inspect {item.school_key} ↗
                </Link>
              </li>)}
            </ol>
          </article>}

          {/* Employment, Resources & Authorized Places (Hairline Ruled Table) */}
          <article
            className="cw-card"
            style={{
              background: "var(--ae-surface-1, #FAFCFA)",
              border: "1px solid var(--ae-border-soft, #C8D0D3)",
              borderRadius: "8px",
              overflow: "hidden",
            }}
          >
            <header
              style={{
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                gap: "10px",
                padding: "10px 14px",
                background: "var(--ae-surface-2, #E5ECE9)",
                borderBottom: "1px solid var(--ae-border-soft, #C8D0D3)",
              }}
            >
              <div>
                <p style={{ margin: 0, fontFamily: "var(--ae-font-mono)", fontSize: "10px", letterSpacing: "0.08em", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}>
                  Committed state
                </p>
                <h3 style={{ margin: "2px 0 0", fontSize: "14px", fontWeight: 700, color: "var(--ae-text-hi, #12233F)" }}>
                  Employment & resources
                </h3>
              </div>
              <EvidenceChip source="committed">Committed</EvidenceChip>
            </header>
            <dl
              style={{
                margin: 0,
                display: "grid",
                gridTemplateColumns: "repeat(auto-fit, minmax(170px, 1fr))",
                gap: "1px",
                background: "var(--ae-divider, #DCE3E5)",
              }}
            >
              <div style={{ padding: "10px 14px", background: "var(--ae-surface-1, #FAFCFA)" }}>
                <dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", textTransform: "uppercase", letterSpacing: "0.06em", color: "var(--ae-text-3, #526476)" }}>Role</dt>
                <dd style={{ margin: "3px 0 0", fontSize: "13px", fontWeight: 600, color: "var(--ae-text-hi, #12233F)" }}>{journey.current_state.employment?.title || "Not employed"}</dd>
              </div>
              <div style={{ padding: "10px 14px", background: "var(--ae-surface-1, #FAFCFA)" }}>
                <dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", textTransform: "uppercase", letterSpacing: "0.06em", color: "var(--ae-text-3, #526476)" }}>Employer</dt>
                <dd style={{ margin: "3px 0 0", fontSize: "13px", fontWeight: 600, color: "var(--ae-text-hi, #12233F)" }}>{journey.current_state.employment?.firm_name || "No active employer"}</dd>
              </div>
              {journey.current_state.cash_by_currency != null
                ? Object.entries(journey.current_state.cash_by_currency).map(([currency, amount]) => (
                  <div key={currency} style={{ padding: "10px 14px", background: "var(--ae-surface-1, #FAFCFA)" }}>
                    <dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", textTransform: "uppercase", letterSpacing: "0.06em", color: "var(--ae-text-3, #526476)" }}>Cash · {currency}</dt>
                    <dd style={{ margin: "3px 0 0", fontFamily: "var(--ae-font-mono)", fontSize: "13px", fontWeight: 700, fontVariantNumeric: "tabular-nums", color: "var(--ae-text-hi, #12233F)" }}>{formatCents(amount)}</dd>
                  </div>
                ))
                : <div style={{ padding: "10px 14px", background: "var(--ae-surface-1, #FAFCFA)" }}>
                  <dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", textTransform: "uppercase", letterSpacing: "0.06em", color: "var(--ae-text-3, #526476)" }}>Ledger balance</dt>
                  <dd style={{ margin: "3px 0 0", fontFamily: "var(--ae-font-mono)", fontSize: "13px", fontWeight: 700, fontVariantNumeric: "tabular-nums", color: "var(--ae-text-hi, #12233F)" }}>{formatCents(journey.current_state.balance_cents)}</dd>
                </div>}
              <div style={{ padding: "10px 14px", background: "var(--ae-surface-1, #FAFCFA)" }}>
                <dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", textTransform: "uppercase", letterSpacing: "0.06em", color: "var(--ae-text-3, #526476)" }}>Compute tier</dt>
                <dd style={{ margin: "3px 0 0", fontFamily: "var(--ae-font-mono)", fontSize: "12px", color: "var(--ae-text, #263A53)" }}>{label(journey.current_state.compute?.tier, "Unavailable")}</dd>
              </div>
              <div style={{ padding: "10px 14px", background: "var(--ae-surface-1, #FAFCFA)" }}>
                <dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", textTransform: "uppercase", letterSpacing: "0.06em", color: "var(--ae-text-3, #526476)" }}>Employment since</dt>
                <dd style={{ margin: "3px 0 0", fontFamily: "var(--ae-font-mono)", fontSize: "12px", color: "var(--ae-text, #263A53)" }}>{journey.current_state.employment ? `Tick ${journey.current_state.employment.start_tick}` : "Not applicable"}</dd>
              </div>
              <div style={{ padding: "10px 14px", background: "var(--ae-surface-1, #FAFCFA)" }}>
                <dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", textTransform: "uppercase", letterSpacing: "0.06em", color: "var(--ae-text-3, #526476)" }}>Compute payer</dt>
                <dd style={{ margin: "3px 0 0", fontFamily: "var(--ae-font-mono)", fontSize: "12px", color: "var(--ae-text, #263A53)" }}>{label(journey.current_state.compute?.payer_type, "Not applicable")}</dd>
              </div>
            </dl>
            <div style={{ padding: "9px 14px", borderTop: "1px solid var(--ae-border-soft, #C8D0D3)", background: "var(--ae-surface-1, #FAFCFA)" }}>
              {journey.current_state.employment
                ? <Link
                  to={cityUrl({
                    agent: journey.profile.id,
                    organization: journey.current_state.employment.firm_name,
                  })}
                  style={{ fontFamily: "var(--ae-font-mono)", fontSize: "11px", fontWeight: 600, color: "var(--ae-accent, #2457D6)", textDecoration: "underline" }}
                >
                  Focus {journey.current_state.employment.firm_name} in Live City
                </Link>
                : <small style={{ fontSize: "12px", color: "var(--ae-text-2, #4A5C6E)" }}>No active employment evidence exists at this tick.</small>}
            </div>
          </article>

          {/* Authorized Places (Residence & Workplace — privacy-masked) */}
          <section
            aria-label="Residence and workplace"
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))",
              gap: "10px",
            }}
          >
            {[
              { kind: "Residence", place: journey.current_state.residence, emptyNote: "No residence evidence at this tick" },
              { kind: "Workplace", place: journey.current_state.workplace, emptyNote: "No workplace evidence at this tick" },
            ].map(item => (
              <article
                key={item.kind}
                className="cw-card"
                style={{
                  display: "grid",
                  gap: "6px",
                  padding: "12px 14px",
                  background: "var(--ae-surface-1, #FAFCFA)",
                  border: "1px solid var(--ae-border-soft, #C8D0D3)",
                  borderRadius: "8px",
                }}
              >
                <span style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", fontWeight: 700, letterSpacing: "0.08em", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}>
                  {item.kind}
                </span>
                <strong style={{ fontSize: "13px", fontWeight: 700, color: "var(--ae-text-hi, #12233F)" }}>
                  {placeLabel(item.place)}
                </strong>
                {item.place?.id
                  ? <Link
                    to={cityUrl({ place: item.place.id })}
                    style={{ fontFamily: "var(--ae-font-mono)", fontSize: "11px", fontWeight: 600, color: "var(--ae-accent, #2457D6)", textDecoration: "underline" }}
                  >
                    Open in Live City ↗
                  </Link>
                  : <small style={{ fontSize: "11px", color: "var(--ae-text-2, #4A5C6E)" }}>
                    {item.place?.visibility === "region_only"
                      ? "Exact peripheral location is protected"
                      : item.emptyNote}
                  </small>}
              </article>
            ))}
          </section>

          {/* Committed Journey Milestones Ledger */}
          <article
            className="cw-card"
            style={{
              background: "var(--ae-surface-1, #FAFCFA)",
              border: "1px solid var(--ae-border-soft, #C8D0D3)",
              borderRadius: "8px",
              overflow: "hidden",
            }}
          >
            <header
              style={{
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                gap: "10px",
                padding: "10px 14px",
                background: "var(--ae-surface-2, #E5ECE9)",
                borderBottom: "1px solid var(--ae-border-soft, #C8D0D3)",
              }}
            >
              <div>
                <p style={{ margin: 0, fontFamily: "var(--ae-font-mono)", fontSize: "10px", letterSpacing: "0.08em", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}>
                  Recent ledger · Committed progress
                </p>
                <h3 style={{ margin: "2px 0 0", fontSize: "14px", fontWeight: 700, color: "var(--ae-text-hi, #12233F)" }}>
                  Journey milestones
                </h3>
              </div>
              <span style={{ fontFamily: "var(--ae-font-mono)", fontSize: "11px", color: "var(--ae-text-2, #4A5C6E)", whiteSpace: "nowrap" }}>
                {journey.milestones.total} records
              </span>
            </header>
            <div style={{ overflowX: "auto" }}>
              {journey.milestones.items.length ? (
                <table className="cw-table" style={{ width: "100%", borderCollapse: "collapse", fontSize: "12px" }}>
                  <thead>
                    <tr style={{ background: "var(--ae-surface-3, #F3F6F4)", borderBottom: "1px solid var(--ae-border-soft, #C8D0D3)" }}>
                      <th scope="col" style={{ padding: "8px 12px", textAlign: "left", fontFamily: "var(--ae-font-mono)", fontSize: "10px", textTransform: "uppercase", letterSpacing: "0.07em", color: "var(--ae-text-3, #526476)" }}>Tick</th>
                      <th scope="col" style={{ padding: "8px 12px", textAlign: "left", fontFamily: "var(--ae-font-mono)", fontSize: "10px", textTransform: "uppercase", letterSpacing: "0.07em", color: "var(--ae-text-3, #526476)" }}>Stage</th>
                      <th scope="col" style={{ padding: "8px 12px", textAlign: "left", fontFamily: "var(--ae-font-mono)", fontSize: "10px", textTransform: "uppercase", letterSpacing: "0.07em", color: "var(--ae-text-3, #526476)" }}>Summary</th>
                      <th scope="col" style={{ padding: "8px 12px", textAlign: "right", fontFamily: "var(--ae-font-mono)", fontSize: "10px", textTransform: "uppercase", letterSpacing: "0.07em", color: "var(--ae-text-3, #526476)" }}>Evidence</th>
                    </tr>
                  </thead>
                  <tbody>
                    {journey.milestones.items.slice(0, 6).map(item => (
                      <tr key={item.activity_id} style={{ borderBottom: "1px solid var(--ae-divider, #DCE3E5)" }}>
                        <td style={{ padding: "9px 12px", fontFamily: "var(--ae-font-mono)", fontSize: "11px", fontVariantNumeric: "tabular-nums", color: "var(--ae-text-2, #4A5C6E)", whiteSpace: "nowrap" }}>
                          t{item.tick}
                        </td>
                        <td style={{ padding: "9px 12px", fontFamily: "var(--ae-font-mono)", fontSize: "11px", color: "var(--ae-text-2, #4A5C6E)", whiteSpace: "nowrap" }}>
                          {label(item.stage)}
                        </td>
                        <td style={{ padding: "9px 12px", color: "var(--ae-text-hi, #12233F)", fontWeight: 500 }}>
                          {item.title}
                        </td>
                        <td style={{ padding: "9px 12px", textAlign: "right" }}>
                          <EvidenceChip source={item.source}>{label(item.source)}</EvidenceChip>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              ) : (
                <p style={{ margin: 0, padding: "14px", fontSize: "12px", color: "var(--ae-text-2, #4A5C6E)" }}>
                  No committed milestones exist at this tick.
                </p>
              )}
            </div>
          </article>

          {/* Authorized Public Outputs */}
          <article
            className="cw-card"
            style={{
              background: "var(--ae-surface-1, #FAFCFA)",
              border: "1px solid var(--ae-border-soft, #C8D0D3)",
              borderRadius: "8px",
              overflow: "hidden",
            }}
          >
            <header
              style={{
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                gap: "10px",
                padding: "10px 14px",
                background: "var(--ae-surface-2, #E5ECE9)",
                borderBottom: "1px solid var(--ae-border-soft, #C8D0D3)",
              }}
            >
              <div>
                <p style={{ margin: 0, fontFamily: "var(--ae-font-mono)", fontSize: "10px", letterSpacing: "0.08em", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}>
                  Authorized public record
                </p>
                <h3 style={{ margin: "2px 0 0", fontSize: "14px", fontWeight: 700, color: "var(--ae-text-hi, #12233F)" }}>
                  Public outputs
                </h3>
              </div>
              <EvidenceChip source="derived">Derived</EvidenceChip>
            </header>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(3, minmax(0, 1fr))", gap: "1px", background: "var(--ae-divider, #DCE3E5)", borderBottom: "1px solid var(--ae-divider, #DCE3E5)" }}>
              {[
                [journey.public_outputs.length, "Published outputs"],
                [journey.projects.length, "Linked streams"],
                [journey.evidence_refs.length, "Evidence refs"],
              ].map(([count, caption]) => (
                <div key={String(caption)} style={{ padding: "10px 12px", textAlign: "center", background: "var(--ae-surface-1, #FAFCFA)" }}>
                  <strong style={{ display: "block", fontFamily: "var(--ae-font-mono)", fontSize: "16px", fontWeight: 700, fontVariantNumeric: "tabular-nums", color: "var(--ae-text-hi, #12233F)" }}>
                    {count}
                  </strong>
                  <small style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", color: "var(--ae-text-3, #526476)" }}>
                    {caption}
                  </small>
                </div>
              ))}
            </div>
            <p style={{ margin: 0, padding: "10px 14px", fontSize: "12px", color: "var(--ae-text-2, #4A5C6E)" }}>
              Private bodies omitted; prompts, reasoning and memory contents are also excluded.
            </p>
          </article>
        </>}
      </main>

      {/* RIGHT COLUMN (316px): Projects & 4-Stage Construction Storyboard */}
      <aside
        className="world-os-project-rail"
        aria-label="Projects and progress streams"
        style={{ display: "grid", gap: "14px", minWidth: 0 }}
      >
        <article
          className="cw-card world-os-project-hero"
          style={{
            background: "var(--ae-surface-1, #FAFCFA)",
            border: "1px solid var(--ae-border-soft, #C8D0D3)",
            borderRadius: "8px",
            overflow: "hidden",
            boxShadow: "none",
          }}
        >
          <header
            style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: "8px",
              padding: "10px 14px",
              background: "var(--ae-surface-2, #E5ECE9)",
              borderBottom: "1px solid var(--ae-border-soft, #C8D0D3)",
              minHeight: 0,
            }}
          >
            <div>
              <p style={{ margin: 0, fontFamily: "var(--ae-font-mono)", fontSize: "10px", letterSpacing: "0.08em", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}>
                Projects & construction
              </p>
              <h3 style={{ margin: "2px 0 0", fontSize: "14px", fontWeight: 700, color: "var(--ae-text-hi, #12233F)" }}>
                {selectedProject ? label(selectedProject.kind) : "No project yet"}
              </h3>
            </div>
            {selectedProject && <EvidenceChip source={selectedProject.source}>{label(selectedProject.source)}</EvidenceChip>}
          </header>
          <div style={{ borderBottom: "1px solid var(--ae-border-soft, #C8D0D3)", background: "var(--ae-surface-2, #E5ECE9)" }}>
            {selectedProject?.kind === "construction"
              ? <ConstructionStageArt stage={normalizeConstructionStage(selectedProject.stage)} />
              : <ProgressStreamArt kind={selectedProject?.kind || "progress"} />}
          </div>
          {selectedProject ? <div style={{ padding: "14px", display: "grid", gap: "12px", background: "var(--ae-surface-1, #FAFCFA)" }}>
            <div style={{ display: "flex", alignItems: "flex-start", justifyContent: "space-between", gap: "8px" }}>
              <div style={{ minWidth: 0 }}>
                <h3 style={{ margin: 0, fontSize: "16px", fontWeight: 700, color: "var(--ae-text-hi, #12233F)" }}>
                  {selectedProject.title}
                </h3>
                <p style={{ margin: "3px 0 0", fontFamily: "var(--ae-font-mono)", fontSize: "11px", color: "var(--ae-text-2, #4A5C6E)" }}>
                  {selectedProject.region?.name || "No public region"} · updated tick {selectedProject.updated_tick}
                </p>
              </div>
              <span
                style={{
                  padding: "2px 7px",
                  borderRadius: "3px",
                  border: "1px solid var(--ae-accent, #2457D6)",
                  background: "var(--ae-wash-accent, #EAF0FC)",
                  color: "var(--ae-accent, #2457D6)",
                  fontFamily: "var(--ae-font-mono)",
                  fontSize: "10px",
                  fontWeight: 700,
                  textTransform: "uppercase",
                  whiteSpace: "nowrap",
                  flexShrink: 0,
                }}
              >
                {label(selectedProject.stage)}
              </span>
            </div>

            {selectedProject.kind === "construction" ? (
              <div
                style={{
                  display: "grid",
                  gridTemplateColumns: "1fr 1fr",
                  gap: "1px",
                  background: "var(--ae-border-soft, #C8D0D3)",
                  border: "1px solid var(--ae-border-soft, #C8D0D3)",
                  borderRadius: "4px",
                  overflow: "hidden",
                }}
              >
                <div style={{ padding: "10px", background: "var(--ae-surface-1, #FAFCFA)", display: "grid", gap: "3px" }}>
                  <span style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", textTransform: "uppercase", letterSpacing: "0.06em", color: "var(--ae-text-3, #526476)" }}>
                    Funding
                  </span>
                  <strong style={{ fontFamily: "var(--ae-font-mono)", fontSize: "13px", fontWeight: 700, fontVariantNumeric: "tabular-nums", color: "var(--ae-text-hi, #12233F)" }}>
                    {numberMetric(selectedProject, "contributed_funding_cents").toLocaleString()} cents
                  </strong>
                  <small style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", fontVariantNumeric: "tabular-nums", color: "var(--ae-text-2, #4A5C6E)" }}>
                    of {numberMetric(selectedProject, "required_funding_cents").toLocaleString()} committed
                  </small>
                  <div
                    role="progressbar"
                    aria-label="Construction funding"
                    aria-valuemin={0}
                    aria-valuemax={Math.max(1, numberMetric(selectedProject, "required_funding_cents"))}
                    aria-valuenow={numberMetric(selectedProject, "contributed_funding_cents")}
                    style={{ marginTop: "4px", height: "6px", borderRadius: "2px", background: "var(--ae-surface-2, #E5ECE9)", border: "1px solid var(--ae-border-soft, #C8D0D3)", overflow: "hidden" }}
                  >
                    <div
                      style={{
                        height: "100%",
                        width: `${Math.min(100, Math.round((numberMetric(selectedProject, "contributed_funding_cents") / Math.max(1, numberMetric(selectedProject, "required_funding_cents"))) * 100))}%`,
                        background: "var(--ae-accent, #2457D6)",
                      }}
                    />
                  </div>
                </div>
                <div style={{ padding: "10px", background: "var(--ae-surface-1, #FAFCFA)", display: "grid", gap: "3px" }}>
                  <span style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", textTransform: "uppercase", letterSpacing: "0.06em", color: "var(--ae-text-3, #526476)" }}>
                    Work units
                  </span>
                  <strong style={{ fontFamily: "var(--ae-font-mono)", fontSize: "13px", fontWeight: 700, fontVariantNumeric: "tabular-nums", color: "var(--ae-text-hi, #12233F)" }}>
                    {numberMetric(selectedProject, "contributed_work_units").toLocaleString()}
                  </strong>
                  <small style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", fontVariantNumeric: "tabular-nums", color: "var(--ae-text-2, #4A5C6E)" }}>
                    of {numberMetric(selectedProject, "required_work_units").toLocaleString()} stored
                  </small>
                  <div
                    role="progressbar"
                    aria-label="Construction work units"
                    aria-valuemin={0}
                    aria-valuemax={Math.max(1, numberMetric(selectedProject, "required_work_units"))}
                    aria-valuenow={numberMetric(selectedProject, "contributed_work_units")}
                    style={{ marginTop: "4px", height: "6px", borderRadius: "2px", background: "var(--ae-surface-2, #E5ECE9)", border: "1px solid var(--ae-border-soft, #C8D0D3)", overflow: "hidden" }}
                  >
                    <div
                      style={{
                        height: "100%",
                        width: `${Math.min(100, Math.round((numberMetric(selectedProject, "contributed_work_units") / Math.max(1, numberMetric(selectedProject, "required_work_units"))) * 100))}%`,
                        background: "var(--ae-accent, #2457D6)",
                      }}
                    />
                  </div>
                </div>
              </div>
            ) : (
              <dl style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "8px", margin: 0, paddingTop: "8px", borderTop: "1px solid var(--ae-divider, #DCE3E5)" }}>
                <div>
                  <dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}>Status</dt>
                  <dd style={{ margin: "2px 0 0", fontFamily: "var(--ae-font-mono)", fontSize: "12px", color: "var(--ae-text-hi, #12233F)" }}>{label(selectedProject.status)}</dd>
                </div>
                <div>
                  <dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}>Milestones</dt>
                  <dd style={{ margin: "2px 0 0", fontFamily: "var(--ae-font-mono)", fontSize: "12px", color: "var(--ae-text-hi, #12233F)" }}>{selectedProject.milestone_count}</dd>
                </div>
                <div>
                  <dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}>Started</dt>
                  <dd style={{ margin: "2px 0 0", fontFamily: "var(--ae-font-mono)", fontSize: "12px", color: "var(--ae-text-hi, #12233F)" }}>Tick {selectedProject.started_tick}</dd>
                </div>
                <div>
                  <dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}>Evidence</dt>
                  <dd style={{ margin: "2px 0 0", fontFamily: "var(--ae-font-mono)", fontSize: "12px", color: "var(--ae-text-hi, #12233F)" }}>{selectedProject.evidence_refs.length} refs</dd>
                </div>
              </dl>
            )}

            {selectedProject.ownership && (
              <dl style={{ display: "grid", gap: "6px", margin: 0, paddingTop: "8px", borderTop: "1px solid var(--ae-divider, #DCE3E5)" }}>
                <div>
                  <dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}>Owners</dt>
                  <dd style={{ margin: "2px 0 0", fontSize: "12px", color: "var(--ae-text-hi, #12233F)" }}>
                    {selectedProject.ownership.owners.map(owner => `${owner.name} (${owner.numerator}/${owner.denominator})`).join(", ")}
                  </dd>
                </div>
                <div>
                  <dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}>Manages project</dt>
                  <dd style={{ margin: "2px 0 0", fontSize: "12px", color: "var(--ae-text-hi, #12233F)" }}>
                    {selectedProject.ownership.operator
                      ? `${selectedProject.ownership.operator.name} · ${label(selectedProject.ownership.operator.capacity)}` : "Unassigned"}
                  </dd>
                </div>
                <div>
                  <dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}>Original owner</dt>
                  <dd style={{ margin: "2px 0 0", fontSize: "12px", color: "var(--ae-text-hi, #12233F)" }}>{selectedProject.ownership.original_owner.name}</dd>
                </div>
              </dl>
            )}

            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: "8px", paddingTop: "10px", borderTop: "1px solid var(--ae-divider, #DCE3E5)" }}>
              <p style={{ margin: 0, fontSize: "11px", lineHeight: 1.4, color: "var(--ae-text-2, #4A5C6E)" }}>
                {["aggregated", "aggregated_private"].includes(selectedProject.privacy)
                  ? "Regional aggregate: private owner and exact location are protected."
                  : `${selectedProject.evidence_refs.length} authorized evidence reference${selectedProject.evidence_refs.length === 1 ? "" : "s"}.`}
              </p>
              {(selectedProject.kind === "construction" || selectedProject.owner_agent_id || selectedProject.place || selectedProject.organization) && (
                <Link
                  to={projectUrl(selectedProject)}
                  style={{ fontFamily: "var(--ae-font-mono)", fontSize: "11px", fontWeight: 700, color: "var(--ae-accent, #2457D6)", textDecoration: "underline", whiteSpace: "nowrap" }}
                >
                  Open in Live City ↗
                </Link>
              )}
            </div>
          </div> : <div style={{ padding: "16px", background: "var(--ae-surface-1, #FAFCFA)" }}>
            <strong style={{ fontSize: "13px", color: "var(--ae-text-hi, #12233F)" }}>No committed project at tick {envelope.tick}</strong>
            <p style={{ margin: "6px 0 0", fontSize: "12px", lineHeight: 1.5, color: "var(--ae-text-2, #4A5C6E)" }}>
              When agents propose, permit, fund and build, their stored progress will appear here.
            </p>
          </div>}
        </article>

        {/* 4-Stage Construction Storyboard Card */}
        <div
          className="cw-card"
          style={{
            padding: "14px",
            background: "var(--ae-surface-1, #FAFCFA)",
            border: "1px solid var(--ae-border-soft, #C8D0D3)",
            borderRadius: "8px",
          }}
        >
          <ConstructionStoryboard
            stage={storyboardProject?.stage || ""}
            lifecycle={storyboardProject ? label(storyboardProject.stage) : "No construction project at this tick"}
          />
        </div>

        {/* All Progress Streams Collapsible Browser */}
        <details
          className="cw-card world-os-project-browser"
          style={{
            display: "block",
            background: "var(--ae-surface-1, #FAFCFA)",
            border: "1px solid var(--ae-border-soft, #C8D0D3)",
            borderRadius: "8px",
            overflow: "hidden",
            boxShadow: "none",
          }}
        >
          <summary
            style={{
              background: "var(--ae-surface-2, #E5ECE9)",
              color: "var(--ae-text-hi, #12233F)",
              padding: "10px 14px",
              minHeight: "48px",
            }}
          >
            <span>
              <strong style={{ fontSize: "13px", color: "var(--ae-text-hi, #12233F)" }}>All progress streams</strong>
              <small style={{ fontFamily: "var(--ae-font-mono)", fontSize: "11px", color: "var(--ae-text-2, #4A5C6E)" }}>
                {data.summary.projects_total} match this view
              </small>
            </span>
            <i aria-hidden="true" style={{ color: "var(--ae-text-2, #4A5C6E)" }}>⌄</i>
          </summary>
          <div
            className="world-os-project-filters"
            style={{
              background: "var(--ae-surface-1, #FAFCFA)",
              borderTop: "1px solid var(--ae-border-soft, #C8D0D3)",
              padding: "10px 12px",
            }}
          >
            <label style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", fontWeight: 600, color: "var(--ae-text-2, #4A5C6E)" }}>
              <span>Kind</span>
              <select
                value={projectKind}
                onChange={event => patchPeopleFilter("project_kind", event.target.value)}
                style={{
                  minHeight: "36px",
                  borderRadius: "3px",
                  border: "1px solid var(--ae-border, #8FA0AA)",
                  background: "var(--ae-surface-1, #FAFCFA)",
                  color: "var(--ae-text-hi, #12233F)",
                  fontSize: "12px",
                  padding: "4px 8px",
                }}
              >
                {PROJECT_KINDS.map(([value, text]) =>
                  <option key={value} value={value}>{text}</option>,
                )}
              </select>
            </label>
            <label style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", fontWeight: 600, color: "var(--ae-text-2, #4A5C6E)" }}>
              <span>Status</span>
              <select
                value={projectStatus}
                onChange={event => patchPeopleFilter("project_status", event.target.value)}
                style={{
                  minHeight: "36px",
                  borderRadius: "3px",
                  border: "1px solid var(--ae-border, #8FA0AA)",
                  background: "var(--ae-surface-1, #FAFCFA)",
                  color: "var(--ae-text-hi, #12233F)",
                  fontSize: "12px",
                  padding: "4px 8px",
                }}
              >
                <option value="all">All statuses</option>
                <option value="active">Active</option>
                <option value="completed">Completed</option>
                <option value="cancelled">Cancelled</option>
                <option value="paused">Paused</option>
              </select>
            </label>
          </div>
          <div className="world-os-project-list" style={{ padding: "8px 10px 10px", background: "var(--ae-surface-1, #FAFCFA)" }}>
            {data.projects.slice(0, 24).map(project => {
              const isSelected = selectedProject?.project_id === project.project_id;
              return <article
                className={`world-os-project-card${isSelected ? " selected" : ""}`}
                key={project.project_id}
                style={{
                  border: `1px solid ${isSelected ? "var(--ae-accent, #2457D6)" : "var(--ae-border-soft, #C8D0D3)"}`,
                  borderRadius: "4px",
                  background: isSelected ? "var(--ae-wash-accent, #EAF0FC)" : "var(--ae-surface-1, #FAFCFA)",
                  padding: "8px 10px",
                  display: "flex",
                  alignItems: "flex-start",
                  justifyContent: "space-between",
                  gap: "8px",
                }}
              >
                <Link
                  to={workspaceProjectUrl(project)}
                  style={{ display: "grid", gap: "2px", minWidth: 0, padding: 0, textDecoration: "none", color: "inherit" }}
                >
                  <span style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}>
                    {label(project.kind)}
                  </span>
                  <strong style={{ fontSize: "12px", fontWeight: 700, color: "var(--ae-text-hi, #12233F)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                    {project.title}
                  </strong>
                  <small style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", color: "var(--ae-text-2, #4A5C6E)" }}>
                    {label(project.stage)} · t{project.updated_tick} · {project.milestone_count} milestones
                  </small>
                </Link>
                <EvidenceChip source={project.source}>{label(project.source)}</EvidenceChip>
              </article>;
            })}
            {!data.projects.length && <div style={{ padding: "12px", textAlign: "center", fontSize: "12px", color: "var(--ae-text-2, #4A5C6E)" }}>
              No projects match these filters at tick {envelope.tick}.
            </div>}
          </div>
        </details>
      </aside>
    </div>
  </section>;
}
