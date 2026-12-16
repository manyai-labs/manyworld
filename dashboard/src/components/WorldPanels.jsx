import { formatTrust, money, number, percent } from "../api";
import { Badge, Empty, Panel } from "./ui";

export function BanksPanel({ banks }) {
  return (
    <Panel title="Banks" eyebrow="Trust beside fundamentals" className="col-span-full lg:col-span-4">
      <div className="scrollbar max-h-[350px] overflow-auto">
        {banks.length ? <table className="data-table cw-table">
          <thead><tr><th>Bank</th><th>Deposits</th><th>Reserves</th><th>Trust</th><th>Status</th></tr></thead>
          <tbody>{banks.map(bank => <tr key={bank.id}>
            <td className="font-semibold text-[var(--ae-text-hi,#12233F)]">{bank.name}</td>
            <td className="tabular font-mono text-[var(--ae-text,#263A53)]">{money(bank.deposits_cents)}</td>
            <td>
              <div className="tabular font-mono text-[var(--ae-text,#263A53)]">{money(bank.reserves_cents)}</div>
              <div className="font-mono text-[10px] text-[var(--ae-text-3,#526476)]">{percent(bank.reserve_ratio)}</div>
            </td>
            <td>
              <div className="mb-1 flex justify-between gap-2 tabular font-mono text-[var(--ae-text,#263A53)]"><span>{formatTrust(bank.avg_trust)}</span></div>
              <div className="h-1.5 w-16 overflow-hidden rounded-[2px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-2,#E5ECE9)]">
                <div className="h-full bg-[var(--ae-accent,#2457D6)]" style={{ width: `${Math.max(0, Math.min(100, Number(bank.avg_trust || 0) * 100))}%` }} />
              </div>
            </td>
            <td><Badge tone={bank.status === "open" ? "good" : "bad"}>{bank.status}</Badge></td>
          </tr>)}</tbody>
        </table> : <Empty>Banks appear after genesis.</Empty>}
      </div>
      <p className="border-t border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-2,#E5ECE9)] px-4 py-2.5 text-[11px] leading-relaxed text-[var(--ae-text-2,#4A5C6E)]">
        Reserve pressure follows actual deposit movement. Trust is the average belief agents hold, so narrative and balance-sheet risk stay visibly separate.
      </p>
    </Panel>
  );
}

export function FirmsPanel({ firms }) {
  const ticker = firms.filter(firm => firm.status === "listed" && firm.last_stock_price != null);
  return (
    <Panel title="Firms & exchange" eyebrow="Production · payroll · price discovery" className="col-span-full lg:col-span-5">
      <div role="group" className="flex min-h-10 items-center gap-2 overflow-x-auto border-b border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-2,#E5ECE9)] px-4 py-2" aria-label="Live stock ticker">
        <span className="shrink-0 font-mono text-[10px] font-semibold uppercase tracking-[.08em] text-[var(--ae-text-3,#526476)]">Ticker</span>
        {ticker.length ? ticker.map(firm => (
          <span key={firm.id} className="inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-[3px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-1,#FAFCFA)] px-2 py-0.5 text-[11px]">
            <strong className="font-semibold text-[var(--ae-text-hi,#12233F)]">{firm.name}</strong>
            <span className="tabular font-mono font-semibold text-[var(--ae-accent,#2457D6)]">{money(firm.last_stock_price, false)}</span>
          </span>
        )) : <span className="font-mono text-[10px] text-[var(--ae-text-3,#526476)]">Awaiting the first agent-priced trade</span>}
      </div>
      <div role="region" aria-label="Firms and exchange records" tabIndex={0} className="scrollbar max-h-[430px] overflow-auto">
        {firms.length ? <table className="data-table cw-table">
          <thead><tr><th>Firm</th><th>Status</th><th>Team</th><th>Goods</th><th>Stock</th><th>Cash</th></tr></thead>
          <tbody>{firms.map(firm => <tr key={firm.id}>
            <td>
              <div className="font-semibold text-[var(--ae-text-hi,#12233F)]">{firm.name}</div>
              <div className="font-mono text-[10px] text-[var(--ae-text-3,#526476)]">{firm.sector || firm.product || "—"}</div>
            </td>
            <td><Badge tone={firm.status === "bankrupt" ? "bad" : firm.status === "listed" ? "good" : "neutral"}>{firm.status}</Badge></td>
            <td className="tabular font-mono text-[var(--ae-text,#263A53)]">{firm.employees}</td>
            <td className="tabular font-mono text-[var(--ae-text,#263A53)]">{money(firm.price_cents, false)}</td>
            <td className="tabular font-mono font-semibold text-[var(--ae-accent,#2457D6)]">{money(firm.last_stock_price, false)}</td>
            <td className="tabular font-mono text-[var(--ae-text,#263A53)]">{money(firm.cash_cents)}</td>
          </tr>)}</tbody>
        </table> : <Empty>Firms appear after genesis.</Empty>}
      </div>
    </Panel>
  );
}

export function InstitutionsPanel({ institutions }) {
  const gov = institutions?.government;
  const vc = institutions?.vc;
  const health = institutions?.health;
  return (
    <Panel title="Public & private institutions" eyebrow="Fiscal · VC · healthcare" className="col-span-full lg:col-span-3">
      {/* Only the summary is passed in, so a null cannot tell a first load from a
          failed /api/institutions request; the copy claims neither. */}
      {!institutions ? <Empty>Institution summary unavailable.</Empty> : <div className="divide-y divide-[var(--ae-divider,#DCE3E5)]">
        <article className="p-4">
          <div className="mb-2 flex items-center justify-between gap-2">
            <strong className="font-mono text-[11px] font-semibold uppercase tracking-[.08em] text-[var(--ae-text-hi,#12233F)]">Government</strong>
            <Badge tone={gov?.enabled ? "good" : "neutral"}>{gov?.enabled ? "active" : "disabled"}</Badge>
          </div>
          {gov?.enabled && <dl className="grid grid-cols-2 gap-x-3 gap-y-1.5 text-xs">
            <dt className="text-[var(--ae-text-2,#4A5C6E)]">Tax rate</dt>
            <dd className="text-right tabular font-mono font-semibold text-[var(--ae-text-hi,#12233F)]">{number(gov.tax_rate_bps / 100, 1)}%</dd>
            <dt className="text-[var(--ae-text-2,#4A5C6E)]">Benefit</dt>
            <dd className="text-right tabular font-mono font-semibold text-[var(--ae-text-hi,#12233F)]">{money(gov.unemployment_benefit_cents)}</dd>
            <dt className="text-[var(--ae-text-2,#4A5C6E)]">Treasury</dt>
            <dd className="text-right tabular font-mono font-semibold text-[var(--ae-text-hi,#12233F)]">{money(gov.treasury_cents)}</dd>
          </dl>}
        </article>
        <article className="p-4">
          <div className="mb-2 flex items-center justify-between gap-2">
            <strong className="font-mono text-[11px] font-semibold uppercase tracking-[.08em] text-[var(--ae-text-hi,#12233F)]">Venture capital</strong>
            <Badge tone={vc?.exists ? "good" : "neutral"}>{vc?.exists ? "funded" : "none"}</Badge>
          </div>
          {vc?.exists && <div className="text-xs text-[var(--ae-text,#263A53)]">
            <span className="text-[var(--ae-text-2,#4A5C6E)]">Dry powder </span>
            <span className="tabular font-mono font-semibold text-[var(--ae-text-hi,#12233F)]">{money(vc.fund_cents)}</span>
            <div className="mt-1 font-mono text-[11px] text-[var(--ae-text-3,#526476)]">{vc.portfolio?.length || 0} portfolio positions</div>
          </div>}
        </article>
        <article className="p-4">
          <div className="mb-2 flex items-center justify-between gap-2">
            <strong className="font-mono text-[11px] font-semibold uppercase tracking-[.08em] text-[var(--ae-text-hi,#12233F)]">Health economy</strong>
            <Badge tone={Number(health?.epidemic_multiplier || 1) > 1 ? "bad" : "good"}>×{number(health?.epidemic_multiplier || 1, 1)}</Badge>
          </div>
          <div className="space-y-1 text-xs text-[var(--ae-text,#263A53)]">
            <div>{health?.hospital?.name || "No hospital"}</div>
            <div>{health?.insurer?.name || "No insurer"}</div>
            <div className="tabular font-mono text-[11px] text-[var(--ae-text-3,#526476)]">{health?.insured_count || 0} insured agents</div>
          </div>
        </article>
      </div>}
    </Panel>
  );
}
