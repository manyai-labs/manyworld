import { CITY_DISTRICTS, humanize } from "../lib/civicCity.js";
import { DISTRICT_PATHS, initials } from "./civicCityHelpers.js";

export function CivicCityStage({
  variant,
  model,
  selected,
  selectedFirmId,
  selectedPlace,
  visibleAgents,
  showClusters,
  animateLiveActivity,
  constructionMarkers,
  onSelectFirm,
  onSelectPlace,
  onSelectAgent,
  onShowAllPopulation,
}) {
  return <>
    <svg className="civic-city__plot" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
      <defs>
        <pattern id={`civic-grid-${variant}`} width="5" height="5" patternUnits="userSpaceOnUse">
          <path d="M5 0H0V5" fill="none" vectorEffect="non-scaling-stroke" />
        </pattern>
        <marker id={`civic-arrow-${variant}`} viewBox="0 0 8 8" refX="7" refY="4" markerWidth="5" markerHeight="5" orient="auto-start-reverse">
          <path className="civic-city__arrowhead" d="M0 0L8 4L0 8Z" />
        </marker>
      </defs>
      <rect width="100" height="100" className="civic-city__paper" />
      <rect width="100" height="100" fill={`url(#civic-grid-${variant})`} className="civic-city__grid" />
      {Object.entries(DISTRICT_PATHS).map(([id, path]) =>
        <path key={id} d={path} className={`civic-city__district civic-city__district--${id}`} vectorEffect="non-scaling-stroke" />,
      )}
      <path className="civic-city__river" d="M44 -4C36 18 68 27 49 47S58 75 47 104" vectorEffect="non-scaling-stroke" />
      <path className="civic-city__route" d="M1 51H99M48 1V99M17 42L87 69M37 12L66 89" vectorEffect="non-scaling-stroke" />
      <path className="civic-city__contour" d="M44 24c13-10 29 1 26 14s-23 15-30 4 0-15 4-18Zm-17 41c11-8 25 0 24 11s-17 16-27 7-5-13 3-18Z" vectorEffect="non-scaling-stroke" />
      {selected && <>
        <path
          className={selected.isActive ? "civic-city__transect is-active" : "civic-city__transect"}
          d={`M${selected.x} ${selected.y} H92`}
          markerEnd={selected.isActive ? `url(#civic-arrow-${variant})` : undefined}
          vectorEffect="non-scaling-stroke"
        />
        <circle className="civic-city__transect-origin" cx={selected.x} cy={selected.y} r="2.1" vectorEffect="non-scaling-stroke" />
      </>}
      {animateLiveActivity && <path className="civic-city__weather-sweep" d="M-8 10L30 100" vectorEffect="non-scaling-stroke" />}
    </svg>

    {Object.values(CITY_DISTRICTS).map(district => <div
      className={`civic-city__district-label civic-city__district-label--${district.id}`}
      key={district.id}
      style={{ left: `${district.bounds.x + 2}%`, top: `${district.bounds.y + 2}%` }}
    >
      <strong>{district.name}</strong><span>{district.note}</span>
    </div>)}

    {model.firms.map(firm => <button type="button"
      key={`firm-${firm.id}`}
      className={`civic-city__firm civic-city__firm--${firm.layer}${String(firm.id) === String(selectedFirmId) ? " is-selected" : ""}`}
      style={{ left: `${firm.x}%`, top: `${firm.y}%` }}
      title={`${firm.name || "Firm"} · ${humanize(firm.sector || firm.status)}`}
      onClick={() => onSelectFirm(firm.id)}
      aria-label={`Select business ${firm.name || firm.id}`}
      aria-pressed={String(firm.id) === String(selectedFirmId)}
    >
      <span>{String(firm.name || "Firm").replace(/\s+(co|company|inc)\b.*$/i, "").slice(0, 16)}</span>
    </button>)}

    {constructionMarkers}

    {model.places.map(place => <button
      type="button"
      key={`place-${place.id}`}
      className={[
        "civic-city__place",
        place.kind === "licensing_office" ? "is-permit-office" : "",
        selectedPlace && String(selectedPlace.id) === String(place.id) ? "is-selected" : "",
      ].filter(Boolean).join(" ")}
      style={{ left: `${place.x}%`, top: `${place.y}%` }}
      title={`${place.name} · ${humanize(place.kind)} · ${place.businessOccupancy}/${place.capacity || "∞"} present${place.queueDepth ? ` · queue ${place.queueDepth}` : ""}`}
      onClick={() => onSelectPlace(place.id)}
      aria-pressed={selectedPlace && String(selectedPlace.id) === String(place.id)}
      aria-label={`Select ${place.name}, ${humanize(place.kind)}, ${place.businessOccupancy} of ${place.capacity || "unbounded"} present${place.queueDepth ? `, queue ${place.queueDepth}` : ""}`}
    >
      <i />
      {place.kind === "licensing_office" && <span>
        Permit office · {place.businessOccupancy}/{place.capacity} · q{place.queueDepth}
      </span>}
    </button>)}

    <div className="civic-city__agent-layer">
      {visibleAgents.map(agent => <button
        key={agent.id}
        type="button"
        className={[
          "civic-city__agent",
          `civic-city__agent--${agent.layer}`,
          `is-${agent.activityState.replaceAll(" ", "-")}`,
          selected && String(selected.id) === String(agent.id) ? "is-selected" : "",
        ].filter(Boolean).join(" ")}
        style={{ left: `${agent.x}%`, top: `${agent.y}%` }}
        onClick={() => onSelectAgent(agent.id)}
        aria-pressed={selected && String(selected.id) === String(agent.id)}
        aria-label={`${agent.name}, ${humanize(agent.role || agent.occupation || agent.kind)}, ${humanize(agent.activityState)}${agent.runtimeActivity?.active_calls > 1 ? `, ${agent.runtimeActivity.active_calls} active calls` : ""}`}
      >
        <span>{initials(agent.name)}</span>
      </button>)}
    </div>

    {showClusters && <div className="civic-city__cluster-layer" aria-label="Peripheral resident clusters">
      {model.clusters.map(cluster => <button
        key={cluster.id}
        type="button"
        className="civic-city__cluster"
        style={{ left: `${cluster.x}%`, top: `${cluster.y}%` }}
        onClick={onShowAllPopulation}
        aria-label={`Show ${cluster.count} ${cluster.label} peripheral residents individually`}
      >
        <strong>{cluster.count}</strong>
        <span>{cluster.label}</span>
      </button>)}
    </div>}
  </>;
}
