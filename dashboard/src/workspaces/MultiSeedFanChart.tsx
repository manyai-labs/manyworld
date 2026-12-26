import { useMemo } from "react";
import { buildFanChartModel, formatStudioNumber } from "./counterfactualStudioModel.js";
import { ARM_PALETTE } from "./counterfactualStudioTypes";

export function MultiSeedFanChart({
  metric,
  fanMap,
}: {
  metric: string;
  fanMap:
    | Record<string, Array<{ tick: number; mean?: number | null; p10?: number | null; p90?: number | null }>>
    | undefined;
}) {
  const model = useMemo(() => buildFanChartModel(fanMap), [fanMap]);
  if (!model.hasData) {
    return (
      <p className="cf-studio__notice">
        No multi-seed Parquet trajectory points recorded for <code>{metric}</code>.
      </p>
    );
  }

  const W = 640;
  const H = 230;
  const padL = 62;
  const padR = 18;
  const padT = 16;
  const padB = 34;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;

  const xOf = (tick: number) =>
    padL + ((tick - model.minTick) / Math.max(1, model.maxTick - model.minTick)) * plotW;
  const yOf = (val: number) =>
    padT + (1 - (val - model.minVal) / Math.max(1e-9, model.maxVal - model.minVal)) * plotH;

  const yTicks = [0, 0.25, 0.5, 0.75, 1].map((frac) => ({
    y: padT + frac * plotH,
    val: model.maxVal - frac * (model.maxVal - model.minVal),
  }));
  const xStep = Math.max(1, Math.ceil((model.maxTick - model.minTick) / 6));
  const xTicks: number[] = [];
  for (let t = model.minTick; t <= model.maxTick; t += xStep) xTicks.push(t);
  if (xTicks[xTicks.length - 1] !== model.maxTick) xTicks.push(model.maxTick);

  return (
    <div style={{ display: "grid", gap: "8px" }}>
      <svg
        className="cf-studio__fan-svg"
        viewBox={`0 0 ${W} ${H}`}
        role="img"
        aria-label={`Multi-seed fan chart for ${metric} showing p10 to p90 intervals and mean per arm`}
      >
        {yTicks.map((yt, idx) => (
          <g key={idx}>
            <line
              x1={padL}
              x2={W - padR}
              y1={yt.y}
              y2={yt.y}
              stroke="currentColor"
              strokeOpacity="0.14"
              strokeDasharray="3 3"
            />
            <text
              x={padL - 8}
              y={yt.y + 3.5}
              textAnchor="end"
              fontSize="10"
              fill="currentColor"
              opacity="0.72"
            >
              {formatStudioNumber(yt.val, { digits: 2 })}
            </text>
          </g>
        ))}

        {xTicks.map((tick) => (
          <text
            key={tick}
            x={xOf(tick)}
            y={H - 12}
            textAnchor="middle"
            fontSize="10"
            fill="currentColor"
            opacity="0.72"
          >
            Day {tick}
          </text>
        ))}

        {model.arms.map((series, idx) => {
          const color = ARM_PALETTE[idx % ARM_PALETTE.length];
          const upper = series.points.map((p) => `${xOf(p.tick).toFixed(1)},${yOf(p.p90).toFixed(1)}`);
          const lower = [...series.points]
            .reverse()
            .map((p) => `${xOf(p.tick).toFixed(1)},${yOf(p.p10).toFixed(1)}`);
          const bandPath = `M ${upper.join(" L ")} L ${lower.join(" L ")} Z`;
          const meanPath = series.points
            .map((p, i) => `${i === 0 ? "M" : "L"} ${xOf(p.tick).toFixed(1)},${yOf(p.mean).toFixed(1)}`)
            .join(" ");
          return (
            <g key={series.arm}>
              <path d={bandPath} fill={color} fillOpacity="0.16" />
              <path d={meanPath} fill="none" stroke={color} strokeWidth="2.4" />
              {series.points.map((p) => (
                <circle key={p.tick} cx={xOf(p.tick)} cy={yOf(p.mean)} r="2.6" fill={color} />
              ))}
            </g>
          );
        })}
      </svg>
      <div className="cf-studio__legend" aria-label="Fan chart arm legend">
        {model.arms.map((series, idx) => (
          <span key={series.arm} className="cf-studio__legend-item">
            <span
              className="cf-studio__swatch"
              style={{ background: ARM_PALETTE[idx % ARM_PALETTE.length] }}
            />
            <strong>{series.arm}</strong> (mean line · shaded p10–p90)
          </span>
        ))}
      </div>
    </div>
  );
}
