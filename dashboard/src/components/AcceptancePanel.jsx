import { number } from "../api";
import { Badge, Empty, Panel } from "./ui";

export function AcceptancePanel({ acceptance, className = "col-span-full" }) {
  if (!acceptance?.configured) return null;
  const checks = acceptance.checks || [];
  const passed = checks.filter(check => check.passed).length;
  const progress = acceptance.progress || {};
  const fraction = Math.max(0, Math.min(1, Number(progress.fraction || 0)));
  const rumor = checks.find(check => check.id === "rumor_pilot")?.evidence || {};
  const shockTraces = checks.find(check => check.id === "shock_traces")?.evidence || {};
  const orchestration = acceptance.orchestration || {};
  const dollars = value => value === null || value === undefined ? "—" : `$${number(value, 2)}`;

  return (
    <Panel
      title="Acceptance evidence"
      eyebrow="Live progress · fail closed"
      className={className}
      action={<Badge tone={acceptance.passed ? "good" : "warn"}>{passed}/{checks.length} gates</Badge>}
    >
      <div className="grid gap-4 p-4 xl:grid-cols-[1fr_1.4fr_1.4fr]">
        <section>
          <div className="mb-1.5 flex justify-between text-xs">
            <span className="font-mono text-[10.5px] font-semibold uppercase tracking-wider text-[var(--ae-text-3,#526476)]">Run horizon</span>
            <span className="tabular font-mono text-xs font-semibold text-[var(--ae-text-hi,#12233F)]">
              {progress.completed_ticks || 0}/{progress.required_ticks || 0} days
            </span>
          </div>
          <div
            className="h-2 overflow-hidden rounded-[3px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-2,#E5ECE9)]"
            role="progressbar"
            aria-label="Acceptance run horizon"
            aria-valuemin="0"
            aria-valuemax="100"
            aria-valuenow={Math.round(fraction * 100)}
          >
            <div className="h-full bg-[var(--ae-pos,#6A8418)]" style={{ width: `${fraction * 100}%` }} />
          </div>

          <dl className="mt-4 grid grid-cols-2 gap-x-3 gap-y-2 text-xs">
            <dt className="text-[var(--ae-text-2,#4A5C6E)]">Actual spend</dt>
            <dd className="tabular font-mono font-semibold text-[var(--ae-text-hi,#12233F)]">{dollars(progress.actual_spend_usd)}</dd>
            <dt className="text-[var(--ae-text-2,#4A5C6E)]">Projected spend</dt>
            <dd className="tabular font-mono font-semibold text-[var(--ae-text-hi,#12233F)]">{dollars(progress.projected_spend_usd)}</dd>
            <dt className="text-[var(--ae-text-2,#4A5C6E)]">Efficiency target</dt>
            <dd className="tabular font-mono font-semibold text-[var(--ae-text-hi,#12233F)]">{dollars(progress.efficiency_target_usd)}</dd>
            <dt className="text-[var(--ae-text-2,#4A5C6E)]">Oracle samples</dt>
            <dd className="tabular font-mono font-semibold text-[var(--ae-text-hi,#12233F)]">{progress.oracle_latency_samples || 0}/{progress.oracle_min_latency_samples || 0}</dd>
            <dt className="text-[var(--ae-text-2,#4A5C6E)]">Orchestrator</dt>
            <dd>
              <Badge tone={orchestration.state === "invalid" ? "bad" : orchestration.authorized ? "good" : "warn"}>
                {orchestration.state || "not authorized"}
              </Badge>
            </dd>
            <dt className="text-[var(--ae-text-2,#4A5C6E)]">Next checkpoint</dt>
            <dd className="tabular font-mono text-[var(--ae-text-hi,#12233F)]">
              {orchestration.next_checkpoint ? `day ${orchestration.next_checkpoint.scheduled_tick}` : "—"}
            </dd>
          </dl>

          {orchestration.missed?.length > 0 && (
            <div className="mt-3 rounded-[3px] border border-[var(--ae-neg,#E44732)] bg-[var(--ae-wash-neg,#FCECE9)] p-2.5 text-xs font-medium text-[var(--ae-ink-neg,#8F1F12)]">
              Missed Oracle checkpoint at day {orchestration.missed[0].scheduled_tick}. This run cannot produce a clean receipt.
            </div>
          )}

          {rumor.exposed_agents > 0 && (
            <dl className="mt-4 grid grid-cols-2 gap-x-3 gap-y-2 border-t border-[var(--ae-divider,#DCE3E5)] pt-3 text-xs">
              <dt className="text-[var(--ae-text-2,#4A5C6E)]">Rumor exposed</dt>
              <dd className="tabular font-mono font-semibold text-[var(--ae-text-hi,#12233F)]">{rumor.exposed_agents}</dd>
              <dt className="text-[var(--ae-text-2,#4A5C6E)]">Relative trust drops</dt>
              <dd className="tabular font-mono font-semibold text-[var(--ae-text-hi,#12233F)]">{rumor.trust_drop_agents || 0} · {number(Number(rumor.trust_drop_share || 0) * 100, 1)}%</dd>
              <dt className="text-[var(--ae-text-2,#4A5C6E)]">Conversations</dt>
              <dd className="tabular font-mono font-semibold text-[var(--ae-text-hi,#12233F)]">{rumor.rumor_conversations_10_ticks || 0}</dd>
              <dt className="text-[var(--ae-text-2,#4A5C6E)]">Post-rumor outflow</dt>
              <dd className="tabular font-mono font-semibold text-[var(--ae-text-hi,#12233F)]">{dollars(Number(rumor.post_outflow_cents_10_ticks || 0) / 100)}</dd>
            </dl>
          )}
        </section>

        <section className="scrollbar max-h-56 overflow-y-auto pr-1">
          <div className="eyebrow mb-2">Acceptance gates</div>
          {checks.length ? (
            <div className="divide-y divide-[var(--ae-divider,#DCE3E5)] rounded-[3px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-1,#FAFCFA)]">
              {checks.map(check => (
                <article key={check.id} className="px-3 py-2">
                  <div className="flex items-start justify-between gap-3 text-xs">
                    <span className="text-[var(--ae-text,#263A53)]">{check.label}</span>
                    <Badge tone={check.passed ? "good" : "warn"}>{check.passed ? "passed" : "pending"}</Badge>
                  </div>
                  <div className="mt-1 font-mono text-[10px] text-[var(--ae-text-3,#526476)]">{check.id}</div>
                </article>
              ))}
            </div>
          ) : <Empty>No acceptance checks are configured.</Empty>}
        </section>

        <section className="scrollbar max-h-56 overflow-y-auto pr-1">
          <div className="eyebrow mb-2">Shock traces</div>
          {Object.keys(shockTraces).length ? (
            <div className="divide-y divide-[var(--ae-divider,#DCE3E5)] rounded-[3px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-1,#FAFCFA)]">
              {Object.entries(shockTraces).map(([kind, trace]) => (
                <article key={kind} className="flex items-center justify-between gap-3 px-3 py-2">
                  <div>
                    <div className="text-xs font-medium capitalize text-[var(--ae-text-hi,#12233F)]">{kind.replaceAll("_", " ")}</div>
                    <div className="mt-0.5 font-mono text-[10px] text-[var(--ae-text-3,#526476)]">
                      day {trace?.source?.tick ?? "—"} · {(trace?.downstream || []).length || (trace?.downstream ? 1 : 0)} downstream
                    </div>
                  </div>
                  <Badge tone={trace?.passed ? "good" : "warn"}>{trace?.passed ? "traced" : "pending"}</Badge>
                </article>
              ))}
            </div>
          ) : <Empty>Shock evidence appears after configured shocks fire.</Empty>}
        </section>
      </div>
    </Panel>
  );
}
