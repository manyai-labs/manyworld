import { useEffect, useRef, type RefObject } from "react";
import { Link } from "react-router";
import type { RunPreset } from "./livingCivTypes";

export function LivingCivModals({
  forkModalOpen,
  onCloseForkModal,
  forkModalRef,
  syncedTick,
  forkLabel,
  setForkLabel,
  forkNotice,
  effectiveRunId,
  forkPending,
  hasCsrfToken,
  servedRunMatches,
  onCreateFork,
  modelsModalOpen,
  onCloseModelsModal,
  modelsModalRef,
  presets,
  copiedPreset,
  setCopiedPreset,
  copyErrorPreset,
  setCopyErrorPreset,
}: {
  forkModalOpen: boolean;
  onCloseForkModal: () => void;
  forkModalRef: RefObject<HTMLElement | null>;
  syncedTick: number;
  forkLabel: string;
  setForkLabel: (v: string) => void;
  forkNotice: string | null;
  effectiveRunId: string;
  forkPending: boolean;
  hasCsrfToken: boolean;
  servedRunMatches: boolean;
  onCreateFork: () => void;
  modelsModalOpen: boolean;
  onCloseModelsModal: () => void;
  modelsModalRef: RefObject<HTMLElement | null>;
  presets: RunPreset[];
  copiedPreset: string | null;
  setCopiedPreset: (v: string | null | ((cur: string | null) => string | null)) => void;
  copyErrorPreset: string | null;
  setCopyErrorPreset: (v: string | null) => void;
}) {
  const copyTimerRef = useRef<number | null>(null);
  useEffect(() => () => {
    if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current);
  }, []);

  return (
    <>
      {/* Fork Timeline Modal (focus-trapped with useModalFocus!) */}
      {forkModalOpen && (
        <div
          className="lc-modal-backdrop"
          onMouseDown={(e) => {
            if (e.currentTarget === e.target) onCloseForkModal();
          }}
        >
          <div
            ref={forkModalRef as RefObject<HTMLDivElement>}
            className="lc-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="lc-fork-title"
          >
            <header className="lc-modal-head">
              <div>
                <p className="lc-kicker">Counterfactual Lab</p>
                <h2 id="lc-fork-title" className="lc-panel-title">
                  Fork Timeline at Day {syncedTick}
                </h2>
              </div>
              <button
                type="button"
                className="lc-chip-btn"
                onClick={onCloseForkModal}
                aria-label="Close fork modal"
              >
                ×
              </button>
            </header>
            <p className="lc-card-body">
              Clone this exact simulation state into a paired A/B counterfactual branch to compare alternate policies or models.
            </p>
            <input
              type="text"
              className="lc-input"
              placeholder="Branch label (e.g. Tax cut experiment)…"
              aria-label="Fork branch label"
              value={forkLabel}
              onChange={(e) => setForkLabel(e.target.value)}
            />
            {forkNotice && (
              <p className="lc-card-meta" role="status" style={{ color: "var(--ae-accent)" }}>
                {forkNotice}
              </p>
            )}
            <div style={{ display: "flex", gap: 8, justifyContent: "flex-end", flexWrap: "wrap" }}>
              <Link className="lc-btn" to={`/runs/${encodeURIComponent(effectiveRunId)}/multiverse`}>
                Open Multiverse Diff
              </Link>
              <button
                type="button"
                className="lc-btn lc-btn--primary"
                disabled={forkPending || !hasCsrfToken || !servedRunMatches}
                title={!servedRunMatches ? "Forking is only available for the currently served run." : undefined}
                onClick={() => {
                  if (servedRunMatches) onCreateFork();
                }}
              >
                {forkPending ? "Forking…" : "Create Paired Fork"}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Models & Presets Modal (focus-trapped with useModalFocus!) */}
      {modelsModalOpen && (
        <div
          className="lc-modal-backdrop"
          onMouseDown={(e) => {
            if (e.currentTarget === e.target) onCloseModelsModal();
          }}
        >
          <div
            ref={modelsModalRef as RefObject<HTMLDivElement>}
            className="lc-modal lc-modal--wide"
            role="dialog"
            aria-modal="true"
            aria-labelledby="lc-models-title"
          >
            <header className="lc-modal-head">
              <div>
                <p className="lc-kicker">Run Launcher Presets · Run {effectiveRunId}</p>
                <h2 id="lc-models-title" className="lc-panel-title">
                  Models &amp; Simulation Profiles
                </h2>
              </div>
              <button
                type="button"
                className="lc-chip-btn"
                onClick={onCloseModelsModal}
                aria-label="Close models modal"
              >
                ×
              </button>
            </header>
            <div className="lc-preset-list">
              {presets.map((preset) => (
                <div key={preset.id} className="lc-card">
                  <div className="lc-card-head">
                    <strong style={{ color: "var(--ae-text-hi)" }}>{preset.name}</strong>
                    <span className={`lc-pill ${preset.env_configured ? "lc-pill--pos" : "lc-pill--caution"}`}>
                      {preset.env_configured ? "Ready" : `Needs ${preset.required_env}`}
                    </span>
                  </div>
                  <p className="lc-card-body">{preset.summary}</p>
                  <div className="lc-card-meta" style={{ justifyContent: "space-between", alignItems: "center" }}>
                    <code className="lc-code-inline">{preset.models.join(" · ")}</code>
                    <button
                      type="button"
                      className="lc-chip-btn"
                      onClick={async () => {
                        setCopyErrorPreset(null);
                        try {
                          if (!navigator.clipboard?.writeText) {
                            throw new Error("Clipboard unavailable");
                          }
                          await navigator.clipboard.writeText(preset.cli_command);
                          setCopiedPreset(preset.id);
                          if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current);
                          copyTimerRef.current = window.setTimeout(() => {
                            copyTimerRef.current = null;
                            setCopiedPreset((cur) => (cur === preset.id ? null : cur));
                          }, 2000);
                        } catch {
                          setCopiedPreset(null);
                          setCopyErrorPreset(preset.id);
                        }
                      }}
                    >
                      {copiedPreset === preset.id
                        ? "Copied CLI!"
                        : copyErrorPreset === preset.id
                          ? "Copy failed"
                          : "Copy Run Command"}
                    </button>
                  </div>
                  {copyErrorPreset === preset.id && (
                    <p className="lc-card-meta" role="alert" style={{ marginTop: 4 }}>
                      Clipboard unavailable — copy manually:{" "}
                      <code className="lc-code-inline">{preset.cli_command}</code>
                    </p>
                  )}
                </div>
              ))}
            </div>
            <p className="world-os-visually-hidden" role="status" aria-live="polite">
              {copiedPreset ? `Copied run command for ${copiedPreset}.` : ""}
            </p>
          </div>
        </div>
      )}
    </>
  );
}
