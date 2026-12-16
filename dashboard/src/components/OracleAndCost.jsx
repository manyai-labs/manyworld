import { useState } from "react";
import { number } from "../api";
import { calibrationView } from "../calibration.js";
import { clientLog } from "../logging.js";
import { Badge, Empty, Panel } from "./ui";

const SUGGESTIONS = [
  "What is the probability of a bank run within 30 ticks?",
  "Will unemployment exceed 10% within 30 ticks?",
  "Will the market index fall by 15% within 30 ticks?",
];

export function OraclePanel({ oracle, act, readOnly = false, className = "col-span-full xl:col-span-8" }) {
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState(null);
  const [asking, setAsking] = useState(false);
  const [error, setError] = useState("");
  const score = oracle?.scorecard || {};

  async function ask(event) {
    event.preventDefault();
    if (!question.trim()) return;
    setAsking(true);
    setAnswer(null);
    setError("");
    try { setAnswer(await act("/api/oracle/ask", { question: question.trim() })); }
    catch (reason) {
      const message = reason instanceof Error ? reason.message : String(reason);
      setError(message || "Oracle request failed.");
      clientLog("dashboard.oracle.failed", {
        error_type: reason?.constructor?.name || typeof reason,
        error: message,
      }, "error");
    }
    finally { setAsking(false); }
  }

  return (
    <Panel
      title="Ask the Oracle"
      eyebrow="Read-only · resolved · scored"
      className={className}
      action={<Badge tone={score.resolved ? "good" : "neutral"}>{score.resolved || 0} resolved</Badge>}
    >
      <div className="grid min-h-[330px] gap-0 md:grid-cols-[1fr_270px]">
        <div className="border-b border-[var(--ae-border-soft,#C8D0D3)] p-4 md:border-b-0 md:border-r">
          <div className="mb-4 min-h-32 rounded-[8px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-2,#E5ECE9)] p-4">
            {!answer ? (
              <p className="text-sm leading-relaxed text-[var(--ae-text-2,#4A5C6E)]">
                Ask a probability question. The Oracle must return drivers and a machine-checkable resolution rule; it cannot alter the simulation.
              </p>
            ) : answer.insufficient_data ? (
              <div>
                <Badge tone="warn">insufficient data</Badge>
                <p className="mt-3 text-sm text-[var(--ae-text,#263A53)]">{answer.reason}</p>
              </div>
            ) : (
              <div>
                <div className="flex items-end gap-3">
                  <span className="tabular text-4xl font-semibold text-[var(--ae-text-hi,#12233F)]">
                    {number(Number(answer.p) * 100, 1)}%
                  </span>
                  <span className="mb-1 font-mono text-[10px] font-semibold uppercase tracking-wider text-[var(--ae-text-3,#526476)]">
                    forecast
                  </span>
                </div>
                <p className="mt-3 text-sm leading-relaxed text-[var(--ae-text,#263A53)]">{answer.reasoning}</p>
                {answer.drivers?.length > 0 && (
                  <div className="mt-3 flex flex-wrap gap-1.5">
                    {answer.drivers.map(driver => (
                      <Badge key={String(driver)}>
                        {typeof driver === "string" ? driver : driver.name || JSON.stringify(driver)}
                      </Badge>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>

          {readOnly ? (
            <p className="rounded-[3px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-2,#E5ECE9)] p-3 text-xs text-[var(--ae-text-2,#4A5C6E)]">
              Hosted access exposes existing sanitized forecasts. New Oracle questions are disabled.
            </p>
          ) : (
            <>
              <form onSubmit={ask} className="flex flex-col gap-2 sm:flex-row">
                <label className="sr-only" htmlFor="oracle-question">Question for the Oracle</label>
                <input
                  id="oracle-question"
                  className="field flex-1"
                  value={question}
                  onChange={event => setQuestion(event.target.value)}
                  placeholder="Probability of a bank run within 30 ticks?"
                />
                <button className="button button-primary whitespace-nowrap" disabled={asking || !question.trim()}>
                  {asking ? "Analyzing…" : "Ask Oracle"}
                </button>
              </form>
              {error && (
                <p role="alert" className="mt-2 rounded-[3px] border border-[var(--ae-neg,#E44732)] bg-[var(--ae-wash-neg,#FCECE9)] p-3 text-xs font-medium text-[var(--ae-ink-neg,#8F1F12)]">
                  Oracle request failed: {error}
                </p>
              )}
              <div className="mt-2.5 flex flex-wrap gap-1.5">
                {SUGGESTIONS.map(suggestion => (
                  <button
                    type="button"
                    key={suggestion}
                    className="rounded-[3px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-2,#E5ECE9)] px-2.5 py-1 text-[11px] font-medium text-[var(--ae-text,#263A53)] transition-colors hover:border-[var(--ae-accent,#2457D6)] hover:text-[var(--ae-accent,#2457D6)] focus-visible:outline-2 focus-visible:outline-[var(--ae-focus,#2457D6)] focus-visible:outline-offset-2"
                    onClick={() => setQuestion(suggestion)}
                  >
                    {suggestion}
                  </button>
                ))}
              </div>
            </>
          )}
        </div>

        <div className="scrollbar max-h-[380px] overflow-y-auto bg-[var(--ae-surface-1,#FAFCFA)] p-4">
          <div className="mb-3 flex items-center justify-between gap-2">
            <span className="font-mono text-[10px] font-semibold uppercase tracking-wider text-[var(--ae-text-3,#526476)]">
              Forecast ledger
            </span>
            {score.mean_brier !== undefined && (
              <span className="tabular whitespace-nowrap rounded-[3px] border border-[var(--ae-cyan,#48AEB0)] bg-[var(--ae-wash-cyan,#E4F4F4)] px-2 py-0.5 font-mono text-[10.5px] font-semibold text-[var(--ae-ink-cyan,#134C4E)]">
                Brier {number(score.mean_brier, 3)}
              </span>
            )}
          </div>
          {oracle?.predictions?.length ? oracle.predictions.slice(0, 10).map(prediction => (
            <article key={prediction.id} className="border-t border-[var(--ae-divider,#DCE3E5)] py-3 first:border-0">
              <div className="flex items-center justify-between gap-3">
                <span className="tabular font-mono text-base font-semibold text-[var(--ae-text-hi,#12233F)]">
                  {prediction.p === null ? "—" : `${number(prediction.p * 100, 0)}%`}
                </span>
                <Badge tone={prediction.status === "resolved" ? "good" : prediction.status === "insufficient_data" ? "warn" : "neutral"}>
                  {prediction.status}
                </Badge>
              </div>
              <p className="mt-1 text-xs leading-relaxed text-[var(--ae-text,#263A53)]">{prediction.question}</p>
              <p className="mt-1 font-mono text-[10px] text-[var(--ae-text-3,#526476)]">
                asked d{prediction.asked_tick}{prediction.deadline_tick ? ` · resolves d${prediction.deadline_tick}` : ""}
              </p>
            </article>
          )) : <Empty>No predictions yet.</Empty>}
        </div>
      </div>
    </Panel>
  );
}

export function CalibrationPanel({ calibration }) {
  const [scope, setScope] = useState("run");
  const view = calibrationView(calibration?.[scope]);
  const errors = calibration?.errors || [];

  return (
    <Panel title="Oracle calibration" eyebrow="Reliability · resolution · uncertainty" className="col-span-full">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-2,#E5ECE9)] px-4 py-2.5">
        <div className="flex gap-1.5" role="group" aria-label="Calibration scope">
          <button type="button" className={`button whitespace-nowrap ${scope === "run" ? "button-primary" : ""}`} onClick={() => setScope("run")}>Current run</button>
          <button type="button" className={`button whitespace-nowrap ${scope === "all" ? "button-primary" : ""}`} onClick={() => setScope("all")}>All runs</button>
        </div>
        <div className="flex flex-wrap gap-1.5">
          <Badge tone={view.beatsNaive ? "good" : view.beatsNaive === false ? "warn" : "neutral"}>
            {view.beatsNaive === null ? "awaiting outcomes" : view.beatsNaive ? "beats p=0.5" : "below baseline"}
          </Badge>
          <Badge>{view.n} resolved</Badge>
          {view.runs !== null && <Badge>{view.runs} runs scanned</Badge>}
        </div>
      </div>
      {errors.length > 0 && (
        <div className="border-b border-[var(--ae-caution,#B4690E)] bg-[var(--ae-wash-caution,#FDF4E1)] px-4 py-2 text-xs text-[var(--ae-ink-caution,#6E3F04)]">
          Calibration refresh warning: {errors.join(" · ")}
        </div>
      )}
      {view.empty ? (
        <div className="p-5"><Empty>No resolved forecasts in this scope yet. Calibration appears after outcomes resolve.</Empty></div>
      ) : (
        <div className="grid gap-0 lg:grid-cols-[360px_1fr]">
          <div className="border-b border-[var(--ae-border-soft,#C8D0D3)] p-4 lg:border-b-0 lg:border-r">
            <svg viewBox="0 0 100 100" className="mx-auto aspect-square w-full max-w-[300px]" role="img" aria-label="Oracle forecast reliability curve">
              <rect
                x="0"
                y="0"
                width="100"
                height="100"
                rx="3"
                style={{ fill: "var(--ae-surface-2, #E5ECE9)", stroke: "var(--ae-border-soft, #C8D0D3)", strokeWidth: 0.8 }}
              />
              <line
                x1="0"
                y1="100"
                x2="100"
                y2="0"
                style={{ stroke: "var(--ae-border, #8FA0AA)", strokeWidth: 0.75 }}
                strokeDasharray="3 3"
              />
              {view.points.map(point => (
                <g key={point.label}>
                  <line
                    x1={point.forecast * 100}
                    y1="100"
                    x2={point.forecast * 100}
                    y2={(1 - point.observed) * 100}
                    style={{ stroke: "var(--ae-accent, #2457D6)", strokeOpacity: 0.35 }}
                  />
                  <circle
                    cx={point.forecast * 100}
                    cy={(1 - point.observed) * 100}
                    r={Math.min(5, 2 + Math.sqrt(point.n))}
                    style={{ fill: "var(--ae-accent, #2457D6)", stroke: "var(--ae-surface-1, #FAFCFA)", strokeWidth: 0.9 }}
                  />
                </g>
              ))}
              <text x="50" y="97" textAnchor="middle" style={{ fill: "var(--ae-text-3, #526476)", fontSize: "5px" }}>
                mean forecast probability
              </text>
              <text x="4" y="50" transform="rotate(-90 4 50)" textAnchor="middle" style={{ fill: "var(--ae-text-3, #526476)", fontSize: "5px" }}>
                observed frequency
              </text>
            </svg>
          </div>
          <div className="p-4">
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
              {[
                ["Brier", view.brier],
                ["Naive p=0.5", view.naiveBrier],
                ["Reliability", view.reliability],
                ["Resolution", view.resolution],
                ["Uncertainty", view.uncertainty],
                ["Base rate", view.baseRate],
              ].map(([label, value]) => (
                <div key={label} className="rounded-[3px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-2,#E5ECE9)] p-3">
                  <div className="font-mono text-[10px] font-semibold uppercase tracking-wider text-[var(--ae-text-3,#526476)]">{label}</div>
                  <div className="tabular mt-1 font-mono text-xl font-semibold text-[var(--ae-text-hi,#12233F)]">{number(value, 4)}</div>
                </div>
              ))}
            </div>
            <div className="mt-4 overflow-x-auto">
              <table className="w-full border-collapse text-left text-xs">
                <thead className="border-b border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-2,#E5ECE9)] font-mono text-[10px] uppercase tracking-wider text-[var(--ae-text-3,#526476)]">
                  <tr><th className="px-2.5 py-2">Bin</th><th className="px-2.5 py-2">Forecast</th><th className="px-2.5 py-2">Observed</th><th className="px-2.5 py-2">N</th></tr>
                </thead>
                <tbody>
                  {view.points.map(point => (
                    <tr key={point.label} className="border-t border-[var(--ae-divider,#DCE3E5)]">
                      <td className="px-2.5 py-2 text-[var(--ae-text-2,#4A5C6E)]">{point.label}</td>
                      <td className="tabular px-2.5 py-2 text-[var(--ae-text-hi,#12233F)]">{number(point.forecast, 3)}</td>
                      <td className="tabular px-2.5 py-2 text-[var(--ae-text-hi,#12233F)]">{number(point.observed, 3)}</td>
                      <td className="tabular px-2.5 py-2 text-[var(--ae-text-hi,#12233F)]">{point.n}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}
    </Panel>
  );
}

export function CostPanel({ cost, readiness, className = "col-span-full xl:col-span-4" }) {
  const providers = readiness?.providers || [];
  const totalSpend = Number(cost?.total_cost_usd ?? (cost?.by_model || []).reduce((acc, row) => acc + Number(row.cost_usd || 0), 0));
  const totalCalls = Number(cost?.total_calls ?? (cost?.by_model || []).reduce((acc, row) => acc + Number(row.calls || 0), 0));
  const spendCap = cost?.budget_usd != null ? Number(cost.budget_usd) : null;
  const spendPct = spendCap && spendCap > 0 ? Math.min(100, Math.round((totalSpend / spendCap) * 1000) / 10) : null;

  return (
    <Panel title="Provider operations" eyebrow="Readiness · calls · spend" className={className}>
      <div className="space-y-4 p-4">
        <div className="rounded-[3px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-2,#E5ECE9)] p-3">
          <div className="mb-2 flex items-center justify-between gap-2">
            <span className="font-mono text-[10px] font-semibold uppercase tracking-wider text-[var(--ae-text-3,#526476)]">
              Runtime readiness
            </span>
            <Badge tone={readiness?.ready ? "good" : "bad"}>
              {readiness?.ready ? readiness.mode : "not ready"}
            </Badge>
          </div>
          <div className="space-y-1.5">
            {providers.length ? providers.map(provider => (
              <div key={provider.name} className="flex items-center justify-between gap-2 text-xs">
                <span className="font-medium text-[var(--ae-text-hi,#12233F)]">{provider.name}</span>
                <span className="font-mono text-[11px] text-[var(--ae-text-2,#4A5C6E)]">
                  {provider.kind} · {provider.key_present ? "key present" : "no key required"}
                </span>
              </div>
            )) : (
              <p className="text-xs text-[var(--ae-text-2,#4A5C6E)]">
                Built-in scripted provider; no network key required.
              </p>
            )}
          </div>
        </div>

        <div>
          <div className="mb-1.5 flex items-baseline justify-between gap-2 text-xs">
            <span className="text-[var(--ae-text,#263A53)]">
              Session spend: <strong className="tabular font-mono text-[var(--ae-text-hi,#12233F)]">${number(totalSpend, 4)}</strong>
              {spendCap !== null ? <span className="text-[var(--ae-text-2,#4A5C6E)]"> / ${number(spendCap, 2)} cap</span> : null}
            </span>
            <span className="tabular font-mono text-[11px] text-[var(--ae-text-3,#526476)]">
              {spendPct !== null ? `${spendPct}%` : `${totalCalls} calls`}
            </span>
          </div>
          {spendPct !== null && (
            <div className="h-2 w-full overflow-hidden rounded-[3px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-2,#E5ECE9)]">
              <div className="h-full bg-[var(--ae-cyan,#48AEB0)]" style={{ width: `${spendPct}%` }} />
            </div>
          )}
        </div>

        <div>
          <h3 className="mb-2 font-mono text-[10px] font-semibold uppercase tracking-wider text-[var(--ae-text-3,#526476)]">By model</h3>
          {cost?.by_model?.length ? (
            <div className="divide-y divide-[var(--ae-divider,#DCE3E5)] rounded-[3px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-1,#FAFCFA)]">
              {cost.by_model.map(row => (
                <div key={row.model} className="grid grid-cols-[1fr_auto_auto] items-center gap-3 px-3 py-1.5 text-xs">
                  <span className="truncate font-mono text-[11.5px] font-medium text-[var(--ae-text-hi,#12233F)]">{row.model}</span>
                  <span className="tabular whitespace-nowrap font-mono text-[11px] text-[var(--ae-text-2,#4A5C6E)]">{row.calls} calls</span>
                  <span className="tabular whitespace-nowrap font-mono text-[11.5px] font-semibold text-[var(--ae-text-hi,#12233F)]">${number(row.cost_usd || 0, 4)}</span>
                </div>
              ))}
            </div>
          ) : <Empty>No provider calls recorded.</Empty>}
        </div>

        <div>
          <h3 className="mb-2 font-mono text-[10px] font-semibold uppercase tracking-wider text-[var(--ae-text-3,#526476)]">By purpose</h3>
          <div className="flex flex-wrap gap-1.5">
            {cost?.by_purpose?.map(row => <Badge key={row.purpose}>{row.purpose} · {row.calls}</Badge>)}
          </div>
        </div>

        <div>
          <h3 className="mb-2 font-mono text-[10px] font-semibold uppercase tracking-wider text-[var(--ae-text-3,#526476)]">Top agents</h3>
          {cost?.by_agent?.length ? (
            <div className="divide-y divide-[var(--ae-divider,#DCE3E5)] rounded-[3px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-1,#FAFCFA)]">
              {cost.by_agent.slice(0, 6).map((row, index) => (
                <div key={`${row.agent_id ?? "shared"}-${row.role}-${index}`} className="grid grid-cols-[1fr_auto_auto] items-center gap-3 px-3 py-1.5 text-xs">
                  <span className="truncate text-[var(--ae-text-hi,#12233F)]">
                    {row.agent_name}
                    <small className="ml-1.5 font-mono text-[10px] text-[var(--ae-text-3,#526476)]">{row.role}</small>
                  </span>
                  <span className="tabular whitespace-nowrap font-mono text-[11px] text-[var(--ae-text-2,#4A5C6E)]">{row.calls}</span>
                  <span className="tabular whitespace-nowrap font-mono text-[11.5px] font-semibold text-[var(--ae-text-hi,#12233F)]">${number(row.cost_usd || 0, 4)}</span>
                </div>
              ))}
            </div>
          ) : <Empty>No agent-level costs recorded.</Empty>}
        </div>
      </div>
    </Panel>
  );
}
