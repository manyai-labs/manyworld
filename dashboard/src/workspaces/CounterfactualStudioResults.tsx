import {
  emergenceVerdictLabel,
  emergenceVerdictTone,
  formatConfidenceInterval,
  formatStudioNumber,
  pairedEffectTone,
} from "./counterfactualStudioModel.js";
import type { VerificationReport } from "./counterfactualStudioTypes";
import { MultiSeedFanChart } from "./MultiSeedFanChart";

export function CounterfactualStudioResults({
  effectiveStudyId,
  isPending,
  isError,
  error,
  summary,
  manifest,
  emergence,
  r21,
  pairedMetrics,
  baselineArm,
  availableMetrics,
  activeMetric,
  onSelectMetric,
  verifying,
  verification,
  exportError,
  onVerify,
  onExportDownload,
}: {
  effectiveStudyId: string;
  isPending: boolean;
  isError: boolean;
  error: unknown;
  summary: any;
  manifest: any;
  emergence: any;
  r21: any;
  pairedMetrics: Record<string, any>;
  baselineArm: string;
  availableMetrics: string[];
  activeMetric: string;
  onSelectMetric: (metric: string) => void;
  verifying: boolean;
  verification: VerificationReport | null;
  exportError: string | null;
  onVerify: () => void;
  onExportDownload: (artifact: string) => void;
}) {
  return (
    <div className="cf-studio__results">
      {!effectiveStudyId ? (
        <article className="cf-studio__card">
          <h3>Select or launch a Counterfactual Study</h3>
          <p className="cf-studio__notice">
            Results will display DuckDB/Parquet multi-seed fan charts, paired bootstrap
            treatment-effect tables, social coupling-gain (γ) diagnostics, R21 SCF/SUSB
            calibration provenance, and offline SHA-256 replay proof verification.
          </p>
        </article>
      ) : isPending ? (
        <article className="cf-studio__card">
          <p role="status" className="cf-studio__notice">
            Loading study bundle {effectiveStudyId}…
          </p>
        </article>
      ) : isError ? (
        <article className="cf-studio__card">
          <p role="alert" className="cf-studio__notice cf-studio__notice--error">
            {error instanceof Error ? error.message : "Could not load study bundle."}
          </p>
        </article>
      ) : (
        summary &&
        manifest && (
          <>
            <article className="cf-studio__card" aria-label="Study Provenance and Proofs">
              <div className="cf-studio__card-head">
                <div>
                  <h3>{summary.study.title}</h3>
                  <span className="cf-studio__mono">
                    Study ID: {summary.study.study_id} · Commitment SHA{" "}
                    {String(manifest.design_commitment_sha256 || "").slice(0, 14)} · Bundle SHA{" "}
                    {String(manifest.bundle_sha256 || "").slice(0, 14)}
                  </span>
                </div>
                <div className="cf-studio__actions-row">
                  <button
                    type="button"
                    className="cf-studio__button"
                    disabled={verifying}
                    onClick={onVerify}
                  >
                    {verifying ? "Verifying Proofs…" : "Verify Bundle Proofs"}
                  </button>
                  <button
                    type="button"
                    className="cf-studio__button"
                    onClick={() => onExportDownload("report.md")}
                  >
                    Export MD
                  </button>
                  <button
                    type="button"
                    className="cf-studio__button"
                    onClick={() => onExportDownload("report.csv")}
                  >
                    Export CSV
                  </button>
                  <button
                    type="button"
                    className="cf-studio__button"
                    onClick={() => onExportDownload("study-manifest.json")}
                  >
                    Manifest JSON
                  </button>
                </div>
              </div>

              <dl className="cf-studio__stat-strip" aria-label="Study Verification Summary">
                <div className="cf-studio__stat">
                  <dt>Paired Seeds × Arms</dt>
                  <dd>
                    {manifest.counts.seeds} × {manifest.counts.arms}
                  </dd>
                </div>
                <div className="cf-studio__stat">
                  <dt>Offline Replay Exact</dt>
                  <dd>
                    {manifest.counts.replay_verified_cells}/{manifest.counts.total_cells}
                  </dd>
                </div>
                <div className="cf-studio__stat">
                  <dt>Ledger Reconciled</dt>
                  <dd>
                    {manifest.counts.reconciled_cells}/{manifest.counts.total_cells}
                  </dd>
                </div>
                <div className="cf-studio__stat">
                  <dt>External Spend</dt>
                  <dd>${Number(manifest.execution_boundary?.total_spend_usd || 0).toFixed(2)}</dd>
                </div>
              </dl>

              {verification && (
                <div
                  role="status"
                  className={`cf-studio__notice ${verification.ok ? "cf-studio__notice--ok" : "cf-studio__notice--error"}`}
                >
                  {verification.ok
                    ? `Verified OK — ${verification.parquet_tables_checked} Parquet tables matched raw SQLite rollups with zero drift; ${verification.replay_verified_cells}/${verification.total_cells} replay proofs exact.`
                    : `Verification failed: ${(verification.errors || []).join("; ")}`}
                </div>
              )}
              {exportError && (
                <div role="alert" className="cf-studio__notice cf-studio__notice--error">
                  {exportError}
                </div>
              )}
            </article>

            {/* Emergence & Coupling-Gain (γ) Diagnostics */}
            {emergence && (
              <article
                className="cf-studio__card"
                aria-label="Emergence and Coupling Gain Diagnostics"
              >
                <div className="cf-studio__card-head">
                  <h3>Emergence & Coupling-Gain (γ) Diagnostics</h3>
                  <span className="cf-studio__mono">
                    Null γ ≈ 0 (uncoupled) · Coupled cascades γ &gt; 0
                  </span>
                </div>
                <div className="cf-studio__gamma-grid">
                  {Object.entries(emergence.by_arm || {}).map(([arm, diag]: [string, any]) => {
                    const tone = emergenceVerdictTone(diag?.verdict);
                    return (
                      <div key={arm} className="cf-studio__gamma-card">
                        <div className="cf-studio__arm-top">
                          <strong>{arm}</strong>
                          <span className={`cf-studio__pill cf-studio__pill--${tone}`}>
                            {emergenceVerdictLabel(diag?.verdict)}
                          </span>
                        </div>
                        <div className="cf-studio__gamma-val">
                          γ = {formatStudioNumber(diag?.mean_gamma, { digits: 4, signed: true })}
                        </div>
                        <span className="cf-studio__mono">
                          95% CI: {formatConfidenceInterval(diag?.ci95_bootstrap, { digits: 4 })}
                        </span>
                        <span className="cf-studio__mono">
                          Bank withdrawal γ:{" "}
                          {formatStudioNumber(diag?.mean_bank_withdrawal_gamma, {
                            digits: 4,
                            signed: true,
                          })}{" "}
                          · Branching:{" "}
                          {formatStudioNumber(diag?.mean_cascade_branching_ratio, { digits: 2 })}
                        </span>
                      </div>
                    );
                  })}
                </div>

                {Object.entries(emergence.pairwise_vs_baseline || {}).map(
                  ([arm, comp]: [string, any]) => (
                    <div key={arm} className="cf-studio__notice">
                      <strong>
                        Paired Coupling Delta ({arm} vs {emergence.baseline_arm}):
                      </strong>{" "}
                      Δγ ={" "}
                      <code>
                        {formatStudioNumber(comp?.mean_gamma_delta, { digits: 4, signed: true })}
                      </code>{" "}
                      · 95% CI{" "}
                      <code>{formatConfidenceInterval(comp?.ci95_bootstrap, { digits: 4 })}</code>{" "}
                      · permutation p ={" "}
                      <code>{formatStudioNumber(comp?.permutation_p_value, { digits: 4 })}</code>{" "}
                      ({emergenceVerdictLabel(comp?.verdict)})
                    </div>
                  ),
                )}
              </article>
            )}

            {/* Multi-Seed DuckDB/Parquet Fan Chart */}
            <article className="cf-studio__card" aria-label="Multi-Seed Trajectory Fan Chart">
              <div className="cf-studio__card-head">
                <h3>Multi-Seed Trajectory Fan Chart (Parquet Rollup)</h3>
                <label style={{ display: "inline-flex", alignItems: "center", gap: "8px" }}>
                  <span className="cf-studio__mono">Metric</span>
                  <select
                    className="cf-studio__select"
                    style={{ width: "auto" }}
                    value={activeMetric}
                    onChange={(e) => onSelectMetric(e.target.value)}
                    aria-label="Fan chart metric"
                  >
                    {availableMetrics.map((m) => (
                      <option key={m} value={m}>
                        {m}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
              <MultiSeedFanChart
                metric={activeMetric}
                fanMap={summary.fan_series?.[activeMetric]}
              />
            </article>

            {/* Paired Bootstrap Treatment-Effect Table */}
            <article className="cf-studio__card" aria-label="Paired Treatment Effects">
              <div className="cf-studio__card-head">
                <h3>Paired Bootstrap Treatment Effects</h3>
                <span className="cf-studio__mono">Baseline arm: {baselineArm}</span>
              </div>
              <div
                className="cf-studio__table-wrap"
                tabIndex={0}
                role="region"
                aria-label="Paired bootstrap treatment effects table"
              >
                <table className="cf-studio__table">
                  <caption className="world-os-visually-hidden">Paired bootstrap treatment effects</caption>
                  <thead>
                    <tr>
                      <th scope="col">Metric</th>
                      <th scope="col">Arm</th>
                      <th scope="col">Mean</th>
                      <th scope="col">Paired Δ</th>
                      <th scope="col">95% Bootstrap CI</th>
                      <th scope="col">Std. Effect</th>
                      <th scope="col">Pairs</th>
                      <th scope="col">Status</th>
                    </tr>
                  </thead>
                  <tbody>
                    {Object.entries(pairedMetrics).flatMap(([metric, armMap]: [string, any]) =>
                      Object.entries(armMap || {}).map(([arm, stats]: [string, any]) => {
                        const eff = stats?.paired_effect;
                        const isBase = arm === baselineArm;
                        const tone = pairedEffectTone(eff);
                        return (
                          <tr key={`${metric}:${arm}`}>
                            <td>
                              <code>{metric}</code>
                            </td>
                            <td>{arm}</td>
                            <td>{formatStudioNumber(stats?.mean, { digits: 4 })}</td>
                            <td>
                              {isBase ? (
                                "baseline"
                              ) : (
                                <span
                                  className={
                                    tone === "pos"
                                      ? "cf-studio__pill cf-studio__pill--pos"
                                      : tone === "neg"
                                        ? "cf-studio__pill cf-studio__pill--neg"
                                        : "cf-studio__mono"
                                  }
                                >
                                  {formatStudioNumber(eff?.mean_difference, {
                                    digits: 4,
                                    signed: true,
                                  })}
                                </span>
                              )}
                            </td>
                            <td>
                              {isBase
                                ? "—"
                                : formatConfidenceInterval(eff?.ci95_bootstrap, { digits: 4 })}
                            </td>
                            <td>
                              {isBase
                                ? "—"
                                : formatStudioNumber(eff?.standardized_effect, {
                                    digits: 3,
                                    signed: true,
                                  })}
                            </td>
                            <td>{isBase ? stats?.n : eff?.n_pairs}</td>
                            <td>{isBase ? "baseline" : eff?.status || "—"}</td>
                          </tr>
                        );
                      }),
                    )}
                  </tbody>
                </table>
              </div>
            </article>

            {/* R21 Real-U.S. Calibration Provenance */}
            {r21?.enabled && (
              <article className="cf-studio__card" aria-label="R21 Real-US Calibration Provenance">
                <div className="cf-studio__card-head">
                  <h3>R21 Real-U.S. SCF / SUSB Calibration Provenance</h3>
                  <span className="cf-studio__pill cf-studio__pill--pos">
                    {r21.seeds_beating_synthetic}/{r21.seeds_calibrated} seeds beat synthetic
                  </span>
                </div>
                <dl className="cf-studio__stat-strip">
                  <div className="cf-studio__stat">
                    <dt>Real-U.S. Composite Dist.</dt>
                    <dd>{formatStudioNumber(r21.mean_real_us_composite, { digits: 4 })}</dd>
                  </div>
                  <div className="cf-studio__stat">
                    <dt>Synthetic Baseline Dist.</dt>
                    <dd>{formatStudioNumber(r21.mean_synthetic_composite, { digits: 4 })}</dd>
                  </div>
                  <div className="cf-studio__stat">
                    <dt>Calibration Gain</dt>
                    <dd>
                      {formatStudioNumber(r21.improvement_pct, { digits: 2, signed: true })}%
                    </dd>
                  </div>
                  <div className="cf-studio__stat">
                    <dt>Households / Firms</dt>
                    <dd>
                      {r21.households_per_seed ?? "—"} / {r21.firms_per_seed ?? "—"}
                    </dd>
                  </div>
                </dl>
              </article>
            )}
          </>
        )
      )}
    </div>
  );
}
