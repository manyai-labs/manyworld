import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router";
import { projectionApi } from "../app/api";
import { useHostedSession } from "../app/hostedContext";
import { commonObserverSearchParams, parseObserverViewState, projectionScopeParams } from "../app/observerViewState";
import { FreshnessBadge, useWorkspaceOutletContext } from "../components/FreshnessBadge";
import type { CommunicationMessage, CommunicationThread } from "../generated/worldOs";
import {
  THREAD_PAGE_SIZE,
  agentViewState,
  flattenThreadPages,
  nextThreadPageParam,
  routedThreadLookup,
} from "./newsCommunicationsModel.js";

type ThreadPage = { items: CommunicationThread[]; next_after_thread_id: number | null; truncated: boolean };
type ViewMode = "ordinary" | "agent" | "truth";

export function NewsCommunicationsWorkspace() {
  const hosted = Boolean(useHostedSession());
  const { runId = "run", threadId } = useParams();
  const [search] = useSearchParams();
  const navigate = useNavigate();
  const observerState = useMemo(() => parseObserverViewState(search), [search]);
  const { transport } = useWorkspaceOutletContext();
  const tick = observerState.tick;
  const requestedMode = search.get("view");
  const mode: ViewMode = !hosted && (requestedMode === "agent" || requestedMode === "truth")
    ? requestedMode : "ordinary";
  // "Agent view" only exists once a positive agent id is present. Without one
  // the server serves the ordinary principal, so the UI must neither claim an
  // agent view nor request one.
  const agentView = agentViewState(mode, search.get("agent_id"));
  const agentId: string = agentView.inputValue;
  const scopeKey = agentView.agentId ?? "";
  const [threadQuery, setThreadQuery] = useState("");
  const [selectedMessageId, setSelectedMessageId] = useState<number | null>(null);
  const scopedParams = () => {
    const params = projectionScopeParams(observerState);
    if (mode === "truth") params.set("truth", "true");
    if (agentView.agentId) params.set("agent_id", agentView.agentId);
    return params;
  };
  // The server pages threads oldest-first (`after` thread id, up to 200 per
  // page). Loading only the first page hid every later thread and any deep link
  // to one, so pages are followed on demand and the truncation is named.
  const threads = useInfiniteQuery({
    queryKey: ["world-os", runId, observerState.fork, "communications", tick, mode, scopeKey],
    initialPageParam: 0,
    queryFn: ({ signal, pageParam }) => {
      const params = scopedParams();
      params.set("after", String(pageParam));
      params.set("limit", String(THREAD_PAGE_SIZE));
      return projectionApi<ThreadPage>(`/api/v2/communications/threads?${params}`, signal);
    },
    getNextPageParam: lastPage => nextThreadPageParam(lastPage.data),
    enabled: agentView.ready,
    retry: false,
  });
  const loadedThreads = useMemo(
    () => flattenThreadPages((threads.data?.pages ?? []).map(page => page.data)) as CommunicationThread[],
    [threads.data],
  );
  const routed = routedThreadLookup(threadId, loadedThreads);
  // A deep link may name a thread beyond the loaded pages. Threads are ordered
  // by id, so `after = id - 1, limit = 1` is exactly that thread when it is
  // authorized; the lookup below filters by id so a different thread is never
  // shown in its place.
  const routedThread = useQuery({
    queryKey: [
      "world-os", runId, observerState.fork, "communication-thread", tick, mode, scopeKey,
      routed.threadId,
    ],
    queryFn: ({ signal }) => {
      const params = scopedParams();
      params.set("after", String(routed.after));
      params.set("limit", "1");
      return projectionApi<ThreadPage>(`/api/v2/communications/threads?${params}`, signal);
    },
    enabled: agentView.ready && routed.threadId !== null && !routed.loaded && !threads.isLoading,
    retry: false,
  });
  const selectedThread = useMemo(() => {
    if (routed.threadId === null) return undefined;
    return loadedThreads.find(item => item.thread_id === routed.threadId)
      ?? routedThread.data?.data.items.find(item => item.thread_id === routed.threadId);
  }, [loadedThreads, routed.threadId, routedThread.data]);
  const visibleThreads = useMemo(() => {
    const value = threadQuery.trim().toLowerCase();
    if (!value) return loadedThreads;
    return loadedThreads.filter(item => (item.subject + " " + item.status).toLowerCase().includes(value));
  }, [threadQuery, loadedThreads]);
  useEffect(() => {
    setSelectedMessageId(selectedThread?.messages.at(-1)?.id || null);
  }, [selectedThread]);
  const message = useQuery({
    queryKey: ["world-os", runId, observerState.fork, "message", selectedMessageId, tick, mode, scopeKey],
    queryFn: ({ signal }) => {
      const params = scopedParams();
      return projectionApi<CommunicationMessage>(
        `/api/v2/communications/messages/${selectedMessageId}?${params}`,
        signal,
      );
    },
    enabled: selectedMessageId !== null,
    retry: false,
  });

  const communicationParams = (nextMode: ViewMode, nextAgentId = "") => {
    const params = commonObserverSearchParams(search);
    if (nextMode !== "ordinary") params.set("view", nextMode);
    if (nextMode === "agent" && Number(nextAgentId) > 0) {
      params.set("agent_id", String(Number(nextAgentId)));
    }
    return params;
  };
  const communicationRoute = (params: URLSearchParams, id?: number) => {
    const path = `/runs/${encodeURIComponent(runId)}/news-communications${id ? `/${id}` : ""}`;
    return `${path}${params.toString() ? `?${params}` : ""}`;
  };
  const changeMode = (next: ViewMode) => {
    setSelectedMessageId(null);
    navigate(communicationRoute(communicationParams(next)));
  };
  const changeAgentId = (value: string) => {
    const nextAgentId = value.replace(/\D/g, "");
    setSelectedMessageId(null);
    navigate(communicationRoute(communicationParams("agent", nextAgentId)), { replace: true });
  };
  const openThread = (id: number) => {
    navigate(communicationRoute(communicationParams(mode, agentId), id));
  };
  const listEmptyCopy = agentView.awaitingAgentId
    ? "Enter an agent id to load that agent's authorized view."
    : threadQuery
      ? "No authorized threads match this filter."
      : "No message-specific records are authorized in this view.";

  const modeTabStyle = (active: boolean) => ({
    minHeight: "34px",
    padding: "0 11px",
    borderRadius: "3px",
    border: "none",
    background: active ? "var(--ae-accent, #2457D6)" : "transparent",
    color: active ? "var(--ae-accent-ink, #FAFCFA)" : "var(--ae-text-2, #4A5C6E)",
    fontSize: "12px",
    fontWeight: active ? 700 : 600,
    whiteSpace: "nowrap" as const,
    cursor: "pointer" as const,
  });

  return <section style={{ display: "grid", gap: "12px", color: "var(--ae-text, #263A53)" }}>
    <div
      className="world-os-heading"
      style={{
        display: "flex",
        flexWrap: "wrap",
        alignItems: "center",
        justifyContent: "space-between",
        gap: "10px",
        paddingBottom: "10px",
        borderBottom: "1px solid var(--ae-border-soft, #C8D0D3)",
      }}
    >
      <div>
        <p className="world-os-kicker" style={{ margin: 0, color: "var(--ae-text-3, #526476)" }}>Authorized chronology</p>
        <h2 style={{ margin: "2px 0 0", color: "var(--ae-text-hi, #12233F)" }}>News & Communications</h2>
      </div>
      <div className="world-os-heading-actions" style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: "10px" }}>
        <FreshnessBadge transport={transport} tick={tick} envelope={threads.data?.pages[0]} sourceLabel="Authorized communication projection" />
        <div
          className="cw-tabs"
          role="group"
          aria-label="Communication access view"
          style={{
            display: "inline-flex",
            flexWrap: "wrap",
            gap: "2px",
            padding: "2px",
            borderRadius: "3px",
            border: "1px solid var(--ae-border-soft, #C8D0D3)",
            background: "var(--ae-surface-2, #E5ECE9)",
          }}
        >
          <button type="button" aria-pressed={mode === "ordinary"} onClick={() => changeMode("ordinary")} style={modeTabStyle(mode === "ordinary")}>Ordinary</button>
          {!hosted && <button type="button" aria-pressed={mode === "agent"} onClick={() => changeMode("agent")} style={modeTabStyle(mode === "agent")}>Agent view</button>}
          {!hosted && <button type="button" aria-pressed={mode === "truth"} onClick={() => changeMode("truth")} style={modeTabStyle(mode === "truth")}>Truth inspector</button>}
        </div>
      </div>
    </div>

    {mode === "agent" && <label
      className="world-os-agent-input"
      style={{
        display: "flex",
        flexWrap: "wrap",
        alignItems: "center",
        gap: "10px",
        padding: "10px 12px",
        borderRadius: "6px",
        border: "1px solid var(--ae-border-soft, #C8D0D3)",
        background: "var(--ae-surface-2, #E5ECE9)",
        fontSize: "12px",
        color: "var(--ae-text-hi, #12233F)",
      }}
    >
      <strong style={{ fontFamily: "var(--ae-font-mono)", fontSize: "11px", textTransform: "uppercase", letterSpacing: "0.06em" }}>Agent ID</strong>
      <input
        inputMode="numeric"
        value={agentId}
        onChange={event => changeAgentId(event.target.value)}
        placeholder="e.g. 12"
        style={{
          minHeight: "34px",
          padding: "4px 10px",
          borderRadius: "3px",
          border: "1px solid var(--ae-border, #8FA0AA)",
          background: "var(--ae-surface-1, #FAFCFA)",
          color: "var(--ae-text-hi, #12233F)",
          fontFamily: "var(--ae-font-mono)",
          width: "110px",
        }}
      />
      <span style={{ color: "var(--ae-text-2, #4A5C6E)" }}>{agentView.awaitingAgentId
        ? "No agent view is active until a positive agent id is entered."
        : "Only sender, delivered, public, or disclosed fields are returned."}</span>
    </label>}

    {mode === "truth" && <div
      className="world-os-alert world-os-alert--truth"
      role="status"
      style={{
        padding: "10px 14px",
        borderRadius: "4px",
        border: "1px solid var(--ae-caution, #B4690E)",
        borderLeft: "3px solid var(--ae-caution, #B4690E)",
        background: "var(--ae-wash-caution, #FDF4E1)",
        color: "var(--ae-ink-caution, #6E3F04)",
        fontSize: "12px",
      }}
    >
      Truth inspection is explicit. Every private field read commits a body-free audit record outside world replay.
    </div>}

    {threads.isLoading && <div className="world-os-loading" aria-label="Loading communications" />}
    {threads.error && <div className="world-os-error" role="alert">{threads.error.message}</div>}
    {routedThread.error && <div className="world-os-error" role="alert">{routedThread.error.message}</div>}

    <div className="world-os-communications">
      <aside
        className="cw-card world-os-thread-list"
        aria-label="Authorized threads"
        style={{
          padding: 0,
          background: "var(--ae-surface-1, #FAFCFA)",
          border: "1px solid var(--ae-border-soft, #C8D0D3)",
          borderRadius: "8px",
          overflow: "hidden",
        }}
      >
        <div
          className="world-os-thread-tools"
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: "8px",
            padding: "10px",
            background: "var(--ae-surface-2, #E5ECE9)",
            borderBottom: "1px solid var(--ae-border-soft, #C8D0D3)",
          }}
        >
          <label style={{ flex: 1, minWidth: 0 }}>
            <span className="world-os-visually-hidden">Filter authorized threads</span>
            <input
              aria-label="Filter authorized threads"
              value={threadQuery}
              onChange={event => setThreadQuery(event.target.value)}
              placeholder="Filter threads…"
              style={{
                width: "100%",
                minHeight: "34px",
                padding: "4px 10px",
                borderRadius: "3px",
                border: "1px solid var(--ae-border, #8FA0AA)",
                background: "var(--ae-surface-1, #FAFCFA)",
                color: "var(--ae-text-hi, #12233F)",
                fontSize: "12px",
              }}
            />
          </label>
          <span style={{ fontFamily: "var(--ae-font-mono)", fontSize: "11px", fontWeight: 700, color: "var(--ae-text-2, #4A5C6E)", whiteSpace: "nowrap" }}>
            {visibleThreads.length}{threads.hasNextPage ? "+" : ""}
          </span>
        </div>
        <div style={{ overflowY: "auto", maxHeight: "560px" }}>
          {visibleThreads.map(thread => {
            const active = thread.thread_id === routed.threadId;
            return <button
              key={thread.thread_id}
              type="button"
              className={active ? "active" : ""}
              aria-current={active ? "true" : undefined}
              onClick={() => openThread(thread.thread_id)}
              style={{
                display: "grid",
                gap: "3px",
                width: "100%",
                padding: "10px 12px",
                textAlign: "left",
                border: "none",
                borderRadius: 0,
                borderBottom: "1px solid var(--ae-divider, #DCE3E5)",
                borderLeft: active ? "3px solid var(--ae-accent, #2457D6)" : "3px solid transparent",
                background: active ? "var(--ae-wash-accent, #EAF0FC)" : "var(--ae-surface-1, #FAFCFA)",
                color: "var(--ae-text, #263A53)",
                cursor: "pointer",
              }}
            >
              <span style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", color: "var(--ae-text-3, #526476)" }}>
                t{thread.created_tick} · {thread.status}
              </span>
              <strong style={{ fontSize: "13px", color: "var(--ae-text-hi, #12233F)" }}>{thread.subject}</strong>
              <small style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", color: "var(--ae-text-2, #4A5C6E)" }}>
                {thread.authorized_message_count} authorized message{thread.authorized_message_count === 1 ? "" : "s"}
              </small>
            </button>;
          })}
          {!threads.isLoading && !visibleThreads.length && <p style={{ margin: "14px", fontSize: "12px", color: "var(--ae-text-2, #4A5C6E)" }}>{listEmptyCopy}</p>}
          {threads.hasNextPage && <div className="world-os-thread-more" style={{ padding: "12px", borderTop: "1px solid var(--ae-border-soft, #C8D0D3)", display: "grid", gap: "8px" }}>
            <p style={{ margin: 0, fontSize: "12px", color: "var(--ae-text-2, #4A5C6E)" }}>Showing the oldest {loadedThreads.length} authorized threads; more exist.</p>
            <button type="button" className="button cw-btn cw-btn--secondary" onClick={() => threads.fetchNextPage()} disabled={threads.isFetchingNextPage}>
              {threads.isFetchingNextPage ? "Loading more threads…" : "Load more authorized threads"}
            </button>
          </div>}
        </div>
      </aside>

      <div
        className="cw-card world-os-thread-detail"
        style={{
          padding: 0,
          background: "var(--ae-surface-1, #FAFCFA)",
          border: "1px solid var(--ae-border-soft, #C8D0D3)",
          borderRadius: "8px",
          overflow: "hidden",
        }}
      >
        {!selectedThread && routedThread.isLoading && <div className="world-os-loading" aria-label="Loading the requested thread" />}
        {!selectedThread && !routedThread.isLoading && <div className="world-os-empty" style={{ padding: "24px", border: "none", background: "transparent" }}>
          <h3 style={{ margin: "0 0 6px", color: "var(--ae-text-hi, #12233F)" }}>Select an authorized thread</h3>
          <p style={{ margin: 0, fontSize: "12px", color: "var(--ae-text-2, #4A5C6E)" }}>Private existence and URLs remain absent until the selected view has a valid access basis.</p>
        </div>}
        {selectedThread && <>
          <header
            style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: "10px",
              padding: "10px 14px",
              background: "var(--ae-surface-2, #E5ECE9)",
              borderBottom: "1px solid var(--ae-border-soft, #C8D0D3)",
            }}
          >
            <div>
              <p className="world-os-kicker" style={{ margin: 0, color: "var(--ae-text-3, #526476)" }}>Thread {selectedThread.thread_id}</p>
              <h3 style={{ margin: "2px 0 0", color: "var(--ae-text-hi, #12233F)" }}>{selectedThread.subject}</h3>
            </div>
            <span
              className="cw-pill cw-pill--neutral"
              style={{
                padding: "2px 7px",
                borderRadius: "3px",
                border: "1px solid var(--ae-border-soft, #C8D0D3)",
                background: "var(--ae-surface-1, #FAFCFA)",
                fontFamily: "var(--ae-font-mono)",
                fontSize: "10px",
                fontWeight: 600,
                textTransform: "uppercase",
                color: "var(--ae-text-2, #4A5C6E)",
                whiteSpace: "nowrap",
              }}
            >
              {selectedThread.status}
            </span>
          </header>
          <div style={{ padding: "12px 14px", display: "grid", gap: "14px" }}>
            <ol className="world-os-message-chronology" style={{ margin: 0, padding: 0, listStyle: "none", display: "grid", gap: "6px" }}>
              {selectedThread.messages.map(item => {
                const selected = selectedMessageId === item.id;
                return <li key={item.id}>
                  <button
                    type="button"
                    onClick={() => setSelectedMessageId(item.id)}
                    aria-pressed={selected}
                    style={{
                      display: "flex",
                      flexWrap: "wrap",
                      alignItems: "center",
                      justifyContent: "space-between",
                      gap: "8px",
                      width: "100%",
                      padding: "8px 10px",
                      borderRadius: "4px",
                      border: `1px solid ${selected ? "var(--ae-accent, #2457D6)" : "var(--ae-border-soft, #C8D0D3)"}`,
                      background: selected ? "var(--ae-wash-accent, #EAF0FC)" : "var(--ae-surface-3, #F3F6F4)",
                      color: "var(--ae-text-hi, #12233F)",
                      textAlign: "left",
                      cursor: "pointer",
                    }}
                  >
                    <span style={{ display: "inline-flex", alignItems: "center", gap: "8px" }}>
                      <span style={{ fontFamily: "var(--ae-font-mono)", fontSize: "11px", color: "var(--ae-text-3, #526476)" }}>t{item.created_tick}</span>
                      <strong style={{ fontSize: "12px", color: "var(--ae-text-hi, #12233F)" }}>{item.sender?.name || `Agent ${item.sender_agent_id}`}</strong>
                    </span>
                    <small style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", color: "var(--ae-text-2, #4A5C6E)" }}>
                      {item.status} · {item.access_basis === "public_unsealing" ? "public_unsealing (unsealed)" : item.access_basis}
                    </small>
                  </button>
                </li>;
              })}
            </ol>

            {message.isLoading && <div className="world-os-loading" aria-label="Loading authorized message" />}
            {message.error && <div className="world-os-error" role="alert">{message.error.message}</div>}
            {message.data && <article
              className="world-os-message-inspector"
              style={{
                border: "1px solid var(--ae-border-soft, #C8D0D3)",
                borderRadius: "6px",
                background: "var(--ae-surface-1, #FAFCFA)",
                overflow: "hidden",
              }}
            >
              <header
                style={{
                  display: "flex",
                  flexWrap: "wrap",
                  alignItems: "center",
                  justifyContent: "space-between",
                  gap: "8px",
                  padding: "9px 12px",
                  background: "var(--ae-surface-2, #E5ECE9)",
                  borderBottom: "1px solid var(--ae-border-soft, #C8D0D3)",
                }}
              >
                <div>
                  <p className="world-os-kicker" style={{ margin: 0, color: "var(--ae-text-3, #526476)" }}>Field policy inspector</p>
                  <h4 style={{ margin: "2px 0 0", fontSize: "14px", color: "var(--ae-text-hi, #12233F)" }}>{message.data.data.subject}</h4>
                </div>
                <span
                  style={{
                    padding: "2px 7px",
                    borderRadius: "3px",
                    border: "1px solid var(--ae-accent, #2457D6)",
                    background: "var(--ae-wash-accent, #EAF0FC)",
                    color: "var(--ae-accent, #2457D6)",
                    fontFamily: "var(--ae-font-mono)",
                    fontSize: "10px",
                    fontWeight: 600,
                    whiteSpace: "nowrap",
                  }}
                >
                  {message.data.data.access_basis}
                </span>
              </header>
              <div style={{ padding: "12px", display: "grid", gap: "12px" }}>
                <div
                  style={{
                    padding: "10px 12px",
                    borderRadius: "4px",
                    border: "1px solid var(--ae-caution, #B4690E)",
                    borderLeft: "3px solid var(--ae-caution, #B4690E)",
                    background: "var(--ae-wash-caution, #FDF4E1)",
                  }}
                >
                  <p
                    className="world-os-untrusted-label"
                    style={{
                      margin: "0 0 6px",
                      fontFamily: "var(--ae-font-mono)",
                      fontSize: "10px",
                      fontWeight: 700,
                      letterSpacing: "0.08em",
                      textTransform: "uppercase",
                      color: "var(--ae-ink-caution, #6E3F04)",
                    }}
                  >
                    Untrusted simulated communication
                  </p>
                  <p className="world-os-message-body" style={{ margin: 0, fontSize: "13px", lineHeight: 1.6, color: "var(--ae-text-hi, #12233F)", whiteSpace: "pre-wrap" }}>
                    {message.data.data.body_text}
                  </p>
                </div>
                <dl style={{ margin: 0, display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(160px, 1fr))", gap: "8px" }}>
                  <div><dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}>Sender</dt><dd style={{ margin: "2px 0 0", fontSize: "12px", color: "var(--ae-text-hi, #12233F)" }}>{message.data.data.sender?.name || message.data.data.sender_agent_id} ({message.data.data.sender?.role || "unknown"})</dd></div>
                  <div><dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}>Created / due</dt><dd style={{ margin: "2px 0 0", fontFamily: "var(--ae-font-mono)", fontSize: "12px", color: "var(--ae-text-hi, #12233F)" }}>t{message.data.data.created_tick} / t{message.data.data.deliver_at_tick}</dd></div>
                  <div><dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}>Visibility</dt><dd style={{ margin: "2px 0 0", fontFamily: "var(--ae-font-mono)", fontSize: "12px", color: "var(--ae-text-hi, #12233F)" }}>{message.data.data.visibility}</dd></div>
                  <div><dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}>Audience</dt><dd style={{ margin: "2px 0 0", fontSize: "12px", color: "var(--ae-text, #263A53)", overflowWrap: "anywhere" }}>{message.data.data.audience.map(value => JSON.stringify(value)).join(", ") || "withheld"}</dd></div>
                  <div><dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}>Deliveries</dt><dd style={{ margin: "2px 0 0", fontFamily: "var(--ae-font-mono)", fontSize: "12px", color: "var(--ae-text-hi, #12233F)" }}>{message.data.data.deliveries.length || "withheld"}</dd></div>
                  <div><dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}>Disclosures</dt><dd style={{ margin: "2px 0 0", fontFamily: "var(--ae-font-mono)", fontSize: "12px", color: "var(--ae-text-hi, #12233F)" }}>{message.data.data.disclosures.length || "none"}</dd></div>
                </dl>
              </div>
            </article>}
          </div>
        </>}
      </div>
    </div>
  </section>;
}
