import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { useParams, useSearchParams } from "react-router";
import { workspaceApi } from "../app/api";
import { useHostedSession } from "../app/hostedContext";
import { useObserverViewState } from "../app/observerViewState";
import {
  validateStudioLaunchForm,
} from "./counterfactualStudioModel.js";
import {
  STUDIO_BASE,
  type StudioArm,
  type StudioCatalogEntry,
  type StudioJob,
  type StudioPreset,
  type VerificationReport,
} from "./counterfactualStudioTypes";
import { CounterfactualStudioResults } from "./CounterfactualStudioResults";
import "./counterfactual-studio.css";

export function CounterfactualStudioWorkspace() {
  const hosted = Boolean(useHostedSession());
  const { runId = "run" } = useParams();
  const [observer] = useObserverViewState();
  const [searchParams, setSearchParams] = useSearchParams();
  const queryClient = useQueryClient();

  const live = observer.tick === "live";
  const selectedStudyId = searchParams.get("studio_study") || "";
  const activeJobParam = searchParams.get("studio_job") || "";

  const [presetId, setPresetId] = useState("r21-fiscal-stimulus");
  const [studyIdInput, setStudyIdInput] = useState("");
  const [titleInput, setTitleInput] = useState("");
  const [seedsInput, setSeedsInput] = useState(6);
  const [ticksInput, setTicksInput] = useState(8);
  const [workersInput, setWorkersInput] = useState(2);
  const [popInput, setPopInput] = useState(20);
  const [armsDraft, setArmsDraft] = useState<StudioArm[]>([]);
  const [selectedMetric, setSelectedMetric] = useState("");
  const [launchError, setLaunchError] = useState<string | null>(null);
  const [launching, setLaunching] = useState(false);
  const [verifying, setVerifying] = useState(false);
  const [verification, setVerification] = useState<VerificationReport | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);

  const scopeQs = useMemo(() => {
    const q = new URLSearchParams({ run_id: runId, tick: "live" });
    if (observer.fork) q.set("fork_id", observer.fork);
    return q.toString();
  }, [runId, observer.fork]);

  const sessionQuery = useQuery({
    queryKey: ["world-os", runId, "studio-operator-session"],
    queryFn: ({ signal }) => workspaceApi<{ csrf_token: string }>("/api/v2/operator/session", { signal }),
    enabled: live && !hosted,
    retry: false,
    refetchOnWindowFocus: false,
  });
  const csrfToken = sessionQuery.data?.csrf_token || "";

  const studioHeaders = useMemo(
    () => ({ "X-CSRF-Token": csrfToken, "Content-Type": "application/json" }),
    [csrfToken],
  );

  const presetsQuery = useQuery({
    queryKey: ["counterfactual-studio", "presets", runId, observer.fork],
    queryFn: ({ signal }) =>
      workspaceApi<{
        presets: StudioPreset[];
        default_metrics: string[];
        limits: {
          min_seeds: number;
          max_seeds: number;
          min_ticks: number;
          max_ticks: number;
          max_arms: number;
          max_workers: number;
          paid_providers_allowed: boolean;
        };
      }>(`${STUDIO_BASE}/presets?${scopeQs}`, { headers: studioHeaders, signal }),
    enabled: live && !hosted && Boolean(csrfToken),
    retry: false,
  });

  const catalogQuery = useQuery({
    queryKey: ["counterfactual-studio", "studies", runId, observer.fork],
    queryFn: ({ signal }) =>
      workspaceApi<{
        studies: StudioCatalogEntry[];
        active_job: StudioJob | null;
      }>(`${STUDIO_BASE}/studies?${scopeQs}`, { headers: studioHeaders, signal }),
    enabled: live && !hosted && Boolean(csrfToken),
    retry: false,
  });

  const trackedJobId = activeJobParam || catalogQuery.data?.active_job?.job_id || "";
  const jobQuery = useQuery({
    queryKey: ["counterfactual-studio", "job", runId, trackedJobId],
    queryFn: ({ signal }) =>
      workspaceApi<{ job: StudioJob }>(
        `${STUDIO_BASE}/jobs/${encodeURIComponent(trackedJobId)}?${scopeQs}`,
        { headers: studioHeaders, signal },
      ),
    enabled: live && !hosted && Boolean(csrfToken && trackedJobId),
    retry: false,
    refetchInterval: (q) => (q.state.data?.job?.status === "running" ? 1200 : false),
  });

  const activeJob = jobQuery.data?.job || catalogQuery.data?.active_job || null;

  useEffect(() => {
    if (activeJob?.status === "completed") {
      void queryClient.invalidateQueries({ queryKey: ["counterfactual-studio", "studies"] });
      if (activeJob.study_id && selectedStudyId !== activeJob.study_id) {
        setSearchParams((prev) => {
          const next = new URLSearchParams(prev);
          next.set("studio_study", activeJob.study_id);
          next.delete("studio_job");
          return next;
        });
      }
    }
  }, [activeJob?.status, activeJob?.study_id, queryClient, selectedStudyId, setSearchParams]);

  // Hydrate form when preset list arrives or user switches preset.
  const presets = presetsQuery.data?.presets || [];
  const activePreset = presets.find((p) => p.preset_id === presetId) || presets[0];

  useEffect(() => {
    if (!activePreset) return;
    setPresetId(activePreset.preset_id);
    setTitleInput(activePreset.title);
    setSeedsInput(Math.min(activePreset.default_seeds || 6, 20));
    setTicksInput(Math.min(activePreset.default_ticks || 8, 30));
    setPopInput(Number(activePreset.common_overrides?.population?.size || 20));
    setArmsDraft(activePreset.arms.map((a) => ({ ...a })));
  }, [activePreset?.preset_id]);

  const studies = catalogQuery.data?.studies || [];
  const effectiveStudyId = selectedStudyId || studies[0]?.study_id || "";

  const detailQuery = useQuery({
    queryKey: ["counterfactual-studio", "detail", runId, effectiveStudyId],
    queryFn: ({ signal }) =>
      workspaceApi<{
        manifest: any;
        summary: any;
        replay_proofs: any;
      }>(`${STUDIO_BASE}/studies/${encodeURIComponent(effectiveStudyId)}?${scopeQs}`, {
        headers: studioHeaders,
        signal,
      }),
    enabled: live && !hosted && Boolean(csrfToken && effectiveStudyId),
    retry: false,
  });

  useEffect(() => {
    setVerification(null);
    setExportError(null);
  }, [effectiveStudyId]);

  const summary = detailQuery.data?.summary;
  const manifest = detailQuery.data?.manifest;
  const availableMetrics: string[] = summary?.study?.metrics || [];
  const activeMetric = availableMetrics.includes(selectedMetric)
    ? selectedMetric
    : availableMetrics[0] || "";

  const formCheck = validateStudioLaunchForm(
    {
      presetId,
      studyId: studyIdInput,
      seeds: seedsInput,
      ticks: ticksInput,
      maxWorkers: workersInput,
      populationSize: popInput,
      arms: armsDraft,
    },
    presetsQuery.data?.limits || null,
  );

  const handleSelectStudy = (sid: string) => {
    setSearchParams((prev) => {
      const next = new URLSearchParams(prev);
      next.set("studio_study", sid);
      return next;
    });
  };

  const handleLaunch = async () => {
    setLaunchError(null);
    if (!formCheck.valid || !csrfToken) return;
    setLaunching(true);
    try {
      const resp = await workspaceApi<{ job: StudioJob }>(`${STUDIO_BASE}/run?${scopeQs}`, {
        method: "POST",
        headers: studioHeaders,
        body: JSON.stringify({
          preset_id: presetId,
          study_id: studyIdInput.trim() || null,
          title: titleInput.trim() || null,
          seeds: Number(seedsInput),
          ticks: Number(ticksInput),
          max_workers: Number(workersInput),
          population_size: Number(popInput),
          arms: armsDraft,
          metrics: activePreset?.metrics || undefined,
        }),
      });
      setSearchParams((prev) => {
        const next = new URLSearchParams(prev);
        next.set("studio_job", resp.job.job_id);
        return next;
      });
      void queryClient.invalidateQueries({ queryKey: ["counterfactual-studio", "studies"] });
    } catch (err) {
      setLaunchError(err instanceof Error ? err.message : "Failed to launch Counterfactual Studio run.");
    } finally {
      setLaunching(false);
    }
  };

  const handleVerify = async () => {
    if (!effectiveStudyId || !csrfToken) return;
    setVerifying(true);
    setVerification(null);
    try {
      const resp = await workspaceApi<{ verification: VerificationReport }>(
        `${STUDIO_BASE}/studies/${encodeURIComponent(effectiveStudyId)}/verify?${scopeQs}`,
        { method: "POST", headers: studioHeaders },
      );
      setVerification(resp.verification);
    } catch (err) {
      setVerification({
        ok: false,
        errors: [err instanceof Error ? err.message : "Verification request failed."],
      });
    } finally {
      setVerifying(false);
    }
  };

  const handleExportDownload = async (artifact: string) => {
    if (!effectiveStudyId || !csrfToken) return;
    setExportError(null);
    try {
      const url = `${STUDIO_BASE}/studies/${encodeURIComponent(effectiveStudyId)}/export/${encodeURIComponent(artifact)}?${scopeQs}`;
      const res = await fetch(url, {
        credentials: "same-origin",
        headers: { "X-CSRF-Token": csrfToken },
      });
      if (!res.ok) throw new Error(`Export failed (${res.status})`);
      const blob = await res.blob();
      const objUrl = URL.createObjectURL(blob);
      try {
        const a = document.createElement("a");
        a.href = objUrl;
        a.download = `${effectiveStudyId}-${artifact}`;
        document.body.appendChild(a);
        a.click();
        a.remove();
      } finally {
        URL.revokeObjectURL(objUrl);
      }
    } catch (err) {
      setExportError(err instanceof Error ? err.message : "Failed to download artifact.");
    }
  };

  if (hosted) {
    return (
      <section className="cf-studio" aria-label="Parallel Counterfactual Studio">
        <header className="cf-studio__header">
          <div>
            <p className="world-os-kicker">Phase 3B · Counterfactual Studio</p>
            <h2 className="cf-studio__title">Parallel Counterfactual Studio</h2>
          </div>
        </header>
        <p className="cf-studio__notice">
          Counterfactual Studio executes local parallel multi-seed worlds and DuckDB/Parquet
          rollups. It is restricted to the local operator workstation and is disabled in hosted
          multi-tenant mode to enforce the zero-unauthorized-spend boundary.
        </p>
      </section>
    );
  }

  if (!live) {
    return (
      <section className="cf-studio" aria-label="Parallel Counterfactual Studio">
        <header className="cf-studio__header">
          <div>
            <p className="world-os-kicker">Phase 3B · Counterfactual Studio</p>
            <h2 className="cf-studio__title">Parallel Counterfactual Studio</h2>
          </div>
        </header>
        <p className="cf-studio__notice">
          Return to the <strong>live</strong> run boundary to design, launch, or cryptographically
          verify multi-seed Counterfactual Studio bundles.
        </p>
      </section>
    );
  }

  const pairedMetrics = summary?.paired_effects?.metrics || {};
  const baselineArm = summary?.paired_effects?.baseline_arm || "";
  const emergence = summary?.emergence;
  const r21 = summary?.r21_calibration;
  const progressPct =
    activeJob && activeJob.total_cells > 0
      ? Math.round((activeJob.completed_cells / activeJob.total_cells) * 100)
      : 0;

  return (
    <section
      id="counterfactual-studio"
      className="cf-studio"
      aria-label="Parallel Counterfactual Studio"
    >
      <header className="cf-studio__header">
        <div>
          <p className="world-os-kicker">
            Phase 3B · DuckDB / Parquet Monte Carlo & Coupling-Gain (γ) Diagnostics
          </p>
          <h2 className="cf-studio__title">Parallel Counterfactual Studio</h2>
          <p className="cf-studio__lead">
            Design and execute N-seed × M-arm paired counterfactual studies in parallel across
            isolated SQLite worlds, stream read-only to ZSTD Parquet, separate socially coupled
            cascades (γ &gt; 0) from independent priors (γ ≈ 0), and export offline-verifiable
            publication bundles.
          </p>
        </div>
        <div className="cf-studio__pills">
          <span className="cf-studio__pill cf-studio__pill--pos">$0 Paid LLM Spend Guard</span>
          <span className="cf-studio__pill">DuckDB + ZSTD Parquet</span>
          <span className="cf-studio__pill">Offline Replay Proofs</span>
        </div>
      </header>

      <div className="cf-studio__layout">
        {/* LEFT COLUMN: Experiment Designer + Saved Studies Rail */}
        <div style={{ display: "grid", gap: "16px" }}>
          <article className="cf-studio__card" aria-label="Experiment Designer">
            <div className="cf-studio__card-head">
              <h3>Experiment Designer</h3>
              <span className="cf-studio__mono">
                {formCheck.totalCells} isolated world{formCheck.totalCells === 1 ? "" : "s"}
              </span>
            </div>

            <label className="cf-studio__field">
              <span>Study Preset</span>
              <select
                className="cf-studio__select"
                value={presetId}
                onChange={(e) => setPresetId(e.target.value)}
                aria-label="Study Preset"
              >
                {presets.map((p) => (
                  <option key={p.preset_id} value={p.preset_id}>
                    {p.title}
                  </option>
                ))}
              </select>
            </label>

            {activePreset && <p className="cf-studio__mono">{activePreset.description}</p>}

            <div className="cf-studio__field-grid">
              <label className="cf-studio__field">
                <span>Paired Seeds (2–20)</span>
                <input
                  type="number"
                  className="cf-studio__input"
                  min={2}
                  max={20}
                  value={seedsInput}
                  onChange={(e) => setSeedsInput(Number(e.target.value))}
                />
              </label>
              <label className="cf-studio__field">
                <span>Horizon Ticks (3–30)</span>
                <input
                  type="number"
                  className="cf-studio__input"
                  min={3}
                  max={30}
                  value={ticksInput}
                  onChange={(e) => setTicksInput(Number(e.target.value))}
                />
              </label>
              <label className="cf-studio__field">
                <span>Parallel Workers (1–4)</span>
                <input
                  type="number"
                  className="cf-studio__input"
                  min={1}
                  max={4}
                  value={workersInput}
                  onChange={(e) => setWorkersInput(Number(e.target.value))}
                />
              </label>
              <label className="cf-studio__field">
                <span>Citizens / World (8–100)</span>
                <input
                  type="number"
                  className="cf-studio__input"
                  min={8}
                  max={100}
                  value={popInput}
                  onChange={(e) => setPopInput(Number(e.target.value))}
                />
              </label>
            </div>

            <label className="cf-studio__field">
              <span>Custom Study ID (optional)</span>
              <input
                type="text"
                className="cf-studio__input"
                placeholder="e.g. r21-fiscal-20seed"
                value={studyIdInput}
                onChange={(e) => setStudyIdInput(e.target.value)}
              />
            </label>

            <div className="cf-studio__arm-list" aria-label="Configured Arms">
              {armsDraft.map((arm, idx) => (
                <div key={`${arm.name}-${idx}`} className="cf-studio__arm-row">
                  <div className="cf-studio__arm-top">
                    <strong>{arm.label || arm.name}</strong>
                    <span
                      className={`cf-studio__pill ${arm.is_baseline ? "cf-studio__pill--pos" : ""}`}
                    >
                      {arm.is_baseline ? "Baseline" : "Treatment"}
                    </span>
                  </div>
                  <span className="cf-studio__mono">
                    key: {arm.name} · {arm.shocks.length} shock{arm.shocks.length === 1 ? "" : "s"}
                  </span>
                  {arm.description && <span className="cf-studio__mono">{arm.description}</span>}
                </div>
              ))}
            </div>

            {!formCheck.valid && (
              <div role="alert" className="cf-studio__notice cf-studio__notice--error">
                {formCheck.errors.join(" ")}
              </div>
            )}
            {launchError && (
              <div role="alert" className="cf-studio__notice cf-studio__notice--error">
                {launchError}
              </div>
            )}

            {activeJob && activeJob.status === "running" && (
              <div className="cf-studio__notice" role="status">
                <strong>Running {activeJob.study_id}…</strong> {activeJob.completed_cells}/
                {activeJob.total_cells} worlds ({progressPct}%)
                <div className="cf-studio__progress" style={{ marginTop: "6px" }}>
                  <div
                    className="cf-studio__progress-bar"
                    style={{ width: `${Math.max(4, progressPct)}%` }}
                  />
                </div>
              </div>
            )}
            {activeJob && activeJob.status === "failed" && (
              <div role="alert" className="cf-studio__notice cf-studio__notice--error">
                Job {activeJob.study_id} failed: {activeJob.error}
              </div>
            )}

            <button
              type="button"
              className="cf-studio__button cf-studio__button--primary"
              disabled={!formCheck.valid || launching || activeJob?.status === "running" || !csrfToken}
              onClick={() => void handleLaunch()}
            >
              {launching || activeJob?.status === "running"
                ? "Running Parallel Worlds…"
                : `Launch Study (${formCheck.totalCells} Worlds)`}
            </button>
          </article>

          <article className="cf-studio__card" aria-label="Saved Studio Bundles">
            <div className="cf-studio__card-head">
              <h3>Saved Study Bundles</h3>
              <span className="cf-studio__mono">{studies.length} saved</span>
            </div>
            {studies.length === 0 ? (
              <p className="cf-studio__notice">
                No Counterfactual Studio bundles saved yet. Launch a preset above to generate a
                verified DuckDB/Parquet study bundle.
              </p>
            ) : (
              <div className="cf-studio__study-list">
                {studies.map((item) => (
                  <button
                    key={item.study_id}
                    type="button"
                    className="cf-studio__study-item"
                    aria-current={item.study_id === effectiveStudyId ? "true" : undefined}
                    onClick={() => handleSelectStudy(item.study_id)}
                  >
                    <strong>{item.title}</strong>
                    <span className="cf-studio__mono">
                      {item.study_id} · {item.counts?.seeds || 0} seeds × {item.counts?.arms || 0}{" "}
                      arms
                    </span>
                    <span className="cf-studio__mono">
                      Replay {item.counts?.replay_verified_cells || 0}/
                      {item.counts?.total_cells || 0}
                      {item.r21_calibration?.enabled ? " · R21 Real-US" : ""}
                    </span>
                  </button>
                ))}
              </div>
            )}
          </article>
        </div>

        {/* RIGHT COLUMN: Study Evidence, Fan Chart, Paired Effects, Emergence γ, Proofs */}
        <CounterfactualStudioResults
          effectiveStudyId={effectiveStudyId}
          isPending={detailQuery.isPending}
          isError={detailQuery.isError}
          error={detailQuery.error}
          summary={summary}
          manifest={manifest}
          emergence={emergence}
          r21={r21}
          pairedMetrics={pairedMetrics}
          baselineArm={baselineArm}
          availableMetrics={availableMetrics}
          activeMetric={activeMetric}
          onSelectMetric={setSelectedMetric}
          verifying={verifying}
          verification={verification}
          exportError={exportError}
          onVerify={() => void handleVerify()}
          onExportDownload={(artifact) => void handleExportDownload(artifact)}
        />
      </div>
    </section>
  );
}
