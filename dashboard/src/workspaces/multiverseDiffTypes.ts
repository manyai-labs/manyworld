import type { CausalEdge, CausalNode, StableReference } from "../generated/worldOs";

export type BranchInfo = {
  run_id: string;
  parent_run_id: string | null;
  fork_tick: number | null;
  tick: number;
  seed: number;
  status: string;
  label: string;
  interventions: Array<Record<string, any>>;
  policy_overrides: Record<string, any>;
  is_active: boolean;
  is_root: boolean;
  available_checkpoints: number[];
};

export type BranchFamilyData = {
  active_run_id: string;
  root_run_id: string;
  family_count: number;
  max_advance_ticks: number;
  branches: BranchInfo[];
};

export type MacroCard = {
  metric: string;
  label: string;
  unit: string;
  base_value: number | null;
  branch_value: number | null;
  delta: number | null;
  pct_delta: number | null;
  direction: "improved" | "distressed" | "neutral";
};

export type EntityFateRow = {
  key: string;
  entity_type: "bank" | "firm" | "agent";
  entity_id: number;
  name: string;
  fate: "improved" | "distressed" | "unchanged";
  severity: number;
  base_status: string;
  branch_status: string;
  base_metric: number | null;
  branch_metric: number | null;
  delta_metric: number | null;
  metric_unit: string;
  reason: string;
};

export type EventSummary = {
  id: number;
  tick: number;
  phase: string;
  kind: string;
  subject_type: string | null;
  subject_id: number | null;
  details: Record<string, unknown>;
};

export type BranchDiffData = {
  base: { run_id: string; label: string; tick: number; seed: number };
  branch: {
    run_id: string;
    label: string;
    tick: number;
    seed: number;
    interventions: Array<Record<string, any>>;
  };
  fork_tick: number;
  compare_tick: number;
  overlap_end_tick: number;
  branch_ahead_ticks?: number;
  comparison_mode: "aligned_tick" | "same_boundary_only";
  macro: {
    summary_cards: MacroCard[];
    series: Array<{
      tick: number;
      aligned?: boolean;
      base: Record<string, number | null>;
      branch: Record<string, number | null>;
      delta: Record<string, number | null>;
    }>;
  };
  entity_fates: {
    counts: { improved: number; distressed: number; unchanged: number };
    total: number;
    items: EntityFateRow[];
    truncated: boolean;
  };
  overlay_map: Record<string, "improved" | "distressed" | "unchanged">;
  first_divergence: {
    diverged: boolean;
    tick: number | null;
    base_event: EventSummary | null;
    branch_event: EventSummary | null;
    causal_source_run_id?: string | null;
    active_evidence_event_id?: number | null;
    causal_path: string | null;
    causal_trace: {
      root: StableReference | null;
      nodes: CausalNode[];
      edges: CausalEdge[];
      semantic_rows: Array<Record<string, any>>;
      truncated: boolean;
    } | null;
    downstream_events: EventSummary[];
    event_counts: {
      base_events_since_fork: number;
      branch_events_since_fork: number;
    };
  };
};
