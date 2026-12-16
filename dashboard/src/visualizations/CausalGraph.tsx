import { useMemo, useState } from "react";
import type { CausalEdge, CausalNode, StableReference } from "../generated/worldOs";

function key(ref: StableReference): string { return `${ref.kind}:${ref.id}`; }

/* Zoom moves in .2 steps and floats accumulate: four zoom-ins give
   1.7999999999999998, which the readout shows as 180% while the + button stays
   enabled and does nothing. One decimal is the step's own precision, so the
   clamp lands exactly on its bounds. */
export const clampGraphZoom = (value: number) => Math.round(Math.min(1.8, Math.max(.7, value)) * 10) / 10;

export function CausalGraph({
  nodes, edges, selected, onSelect,
}: {
  nodes: CausalNode[];
  edges: CausalEdge[];
  selected: string | null;
  onSelect: (ref: StableReference) => void;
}) {
  const [zoom, setZoom] = useState(1);
  const positioned = useMemo(() => nodes.map((node, index) => {
    const angle = (Math.PI * 2 * index) / Math.max(1, nodes.length) - Math.PI / 2;
    const radius = nodes.length < 4 ? 105 : 145;
    return { node, x: 240 + Math.cos(angle) * radius, y: 190 + Math.sin(angle) * radius };
  }), [nodes]);
  const byKey = new Map(positioned.map(item => [key(item.node), item]));
  if (nodes.length > 120 || typeof SVGSVGElement === "undefined") {
    return <div className="world-os-graph-fallback rounded-[8px] border border-dashed border-[var(--ae-caution,#B4690E)] bg-[var(--ae-wash-caution,#FDF4E1)] p-4 text-xs text-[var(--ae-ink-caution,#6E3F04)]" role="status">
      Graph renderer fallback active. Use the synchronized semantic table for this bounded large state.
    </div>;
  }
  const changeZoom = (value: number) => setZoom(clampGraphZoom(value));
  const btnCls = "inline-flex min-h-[28px] min-w-[28px] items-center justify-center rounded-[3px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-1,#FAFCFA)] px-2 text-xs font-semibold text-[var(--ae-text-hi,#12233F)] hover:bg-[var(--ae-surface-2,#E5ECE9)] hover:border-[var(--ae-accent,#2457D6)] disabled:cursor-not-allowed disabled:bg-[var(--ae-disabled-bg,#EAEFED)] disabled:text-[var(--ae-disabled-ink,#647485)] focus-visible:outline-2 focus-visible:outline-[var(--ae-focus,#2457D6)] focus-visible:outline-offset-2";
  return <div className="world-os-graph-viewport relative overflow-hidden rounded-[3px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-1,#FAFCFA)]">
    <div
      className="world-os-graph-controls flex items-center justify-end gap-1.5 border-b border-[var(--ae-divider,#DCE3E5)] bg-[var(--ae-surface-2,#E5ECE9)] px-2.5 py-1.5"
      role="group"
      aria-label="Causal graph zoom"
    >
      <button type="button" className={btnCls} onClick={() => changeZoom(zoom - .2)} aria-label="Zoom out" disabled={zoom <= .7}>−</button>
      <output className="min-w-[44px] text-center font-mono text-[11px] font-semibold tabular-nums text-[var(--ae-text-2,#4A5C6E)]" aria-live="polite">{Math.round(zoom * 100)}%</output>
      <button type="button" className={btnCls} onClick={() => changeZoom(zoom + .2)} aria-label="Zoom in" disabled={zoom >= 1.8}>+</button>
      <button type="button" className={btnCls} onClick={() => setZoom(1)} aria-label="Reset graph zoom">Reset</button>
    </div>
    <svg
      className="world-os-causal-graph block w-full bg-[var(--ae-surface-1,#FAFCFA)]"
      viewBox="0 0 480 380"
      role="group"
      aria-label="Causal graph"
    >
      <defs>
        <pattern id="causal-survey-grid" width="32" height="32" patternUnits="userSpaceOnUse">
          <path
            d="M 32 0 L 0 0 0 32"
            fill="none"
            stroke="var(--ae-divider, #DCE3E5)"
            strokeWidth="0.75"
          />
        </pattern>
        <marker id="causal-arrow" markerWidth="8" markerHeight="8" refX="6" refY="3" orient="auto">
          <path d="M0,0 L0,6 L7,3 z" style={{ fill: "var(--ae-accent, #2457D6)" }} />
        </marker>
      </defs>
      <rect x="0" y="0" width="480" height="380" fill="url(#causal-survey-grid)" />
      <g className="world-os-graph-canvas" transform={`translate(240 190) scale(${zoom}) translate(-240 -190)`}>
        {edges.map(edge => {
          const sourceKey = key(edge.source);
          const targetKey = key(edge.target);
          const source = byKey.get(sourceKey);
          const target = byKey.get(targetKey);
          if (!source || !target) return null;
          const activeEdge = selected !== null && (sourceKey === selected || targetKey === selected);
          return <g key={edge.id}>
            <line
              x1={source.x}
              y1={source.y}
              x2={target.x}
              y2={target.y}
              markerEnd="url(#causal-arrow)"
              style={{
                stroke: activeEdge ? "var(--ae-accent, #2457D6)" : "var(--ae-border, #8FA0AA)",
                strokeWidth: activeEdge ? 1.8 : 1.25,
              }}
            />
            <text
              x={(source.x + target.x) / 2}
              y={(source.y + target.y) / 2}
              textAnchor="middle"
              style={{
                fill: activeEdge ? "var(--ae-text-hi, #12233F)" : "var(--ae-text-2, #4A5C6E)",
                stroke: "var(--ae-surface-1, #FAFCFA)",
                strokeWidth: 3.5,
                paintOrder: "stroke",
                fontSize: "7.5px",
                fontFamily: "var(--ae-font-mono, Cascadia Code, monospace)",
              }}
            >
              {edge.relation}
            </text>
          </g>;
        })}
        {positioned.map(({ node, x, y }) => {
          const isSelected = selected === key(node);
          return <g
            key={key(node)}
            role="button"
            tabIndex={0}
            aria-label={`${node.kind} ${node.id} at tick ${node.tick}`}
            className={isSelected ? "selected" : ""}
            transform={`translate(${x} ${y})`}
            onClick={() => onSelect(node)}
            onKeyDown={event => {
              if (event.key === "Enter" || event.key === " ") { event.preventDefault(); onSelect(node); }
            }}
          >
            {isSelected && (
              <circle
                r="33"
                style={{
                  fill: "none",
                  stroke: "var(--ae-accent, #2457D6)",
                  strokeWidth: 1.25,
                  strokeDasharray: "3 2",
                }}
              />
            )}
            <circle
              r="27"
              style={{
                fill: isSelected ? "var(--ae-wash-accent, #EAF0FC)" : "var(--ae-surface-1, #FAFCFA)",
                stroke: isSelected ? "var(--ae-accent, #2457D6)" : "var(--ae-border, #8FA0AA)",
                strokeWidth: isSelected ? 2.5 : 1.5,
              }}
            />
            <text
              textAnchor="middle"
              y="-2"
              style={{
                fill: "var(--ae-text-hi, #12233F)",
                stroke: "none",
                fontSize: "7px",
                fontWeight: 650,
                fontFamily: "var(--ae-font-mono, Cascadia Code, monospace)",
              }}
            >
              {node.kind.replace("action_proposal", "proposal")}
            </text>
            <text
              textAnchor="middle"
              y="11"
              style={{
                fill: isSelected ? "var(--ae-accent, #2457D6)" : "var(--ae-text-2, #4A5C6E)",
                stroke: "none",
                fontSize: "7px",
                fontFamily: "var(--ae-font-mono, Cascadia Code, monospace)",
              }}
            >
              {node.id}
            </text>
          </g>;
        })}
      </g>
    </svg>
  </div>;
}
