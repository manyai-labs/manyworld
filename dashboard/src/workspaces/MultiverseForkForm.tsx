import { SHOCK_PRESETS } from "./multiverseDiffModel.js";
import type { BranchDiffData, BranchInfo } from "./multiverseDiffTypes";

export function MultiverseForkForm({
  hosted,
  forkTick,
  setForkTick,
  setForkTickTouched,
  activeBranch,
  availableTicks,
  presetKind,
  setPresetKind,
  rateBps,
  setRateBps,
  bankId,
  setBankId,
  rumorAgents,
  setRumorAgents,
  oilMultiplier,
  setOilMultiplier,
  firmId,
  setFirmId,
  advanceTicks,
  setAdvanceTicks,
  maxAdvanceTicks,
  label,
  setLabel,
  neutralRateBps,
  setNeutralRateBps,
  modelOverride,
  setModelOverride,
  createControl,
  setCreateControl,
  canDiff,
  overlayCompatible,
  diffData,
  overlayCounts,
  onOpen3dDeltaOverlay,
  hasCsrfToken,
  isSubmitting,
  error,
  onSubmit,
}: {
  hosted: boolean;
  forkTick: string;
  setForkTick: (v: string) => void;
  setForkTickTouched: (v: boolean) => void;
  activeBranch: BranchInfo | null | undefined;
  availableTicks: number[];
  presetKind: string;
  setPresetKind: (v: string) => void;
  rateBps: number;
  setRateBps: (v: number) => void;
  bankId: number;
  setBankId: (v: number) => void;
  rumorAgents: number;
  setRumorAgents: (v: number) => void;
  oilMultiplier: number;
  setOilMultiplier: (v: number) => void;
  firmId: number;
  setFirmId: (v: number) => void;
  advanceTicks: number;
  setAdvanceTicks: (v: number) => void;
  maxAdvanceTicks: number;
  label: string;
  setLabel: (v: string) => void;
  neutralRateBps: string;
  setNeutralRateBps: (v: string) => void;
  modelOverride: string;
  setModelOverride: (v: string) => void;
  createControl: boolean;
  setCreateControl: (v: boolean) => void;
  canDiff: boolean;
  overlayCompatible: boolean;
  diffData: BranchDiffData | null | undefined;
  overlayCounts: { improved: number; distressed: number; unchanged: number };
  onOpen3dDeltaOverlay: () => void;
  hasCsrfToken: boolean;
  isSubmitting: boolean;
  error: unknown;
  onSubmit: () => void;
}) {
  return (
    <article className="multiverse-card" aria-label="Fork timeline">
      <header className="multiverse-card__head">
        <div>
          <p className="world-os-kicker">Non-destructive counterfactual branch</p>
          <h3>Fork at Day {forkTick || activeBranch?.tick || 0}</h3>
          <p className="multiverse-card__sub">
            Creates an isolated child SQLite timeline without modifying the parent run, schedules
            a declared shock or policy override, and steps the branch forward for immediate diffing.
          </p>
        </div>
        {canDiff && (
          <button
            type="button"
            className="multiverse-btn multiverse-btn--overlay"
            disabled={!overlayCompatible}
            title={
              overlayCompatible
                ? "Overlay entity fates onto the 3D City viewport"
                : "3D City Delta Overlay requires comparing against the currently active city run."
            }
            onClick={onOpen3dDeltaOverlay}
          >
            Show 3D City Delta Overlay
            {diffData && (
              <span className="multiverse-mono">
                (+{overlayCounts.improved} / −{overlayCounts.distressed})
              </span>
            )}
          </button>
        )}
      </header>

      {hosted ? (
        <p className="multiverse-notice" role="status">
          Hosted sessions are read-only for multiverse mutations. You can still inspect existing
          lineage branches and diffs below.
        </p>
      ) : (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            onSubmit();
          }}
          aria-label="Create counterfactual fork"
        >
          <div className="multiverse-fork-grid">
            <label className="multiverse-field">
              <span>Fork at tick</span>
              <select
                aria-label="Fork at tick"
                value={forkTick}
                onChange={(e) => {
                  setForkTickTouched(true);
                  setForkTick(e.target.value);
                }}
              >
                {availableTicks.map((t) => (
                  <option key={t} value={String(t)}>
                    Day {t}
                    {activeBranch && t === activeBranch.tick ? " (current committed)" : " (checkpoint)"}
                  </option>
                ))}
              </select>
            </label>

            <label className="multiverse-field">
              <span>Intervention preset</span>
              <select
                aria-label="Intervention preset"
                value={presetKind}
                onChange={(e) => setPresetKind(e.target.value)}
              >
                {SHOCK_PRESETS.map((p) => (
                  <option key={p.key} value={p.key}>
                    {p.label}
                  </option>
                ))}
              </select>
            </label>

            {presetKind === "policy_rate" && (
              <label className="multiverse-field">
                <span>Policy rate (bps)</span>
                <input
                  type="number"
                  min={0}
                  max={5000}
                  step={25}
                  value={rateBps}
                  onChange={(e) => setRateBps(Number(e.target.value))}
                />
              </label>
            )}

            {presetKind === "rumor" && (
              <>
                <label className="multiverse-field">
                  <span>Target bank ID</span>
                  <input
                    type="number"
                    min={1}
                    value={bankId}
                    onChange={(e) => setBankId(Number(e.target.value))}
                  />
                </label>
                <label className="multiverse-field">
                  <span>Initial rumor reach (citizens)</span>
                  <input
                    type="number"
                    min={1}
                    max={200}
                    value={rumorAgents}
                    onChange={(e) => setRumorAgents(Number(e.target.value))}
                  />
                </label>
              </>
            )}

            {presetKind === "oil" && (
              <label className="multiverse-field">
                <span>Commodity multiplier</span>
                <input
                  type="number"
                  min={0.2}
                  max={10}
                  step={0.1}
                  value={oilMultiplier}
                  onChange={(e) => setOilMultiplier(Number(e.target.value))}
                />
              </label>
            )}

            {presetKind === "scandal" && (
              <label className="multiverse-field">
                <span>Target firm ID</span>
                <input
                  type="number"
                  min={1}
                  value={firmId}
                  onChange={(e) => setFirmId(Number(e.target.value))}
                />
              </label>
            )}

            <label className="multiverse-field">
              <span>Advance branch (days)</span>
              <input
                aria-label="Advance branch days"
                type="number"
                min={0}
                max={maxAdvanceTicks}
                value={advanceTicks}
                onChange={(e) => setAdvanceTicks(Number(e.target.value))}
              />
            </label>

            <label className="multiverse-field">
              <span>Branch label</span>
              <input
                aria-label="Branch label"
                type="text"
                maxLength={120}
                placeholder="e.g. Emergency +450bps hike"
                value={label}
                onChange={(e) => setLabel(e.target.value)}
              />
            </label>

            <label className="multiverse-field">
              <span>Neutral rate override (optional bps)</span>
              <input
                type="number"
                min={0}
                max={5000}
                placeholder="Keep parent"
                value={neutralRateBps}
                onChange={(e) => setNeutralRateBps(e.target.value)}
              />
            </label>

            <label className="multiverse-field">
              <span>Model route override (optional)</span>
              <input
                type="text"
                maxLength={120}
                placeholder="Keep parent"
                value={modelOverride}
                onChange={(e) => setModelOverride(e.target.value)}
              />
            </label>
          </div>

          <div className="multiverse-actions" style={{ marginTop: 14 }}>
            <button
              type="submit"
              className="multiverse-btn multiverse-btn--primary"
              disabled={isSubmitting || !hasCsrfToken}
            >
              {isSubmitting ? "Forking & stepping timeline…" : "Create & run fork"}
            </button>
            <label style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 12 }}>
              <input
                type="checkbox"
                checked={createControl}
                onChange={(e) => setCreateControl(e.target.checked)}
              />
              Also run matching no-shock baseline fork (recommended for live-tick forks)
            </label>
            <span className="multiverse-mono">
              Parent DB stays bit-for-bit unmodified · max {maxAdvanceTicks} advance ticks
            </span>
          </div>

          {error instanceof Error && (
            <p className="multiverse-error" role="alert" style={{ marginTop: 10 }}>
              {error.message}
            </p>
          )}
        </form>
      )}
    </article>
  );
}
