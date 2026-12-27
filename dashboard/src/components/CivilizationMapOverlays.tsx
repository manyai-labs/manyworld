import type { MutableRefObject, RefObject } from "react";
import {
  MAP_VIEW_H,
  MAP_VIEW_W,
  shortBuildingLabel,
  type PlacedBuilding,
} from "./cityIsoLayout";
import {
  cohortColorDot,
  fmtMoneyShort,
  tierColor,
  type CivBuilding,
  type CivCitizen,
  type CivCity,
  type CivCommParticipant,
  type CivCommTurn,
  type CivConversation,
  type CivCorridor,
  type CommArcEntry,
  type Palette,
} from "./civilizationMapTypes";

export function CivilizationMapToolbar({
  citiesCount,
  stageSummary,
  viewMode,
  setViewMode,
  quotesToggleRef,
  showDock,
  onToggleDock,
  showArcs,
  onToggleArcs,
  showLabels,
  onToggleLabels,
  motionEnabled,
  reducedMotion,
  onToggleMotion,
  onZoomOut,
  onResetCamera,
  onZoomIn,
}: {
  citiesCount: number;
  stageSummary: string;
  viewMode: "city" | "atlas";
  setViewMode: (m: "city" | "atlas") => void;
  quotesToggleRef: RefObject<HTMLButtonElement | null>;
  showDock: boolean;
  onToggleDock: () => void;
  showArcs: boolean;
  onToggleArcs: () => void;
  showLabels: boolean;
  onToggleLabels: () => void;
  motionEnabled: boolean;
  reducedMotion: boolean;
  onToggleMotion: () => void;
  onZoomOut: () => void;
  onResetCamera: () => void;
  onZoomIn: () => void;
}) {
  return (
    <header className="lc-panel-head lc-map-toolbar">
      {citiesCount > 1 ? (
        <div className="lc-segmented" role="group" aria-label="Map view mode">
          <button type="button" className="lc-seg-btn" aria-pressed={viewMode === "city"} onClick={() => setViewMode("city")}>
            City
          </button>
          <button type="button" className="lc-seg-btn" aria-pressed={viewMode === "atlas"} onClick={() => setViewMode("atlas")}>
            Atlas ({citiesCount})
          </button>
        </div>
      ) : (
        <span className="lc-map-city-badge">{stageSummary}</span>
      )}

      <div className="lc-map-controls" role="group" aria-label="Map layers and camera">
        {viewMode === "city" && (
          <>
            <button ref={quotesToggleRef} type="button" className={`lc-chip-btn ${showDock ? "is-on" : ""}`} aria-pressed={showDock} onClick={onToggleDock}>
              Quotes
            </button>
            <button type="button" className={`lc-chip-btn ${showArcs ? "is-on" : ""}`} aria-pressed={showArcs} onClick={onToggleArcs}>
              Arcs
            </button>
            <button type="button" className={`lc-chip-btn ${showLabels ? "is-on" : ""}`} aria-pressed={showLabels} onClick={onToggleLabels}>
              Labels
            </button>
            <button
              type="button"
              className={`lc-chip-btn ${motionEnabled && !reducedMotion ? "is-on" : ""}`}
              aria-pressed={motionEnabled && !reducedMotion}
              disabled={reducedMotion}
              title={reducedMotion ? "Disabled by your system reduced-motion setting" : "Toggle animated citizen walk and street traffic"}
              onClick={onToggleMotion}
            >
              Motion
            </button>
            <div className="lc-zoom-group" role="group" aria-label="Zoom and reset camera">
              <button type="button" className="lc-chip-btn" aria-label="Zoom out" onClick={onZoomOut}>−</button>
              <button type="button" className="lc-chip-btn" aria-label="Reset camera" onClick={onResetCamera}>Reset</button>
              <button type="button" className="lc-chip-btn" aria-label="Zoom in" onClick={onZoomIn}>+</button>
            </div>
          </>
        )}
      </div>
    </header>
  );
}

export function CivilizationMapArcsAndLabels({
  showArcs,
  commArcs,
  commPulseRefs,
  showLabels,
  selectedBuildingId,
  hoveredBuildingId,
  residentialClusterLabel,
  placed,
  pal,
}: {
  showArcs: boolean;
  commArcs: CommArcEntry[];
  commPulseRefs: MutableRefObject<Map<string, SVGCircleElement>>;
  showLabels: boolean;
  selectedBuildingId: string | null;
  hoveredBuildingId: string | null;
  residentialClusterLabel: { count: number; x: number; y: number } | null;
  placed: PlacedBuilding<CivBuilding>[];
  pal: Palette;
}) {
  return (
    <>
      {showArcs &&
        commArcs.map(arc => {
          const strokeCol = arc.source === "direct_message" ? pal.arcDm : pal.arcPublic;
          const d = `M ${arc.a.x.toFixed(1)} ${(arc.a.y - 16).toFixed(1)} Q ${arc.ctrl.x.toFixed(1)} ${arc.ctrl.y.toFixed(1)} ${arc.b.x.toFixed(1)} ${(arc.b.y - 16).toFixed(1)}`;
          const pulseT = 0.5;
          const qx = (1 - pulseT) * (1 - pulseT) * arc.a.x + 2 * (1 - pulseT) * pulseT * arc.ctrl.x + pulseT * pulseT * arc.b.x;
          const qy = (1 - pulseT) * (1 - pulseT) * (arc.a.y - 16) + 2 * (1 - pulseT) * pulseT * arc.ctrl.y + pulseT * pulseT * (arc.b.y - 16);
          return (
            <g key={arc.id} aria-hidden="true" filter={arc.isActive ? "url(#lc-arc-glow)" : undefined}>
              <path d={d} fill="none" stroke={strokeCol} strokeWidth={arc.isActive ? 2.8 : 1.5} strokeOpacity={arc.isActive ? 0.96 : 0.46} strokeDasharray={arc.source === "direct_message" ? "5 4" : undefined} />
              <circle
                ref={el => {
                  if (el) commPulseRefs.current.set(arc.id, el);
                  else commPulseRefs.current.delete(arc.id);
                }}
                cx={qx}
                cy={qy}
                r={arc.isActive ? 3.8 : 2.3}
                fill={strokeCol}
              />
            </g>
          );
        })}

      {(showLabels || selectedBuildingId) && (
        <g className="lc-label-layer" aria-hidden="true" style={{ pointerEvents: "none" }}>
          {residentialClusterLabel && (
            <g transform={`translate(${residentialClusterLabel.x.toFixed(1)}, ${residentialClusterLabel.y.toFixed(1)})`}>
              <rect x="-42" y="-9" width="84" height="17" rx="4" fill={pal.labelBg} stroke={pal.labelBorder} strokeWidth="1" />
              <text x="0" y="2.8" textAnchor="middle" fill={pal.labelInk} fontSize="9.5" fontWeight="700">
                Homes ({residentialClusterLabel.count})
              </text>
            </g>
          )}

          {placed.map(pb => {
            const b = pb.data;
            const t = b.building_type.toLowerCase();
            const isRes = t === "residential_district" || t === "housing";
            const isSelected = selectedBuildingId === b.id;
            const isHovered = hoveredBuildingId === b.id;
            const isBuilding = b.status === "building";
            const isAuction = b.status === "auction";
            const isBankrupt = !isAuction && b.firm_status === "bankrupt";
            const isListed = b.firm_status === "listed";
            const isUniv = Boolean(b.is_university || t === "university");

            if (isRes && residentialClusterLabel && !isSelected && !isHovered && !isBuilding) return null;
            if (!showLabels && !isSelected && !isHovered && !isAuction && !isBankrupt && !isListed && !isBuilding) return null;

            const label = shortBuildingLabel(b.display_name || b.name, t, isUniv);
            const yBase = pb.screenCenter.y - pb.heightPx - (isBuilding ? 46 : isUniv ? 44 : isListed ? 36 : 16);
            const pillW = Math.max(56, label.length * 5.8 + 14);
            const pct = Math.round((pb.constructionProgress ?? 0.35) * 100);

            return (
              <g key={`lbl-${b.id}`} transform={`translate(${pb.screenCenter.x.toFixed(1)}, ${yBase.toFixed(1)})`}>
                {isBuilding && (
                  <g transform="translate(0, -19)">
                    <rect x="-44" y="-9" width="88" height="16" rx="4" fill="#92400e" />
                    <text x="0" y="2.8" textAnchor="middle" fill="#ffffff" fontSize="9" fontWeight="800">
                      {`BUILDING ${pct}%`}
                    </text>
                  </g>
                )}
                {!isBuilding && isAuction && (
                  <g transform="translate(0, -19)">
                    <rect x="-32" y="-9" width="64" height="16" rx="4" fill="#92400e" />
                    <text x="0" y="2.8" textAnchor="middle" fill="#ffffff" fontSize="9" fontWeight="800">
                      AUCTION
                    </text>
                  </g>
                )}
                {!isBuilding && isBankrupt && (
                  <g transform="translate(0, -19)">
                    <rect x="-32" y="-9" width="64" height="16" rx="4" fill="#b91c1c" />
                    <text x="0" y="2.8" textAnchor="middle" fill="#ffffff" fontSize="9" fontWeight="800">
                      BANKRUPT
                    </text>
                  </g>
                )}
                {!isBuilding && isListed && b.last_price_cents != null && (
                  <g transform="translate(0, -19)">
                    <rect x="-25" y="-9" width="50" height="16" rx="4" fill="#047857" />
                    <text x="0" y="2.8" textAnchor="middle" fill="#ffffff" fontSize="9.5" fontWeight="800">
                      {fmtMoneyShort(b.last_price_cents)}
                    </text>
                  </g>
                )}
                {(showLabels || isSelected || isHovered) && (
                  <>
                    <rect
                      x={-pillW / 2}
                      y="-9"
                      width={pillW}
                      height="17"
                      rx="4"
                      fill={pal.labelBg}
                      stroke={isSelected || isHovered ? pal.arcPublic : pal.labelBorder}
                      strokeWidth={isSelected || isHovered ? 1.5 : 0.9}
                    />
                    <text x="0" y="2.8" textAnchor="middle" fill={pal.labelInk} fontSize="9.5" fontWeight="600">
                      {label}
                    </text>
                  </>
                )}
              </g>
            );
          })}
        </g>
      )}
    </>
  );
}

export function CivilizationWorldAtlas({
  cities,
  corridors,
  activeCityId,
  pal,
  onOpenCity,
}: {
  cities: CivCity[];
  corridors: CivCorridor[];
  activeCityId: number | undefined;
  pal: Palette;
  onOpenCity: (cityId: number) => void;
}) {
  return (
    <svg
      className="lc-map-svg"
      viewBox={`0 0 ${MAP_VIEW_W} ${MAP_VIEW_H}`}
      role="group"
      aria-label={`World Atlas showing ${cities.length} cities and ${corridors.length} corridors`}
    >
      <rect x="0" y="0" width={MAP_VIEW_W} height={MAP_VIEW_H} fill={pal.skyTop} />
      {corridors.map(cor => {
        const o = cities.find(c => c.id === cor.origin_region_id);
        const d = cities.find(c => c.id === cor.destination_region_id);
        if (!o || !d) return null;
        return (
          <line key={cor.id} x1={180 + o.x * 760} y1={100 + o.y * 380} x2={180 + d.x * 760} y2={100 + d.y * 380} stroke={pal.arcPublic} strokeWidth="3" strokeDasharray="6 6" opacity="0.7" />
        );
      })}
      {cities.map(city => {
        const cx = 180 + city.x * 760;
        const cy = 100 + city.y * 380;
        const isSel = city.id === activeCityId;
        return (
          <g
            key={city.id}
            role="button"
            tabIndex={0}
            style={{ cursor: "pointer" }}
            aria-label={`Open ${city.name}, population ${city.population}`}
            onClick={() => onOpenCity(city.id)}
            onKeyDown={e => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                onOpenCity(city.id);
              }
            }}
          >
            <circle cx={cx} cy={cy} r={isSel ? 46 : 36} fill={pal.slabSideL} stroke={isSel ? pal.arcPublic : pal.labelBorder} strokeWidth={isSel ? 3 : 1.5} />
            <circle cx={cx} cy={cy} r="10" fill={pal.arcPublic} />
            <text x={cx} y={cy + 62} textAnchor="middle" fill={pal.labelInk} fontSize="14" fontWeight="700">{city.name}</text>
            <text x={cx} y={cy + 80} textAnchor="middle" fill={pal.labelInk} fontSize="11" opacity="0.85">{city.population} citizens · {city.firms_count} firms</text>
          </g>
        );
      })}
    </svg>
  );
}

export function CivilizationBuildingPopover({
  selectedBuilding,
  buildingPopoverRef,
  citizenById,
  onClose,
  onSelectCitizen,
}: {
  selectedBuilding: PlacedBuilding<CivBuilding>;
  buildingPopoverRef: RefObject<HTMLDivElement | null>;
  citizenById: Map<number, CivCitizen>;
  onClose: () => void;
  onSelectCitizen: (id: number) => void;
}) {
  return (
    <div
      ref={buildingPopoverRef}
      tabIndex={-1}
      className="lc-building-popover"
      role="region"
      aria-label={`Building details: ${selectedBuilding.data.display_name || selectedBuilding.data.name}`}
    >
      <div className="lc-building-pop-head">
        <div>
          <strong>{selectedBuilding.data.display_name || selectedBuilding.data.name}</strong>
          <div className="lc-card-meta">
            <span>{selectedBuilding.data.subtitle || selectedBuilding.data.building_type}</span>
            {selectedBuilding.data.status === "auction" ? (
              <span className="lc-pill lc-pill--caution">auction</span>
            ) : selectedBuilding.data.firm_status && (
              <span className={`lc-pill ${selectedBuilding.data.firm_status === "bankrupt" ? "lc-pill--neg" : selectedBuilding.data.firm_status === "listed" ? "lc-pill--pos" : ""}`}>
                {selectedBuilding.data.firm_status}
              </span>
            )}
          </div>
        </div>
        <button type="button" className="lc-chip-btn" aria-label="Close building details" onClick={onClose}>×</button>
      </div>
      <div className="lc-building-pop-stats">
        <span>Occupants: <strong>{selectedBuilding.data.occupant_count ?? 0}</strong></span>
        {selectedBuilding.data.status === "building" && (
          <span>
            Progress: <strong>{Math.round((selectedBuilding.constructionProgress ?? 0.35) * 100)}%</strong>
            {selectedBuilding.data.completion_tick != null ? ` (Est. Day ${selectedBuilding.data.completion_tick})` : ""}
          </span>
        )}
        {selectedBuilding.data.status === "auction" && (
          <>
            {selectedBuilding.data.reserve_price_cents != null && (
              <span>Reserve: <strong>{fmtMoneyShort(selectedBuilding.data.reserve_price_cents)}</strong></span>
            )}
            <span>
              Top bid: <strong>{selectedBuilding.data.highest_bid_cents != null && selectedBuilding.data.highest_bid_cents > 0 ? fmtMoneyShort(selectedBuilding.data.highest_bid_cents) : "None yet"}</strong>
            </span>
            {selectedBuilding.data.auction_ends_tick != null && (
              <span>Closes: <strong>Day {selectedBuilding.data.auction_ends_tick}</strong></span>
            )}
          </>
        )}
        {selectedBuilding.resTier && (
          <span>Density: <strong>{selectedBuilding.resTier}</strong></span>
        )}
        {selectedBuilding.data.last_price_cents != null && (
          <span>Share: <strong>{fmtMoneyShort(selectedBuilding.data.last_price_cents)}</strong></span>
        )}
        {selectedBuilding.data.firm_inventory != null && (
          <span>Stock: <strong>{selectedBuilding.data.firm_inventory}</strong></span>
        )}
      </div>
      {(selectedBuilding.data.occupant_ids?.length || 0) > 0 && (
        <div className="lc-occ-chips">
          {selectedBuilding.data.occupant_ids!.slice(0, 6).map(cid => {
            const c = citizenById.get(cid);
            if (!c) return null;
            return (
              <button key={cid} type="button" className="lc-chip-btn" onClick={() => onSelectCitizen(cid)}>
                {c.name}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}

export function CivilizationMapDockAndFooter({
  showDock,
  viewMode,
  activeDockConv,
  dockSpeaker,
  dockRecipient,
  displayedConvs,
  autoConvIndex,
  rotationPaused,
  theme,
  localLabel,
  flashLabel,
  premiumLabel,
  modelCohorts,
  onDockActiveChange,
  onOpenCommInConsole,
  onPrevConv,
  onToggleRotation,
  onNextConv,
  onHideDock,
}: {
  showDock: boolean;
  viewMode: "city" | "atlas";
  activeDockConv: CivConversation | null;
  dockSpeaker: CivCommTurn | null;
  dockRecipient: CivCommParticipant | null;
  displayedConvs: CivConversation[];
  autoConvIndex: number;
  rotationPaused: boolean;
  theme: "dark" | "light";
  localLabel: string;
  flashLabel: string;
  premiumLabel: string;
  modelCohorts?: Array<{ name: string; model?: string }>;
  onDockActiveChange: (active: boolean) => void;
  onOpenCommInConsole?: (convId: string) => void;
  onPrevConv: (baseIdx: number) => void;
  onToggleRotation: (curIdx: number) => void;
  onNextConv: (baseIdx: number) => void;
  onHideDock: () => void;
}) {
  const curIdx = activeDockConv
    ? displayedConvs.findIndex(c => c.id === activeDockConv.id)
    : autoConvIndex;
  const baseIdx = curIdx >= 0 ? curIdx : 0;

  return (
    <>
      {showDock && viewMode === "city" && activeDockConv && dockSpeaker && (
        <div
          className="lc-spotlight-dock"
          onMouseEnter={() => onDockActiveChange(true)}
          onMouseLeave={() => onDockActiveChange(false)}
          onFocus={() => onDockActiveChange(true)}
          onBlur={e => {
            if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
              onDockActiveChange(false);
            }
          }}
          role="region"
          aria-label="Spotlighted citizen conversation"
        >
          <div className="lc-dock-meta">
            <span className="lc-speech-speaker">
              {(() => {
                const idx = dockSpeaker.cohort && modelCohorts ? modelCohorts.findIndex(c => c.name === dockSpeaker.cohort) : -1;
                const dotColor = idx >= 0 ? cohortColorDot(idx) : tierColor(dockSpeaker.tier, theme);
                return <span className="lc-swatch lc-swatch--circle" style={{ background: dotColor }} aria-hidden="true" />;
              })()}
              <strong>{dockSpeaker.name}</strong>
              {dockRecipient && (
                <>
                  <span aria-hidden="true" style={{ color: "var(--ae-text-3)" }}>→</span>
                  <span>{dockRecipient.name}</span>
                </>
              )}
            </span>
            <span className={`lc-pill ${activeDockConv.source === "direct_message" ? "lc-pill--accent" : "lc-pill--pos"}`}>
              {activeDockConv.source === "direct_message" ? "DM" : "Talk"} · D{activeDockConv.tick}
            </span>
          </div>
          <p className="lc-dock-quote">“{dockSpeaker.excerpt}”</p>
          <div className="lc-dock-actions">
            <button type="button" className="lc-link-btn" onClick={() => onOpenCommInConsole?.(activeDockConv.id)}>
              <span>Read exchange</span>
              <span className="lc-arrow" aria-hidden="true">→</span>
            </button>
            {displayedConvs.length > 1 && (
              <div className="lc-speech-nav" role="group" aria-label="Spotlight conversation navigation">
                <button type="button" aria-label="Previous conversation" onClick={() => onPrevConv(baseIdx)}>‹</button>
                <button
                  type="button"
                  aria-label="Pause auto-rotation"
                  aria-pressed={rotationPaused}
                  onClick={() => onToggleRotation(curIdx)}
                >
                  {rotationPaused ? "▶" : "❚❚"}
                </button>
                <button type="button" aria-label="Next conversation" onClick={() => onNextConv(baseIdx)}>›</button>
              </div>
            )}
            <button type="button" className="lc-chip-btn" aria-label="Hide quotes bar" onClick={onHideDock}>×</button>
          </div>
        </div>
      )}

      <footer className="lc-map-caption">
        <div className="lc-legend" role="group" aria-label={modelCohorts?.length ? "Model cohort legend" : "Model tier legend"}>
          {modelCohorts && modelCohorts.length > 0 ? (
            modelCohorts.map((cohort, idx) => (
              <span key={cohort.name} className="lc-legend-item" title={cohort.model || cohort.name}>
                <span className="lc-swatch lc-swatch--circle" style={{ background: cohortColorDot(idx) }} aria-hidden="true" />
                {cohort.name}
              </span>
            ))
          ) : (
            <>
              <span className="lc-legend-item">
                <span className="lc-swatch lc-swatch--circle" style={{ background: tierColor("local", theme) }} aria-hidden="true" />
                {localLabel}
              </span>
              <span className="lc-legend-item">
                <span className="lc-swatch lc-swatch--circle" style={{ background: tierColor("flash", theme) }} aria-hidden="true" />
                {flashLabel}
              </span>
              <span className="lc-legend-item">
                <span className="lc-swatch lc-swatch--circle" style={{ background: tierColor("premium", theme) }} aria-hidden="true" />
                {premiumLabel}
              </span>
            </>
          )}
        </div>
        <span>Drag or Arrow keys to pan · Scroll to zoom · Click a citizen or building</span>
      </footer>
    </>
  );
}
