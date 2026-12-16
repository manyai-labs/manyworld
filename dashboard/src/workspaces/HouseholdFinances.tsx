import { useQuery } from "@tanstack/react-query";
import { useId, useState } from "react";
import type { ProjectionEnvelope } from "../generated/worldOs";
import { workspaceApi } from "../app/api";
import { useHostedSession } from "../app/hostedContext";
import { cashGiniLabel, financeMoney, householdFinanceFrameMatches } from "./householdFinancesModel";

type Identity = { type: string; id: number | null; name: string };
type Fraction = { numerator: string; denominator: string };
type Totals = { wallet_cash_cents: number; restricted_cash_cents: number; receivable_face_cents: number;
  debt_face_cents: number; observed_equity_marks_cents: number; unpriced_count: number };
type Instrument = { id: string; kind: string; asset: boolean; debt: boolean; holder: Identity; original_holder: Identity;
  debtor: Identity | null; currency: string; unit: string; quantity: number | Fraction | null;
  cash_cents: number | null; face_cents: number | null;
  mark: { amount_cents: number; unit_price_cents: number; observed_tick: number; age_ticks: number } | null;
  replaces: string[]; reason: string | null };
type Boundary = { id: string; name: string; by_currency: Record<string, Totals>;
  creditors: { currency: string; priority: string; remaining_cents: number }[];
  reserve_limits: { currency: string; limit_cents: number }[]; finality_policy: string };
type Finances = { household_id: number; members: Identity[]; by_currency: Record<string, Totals>;
  instruments: Instrument[]; estate_boundaries: Boundary[];
  contingent_interests: { beneficiary: Identity; estate_path: string[]; fraction: Fraction; amount_cents: null }[];
  cash_inequality: Record<string, { gini: number; population_count: number; nonnegative_cash_cents: number;
    signed_cash_cents: number; negative_cash_cents: number }> };

const titles: Record<string, string> = { wallet_cash: "Wallet cash", restricted_cash: "Restricted cash",
  wage_claim: "Earned wages", wage: "Earned wages", legal_award: "Judgment", award: "Judgment",
  bank_principal: "Bank principal", loan: "Bank principal", obligation: "Contract claim", shares: "Shares", property: "Property interest" };
const words = (value: string) => titles[value] || value.replaceAll("_", " ");
const fraction = (value: Fraction) => `${value.numerator}/${value.denominator}`;

function Position({ row }: { row: Instrument }) {
  const amount = row.cash_cents ?? row.face_cents ?? row.mark?.amount_cents;
  const quantity = typeof row.quantity === "object" && row.quantity ? fraction(row.quantity) : row.quantity;
  const tagStyle = row.asset && row.debt
    ? { background: "var(--ae-wash-caution, #FDF4E1)", color: "var(--ae-ink-caution, #6E3F04)", borderColor: "var(--ae-caution, #B4690E)" }
    : row.debt
      ? { background: "var(--ae-wash-neg, #FCECE9)", color: "var(--ae-ink-neg, #8F1F12)", borderColor: "var(--ae-neg, #E44732)" }
      : { background: "var(--ae-wash-pos, #EDF5D1)", color: "var(--ae-ink-pos, #12233F)", borderColor: "var(--ae-pos, #6A8418)" };
  return <li
    style={{
      border: "1px solid var(--ae-border-soft, #C8D0D3)",
      borderRadius: "6px",
      padding: "12px",
      background: "var(--ae-surface-1, #FAFCFA)",
      display: "grid",
      gap: "8px",
    }}
  >
    <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px", flexWrap: "wrap" }}>
      <strong style={{ color: "var(--ae-text-hi, #12233F)", fontSize: "13px" }}>{words(row.kind)}</strong>
      <span
        style={{
          ...tagStyle,
          borderWidth: "1px",
          borderStyle: "solid",
          borderRadius: "3px",
          padding: "2px 7px",
          fontFamily: "var(--ae-font-mono)",
          fontSize: "10px",
          fontWeight: 600,
          textTransform: "uppercase",
          letterSpacing: "0.06em",
          whiteSpace: "nowrap",
        }}
      >
        {row.asset && row.debt ? "Within-household claim" : row.debt ? "Debt" : "Asset"}
      </span>
    </div>
    <dl style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(130px, 1fr))", gap: "8px", margin: 0 }}>
      <div>
        <dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", textTransform: "uppercase", letterSpacing: "0.06em", color: "var(--ae-text-3, #526476)" }}>Recorded holder</dt>
        <dd style={{ margin: "2px 0 0", fontSize: "12px", fontWeight: 600, color: "var(--ae-text-hi, #12233F)" }}>{row.holder.name}</dd>
      </div>
      {row.debtor && <div>
        <dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", textTransform: "uppercase", letterSpacing: "0.06em", color: "var(--ae-text-3, #526476)" }}>Debtor</dt>
        <dd style={{ margin: "2px 0 0", fontSize: "12px", color: "var(--ae-text, #263A53)" }}>{row.debtor.name}</dd>
      </div>}
      {row.original_holder.name !== row.holder.name && <div>
        <dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", textTransform: "uppercase", letterSpacing: "0.06em", color: "var(--ae-text-3, #526476)" }}>Original holder</dt>
        <dd style={{ margin: "2px 0 0", fontSize: "12px", color: "var(--ae-text, #263A53)" }}>{row.original_holder.name}</dd>
      </div>}
      {quantity != null && <div>
        <dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", textTransform: "uppercase", letterSpacing: "0.06em", color: "var(--ae-text-3, #526476)" }}>{row.unit === "project_interest" ? "Exact title share" : "Quantity"}</dt>
        <dd style={{ margin: "2px 0 0", fontFamily: "var(--ae-font-mono)", fontSize: "12px", color: "var(--ae-text-hi, #12233F)" }}>{quantity}</dd>
      </div>}
      <div>
        <dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", textTransform: "uppercase", letterSpacing: "0.06em", color: "var(--ae-text-3, #526476)" }}>{row.cash_cents != null ? "Cash" : row.face_cents != null ? "Remaining face amount" : row.mark ? "Observed execution mark" : "Market value"}</dt>
        <dd style={{ margin: "2px 0 0", fontFamily: "var(--ae-font-mono)", fontSize: "12px", fontWeight: 700, color: "var(--ae-text-hi, #12233F)" }}>{amount == null ? "Unpriced" : financeMoney(amount, row.currency)}</dd>
      </div>
    </dl>
    {row.mark && <p style={{ margin: 0, fontSize: "12px", color: "var(--ae-text-2, #4A5C6E)" }}>Last distinct-owner execution: tick {row.mark.observed_tick}, {row.mark.age_ticks} ticks old.
      {" "}Unit price {financeMoney(row.mark.unit_price_cents, row.currency)}. Sale proceeds may differ.</p>}
    {row.face_cents != null && <p style={{ margin: 0, fontSize: "12px", color: "var(--ae-text-2, #4A5C6E)" }}>A face amount records the claim; collection is uncertain.</p>}
    {row.replaces.length > 0 && <p style={{ margin: 0, fontSize: "12px", color: "var(--ae-text-2, #4A5C6E)" }}>Replaces {row.replaces.length} earlier claim{row.replaces.length === 1 ? "" : "s"} in this inventory.</p>}
    {row.reason && <p style={{ margin: 0, fontSize: "12px", color: "var(--ae-text-2, #4A5C6E)" }}>{row.reason.replaceAll("_", " ").replaceAll(";", ". ")}</p>}
  </li>;
}

export function HouseholdFinances({ runId, fork, agentId, asOfTick }: {
  runId: string; fork: string | null; agentId: number; asOfTick: number;
}) {
  const hosted = Boolean(useHostedSession());
  const [expanded, setExpanded] = useState(false);
  const [chosenCurrency, setCurrency] = useState("");
  const [pageState, setPage] = useState({ identity: "", index: 0 });
  const panelId = useId();
  const scope = { runId, fork, tick: asOfTick, agentId };
  const session = useQuery({ queryKey: ["world-os", runId, "household-operator-session"],
    queryFn: ({ signal }) => workspaceApi<{ csrf_token: string }>("/api/v2/operator/session", { signal }),
    enabled: expanded && !hosted, retry: false, refetchOnWindowFocus: false });
  const token = session.data?.csrf_token;
  const params = new URLSearchParams({ run_id: runId, tick: String(asOfTick) });
  if (fork) params.set("fork_id", fork);
  const query = useQuery({ queryKey: ["household-finances", runId, fork, asOfTick, agentId],
    queryFn: ({ signal }) => workspaceApi<ProjectionEnvelope<Finances>>(
      `/api/v2/operator/household-finances/${agentId}?${params}`, { signal, headers: { "X-CSRF-Token": token || "" } }),
    enabled: expanded && !hosted && Boolean(token) && !session.error, retry: false, refetchOnWindowFocus: false, gcTime: 0 });
  const data = expanded && token && !session.error && !query.error && !query.isFetching
    && householdFinanceFrameMatches(query.data, scope) ? query.data?.data : undefined;
  const currencies = data ? [...new Set([...Object.keys(data.by_currency), ...Object.keys(data.cash_inequality),
    ...data.estate_boundaries.flatMap(boundary => [...Object.keys(boundary.by_currency),
      ...boundary.creditors.map(row => row.currency), ...boundary.reserve_limits.map(row => row.currency)])])].sort() : [];
  const currency = currencies.includes(chosenCurrency) ? chosenCurrency : currencies[0] || "";
  const totals = data?.by_currency[currency];
  const inequality = data?.cash_inequality[currency];
  const rows = data?.instruments.filter(row => row.currency === currency) || [];
  const identity = `${runId}:${fork}:${asOfTick}:${agentId}:${currency}`;
  const lastPage = Math.max(0, Math.ceil(rows.length / 20) - 1);
  const page = pageState.identity === identity ? Math.min(lastPage, pageState.index) : 0;
  const error = session.error || query.error;
  if (hosted) return null;
  return <article
    className="cw-card world-os-household-finances"
    aria-label="Household finances"
    style={{
      padding: 0,
      background: "var(--ae-surface-1, #FAFCFA)",
      border: "1px solid var(--ae-border-soft, #C8D0D3)",
      borderRadius: "8px",
      overflow: "hidden",
      color: "var(--ae-text, #263A53)",
      boxShadow: "none",
    }}
  >
    <header
      style={{
        display: "flex",
        alignItems: "center",
        justifyContent: "space-between",
        flexWrap: "wrap",
        gap: "10px",
        padding: "10px 14px",
        background: "var(--ae-surface-2, #E5ECE9)",
        borderBottom: expanded ? "1px solid var(--ae-border-soft, #C8D0D3)" : "none",
      }}
    >
      <div style={{ minWidth: 0 }}>
        <p
          className="world-os-kicker"
          style={{ margin: 0, fontFamily: "var(--ae-font-mono)", fontSize: "10px", letterSpacing: "0.08em", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}
        >
          Local operator · tick {asOfTick} · Balances kept separate by currency
        </p>
        <h3 style={{ margin: "2px 0 0", fontSize: "14px", fontWeight: 700, color: "var(--ae-text-hi, #12233F)" }}>
          Household finances
        </h3>
      </div>
      <button
        type="button"
        className="cw-btn cw-btn--secondary"
        aria-expanded={expanded}
        aria-controls={panelId}
        onClick={() => setExpanded(value => !value)}
        style={{
          minHeight: "39px",
          padding: "0 12px",
          borderRadius: "3px",
          border: "1px solid var(--ae-border, #8FA0AA)",
          background: "var(--ae-surface-1, #FAFCFA)",
          color: "var(--ae-text-hi, #12233F)",
          fontSize: "13px",
          fontWeight: 600,
          cursor: "pointer",
          whiteSpace: "nowrap",
        }}
      >
        {expanded ? "Close finances" : "Inspect finances"}
      </button>
    </header>
    {expanded && <div id={panelId} style={{ padding: "14px", display: "grid", gap: "12px", background: "var(--ae-surface-1, #FAFCFA)" }}>
      {error && <p
        role="alert"
        style={{
          margin: 0,
          padding: "10px 12px",
          borderRadius: "3px",
          border: "1px solid var(--ae-neg, #E44732)",
          background: "var(--ae-wash-neg, #FCECE9)",
          color: "var(--ae-ink-neg, #8F1F12)",
          fontSize: "13px",
        }}
      >{error.message}</p>}
      {!error && !data && <p role="status" style={{ margin: 0, fontSize: "13px", color: "var(--ae-text-2, #4A5C6E)" }}>
        {session.isFetching || query.isFetching ? "Loading committed household records…" : "No matching financial view is available."}
      </p>}
      {data && <>
        <div style={{ display: "grid", gap: "4px" }}>
          <p style={{ margin: 0, fontSize: "13px", fontWeight: 600, color: "var(--ae-text-hi, #12233F)" }}>
            Household {data.household_id} · {data.members.map(person => person.name).join(", ")}
          </p>
          <p style={{ margin: 0, fontSize: "12px", color: "var(--ae-text-2, #4A5C6E)" }}>
            Private financial records. Other people retain their identity visibility at this tick.
          </p>
        </div>
        <div className="world-os-finance-controls" style={{ display: "flex", alignItems: "center", flexWrap: "wrap", gap: "10px" }}>
          <label
            htmlFor={`${panelId}-currency`}
            style={{ fontFamily: "var(--ae-font-mono)", fontSize: "11px", fontWeight: 600, textTransform: "uppercase", letterSpacing: "0.06em", color: "var(--ae-text-2, #4A5C6E)" }}
          >
            Currency
          </label>
          <select
            id={`${panelId}-currency`}
            value={currency}
            disabled={!currencies.length}
            onChange={event => setCurrency(event.target.value)}
            style={{
              minHeight: "39px",
              padding: "0 10px",
              borderRadius: "3px",
              border: "1px solid var(--ae-border, #8FA0AA)",
              background: "var(--ae-surface-1, #FAFCFA)",
              color: "var(--ae-text-hi, #12233F)",
              fontFamily: "var(--ae-font-mono)",
              fontSize: "12px",
            }}
          >
            {currencies.map(code => <option key={code} value={code}>{code}</option>)}
          </select>
          <button
            type="button"
            onClick={() => void query.refetch()}
            style={{
              minHeight: "39px",
              padding: "0 12px",
              borderRadius: "3px",
              border: "1px solid var(--ae-border, #8FA0AA)",
              background: "var(--ae-surface-2, #E5ECE9)",
              color: "var(--ae-text-hi, #12233F)",
              fontSize: "12px",
              fontWeight: 600,
              cursor: "pointer",
            }}
          >
            Reload selected tick
          </button>
        </div>
        {currency ? <>
          {totals ? <dl
            className="world-os-finance-totals"
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fit, minmax(145px, 1fr))",
              gap: "1px",
              margin: 0,
              background: "var(--ae-border-soft, #C8D0D3)",
              border: "1px solid var(--ae-border-soft, #C8D0D3)",
              borderRadius: "4px",
              overflow: "hidden",
            }}
          >
            {[
              ["Wallet cash", financeMoney(totals.wallet_cash_cents, currency)],
              ["Restricted cash", financeMoney(totals.restricted_cash_cents, currency)],
              ["Receivable face amounts", financeMoney(totals.receivable_face_cents, currency)],
              ["Debt face amounts", financeMoney(totals.debt_face_cents, currency)],
              ["Observed equity marks", financeMoney(totals.observed_equity_marks_cents, currency)],
              ["Unpriced instruments", String(totals.unpriced_count)],
            ].map(([term, val]) => (
              <div key={term} style={{ padding: "10px 12px", background: "var(--ae-surface-1, #FAFCFA)" }}>
                <dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", letterSpacing: "0.06em", textTransform: "uppercase", color: "var(--ae-text-2, #4A5C6E)" }}>
                  {term}
                </dt>
                <dd style={{ margin: "4px 0 0", fontFamily: "var(--ae-font-mono)", fontSize: "14px", fontWeight: 700, fontVariantNumeric: "tabular-nums", color: "var(--ae-text-hi, #12233F)" }}>
                  {val}
                </dd>
              </div>
            ))}
          </dl> : <p style={{ margin: 0, fontSize: "13px", color: "var(--ae-text-2, #4A5C6E)" }}>No household positions recorded in {currency} at this tick.</p>}
          <p style={{ margin: 0, fontSize: "12px", color: "var(--ae-text-2, #4A5C6E)" }}>
            These amounts have different meanings and are not added into net wealth. Currencies are not converted.
          </p>
          <section
            className="world-os-cash-inequality"
            aria-label={`${currency} cash inequality`}
            style={{
              padding: "12px 14px",
              background: "var(--ae-surface-1, #FAFCFA)",
              border: "1px solid var(--ae-border-soft, #C8D0D3)",
              borderLeft: "3px solid var(--ae-accent, #2457D6)",
              borderRadius: "4px",
              display: "grid",
              gap: "6px",
            }}
          >
            <div style={{ display: "flex", alignItems: "baseline", justifyContent: "space-between", gap: "8px", flexWrap: "wrap" }}>
              <h4 style={{ margin: 0, fontSize: "13px", fontWeight: 700, color: "var(--ae-text-hi, #12233F)" }}>
                {currency} citizen cash Gini
              </h4>
              <strong style={{ fontFamily: "var(--ae-font-mono)", fontSize: "15px", fontWeight: 700, color: "var(--ae-accent, #2457D6)", fontVariantNumeric: "tabular-nums" }}>
                {cashGiniLabel(inequality)}
              </strong>
            </div>
            <p style={{ margin: 0, fontSize: "12px", color: "var(--ae-text-2, #4A5C6E)" }}>
              {inequality ? `${inequality.population_count} living registered citizens, including minors and citizens with no ${currency} wallet.` : "No currency observation at this tick."}
            </p>
            <p style={{ margin: 0, fontSize: "12px", color: "var(--ae-text-2, #4A5C6E)" }}>
              Checking, savings and FX cash, netted per person in this currency. Negative balances are clipped to zero for Gini.
              {" "}Claims, escrow, shares and property are excluded.
            </p>
            {inequality && <p style={{ margin: 0, fontFamily: "var(--ae-font-mono)", fontSize: "12px", color: "var(--ae-text, #263A53)" }}>
              Signed cash: {financeMoney(inequality.signed_cash_cents, currency)}.
              {" "}Negative cash: {financeMoney(inequality.negative_cash_cents, currency)}.
            </p>}
          </section>
          <h4 style={{ margin: "4px 0 0", fontFamily: "var(--ae-font-mono)", fontSize: "11px", letterSpacing: "0.08em", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}>
            Instruments · {currency}
          </h4>
          <ul className="world-os-finance-instruments" style={{ margin: 0, padding: 0, listStyle: "none", display: "grid", gap: "8px" }}>
            {rows.slice(page * 20, (page + 1) * 20).map(row => <Position row={row} key={row.id} />)}
          </ul>
          {!rows.length && <p style={{ margin: 0, fontSize: "12px", color: "var(--ae-text-2, #4A5C6E)" }}>No recorded instruments in this currency.</p>}
          {rows.length > 20 && <nav aria-label="Financial instrument pages" style={{ display: "flex", alignItems: "center", gap: "10px", flexWrap: "wrap" }}>
            <button type="button" disabled={page === 0} onClick={() => setPage({ identity, index: page - 1 })}>Previous instruments</button>
            <span style={{ fontFamily: "var(--ae-font-mono)", fontSize: "12px", color: "var(--ae-text-2, #4A5C6E)" }}>Page {page + 1} of {lastPage + 1}</span>
            <button type="button" disabled={page === lastPage} onClick={() => setPage({ identity, index: page + 1 })}>Next instruments</button>
          </nav>}
        </> : <p style={{ margin: 0, fontSize: "13px", color: "var(--ae-text-2, #4A5C6E)" }}>No currency has a recorded financial observation at this tick.</p>}
        <details style={{ borderTop: "1px solid var(--ae-border-soft, #C8D0D3)", paddingTop: "10px" }}>
          <summary style={{ cursor: "pointer", fontSize: "13px", fontWeight: 600, color: "var(--ae-text-hi, #12233F)" }}>
            Conditional inheritance rights · {data.contingent_interests.length} paths
          </summary>
          <div style={{ display: "grid", gap: "8px", marginTop: "8px", color: "var(--ae-text, #263A53)" }}>
            <p style={{ margin: 0, fontSize: "12px", color: "var(--ae-text-2, #4A5C6E)" }}>
              Each estate must settle its own creditors and reserves before passing any residual onward. These rights have no unconditional cash value.
            </p>
            {data.contingent_interests.map((row, index) => <p key={index} style={{ margin: 0, fontSize: "12px", color: "var(--ae-text, #263A53)" }}>
              {row.beneficiary.name}: {fraction(row.fraction)} of the residual,
              {" "}conditional through {row.estate_path.map(id => data.estate_boundaries.find(boundary => boundary.id === id)?.name || "Estate boundary").join(" → ")}.
            </p>)}
            {data.estate_boundaries.map(boundary => <section
              key={boundary.id}
              style={{
                padding: "10px 12px",
                borderRadius: "4px",
                border: "1px solid var(--ae-border-soft, #C8D0D3)",
                background: "var(--ae-surface-3, #F3F6F4)",
                display: "grid",
                gap: "4px",
              }}
            >
              <h4 style={{ margin: 0, fontSize: "13px", fontWeight: 700, color: "var(--ae-text-hi, #12233F)" }}>{boundary.name} · {currency}</h4>
              {boundary.by_currency[currency] && <p style={{ margin: 0, fontSize: "12px", color: "var(--ae-text-2, #4A5C6E)" }}>Retained wallet cash: {financeMoney(boundary.by_currency[currency].wallet_cash_cents, currency)};
                {" "}restricted cash: {financeMoney(boundary.by_currency[currency].restricted_cash_cents, currency)};
                {" "}receivable face amounts: {financeMoney(boundary.by_currency[currency].receivable_face_cents, currency)};
                {" "}observed equity marks: {financeMoney(boundary.by_currency[currency].observed_equity_marks_cents, currency)};
                {" "}{boundary.by_currency[currency].unpriced_count} unpriced instruments.</p>}
              <ol style={{ margin: 0, paddingLeft: "18px", fontSize: "12px", color: "var(--ae-text, #263A53)" }}>
                {boundary.creditors.filter(row => row.currency === currency).map(row => <li key={row.priority}>{words(row.priority)}: {financeMoney(row.remaining_cents, currency)}</li>)}
              </ol>
              {boundary.reserve_limits.filter(row => row.currency === currency).map(row => <p key={row.currency} style={{ margin: 0, fontSize: "12px", color: "var(--ae-text-2, #4A5C6E)" }}>Unresolved reserve limits: {financeMoney(row.limit_cents, currency)}. These limits are not additional admitted debts or held cash.</p>)}
              <p style={{ margin: 0, fontSize: "12px", color: "var(--ae-text-2, #4A5C6E)" }}>Completed distributions stay final. Later claims reach retained assets and future receipts.</p>
            </section>)}
          </div>
        </details>
      </>}
    </div>}
  </article>;
}
