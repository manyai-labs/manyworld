import { CITY_LAYERS, humanize } from "../lib/civicCity.js";
import { constructionStage, coordinateCopy, statusCopy } from "./civicCityHelpers.js";

/** @param {any} props */
export function CivicCityToolbar({
  variant,
  cityView,
  compactCity,
  status,
  connected,
  tick,
  historical,
  phase,
  runtime,
  model,
  activityDay,
  onObserverStateChange,
  recordedAvailable,
  render3d,
  changeView,
  filtersOpen,
  setFiltersOpen,
  activeLayer,
  layerCounts,
  changeLayer,
  populationMode,
  changePopulation,
  query,
  changeQuery,
  activeOnly,
  changeActiveOnly,
  loading,
  error,
  selectedHouseholdId,
  selectedInstitutionId,
  selectedProject,
  selectedPlace,
  selectedFirm,
  selected,
  societySelected,
  selectedHousehold,
  selectedInstitution,
  society,
  visibleAgents,
  changeSelection,
  changeFirmSelection,
  changePlaceSelection,
  changeProjectSelection,
  changeSocietySelection,
}) {
  return (
    <div className="civic-city__toolbar">
      <header className="civic-city__mast">
        <div className="civic-city__heading">
          <p>Civic Weather Room <span>Map sheet 01</span></p>
          <h2 id={`civic-city-title-${variant}`}>{cityView === "3d" ? "Explore the district" : "The living city"}</h2>
          {compactCity && <span className="civic-city__scene-status">{statusCopy(status, connected, tick, historical)}</span>}
          <p className="civic-city__lede">See who is working, what changed, and which committed record proves it.</p>
        </div>
        <details className="civic-city__statistics" open={!compactCity}>
          <summary>City details</summary>
          <dl className="civic-city__run-state" aria-label="City run state">
            {!compactCity && <div><dt>Feed</dt><dd><i className={connected ? "is-live" : "is-offline"} />{statusCopy(status, connected, tick, historical)}</dd></div>}
            <div><dt>Phase</dt><dd>{humanize(phase, "Between phases")}</dd></div>
            <div><dt>AI live</dt><dd>{historical || !runtime || cityView === "recorded" ? "Unavailable in this view" : `${model.counts.thinking} thinking · ${model.counts.queued} queued`}</dd></div>
            <div><dt>Recorded day</dt><dd>{activityDay ? `${activityDay.changed_agents} agents · ${activityDay.total} events` : `${model.counts.settled} completed · ${model.counts.rejected} rejected`}</dd></div>
            <div><dt>Residents</dt><dd>{model.counts.residents} <small>{model.population.core} core</small></dd></div>
            {model.population.knownLivingOutside != null && <div><dt>Known outside</dt><dd>{model.population.knownLivingOutside}</dd></div>}
            <div><dt>Construction</dt><dd>{model.counts.construction} <small>stored projects</small></dd></div>
            <div><dt>Permit queue</dt><dd>{model.civic?.enabled ? model.counts.queue : "—"}</dd></div>
          </dl>
        </details>
      </header>

      <div className="civic-city__controls">
        <div className="civic-city__view-toggle" role="group" aria-label="City view">
          <span>Projection</span>
          <div>
            <button type="button" aria-pressed={cityView === "atlas"} onClick={() => changeView("atlas")}>Atlas</button>
            {onObserverStateChange && <button type="button" disabled={!recordedAvailable} aria-pressed={cityView === "recorded"} onClick={() => changeView("recorded")}>Recorded day</button>}
            {render3d && <button type="button" aria-pressed={cityView === "3d"} onClick={() => changeView("3d")}>3D · experimental</button>}
            {onObserverStateChange && <button type="button" aria-pressed={cityView === "list"} onClick={() => changeView("list")}>List</button>}
          </div>
        </div>
        <details className="civic-city__filter-panel" open={filtersOpen} onToggle={event => setFiltersOpen(event.currentTarget.open)}>
          <summary>Layers and agent filters</summary>
          <div className="civic-city__filters">
            <div className="civic-city__layers" role="group" aria-label="City evidence layer">
              {CITY_LAYERS.map(layer => <button
                key={layer.id}
                type="button"
                className={activeLayer === layer.id ? "is-active" : ""}
                aria-pressed={activeLayer === layer.id}
                onClick={() => changeLayer(layer.id)}
              >
                <span>{layer.shortLabel}</span><b>{layerCounts[layer.id]}</b>
              </button>)}
            </div>
            {model.population.periphery > 0 && <div className="civic-city__population" role="group" aria-label="City population detail">
              <span>Population detail</span>
              <div>
                <button type="button" aria-pressed={populationMode === "core"} onClick={() => changePopulation("core")}>Core <b>{model.population.core}</b></button>
                <button type="button" aria-pressed={populationMode === "all"} onClick={() => changePopulation("all")}>Everyone <b>{model.population.total}</b></button>
                <button type="button" aria-pressed={populationMode === "clusters"} onClick={() => changePopulation("clusters")}>Clusters <b>{model.population.periphery}</b></button>
              </div>
            </div>}
            <label className="civic-city__search">
              <span>Find an agent</span>
              <input
                type="search"
                value={query}
                onChange={event => changeQuery(event.target.value)}
                placeholder="Name, role, event…"
              />
            </label>
            <label className="civic-city__active-toggle">
              <input type="checkbox" checked={activeOnly} onChange={event => changeActiveOnly(event.target.checked)} />
              <span>Live or changed this tick</span>
            </label>
          </div>
        </details>
      </div>

      <label className="civic-city__object-explorer">
        <span>Keyboard explorer</span>
        <select aria-label="Keyboard explorer" disabled={loading || Boolean(error)}
          value={selectedHouseholdId != null ? `household:${selectedHouseholdId}` : selectedInstitutionId != null ? `institution:${selectedInstitutionId}`
            : selectedProject ? `project:${selectedProject.id}` : selectedPlace ? `place:${selectedPlace.id}`
            : selectedFirm ? `firm:${selectedFirm.id}` : selected ? `agent:${selected.id}` : ""}
          onChange={event => {
            const value = event.target.value;
            const index = value.indexOf(":");
            const kind = value.slice(0, index), id = value.slice(index + 1);
            if (kind === "agent") changeSelection(id);
            if (kind === "firm") changeFirmSelection(id);
            if (kind === "place") changePlaceSelection(id);
            if (kind === "project") changeProjectSelection(id);
            if (kind === "household" || kind === "institution") changeSocietySelection(kind, id);
          }}>
          <option value="">Choose a public object</option>
          {societySelected && !selectedHousehold && !selectedInstitution && <option
            value={selectedHouseholdId != null ? `household:${selectedHouseholdId}` : `institution:${selectedInstitutionId}`}>
            Selected identity unavailable at this tick
          </option>}
          <optgroup label="Households">{society.households.available && society.households.items.map(item =>
            <option key={item.id} value={`household:${item.id}`}>{item.name} · {item.members.length} visible members</option>)}</optgroup>
          <optgroup label="Institutions">{society.institutions.available && society.institutions.items.map(item =>
            <option key={item.id} value={`institution:${item.id}`}>{item.name} · bank</option>)}</optgroup>
          <optgroup label="Businesses">{model.firms.map(firm => <option key={firm.id} value={`firm:${firm.id}`}>{firm.name || `Firm ${firm.id}`}</option>)}</optgroup>
          <optgroup label="Places">{model.places.map(place => <option key={place.id} value={`place:${place.id}`}>{place.name || `Place ${place.id}`}</option>)}</optgroup>
          <optgroup label="Construction projects">{model.constructionProjects.map(project => <option key={project.id} value={`project:${project.id}`}>{project.name} · {humanize(constructionStage(project))}</option>)}</optgroup>
          <optgroup label="Agents">{visibleAgents.map(agent => <option key={agent.id} value={`agent:${agent.id}`}>{agent.name}</option>)}</optgroup>
        </select>
        <span>One selection across city views</span>
      </label>
    </div>
  );
}

/** @param {any} props */
export function CivicCityActivityDock({ historical, tick, liveAgents, changedAgents, onSelectAgent }) {
  return (
    <section className="civic-city__activity-dock" aria-label="Live agent activity dock">
      <header>
        <div><span>Agent activity</span><strong>{historical ? `Tick ${tick}` : "Live operations"}</strong></div>
        <small>{historical
          ? "Runtime overlays are disabled for historical views."
          : `${liveAgents.length} live · ${changedAgents.length} changed this tick`}</small>
      </header>
      <div className="civic-city__activity-dock-items">
        {[...liveAgents, ...changedAgents].slice(0, 12).map(agent => <button
          key={`activity-${agent.id}`}
          type="button"
          className={`is-${agent.activityState}`}
          onClick={() => onSelectAgent(agent.id)}
          aria-label={`Select ${agent.name}, ${humanize(agent.activityState)}`}
        >
          <i aria-hidden="true" />
          <span><strong>{agent.name}</strong><small>{humanize(agent.activityState)} · Agent #{agent.id}</small></span>
          {agent.runtimeActivity?.active_calls > 1 && <b>{agent.runtimeActivity.active_calls}</b>}
        </button>)}
        {!liveAgents.length && !changedAgents.length && <p>
          <strong>No agents are active at this observation.</strong>
          <span>Queued and thinking calls appear here; committed outcomes remain in the evidence lens.</span>
        </p>}
      </div>
    </section>
  );
}

/** @param {any} props */
export function CivicCityLensFooter({ coordinateMode, lineage, historical, tick, hasRuntimeActivity }) {
  return (
    <footer>
      <span><i className={`civic-city__provenance civic-city__provenance--${coordinateMode}`} />{coordinateCopy(coordinateMode)}</span>
      {lineage && <small>Semantics {lineage.semantics} · projection {lineage.projection} · policy {lineage.policy}</small>}
      {historical && <small>City evidence resolves at tick {tick}; live runtime overlays are disabled.</small>}
      {!historical && hasRuntimeActivity && <small>Live activity is ephemeral observer telemetry. It is not a thought trace or committed world state.</small>}
      <small>City selection is observer-only. Atlas markers are separated for selection; use evidence for recorded locations. Ledger and replay truth remain immutable.</small>
    </footer>
  );
}
