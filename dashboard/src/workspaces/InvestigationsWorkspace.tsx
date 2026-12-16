import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  useBeforeUnload, useBlocker, useLocation, useNavigate, useParams, useSearchParams,
} from "react-router";
import { projectionApi, workspaceApi, WorkspaceApiError } from "../app/api";
import { useHostedSession } from "../app/hostedContext";
import { parseObserverViewState, projectionScopeParams } from "../app/observerViewState";
import { FreshnessBadge, useWorkspaceOutletContext } from "../components/FreshnessBadge";
import { InvestigationTitleEditor } from "../components/InvestigationTitleEditor";
import { InvestigationConflictDialog } from "../components/InvestigationConflictDialog";
import { useModalFocus } from "../components/useModalFocus";
import { InvestigationExportActions } from "../components/InvestigationExportActions";
import type { CausalEdge, CausalNode, StableReference } from "../generated/worldOs";
import { CausalGraph } from "../visualizations/CausalGraph";
import {
  defaultRootEventId,
  resolveCausalRoot,
  rootEventSearch,
  validSelection,
} from "./investigationsWorkspaceModel.js";
import {
  acceptSavedInvestigation,
  cancelInvestigationEdit,
  continueInvestigationConflict,
  createInvestigationDraft,
  editInvestigationTitle,
  openInvestigationConflict,
  reloadInvestigationConflict,
  reopenInvestigationConflict,
  requestInvestigationSaveAsNew,
  saveInvestigationAsNewPayload,
  shouldShowNavigationGuard,
} from "./investigationState";

type EventPage = { items: Array<{ id: number; tick: number; kind: string; phase: string }> };
type SnapshotEvents = { events?: EventPage };
type CausalData = {
  root: StableReference;
  nodes: CausalNode[];
  edges: CausalEdge[];
  semantic_rows: Array<Record<string, any>>;
  truncated: boolean;
};
type Investigation = {
  id: string; title: string; version: number; items: Array<Record<string, any>>;
  hypotheses: Array<{ id: string; statement: string; status: string }>;
  run_id?: string; fork_id?: string | null; pinned_tick?: number | null;
  query?: Record<string, any>; layout?: Record<string, any> | null;
};

function refKey(ref: StableReference | null): string | null {
  return ref ? `${ref.kind}:${ref.id}` : null;
}

export function InvestigationsWorkspace() {
  const hosted = Boolean(useHostedSession());
  const { runId = "run", investigationId } = useParams();
  const [search, setSearch] = useSearchParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const observerState = useMemo(() => parseObserverViewState(search), [search]);
  const { transport } = useWorkspaceOutletContext();
  const tick = observerState.tick;
  const relation = search.get("relation") || "";
  const authority = search.get("authority") || "";
  const [chosen, setSelected] = useState<StableReference | null>(null);
  const [hypothesis, setHypothesis] = useState("");
  const [draft, setDraft] = useState<any>(null);
  const [pendingInvestigationId, setPendingInvestigationId] = useState<string | null>(null);
  const location = useLocation();
  const allowNavigation = useRef(false);
  const blocker = useBlocker(useCallback(
    () => Boolean(draft?.dirty) && !allowNavigation.current,
    [draft?.dirty],
  ));
  useBeforeUnload(useCallback(event => {
    if (!draft?.dirty) return;
    event.preventDefault();
    event.returnValue = "";
  }, [draft?.dirty]));
  useEffect(() => { allowNavigation.current = false; }, [location.key]);
  const navigationDialogHeading = useRef<HTMLHeadingElement>(null);
  const titleInputRef = useRef<HTMLInputElement>(null);
  const resetNavigationGuard = () => {
    if (blocker.state === "blocked") blocker.reset();
    setPendingInvestigationId(null);
  };
  const showNavigationGuard = shouldShowNavigationGuard(
    draft, pendingInvestigationId, blocker.state,
  );
  const navigationDialogRef = useModalFocus({
    active: showNavigationGuard,
    initialFocusRef: navigationDialogHeading,
    onEscape: resetNavigationGuard,
  });

  // /api/v2/events pages oldest-first, so a plain `limit` pinned the default
  // root to the run's first events forever. The snapshot's events domain is the
  // newest committed window (the last 50 events), which is what a default root
  // should come from.
  const events = useQuery({
    queryKey: ["world-os", runId, observerState.fork, "investigation-events", tick],
    queryFn: ({ signal }) => {
      const params = projectionScopeParams(observerState);
      params.set("domains", "events");
      return projectionApi<SnapshotEvents>(`/api/v2/snapshot?${params}`, signal);
    },
    retry: false,
  });
  const fallbackEventId = defaultRootEventId(events.data?.data.events?.items);
  const root = resolveCausalRoot(search, fallbackEventId);
  const rootKind: string = root.kind;
  const rootId: number = root.id;
  const causal = useQuery({
    queryKey: ["world-os", runId, observerState.fork, "causal", rootKind, rootId, tick, relation, authority, hosted],
    queryFn: ({ signal }) => {
      const params = projectionScopeParams(observerState);
      params.set("depth", "5");
      if (!hosted) params.set("truth", "true");
      params.set("relations", relation);
      params.set("authority", authority);
      return projectionApi<CausalData>(
        `/api/v2/causal/${encodeURIComponent(rootKind)}/${rootId}?${params}`,
        signal,
      );
    },
    enabled: rootId > 0,
    retry: false,
  });
  // A node chosen in one graph is not a node of the next: once the root or the
  // filters produce a graph without it, the selection is dropped rather than
  // shown (and pinned) as evidence of the new trace.
  const selected = causal.data
    ? (validSelection(chosen, causal.data.data.nodes) as StableReference | null)
    : chosen;
  const selectedKey = refKey(selected || causal.data?.data.root || null);
  const selectedRow = useMemo(() => causal.data?.data.semantic_rows.find(
    row => refKey(row.stable_ref) === selectedKey), [causal.data, selectedKey]);
  const selectedEdges = causal.data?.data.edges.filter(edge =>
    refKey(edge.source) === selectedKey || refKey(edge.target) === selectedKey) || [];

  const session = useQuery({
    queryKey: ["world-os", "operator-session"],
    queryFn: () => workspaceApi<{ owner_id: string; csrf_token: string }>("/api/v2/operator/session"),
    enabled: !hosted,
    retry: false,
  });
  const canMutate = Boolean(session.data?.csrf_token);
  const requireCsrfToken = () => {
    if (!session.data?.csrf_token) {
      throw new Error("Operator authorization is not ready.");
    }
    return session.data.csrf_token;
  };
  const investigations = useQuery({
    queryKey: ["world-os", runId, "investigations"],
    queryFn: () => workspaceApi<{ items: Investigation[] }>("/api/v2/operator/investigations"),
    enabled: !hosted,
    retry: false,
  });
  const currentInvestigation = investigations.data?.items.find(
    item => String(item.id) === String(investigationId),
  );
  useEffect(() => {
    if (!currentInvestigation) {
      if (!investigationId) setDraft(null);
      return;
    }
    setDraft((current: any) => {
      if (!current || current.server.id !== currentInvestigation.id) {
        return createInvestigationDraft(currentInvestigation);
      }
      if (!current.dirty && !current.conflict
          && current.server.version !== currentInvestigation.version) {
        return createInvestigationDraft(currentInvestigation);
      }
      return current;
    });
  }, [currentInvestigation, investigationId]);
  const refreshWorkspace = () => queryClient.invalidateQueries({ queryKey: ["world-os", runId, "investigations"] });
  const replaceCachedInvestigation = (record: Investigation) => queryClient.setQueryData<{ items: Investigation[] }>(
    ["world-os", runId, "investigations"],
    current => current ? {
      ...current,
      items: current.items.map(item => item.id === record.id ? record : item),
    } : current,
  );
  const insertCachedInvestigation = (record: Investigation) => queryClient.setQueryData<{ items: Investigation[] }>(
    ["world-os", runId, "investigations"],
    current => ({
      ...current,
      items: [
        ...(current?.items.filter(item => item.id !== record.id) || []),
        record,
      ],
    }),
  );
  const investigationPath = (id: string) => `/runs/${encodeURIComponent(runId)}/investigations/${encodeURIComponent(id)}?${search}`;
  const createInvestigation = useMutation({
    mutationFn: () => workspaceApi<Investigation>("/api/v2/operator/investigations", {
      method: "POST", headers: { "X-CSRF-Token": requireCsrfToken() },
      body: JSON.stringify({ title: `Investigation at ${rootKind}:${rootId}`, pinned_tick: causal.data?.tick }),
    }),
    onSuccess: record => { refreshWorkspace(); navigate(investigationPath(record.id)); },
  });
  const pinEvidence = useMutation({
    mutationFn: () => workspaceApi(
      `/api/v2/operator/investigations/${investigationId}/items`, {
        method: "POST", headers: { "X-CSRF-Token": requireCsrfToken() },
        body: JSON.stringify({
          item_kind: selected?.kind || causal.data?.data.root.kind,
          stable_ref: selected || causal.data?.data.root,
          note: "Pinned from synchronized causal graph and semantic table",
        }),
      }),
    onSuccess: refreshWorkspace,
  });
  const addHypothesis = useMutation({
    mutationFn: () => workspaceApi(
      `/api/v2/operator/investigations/${investigationId}/hypotheses`, {
        method: "POST", headers: { "X-CSRF-Token": requireCsrfToken() },
        body: JSON.stringify({ statement: hypothesis, status: "open" }),
      }),
    onSuccess: () => { setHypothesis(""); refreshWorkspace(); },
  });
  const updateInvestigation = useMutation({
    mutationFn: (activeDraft: any) => workspaceApi<Investigation>(
      `/api/v2/operator/investigations/${activeDraft.server.id}`, {
        method: "PATCH", headers: { "X-CSRF-Token": requireCsrfToken() },
        body: JSON.stringify({
          expected_version: activeDraft.server.version,
          title: activeDraft.titleDraft.trim(),
        }),
      },
    ),
    onSuccess: record => {
      setDraft((current: any) => acceptSavedInvestigation(current, record));
      replaceCachedInvestigation(record);
      refreshWorkspace();
    },
    onError: async (reason, submittedDraft) => {
      if (reason instanceof WorkspaceApiError && reason.status === 409) {
        try {
          const serverRecord = await workspaceApi<Investigation>(
            `/api/v2/operator/investigations/${submittedDraft.server.id}`,
          );
          setDraft((current: any) => current
            ? openInvestigationConflict(current, serverRecord) : current);
          return;
        } catch (refreshReason) {
          setDraft((current: any) => current ? {
            ...current,
            error: refreshReason instanceof Error
              ? refreshReason.message : "Current server version could not be loaded.",
          } : current);
          return;
        }
      }
      setDraft((current: any) => current ? {
        ...current,
        error: reason instanceof Error ? reason.message : "Workspace request failed",
      } : current);
    },
  });
  const saveInvestigationAsNew = useMutation({
    mutationFn: (activeDraft: any) => workspaceApi<Investigation>(
      "/api/v2/operator/investigations", {
        method: "POST", headers: { "X-CSRF-Token": requireCsrfToken() },
        body: JSON.stringify(saveInvestigationAsNewPayload(activeDraft)),
      },
    ),
    onSuccess: record => {
      setDraft(createInvestigationDraft(record));
      insertCachedInvestigation(record);
      refreshWorkspace();
      allowNavigation.current = true;
      navigate(investigationPath(record.id));
    },
    onError: reason => setDraft((current: any) => current ? {
      ...current,
      error: reason instanceof Error ? reason.message : "Workspace request failed",
    } : current),
  });

  const chooseInvestigation = (id: string) => {
    if (id === investigationId) return;
    if (draft?.dirty) {
      setPendingInvestigationId(id);
      return;
    }
    navigate(investigationPath(id));
  };

  const setFilter = (key: string, value: string) => {
    const next = new URLSearchParams(search);
    if (value) next.set(key, value); else next.delete(key);
    setSearch(next);
  };

  const fieldCls = "mt-1 block min-h-[34px] rounded-[3px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-1,#FAFCFA)] px-2.5 py-1 text-xs text-[var(--ae-text-hi,#12233F)] focus-visible:outline-2 focus-visible:outline-[var(--ae-focus,#2457D6)] focus-visible:outline-offset-2";
  const errorBoxCls = "world-os-error rounded-[3px] border border-[var(--ae-neg,#E44732)] bg-[var(--ae-wash-neg,#FCECE9)] px-3 py-2 text-xs text-[var(--ae-ink-neg,#8F1F12)]";
  const noteBoxCls = "world-os-policy-note rounded-[3px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-2,#E5ECE9)] px-3 py-2 text-xs text-[var(--ae-text-2,#4A5C6E)]";

  return <section className="space-y-3 text-[var(--ae-text,#263A53)]">
    <div className="world-os-heading">
      <div><p className="world-os-kicker">Evidence, authority, consequence</p><h2>Investigations</h2></div>
      <div className="world-os-heading-actions">
        <FreshnessBadge transport={transport} tick={tick} envelope={causal.data || events.data} sourceLabel="Causal evidence projection" />
        <div className="world-os-investigation-actions flex flex-wrap items-center gap-2">
          {!hosted && !currentInvestigation && <button className="button button-primary whitespace-nowrap" disabled={!canMutate || !rootId || createInvestigation.isPending} onClick={() => createInvestigation.mutate()}>Create investigation</button>}
          {!hosted && currentInvestigation && <button className="button button-primary whitespace-nowrap" disabled={!canMutate || !selectedKey || pinEvidence.isPending} onClick={() => pinEvidence.mutate()}>Pin selected evidence</button>}
          {pinEvidence.error && <p className={errorBoxCls} role="alert">
            {pinEvidence.error instanceof Error ? pinEvidence.error.message : "Evidence pin failed."}
          </p>}
          {createInvestigation.error && <p className={errorBoxCls} role="alert">
            {createInvestigation.error instanceof Error ? createInvestigation.error.message : "Investigation could not be created."}
          </p>}
        </div>
      </div>
    </div>

    <div
      className="world-os-filters flex flex-wrap items-end gap-3 rounded-[8px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-1,#FAFCFA)] px-3.5 py-2.5"
      aria-label="Causal filters"
    >
      <label className="font-mono text-[10px] font-semibold uppercase tracking-[0.06em] text-[var(--ae-text-3,#526476)]">Relation <select className={fieldCls} value={relation} onChange={event => setFilter("relation", event.target.value)}><option value="">All</option><option>observed</option><option>triggered</option><option>motivated</option><option>settled</option><option>cited</option></select></label>
      <label className="font-mono text-[10px] font-semibold uppercase tracking-[0.06em] text-[var(--ae-text-3,#526476)]">Authority <select className={fieldCls} value={authority} onChange={event => setFilter("authority", event.target.value)}><option value="">All</option><option>engine</option><option>actor_claim</option><option>model_inference</option></select></label>
      <label className="font-mono text-[10px] font-semibold uppercase tracking-[0.06em] text-[var(--ae-text-3,#526476)]">Root event <input className={fieldCls} inputMode="numeric" value={rootId || ""} onChange={event => {
        setSearch(rootEventSearch(search, event.target.value));
      }} /></label>
    </div>

    {hosted && <p className={noteBoxCls}>
      Saved operator dossiers are local-only; causal evidence below reflects public and unsealed records.
    </p>}
    {!hosted && session.error && <div className={errorBoxCls} role="alert">
      Operator authorization is unavailable: {session.error instanceof Error ? session.error.message : "request failed"}
    </div>}
    {!hosted && investigations.error && <div className={errorBoxCls} role="alert">
      Saved investigations could not be loaded: {investigations.error instanceof Error ? investigations.error.message : "request failed"}
    </div>}
    {events.error && <div className={errorBoxCls} role="alert">
      Recent events could not be loaded: {events.error instanceof Error ? events.error.message : "request failed"}
    </div>}
    {root.source === "recent" && <p className={noteBoxCls}>
      Root defaults to the newest committed event; enter an event ID or open a trace link to choose another.
    </p>}

    {investigations.data?.items.length ? <nav className="world-os-investigation-list flex gap-2 overflow-x-auto pb-1" aria-label="Saved investigations">
      {investigations.data.items.map(item => {
        const isCurrent = String(item.id) === String(investigationId);
        return <button
          type="button"
          key={item.id}
          className={`whitespace-nowrap rounded-[3px] border px-3 py-1.5 text-xs font-semibold transition-colors ${isCurrent ? "selected border-[var(--ae-accent,#2457D6)] bg-[var(--ae-wash-accent,#EAF0FC)] text-[var(--ae-text-hi,#12233F)]" : "border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-1,#FAFCFA)] text-[var(--ae-text-2,#4A5C6E)] hover:bg-[var(--ae-surface-2,#E5ECE9)]"}`}
          aria-current={isCurrent ? "true" : undefined}
          onClick={() => chooseInvestigation(item.id)}
        >
          {item.title}
          <small className="ml-1.5 font-mono text-[10px] text-[var(--ae-accent,#2457D6)]">v{item.version}</small>
        </button>;
      })}
    </nav> : null}

    {!rootId && !events.isLoading && <div className="world-os-empty"><h3>No causal root yet</h3><p>Run the world or enter an event ID to begin a bounded trace.</p></div>}
    {causal.isLoading && <div className="world-os-loading" aria-label="Loading causal graph" />}
    {causal.error && <div className={errorBoxCls} role="alert">{causal.error.message}</div>}

    {causal.data && <div className="world-os-investigation-grid">
      <article className="world-os-panel world-os-graph-panel rounded-[8px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-1,#FAFCFA)] p-3.5">
        <header className="mb-2.5 flex items-center justify-between gap-2 border-b border-[var(--ae-divider,#DCE3E5)] pb-2">
          <div><p className="world-os-kicker">Bounded trace</p><h3 className="text-sm font-semibold text-[var(--ae-text-hi,#12233F)]">Causal graph</h3></div>
          <span className="whitespace-nowrap rounded-[3px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-2,#E5ECE9)] px-2 py-0.5 font-mono text-[11px] tabular-nums text-[var(--ae-text-2,#4A5C6E)]">{causal.data.data.nodes.length} nodes</span>
        </header>
        <CausalGraph nodes={causal.data.data.nodes} edges={causal.data.data.edges} selected={selectedKey} onSelect={setSelected} />
        {causal.data.data.truncated && <p className="world-os-alert mt-2 rounded-[3px] border border-[var(--ae-caution,#B4690E)] bg-[var(--ae-wash-caution,#FDF4E1)] px-3 py-2 text-xs text-[var(--ae-ink-caution,#6E3F04)]">Traversal reached its safety bound. Narrow filters or choose a closer root.</p>}
      </article>

      <article className="world-os-panel world-os-semantic-panel rounded-[8px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-1,#FAFCFA)] p-3.5">
        <header className="mb-2.5 border-b border-[var(--ae-divider,#DCE3E5)] pb-2"><div><p className="world-os-kicker">Same selection, precise values</p><h3 className="text-sm font-semibold text-[var(--ae-text-hi,#12233F)]">Semantic table</h3></div></header>
        <div className="world-os-table-wrap overflow-x-auto">
          <table className="w-full border-collapse text-left text-xs tabular-nums">
            <thead>
              <tr className="border-b border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-2,#E5ECE9)] font-mono text-[10px] uppercase tracking-[0.06em] text-[var(--ae-text-3,#526476)]">
                <th className="px-2.5 py-2">Tick</th><th className="px-2.5 py-2">Kind</th><th className="px-2.5 py-2">ID</th><th className="px-2.5 py-2">Label</th>
              </tr>
            </thead>
            <tbody>
              {causal.data.data.semantic_rows.map(row => {
                const isSelected = refKey(row.stable_ref) === selectedKey;
                return <tr key={refKey(row.stable_ref) || row.id} className={`border-b border-[var(--ae-divider,#DCE3E5)] ${isSelected ? "selected bg-[var(--ae-wash-accent,#EAF0FC)]" : "hover:bg-[var(--ae-surface-3,#F3F6F4)]"}`}>
                  <td className="px-2.5 py-2 font-mono text-[var(--ae-text-2,#4A5C6E)]">{row.tick}</td>
                  <td className="px-2.5 py-2"><button type="button" className="font-mono text-xs font-semibold text-[var(--ae-accent,#2457D6)] hover:underline" onClick={() => setSelected(row.stable_ref)}>{row.kind}</button></td>
                  <td className="px-2.5 py-2 font-mono text-[var(--ae-text-hi,#12233F)]">{row.id}</td>
                  <td className="px-2.5 py-2 text-[var(--ae-text,#263A53)]">{row.label}</td>
                </tr>;
              })}
            </tbody>
          </table>
        </div>
      </article>

      <aside className="world-os-evidence rounded-[8px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-1,#FAFCFA)] p-3.5">
        <p className="world-os-kicker">Evidence inspector</p>
        <h3 className="mt-1 font-mono text-sm font-semibold text-[var(--ae-text-hi,#12233F)]">{selectedKey || "Select evidence"}</h3>
        {selectedRow && <pre className="mt-2.5 overflow-x-auto rounded-[3px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-2,#E5ECE9)] p-2.5 font-mono text-[11px] leading-relaxed text-[var(--ae-text-hi,#12233F)]">{JSON.stringify(selectedRow, null, 2)}</pre>}
        <div className="mt-2.5 space-y-1.5">
          {selectedEdges.map(edge => <div className="world-os-edge-card rounded-[3px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-2,#E5ECE9)] p-2.5 text-xs" key={edge.id}>
            <strong className="block font-mono text-[var(--ae-text-hi,#12233F)]">{edge.relation}</strong>
            <span className="block text-[11px] text-[var(--ae-text-2,#4A5C6E)]">{edge.authority} · confidence {edge.confidence}</span>
            <small className="font-mono text-[10px] text-[var(--ae-text-3,#526476)]">{edge.method || "engine-recorded"}</small>
          </div>)}
        </div>
        <p className={`${noteBoxCls} mt-3`}>{hosted
          ? "Hosted evidence view is read-only and policy-filtered; private communications appear only when released or unsealed."
          : "Truth-mode message reads are audit-gated. Analyst notes remain in the separate operator workspace and never mutate replay truth."}</p>
      </aside>
    </div>}

    {currentInvestigation && <article className="world-os-panel world-os-hypotheses rounded-[8px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-1,#FAFCFA)] p-4">
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--ae-divider,#DCE3E5)] pb-3">
        <div><p className="world-os-kicker">Observer-owned workspace</p><h3 className="text-base font-semibold text-[var(--ae-text-hi,#12233F)]">{currentInvestigation.title}</h3></div>
        <div className="world-os-investigation-record-actions flex flex-wrap items-center gap-2">
          <span className="whitespace-nowrap rounded-[3px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-2,#E5ECE9)] px-2 py-0.5 font-mono text-[11px] font-semibold text-[var(--ae-text-2,#4A5C6E)]">v{currentInvestigation.version}</span>
          <InvestigationExportActions investigationId={currentInvestigation.id} />
        </div>
      </header>
      {draft && <InvestigationTitleEditor title={draft.titleDraft}
        serverTitle={draft.server.title} version={draft.server.version}
        pending={updateInvestigation.isPending} mutationReady={canMutate}
        blocked={Boolean(draft.conflict)}
        error={draft.error} inputRef={titleInputRef}
        onChange={title => setDraft((current: any) => editInvestigationTitle(current, title))}
        onSave={() => updateInvestigation.mutate(draft)}
        onCancel={() => setDraft((current: any) => cancelInvestigationEdit(current))} />}
      {draft?.conflict && !draft.conflict.open && <div className="world-os-conflict-reminder mt-3 flex flex-wrap items-center justify-between gap-2 rounded-[3px] border border-[var(--ae-caution,#B4690E)] bg-[var(--ae-wash-caution,#FDF4E1)] px-3 py-2 text-xs text-[var(--ae-ink-caution,#6E3F04)]" role="status">
        <span>This draft is based on stale server version {draft.conflict.submittedVersion}.</span>
        <button className="button whitespace-nowrap" type="button" onClick={() => setDraft((current: any) => reopenInvestigationConflict(current))}>Review version conflict</button>
      </div>}
      <ul className="mt-3 divide-y divide-[var(--ae-divider,#DCE3E5)]">
        {currentInvestigation.hypotheses.map(item => <li key={item.id} className="flex items-start gap-2.5 py-2 text-xs text-[var(--ae-text,#263A53)]">
          <span className="whitespace-nowrap rounded-[3px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-2,#E5ECE9)] px-2 py-0.5 font-mono text-[10px] font-semibold uppercase text-[var(--ae-text-hi,#12233F)]">{item.status}</span>
          <span>{item.statement}</span>
        </li>)}
      </ul>
      <form className="mt-3 grid gap-2" onSubmit={event => { event.preventDefault(); if (hypothesis.trim()) addHypothesis.mutate(); }}>
        <label htmlFor="hypothesis" className="font-mono text-[10px] font-semibold uppercase tracking-[0.06em] text-[var(--ae-text-3,#526476)]">New hypothesis</label>
        <textarea id="hypothesis" className="field min-h-[72px] w-full rounded-[3px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-1,#FAFCFA)] p-2.5 text-xs text-[var(--ae-text-hi,#12233F)]" value={hypothesis} onChange={event => setHypothesis(event.target.value)} maxLength={2000} />
        <div className="flex flex-wrap items-center gap-2">
          <button className="button button-primary whitespace-nowrap" disabled={!canMutate || !hypothesis.trim() || addHypothesis.isPending}>Add hypothesis</button>
          {addHypothesis.error && <p className={errorBoxCls} role="alert">
            {addHypothesis.error instanceof Error ? addHypothesis.error.message : "Hypothesis save failed."}
          </p>}
        </div>
      </form>
    </article>}

    {draft?.conflict?.open && <InvestigationConflictDialog
      draftTitle={draft.titleDraft} serverTitle={draft.conflict.server.title}
      serverVersion={draft.conflict.server.version}
      pending={saveInvestigationAsNew.isPending} canSaveAsNew={canMutate}
      returnFocusRef={titleInputRef}
      onReload={() => {
        replaceCachedInvestigation(draft.conflict.server);
        setDraft((current: any) => reloadInvestigationConflict(current));
        refreshWorkspace();
      }}
      onSaveAsNew={() => requestInvestigationSaveAsNew(
        draft,
        (activeDraft: any) => saveInvestigationAsNew.mutate(activeDraft),
        (error: string) => setDraft((current: any) => current ? { ...current, error } : current),
      )}
      onContinue={() => setDraft((current: any) => continueInvestigationConflict(current))} />}

    {showNavigationGuard && <div className="world-os-dialog-backdrop fixed inset-0 z-50 grid place-items-center bg-[#0B121E]/60 p-4">
      <section ref={navigationDialogRef} className="world-os-dialog w-full max-w-lg rounded-[8px] border border-[var(--ae-border,#8FA0AA)] bg-[var(--ae-surface-1,#FAFCFA)] p-5 text-[var(--ae-text,#263A53)]" role="dialog"
        aria-modal="true" aria-labelledby="discard-draft-title" tabIndex={-1}>
        <p className="world-os-kicker">Unsaved edits</p>
        <h3 id="discard-draft-title" ref={navigationDialogHeading} className="mt-1 text-base font-semibold text-[var(--ae-text-hi,#12233F)]" tabIndex={-1}>Discard unsaved title draft?</h3>
        <p className="mt-2 text-xs leading-relaxed text-[var(--ae-text-2,#4A5C6E)]">Your title edit has not been saved. Stay here or discard it before opening another investigation.</p>
        <div className="world-os-dialog-actions mt-4 flex flex-wrap justify-end gap-2">
          <button className="button button-primary whitespace-nowrap" type="button" onClick={resetNavigationGuard}>Stay</button>
          <button className="button whitespace-nowrap" type="button" onClick={() => {
            const nextId = pendingInvestigationId;
            setPendingInvestigationId(null);
            setDraft((current: any) => cancelInvestigationEdit(current));
            if (blocker.state === "blocked") {
              blocker.proceed();
            } else if (nextId) {
              allowNavigation.current = true;
              navigate(investigationPath(nextId));
            }
          }}>Discard draft and continue</button>
        </div>
      </section>
    </div>}
  </section>;
}
