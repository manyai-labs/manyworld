export const STUDIO_BASE = "/api/v2/operator/research/studio";
export const ARM_PALETTE = ["#2f7cf6", "#e06c2b", "#1ca57c", "#9b5de5"];

export type StudioArm = {
  name: string;
  label: string;
  description: string;
  config_overrides: Record<string, unknown>;
  shocks: Array<Record<string, unknown>>;
  treatment_variables: Record<string, unknown>;
  is_baseline: boolean;
};

export type StudioPreset = {
  preset_id: string;
  title: string;
  description: string;
  base_config_path: string;
  default_seeds: number;
  default_ticks: number;
  common_overrides?: { population?: { size?: number } };
  metrics: string[];
  arms: StudioArm[];
};

export type StudioJob = {
  job_id: string;
  study_id: string;
  title: string;
  status: "running" | "completed" | "failed";
  completed_cells: number;
  total_cells: number;
  error: string | null;
};

export type StudioCatalogEntry = {
  study_id: string;
  title: string;
  description: string;
  created_at: string;
  design_commitment_sha256: string;
  bundle_sha256: string;
  counts?: {
    seeds?: number;
    arms?: number;
    total_cells?: number;
    replay_verified_cells?: number;
    reconciled_cells?: number;
  };
  r21_calibration?: { enabled?: boolean; seeds_calibrated?: number };
};

export type VerificationReport = {
  ok: boolean;
  study_id?: string;
  design_commitment_sha256?: string;
  bundle_sha256?: string;
  parquet_tables_checked?: number;
  total_cells?: number;
  replay_verified_cells?: number;
  reconciled_cells?: number;
  sqlite_rollups_checked?: boolean;
  errors?: string[];
};
