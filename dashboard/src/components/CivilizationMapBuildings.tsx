import { memo, type MutableRefObject } from "react";
import type { CityGrid, PlacedBuilding } from "./cityIsoLayout";
import {
  buildingColors,
  isoWindowQuad,
  type CivBuilding,
  type CraneRefEntry,
  type Palette,
  type SmokeRefEntry,
} from "./civilizationMapTypes";

export const CivilizationMapBuildings = memo(function CivilizationMapBuildings({
  placed,
  grid,
  pal,
  theme,
  selectedBuildingId,
  hoveredBuildingId,
  onHoverBuilding,
  onToggleBuilding,
  buildingTriggerRefs,
  craneRefs,
  beaconRefs,
  smokeRefs,
}: {
  placed: PlacedBuilding<CivBuilding>[];
  grid: CityGrid;
  pal: Palette;
  theme: "dark" | "light";
  selectedBuildingId: string | null;
  hoveredBuildingId: string | null;
  onHoverBuilding: (id: string | null | ((cur: string | null) => string | null)) => void;
  onToggleBuilding: (id: string) => void;
  buildingTriggerRefs: MutableRefObject<Map<string, SVGGElement>>;
  craneRefs: MutableRefObject<Map<string, CraneRefEntry>>;
  beaconRefs: MutableRefObject<Map<string, SVGCircleElement>>;
  smokeRefs: MutableRefObject<Map<string, SmokeRefEntry>>;
}) {
  return (
    <>
      {placed.map(pb => {
        const b = pb.data;
        const { gx, gy, w, d } = pb.lot;
        const h = pb.heightPx;
        const col = buildingColors(b, theme);
        const isSelected = selectedBuildingId === b.id;
        const isHovered = hoveredBuildingId === b.id;
        const isBuilding = b.status === "building";
        const isAuction = b.status === "auction";
        const isBankrupt = !isAuction && b.firm_status === "bankrupt";
        const isUniv = Boolean(b.is_university || b.building_type === "university");
        const isHosp = b.building_type === "hospital";
        const isListed = b.firm_status === "listed";
        const isRes = b.building_type === "residential_district" || b.building_type === "housing";
        const isRetail = b.building_type === "retail" || b.building_type === "food";
        const isCivic = b.building_type === "licensing_office" || b.building_type === "courthouse" || b.building_type === "civic_hall";
        const isFactory = b.firm_sector === "manufacturing" || b.firm_sector === "energy";
        const resTier = pb.resTier ?? "cottage";

        const b0 = grid.project(gx, gy);
        const b1 = grid.project(gx + w, gy);
        const b2 = grid.project(gx + w, gy + d);
        const b3 = grid.project(gx, gy + d);
        const t0 = grid.project(gx, gy, h);
        const t1 = grid.project(gx + w, gy, h);
        const t2 = grid.project(gx + w, gy + d, h);
        const t3 = grid.project(gx, gy + d, h);
        const rc = grid.project(gx + w / 2, gy + d / 2, h);
        const labelText = b.display_name || b.name;
        const rows = h >= 44 ? [0.2, 0.42, 0.64, 0.82] : h >= 34 ? [0.22, 0.46, 0.7] : h >= 24 ? [0.26, 0.58] : [0.35];
        const craneSwing = 6;

        const updateCraneRef = (patch: Partial<{
          jib: SVGLineElement | null;
          stay: SVGLineElement | null;
          cable: SVGLineElement | null;
          hook: SVGRectElement | null;
        }>) => {
          const prev = craneRefs.current.get(b.id) ?? {
            rc,
            slotIndex: b.slot_index,
            jib: null,
            stay: null,
            cable: null,
            hook: null,
          };
          const next = { ...prev, rc, slotIndex: b.slot_index, ...patch };
          if (!next.jib && !next.stay && !next.cable && !next.hook) {
            craneRefs.current.delete(b.id);
          } else {
            craneRefs.current.set(b.id, next);
          }
        };

        return (
          <g
            key={b.id}
            ref={el => {
              if (el) buildingTriggerRefs.current.set(b.id, el);
              else buildingTriggerRefs.current.delete(b.id);
            }}
            data-interactive="true"
            role="button"
            tabIndex={0}
            aria-pressed={isSelected}
            aria-label={`${labelText}${b.subtitle ? `, ${b.subtitle}` : ""}${
              isAuction
                ? `, in auction${b.auction_ends_tick != null ? `, closes day ${b.auction_ends_tick}` : ""}`
                : isBuilding
                  ? ", under construction"
                  : isBankrupt
                    ? ", bankrupt"
                    : ""
            }, ${b.occupant_count ?? 0} citizens`}
            style={{ cursor: "pointer" }}
            onMouseEnter={() => onHoverBuilding(b.id)}
            onMouseLeave={() => onHoverBuilding(cur => (cur === b.id ? null : cur))}
            onClick={e => {
              e.stopPropagation();
              onToggleBuilding(b.id);
            }}
            onKeyDown={e => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                onToggleBuilding(b.id);
              }
            }}
          >
            <polygon
              points={`${b3.x + 8},${b3.y + 5} ${b2.x + 14},${b2.y + 7} ${b1.x + 11},${b1.y + 5} ${b0.x + 4},${b0.y + 3}`}
              fill={pal.shadow}
            />

            {(isSelected || isHovered) && (
              <polygon
                points={grid.rectPolygon(gx - 0.14, gy - 0.14, w + 0.28, d + 0.28, 1)}
                fill="none"
                stroke={col.accent}
                strokeWidth={isSelected ? 2.8 : 1.8}
              />
            )}

            <polygon points={`${b3.x},${b3.y} ${b2.x},${b2.y} ${t2.x},${t2.y} ${t3.x},${t3.y}`} fill={col.left} stroke={pal.outline} strokeWidth="0.7" strokeOpacity="0.48" />
            <polygon points={`${b2.x},${b2.y} ${b1.x},${b1.y} ${t1.x},${t1.y} ${t2.x},${t2.y}`} fill={col.right} stroke={pal.outline} strokeWidth="0.7" strokeOpacity="0.48" />

            {h >= 18 && rows.map((z0, rIdx) => (
              <g key={`win-${rIdx}`} aria-hidden="true">
                {[0.16, 0.44, 0.72].map((u0, cIdx) => {
                  const litL = !isBankrupt && !isAuction && ((b.slot_index + rIdx + cIdx) % 3 !== 0);
                  const litR = !isBankrupt && !isAuction && ((b.slot_index + rIdx + cIdx + 1) % 3 !== 0);
                  return (
                    <g key={`wc-${cIdx}`}>
                      <polygon
                        points={isoWindowQuad(b3, b2, h, u0, u0 + 0.14, z0, z0 + 0.14)}
                        fill={litL ? pal.windowLit : pal.windowDim}
                        opacity={litL ? 0.9 : 0.45}
                      />
                      <polygon
                        points={isoWindowQuad(b2, b1, h, u0, u0 + 0.14, z0, z0 + 0.14)}
                        fill={litR ? pal.windowCool : pal.windowDim}
                        opacity={litR ? 0.75 : 0.4}
                      />
                    </g>
                  );
                })}
              </g>
            ))}

            {isRetail && !isBankrupt && !isAuction && (
              <polygon
                points={isoWindowQuad(b3, b2, h, 0.06, 0.94, 0.16, 0.34)}
                fill={col.accent}
                opacity="0.7"
                aria-hidden="true"
              />
            )}

            {isAuction && (
              <polygon
                points={isoWindowQuad(b3, b2, h, 0.0, 1.0, 0.1, 0.24)}
                fill={theme === "dark" ? "#fbbf24" : "#78350f"}
                stroke={theme === "dark" ? "#070e18" : "#ffffff"}
                strokeWidth="0.9"
                opacity="0.96"
                aria-hidden="true"
              />
            )}

            {isBankrupt && (
              <polygon
                points={isoWindowQuad(b3, b2, h, 0.0, 1.0, 0.1, 0.24)}
                fill="#b91c1c"
                opacity="0.88"
                aria-hidden="true"
              />
            )}

            <polygon
              points={`${t0.x},${t0.y} ${t1.x},${t1.y} ${t2.x},${t2.y} ${t3.x},${t3.y}`}
              fill={col.roof}
              stroke={isSelected || isHovered ? col.accent : pal.outline}
              strokeWidth={isSelected ? 1.8 : 0.7}
              strokeOpacity={isSelected || isHovered ? 1 : 0.48}
            />

            {isBuilding && (
              <g aria-hidden="true">
                <line x1={b3.x} y1={b3.y} x2={t2.x} y2={t2.y} stroke="#f59e0b" strokeWidth="1.2" strokeOpacity="0.88" />
                <line x1={b2.x} y1={b2.y} x2={t3.x} y2={t3.y} stroke="#f59e0b" strokeWidth="1.2" strokeOpacity="0.88" />
                <line x1={b2.x} y1={b2.y} x2={t1.x} y2={t1.y} stroke="#d97706" strokeWidth="1.2" strokeOpacity="0.85" />
                <line x1={b1.x} y1={b1.y} x2={t2.x} y2={t2.y} stroke="#d97706" strokeWidth="1.2" strokeOpacity="0.85" />
                <polygon
                  points={`${t0.x},${t0.y} ${t1.x},${t1.y} ${t2.x},${t2.y} ${t3.x},${t3.y}`}
                  fill="none"
                  stroke="#f59e0b"
                  strokeWidth="1.6"
                  strokeDasharray="4 2"
                />
                <rect x={rc.x - 14} y={rc.y - 38} width="4" height="39" fill="#d97706" stroke={pal.outline} strokeWidth="0.6" />
                <line ref={el => updateCraneRef({ jib: el })} x1={rc.x - 26} y1={rc.y - 35} x2={rc.x + 14 + craneSwing * 0.4} y2={rc.y - 37} stroke="#f59e0b" strokeWidth="2.8" strokeLinecap="round" />
                <line ref={el => updateCraneRef({ stay: el })} x1={rc.x - 12} y1={rc.y - 43} x2={rc.x + 14 + craneSwing * 0.4} y2={rc.y - 37} stroke="#fbbf24" strokeWidth="1" />
                <line x1={rc.x - 12} y1={rc.y - 43} x2={rc.x - 24} y2={rc.y - 35} stroke="#fbbf24" strokeWidth="1" />
                <rect x={rc.x - 27} y={rc.y - 36.5} width="5.5" height="4" rx="0.6" fill="#475569" />
                <line ref={el => updateCraneRef({ cable: el })} x1={rc.x + 10 + craneSwing * 0.35} y1={rc.y - 36.5} x2={rc.x + 10 + craneSwing * 0.35} y2={rc.y - 19} stroke="#e2e8f0" strokeWidth="0.9" />
                <rect ref={el => updateCraneRef({ hook: el })} x={rc.x + 7.5 + craneSwing * 0.35} y={rc.y - 19} width="5" height="4" rx="0.5" fill="#f59e0b" />
              </g>
            )}

            {!isBuilding && isRes && (resTier === "cottage" || resTier === "townhouse") && (
              <g aria-hidden="true">
                <polygon points={`${t3.x},${t3.y} ${t2.x},${t2.y} ${rc.x + 8},${rc.y - 12} ${rc.x - 10},${rc.y - 18}`} fill={col.roof} stroke={pal.outline} strokeWidth="0.6" />
                <polygon points={`${t0.x},${t0.y} ${t3.x},${t3.y} ${rc.x - 10},${rc.y - 18} ${t1.x},${t1.y}`} fill={col.accent} opacity={resTier === "townhouse" ? "0.68" : "0.52"} />
                <rect x={rc.x - 14} y={rc.y - 21} width="5" height="9" fill={col.right} />
                {resTier === "townhouse" && (
                  <rect x={rc.x + 4} y={rc.y - 15} width="5" height="7" fill={col.right} />
                )}
              </g>
            )}

            {!isBuilding && isRes && resTier === "apartment" && (
              <g aria-hidden="true">
                <polygon points={grid.rectPolygon(gx + 0.14, gy + 0.14, w - 0.28, d - 0.28, h + 4)} fill={col.left} stroke={col.accent} strokeWidth="0.9" />
                <polygon points={grid.rectPolygon(gx + 0.28, gy + 0.26, 0.36, 0.34, h + 6)} fill={pal.windowCool} opacity="0.82" />
                <ellipse cx={rc.x + 7} cy={rc.y - 4} rx="5.5" ry="3" fill={pal.treeTop} />
              </g>
            )}

            {!isBuilding && isRes && resTier === "highrise" && (
              <g aria-hidden="true">
                <polygon points={grid.rectPolygon(gx + 0.2, gy + 0.18, w - 0.4, d - 0.36, h + 10)} fill={col.roof} stroke={col.accent} strokeWidth="1.05" />
                <polygon points={grid.rectPolygon(gx + 0.32, gy + 0.3, w - 0.64, d - 0.6, h + 16)} fill={col.left} stroke={col.accent} strokeWidth="0.85" />
                <ellipse cx={rc.x - 8} cy={rc.y - 6} rx="4" ry="2.2" fill={pal.treeTop} />
                <ellipse cx={rc.x + 8} cy={rc.y - 6} rx="4" ry="2.2" fill={pal.treeTop} />
              </g>
            )}

            {!isBuilding && isUniv && (
              <g aria-hidden="true">
                <polygon points={grid.rectPolygon(gx + 0.3, gy + 0.25, w - 0.6, d - 0.5, h + 11)} fill={col.roof} stroke={col.accent} strokeWidth="1" />
                <rect x={rc.x - 8} y={rc.y - 28} width="16" height="17" rx="1.5" fill={col.left} stroke={col.accent} strokeWidth="1" />
                <circle cx={rc.x} cy={rc.y - 20} r="4" fill={theme === "dark" ? "#fef3c7" : "#ffffff"} stroke={col.accent} strokeWidth="0.9" />
                <polygon points={`${rc.x - 11},${rc.y - 28} ${rc.x},${rc.y - 39} ${rc.x + 11},${rc.y - 28}`} fill={col.accent} />
              </g>
            )}

            {!isBuilding && isHosp && (
              <g aria-hidden="true">
                <ellipse cx={rc.x} cy={rc.y} rx="11" ry="6" fill={theme === "dark" ? "#334155" : "#e2e8f0"} stroke={col.accent} strokeWidth="1.2" />
                <rect x={rc.x - 2.6} y={rc.y - 7} width="5.2" height="14" rx="1" fill={col.accent} />
                <rect x={rc.x - 7} y={rc.y - 2.6} width="14" height="5.2" rx="1" fill={col.accent} />
              </g>
            )}

            {!isBuilding && isCivic && (
              <g aria-hidden="true">
                <ellipse cx={rc.x} cy={rc.y - 3} rx="13" ry="7" fill={col.accent} opacity="0.35" />
                <path d={`M ${rc.x - 11} ${rc.y - 2} A 11 11 0 0 1 ${rc.x + 11} ${rc.y - 2} Z`} fill={col.roof} stroke={col.accent} strokeWidth="1" />
                <line x1={rc.x} y1={rc.y - 13} x2={rc.x} y2={rc.y - 22} stroke={col.accent} strokeWidth="1.3" />
              </g>
            )}

            {!isBuilding && isListed && (
              <g aria-hidden="true">
                <polygon points={grid.rectPolygon(gx + 0.24, gy + 0.22, w - 0.48, d - 0.44, h + 13)} fill={col.roof} stroke={col.accent} strokeWidth="1.1" />
                <line x1={rc.x} y1={rc.y - 12} x2={rc.x} y2={rc.y - 30} stroke={col.accent} strokeWidth="2" />
                <circle
                  ref={el => {
                    if (el) beaconRefs.current.set(b.id, el);
                    else beaconRefs.current.delete(b.id);
                  }}
                  cx={rc.x}
                  cy={rc.y - 31}
                  r="3"
                  fill={col.accent}
                  opacity={1}
                />
              </g>
            )}

            {!isBuilding && isFactory && !isListed && !isBankrupt && (
              <g aria-hidden="true">
                {[rc.x - 10, rc.x + 4].map((sx, sIdx) => {
                  const puff = 0.4;
                  const smokeKey = `${b.id}:${sIdx}`;
                  return (
                    <g key={sx}>
                      <rect x={sx} y={rc.y - 18} width="5" height="16" rx="1" fill={theme === "dark" ? "#64748b" : "#475569"} />
                      <circle
                        ref={el => {
                          if (el) smokeRefs.current.set(smokeKey, { el, sx, rcY: rc.y, sIdx });
                          else smokeRefs.current.delete(smokeKey);
                        }}
                        cx={sx + 4 + puff * 6}
                        cy={rc.y - 21 - puff * 10}
                        r={2.5 + puff * 3.5}
                        fill={theme === "dark" ? "#cbd5e1" : "#94a3b8"}
                        opacity={0.42 - puff * 0.38}
                      />
                    </g>
                  );
                })}
              </g>
            )}
          </g>
        );
      })}
    </>
  );
});
