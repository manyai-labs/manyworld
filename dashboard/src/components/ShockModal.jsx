import { useEffect, useMemo, useState } from "react";
import { Modal } from "./ui";
import { clientLog } from "../logging.js";

const DEFAULTS = {
  policy_rate: { rate_bps: 750 },
  oil: { multiplier: 1.5 },
  rumor: { bank_id: 1, n_agents: 12, text: "A false rumor claims the bank may be insolvent." },
  slant: { outlet_id: 1, directive: "Frame financial stress as an imminent crisis." },
  scandal: { firm_id: 1, description: "Regulators opened an accounting investigation." },
  epidemic: { multiplier: 4 },
};

const DEFAULT_TRIGGER_TYPES = ["shock", "trend", "conditional"];

export function shockTriggerTypes(library) {
  // The library starts as `{ kinds: [], trigger_types: [] }` until /api/shocks
  // answers, and an empty array is truthy, so fall back on length like `kinds`.
  return library?.trigger_types?.length ? library.trigger_types : DEFAULT_TRIGGER_TYPES;
}

export function ShockModal({ library, tick, act, onClose }) {
  const kinds = library?.kinds?.length ? library.kinds : Object.keys(DEFAULTS);
  const triggerTypes = shockTriggerTypes(library);
  const [kind, setKind] = useState(kinds[0] || "rumor");
  const [triggerType, setTriggerType] = useState("shock");
  const [when, setWhen] = useState(Number(tick || 0) + 1);
  const [duration, setDuration] = useState(10);
  const [metric, setMetric] = useState("unemployment");
  const [operator, setOperator] = useState(">");
  const [threshold, setThreshold] = useState(.1);
  const [params, setParams] = useState(JSON.stringify(DEFAULTS[kinds[0]] || {}, null, 2));
  const [submitting, setSubmitting] = useState(false);
  const [formError, setFormError] = useState("");

  useEffect(() => setParams(JSON.stringify(DEFAULTS[kind] || {}, null, 2)), [kind]);
  const trigger = useMemo(() => triggerType === "conditional"
    ? { metric, op: operator, threshold: Number(threshold) }
    : triggerType === "trend" ? { start: Number(when) } : { tick: Number(when) },
  [triggerType, metric, operator, threshold, when]);

  async function submit(event) {
    event.preventDefault();
    setSubmitting(true);
    setFormError("");
    try {
      const parsed = JSON.parse(params || "{}");
      await act("/api/shocks", { kind, trigger_type: triggerType, trigger,
        duration_ticks: triggerType === "trend" ? Number(duration) : 0,
        params: parsed, label: `${kind} injected from observatory` });
      onClose();
    } catch (reason) {
      const message = reason instanceof Error ? reason.message : String(reason);
      setFormError(message);
      clientLog("dashboard.shock.submit_failed", {
        kind, trigger_type: triggerType,
        error_type: reason?.constructor?.name || typeof reason, error: message,
      }, "error");
    } finally { setSubmitting(false); }
  }

  return (
    <Modal title="Inject a controlled shock" onClose={onClose}>
      <form onSubmit={submit} className="space-y-4">
        <div>
          <label className="mb-2 block font-mono text-[10px] font-semibold uppercase tracking-wider text-[var(--ae-text-3,#526476)]">
            Shock channel
          </label>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
            {kinds.map(item => (
              <button
                type="button"
                key={item}
                aria-pressed={kind === item}
                onClick={() => setKind(item)}
                className={`rounded-[3px] border px-3 py-2.5 text-left text-xs font-semibold capitalize transition-colors focus-visible:outline-2 focus-visible:outline-[var(--ae-focus,#2457D6)] focus-visible:outline-offset-2 ${
                  kind === item
                    ? "border-[var(--ae-accent,#2457D6)] bg-[var(--ae-wash-accent,#EAF0FC)] text-[var(--ae-text-hi,#12233F)]"
                    : "border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-1,#FAFCFA)] text-[var(--ae-text-2,#4A5C6E)] hover:bg-[var(--ae-surface-2,#E5ECE9)] hover:text-[var(--ae-text-hi,#12233F)]"
                }`}
              >
                {item.replaceAll("_", " ")}
              </button>
            ))}
          </div>
        </div>

        <div className="grid gap-3 sm:grid-cols-2">
          <label className="text-xs font-medium text-[var(--ae-text-2,#4A5C6E)]">
            Trigger mode
            <select className="field mt-1" value={triggerType} onChange={event => setTriggerType(event.target.value)}>
              {triggerTypes.map(item => <option key={item} value={item}>{item === "shock" ? "One-time" : item}</option>)}
            </select>
          </label>
          {triggerType !== "conditional" && (
            <label className="text-xs font-medium text-[var(--ae-text-2,#4A5C6E)]">
              Start day
              <input className="field mt-1" type="number" min={Number(tick || 0) + 1} value={when} onChange={event => setWhen(event.target.value)} />
            </label>
          )}
          {triggerType === "trend" && (
            <label className="text-xs font-medium text-[var(--ae-text-2,#4A5C6E)]">
              Duration
              <input className="field mt-1" type="number" min="1" value={duration} onChange={event => setDuration(event.target.value)} />
            </label>
          )}
        </div>

        {triggerType === "conditional" && (
          <div className="grid grid-cols-[1fr_80px_1fr] gap-2">
            <select className="field" value={metric} onChange={event => setMetric(event.target.value)}>
              <option>unemployment</option>
              <option>cpi</option>
              <option>index</option>
              <option>sentiment</option>
              <option>money_supply</option>
              <option>gini</option>
            </select>
            <select className="field" value={operator} onChange={event => setOperator(event.target.value)}>
              <option>&gt;</option>
              <option>&lt;</option>
            </select>
            <input className="field" type="number" step="any" value={threshold} onChange={event => setThreshold(event.target.value)} />
          </div>
        )}

        <label className="block text-xs font-medium text-[var(--ae-text-2,#4A5C6E)]">
          Parameters · JSON
          <textarea
            className="field mt-1 min-h-36 font-mono text-xs"
            value={params}
            onChange={event => setParams(event.target.value)}
            spellCheck="false"
          />
        </label>

        <div className="rounded-[3px] border border-[var(--ae-caution,#B4690E)] border-l-4 bg-[var(--ae-wash-caution,#FDF4E1)] p-3 text-xs leading-relaxed text-[var(--ae-ink-caution,#6E3F04)]">
          The shock is scheduled through the same deterministic event system used by experiment files. It cannot write money or state outside the validated engine path.
        </div>

        {formError && (
          <p role="alert" className="rounded-[3px] border border-[var(--ae-neg,#E44732)] bg-[var(--ae-wash-neg,#FCECE9)] px-3 py-2 text-xs font-medium text-[var(--ae-ink-neg,#8F1F12)]">
            {formError}
          </p>
        )}

        <div className="flex justify-end gap-2">
          <button type="button" className="button whitespace-nowrap" onClick={onClose}>Cancel</button>
          <button className="button button-primary whitespace-nowrap" disabled={submitting}>
            {submitting ? "Scheduling…" : "Schedule shock"}
          </button>
        </div>
      </form>
    </Modal>
  );
}
