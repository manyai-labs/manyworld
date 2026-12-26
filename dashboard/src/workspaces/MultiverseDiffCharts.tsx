import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { CausalGraph } from "../visualizations/CausalGraph";
import { formatMetricDelta, formatMetricValue } from "./multiverseDiffModel.js";
import type { BranchDiffData, BranchInfo, MacroCard } from "./multiverseDiffTypes";
import { WorkspaceTable } from "./workspaceShared";

export function MultiverseBranchSelector({
  familyCount,
  branches,
  baseRunId,
  branchRunId,
  tickDraft,
  setTickDraft,
  onUpdateDiffSelection,
}: {
  familyCount: number;
  branches: BranchInfo[];
  baseRunId: string;
  branchRunId: string;
  tickDraft: string;
  setTickDraft: (v: string) => void;
  onUpdateDiffSelection: (patch: { base?: string; branch?: string; tick?: string }) => void;
}) {
  return (
    <article className="multiverse-card" aria-label="Branch lineage">
      <header className="multiverse-card__head">
        <div>
          <p className="world-os-kicker">
            Run lineage family · {familyCount} timeline{familyCount === 1 ? "" : "s"}
          </p>
          <h3>Compare timelines</h3>
        </div>
      </header>

      <div className="multiverse-branch-tree" role="list">
        {branches.map((branch) => {
          const selected = branch.run_id === baseRunId || branch.run_id === branchRunId;
          return (
            <div
              key={branch.run_id}
              role="listitem"
              className={`multiverse-branch-chip ${selected ? "multiverse-branch-chip--selected" : ""}`}
            >
              <div className="multiverse-branch-chip__top">
                <strong>{branch.label}</strong>
                <span className="multiverse-mono">Day {branch.tick}</span>
              </div>
              <span className="multiverse-mono">{branch.run_id}</span>
              <span>
                {branch.is_root
                  ? `Root · Seed ${branch.seed}`
                  : `Forked from ${branch.parent_run_id} @ Day ${branch.fork_tick}`}
              </span>
              {branch.interventions.length > 0 && (
                <span className="multiverse-mono">
                  Shocks: {branch.interventions.map((i) => i.label || i.kind).join(", ")}
                </span>
              )}
            </div>
          );
        })}
      </div>

      <div className="multiverse-selectors">
        <label className="multiverse-field">
          <span>Base timeline</span>
          <select
            aria-label="Base timeline"
            value={baseRunId}
            onChange={(e) => onUpdateDiffSelection({ base: e.target.value })}
          >
            {branches.map((b) => (
              <option key={b.run_id} value={b.run_id}>
                {b.label} (Day {b.tick})
              </option>
            ))}
          </select>
        </label>

        <label className="multiverse-field">
          <span>Counterfactual branch</span>
          <select
            aria-label="Counterfactual branch"
            value={branchRunId}
            onChange={(e) => onUpdateDiffSelection({ branch: e.target.value })}
          >
            {branches.map((b) => (
              <option key={b.run_id} value={b.run_id}>
                {b.label} (Day {b.tick})
              </option>
            ))}
          </select>
        </label>

        <form
          className="multiverse-field"
          onSubmit={(e) => {
            e.preventDefault();
            onUpdateDiffSelection({ tick: tickDraft.trim() || "live" });
          }}
        >
          <span>Compare at tick</span>
          <div style={{ display: "flex", gap: 6 }}>
            <input
              aria-label="Compare at tick"
              type="text"
              value={tickDraft}
              onChange={(e) => setTickDraft(e.target.value)}
              placeholder="live"
              style={{ flex: 1 }}
            />
            <button type="submit" className="multiverse-btn">
              Apply
            </button>
          </div>
        </form>
      </div>
    </article>
  );
}

export function MultiverseDiffCharts({
  diffData,
  macroCards,
  selectedMetric,
  onSelectMetric,
  activeCard,
  chartSeries,
  overlayCompatible,
  onOpen3dDeltaOverlay,
  selectedCausalNode,
  onSelectCausalNode,
}: {
  diffData: BranchDiffData;
  macroCards: MacroCard[];
  selectedMetric: string;
  onSelectMetric: (metric: string) => void;
  activeCard: MacroCard | null | undefined;
  chartSeries: Array<{ id?: string | number; tick: number; base: number | null; branch: number | null; delta: number | null }>;
  overlayCompatible: boolean;
  onOpen3dDeltaOverlay: () => void;
  selectedCausalNode: string | null;
  onSelectCausalNode: (nodeKey: string) => void;
}) {
  return (
    <>
      <article className="multiverse-card" aria-label="Split-timeline macro diff">
        <header className="multiverse-card__head">
          <div>
            <p className="world-os-kicker">
              Fork @ Day {diffData.fork_tick} · Comparing Day {diffData.compare_tick} ·{" "}
              {diffData.comparison_mode === "aligned_tick"
                ? "Aligned tick comparison"
                : `Aligned through Day ${diffData.overlap_end_tick}; branch ran +${diffData.branch_ahead_ticks ?? 0} days ahead`}
            </p>
            <h3>Split-timeline macro diff</h3>
            {diffData.comparison_mode === "same_boundary_only" && (
              <p className="multiverse-card__sub">
                Base is paused at Day {diffData.base.tick} while the branch ran to Day {diffData.branch.tick}.
                Only aligned ticks (≤ Day {diffData.overlap_end_tick}) are diffed; enable “Also run matching
                no-shock baseline fork” above or advance the base run to compare post-fork days.
              </p>
            )}
          </div>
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
            Open 3D City Delta Overlay ↗
          </button>
        </header>

        <div className="multiverse-macro-grid">
          {macroCards.map((card) => (
            <button
              key={card.metric}
              type="button"
              className={`multiverse-kpi ${selectedMetric === card.metric ? "multiverse-kpi--active" : ""}`}
              aria-pressed={selectedMetric === card.metric}
              onClick={() => onSelectMetric(card.metric)}
            >
              <span className="multiverse-kpi__label">{card.label}</span>
              <span className={`multiverse-kpi__delta multiverse-kpi__delta--${card.direction}`}>
                {card.direction === "improved" ? "▲ " : card.direction === "distressed" ? "▼ " : ""}
                {formatMetricDelta(card.delta, card.unit)}
              </span>
              <span className="multiverse-kpi__pair">
                Base {formatMetricValue(card.base_value, card.unit)} → Fork{" "}
                {formatMetricValue(card.branch_value, card.unit)}
              </span>
            </button>
          ))}
        </div>

        {chartSeries.length > 0 && activeCard && (
          <>
            <div className="multiverse-chart-wrap" role="img" aria-label={`${activeCard.label} timeline comparison chart`}>
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={chartSeries} margin={{ top: 8, right: 20, bottom: 4, left: 6 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="rgba(128,144,160,0.22)" />
                  <XAxis dataKey="tick" tickFormatter={(t) => `D${t}`} fontSize={11} />
                  <YAxis fontSize={11} width={64} />
                  <Tooltip
                    labelFormatter={(t) => `Day ${t}`}
                    formatter={(val: unknown) => formatMetricValue(val, activeCard.unit)}
                  />
                  <Legend />
                  <ReferenceLine
                    x={diffData.fork_tick}
                    stroke="#48AEB0"
                    strokeDasharray="4 4"
                    label={{ value: `Fork D${diffData.fork_tick}`, position: "top", fill: "#48AEB0", fontSize: 11 }}
                  />
                  <Line
                    type="monotone"
                    dataKey="base"
                    name={diffData.base.label}
                    stroke="#2457D6"
                    strokeWidth={2}
                    dot={{ r: 2.5 }}
                    isAnimationActive={false}
                  />
                  <Line
                    type="monotone"
                    dataKey="branch"
                    name={diffData.branch.label}
                    stroke="#E44732"
                    strokeWidth={2}
                    strokeDasharray="5 3"
                    dot={{ r: 2.5 }}
                    isAnimationActive={false}
                  />
                </LineChart>
              </ResponsiveContainer>
            </div>
            <details className="multiverse-notice">
              <summary>
                Accessible chart data table ({activeCard.label}, {chartSeries.length} ticks)
              </summary>
              <WorkspaceTable
                caption={`${activeCard.label} series`}
                rows={chartSeries}
                rowKey={(row) => row.tick}
                columns={[
                  { key: "tick", label: "Day", render: (row) => `Day ${row.tick}` },
                  { key: "base", label: diffData.base.label, render: (row) => formatMetricValue(row.base, activeCard.unit) },
                  { key: "branch", label: diffData.branch.label, render: (row) => formatMetricValue(row.branch, activeCard.unit) },
                  { key: "delta", label: "Delta", render: (row) => formatMetricDelta(row.delta, activeCard.unit) },
                ]}
              />
            </details>
          </>
        )}
      </article>

      {/* 4. First-Divergence Causal Trace */}
      <article className="multiverse-card" aria-label="First-divergence causal trace">
        <header className="multiverse-card__head">
          <div>
            <p className="world-os-kicker">Policy-filtered provenance boundary</p>
            <h3>
              First-Divergence Causal Trace
              {diffData.first_divergence.diverged && diffData.first_divergence.tick !== null
                ? ` — Day ${diffData.first_divergence.tick}`
                : " — Timelines identical so far"}
            </h3>
          </div>
        </header>

        {diffData.first_divergence.diverged ? (
          <>
            <div className="multiverse-divergence-grid">
              <div className="multiverse-divergence-box">
                <span className="multiverse-kpi__label">Base timeline event</span>
                {diffData.first_divergence.base_event ? (
                  <>
                    <strong>
                      {diffData.first_divergence.base_event.kind.replaceAll("_", " ")} · #
                      {diffData.first_divergence.base_event.id}
                    </strong>
                    <span className="multiverse-mono">
                      Day {diffData.first_divergence.base_event.tick} ·{" "}
                      {diffData.first_divergence.base_event.phase}
                    </span>
                  </>
                ) : (
                  <span>No corresponding base event at this point.</span>
                )}
              </div>

              <div className="multiverse-divergence-box">
                <span className="multiverse-kpi__label">Counterfactual branch event</span>
                {diffData.first_divergence.branch_event ? (
                  <>
                    <strong>
                      {diffData.first_divergence.branch_event.kind.replaceAll("_", " ")} · #
                      {diffData.first_divergence.branch_event.id}
                    </strong>
                    <span className="multiverse-mono">
                      Day {diffData.first_divergence.branch_event.tick} ·{" "}
                      {diffData.first_divergence.branch_event.phase}
                    </span>
                  </>
                ) : (
                  <span>No corresponding branch event at this point.</span>
                )}
              </div>
            </div>

            {diffData.first_divergence.causal_trace &&
              diffData.first_divergence.causal_trace.nodes.length > 0 && (
                <CausalGraph
                  nodes={diffData.first_divergence.causal_trace.nodes}
                  edges={diffData.first_divergence.causal_trace.edges}
                  selected={selectedCausalNode}
                  onSelect={(ref) => onSelectCausalNode(`${ref.kind}:${ref.id}`)}
                />
              )}

            {diffData.first_divergence.downstream_events.length > 0 && (
              <WorkspaceTable
                caption="Policy-filtered downstream events from divergence"
                rows={diffData.first_divergence.downstream_events}
                empty="No policy-authorized downstream events recorded."
                columns={[
                  { key: "tick", label: "Day", render: (row) => `Day ${row.tick}` },
                  { key: "phase", label: "Phase", render: (row) => row.phase },
                  { key: "kind", label: "Event", render: (row) => row.kind.replaceAll("_", " ") },
                  {
                    key: "subject",
                    label: "Subject",
                    render: (row) =>
                      row.subject_type ? `${row.subject_type} #${row.subject_id ?? "—"}` : "World",
                  },
                ]}
              />
            )}
          </>
        ) : (
          <p className="multiverse-notice">
            No canonical events have diverged between the base and branch timelines through Day{" "}
            {diffData.compare_tick}. Advance the branch past its scheduled shock tick to observe divergence.
          </p>
        )}
      </article>
    </>
  );
}
