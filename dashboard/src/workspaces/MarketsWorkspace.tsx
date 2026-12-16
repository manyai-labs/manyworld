import { useRef } from "react";
import { Link, useSearchParams } from "react-router";
import { MARKET_WINDOW, filterMarketRows, normalizeMarketsWorkspace } from "./marketsWorkspaceModel.js";
import { organizationWorkspaceUrl } from "./workspaceRouteState.js";
import { PriceLab } from "./PriceLab";
import {
  WorkspaceHeader,
  WorkspaceState,
  WorkspaceTable,
  workspaceUrl,
  useWorkspaceProjection,
} from "./workspaceShared";

type MarketRow = {
  id: number; tick?: number; firm_id?: number; firm_name?: string; side?: string;
  status?: string; qty?: number; qty_remaining?: number; limit_price_cents?: number;
  price_cents?: number; pair?: string; baseCurrency?: string; quoteCurrency?: string;
  base_qty?: number; quote_qty?: number; rate_ppm?: number; limit_rate_ppm?: number; kind?: string;
  importance?: number;
};
type MarketsProjection = {
  orders?: MarketRow[]; trades?: MarketRow[]; fx_orders?: MarketRow[]; fx_trades?: MarketRow[];
  circuit_breakers?: MarketRow[]; currencies?: Array<Record<string, unknown>>;
};
type MarketView = "prices" | "orders" | "trades" | "fx" | "circuits";

function text(value: unknown, fallback = "—") {
  return value === null || value === undefined || value === "" ? fallback : String(value).replaceAll("_", " ");
}

function measured(value: unknown, unit: string) {
  return Number.isFinite(value) ? `${Number(value).toLocaleString()} ${unit}` : "—";
}

function marketPillStyle(value: unknown) {
  const s = String(value || "").toLowerCase();
  if (["buy", "filled"].includes(s)) {
    return { background: "var(--ae-wash-pos, #EDF5D1)", color: "var(--ae-ink-pos, #12233F)", borderColor: "var(--ae-pos, #6A8418)" };
  }
  if (["sell", "cancelled", "rejected"].includes(s)) {
    return { background: "var(--ae-wash-neg, #FCECE9)", color: "var(--ae-ink-neg, #8F1F12)", borderColor: "var(--ae-neg, #E44732)" };
  }
  if (["open", "partial"].includes(s)) {
    return { background: "var(--ae-wash-cyan, #E4F4F4)", color: "var(--ae-ink-cyan, #134C4E)", borderColor: "var(--ae-cyan, #48AEB0)" };
  }
  return { background: "var(--ae-surface-2, #E5ECE9)", color: "var(--ae-text-2, #4A5C6E)", borderColor: "var(--ae-border-soft, #C8D0D3)" };
}

function MarketPill({ value }: { value: unknown }) {
  const tone = marketPillStyle(value);
  return <span
    className="cw-pill"
    style={{
      display: "inline-flex",
      alignItems: "center",
      padding: "2px 7px",
      borderRadius: "3px",
      borderWidth: "1px",
      borderStyle: "solid",
      borderColor: tone.borderColor,
      background: tone.background,
      color: tone.color,
      fontFamily: "var(--ae-font-mono)",
      fontSize: "10px",
      fontWeight: 600,
      letterSpacing: "0.05em",
      textTransform: "uppercase",
      whiteSpace: "nowrap",
    }}
  >{text(value)}</span>;
}

const MARKET_CARD_STYLE = {
  padding: 0,
  background: "var(--ae-surface-1, #FAFCFA)",
  border: "1px solid var(--ae-border-soft, #C8D0D3)",
  borderRadius: "8px",
  overflow: "hidden",
} as const;

const MARKET_CARD_HEAD_STYLE = {
  display: "flex",
  alignItems: "center",
  justifyContent: "space-between",
  padding: "10px 14px",
  margin: 0,
  background: "var(--ae-surface-2, #E5ECE9)",
  borderBottom: "1px solid var(--ae-border-soft, #C8D0D3)",
} as const;

export function MarketsWorkspace() {
  const projection = useWorkspaceProjection<MarketsProjection>("workspace.markets", "/api/v2/workspaces/markets");
  const [searchParams, setSearchParams] = useSearchParams();
  const model = normalizeMarketsWorkspace(projection.data || {});
  const requestedView = searchParams.get("view");
  const view: MarketView = ["prices", "orders", "trades", "fx", "circuits"].includes(String(requestedView))
    ? requestedView as MarketView : "orders";
  const filters = { side: searchParams.get("side") || "", status: searchParams.get("status") || "" };
  const searchRevision = searchParams.toString();
  const pendingSearchParams = useRef(searchRevision);
  if (pendingSearchParams.current !== searchRevision) {
    pendingSearchParams.current = searchRevision;
  }
  const patch = (key: string, value: string) => {
    const next = new URLSearchParams(pendingSearchParams.current);
    if (!value || (key === "view" && value === "orders")) next.delete(key);
    else next.set(key, value);
    if (key === "view") {
      next.delete("side");
      next.delete("status");
    }
    pendingSearchParams.current = next.toString();
    setSearchParams(next, { replace: key !== "view" });
  };
  const organizationUrl = (id: number) => organizationWorkspaceUrl(
    projection.runId, "firm", id, projection.observerState,
  ) || workspaceUrl(projection.runId, "organizations", projection.observerState);
  const investigationUrl = (id: number) => workspaceUrl(projection.runId, "investigations", projection.observerState, { event: id });
  const orders = filterMarketRows(model.orders, filters) as MarketRow[];
  const fxOrders = filterMarketRows(model.fxOrders, filters) as MarketRow[];
  const filtering = Boolean(filters.side || filters.status);
  const filteredEmpty = (kind: string, total: number) =>
    `No ${kind} match the current filters; ${total} ${kind === "FX orders" ? "FX orders" : "orders"} exist at this tick.`;

  return <section
    className="world-os-markets-workspace"
    style={{ display: "grid", gap: "12px", color: "var(--ae-text, #263A53)" }}
  >
    <WorkspaceHeader title="Markets" kicker="As-of order and execution evidence"
      sourceLabel="Markets workspace committed projection" envelope={projection.envelope} />
    <WorkspaceState loading={projection.loading} error={projection.error}>
      <dl
        className="cw-kpi-strip"
        aria-label="Market summary"
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))",
          gap: "1px",
          margin: 0,
          background: "var(--ae-border-soft, #C8D0D3)",
          border: "1px solid var(--ae-border-soft, #C8D0D3)",
          borderRadius: "8px",
          overflow: "hidden",
        }}
      >
        {[
          ["Recent trades", `${model.totals.tradeCount}${model.totals.tradeCount >= MARKET_WINDOW ? "+" : ""}`],
          ["Recent trade volume", model.totals.tradeVolume == null ? "—" : measured(model.totals.tradeVolume, "shares")],
          ["Recent FX trades", `${model.totals.fxTradeCount}${model.totals.fxTradeCount >= MARKET_WINDOW ? "+" : ""}`],
          ["Currencies", (model.currencies as Array<{ code?: string }>).map(item => item.code).filter(Boolean).join(", ") || "—"],
        ].map(([term, val]) => (
          <div key={String(term)} style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px", padding: "9px 14px", background: "var(--ae-surface-2, #E5ECE9)" }}>
            <dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", fontWeight: 600, letterSpacing: "0.08em", textTransform: "uppercase", color: "var(--ae-text-3, #526476)" }}>{term}</dt>
            <dd style={{ margin: 0, fontFamily: "var(--ae-font-mono)", fontSize: "13px", fontWeight: 700, fontVariantNumeric: "tabular-nums", color: "var(--ae-text-hi, #12233F)" }}>{val}</dd>
          </div>
        ))}
      </dl>

      {model.totals.windowed && <p
        className="world-os-policy-note"
        style={{
          margin: 0,
          padding: "8px 12px",
          borderRadius: "4px",
          border: "1px solid var(--ae-border-soft, #C8D0D3)",
          background: "var(--ae-surface-1, #FAFCFA)",
          color: "var(--ae-text-2, #4A5C6E)",
          fontSize: "12px",
        }}
      >
        The projection returns the newest {MARKET_WINDOW} trades and FX trades; these counts and volumes describe that window, not the run total.
      </p>}

      <div
        className="cw-toolbar world-os-market-toolbar"
        style={{
          display: "flex",
          flexWrap: "wrap",
          alignItems: "center",
          justifyContent: "space-between",
          gap: "10px",
          padding: "10px 14px",
          background: "var(--ae-surface-1, #FAFCFA)",
          border: "1px solid var(--ae-border-soft, #C8D0D3)",
          borderRadius: "8px",
        }}
      >
        <div
          className="cw-tabs"
          role="group"
          aria-label="Market evidence view"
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
          {(["prices", "orders", "trades", "fx", "circuits"] as MarketView[]).map(item => {
            const active = view === item;
            return <button
              key={item}
              type="button"
              aria-pressed={active}
              onClick={() => patch("view", item)}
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
              {item === "prices" ? "Price lab" : item === "circuits" ? "Circuit breakers" : text(item)}
            </button>;
          })}
        </div>
        {(view === "orders" || view === "fx") && <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: "10px" }}>
          <label style={{ display: "inline-flex", alignItems: "center", gap: "6px", fontFamily: "var(--ae-font-mono)", fontSize: "10px", fontWeight: 600, letterSpacing: "0.06em", textTransform: "uppercase", color: "var(--ae-text-2, #4A5C6E)" }}>
            Side
            <select
              value={filters.side}
              onChange={event => patch("side", event.target.value)}
              style={{ minHeight: "34px", padding: "0 8px", borderRadius: "3px", border: "1px solid var(--ae-border, #8FA0AA)", background: "var(--ae-surface-1, #FAFCFA)", color: "var(--ae-text-hi, #12233F)", fontSize: "12px" }}
            >
              <option value="">All</option><option value="buy">Buy</option><option value="sell">Sell</option>
            </select>
          </label>
          <label style={{ display: "inline-flex", alignItems: "center", gap: "6px", fontFamily: "var(--ae-font-mono)", fontSize: "10px", fontWeight: 600, letterSpacing: "0.06em", textTransform: "uppercase", color: "var(--ae-text-2, #4A5C6E)" }}>
            Status
            <select
              value={filters.status}
              onChange={event => patch("status", event.target.value)}
              style={{ minHeight: "34px", padding: "0 8px", borderRadius: "3px", border: "1px solid var(--ae-border, #8FA0AA)", background: "var(--ae-surface-1, #FAFCFA)", color: "var(--ae-text-hi, #12233F)", fontSize: "12px" }}
            >
              <option value="">All</option><option value="open">Open</option><option value="partial">Partial</option><option value="filled">Filled</option>
            </select>
          </label>
        </div>}
      </div>

      {view === "prices" && <PriceLab />}

      {view === "orders" && <article className="cw-card world-os-workspace-card" style={MARKET_CARD_STYLE}>
        <header style={MARKET_CARD_HEAD_STYLE}><div><p className="world-os-kicker" style={{ margin: 0, color: "var(--ae-text-3, #526476)" }}>Equity order book</p><h3 style={{ margin: "2px 0 0", color: "var(--ae-text-hi, #12233F)" }}>Orders</h3></div></header>
        <div style={{ padding: "10px 12px" }}>
          <WorkspaceTable caption="Equity orders" rows={orders}
            empty={filtering && model.orders.length
              ? filteredEmpty("orders", model.orders.length)
              : "The order book is empty at this tick; no activity is inferred."}
            columns={[
              { key: "tick", label: "Tick", render: row => <span style={{ fontFamily: "var(--ae-font-mono)" }}>{text(row.tick)}</span> },
              { key: "side", label: "Side", render: row => <MarketPill value={row.side} /> },
              { key: "firm", label: "Organization", render: row => row.firm_id ? <Link to={organizationUrl(row.firm_id)} style={{ fontWeight: 600, color: "var(--ae-accent, #2457D6)" }}>{text(row.firm_name, `Organization ${row.firm_id}`)}</Link> : "—" },
              { key: "qty", label: "Quantity (shares)", render: row => <span style={{ fontFamily: "var(--ae-font-mono)", fontVariantNumeric: "tabular-nums" }}>{measured(row.qty, "shares")}</span> },
              { key: "remaining", label: "Remaining (shares)", render: row => <span style={{ fontFamily: "var(--ae-font-mono)", fontVariantNumeric: "tabular-nums" }}>{measured(row.qty_remaining, "shares")}</span> },
              { key: "price", label: "Limit (cents, firm currency)", render: row => <span style={{ fontFamily: "var(--ae-font-mono)", fontVariantNumeric: "tabular-nums" }}>{measured(row.limit_price_cents, "cents")}</span> },
              { key: "status", label: "Status", render: row => <MarketPill value={row.status} /> },
            ]} />
        </div>
      </article>}

      {view === "trades" && <article className="cw-card world-os-workspace-card" style={MARKET_CARD_STYLE}>
        <header style={MARKET_CARD_HEAD_STYLE}><div><p className="world-os-kicker" style={{ margin: 0, color: "var(--ae-text-3, #526476)" }}>Executed equity records</p><h3 style={{ margin: "2px 0 0", color: "var(--ae-text-hi, #12233F)" }}>Trades</h3></div></header>
        <div style={{ padding: "10px 12px" }}>
          <WorkspaceTable caption="Equity trades" rows={model.trades as MarketRow[]} empty="No equity executions are committed at this tick."
            columns={[
              { key: "tick", label: "Tick", render: row => <span style={{ fontFamily: "var(--ae-font-mono)" }}>{text(row.tick)}</span> },
              { key: "firm", label: "Organization", render: row => row.firm_id ? <Link to={organizationUrl(row.firm_id)} style={{ fontWeight: 600, color: "var(--ae-accent, #2457D6)" }}>{text(row.firm_name, `Organization ${row.firm_id}`)}</Link> : "—" },
              { key: "qty", label: "Quantity (shares)", render: row => <span style={{ fontFamily: "var(--ae-font-mono)", fontVariantNumeric: "tabular-nums" }}>{measured(row.qty, "shares")}</span> },
              { key: "price", label: "Price (cents, firm currency)", render: row => <span style={{ fontFamily: "var(--ae-font-mono)", fontWeight: 600, fontVariantNumeric: "tabular-nums", color: "var(--ae-text-hi, #12233F)" }}>{measured(row.price_cents, "cents")}</span> },
            ]} />
        </div>
      </article>}

      {view === "fx" && <div className="world-os-market-stack" style={{ display: "grid", gap: "12px" }}>
        <article className="cw-card world-os-workspace-card" style={MARKET_CARD_STYLE}>
          <header style={MARKET_CARD_HEAD_STYLE}><div><p className="world-os-kicker" style={{ margin: 0, color: "var(--ae-text-3, #526476)" }}>FX order book</p><h3 style={{ margin: "2px 0 0", color: "var(--ae-text-hi, #12233F)" }}>FX orders</h3></div></header>
          <div style={{ padding: "10px 12px" }}>
            <WorkspaceTable caption="FX orders" rows={fxOrders}
              empty={filtering && model.fxOrders.length
                ? filteredEmpty("FX orders", model.fxOrders.length)
                : "The FX order book is empty at this tick."}
              columns={[
                { key: "tick", label: "Tick", render: row => <span style={{ fontFamily: "var(--ae-font-mono)" }}>{text(row.tick)}</span> },
                { key: "pair", label: "Base / quote", render: row => <span style={{ fontFamily: "var(--ae-font-mono)", fontWeight: 600 }}>{`${text(row.baseCurrency)} / ${text(row.quoteCurrency)}`}</span> },
                { key: "side", label: "Side", render: row => <MarketPill value={row.side} /> },
                { key: "qty", label: "Base quantity", render: row => <span style={{ fontFamily: "var(--ae-font-mono)", fontVariantNumeric: "tabular-nums" }}>{measured(row.qty, text(row.baseCurrency, "base units"))}</span> },
                { key: "rate", label: "Limit (ppm)", render: row => <span style={{ fontFamily: "var(--ae-font-mono)", fontVariantNumeric: "tabular-nums" }}>{measured(row.limit_rate_ppm, "ppm")}</span> },
                { key: "status", label: "Status", render: row => <MarketPill value={row.status} /> },
              ]} />
          </div>
        </article>
        <article className="cw-card world-os-workspace-card" style={MARKET_CARD_STYLE}>
          <header style={MARKET_CARD_HEAD_STYLE}><div><p className="world-os-kicker" style={{ margin: 0, color: "var(--ae-text-3, #526476)" }}>FX executions</p><h3 style={{ margin: "2px 0 0", color: "var(--ae-text-hi, #12233F)" }}>FX trades</h3></div></header>
          <div style={{ padding: "10px 12px" }}>
            <WorkspaceTable caption="FX trades" rows={model.fxTrades as MarketRow[]} empty="No FX executions are committed at this tick."
              columns={[
                { key: "tick", label: "Tick", render: row => <span style={{ fontFamily: "var(--ae-font-mono)" }}>{text(row.tick)}</span> },
                { key: "pair", label: "Base / quote", render: row => <span style={{ fontFamily: "var(--ae-font-mono)", fontWeight: 600 }}>{`${text(row.baseCurrency)} / ${text(row.quoteCurrency)}`}</span> },
                { key: "base", label: "Base quantity", render: row => <span style={{ fontFamily: "var(--ae-font-mono)", fontVariantNumeric: "tabular-nums" }}>{measured(row.base_qty, text(row.baseCurrency, "base units"))}</span> },
                { key: "quote", label: "Quote quantity", render: row => <span style={{ fontFamily: "var(--ae-font-mono)", fontVariantNumeric: "tabular-nums" }}>{measured(row.quote_qty, text(row.quoteCurrency, "quote units"))}</span> },
                { key: "rate", label: "Rate (ppm)", render: row => <span style={{ fontFamily: "var(--ae-font-mono)", fontWeight: 600, fontVariantNumeric: "tabular-nums" }}>{measured(row.rate_ppm, "ppm")}</span> },
              ]} />
          </div>
        </article>
      </div>}

      {view === "circuits" && <article className="cw-card world-os-workspace-card" style={MARKET_CARD_STYLE}>
        <header style={MARKET_CARD_HEAD_STYLE}><div><p className="world-os-kicker" style={{ margin: 0, color: "var(--ae-text-3, #526476)" }}>Committed safety events</p><h3 style={{ margin: "2px 0 0", color: "var(--ae-text-hi, #12233F)" }}>Circuit breakers</h3></div></header>
        <div style={{ padding: "10px 12px" }}>
          <WorkspaceTable caption="Circuit breaker events" rows={model.circuitBreakers as MarketRow[]} empty="No circuit-breaker event is committed at this tick."
            columns={[
              { key: "tick", label: "Tick", render: row => <span style={{ fontFamily: "var(--ae-font-mono)" }}>{text(row.tick)}</span> },
              { key: "kind", label: "Event", render: row => <Link to={investigationUrl(row.id)} style={{ fontWeight: 600, color: "var(--ae-accent, #2457D6)" }}>{text(row.kind, `Event ${row.id}`)}</Link> },
              { key: "importance", label: "Importance", render: row => <MarketPill value={row.importance} /> },
            ]} />
        </div>
      </article>}
    </WorkspaceState>
  </section>;
}
