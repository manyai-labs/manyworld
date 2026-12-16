import { Link, useSearchParams } from "react-router";
import {
  formatRuleBounds,
  formatRuleValue,
  normalizePoliticsLawWorkspace,
} from "./politicsLawWorkspaceModel.js";
import { organizationWorkspaceUrl, workspaceUrl } from "./workspaceRouteState.js";
import {
  WorkspaceHeader,
  WorkspaceState,
  WorkspaceTable,
  useWorkspaceProjection,
} from "./workspaceShared";

type EvidenceRow = { id: number; [key: string]: unknown };
type RuleRevisionMarker = {
  id: string;
  tick: number;
  kind: "enacted" | "effective" | string;
  pack_name: string;
  rule_key: string;
  revision_key: string;
  bill_id?: number | null;
  effective_lag_ticks: number;
  effective_tick: number;
  summary: string;
  causal_event_id?: number | null;
  revision_sha256?: string;
};
type GovernableParameterRow = {
  id?: number;
  rule_key: string;
  pack_name: string;
  value_type: string;
  default_value: unknown;
  min_value?: number | null;
  max_value?: number | null;
  max_step_delta?: number | null;
  min_effective_lag_ticks: number;
  conservation_safe: boolean;
  conservation_invariant: string;
  unit?: string;
  description?: string;
};
type PoliticsLawProjection = {
  politics?: { enabled?: boolean; institutional_actions_enabled?: boolean };
  legal?: { enabled?: boolean };
  constitutional_sandbox_enabled?: boolean;
  bills?: EvidenceRow[]; bill_versions?: EvidenceRow[]; votes?: EvidenceRow[];
  rules?: EvidenceRow[]; rule_revisions?: EvidenceRow[];
  rule_revision_markers?: RuleRevisionMarker[];
  governable_parameters?: GovernableParameterRow[];
  lobbying?: EvidenceRow[]; contracts?: EvidenceRow[];
  obligations?: EvidenceRow[]; matters?: EvidenceRow[]; mergers?: EvidenceRow[];
  merger_reviews?: EvidenceRow[];
};
type View = "legislation" | "constitutional" | "lobbying" | "legal" | "mergers";
type ReliefRow = EvidenceRow & { visibility: string; award: EvidenceRow | null; estate_reserve: EvidenceRow | null };

function text(value: unknown, fallback = "—") {
  return value === null || value === undefined || value === "" ? fallback : String(value).replaceAll("_", " ");
}

function tick(value: unknown) {
  return Number.isFinite(value) ? `Tick ${value}` : "—";
}

function amount(cents: unknown, currency: unknown) {
  return Number.isFinite(cents) ? `${(Number(cents) / 100).toFixed(2)} ${text(currency, "currency not exposed")}` : "—";
}

function shortSha(value: unknown) {
  const s = typeof value === "string" ? value.trim() : "";
  return s ? s.slice(0, 10) : "—";
}

function lawPillTone(value: unknown) {
  const s = String(value || "").toLowerCase();
  if (["enacted", "active", "executed", "approved", "disclosed", "yes", "regime active"].includes(s)) {
    return { background: "var(--ae-wash-pos, #EDF5D1)", color: "var(--ae-ink-pos, #12233F)", borderColor: "var(--ae-pos, #6A8418)" };
  }
  if (["rejected", "failed", "blocked", "no", "undisclosed", "breach"].includes(s)) {
    return { background: "var(--ae-wash-neg, #FCECE9)", color: "var(--ae-ink-neg, #8F1F12)", borderColor: "var(--ae-neg, #E44732)" };
  }
  if (["pending", "under_review", "filed", "introduced", "review"].includes(s)) {
    return { background: "var(--ae-wash-caution, #FDF4E1)", color: "var(--ae-ink-caution, #6E3F04)", borderColor: "var(--ae-caution, #B4690E)" };
  }
  return { background: "var(--ae-surface-2, #E5ECE9)", color: "var(--ae-text-2, #4A5C6E)", borderColor: "var(--ae-border-soft, #C8D0D3)" };
}

function LawPill({ value, tone }: { value: unknown; tone?: { background: string; color: string; borderColor: string } }) {
  const style = tone || lawPillTone(value);
  return <span
    className="cw-pill"
    style={{
      display: "inline-flex",
      alignItems: "center",
      padding: "2px 7px",
      borderRadius: "3px",
      borderWidth: "1px",
      borderStyle: "solid",
      borderColor: style.borderColor,
      background: style.background,
      color: style.color,
      fontFamily: "var(--ae-font-mono)",
      fontSize: "10px",
      fontWeight: 600,
      letterSpacing: "0.05em",
      textTransform: "uppercase",
      whiteSpace: "nowrap",
    }}
  >{text(value)}</span>;
}

const LAW_CARD_STYLE = {
  padding: 0,
  background: "var(--ae-surface-1, #FAFCFA)",
  border: "1px solid var(--ae-border-soft, #C8D0D3)",
  borderRadius: "8px",
  overflow: "hidden",
} as const;

const LAW_CARD_HEAD_STYLE = {
  display: "flex",
  alignItems: "center",
  justifyContent: "space-between",
  gap: "10px",
  padding: "10px 14px",
  margin: 0,
  background: "var(--ae-surface-2, #E5ECE9)",
  borderBottom: "1px solid var(--ae-border-soft, #C8D0D3)",
} as const;

const LAW_CAUTION_STYLE = {
  margin: 0,
  padding: "8px 12px",
  borderRadius: "4px",
  border: "1px solid var(--ae-caution, #B4690E)",
  background: "var(--ae-wash-caution, #FDF4E1)",
  color: "var(--ae-ink-caution, #6E3F04)",
  fontSize: "12px",
} as const;

export function PoliticsLawWorkspace() {
  const projection = useWorkspaceProjection<PoliticsLawProjection>("workspace.politics-law", "/api/v2/workspaces/politics-law");
  const [searchParams, setSearchParams] = useSearchParams();
  const model = normalizePoliticsLawWorkspace(projection.data || {});
  const requested = searchParams.get("view");
  const fallback: View = model.configuration.politicsEnabled
    ? "legislation"
    : model.constitutionalSandboxEnabled
      ? "constitutional"
      : model.configuration.legalEnabled
        ? "legal"
        : "legislation";
  const view: View = ["legislation", "constitutional", "lobbying", "legal", "mergers"].includes(String(requested))
    ? requested as View
    : fallback;
  const choose = (nextView: View) => {
    setSearchParams(current => {
      const next = new URLSearchParams(current);
      if (nextView === fallback) next.delete("view");
      else next.set("view", nextView);
      return next;
    });
  };
  const organizationUrl = (id: unknown) => organizationWorkspaceUrl(
    projection.runId, "firm", id, projection.observerState,
  );
  const eventInvestigationUrl = (eventId: unknown) => (
    Number.isFinite(Number(eventId)) && Number(eventId) > 0
      ? workspaceUrl(projection.runId, "investigations", projection.observerState, { event: Number(eventId) })
      : null
  );

  const markers = model.ruleRevisionMarkers as RuleRevisionMarker[];
  const registryRows = (model.governableParameters as GovernableParameterRow[]).map((param, idx) => ({
    ...param,
    id: idx + 1,
  }));

  const timelineSection = (
    <section
      className="cw-card world-os-workspace-card world-os-constitutional-timeline"
      aria-label="Rule revision timeline markers"
      style={LAW_CARD_STYLE}
    >
      <header style={LAW_CARD_HEAD_STYLE}>
        <div>
          <p className="world-os-kicker" style={{ margin: 0, color: "var(--ae-text-3, #526476)" }}>Constitutional Sandbox</p>
          <h3 style={{ margin: "2px 0 0", color: "var(--ae-text-hi, #12233F)" }}>Rule revision timeline</h3>
        </div>
        <LawPill value={`${markers.length} ${markers.length === 1 ? "marker" : "markers"}`} />
      </header>
      <div style={{ padding: "12px 14px" }}>
        {markers.length === 0 ? (
          <p className="world-os-timeline-empty" style={{ margin: 0, fontSize: "12px", lineHeight: 1.5, color: "var(--ae-text-2, #4A5C6E)" }}>
            No constitutional rule revisions have been enacted at this tick. Enacted bills and
            bounded regime shifts appear here with their exact effective lag and causal trace.
          </p>
        ) : (
          <ol className="world-os-timeline-track" style={{ margin: 0, padding: 0, listStyle: "none", display: "grid", gap: "10px" }}>
            {markers.map(marker => {
              const traceHref = eventInvestigationUrl(marker.causal_event_id);
              const isEffective = marker.kind === "effective";
              return (
                <li
                  key={marker.id}
                  className="world-os-timeline-marker"
                  data-kind={isEffective ? "effective" : "enacted"}
                  style={{
                    padding: "10px 12px",
                    borderRadius: "4px",
                    border: "1px solid var(--ae-border-soft, #C8D0D3)",
                    borderLeft: `3px solid ${isEffective ? "var(--ae-pos, #6A8418)" : "var(--ae-accent, #2457D6)"}`,
                    background: "var(--ae-surface-3, #F3F6F4)",
                    display: "grid",
                    gap: "6px",
                  }}
                >
                  <div className="world-os-timeline-marker-head" style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: "8px" }}>
                    <span style={{ fontFamily: "var(--ae-font-mono)", fontSize: "11px", fontWeight: 700, color: "var(--ae-text-hi, #12233F)" }}>{tick(marker.tick)}</span>
                    <LawPill
                      value={isEffective ? "Regime active" : "Enacted"}
                      tone={isEffective
                        ? { background: "var(--ae-wash-pos, #EDF5D1)", color: "var(--ae-ink-pos, #12233F)", borderColor: "var(--ae-pos, #6A8418)" }
                        : { background: "var(--ae-wash-accent, #EAF0FC)", color: "var(--ae-accent, #2457D6)", borderColor: "var(--ae-accent, #2457D6)" }}
                    />
                    <LawPill value={marker.pack_name} />
                  </div>
                  <p className="world-os-timeline-summary" style={{ margin: 0, fontSize: "13px", color: "var(--ae-text-hi, #12233F)" }}>{marker.summary}</p>
                  <div className="world-os-timeline-meta" style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: "10px", fontFamily: "var(--ae-font-mono)", fontSize: "11px", color: "var(--ae-text-2, #4A5C6E)" }}>
                    <span>
                      +{marker.effective_lag_ticks}t lag · Effective {tick(marker.effective_tick)}
                    </span>
                    <code className="world-os-sha-code" style={{ color: "var(--ae-text-3, #526476)" }}>sha256:{shortSha(marker.revision_sha256)}</code>
                    {traceHref && (
                      <Link to={traceHref} className="world-os-timeline-trace" style={{ color: "var(--ae-accent, #2457D6)", fontWeight: 600, textDecoration: "underline" }}>
                        Trace causal chain ↗
                      </Link>
                    )}
                  </div>
                </li>
              );
            })}
          </ol>
        )}
      </div>
    </section>
  );

  return <section
    className="world-os-politics-law-workspace"
    style={{ display: "grid", gap: "12px", color: "var(--ae-text, #263A53)" }}
  >
    <WorkspaceHeader title="Politics & Law" kicker="Institutional record spine"
      sourceLabel="Politics and law committed projection" envelope={projection.envelope} />
    <WorkspaceState loading={projection.loading} error={projection.error}>
      <dl
        className="cw-kpi-strip"
        aria-label="Politics and law summary"
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(120px, 1fr))",
          gap: "1px",
          margin: 0,
          background: "var(--ae-border-soft, #C8D0D3)",
          border: "1px solid var(--ae-border-soft, #C8D0D3)",
          borderRadius: "8px",
          overflow: "hidden",
        }}
      >
        {[
          ["Bills", model.bills.length],
          ["Rules", model.rules.length],
          ["Rule revisions", model.ruleRevisions.length],
          ["Contracts", model.contracts.length],
          ["Legal matters", model.matters.length],
          ["Mergers", model.mergers.length],
        ].map(([term, val]) => (
          <div key={String(term)} style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px", padding: "9px 12px", background: "var(--ae-surface-2, #E5ECE9)" }}>
            <dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", fontWeight: 600, letterSpacing: "0.08em", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}>{term}</dt>
            <dd style={{ margin: 0, fontFamily: "var(--ae-font-mono)", fontSize: "14px", fontWeight: 700, fontVariantNumeric: "tabular-nums", color: "var(--ae-text-hi, #12233F)" }}>{val}</dd>
          </div>
        ))}
      </dl>

      {(!model.configuration.politicsEnabled || !model.configuration.institutionalActionsEnabled || !model.configuration.legalEnabled) && (
        <div className="world-os-institution-state" style={{ display: "flex", flexWrap: "wrap", gap: "8px" }}>
          {!model.configuration.politicsEnabled && !model.constitutionalSandboxEnabled && (
            <p className="world-os-disabled-callout" style={LAW_CAUTION_STYLE}>Politics is configured disabled; retained political rows are not shown.</p>
          )}
          {model.configuration.politicsEnabled && !model.configuration.institutionalActionsEnabled && (
            <p className="world-os-disabled-callout" style={LAW_CAUTION_STYLE}>Institutional political actions are configured disabled.</p>
          )}
          {!model.configuration.legalEnabled && (
            <p className="world-os-disabled-callout" style={LAW_CAUTION_STYLE}>Legal systems are configured disabled; retained legal rows are not shown.</p>
          )}
        </div>
      )}

      <div
        className="cw-tabs"
        role="group"
        aria-label="Institutional evidence view"
        style={{
          display: "inline-flex",
          flexWrap: "wrap",
          gap: "2px",
          padding: "2px",
          width: "max-content",
          maxWidth: "100%",
          borderRadius: "3px",
          border: "1px solid var(--ae-border-soft, #C8D0D3)",
          background: "var(--ae-surface-2, #E5ECE9)",
        }}
      >
        {(["legislation", "constitutional", "lobbying", "legal", "mergers"] as View[]).map(item => {
          const active = view === item;
          return (
            <button
              type="button"
              key={item}
              aria-pressed={active}
              onClick={() => choose(item)}
              style={{
                minHeight: "34px",
                padding: "0 12px",
                borderRadius: "3px",
                border: "none",
                background: active ? "var(--ae-accent, #2457D6)" : "transparent",
                color: active ? "var(--ae-accent-ink, #FAFCFA)" : "var(--ae-text-2, #4A5C6E)",
                fontSize: "12px",
                fontWeight: active ? 700 : 600,
                whiteSpace: "nowrap",
                cursor: "pointer",
              }}
            >
              {item === "mergers"
                ? "M&A"
                : item === "constitutional"
                  ? `Constitutional${model.ruleRevisions.length ? ` (${model.ruleRevisions.length})` : ""}`
                  : text(item)}
            </button>
          );
        })}
      </div>

      {view === "legislation" && <div className="world-os-politics-stack" style={{ display: "grid", gap: "12px" }}>
        {markers.length > 0 && timelineSection}
        <article className="cw-card world-os-workspace-card" style={LAW_CARD_STYLE}>
          <header style={LAW_CARD_HEAD_STYLE}><div><p className="world-os-kicker" style={{ margin: 0, color: "var(--ae-text-3, #526476)" }}>Legislative lifecycle</p><h3 style={{ margin: "2px 0 0", color: "var(--ae-text-hi, #12233F)" }}>Bills</h3></div></header>
          <div style={{ padding: "10px 12px" }}>
            <WorkspaceTable caption="Bills" rows={model.bills as EvidenceRow[]} empty={model.configuration.politicsEnabled ? "No bills are committed at this tick." : "Politics is disabled for this run."} columns={[
              { key: "title", label: "Bill", render: row => text(row.title, `Bill ${row.id}`) },
              { key: "chamber", label: "Origin", render: row => text(row.origin_chamber) },
              { key: "version", label: "Version", render: row => <span style={{ fontFamily: "var(--ae-font-mono)" }}>{text(row.current_version)}</span> },
              { key: "status", label: "Status", render: row => <LawPill value={row.status} /> },
              { key: "tick", label: "Introduced", render: row => <span style={{ fontFamily: "var(--ae-font-mono)" }}>{tick(row.introduced_tick)}</span> },
            ]} />
          </div>
        </article>
        <div className="world-os-politics-grid">
          <article className="cw-card world-os-workspace-card" style={LAW_CARD_STYLE}>
            <header style={LAW_CARD_HEAD_STYLE}><div><p className="world-os-kicker" style={{ margin: 0, color: "var(--ae-text-3, #526476)" }}>Recorded choices</p><h3 style={{ margin: "2px 0 0", color: "var(--ae-text-hi, #12233F)" }}>Votes</h3></div></header>
            <div style={{ padding: "10px 12px" }}>
              <WorkspaceTable caption="Legislative votes" rows={model.votes as EvidenceRow[]} empty="No votes are committed at this tick." columns={[
                { key: "tick", label: "Tick", render: row => <span style={{ fontFamily: "var(--ae-font-mono)" }}>{text(row.tick)}</span> }, { key: "bill", label: "Bill", render: row => <span style={{ fontFamily: "var(--ae-font-mono)" }}>{text(row.bill_id)}</span> },
                { key: "stage", label: "Stage", render: row => text(row.stage) }, { key: "vote", label: "Vote", render: row => <LawPill value={row.vote} /> },
              ]} />
            </div>
          </article>
          <article className="cw-card world-os-workspace-card" style={LAW_CARD_STYLE}>
            <header style={LAW_CARD_HEAD_STYLE}><div><p className="world-os-kicker" style={{ margin: 0, color: "var(--ae-text-3, #526476)" }}>Effective policy</p><h3 style={{ margin: "2px 0 0", color: "var(--ae-text-hi, #12233F)" }}>Rules</h3></div></header>
            <div style={{ padding: "10px 12px" }}>
              <WorkspaceTable caption="Policy rules" rows={model.rules as EvidenceRow[]} empty="No rules are enacted at this tick." columns={[
                { key: "rule", label: "Rule", render: row => <code>{text(row.rule_key)}</code> }, { key: "status", label: "Status", render: row => <LawPill value={row.status} /> },
                { key: "enacted", label: "Enacted", render: row => <span style={{ fontFamily: "var(--ae-font-mono)" }}>{tick(row.enacted_tick)}</span> }, { key: "effective", label: "Effective", render: row => <span style={{ fontFamily: "var(--ae-font-mono)" }}>{tick(row.effective_tick)}</span> },
              ]} />
            </div>
          </article>
        </div>
      </div>}

      {view === "constitutional" && <div className="world-os-politics-stack" style={{ display: "grid", gap: "12px" }}>
        {timelineSection}
        <article className="cw-card world-os-workspace-card" style={LAW_CARD_STYLE}>
          <header style={LAW_CARD_HEAD_STYLE}>
            <div>
              <p className="world-os-kicker" style={{ margin: 0, color: "var(--ae-text-3, #526476)" }}>Immutable provenance ledger</p>
              <h3 style={{ margin: "2px 0 0", color: "var(--ae-text-hi, #12233F)" }}>Constitutional rule revisions</h3>
            </div>
          </header>
          <div style={{ padding: "10px 12px" }}>
            <WorkspaceTable
              caption="Constitutional rule revisions"
              rows={model.ruleRevisions as EvidenceRow[]}
              empty="No constitutional rule revisions are enacted at this tick."
              columns={[
                {
                  key: "revision",
                  label: "Revision",
                  render: row => (
                    <span className="world-os-revision-cell" title={String(row.revision_key ?? `rev-${row.id}`)}>
                      <code>#{String(row.id)}</code>{" "}
                      <code className="world-os-sha-code">{shortSha(row.revision_sha256)}</code>
                    </span>
                  ),
                },
                { key: "pack", label: "Domain Pack", render: row => <LawPill value={row.pack_name} /> },
                { key: "rule", label: "Parameter", render: row => <code>{String(row.rule_key ?? "—")}</code> },
                {
                  key: "shift",
                  label: "Shift",
                  render: row => <span style={{ fontFamily: "var(--ae-font-mono)" }}>{`${formatRuleValue(row.previous_value)} → ${formatRuleValue(row.new_value)}`}</span>,
                },
                {
                  key: "lag",
                  label: "Enacted / Effective",
                  render: row => <span style={{ fontFamily: "var(--ae-font-mono)" }}>{`${tick(row.enacted_tick)} (+${row.effective_lag_ticks ?? "?"}t) → ${tick(row.effective_tick)}`}</span>,
                },
                { key: "status", label: "Status", render: row => <LawPill value={row.status} /> },
                {
                  key: "guardrails",
                  label: "Guardrails",
                  render: row => <LawPill
                    value={row.conservation_checked && row.bounds_checked ? "Bounds & zero-sum OK" : "Pending"}
                    tone={row.conservation_checked && row.bounds_checked
                      ? { background: "var(--ae-wash-pos, #EDF5D1)", color: "var(--ae-ink-pos, #12233F)", borderColor: "var(--ae-pos, #6A8418)" }
                      : { background: "var(--ae-wash-caution, #FDF4E1)", color: "var(--ae-ink-caution, #6E3F04)", borderColor: "var(--ae-caution, #B4690E)" }}
                  />,
                },
                {
                  key: "provenance",
                  label: "Causal provenance",
                  render: row => {
                    const targetEvent = row.applied_event_id ?? row.enacted_event_id ?? row.vote_event_id ?? row.introduced_event_id;
                    const href = eventInvestigationUrl(targetEvent);
                    const unsealedIds = Array.isArray(row.lobbying_message_ids) ? row.lobbying_message_ids : [];
                    const sealedCount = Number(row.sealed_lobbying_count ?? 0);
                    return (
                      <span className="world-os-provenance-links" style={{ display: "inline-flex", alignItems: "center", gap: "6px" }}>
                        {href ? <Link to={href} style={{ color: "var(--ae-accent, #2457D6)", fontWeight: 600 }}>Event #{String(targetEvent)} ↗</Link> : <span>—</span>}
                        {unsealedIds.length > 0 && (
                          <LawPill value={`${unsealedIds.length} unsealed DM`} tone={{ background: "var(--ae-wash-cyan, #E4F4F4)", color: "var(--ae-ink-cyan, #134C4E)", borderColor: "var(--ae-cyan, #48AEB0)" }} />
                        )}
                        {sealedCount > 0 && (
                          <LawPill value={`${sealedCount} sealed DM`} tone={{ background: "var(--ae-wash-caution, #FDF4E1)", color: "var(--ae-ink-caution, #6E3F04)", borderColor: "var(--ae-caution, #B4690E)" }} />
                        )}
                      </span>
                    );
                  },
                },
              ]}
            />
          </div>
        </article>
        <article className="cw-card world-os-workspace-card" style={LAW_CARD_STYLE}>
          <header style={LAW_CARD_HEAD_STYLE}>
            <div>
              <p className="world-os-kicker" style={{ margin: 0, color: "var(--ae-text-3, #526476)" }}>Declarative fail-closed guardrails</p>
              <h3 style={{ margin: "2px 0 0", color: "var(--ae-text-hi, #12233F)" }}>Governable parameter registry</h3>
            </div>
            <LawPill value={`${registryRows.length} parameters`} />
          </header>
          <div style={{ padding: "10px 12px" }}>
            <WorkspaceTable
              caption="Governable parameter registry"
              rows={registryRows as unknown as EvidenceRow[]}
              empty="Governable parameter registry metadata is unavailable for this run."
              columns={[
                { key: "pack", label: "Domain Pack", render: row => <LawPill value={row.pack_name} /> },
                { key: "key", label: "Rule key", render: row => <code>{String(row.rule_key ?? "—")}</code> },
                { key: "type", label: "Type", render: row => String(row.value_type ?? "—") },
                { key: "default", label: "Default", render: row => <span style={{ fontFamily: "var(--ae-font-mono)" }}>{formatRuleValue(row.default_value)}</span> },
                { key: "bounds", label: "Constitutional bounds", render: row => <span style={{ fontFamily: "var(--ae-font-mono)" }}>{formatRuleBounds(row)}</span> },
                { key: "lag", label: "Min lag", render: row => <span style={{ fontFamily: "var(--ae-font-mono)" }}>{`+${row.min_effective_lag_ticks ?? 1}t`}</span> },
                {
                  key: "invariant",
                  label: "Conservation invariant",
                  render: row => <span className="world-os-invariant-text">{String(row.conservation_invariant ?? "—")}</span>,
                },
              ]}
            />
          </div>
        </article>
      </div>}

      {view === "lobbying" && <article className="cw-card world-os-workspace-card" style={LAW_CARD_STYLE}>
        <header style={LAW_CARD_HEAD_STYLE}><div><p className="world-os-kicker" style={{ margin: 0, color: "var(--ae-text-3, #526476)" }}>Influence disclosures</p><h3 style={{ margin: "2px 0 0", color: "var(--ae-text-hi, #12233F)" }}>Lobbying</h3></div></header>
        <div style={{ padding: "10px 12px" }}>
          <WorkspaceTable caption="Lobbying records" rows={model.lobbying as unknown as EvidenceRow[]} empty={model.configuration.politicsEnabled ? "No lobbying is committed at this tick." : "Politics is disabled for this run."} columns={[
            { key: "tick", label: "Tick", render: row => <span style={{ fontFamily: "var(--ae-font-mono)" }}>{text(row.tick)}</span> }, { key: "bill", label: "Bill", render: row => <span style={{ fontFamily: "var(--ae-font-mono)" }}>{text(row.bill_id)}</span> },
            { key: "sponsor", label: "Sponsor", render: row => `${text(row.sponsor_type)} ${text(row.sponsor_id)}` },
            { key: "position", label: "Position", render: row => text(row.position) },
            { key: "amount", label: "Amount (cents)", render: row => <span style={{ fontFamily: "var(--ae-font-mono)" }}>{Number.isFinite(row.amount_cents) ? `${row.amount_cents} cents` : "—"}</span> },
            { key: "disclosure", label: "Disclosure", render: row => <LawPill value={row.disclosure_state} /> },
          ]} />
        </div>
      </article>}

      {view === "legal" && <div className="world-os-politics-stack" style={{ display: "grid", gap: "12px" }}>
        <article className="cw-card world-os-workspace-card" style={LAW_CARD_STYLE}>
          <header style={LAW_CARD_HEAD_STYLE}><div><p className="world-os-kicker" style={{ margin: 0, color: "var(--ae-text-3, #526476)" }}>Public agreements</p><h3 style={{ margin: "2px 0 0", color: "var(--ae-text-hi, #12233F)" }}>Contracts</h3></div></header>
          <div style={{ padding: "10px 12px" }}>
            <WorkspaceTable caption="Contracts" rows={model.contracts as EvidenceRow[]} empty={model.configuration.legalEnabled ? "No contracts are offered at this tick." : "Legal systems are disabled for this run."} columns={[
              { key: "title", label: "Contract", render: row => text(row.title, `Contract ${row.id}`) }, { key: "type", label: "Type", render: row => text(row.contract_type) },
              { key: "jurisdiction", label: "Jurisdiction", render: row => text(row.jurisdiction) }, { key: "status", label: "Status", render: row => <LawPill value={row.status} /> },
            ]} />
          </div>
        </article>
        <div className="world-os-politics-grid">
          <article className="cw-card world-os-workspace-card" style={LAW_CARD_STYLE}>
            <header style={LAW_CARD_HEAD_STYLE}><div><p className="world-os-kicker" style={{ margin: 0, color: "var(--ae-text-3, #526476)" }}>Duties</p><h3 style={{ margin: "2px 0 0", color: "var(--ae-text-hi, #12233F)" }}>Obligations</h3></div></header>
            <div style={{ padding: "10px 12px" }}>
              <WorkspaceTable caption="Obligations" rows={model.obligations as EvidenceRow[]} empty="No obligations are present at this tick." columns={[
                { key: "contract", label: "Contract", render: row => <span style={{ fontFamily: "var(--ae-font-mono)" }}>{text(row.contract_id)}</span> }, { key: "type", label: "Type", render: row => text(row.obligation_type) },
                { key: "due", label: "Due", render: row => <span style={{ fontFamily: "var(--ae-font-mono)" }}>{tick(row.due_tick)}</span> }, { key: "amount", label: "Amount", render: row => <span style={{ fontFamily: "var(--ae-font-mono)" }}>{amount(row.amount_cents, row.currency_code)}</span> },
                { key: "status", label: "Status", render: row => <LawPill value={row.status} /> },
              ]} />
            </div>
          </article>
          <article className="cw-card world-os-workspace-card" style={LAW_CARD_STYLE}>
            <header style={LAW_CARD_HEAD_STYLE}><div><p className="world-os-kicker" style={{ margin: 0, color: "var(--ae-text-3, #526476)" }}>Cases</p><h3 style={{ margin: "2px 0 0", color: "var(--ae-text-hi, #12233F)" }}>Legal matters</h3></div></header>
            <div style={{ padding: "10px 12px" }}>
              <WorkspaceTable caption="Legal matters" rows={model.matters as EvidenceRow[]} empty="No matters are filed at this tick." columns={[
                { key: "type", label: "Matter", render: row => text(row.matter_type) }, { key: "claim", label: "Claim", render: row => text(row.claim_type) },
                { key: "venue", label: "Venue", render: row => text(row.venue) }, { key: "status", label: "Status", render: row => <LawPill value={row.status} /> },
                { key: "filed", label: "Filed", render: row => <span style={{ fontFamily: "var(--ae-font-mono)" }}>{tick(row.filed_tick)}</span> },
              ]} />
            </div>
          </article>
        </div>
      </div>}

      {view === "legal" && <section className="cw-card world-os-workspace-card world-os-legal-money" aria-label="Payments and estate reserves" style={LAW_CARD_STYLE}>
        <header style={LAW_CARD_HEAD_STYLE}><div><p className="world-os-kicker" style={{ margin: 0, color: "var(--ae-text-3, #526476)" }}>Cash at the selected day</p><h3 style={{ margin: "2px 0 0", color: "var(--ae-text-hi, #12233F)" }}>Payments and estate reserves</h3></div></header>
        <div style={{ padding: "12px 14px", display: "grid", gap: "10px" }}>
          <p style={{ margin: 0, fontSize: "12px", color: "var(--ae-text-2, #4A5C6E)" }}>Earlier payments count toward the award. Tax and net cash describe collections on the award. Cash held for a dispute remains in the estate until a recorded decision or settlement.</p>
          {!model.monetaryRelief.length && <p style={{ margin: 0, fontSize: "12px", color: "var(--ae-text-2, #4A5C6E)" }}>No public monetary settlement records are available at this tick.</p>}
          {(model.monetaryRelief as ReliefRow[]).map(row => <article
            className="world-os-legal-money-record"
            key={row.id}
            aria-label={`Matter ${row.id} financial details`}
            style={{
              padding: "10px 12px",
              borderRadius: "4px",
              border: "1px solid var(--ae-border-soft, #C8D0D3)",
              background: "var(--ae-surface-3, #F3F6F4)",
            }}
          >
            <h4 style={{ margin: "0 0 8px", fontSize: "13px", fontWeight: 700, color: "var(--ae-text-hi, #12233F)" }}>Matter {row.id}</h4>
            {row.visibility === "withheld" ? <p style={{ margin: 0, fontSize: "12px", color: "var(--ae-text-2, #4A5C6E)" }}>Financial details withheld</p> : <dl style={{ margin: 0, display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))", gap: "8px" }}>
              <div><dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}>Award{row.award?.payment_basis === "gross_wages" ? " (gross)" : ""}</dt><dd style={{ margin: "2px 0 0", fontFamily: "var(--ae-font-mono)", fontSize: "12px", color: "var(--ae-text-hi, #12233F)" }}>{row.award ? amount(row.award.awarded_cents, row.award.currency_code) : "Awaiting decision"}</dd></div>
              <div><dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}>Earlier payments{row.award?.payment_basis === "gross_wages" ? " (gross)" : ""}</dt><dd style={{ margin: "2px 0 0", fontFamily: "var(--ae-font-mono)", fontSize: "12px", color: "var(--ae-text-hi, #12233F)" }}>{amount(row.award?.credited_cents, row.award?.currency_code)}</dd></div>
              <div><dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}>{row.award?.payment_basis === "gross_wages" ? "Paid on award (gross)" : "Collected on award"}</dt><dd style={{ margin: "2px 0 0", fontFamily: "var(--ae-font-mono)", fontSize: "12px", color: "var(--ae-text-hi, #12233F)" }}>{amount(row.award?.paid_cents, row.award?.currency_code)}</dd></div>
              <div><dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}>Still unpaid{row.award?.payment_basis === "gross_wages" ? " (gross)" : ""}</dt><dd style={{ margin: "2px 0 0", fontFamily: "var(--ae-font-mono)", fontSize: "12px", color: "var(--ae-text-hi, #12233F)" }}>{amount(row.award?.outstanding_cents, row.award?.currency_code)}</dd></div>
              {row.award?.payment_basis === "gross_wages" && <>
                <div><dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}>Tax withheld</dt><dd style={{ margin: "2px 0 0", fontFamily: "var(--ae-font-mono)", fontSize: "12px", color: "var(--ae-text-hi, #12233F)" }}>{amount(row.award.tax_cents, row.award.currency_code)}</dd></div>
                <div><dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}>Net received</dt><dd style={{ margin: "2px 0 0", fontFamily: "var(--ae-font-mono)", fontSize: "12px", color: "var(--ae-text-hi, #12233F)" }}>{amount(row.award.net_received_cents, row.award.currency_code)}</dd></div>
              </>}
              {Number(row.award?.written_off_cents ?? 0) > 0 && <div><dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}>Written off</dt><dd style={{ margin: "2px 0 0", fontFamily: "var(--ae-font-mono)", fontSize: "12px", color: "var(--ae-text-hi, #12233F)" }}>{amount(row.award?.written_off_cents, row.award?.currency_code)}</dd></div>}
              {Number(row.award?.credited_loss_cents ?? 0) > 0 && <div><dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}>Previously discharged</dt><dd style={{ margin: "2px 0 0", fontFamily: "var(--ae-font-mono)", fontSize: "12px", color: "var(--ae-text-hi, #12233F)" }}>{amount(row.award?.credited_loss_cents, row.award?.currency_code)}</dd></div>}
              <div><dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}>Disputed cash held</dt><dd style={{ margin: "2px 0 0", fontFamily: "var(--ae-font-mono)", fontSize: "12px", color: "var(--ae-text-hi, #12233F)" }}>{row.estate_reserve ? `${amount(row.estate_reserve.held_cents, row.estate_reserve.currency_code)} · ${text(row.estate_reserve.status)}` : "—"}</dd></div>
            </dl>}
          </article>)}
        </div>
      </section>}

      {view === "mergers" && <div className="world-os-politics-grid">
        <article className="cw-card world-os-workspace-card" style={LAW_CARD_STYLE}>
          <header style={LAW_CARD_HEAD_STYLE}><div><p className="world-os-kicker" style={{ margin: 0, color: "var(--ae-text-3, #526476)" }}>Transactions</p><h3 style={{ margin: "2px 0 0", color: "var(--ae-text-hi, #12233F)" }}>Mergers & acquisitions</h3></div></header>
          <div style={{ padding: "10px 12px" }}>
            <WorkspaceTable caption="Mergers" rows={model.mergers as EvidenceRow[]} empty={model.configuration.legalEnabled ? "No mergers are proposed at this tick." : "Legal systems are disabled for this run."} columns={[
              { key: "acquirer", label: "Acquirer", render: row => { const href = organizationUrl(row.acquirer_firm_id); return href ? <Link to={href} style={{ color: "var(--ae-accent, #2457D6)", fontWeight: 600 }}>Organization {text(row.acquirer_firm_id)}</Link> : "—"; } },
              { key: "target", label: "Target", render: row => { const href = organizationUrl(row.target_firm_id); return href ? <Link to={href} style={{ color: "var(--ae-accent, #2457D6)", fontWeight: 600 }}>Organization {text(row.target_firm_id)}</Link> : "—"; } },
              { key: "price", label: "Consideration", render: row => <span style={{ fontFamily: "var(--ae-font-mono)" }}>{amount(row.price_cents, row.currency_code)}</span> },
              { key: "status", label: "Status", render: row => <LawPill value={row.status} /> }, { key: "tick", label: "Proposed", render: row => <span style={{ fontFamily: "var(--ae-font-mono)" }}>{tick(row.proposed_tick)}</span> },
            ]} />
          </div>
        </article>
        <article className="cw-card world-os-workspace-card" style={LAW_CARD_STYLE}>
          <header style={LAW_CARD_HEAD_STYLE}><div><p className="world-os-kicker" style={{ margin: 0, color: "var(--ae-text-3, #526476)" }}>Competition review</p><h3 style={{ margin: "2px 0 0", color: "var(--ae-text-hi, #12233F)" }}>M&A reviews</h3></div></header>
          <div style={{ padding: "10px 12px" }}>
            <WorkspaceTable caption="Merger reviews" rows={model.mergerReviews as EvidenceRow[]} empty="No competition reviews are committed at this tick." columns={[
              { key: "tick", label: "Tick", render: row => <span style={{ fontFamily: "var(--ae-font-mono)" }}>{text(row.tick)}</span> }, { key: "merger", label: "Merger", render: row => <span style={{ fontFamily: "var(--ae-font-mono)" }}>{text(row.merger_id)}</span> },
              { key: "pre", label: "Pre HHI", render: row => <span style={{ fontFamily: "var(--ae-font-mono)" }}>{text(row.pre_hhi)}</span> }, { key: "post", label: "Post HHI", render: row => <span style={{ fontFamily: "var(--ae-font-mono)" }}>{text(row.post_hhi)}</span> },
              { key: "outcome", label: "Outcome", render: row => <LawPill value={row.outcome} /> },
            ]} />
          </div>
        </article>
      </div>}
    </WorkspaceState>
  </section>;
}
