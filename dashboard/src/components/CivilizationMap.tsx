import { useEffect, useMemo, useState } from "react";

export type CivCity = {
  id: number;
  region_key: string;
  name: string;
  currency_code: string;
  x: number;
  y: number;
  specialization: string[];
  population: number;
  firms_count: number;
  hospitals_count: number;
  universities_count: number;
  buildings_count: number;
  parcels_total: number;
  parcels_occupied: number;
  max_ring: number;
};

export type CivCorridor = {
  id: number;
  origin_region_id: number;
  destination_region_id: number;
  origin_name: string;
  destination_name: string;
  corridor_kind?: string;
};

export type CivBuilding = {
  id: string;
  region_id: number;
  building_type: string;
  name: string;
  firm_name: string | null;
  status: string;
  zone_key: string;
  ring: number;
  slot_index: number;
  x: number;
  y: number;
};

export type CivCitizen = {
  id: number;
  name: string;
  occupation: string;
  role: string;
  age: number;
  health: string;
  region_id: number;
  city_name: string;
  model_tier: "local" | "flash" | "premium";
  cash_cents: number;
  net_worth_cents: number;
  employer_name: string | null;
  degrees: string[];
  is_legislator: boolean;
  is_external: boolean;
  has_life_plan: boolean;
  career_goal: string | null;
};

type Point = { x: number; y: number };

type StreetSegment = {
  id: string;
  from: Point;
  to: Point;
};

const BUILDING_STYLE: Record<string, { fill: string; stroke: string; badge: string; label: string }> = {
  hospital: { fill: "#c93842", stroke: "#ff9aa2", badge: "+", label: "Hospital" },
  university: { fill: "#5b48c7", stroke: "#b7adff", badge: "U", label: "University" },
  courthouse: { fill: "#b07d24", stroke: "#f3cf7a", badge: "C", label: "Courthouse" },
  media_house: { fill: "#1d7a8a", stroke: "#7de0ee", badge: "N", label: "Media" },
  retail: { fill: "#2e8555", stroke: "#8de4b1", badge: "R", label: "Retail" },
  housing: { fill: "#3b5f8f", stroke: "#9bc2f7", badge: "H", label: "Housing" },
  residential_district: { fill: "#3b5f8f", stroke: "#9bc2f7", badge: "H", label: "Housing" },
  transit_hub: { fill: "#6e4c85", stroke: "#d6b4ed", badge: "T", label: "Transit" },
  civic_hall: { fill: "#9c6621", stroke: "#f0c675", badge: "M", label: "Civic Hall" },
  public_commons: { fill: "#2f6e59", stroke: "#7fd6b7", badge: "P", label: "Commons" },
  workplace: { fill: "#46586e", stroke: "#9fb5cf", badge: "W", label: "Workplace" },
  firm_workplace: { fill: "#46586e", stroke: "#9fb5cf", badge: "W", label: "Workplace" },
};

const TIER_COLOR: Record<"local" | "flash" | "premium", string> = {
  local: "#6ea8ff",
  flash: "#e6a94a",
  premium: "#3fbf8c",
};

/**
 * Shared street network used BOTH to render roads AND to navigate walking
 * citizens so characters always travel cleanly on drawn avenues without
 * crossing building footprints (see docs/lessons.md).
 */
function buildStreetGrid(): {
  avenues: StreetSegment[];
  loops: Point[][];
  buildingSlots: Point[];
} {
  // Logical 760 x 500 city canvas with 4 horizontal avenues & 4 vertical streets.
  const xs = [130, 300, 460, 630];
  const ys = [95, 200, 305, 410];
  const avenues: StreetSegment[] = [];

  ys.forEach((y, yi) => {
    avenues.push({ id: `h-${yi}`, from: { x: 80, y }, to: { x: 680, y } });
  });
  xs.forEach((x, xi) => {
    avenues.push({ id: `v-${xi}`, from: { x, y: 55 }, to: { x, y: 450 } });
  });

  // Closed street-loop itineraries strictly along intersections of xs and ys.
  const loops: Point[][] = [
    // Inner civic plaza loop
    [{ x: 300, y: 200 }, { x: 460, y: 200 }, { x: 460, y: 305 }, { x: 300, y: 305 }],
    // North commercial boulevard loop
    [{ x: 130, y: 95 }, { x: 630, y: 95 }, { x: 630, y: 200 }, { x: 130, y: 200 }],
    // South residential avenue loop
    [{ x: 130, y: 305 }, { x: 630, y: 305 }, { x: 630, y: 410 }, { x: 130, y: 410 }],
    // West-to-east grand perimeter loop
    [{ x: 130, y: 95 }, { x: 630, y: 95 }, { x: 630, y: 410 }, { x: 130, y: 410 }],
    // East academic-civic loop
    [{ x: 460, y: 95 }, { x: 630, y: 95 }, { x: 630, y: 305 }, { x: 460, y: 305 }],
    // West market loop
    [{ x: 130, y: 200 }, { x: 300, y: 200 }, { x: 300, y: 410 }, { x: 130, y: 410 }],
  ];

  // Building block interiors centered cleanly inside each city block (never on streets).
  const buildingSlots: Point[] = [];
  const blockCols = [215, 380, 545];
  const blockRows = [148, 252, 358];
  // Outer ring block pads as city grows
  for (const r of blockRows) {
    for (const c of blockCols) {
      buildingSlots.push({ x: c - 36, y: r });
      buildingSlots.push({ x: c + 36, y: r });
    }
  }
  for (const c of [175, 255, 380, 505, 585]) {
    buildingSlots.push({ x: c, y: 54 });
    buildingSlots.push({ x: c, y: 452 });
  }
  return { avenues, loops, buildingSlots };
}

function interpolateOnLoop(loop: Point[], progress: number): { x: number; y: number; stride: number } {
  const n = loop.length;
  const wrapped = ((progress % 1) + 1) % 1;
  const segFloat = wrapped * n;
  const idx = Math.floor(segFloat) % n;
  const localT = segFloat - Math.floor(segFloat);
  const a = loop[idx];
  const b = loop[(idx + 1) % n];
  return {
    x: a.x + (b.x - a.x) * localT,
    y: a.y + (b.y - a.y) * localT,
    stride: Math.sin(wrapped * Math.PI * 36),
  };
}

export function CivilizationMap({
  cities,
  corridors,
  buildings,
  citizens,
  selectedCityId,
  onSelectCity,
  selectedCitizenId,
  onSelectCitizen,
}: {
  cities: CivCity[];
  corridors: CivCorridor[];
  buildings: CivBuilding[];
  citizens: CivCitizen[];
  selectedCityId: number;
  onSelectCity: (cityId: number) => void;
  selectedCitizenId: number | null;
  onSelectCitizen: (citizenId: number) => void;
}) {
  const [zoomMode, setZoomMode] = useState<"street" | "world">("street");
  const [walking, setWalking] = useState(true);
  const [phase, setPhase] = useState(0);
  const [hoveredCitizenId, setHoveredCitizenId] = useState<number | null>(null);
  const [selectedBuildingId, setSelectedBuildingId] = useState<string | null>(null);

  const grid = useMemo(() => buildStreetGrid(), []);

  useEffect(() => {
    if (!walking || zoomMode !== "street") return;
    if (typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      return;
    }
    let raf = 0;
    let last = performance.now();
    const tick = (now: number) => {
      const dt = Math.min(0.08, (now - last) / 1000);
      last = now;
      setPhase(prev => (prev + dt * 0.045) % 1);
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [walking, zoomMode]);

  const activeCity = useMemo(
    () => cities.find(c => c.id === selectedCityId) || cities[0] || null,
    [cities, selectedCityId],
  );

  const cityBuildings = useMemo(() => {
    if (!activeCity) return [];
    return buildings.filter(b => b.region_id === activeCity.id).slice(0, grid.buildingSlots.length);
  }, [buildings, activeCity, grid.buildingSlots.length]);

  const cityCitizens = useMemo(() => {
    if (!activeCity) return citizens.slice(0, 48);
    const matching = citizens.filter(c => c.region_id === activeCity.id);
    return (matching.length > 0 ? matching : citizens).slice(0, 48);
  }, [citizens, activeCity]);

  const hoveredCitizen = useMemo(
    () => cityCitizens.find(c => c.id === hoveredCitizenId) || null,
    [cityCitizens, hoveredCitizenId],
  );

  const selectedBuilding = useMemo(
    () => cityBuildings.find(b => b.id === selectedBuildingId) || null,
    [cityBuildings, selectedBuildingId],
  );

  return (
    <section className="lc-panel" aria-label="Interactive Civilization Map">
      <header className="lc-panel-head">
        <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
          <h2 className="lc-panel-title">
            {zoomMode === "world"
              ? `World Atlas · ${cities.length} ${cities.length === 1 ? "City" : "Cities"}`
              : `${activeCity?.name || "Foundersburg"} · Street Grid`}
          </h2>
          {cities.length > 1 && (
            <select
              className="lc-select"
              aria-label="Select city"
              value={activeCity?.id ?? ""}
              onChange={e => {
                onSelectCity(Number(e.target.value));
                setZoomMode("street");
              }}
            >
              {cities.map(c => (
                <option key={c.id} value={c.id}>
                  {c.name} ({c.population})
                </option>
              ))}
            </select>
          )}
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
          <div className="lc-segmented" role="group" aria-label="Map zoom level">
            <button
              type="button"
              className="lc-seg-btn"
              aria-pressed={zoomMode === "world"}
              onClick={() => setZoomMode("world")}
            >
              World Map
            </button>
            <button
              type="button"
              className="lc-seg-btn"
              aria-pressed={zoomMode === "street"}
              onClick={() => setZoomMode("street")}
            >
              Street Grid
            </button>
          </div>
          {zoomMode === "street" && (
            <button
              type="button"
              className="lc-btn"
              onClick={() => setWalking(w => !w)}
              aria-pressed={walking}
            >
              {walking ? "Pause Walkers" : "Play Walkers"}
            </button>
          )}
        </div>
      </header>

      <div className="lc-map-wrap">
        {zoomMode === "world" ? (
          <svg className="lc-map-svg" viewBox="0 0 760 500" role="img" aria-label="Multi-city world map with trade corridors">
            <defs>
              <pattern id="lc-world-grid" width="40" height="40" patternUnits="userSpaceOnUse">
                <path d="M 40 0 L 0 0 0 40" fill="none" stroke="rgba(140,168,196,0.12)" strokeWidth="1" />
              </pattern>
            </defs>
            <rect width="760" height="500" fill="#0c1119" />
            <rect width="760" height="500" fill="url(#lc-world-grid)" />

            {/* Inter-city trade & transit corridors */}
            {corridors.map(cor => {
              const orig = cities.find(c => c.id === cor.origin_region_id);
              const dest = cities.find(c => c.id === cor.destination_region_id);
              if (!orig || !dest) return null;
              const x1 = 90 + orig.x * 580;
              const y1 = 70 + orig.y * 360;
              const x2 = 90 + dest.x * 580;
              const y2 = 70 + dest.y * 360;
              return (
                <g key={cor.id}>
                  <line x1={x1} y1={y1} x2={x2} y2={y2} stroke="#3fbf8c" strokeWidth="4" strokeDasharray="8 6" opacity="0.85" />
                  <rect x={(x1 + x2) / 2 - 46} y={(y1 + y2) / 2 - 11} width="92" height="22" rx="4" fill="#0f1319" stroke="#3fbf8c" strokeWidth="1" />
                  <text x={(x1 + x2) / 2} y={(y1 + y2) / 2 + 4} textAnchor="middle" fill="#eef1f6" fontSize="10" fontWeight="600">
                    Corridor #{cor.id}
                  </text>
                </g>
              );
            })}

            {/* Cities */}
            {cities.map(city => {
              const cx = 90 + city.x * 580;
              const cy = 70 + city.y * 360;
              const radius = Math.max(26, Math.min(48, 22 + Math.sqrt(city.population) * 2.6));
              const isSelected = activeCity?.id === city.id;
              return (
                <g
                  key={city.id}
                  style={{ cursor: "pointer" }}
                  onClick={() => {
                    onSelectCity(city.id);
                    setZoomMode("street");
                  }}
                >
                  <circle cx={cx} cy={cy} r={radius + 10} fill="rgba(110,168,255,0.14)" />
                  <circle
                    cx={cx}
                    cy={cy}
                    r={radius}
                    fill={isSelected ? "#1d3557" : "#162030"}
                    stroke={isSelected ? "#6ea8ff" : "#8fb4cf"}
                    strokeWidth={isSelected ? 3 : 2}
                  />
                  <text x={cx} y={cy - 4} textAnchor="middle" fill="#eef1f6" fontSize="13" fontWeight="700">
                    {city.name}
                  </text>
                  <text x={cx} y={cy + 13} textAnchor="middle" fill="#9cc4ff" fontSize="11">
                    {city.population} citizens · {city.currency_code}
                  </text>
                  <rect x={cx - 72} y={cy + radius + 8} width="144" height="24" rx="4" fill="rgba(10,14,20,0.92)" stroke="rgba(140,168,196,0.4)" />
                  <text x={cx} y={cy + radius + 24} textAnchor="middle" fill="#c9d0da" fontSize="10">
                    {city.firms_count} firms · {city.hospitals_count} hosp · {city.universities_count} univ
                  </text>
                </g>
              );
            })}

            {cities.length === 1 && (
              <g>
                <rect x="440" y="390" width="290" height="76" rx="8" fill="rgba(15,19,25,0.9)" stroke="#333b47" />
                <text x="456" y="416" fill="#eef1f6" fontSize="12" fontWeight="700">
                  Frontier Open for Expansion
                </text>
                <text x="456" y="435" fill="#98a1af" fontSize="11">
                  Citizens can charter satellite cities and build
                </text>
                <text x="456" y="451" fill="#98a1af" fontSize="11">
                  inter-city trade and transit corridors.
                </text>
              </g>
            )}
          </svg>
        ) : (
          <svg className="lc-map-svg" viewBox="0 0 760 500" role="img" aria-label={`Street grid of ${activeCity?.name || "Foundersburg"} with typed buildings and walking citizens`}>
            <rect width="760" height="500" fill="#0e141d" />

            {/* City block ground pads */}
            {[148, 252, 358].map((ry, rIdx) =>
              [215, 380, 545].map((cx, cIdx) => (
                <rect
                  key={`block-${rIdx}-${cIdx}`}
                  x={cx - 72}
                  y={ry - 38}
                  width="144"
                  height="76"
                  rx="8"
                  fill={rIdx === 1 && cIdx === 1 ? "#172433" : "#141b25"}
                  stroke="rgba(140,168,196,0.2)"
                  strokeWidth="1"
                />
              )),
            )}

            {/* Shared drawn street grid — roads that walking citizens actually follow */}
            {grid.avenues.map(seg => (
              <g key={seg.id}>
                <line x1={seg.from.x} y1={seg.from.y} x2={seg.to.x} y2={seg.to.y} stroke="#232c39" strokeWidth="18" strokeLinecap="round" />
                <line x1={seg.from.x} y1={seg.from.y} x2={seg.to.x} y2={seg.to.y} stroke="#4e5d73" strokeWidth="1.5" strokeDasharray="7 7" />
              </g>
            ))}

            {/* Street intersection crosswalk markers */}
            {[130, 300, 460, 630].map(ix =>
              [95, 200, 305, 410].map(iy => (
                <circle key={`ix-${ix}-${iy}`} cx={ix} cy={iy} r="4" fill="#323f52" />
              )),
            )}

            {/* Typed civic & commercial buildings placed strictly inside block pads */}
            {cityBuildings.map((b, idx) => {
              const slot = grid.buildingSlots[idx % grid.buildingSlots.length];
              const style = BUILDING_STYLE[b.building_type] || BUILDING_STYLE.workplace;
              const isSelected = selectedBuildingId === b.id;
              return (
                <g
                  key={b.id}
                  style={{ cursor: "pointer" }}
                  onClick={() => setSelectedBuildingId(prev => (prev === b.id ? null : b.id))}
                >
                  <rect
                    x={slot.x - 27}
                    y={slot.y - 22}
                    width="54"
                    height="44"
                    rx="6"
                    fill={style.fill}
                    stroke={isSelected ? "#eef1f6" : style.stroke}
                    strokeWidth={isSelected ? 2.5 : 1.3}
                    opacity={b.status === "building" ? 0.65 : 0.96}
                  />
                  <text x={slot.x} y={slot.y - 2} textAnchor="middle" fill="#eef1f6" fontSize="13" fontWeight="800">
                    {style.badge}
                  </text>
                  <text x={slot.x} y={slot.y + 13} textAnchor="middle" fill="#eef1f6" fontSize="8.5" fontWeight="600">
                    {style.label}
                  </text>
                </g>
              );
            })}

            {/* Recognizable articulated citizen walkers moving along the shared street grid */}
            {cityCitizens.map((cit, idx) => {
              const loop = grid.loops[idx % grid.loops.length];
              const speedFactor = 0.7 + ((cit.id * 17) % 7) * 0.12;
              const offset = ((cit.id * 0.137) % 1);
              const pos = interpolateOnLoop(loop, offset + phase * speedFactor);
              const tierColor = TIER_COLOR[cit.model_tier] || TIER_COLOR.local;
              const isSelected = selectedCitizenId === cit.id;
              const legSwing = walking ? pos.stride * 2.4 : 0;
              return (
                <g
                  key={cit.id}
                  transform={`translate(${pos.x.toFixed(1)}, ${pos.y.toFixed(1)})`}
                  style={{ cursor: "pointer" }}
                  onClick={() => onSelectCitizen(cit.id)}
                  onMouseEnter={() => setHoveredCitizenId(cit.id)}
                  onMouseLeave={() => setHoveredCitizenId(prev => (prev === cit.id ? null : prev))}
                >
                  {/* Selection / model-tier aura */}
                  <circle
                    cx="0"
                    cy="0"
                    r={isSelected ? 13 : 9.5}
                    fill={isSelected ? "rgba(156,196,255,0.28)" : "rgba(10,14,20,0.72)"}
                    stroke={isSelected ? "#eef1f6" : tierColor}
                    strokeWidth={isSelected ? 2.2 : 1.6}
                  />
                  {/* Articulated human silhouette: head, torso, striding legs */}
                  <circle cx="0" cy="-4.5" r="3" fill="#f3dfc1" />
                  <line x1="0" y1="-1.5" x2="0" y2="3.5" stroke={tierColor} strokeWidth="2.8" strokeLinecap="round" />
                  <line x1="0" y1="3.2" x2={-2.2 + legSwing} y2="7.5" stroke="#e8eef7" strokeWidth="1.6" strokeLinecap="round" />
                  <line x1="0" y1="3.2" x2={2.2 - legSwing} y2="7.5" stroke="#e8eef7" strokeWidth="1.6" strokeLinecap="round" />
                  {cit.is_legislator && (
                    <circle cx="6.5" cy="-7" r="3" fill="#e6a94a" stroke="#0e141d" strokeWidth="1" />
                  )}
                  {cit.is_external && (
                    <circle cx="-6.5" cy="-7" r="3" fill="#7de0ee" stroke="#0e141d" strokeWidth="1" />
                  )}
                </g>
              );
            })}

            {/* Hover tooltip or selected building placard */}
            {hoveredCitizen && (
              <g transform="translate(14, 12)">
                <rect width="275" height="44" rx="6" fill="rgba(10,14,20,0.94)" stroke="#6ea8ff" strokeWidth="1.2" />
                <text x="10" y="18" fill="#eef1f6" fontSize="12" fontWeight="700">
                  {hoveredCitizen.name} · {hoveredCitizen.occupation}
                </text>
                <text x="10" y="34" fill="#c9d0da" fontSize="10.5">
                  Tier: {hoveredCitizen.model_tier} · Cash: ${(hoveredCitizen.cash_cents / 100).toFixed(0)} · Click for Bio
                </text>
              </g>
            )}
            {!hoveredCitizen && selectedBuilding && (
              <g transform="translate(14, 12)">
                <rect width="290" height="44" rx="6" fill="rgba(10,14,20,0.94)" stroke="#8fb4cf" strokeWidth="1.2" />
                <text x="10" y="18" fill="#eef1f6" fontSize="12" fontWeight="700">
                  {selectedBuilding.name} ({selectedBuilding.building_type})
                </text>
                <text x="10" y="34" fill="#c9d0da" fontSize="10.5">
                  Zone: {selectedBuilding.zone_key} · Ring {selectedBuilding.ring} · Status: {selectedBuilding.status}
                </text>
              </g>
            )}
          </svg>
        )}
      </div>

      <footer className="lc-map-caption">
        <div className="lc-legend" aria-label="Map legend">
          <span className="lc-legend-item">
            <span className="lc-swatch lc-swatch--circle" style={{ background: TIER_COLOR.local }} />
            Local AI
          </span>
          <span className="lc-legend-item">
            <span className="lc-swatch lc-swatch--circle" style={{ background: TIER_COLOR.flash }} />
            Flash AI
          </span>
          <span className="lc-legend-item">
            <span className="lc-swatch lc-swatch--circle" style={{ background: TIER_COLOR.premium }} />
            Premium AI
          </span>
          <span className="lc-legend-item">
            <span className="lc-swatch" style={{ background: BUILDING_STYLE.hospital.fill }} />
            Hospital
          </span>
          <span className="lc-legend-item">
            <span className="lc-swatch" style={{ background: BUILDING_STYLE.university.fill }} />
            University
          </span>
          <span className="lc-legend-item">
            <span className="lc-swatch" style={{ background: BUILDING_STYLE.courthouse.fill }} />
            Court
          </span>
        </div>
        <span>
          {zoomMode === "street"
            ? "Illustrative citizen movement along the shared street grid · Click any citizen for biography"
            : "Click any city to zoom into its street grid"}
        </span>
      </footer>
    </section>
  );
}
