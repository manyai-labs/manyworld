import type { MutableRefObject } from "react";
import {
  MAP_VIEW_H,
  MAP_VIEW_W,
  ROAD_HALF_WIDTH,
  computeVehiclePosition,
  type CityGrid,
} from "./cityIsoLayout";
import type { CivCitizen, Palette } from "./civilizationMapTypes";

export function IslandGroundContent({
  grid,
  pal,
}: {
  grid: CityGrid;
  pal: Palette;
}) {
  const g0 = grid.project(grid.minX, grid.minY);
  const g1 = grid.project(grid.maxX, grid.minY);
  const g2 = grid.project(grid.maxX, grid.maxY + grid.canalDepth);
  const g3 = grid.project(grid.minX, grid.maxY + grid.canalDepth);
  const slabDepth = 20;

  return (
    <g aria-hidden="true">
      <polygon
        points={`${g0.x},${g0.y + 34} ${g1.x},${g1.y + 34} ${g2.x},${g2.y + 38} ${g3.x},${g3.y + 34}`}
        fill={pal.shadow}
        opacity="0.55"
      />
      <polygon points={`${g3.x},${g3.y} ${g2.x},${g2.y} ${g2.x},${g2.y + slabDepth} ${g3.x},${g3.y + slabDepth}`} fill={pal.slabSideL} />
      <polygon points={`${g2.x},${g2.y} ${g1.x},${g1.y} ${g1.x},${g1.y + slabDepth} ${g2.x},${g2.y + slabDepth}`} fill={pal.slabSideR} />
      <line x1={g3.x} y1={g3.y + 8} x2={g2.x} y2={g2.y + 8} stroke={pal.slabStrata} strokeWidth="2.2" />
      <line x1={g2.x} y1={g2.y + 8} x2={g1.x} y2={g1.y + 8} stroke={pal.slabStrata} strokeWidth="2.2" opacity="0.65" />
      <polygon
        points={grid.rectPolygon(grid.minX, grid.minY, grid.maxX - grid.minX, grid.maxY - grid.minY)}
        fill={pal.grass}
      />
      <polygon
        points={grid.rectPolygon(grid.minX, grid.maxY, grid.maxX - grid.minX, grid.canalDepth)}
        fill={pal.water}
      />
      <polygon
        points={grid.rectPolygon(grid.minX, grid.maxY + 0.92, grid.maxX - grid.minX, 0.43)}
        fill={pal.waterDeep}
        opacity="0.55"
      />
    </g>
  );
}

export function CityInfrastructureContent({
  grid,
  pal,
  theme,
}: {
  grid: CityGrid;
  pal: Palette;
  theme: "dark" | "light";
}) {
  const fc = grid.project(grid.fountainCenter.gx, grid.fountainCenter.gy);

  return (
    <g aria-hidden="true">
      {grid.bridges.map(bx => (
        <g key={`bridge-${bx}`}>
          <polygon points={grid.rectPolygon(bx - 0.38, grid.maxY - 0.04, 0.76, grid.canalDepth + 0.07, 4)} fill={pal.bridge} stroke={pal.roadLine} strokeWidth="1" />
        </g>
      ))}
      {grid.blocks.map(blk => (
        <polygon
          key={`blk-${blk.col}-${blk.row}`}
          points={grid.rectPolygon(blk.gx, blk.gy, blk.w, blk.d)}
          fill={blk.isCivicPark ? pal.parkGrass : pal.sidewalk}
          stroke={pal.grassAlt}
          strokeWidth="1"
        />
      ))}
      {grid.districtSigns.map(ds => {
        const pt = grid.project(ds.gx, ds.gy);
        return (
          <text
            key={ds.label}
            x={pt.x}
            y={pt.y}
            textAnchor="middle"
            fill={pal.districtInk}
            fontSize="8.5"
            fontWeight="700"
            letterSpacing="0.09em"
          >
            {ds.label}
          </text>
        );
      })}
      <polygon points={grid.rectPolygon(grid.parkPlazaRect.gx, grid.parkPlazaRect.gy, grid.parkPlazaRect.w, grid.parkPlazaRect.d)} fill={pal.plazaStone} opacity="0.94" />
      <ellipse cx={fc.x} cy={fc.y} rx="21" ry="11" fill={pal.water} stroke={pal.plazaStone} strokeWidth="3" />
      {grid.roadX.map(rx => (
        <g key={`rx-${rx}`}>
          <polygon points={grid.rectPolygon(rx - ROAD_HALF_WIDTH, grid.minY, ROAD_HALF_WIDTH * 2, grid.maxY - grid.minY)} fill={pal.road} />
          {Array.from({ length: grid.rows * 3 }, (_, idx) => 1.6 + Math.floor(idx / 3) * 4 + (idx % 3) * 1.2).map(gy => {
            const p0 = grid.project(rx, gy);
            const p1 = grid.project(rx, gy + 0.52);
            return <line key={`dl-x-${rx}-${gy}`} x1={p0.x} y1={p0.y} x2={p1.x} y2={p1.y} stroke={pal.roadLine} strokeWidth="1.4" strokeDasharray="4 4" />;
          })}
        </g>
      ))}
      {grid.roadY.map(ry => (
        <g key={`ry-${ry}`}>
          <polygon points={grid.rectPolygon(grid.minX, ry - ROAD_HALF_WIDTH, grid.maxX - grid.minX, ROAD_HALF_WIDTH * 2)} fill={pal.road} />
          {Array.from({ length: grid.cols * 3 }, (_, idx) => 1.8 + Math.floor(idx / 3) * 4 + (idx % 3) * 1.2).map(gx => {
            const p0 = grid.project(gx, ry);
            const p1 = grid.project(gx + 0.52, ry);
            return <line key={`dl-y-${ry}-${gx}`} x1={p0.x} y1={p0.y} x2={p1.x} y2={p1.y} stroke={pal.roadLine} strokeWidth="1.4" strokeDasharray="4 4" />;
          })}
        </g>
      ))}
      {grid.roadX.map(rx =>
        grid.roadY.map(ry => {
          const pt = grid.project(rx, ry);
          return <circle key={`xw-${rx}-${ry}`} cx={pt.x} cy={pt.y} r="3.4" fill={pal.crosswalk} opacity="0.34" />;
        }),
      )}
      {grid.lamps.map((lp, idx) => {
        const pt = grid.project(lp.gx, lp.gy);
        return (
          <g key={`lamp-${idx}`}>
            {theme === "dark" && <ellipse cx={pt.x} cy={pt.y} rx="22" ry="11" fill="url(#lc-lamp-glow)" />}
            <line x1={pt.x} y1={pt.y} x2={pt.x} y2={pt.y - 13} stroke={theme === "dark" ? "#94a3b8" : "#475569"} strokeWidth="1.3" />
            <circle cx={pt.x} cy={pt.y - 14} r="2.2" fill={theme === "dark" ? "#fde68a" : "#e2e8f0"} />
          </g>
        );
      })}
    </g>
  );
}

export function CityTreesContent({
  grid,
  pal,
}: {
  grid: CityGrid;
  pal: Palette;
}) {
  return (
    <g aria-hidden="true">
      {grid.trees.map((tr, i) => {
        const pt = grid.project(tr.gx, tr.gy);
        const s = tr.scale;
        return (
          <g key={`tree-${i}`} transform={`translate(${pt.x.toFixed(1)}, ${pt.y.toFixed(1)}) scale(${s})`}>
            <ellipse cx="2.5" cy="2" rx="10" ry="5" fill={pal.shadow} />
            <rect x="-1.6" y="-9" width="3.2" height="10" rx="0.8" fill={pal.trunk} />
            <circle cx="-4" cy="-12" r="5.8" fill={pal.treeShade} />
            <circle cx="4" cy="-11.5" r="5.4" fill={pal.treeMid} />
            <circle cx="0" cy="-16.5" r="6.8" fill={pal.treeTop} />
          </g>
        );
      })}
    </g>
  );
}

export function CivilizationMapSvgDefs({ pal }: { pal: Palette }) {
  return (
    <>
      <defs>
        <linearGradient id="lc-sky-grad" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={pal.skyTop} />
          <stop offset="55%" stopColor={pal.skyMid} />
          <stop offset="100%" stopColor={pal.skyBottom} />
        </linearGradient>
        <radialGradient id="lc-island-glow" cx="50%" cy="54%" r="48%">
          <stop offset="0%" stopColor={pal.islandGlow} stopOpacity="1" />
          <stop offset="100%" stopColor={pal.islandGlow} stopOpacity="0" />
        </radialGradient>
        <radialGradient id="lc-lamp-glow" cx="50%" cy="50%" r="50%">
          <stop offset="0%" stopColor={pal.lampGlow} stopOpacity="1" />
          <stop offset="100%" stopColor={pal.lampGlow} stopOpacity="0" />
        </radialGradient>
        <filter id="lc-arc-glow" x="-30%" y="-30%" width="160%" height="160%">
          <feGaussianBlur stdDeviation="2.5" result="blur" />
          <feMerge>
            <feMergeNode in="blur" />
            <feMergeNode in="SourceGraphic" />
          </feMerge>
        </filter>
      </defs>
      <rect x="0" y="0" width={MAP_VIEW_W} height={MAP_VIEW_H} fill="url(#lc-sky-grad)" />
      <ellipse cx={MAP_VIEW_W / 2} cy={MAP_VIEW_H * 0.56} rx="490" ry="230" fill="url(#lc-island-glow)" aria-hidden="true" />
    </>
  );
}

export function CivilizationMapCanalAmbience({
  grid,
  pal,
  theme,
  boatPt,
  shimmerRefs,
  boatRef,
}: {
  grid: CityGrid;
  pal: Palette;
  theme: "dark" | "light";
  boatPt: { x: number; y: number };
  shimmerRefs: MutableRefObject<Map<number, SVGLineElement>>;
  boatRef: MutableRefObject<SVGGElement | null>;
}) {
  return (
    <>
      {grid.canalShimmers.map((wx, idx) => {
        const a = grid.project(wx, grid.maxY + 0.36 + (idx % 2) * 0.36);
        const b = grid.project(wx + 0.9, grid.maxY + 0.36 + (idx % 2) * 0.36);
        return (
          <line
            key={wx}
            ref={el => {
              if (el) shimmerRefs.current.set(idx, el);
              else shimmerRefs.current.delete(idx);
            }}
            x1={a.x}
            y1={a.y}
            x2={b.x}
            y2={b.y}
            stroke={pal.waterHighlight}
            strokeWidth="1.8"
            strokeOpacity="0.42"
            strokeLinecap="round"
            aria-hidden="true"
          />
        );
      })}
      <g ref={boatRef} transform={`translate(${boatPt.x.toFixed(1)}, ${boatPt.y.toFixed(1)})`} aria-hidden="true">
        <line x1="-22" y1="-6" x2="-6" y2="-2" stroke={pal.waterHighlight} strokeWidth="1.8" strokeOpacity="0.55" strokeLinecap="round" />
        <polygon points="-9,1 7,5 12,1 -4,-3" fill={theme === "dark" ? "#e2e8f0" : "#ffffff"} stroke={pal.outline} strokeWidth="0.7" />
        <rect x="-3" y="-4" width="6" height="4" rx="1" fill={pal.arcPublic} />
      </g>
    </>
  );
}

export function CivilizationMapPlazaAmbience({
  grid,
  pal,
  theme,
  fc,
  fountainRippleRef,
  vehicleRefs,
}: {
  grid: CityGrid;
  pal: Palette;
  theme: "dark" | "light";
  fc: { x: number; y: number };
  fountainRippleRef: MutableRefObject<SVGEllipseElement | null>;
  vehicleRefs: MutableRefObject<Map<string, SVGGElement>>;
}) {
  return (
    <>
      <g aria-hidden="true">
        <ellipse
          ref={fountainRippleRef}
          cx={fc.x}
          cy={fc.y}
          rx={6 + 0.4 * 13}
          ry={3 + 0.4 * 6.5}
          fill="none"
          stroke={pal.waterHighlight}
          strokeOpacity={0.78 - 0.4 * 0.65}
          strokeWidth="1.2"
        />
        <circle cx={fc.x} cy={fc.y - 4.5} r="3" fill={pal.waterHighlight} />
      </g>
      {grid.vehicles.map(v => {
        const pos = computeVehiclePosition(v, 0, grid);
        const pt = grid.project(pos.point.gx, pos.point.gy, 2);
        const bodyCol = v.kind === "shuttle" ? (theme === "dark" ? "#38bdf8" : "#0284c7") : v.kind === "van" ? (theme === "dark" ? "#f59e0b" : "#b45309") : (theme === "dark" ? "#e2e8f0" : "#e44732");
        const len = v.kind === "shuttle" ? 13 : 9;
        return (
          <g
            key={v.id}
            ref={el => {
              if (el) vehicleRefs.current.set(v.id, el);
              else vehicleRefs.current.delete(v.id);
            }}
            transform={`translate(${pt.x.toFixed(1)}, ${pt.y.toFixed(1)})`}
            aria-hidden="true"
          >
            <ellipse cx="0" cy="2" rx={len * 0.6} ry="3.2" fill={pal.shadow} />
            <rect x={-len / 2} y="-4.2" width={len} height="5.2" rx="1.8" fill={bodyCol} stroke={pal.outline} strokeWidth="0.6" />
            <rect x={-len / 4} y="-6.2" width={len / 2} height="2.6" rx="1" fill={theme === "dark" ? "#0f172a" : "#bae6fd"} opacity="0.82" />
          </g>
        );
      })}
    </>
  );
}

export function CitizenSpriteBody({
  citizen,
  jacket,
  theme,
  pal,
  legOffset,
  isHighlighted,
  isHovered,
  isFocused,
  isTalking,
  isDistressed,
  citizenLegLRefs,
  citizenLegRRefs,
}: {
  citizen: CivCitizen;
  jacket: string;
  theme: "dark" | "light";
  pal: Palette;
  legOffset: number;
  isHighlighted: boolean;
  isHovered: boolean;
  isFocused: boolean;
  isTalking: boolean;
  isDistressed: boolean;
  citizenLegLRefs: MutableRefObject<Map<number, SVGLineElement>>;
  citizenLegRRefs: MutableRefObject<Map<number, SVGLineElement>>;
}) {
  return (
    <>
      <ellipse cx="0" cy="2" rx={isHighlighted || isFocused ? 8.5 : 5.8} ry={isHighlighted || isFocused ? 4.2 : 2.7} fill={pal.shadow} />
      {(isHighlighted || isFocused || isTalking || isDistressed) && (
        <>
          {isFocused && (
            <ellipse cx="0" cy="1.5" rx="13.5" ry="7.4" fill="none" stroke="#070e18" strokeWidth="3.5" />
          )}
          <ellipse
            cx="0"
            cy="1.5"
            rx={isHighlighted || isFocused ? 11.5 : 8.5}
            ry={isHighlighted || isFocused ? 6.2 : 4.4}
            fill="none"
            stroke={isHighlighted || isFocused ? "#facc15" : isDistressed ? "#ef4444" : pal.arcPublic}
            strokeWidth={isHighlighted || isFocused ? 2.2 : 1.5}
          />
        </>
      )}
      <line
        ref={el => {
          if (el) citizenLegLRefs.current.set(citizen.id, el);
          else citizenLegLRefs.current.delete(citizen.id);
        }}
        x1="-1.9"
        y1="-2"
        x2={-1.9 - legOffset}
        y2="2"
        stroke={theme === "dark" ? "#cbd5e1" : "#1e293b"}
        strokeWidth="2"
        strokeLinecap="round"
      />
      <line
        ref={el => {
          if (el) citizenLegRRefs.current.set(citizen.id, el);
          else citizenLegRRefs.current.delete(citizen.id);
        }}
        x1="1.9"
        y1="-2"
        x2={1.9 + legOffset}
        y2="2"
        stroke={theme === "dark" ? "#cbd5e1" : "#1e293b"}
        strokeWidth="2"
        strokeLinecap="round"
      />
      <rect x="-3.8" y="-10" width="7.6" height="8.5" rx="2.6" fill={jacket} stroke={pal.outline} strokeWidth="0.95" />
      <circle cx="0" cy="-13.2" r="3.4" fill={theme === "dark" ? "#fde6c4" : "#f3c79b"} stroke={pal.outline} strokeWidth="0.95" />
      {(citizen.degree_count || citizen.degrees.length) > 0 && (
        <polygon points="-4,-16 0,-18.2 4,-16 0,-14.4" fill={theme === "dark" ? "#e2e8f0" : "#1e293b"} stroke={pal.outline} strokeWidth="0.5" />
      )}
      {citizen.is_legislator && (
        <circle cx="0" cy="-19" r="2.1" fill="#facc15" stroke={pal.outline} strokeWidth="0.7" />
      )}
      {isTalking && (
        <circle cx="5.2" cy="-15.8" r="2.8" fill={pal.arcPublic} stroke={pal.outline} strokeWidth="0.8" />
      )}
      {(isHighlighted || isHovered || isFocused) && (
        <g transform="translate(0, -25)">
          <rect
            x={-Math.max(30, citizen.name.length * 3.3 + 8)}
            y="-9"
            width={Math.max(60, citizen.name.length * 6.6 + 16)}
            height="16"
            rx="4"
            fill={pal.labelBg}
            stroke={isHighlighted || isFocused ? "#facc15" : pal.arcPublic}
            strokeWidth="1.2"
          />
          <text x="0" y="2.2" textAnchor="middle" fill={pal.labelInk} fontSize="9.5" fontWeight="700">
            {citizen.name}
          </text>
        </g>
      )}
    </>
  );
}
