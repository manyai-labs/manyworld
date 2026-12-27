import type {
  CivBuilding,
  CivCitizen,
  CivCity,
  CivConversation,
  CivCorridor,
} from "../components/CivilizationMap";

export type ModelTierRow = {
  tier: "local" | "flash" | "premium";
  label: string;
  citizens_total: number;
  citizens_living: number;
  survival_rate: number;
  avg_cash_cents: number | null;
  avg_net_worth_cents: number | null;
  median_net_worth_cents: number | null;
  firms_founded: number;
  degrees_earned: number;
  court_wins: number;
  court_cases: number;
  court_win_rate: number;
  legislator_seats: number;
};

export type ModelCohortRow = {
  name: string;
  provider: string;
  model: string;
  configured_count: number;
  citizens_total: number;
  citizens_living: number;
  survival_rate: number;
  avg_cash_cents: number | null;
  avg_net_worth_cents: number | null;
  median_net_worth_cents: number | null;
  firms_founded: number;
  degrees_earned: number;
  court_wins: number;
  court_cases: number;
  court_win_rate: number;
  legislator_seats: number;
};

export type StockRow = {
  id: number;
  name: string;
  sector: string;
  status: string;
  city_name: string;
  last_price_cents: number | null;
  market_cap_cents: number | null;
  priced?: boolean;
  employees: number;
};

export type BankRow = {
  id: number;
  name: string;
  status: string;
  region_id?: number | null;
  city_name?: string;
  currency_code?: string;
  reserves_cents: number;
  deposits_cents: number;
  reserve_ratio_bps: number | null;
  reserve_requirement_bps: number;
  active_loans_count: number;
};

export type UniversityRow = {
  program_id: number;
  name: string;
  operator_name?: string;
  major: string;
  seats: number;
  enrolled: number;
  graduates: number;
  tuition_cents: number;
  scholarship_remaining_cents: number;
};

export type RunPreset = {
  id: string;
  name: string;
  summary: string;
  models: string[];
  required_env: string | null;
  env_configured: boolean;
  cli_command: string;
};

export type PauseReason = string | { reason?: string; detail?: string; [k: string]: unknown } | null;

export type OverviewResponse = {
  meta: {
    run_id: string;
    tick: number;
    status: string;
    pause_reason?: PauseReason;
    semantics_version: number;
    living_citizens: number;
    cities_count: number;
    corridors_count: number;
    firms_count: number;
    hospitals_count: number;
    universities_count: number;
    open_court_cases: number;
    enacted_bills: number;
    total_conversations?: number;
    total_direct_messages?: number;
    total_spend_usd?: number;
    routed_models?: Record<string, string>;
    presets?: RunPreset[];
    ledger_conserved: boolean;
    grand_sum_cents: number;
  };
  cities: CivCity[];
  corridors: CivCorridor[];
  buildings: CivBuilding[];
  citizens: CivCitizen[];
  active_conversations?: CivConversation[];
  model_iq_leaderboard: ModelTierRow[];
  model_cohorts?: ModelCohortRow[];
  banks?: BankRow[];
  stock_market: StockRow[];
  universities: UniversityRow[];
  city_pressures?: Array<{
    tick: number;
    region_id: number;
    region_key: string;
    region_name: string;
    population: number;
    housing_occupancy_bps: number;
    market_rent_multiplier_bps: number;
    hospital_load_bps: number;
    university_load_bps: number;
    commercial_vacancy_bps: number;
    outer_ring_index: number;
    recommended_templates: string[];
    expansion_signal: string;
  }>;
  bankrupt_auctions?: Array<{
    auction_id: number;
    firm_id: number;
    firm_name: string;
    sector: string;
    region_id: number;
    building_type: string;
    zone_key: string;
    currency_code: string;
    reserve_price_cents: number;
    highest_bid_cents: number;
    min_next_bid_cents: number;
    auction_ends_tick: number;
  }>;
};

export type PulseResponse = {
  tick: number;
  articles: Array<{
    id: number;
    tick: number;
    outlet_name: string;
    headline: string;
    body: string;
    beat: string;
    distortion_score: number;
    source_event_ids: number[];
  }>;
  trials: Array<{
    id: number;
    claim_type: string;
    status: string;
    outcome: string | null;
    rationale_summary: string | null;
    transcript: Array<{
      turn_index: number;
      role: string;
      speaker_name: string;
      argument_text: string;
    }>;
  }>;
  precedents: Array<{
    id: number;
    matter_id: number;
    claim_type: string;
    outcome: string;
    remedy_type: string;
    holding_summary: string;
    judge_name: string | null;
    decided_tick: number;
  }>;
  legislators: Array<{
    id: number;
    agent_id: number;
    name: string;
    kind: string;
    chamber: string;
    seat_number: number;
    party_name: string;
  }>;
  bills: Array<{
    id: number;
    title: string;
    status: string;
    policy_changes: Record<string, unknown>;
  }>;
  promises: Array<{
    id: number;
    agent_id: number;
    agent_name: string;
    target_rule: string;
    direction: string;
    summary: string;
    status: string;
    promised_tick: number;
  }>;
  communications?: CivConversation[];
};

export type RunStatusResponse = {
  run_id?: string;
  tick: number;
  status: string;
  running: boolean;
  pause_reason?: PauseReason;
};

export const TERMINAL_STATUSES = new Set(["completed", "failed", "finished", "halted", "stopped"]);
export const TAB_ORDER = ["comms", "pulse", "economy", "citizens"] as const;
export type TabKey = (typeof TAB_ORDER)[number];

export function fmtUsd(cents: number | null | undefined): string {
  if (cents == null || !Number.isFinite(cents)) return "—";
  return `$${(cents / 100).toLocaleString("en-US", { minimumFractionDigits: 0, maximumFractionDigits: 0 })}`;
}

export function fmtPauseReasonRaw(reason: PauseReason | undefined): string | null {
  if (!reason) return null;
  if (typeof reason === "string") return reason;
  const parts = [reason.reason, reason.detail].filter(Boolean).map(String);
  return parts.length ? parts.join(" — ") : JSON.stringify(reason);
}

function summarizeProviderDetail(detail: string): string {
  const clean = detail.replace(/\s+/g, " ").trim();
  const jsonStart = clean.indexOf("{");
  let summary = clean;
  if (jsonStart > 0) {
    const prefix = clean
      .slice(0, jsonStart)
      .replace(/:\s*AdapterHTTPError:\s*/i, " — ")
      .replace(/\s+from\s+https?:\/\/\S+?:?\s*$/i, "")
      .replace(/[:\s—-]+$/, "")
      .trim();
    const jsonPart = clean.slice(jsonStart);
    const msgMatch = jsonPart.match(/"message"\s*:\s*"([^"]+)"/);
    const extracted = msgMatch?.[1]?.trim();
    if (extracted) {
      summary = prefix ? `${prefix}: ${extracted}` : extracted;
    } else if (prefix) {
      summary = prefix;
    }
  }
  if (summary.length <= 165) return summary;
  const cut = summary.slice(0, 162);
  const lastSpace = cut.lastIndexOf(" ");
  return `${(lastSpace > 80 ? cut.slice(0, lastSpace) : cut).replace(/[.,;:\s-]+$/, "")}…`;
}

export function fmtPauseReason(reason: PauseReason | undefined): string | null {
  if (!reason) return null;
  if (typeof reason === "string") return summarizeProviderDetail(reason);
  const head = reason.reason ? String(reason.reason).trim() : "";
  const detail = reason.detail ? summarizeProviderDetail(String(reason.detail)) : "";
  if (head && detail) return summarizeProviderDetail(`${head} — ${detail}`);
  if (detail || head) return detail || head;
  return summarizeProviderDetail(JSON.stringify(reason));
}

export function tierColorDot(tier: string): string {
  if (tier === "premium") return "var(--ae-pos)";
  if (tier === "flash") return "var(--ae-caution)";
  return "var(--ae-accent)";
}

const COHORT_PALETTE = ["#38bdf8", "#22c55e", "#f59e0b", "#a78bfa", "#fb7185", "#14b8a6", "#f97316", "#60a5fa"];

export function cohortColorDot(index: number): string {
  return COHORT_PALETTE[Math.abs(index) % COHORT_PALETTE.length];
}

export function shortModelName(model: string | null | undefined): string {
  const raw = String(model || "").trim();
  if (!raw) return "";
  const noFree = raw.endsWith(":free") ? raw.slice(0, -5) : raw;
  const slashIdx = noFree.lastIndexOf("/");
  return slashIdx >= 0 ? noFree.slice(slashIdx + 1) : noFree;
}

export function normalizeTickCopy(text: string): string {
  return text.replace(/\bTick\s+(\d+)\b/g, "Day $1");
}

export function fmtEnumLabel(raw: string | null | undefined): string {
  const text = String(raw || "").trim();
  if (!text) return "";
  return text
    .replace(/[_-]+/g, " ")
    .split(/\s+/)
    .map((part) => (part ? part.charAt(0).toUpperCase() + part.slice(1).toLowerCase() : ""))
    .join(" ");
}
