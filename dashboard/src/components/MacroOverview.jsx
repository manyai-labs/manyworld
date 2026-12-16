import { useId } from "react";
import { Area, AreaChart, ResponsiveContainer, Tooltip } from "recharts";
import { formatMetricDelta, formatMetricValue } from "../api";
import { rollingSumSeries } from "../metrics";
import { Panel } from "./ui";
import { metricAvailabilityText, metricDelta } from "../lib/metricSeries.js";

const DEFINITIONS = [
  ["gdp_proxy_30d", "30-day output", "Rolling final-goods sales; wages are reported separately", "var(--ae-pos, #6A8418)"],
  ["labor_income", "30-day labor income", "Rolling gross wages paid during this day and the preceding 29 days", "var(--ae-caution, #B4690E)"],
  ["cpi", "Price level", "Goods-price index", "var(--ae-caution, #B4690E)"],
  ["unemployment", "Unemployment", "Living, non-retired working-age citizens without active employment or an operating firm", "var(--ae-neg, #E44732)"],
  ["index", "Market index", "Listed-firm prices", "var(--ae-accent, #2457D6)"],
  ["policy_rate", "Policy rate", "Central-bank rate", "var(--ae-accent, #2457D6)"],
  ["money_supply", "Money supply", "Deposits in circulation", "var(--ae-cyan, #48AEB0)"],
  ["gini", "Legacy account Gini", "All citizen accounts; currencies are not separated. This is not wallet-cash or net-wealth inequality.", "var(--ae-text-2, #4A5C6E)"],
  ["sentiment", "Sentiment", "Average belief", "var(--ae-cyan, #48AEB0)"],
];

export function macroGradientId(prefix, key) {
  const safePrefix = String(prefix || "macro").replace(/[^a-zA-Z0-9_-]/g, "");
  return `${safePrefix || "macro"}-fill-${key}`;
}

export function MacroOverview({ metrics }) {
  const gradientPrefix = useId();
  return (
    <Panel title="Macro pulse" eyebrow="Engine-measured · never narrated" className="col-span-full">
      <div className="grid grid-cols-2 gap-px bg-[var(--ae-border-soft,#C8D0D3)] sm:grid-cols-3 xl:grid-cols-9">
        {DEFINITIONS.map(([key, label, help, color]) => {
          const sourceSeries = metrics[key] || [];
          const series = key === "labor_income" ? rollingSumSeries(sourceSeries, 30) : sourceSeries;
          const latest = series.at(-1)?.value;
          const delta = metricDelta(series);
          const unavailable = metricAvailabilityText(series.at(-1));
          const residentRate = (key === "unemployment" || key === "sentiment") && series.at(-1)?.status != null;
          const description = residentRate ? (key === "unemployment"
            ? "Resident citizens aged 18–64, not retired, without active employment or a firm operator role"
            : "Recorded sentiment among resident citizens") : help;
          const gradientId = macroGradientId(gradientPrefix, key);
          const deltaStyle = delta > 0
            ? { background: "var(--ae-wash-pos, #EDF5D1)", color: "var(--ae-ink-pos, #12233F)" }
            : delta < 0
              ? { background: "var(--ae-wash-neg, #FCECE9)", color: "var(--ae-ink-neg, #8F1F12)" }
              : { background: "var(--ae-surface-2, #E5ECE9)", color: "var(--ae-text-2, #4A5C6E)" };
          return (
            <article key={key} className="min-w-0 bg-[var(--ae-surface-1,#FAFCFA)] px-3 py-3" title={description} aria-label={label}>
              <div className="truncate font-mono text-[10px] font-semibold uppercase tracking-[.08em] text-[var(--ae-text-3,#526476)]">{label}</div>
              <div className="mt-1 flex flex-wrap items-baseline gap-1.5">
                <strong className="tabular truncate font-mono text-base font-semibold text-[var(--ae-text-hi,#12233F)]">{formatMetricValue(key, latest)}</strong>
                {delta !== null && <span className="tabular whitespace-nowrap rounded-[3px] px-1.5 py-0.5 font-mono text-[10px] font-semibold" style={deltaStyle}>{formatMetricDelta(key, delta)}</span>}
              </div>
              {unavailable && <p className="mt-1 text-[10px] text-[var(--ae-text-2,#4A5C6E)]" role="status">
                Unavailable at t{series.at(-1).tick}. {unavailable}
              </p>}
              <div className="mt-2 h-10" aria-hidden="true">
                {series.length > 1 ? (
                  <ResponsiveContainer width="100%" height="100%">
                    <AreaChart data={series} accessibilityLayer={false} margin={{ top: 2, right: 0, bottom: 0, left: 0 }}>
                      <defs><linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor={color} stopOpacity={.28}/><stop offset="100%" stopColor={color} stopOpacity={0}/></linearGradient></defs>
                      <Tooltip content={() => null} />
                      <Area type="monotone" dataKey="value" stroke={color} strokeWidth={1.75} fill={`url(#${gradientId})`} isAnimationActive={false} connectNulls={false} />
                    </AreaChart>
                  </ResponsiveContainer>
                ) : (
                  <div className="pt-3 font-mono text-[10px] leading-tight text-[var(--ae-text-3,#526476)]">
                    {key === "index"
                      ? (series.length ? "Awaiting another market close" : "Awaiting first listed firm")
                      : "Awaiting metric history"}
                  </div>
                )}
              </div>
            </article>
          );
        })}
      </div>
    </Panel>
  );
}

export default MacroOverview;
