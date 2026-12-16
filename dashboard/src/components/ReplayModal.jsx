import { useEffect, useMemo, useState } from "react";
import { api, formatMetricValue, money, shortKind } from "../api";
import { clientLog } from "../logging.js";
import { replayRequestWasCancelled } from "../lib/replayRequests.js";
import { Badge, Empty, Modal } from "./ui";

export function ReplayModal({ onClose }) {
  const [runs, setRuns] = useState([]);
  const [runId, setRunId] = useState("");
  const [tick, setTick] = useState(0);
  const [view, setView] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const selected = useMemo(() => runs.find(run => run.file === runId || run.run_id === runId), [runs, runId]);

  useEffect(() => {
    const controller = new AbortController();
    api("/api/replay/runs", { signal: controller.signal }).then(items => {
      if (controller.signal.aborted) return;
      setRuns(items);
      if (items.length) { setRunId(items[0].file); setTick(items[0].ticks); }
    }).catch(reason => {
      if (replayRequestWasCancelled(reason, controller.signal)) return;
      const message = reason instanceof Error ? reason.message : String(reason);
      setError(message);
      clientLog("dashboard.replay.catalog_failed", {
        error_type: reason?.constructor?.name || typeof reason, error: message,
      }, "error");
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, []);

  useEffect(() => {
    if (!runId || tick < 0) return;
    const controller = new AbortController();
    const path = `/api/replay/${encodeURIComponent(runId)}/tick/${tick}`;
    const timer = window.setTimeout(() => api(path, { signal: controller.signal }).then(value => {
      if (controller.signal.aborted) return;
      setView(value);
      setError("");
    }).catch(reason => {
      if (replayRequestWasCancelled(reason, controller.signal)) return;
      const message = reason instanceof Error ? reason.message : String(reason);
      setError(message);
      clientLog("dashboard.replay.tick_failed", {
        path, run_id: runId, tick,
        error_type: reason?.constructor?.name || typeof reason, error: message,
      }, "error");
    }), 80);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [runId, tick]);

  function selectRun(value) {
    setRunId(value);
    const run = runs.find(item => item.file === value || item.run_id === value);
    setTick(run?.ticks || 0);
  }

  return (
    <Modal title="Replay a stored run" onClose={onClose} wide>
      {error && (
        <div
          className="mb-3 rounded-[3px] border border-[var(--ae-neg,#E44732)] bg-[var(--ae-wash-neg,#FCECE9)] px-3 py-2 text-xs font-medium text-[var(--ae-ink-neg,#8F1F12)]"
          role="alert"
        >
          {error}
        </div>
      )}
      {loading ? (
        <Empty>Loading run catalogue…</Empty>
      ) : !runs.length ? (
        <Empty>No stored runs are available.</Empty>
      ) : (
        <>
          <div className="mb-4 grid gap-3 rounded-[8px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-2,#E5ECE9)] p-3 md:grid-cols-[240px_1fr_auto] md:items-center">
            <label className="font-mono text-[10px] font-semibold uppercase tracking-wider text-[var(--ae-text-3,#526476)]">
              Run
              <select className="field mt-1" value={runId} onChange={event => selectRun(event.target.value)}>
                {runs.map(run => (
                  <option key={run.file} value={run.file}>{run.run_id} · {run.ticks} days</option>
                ))}
              </select>
            </label>
            <label className="font-mono text-[10px] font-semibold uppercase tracking-wider text-[var(--ae-text-3,#526476)]">
              Timeline
              <input
                className="mt-3 w-full accent-[var(--ae-accent,#2457D6)]"
                type="range"
                min="0"
                max={selected?.ticks || 0}
                value={tick}
                onChange={event => setTick(Number(event.target.value))}
              />
            </label>
            <div className="text-center">
              <div className="eyebrow">Day</div>
              <div className="tabular font-mono text-3xl font-semibold text-[var(--ae-text-hi,#12233F)]">{tick}</div>
            </div>
          </div>

          <div className="mb-4 flex gap-2 overflow-x-auto pb-1">
            {view?.ticker?.map(item => (
              <div
                key={item.firm_id}
                className="whitespace-nowrap rounded-[3px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-1,#FAFCFA)] px-3 py-2 text-xs"
              >
                <span className="text-[var(--ae-text-2,#4A5C6E)]">{item.name}</span>
                <strong className="ml-2 tabular font-mono text-[var(--ae-text-hi,#12233F)]">
                  {money(item.price_cents, false)}
                </strong>
              </div>
            ))}
          </div>

          <div className="mb-4 grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-8">
            {Object.entries(view?.metrics || {}).slice(0, 8).map(([key, value]) => (
              <div
                key={key}
                className="rounded-[3px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-2,#E5ECE9)] p-2"
              >
                <div className="truncate font-mono text-[9.5px] font-semibold uppercase tracking-wider text-[var(--ae-text-3,#526476)]">
                  {shortKind(key)}
                </div>
                <div className="tabular mt-0.5 font-mono text-sm font-semibold text-[var(--ae-text-hi,#12233F)]">
                  {formatMetricValue(key, value)}
                </div>
              </div>
            ))}
          </div>

          <div className="grid gap-4 md:grid-cols-3">
            <section>
              <div className="eyebrow mb-2">Events</div>
              <div className="scrollbar max-h-80 overflow-y-auto rounded-[8px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-1,#FAFCFA)] px-3">
                {view?.events?.length ? view.events.map(event => (
                  <div key={event.id} className="border-b border-[var(--ae-divider,#DCE3E5)] py-2 text-xs last:border-0">
                    <span className="text-[var(--ae-text,#263A53)]">{shortKind(event.kind)}</span>
                    {event.importance >= 3 && <span className="ml-2"><Badge tone="warn">material</Badge></span>}
                  </div>
                )) : <Empty />}
              </div>
            </section>

            <section>
              <div className="eyebrow mb-2">News</div>
              <div className="scrollbar max-h-80 overflow-y-auto rounded-[8px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-1,#FAFCFA)] px-3">
                {view?.news?.length ? view.news.map((article, index) => (
                  <article key={index} className="border-b border-[var(--ae-divider,#DCE3E5)] py-2 last:border-0">
                    <div className="flex items-center gap-2 font-mono text-[10px] text-[var(--ae-text-3,#526476)]">
                      <span>{article.outlet}</span>
                      {article.numeric_claims_redacted && <Badge tone="warn">unsupported number removed</Badge>}
                    </div>
                    <div className="mt-0.5 text-xs font-medium text-[var(--ae-text-hi,#12233F)]">{article.headline}</div>
                  </article>
                )) : <Empty />}
              </div>
            </section>

            <section>
              <div className="eyebrow mb-2">Conversations</div>
              <div className="scrollbar max-h-80 overflow-y-auto rounded-[8px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-1,#FAFCFA)] px-3">
                {view?.conversations?.length ? view.conversations.map(conversation => (
                  <article key={conversation.id} className="border-b border-[var(--ae-divider,#DCE3E5)] py-2 last:border-0">
                    {conversation.messages.map((message, index) => (
                      <p key={index} className="mb-1 text-xs">
                        <strong className="mr-1.5 text-[var(--ae-text-hi,#12233F)]">{message.name}</strong>
                        <span className="text-[var(--ae-text-2,#4A5C6E)]">{message.text}</span>
                      </p>
                    ))}
                  </article>
                )) : <Empty />}
              </div>
            </section>
          </div>
        </>
      )}
    </Modal>
  );
}
