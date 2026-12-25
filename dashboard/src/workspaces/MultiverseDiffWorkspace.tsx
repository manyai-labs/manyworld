import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";
import { projectionApi, workspaceApi } from "../app/api";
import { useHostedSession } from "../app/hostedContext";
import { useObserverViewState } from "../app/observerViewState";
import { useWorkspaceOutletContext } from "../components/FreshnessBadge";
import {
  buildForkRequestPayload,
  buildTimelineChartSeries,
  filterEntityFates,
  formatMetricDelta,
  normalizeBranchFamily,
  normalizeDeltaOverlay,
} from "./multiverseDiffModel.js";
import type {
  BranchDiffData,
  BranchFamilyData,
  BranchInfo,
  EntityFateRow,
} from "./multiverseDiffTypes";
import { MultiverseForkForm } from "./MultiverseForkForm";
import { MultiverseBranchSelector, MultiverseDiffCharts } from "./MultiverseDiffCharts";
import { WorkspaceHeader, WorkspaceState, WorkspaceTable } from "./workspaceShared";
import "./multiverse-diff.css";

export function MultiverseDiffWorkspace() {
  const hosted = Boolean(useHostedSession());
  const { isLivingCiv } = useWorkspaceOutletContext();
  const { runId = "run" } = useParams();
  const [observerState] = useObserverViewState();
  const [searchParams, setSearchParams] = useSearchParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const familyQuery = useQuery({
    queryKey: ["world-os", runId, observerState.fork, "multiverse-branches"],
    queryFn: ({ signal }) => {
      const q = new URLSearchParams();
      if (observerState.fork) q.set("fork_id", observerState.fork);
      return projectionApi<BranchFamilyData>(`/api/v2/branches?${q}`, signal);
    },
    retry: false,
    refetchOnWindowFocus: false,
  });

  const family = useMemo(
    () => normalizeBranchFamily(familyQuery.data?.data),
    [familyQuery.data?.data],
  );
  const branches = family.branches as BranchInfo[];
  const activeBranch =
    (observerState.fork ? branches.find(b => b.run_id === observerState.fork) : undefined)
    || branches.find(b => b.run_id === family.activeRunId)
    || branches[0];

  const baseRunId = searchParams.get("diffBase") || family.defaultBase;
  const branchRunId = searchParams.get("diffBranch") || family.defaultBranch;
  const compareTickParam = searchParams.get("diffTick") || "live";
  const canDiff = Boolean(baseRunId && branchRunId && baseRunId !== branchRunId);

  const [selectedMetric, setSelectedMetric] = useState<string>("policy_rate");
  const [entityTypeFilter, setEntityTypeFilter] = useState<string>("all");
  const [fateFilter, setFateFilter] = useState<string>("changed");
  const [selectedCausalNode, setSelectedCausalNode] = useState<string | null>(null);
  const [tickDraft, setTickDraft] = useState<string>(compareTickParam);

  useEffect(() => {
    setTickDraft(compareTickParam);
  }, [compareTickParam]);

  // Local operator CSRF token for creating counterfactual forks.
  const operatorSession = useQuery({
    queryKey: ["world-os", runId, "multiverse-operator-session"],
    queryFn: ({ signal }) =>
      workspaceApi<{ csrf_token: string }>("/api/v2/operator/session", { signal }),
    enabled: !hosted,
    retry: false,
    refetchOnWindowFocus: false,
  });

  // Fork form state.
  const [forkTick, setForkTick] = useState<string>("");
  const [forkTickTouched, setForkTickTouched] = useState<boolean>(false);
  const [label, setLabel] = useState<string>("");
  const [presetKind, setPresetKind] = useState<string>("policy_rate");
  const [advanceTicks, setAdvanceTicks] = useState<number>(5);
  const [rateBps, setRateBps] = useState<number>(950);
  const [bankId, setBankId] = useState<number>(1);
  const [rumorAgents, setRumorAgents] = useState<number>(12);
  const [oilMultiplier, setOilMultiplier] = useState<number>(1.8);
  const [firmId, setFirmId] = useState<number>(1);
  const [neutralRateBps, setNeutralRateBps] = useState<string>("");
  const [modelOverride, setModelOverride] = useState<string>("");
  const [createControl, setCreateControl] = useState<boolean>(false);

  const availableTicks = useMemo(() => {
    const set = new Set<number>();
    if (activeBranch) {
      set.add(activeBranch.tick);
      for (const cp of activeBranch.available_checkpoints || []) set.add(cp);
    }
    return [...set].sort((a, b) => b - a);
  }, [activeBranch]);

  useEffect(() => {
    if (!activeBranch) return;
    if (!forkTickTouched || !availableTicks.includes(Number(forkTick))) {
      setForkTick(String(activeBranch.tick));
    }
  }, [activeBranch, availableTicks, forkTick, forkTickTouched]);

  const diffQuery = useQuery({
    queryKey: ["world-os", runId, observerState.fork, "multiverse-diff", baseRunId, branchRunId, compareTickParam],
    queryFn: ({ signal }) => {
      const q = new URLSearchParams({
        base_run_id: baseRunId,
        branch_run_id: branchRunId,
        tick: compareTickParam,
      });
      if (observerState.fork) q.set("fork_id", observerState.fork);
      return projectionApi<BranchDiffData>(`/api/v2/branches/diff?${q}`, signal);
    },
    enabled: canDiff,
    retry: false,
    refetchOnWindowFocus: false,
  });

  const diffData = diffQuery.data?.data;
  const macroCards = diffData?.macro?.summary_cards || [];

  useEffect(() => {
    if (macroCards.length && !macroCards.some(c => c.metric === selectedMetric)) {
      const firstChanged = macroCards.find(c => c.delta !== null && Math.abs(c.delta) > 1e-6);
      setSelectedMetric((firstChanged || macroCards[0]).metric);
    }
  }, [macroCards, selectedMetric]);

  const chartSeries = useMemo(
    () => buildTimelineChartSeries(diffData, selectedMetric) as Array<{
      id?: number;
      tick: number;
      base: number | null;
      branch: number | null;
      delta: number | null;
    }>,
    [diffData, selectedMetric],
  );
  const activeCard = macroCards.find(c => c.metric === selectedMetric) || macroCards[0];
  const filteredFates = useMemo(
    () => filterEntityFates(diffData?.entity_fates?.items, { entityType: entityTypeFilter, fate: fateFilter }),
    [diffData?.entity_fates?.items, entityTypeFilter, fateFilter],
  );
  const overlaySummary = useMemo(() => normalizeDeltaOverlay(diffData), [diffData]);

  const forkMutation = useMutation({
    mutationFn: async () => {
      const token = operatorSession.data?.csrf_token;
      if (!token) throw new Error("Local operator session is unavailable.");
      const payload = buildForkRequestPayload(
        {
          forkTick,
          label,
          presetKind,
          advanceTicks,
          rateBps,
          bankId,
          rumorAgents,
          oilMultiplier,
          firmId,
          neutralRateBps,
          modelOverride,
          createControl,
          sourceRunId: activeBranch?.run_id || "",
        },
        activeBranch?.tick ?? 0,
      );
      return workspaceApi<{
        branch: BranchInfo;
        control_branch?: BranchInfo | null;
        family: BranchFamilyData;
      }>(
        "/api/v2/operator/branches/fork",
        {
          method: "POST",
          headers: { "X-CSRF-Token": token },
          body: JSON.stringify(payload),
        },
      );
    },
    onSuccess: result => {
      queryClient.invalidateQueries({ queryKey: ["world-os", runId, observerState.fork, "multiverse-branches"] });
      setSearchParams(current => {
        const next = new URLSearchParams(current);
        next.set(
          "diffBase",
          result.control_branch?.run_id || result.branch.parent_run_id || family.rootRunId || runId,
        );
        next.set("diffBranch", result.branch.run_id);
        next.delete("diffTick");
        return next;
      });
      setLabel("");
    },
  });

  const updateDiffSelection = (patch: { base?: string; branch?: string; tick?: string }) => {
    setSearchParams(current => {
      const next = new URLSearchParams(current);
      if (patch.base !== undefined) next.set("diffBase", patch.base);
      if (patch.branch !== undefined) next.set("diffBranch", patch.branch);
      if (patch.tick !== undefined) {
        if (patch.tick === "live") next.delete("diffTick");
        else next.set("diffTick", patch.tick);
      }
      return next;
    });
  };

  const open3dDeltaOverlay = () => {
    if (!canDiff) return;
    const next = new URLSearchParams();
    next.set("view", "3d");
    next.set("diffBase", baseRunId);
    next.set("diffBranch", branchRunId);
    if (compareTickParam !== "live") {
      next.set("diffTick", compareTickParam);
      if (diffData) next.set("tick", String(diffData.compare_tick));
    } else if (diffData && activeBranch && diffData.compare_tick < activeBranch.tick) {
      next.set("tick", String(diffData.compare_tick));
    }
    next.set("deltaOverlay", "1");
    if (observerState.fork) next.set("fork", observerState.fork);
    navigate(`/runs/${encodeURIComponent(runId)}/world?${next}`, { flushSync: true });
  };

  const entityCityUrl = (row: EntityFateRow): string | null => {
    const scopedBase = row.key.startsWith("base:");
    const scopedBranch = row.key.startsWith("branch:");
    if (scopedBase && baseRunId !== runId) return null;
    if (scopedBranch && branchRunId !== runId) return null;
    const isHistoricalComparison =
      compareTickParam !== "live" ||
      Boolean(diffData && activeBranch && diffData.compare_tick < activeBranch.tick);
    const hasScopedObserver = Boolean(observerState.fork) || observerState.tick !== "live";
    if (isLivingCiv && !isHistoricalComparison && !hasScopedObserver) {
      return row.entity_type === "agent"
        ? `/runs/${encodeURIComponent(runId)}/civilization?agent=${encodeURIComponent(String(row.entity_id))}`
        : null;
    }
    const q = new URLSearchParams();
    q.set("view", "3d");
    if (row.entity_type === "agent") q.set("agent", String(row.entity_id));
    else if (row.entity_type === "firm") q.set("firm", String(row.entity_id));
    else if (row.entity_type === "bank") q.set("institution", `bank:${row.entity_id}`);
    if (canDiff) {
      q.set("diffBase", baseRunId);
      q.set("diffBranch", branchRunId);
      if (compareTickParam !== "live") {
        q.set("diffTick", compareTickParam);
        q.set("tick", diffData ? String(diffData.compare_tick) : compareTickParam);
      } else if (diffData) {
        q.set("diffTick", String(diffData.compare_tick));
        q.set("tick", String(diffData.compare_tick));
      } else if (observerState.tick !== "live") {
        q.set("tick", observerState.tick);
      }
      q.set("deltaOverlay", "1");
    } else if (observerState.tick !== "live") {
      q.set("tick", observerState.tick);
    }
    if (observerState.fork) q.set("fork", observerState.fork);
    return `/runs/${encodeURIComponent(runId)}/world?${q}`;
  };

  const overlayCompatible = !isLivingCiv && canDiff && Boolean(
    activeBranch && (baseRunId === activeBranch.run_id || branchRunId === activeBranch.run_id),
  );

  return (
    <section className="multiverse-workspace" aria-label="Multiverse fork and timeline diff">
      <WorkspaceHeader
        title="Multiverse — Git for Worlds"
        kicker="Counterfactual checkpoint branching & split-timeline diff"
        sourceLabel="Multiverse lineage & branch diff projection"
        envelope={diffQuery.data || familyQuery.data}
      />

      <WorkspaceState
        loading={familyQuery.isLoading}
        error={familyQuery.error instanceof Error ? familyQuery.error : null}
      >
        {/* 1. Fork at Day T Creator */}
        <MultiverseForkForm
          hosted={hosted}
          forkTick={forkTick}
          setForkTick={setForkTick}
          setForkTickTouched={setForkTickTouched}
          activeBranch={activeBranch}
          availableTicks={availableTicks}
          presetKind={presetKind}
          setPresetKind={setPresetKind}
          rateBps={rateBps}
          setRateBps={setRateBps}
          bankId={bankId}
          setBankId={setBankId}
          rumorAgents={rumorAgents}
          setRumorAgents={setRumorAgents}
          oilMultiplier={oilMultiplier}
          setOilMultiplier={setOilMultiplier}
          firmId={firmId}
          setFirmId={setFirmId}
          advanceTicks={advanceTicks}
          setAdvanceTicks={setAdvanceTicks}
          maxAdvanceTicks={family.maxAdvanceTicks}
          label={label}
          setLabel={setLabel}
          neutralRateBps={neutralRateBps}
          setNeutralRateBps={setNeutralRateBps}
          modelOverride={modelOverride}
          setModelOverride={setModelOverride}
          createControl={createControl}
          setCreateControl={setCreateControl}
          canDiff={canDiff}
          overlayCompatible={overlayCompatible}
          diffData={diffData}
          overlayCounts={overlaySummary.counts}
          onOpen3dDeltaOverlay={open3dDeltaOverlay}
          hasCsrfToken={Boolean(operatorSession.data?.csrf_token)}
          isSubmitting={forkMutation.isPending}
          error={forkMutation.error}
          onSubmit={() => forkMutation.mutate()}
        />

        {/* 2. Lineage Tree & Branch Pair Picker */}
        <MultiverseBranchSelector
          familyCount={family.familyCount}
          branches={branches}
          baseRunId={baseRunId}
          branchRunId={branchRunId}
          tickDraft={tickDraft}
          setTickDraft={setTickDraft}
          onUpdateDiffSelection={updateDiffSelection}
        />

        {/* 3. Split-Timeline Macro Diff + Chart */}
        {!canDiff ? (
          <p className="multiverse-notice" role="status">
            Create a counterfactual fork above (or select two distinct branches in this lineage family)
            to compute macro deltas, entity fate diffs, the 3D City Delta Overlay, and the First-Divergence Causal Trace.
          </p>
        ) : (
          <WorkspaceState
            loading={diffQuery.isLoading}
            error={diffQuery.error instanceof Error ? diffQuery.error : null}
          >
            {diffData && (
              <>
                <MultiverseDiffCharts
                  diffData={diffData}
                  macroCards={macroCards}
                  selectedMetric={selectedMetric}
                  onSelectMetric={setSelectedMetric}
                  activeCard={activeCard}
                  chartSeries={chartSeries}
                  overlayCompatible={overlayCompatible}
                  onOpen3dDeltaOverlay={open3dDeltaOverlay}
                  selectedCausalNode={selectedCausalNode}
                  onSelectCausalNode={setSelectedCausalNode}
                />

                {/* 5. Entity Fate Diff Table */}
                <article className="multiverse-card" aria-label="Entity fate diff">
                  <header className="multiverse-card__head">
                    <div>
                      <p className="world-os-kicker">
                        3D Delta Overlay source · {diffData.entity_fates.counts.improved} improved ·{" "}
                        {diffData.entity_fates.counts.distressed} distressed ·{" "}
                        {diffData.entity_fates.counts.unchanged} unchanged
                        {diffData.entity_fates.truncated
                          ? ` · Showing top ${diffData.entity_fates.items.length} of ${diffData.entity_fates.total}`
                          : ""}
                      </p>
                      <h3>Entity fate diff</h3>
                    </div>
                    <div className="multiverse-filter-bar">
                      <label className="multiverse-field">
                        <span>Entity type</span>
                        <select
                          aria-label="Filter entity type"
                          value={entityTypeFilter}
                          onChange={e => setEntityTypeFilter(e.target.value)}
                        >
                          <option value="all">All entities</option>
                          <option value="bank">Banks</option>
                          <option value="firm">Firms</option>
                          <option value="agent">Citizens</option>
                        </select>
                      </label>
                      <label className="multiverse-field">
                        <span>Outcome</span>
                        <select
                          aria-label="Filter entity fate"
                          value={fateFilter}
                          onChange={e => setFateFilter(e.target.value)}
                        >
                          <option value="changed">Diverged only</option>
                          <option value="improved">Improved / Survived</option>
                          <option value="distressed">Distressed / Failed</option>
                          <option value="all">All ({diffData.entity_fates.total})</option>
                        </select>
                      </label>
                    </div>
                  </header>

                  <WorkspaceTable
                    caption="Entity fate diff"
                    rows={filteredFates}
                    rowKey={row => row.key}
                    empty="No entities match this filter at the selected comparison tick."
                    columns={[
                      {
                        key: "entity",
                        label: "Entity",
                        render: row => {
                          const dest = entityCityUrl(row);
                          const text = `${row.name} (${row.entity_type} #${row.entity_id})`;
                          return dest ? <Link to={dest}>{text}</Link> : <span>{text}</span>;
                        },
                      },
                      {
                        key: "fate",
                        label: "Fate",
                        render: row => (
                          <span className={`multiverse-fate-pill multiverse-fate-pill--${row.fate}`}>
                            {row.fate}
                          </span>
                        ),
                      },
                      {
                        key: "status",
                        label: "Status (Base → Fork)",
                        render: row => `${row.base_status} → ${row.branch_status}`,
                      },
                      {
                        key: "delta",
                        label: "Delta",
                        render: row => formatMetricDelta(row.delta_metric, row.metric_unit),
                      },
                      { key: "reason", label: "Evidence summary", render: row => row.reason },
                    ]}
                  />
                </article>
              </>
            )}
          </WorkspaceState>
        )}
      </WorkspaceState>
    </section>
  );
}
