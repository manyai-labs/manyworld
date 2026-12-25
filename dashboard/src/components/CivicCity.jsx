/*
THESIS: A daylit civic weather room where the city itself is the primary operating instrument.
OWN-WORLD: Municipal survey plates, plotted districts, acetate evidence layers, and named signal inks.
STORY: Orient to the run, find working agents, select a city mark, then follow its committed evidence.
FIRST VIEWPORT: Stable civic navigation frames a two-thirds live atlas and a one-third evidence lens.
FORM: Civic Weather Room, grounded direction position 4; surveyed evidence-transect staging; seed 5d725ec9.
*/
import {
  lazy,
  Suspense,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { Link } from "react-router";
import { cityEvidenceParams } from "../app/cityNavigation.js";
import { CityCameraControls } from "./CityCameraControls.jsx";
import { CityAtlasViewport } from "./CityAtlasViewport.jsx";
import { CitySocietyEvidence } from "./CitySocietyEvidence.jsx";
import { citySociety, householdForPerson } from "../lib/citySociety.js";
import "./city-workspace.css";
import { CityObservationBar, CitySelectionBreadcrumb } from "./CityObservationBar.jsx";
import { CityObjectList } from "./CityObjectList.jsx";
import { ErrorBoundary } from "./ErrorBoundary";
import { cityObjectRows, cityObjectMatches } from "../lib/cityObjectList.js";
import { DEFAULT_CITY_CAMERA, cityFollowState, normalizeCityCamera } from "../lib/cityCamera.js";
import {
  CITY_LAYERS,
  cityPersonHref,
  deriveCityModel,
  filterCityAgents,
  humanize,
  resolveCityFilterPatch,
  semanticReceiptForEvent,
} from "../lib/civicCity.js";
import {
  ACTIVE_RUN_STATUSES,
  constructionMetrics,
  constructionStage,
  coordinateCopy,
  payloadFacts,
} from "./civicCityHelpers.js";
import { CivicCityStage } from "./CivicCityStage.jsx";
import { CivicCityActivityDock, CivicCityLensFooter, CivicCityToolbar } from "./CivicCityToolbar.jsx";
import {
  CivicCityAgentEvidence,
  CivicCityFirmEvidence,
  CivicCityPlaceEvidence,
} from "./CivicCityInspector.jsx";

const RecordedDayCity = lazy(() => import("./LiveCity").then(module => ({ default: module.RecordedDayCity })));

/** @param {any} props */
export function CivicCity(props) {
  const {
    agents = [],
    firms = [],
    events = [],
    map = null,
    frame = null,
    conversations = null,
    conversationsLoading = false,
    conversationsError = "",
    civic = null,
    runtime = null,
    runId = "",
    tick = "live",
    phase = "",
    status = "",
    connected = true,
    loading = false,
    error = "",
    lineage = null,
    historical = false,
    variant = "world-os",
    observerState = null,
    onObserverStateChange = null,
  } = props;
  const [localActiveLayer, setLocalActiveLayer] = useState("all");
  const compactCity = Boolean(observerState && onObserverStateChange);
  const [localQuery, setLocalQuery] = useState("");
  const [localActiveOnly, setLocalActiveOnly] = useState(false);
  const [localSelectedId, setLocalSelectedId] = useState(null);
  const [localSelectedPlaceId, setLocalSelectedPlaceId] = useState(null);
  const [localSelectedProjectId, setLocalSelectedProjectId] = useState(null);
  const [localSelectedFirmId, setLocalSelectedFirmId] = useState(null);
  const [localSociety, setLocalSociety] = useState(null);
  const [localCamera, setLocalCamera] = useState(null);
  const [localFollow, setLocalFollow] = useState(null);
  const cameraPositionRef = useRef(DEFAULT_CITY_CAMERA);
  const [localPopulation, setLocalPopulation] = useState("core");
  const [localView, setLocalView] = useState("atlas");
  const activeLayer = observerState?.layer ?? localActiveLayer;
  const query = observerState?.q ?? localQuery;
  const activeOnly = observerState?.activeOnly ?? localActiveOnly;
  const selectedId = observerState?.agent ?? localSelectedId;
  const selectedPlaceId = observerState?.place ?? localSelectedPlaceId;
  const selectedProjectId = observerState?.project ?? localSelectedProjectId;
  const selectedFirmId = observerState?.firm ?? localSelectedFirmId;
  const selectedHouseholdId = observerState ? observerState.household : localSociety?.household;
  const selectedInstitutionId = observerState ? observerState.institution : localSociety?.institution;
  const societySelected = selectedHouseholdId != null || selectedInstitutionId != null;
  const populationMode = observerState?.population ?? localPopulation;
  const rawCityView = observerState?.view ?? localView;
  // Retired ?view=diorama bookmarks resolve cleanly to the evidence-safe Atlas.
  const cityView = rawCityView === "diorama" ? "atlas" : rawCityView;
  const followId = observerState ? observerState.follow : localFollow;
  const savedCamera = normalizeCityCamera(observerState ? observerState.camera : localCamera);
  const [filtersOpen, setFiltersOpen] = useState(Boolean(query || activeLayer !== "all" || activeOnly));
  const lensRef = useRef(null);
  const model = useMemo(
    () => deriveCityModel({ agents, firms, events, map, civic, runtime, tick, historical }),
    [agents, firms, events, map, civic, runtime, tick, historical],
  );
  const needle = query.trim().toLowerCase();
  const visibleAgents = filterCityAgents(model.agents, {
    layer: activeLayer,
    q: cityView === "list" ? "" : query,
    activeOnly,
   }).filter(agent => !props.activityActorIds || props.activityActorIds.includes(Number(agent.id))).filter(agent => cityView !== "list" || cityObjectMatches({
    name: agent.name, id: agent.id, role: agent.role, label: "Person",
  }, query));
  const showClusters = populationMode === "clusters"
    && activeLayer === "all"
    && !activeOnly
    && !needle;
  const selectedPlace = model.places.find(
    place => String(place.id) === String(selectedPlaceId),
  ) || null;
  const selectedProject = model.constructionProjects.find(
    project => String(project.id) === String(selectedProjectId),
  ) || null;
  const selectedFirm = model.firms.find(firm => String(firm.id) === String(selectedFirmId)) || null;
  const society = citySociety(map, model.selectedTick);
  const selectedHousehold = society.households.available ? society.households.items.find(
    item => String(item.id) === String(selectedHouseholdId)) || null : null;
  const selectedInstitution = society.institutions.available ? society.institutions.items.find(
    item => item.id === selectedInstitutionId) || null : null;
  const selected = societySelected || selectedPlace || selectedProject || selectedFirm ? null : (
    visibleAgents.find(agent => String(agent.id) === String(selectedId))
      || (!followId && (visibleAgents.find(agent => agent.isActive)
        || visibleAgents.find(agent => agent.event) || visibleAgents[0]))
      || null
  );
  const personHousehold = householdForPerson(society.households, selected?.id);
  const follow = cityFollowState(model.agents, visibleAgents, followId, loading || Boolean(error));
  const displayCamera = follow.target
    ? { ...savedCamera, x: follow.target.x, y: follow.target.y } : savedCamera;
  const cameraSelection = selectedProject || selectedPlace || selectedFirm || selected;
  useLayoutEffect(() => {
    if (cityView !== "recorded") cameraPositionRef.current = displayCamera;
  }, [cityView, displayCamera.x, displayCamera.y, displayCamera.zoom]);
  const selectedIndex = selected
    ? visibleAgents.findIndex(agent => String(agent.id) === String(selected.id))
    : -1;
  useEffect(() => {
    if (!observerState || !onObserverStateChange || props.suspendSelectionRepair || loading || error || followId || societySelected) return;
    const resolvedId = selected ? Number(selected.id) : null;
    if (observerState.firm != null) {
      if (!selectedFirm) onObserverStateChange({ firm: null, agent: resolvedId }, { replace: true, onlyIfCurrent: true });
      return;
    }
    if (observerState.project != null) {
      if (!selectedProject) {
        onObserverStateChange(
          { project: null, agent: resolvedId },
          { replace: true, onlyIfCurrent: true },
        );
      }
      return;
    }
    if (observerState.place != null) {
      if (!selectedPlace) {
        onObserverStateChange(
          { place: null, agent: resolvedId },
          { replace: true, onlyIfCurrent: true },
        );
      }
      return;
    }
    if (observerState.agent !== resolvedId) {
      onObserverStateChange({ agent: resolvedId }, { replace: true, onlyIfCurrent: true });
    }
  }, [
    props.suspendSelectionRepair,
    loading,
    error,
    observerState,
    followId,
    societySelected,
    onObserverStateChange,
    selected,
    selectedPlace,
    selectedProject,
    selectedFirm,
  ]);
  const employer = selected?.employer_id == null
    ? null
    : model.firms.find(firm => String(firm.id) === String(selected.employer_id));
  const eventFacts = payloadFacts(selected?.event?.payload);
  const semanticReceipt = semanticReceiptForEvent(selected?.event, model.receipts);
  const associatedFirm = selectedPlace
    ? model.firms.find(firm =>
      String(firm.place_id) === String(selectedPlace.id)
      || (selectedPlace.owner_type === "firm"
        && String(firm.id) === String(selectedPlace.owner_id)))
    : null;
  const associatedInstitution = selectedPlace?.owner_type === "bank"
    ? society.institutions.items.find(item => item.id === `bank:${selectedPlace.owner_id}`) : null;
  const selectedProjectMetrics = constructionMetrics(selectedProject);
  const busiestOffice = [...(model.civic?.offices || [])]
    .sort((left, right) => Number(right.occupancy) - Number(left.occupancy))[0];
  /* A tick is carried into the lens links only when this view is itself a
     reconstruction. The live Observatory passes the feed's current tick for
     display; pinning it into a link would open the destination workspace as a
     frozen historical view of a run that is still moving. */
  const commonParams = cityEvidenceParams({ ...observerState, tick: historical ? String(tick) : "live",
    firm: selectedFirm?.id, agent: followId || selected?.id, follow: followId, place: selectedPlace?.id, project: selectedProject?.id,
    household: selectedHouseholdId, institution: selectedInstitutionId,
    view: cityView, layer: activeLayer, q: query, population: populationMode, activeOnly,
    camera: observerState ? observerState.camera : localCamera });
  const commonSuffix = commonParams.toString() ? `?${commonParams}` : "";
  const firmHref = selectedFirm && runId
    ? `/runs/${encodeURIComponent(runId)}/organizations/firm/${encodeURIComponent(selectedFirm.id)}${commonSuffix}` : null;
  const priceParams = new URLSearchParams(commonParams);
  priceParams.set("view", "prices");
  if (selectedFirm) priceParams.set("price_firm", String(selectedFirm.id));
  const pricesHref = selectedFirm && runId ? `/runs/${encodeURIComponent(runId)}/markets?${priceParams}` : null;
  const peopleHref = cityPersonHref(runId, selected?.id, commonSuffix);
  const worldPlaceParams = new URLSearchParams(commonParams);
  if (selectedPlace) {
    worldPlaceParams.set("place", String(selectedPlace.id));
    worldPlaceParams.set("view", cityView);
  }
  const placeHref = selectedPlace && runId
    ? `/runs/${encodeURIComponent(runId)}/world?${worldPlaceParams}`
    : null;
  const worldProjectParams = new URLSearchParams(commonParams);
  if (selectedProject) {
    worldProjectParams.set("project", String(selectedProject.id));
    worldProjectParams.set("view", cityView);
  }
  const projectHref = selectedProject && runId
    ? `/runs/${encodeURIComponent(runId)}/world?${worldProjectParams}`
    : null;
  const completedPlaceParams = new URLSearchParams(commonParams);
  if (selectedProject?.place_id != null) {
    completedPlaceParams.set("place", String(selectedProject.place_id));
    completedPlaceParams.set("view", cityView);
  }
  const completedPlaceHref = selectedProject?.place_id != null && runId
    ? `/runs/${encodeURIComponent(runId)}/world?${completedPlaceParams}`
    : null;
  const layerCounts = Object.fromEntries(
    CITY_LAYERS.map(layer => [
      layer.id,
      layer.id === "all"
        ? model.agents.length
        : model.agents.filter(agent => agent.layer === layer.id || agent.eventLayer === layer.id).length,
    ]),
  );
  const providerActive = runtime?.global?.in_flight;
  const providerCapacity = runtime?.global?.capacity;
  const liveAgents = model.agents
    .filter(agent => agent.runtimeActivity)
    .sort((left, right) => {
      const precedence = { thinking: 0, queued: 1 };
      return (precedence[left.activityState] ?? 2) - (precedence[right.activityState] ?? 2)
        || Number(left.id) - Number(right.id);
    });
  const changedAgents = model.agents
    .filter(agent => agent.transitionEvent && !agent.runtimeActivity)
    .sort((left, right) => Number(right.transitionEvent.id) - Number(left.transitionEvent.id));

  const moveSelection = direction => {
    setLocalSociety(null);
    if (!visibleAgents.length) return;
    const nextIndex = (Math.max(0, selectedIndex) + direction + visibleAgents.length) % visibleAgents.length;
    const nextId = visibleAgents[nextIndex].id;
    if (onObserverStateChange) onObserverStateChange({ agent: nextId });
    else {
      setLocalFollow(null);
      setLocalSelectedId(nextId);
      setLocalSelectedPlaceId(null);
      setLocalSelectedProjectId(null);
      setLocalSelectedFirmId(null);
    }
  };
  const changeObserverFilter = (update, options) => {
    if (societySelected) {
      onObserverStateChange(update, options);
      return;
    }
    const patch = resolveCityFilterPatch(model.agents, {
      layer: activeLayer,
      q: query,
      activeOnly,
      agent: selectedId,
    }, update);
    onObserverStateChange(followId ? { ...patch, agent: followId } : patch, options);
  };
  const changeLayer = value => {
    if (onObserverStateChange) changeObserverFilter({ layer: value });
    else setLocalActiveLayer(value);
  };
  const changeQuery = value => {
    if (onObserverStateChange) {
      if (value && populationMode === "clusters") {
        onObserverStateChange({ q: value, population: "all", agent: followId || null }, { replace: true });
      } else {
        changeObserverFilter({ q: value }, { replace: true });
      }
    } else {
      setLocalQuery(value);
      if (value && populationMode === "clusters") {
        setLocalPopulation("all");
        setLocalSelectedId(null);
      }
    }
  };
  const changeActiveOnly = value => {
    if (onObserverStateChange) changeObserverFilter({ activeOnly: value });
    else setLocalActiveOnly(value);
  };
  const changeSelection = value => {
    setLocalSociety(null);
    if (onObserverStateChange) onObserverStateChange({ agent: value });
    else {
      if (String(value) !== String(localFollow)) setLocalFollow(null);
      setLocalSelectedId(value);
      setLocalSelectedPlaceId(null);
      setLocalSelectedProjectId(null);
      setLocalSelectedFirmId(null);
    }
  };
  const changePlaceSelection = value => {
    setLocalSociety(null);
    if (onObserverStateChange) onObserverStateChange({ place: value });
    else {
      setLocalFollow(null);
      setLocalSelectedPlaceId(value);
      setLocalSelectedId(null);
      setLocalSelectedProjectId(null);
      setLocalSelectedFirmId(null);
    }
  };
  const changeProjectSelection = value => {
    setLocalSociety(null);
    if (onObserverStateChange) onObserverStateChange({ project: value });
    else {
      setLocalFollow(null);
      setLocalSelectedProjectId(value);
      setLocalSelectedPlaceId(null);
      setLocalSelectedId(null);
      setLocalSelectedFirmId(null);
    }
  };
  const changeFirmSelection = value => {
    setLocalSociety(null);
    if (onObserverStateChange) onObserverStateChange({ firm: value });
    else {
      setLocalFollow(null);
      setLocalSelectedFirmId(value);
      setLocalSelectedId(null);
      setLocalSelectedPlaceId(null);
      setLocalSelectedProjectId(null);
    }
  };
  const changeSocietySelection = (kind, value) => {
    if (onObserverStateChange) onObserverStateChange({ [kind]: value });
    else {
      setLocalSociety({ [kind]: value });
      setLocalFollow(null);
      setLocalSelectedId(null);
      setLocalSelectedPlaceId(null);
      setLocalSelectedProjectId(null);
      setLocalSelectedFirmId(null);
    }
  };
  const inspectHouseholdPerson = value => {
    if (onObserverStateChange) onObserverStateChange({ agent: value, layer: "all", q: "", activeOnly: false });
    else {
      changeSelection(value);
      setLocalActiveLayer("all");
      setLocalQuery("");
      setLocalActiveOnly(false);
    }
  };
  const changeCamera = (value, options) => {
    const next = normalizeCityCamera(value);
    if (onObserverStateChange) onObserverStateChange({ camera: next,
      ...(options?.keepFollow ? {} : { follow: null }) }, { replace: options?.replace });
    else { setLocalCamera(next); if (!options?.keepFollow) setLocalFollow(null); }
  };
  const toggleFollow = () => {
    if (followId) { changeCamera(cameraPositionRef.current); return; }
    if (!selected) return;
    if (onObserverStateChange) onObserverStateChange({ agent: Number(selected.id), follow: Number(selected.id) });
    else { setLocalSelectedId(selected.id); setLocalFollow(Number(selected.id)); }
  };
  const changeView = value => {
    if (onObserverStateChange) onObserverStateChange({ view: value });
    else setLocalView(value);
  };
  const changePopulation = value => {
    const clusterPatch = value === "clusters"
      ? { population: value, q: null, layer: null, activeOnly: false, agent: null, place: null, project: null, firm: null }
      : { population: value, agent: null, place: null, project: null, firm: null };
    if (onObserverStateChange) onObserverStateChange(followId ? { ...clusterPatch, agent: followId } : clusterPatch);
    else {
      setLocalPopulation(value);
      setLocalSelectedId(localFollow);
      setLocalSelectedPlaceId(null);
      setLocalSelectedProjectId(null);
      setLocalSelectedFirmId(null);
      if (value === "clusters") {
        setLocalQuery("");
        setLocalActiveLayer("all");
        setLocalActiveOnly(false);
      }
    }
  };
  const resetView = () => {
    setLocalSociety(null);
    if (onObserverStateChange) {
      onObserverStateChange({
        q: null,
        layer: null,
        activeOnly: false,
        agent: null,
        place: null,
        project: null,
        firm: null,
        household: null,
        institution: null,
        camera: null,
        follow: null,
        population: null,
      });
      return;
    }
    setLocalQuery("");
    setLocalActiveLayer("all");
    setLocalActiveOnly(false);
    setLocalSelectedId(null);
    setLocalSelectedPlaceId(null);
    setLocalSelectedProjectId(null);
    setLocalSelectedFirmId(null);
    setLocalCamera(null);
    setLocalFollow(null);
    setLocalPopulation("core");
  };
  const openMobileLens = () => {
    const reduceMotion = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    if(lensRef.current)lensRef.current.scrollTop=0;
    lensRef.current?.focus({ preventScroll: true });
    lensRef.current?.scrollIntoView({
      behavior: reduceMotion ? "auto" : "smooth",
      block: "start",
    });
  };
  const runIsActive = ACTIVE_RUN_STATUSES.has(String(status).toLowerCase());
  const animateLiveActivity = tick === "live" && connected && !historical && liveAgents.length > 0;

  return <section
    className={`civic-city civic-city--${variant} civic-city--view-${cityView}${compactCity ? " civic-city--compact" : ""}${model.agents.length > 72 ? " civic-city--dense" : ""}`}
    aria-labelledby={`civic-city-title-${variant}`}
    aria-busy={loading}
  >
    <CivicCityToolbar {...{
      variant, cityView, compactCity, status, connected, tick, historical, phase, runtime, model,
      activityDay: props.activityDay, onObserverStateChange, recordedAvailable: props.recordedAvailable,
      render3d: props.render3d, changeView, filtersOpen, setFiltersOpen, activeLayer, layerCounts,
      changeLayer, populationMode, changePopulation, query, changeQuery, activeOnly, changeActiveOnly,
      loading, error, selectedHouseholdId, selectedInstitutionId, selectedProject, selectedPlace,
      selectedFirm, selected, societySelected, selectedHousehold, selectedInstitution, society,
      visibleAgents, changeSelection, changeFirmSelection, changePlaceSelection, changeProjectSelection,
      changeSocietySelection,
    }} />
    <div className="civic-city__workfield">
      <div className={`civic-city__atlas civic-city__atlas--${cityView}`}>
        {cityView === "3d" && props.render3d?.({ visibleAgents, selected, onOpenEvidence: openMobileLens })}
        {cityView === "recorded" && !props.recordedAvailable && <p className="city-capability-note">This run has no recorded presence for this day. Agent activity remains available in Atlas and List.</p>}
        {cityView === "list" && <CityObjectList
          key={`${runId}:${observerState?.fork}:${tick}:${activeLayer}:${populationMode}:${activeOnly}`}
          rows={cityObjectRows(model, society, visibleAgents, query)} state={observerState}
          tick={model.selectedTick} query={query} onQuery={changeQuery} onSelect={onObserverStateChange}
          housingSupply={Array.isArray(map?.housing_supply) ? map.housing_supply : undefined}
          regions={model.regions}
          onOpenEvidence={openMobileLens} disabled={loading || Boolean(error)} />}
        {cityView === "recorded" && <ErrorBoundary label="Recorded-day city view" compact resetKey={`${runId}:${tick}`}>
          <Suspense fallback={<p role="status">Loading recorded-day renderer…</p>}>
            <RecordedDayCity
              key={`${frame?.snapshot_version}:${populationMode}:${activeLayer}:${query}:${activeOnly}`}
              frame={frame} visibleAgentIds={visibleAgents.map(agent => Number(agent.id))}
              selectedAgentId={selected?.id ?? null} onSelectAgent={changeSelection}
              camera={savedCamera} followId={followId} cameraPositionRef={cameraPositionRef} onCameraChange={changeCamera}
              onOpenEvidence={openMobileLens}
              onPinDay={() => frame && onObserverStateChange({ tick: String(frame.tick) })}
              historical={historical} loading={loading} error={error}
              conversations={conversations} conversationsLoading={conversationsLoading} conversationsError={conversationsError}
            />
          </Suspense>
        </ErrorBoundary>}
        <div className="civic-city__map-field" hidden={cityView !== "atlas"}>
          <div className="civic-city__atlas-meta">
            <span className={`civic-city__source civic-city__source--${model.coordinateMode}`}>{coordinateCopy(model.coordinateMode)}</span>
            <span>{showClusters
              ? `${visibleAgents.length} core marks + ${model.population.clusteredAgents} clustered residents`
              : `${visibleAgents.length} of ${model.population.total} residents visible`}</span>
          </div>
          <CityAtlasViewport camera={displayCamera} onCameraChange={changeCamera} disabled={loading || Boolean(error)}>
            <CivicCityStage
              variant={variant}
              model={model}
              selected={selected}
              selectedFirmId={selectedFirmId}
              selectedPlace={selectedPlace}
              visibleAgents={visibleAgents}
              showClusters={showClusters}
              animateLiveActivity={animateLiveActivity}
              onSelectFirm={changeFirmSelection}
              onSelectPlace={changePlaceSelection}
              onSelectAgent={changeSelection}
              onShowAllPopulation={() => changePopulation("all")}
              constructionMarkers={model.constructionProjects
                .filter(project => !(project.status === "completed" && project.place_id != null))
                .map(project => {
                  const metrics = constructionMetrics(project);
                  const stage = constructionStage(project);
                  const selectedHere = selectedProject
                    && String(selectedProject.id) === String(project.id);
                  const aggregateCount = Number(project.aggregateCount ?? project.aggregate_count ?? 1);
                  const aggregate = project.privacy === "aggregated_private";
                  const stageCopy = stage === "site" ? humanize(project.status) : humanize(stage);
                  return <button
                    type="button"
                    key={`construction-${project.id}`}
                    className={[
                      "civic-city__construction",
                      `is-${stage}`,
                      project.status === "cancelled" ? "is-cancelled" : "",
                      aggregate ? "is-aggregate" : "",
                      selectedHere ? "is-selected" : "",
                    ].filter(Boolean).join(" ")}
                    style={{ left: `${project.x}%`, top: `${project.y}%` }}
                    title={`${project.name} · ${stageCopy} · ${metrics.work}/${metrics.requiredWork} work units`}
                    onClick={() => changeProjectSelection(project.id)}
                    aria-pressed={selectedHere}
                    aria-label={`Select ${project.name}, ${stageCopy}, ${metrics.work} of ${metrics.requiredWork} work units${aggregate ? `, ${aggregateCount} private homes aggregated` : ""}`}
                  >
                    <i aria-hidden="true" />
                    <span>
                      {aggregate && aggregateCount > 1 ? `${aggregateCount} homes · ` : ""}
                      {stageCopy} · {metrics.work}/{metrics.requiredWork} work
                    </span>
                  </button>;
                })}
            />
          </CityAtlasViewport>
        {error && <div className="civic-city__empty" role="alert">
          <strong>City evidence is temporarily unavailable.</strong>
          <span>{error}</span>
        </div>}
        {!loading && !error && !visibleAgents.length && !model.places.length && !model.constructionProjects.length && <div className="civic-city__empty">
          <strong>No city marks match this view.</strong>
          <span>Clear the search or show all activity layers.</span>
          <button type="button" onClick={resetView}>Reset city view</button>
        </div>}
        {loading && !error && <div className="civic-city__empty" aria-live="polite">
          <strong>Surveying the current run…</strong>
          <span>Agent and event marks will appear from canonical APIs.</span>
        </div>}

        <div className="civic-city__legend" role="group" aria-label="City map legend">
          <span><i className="is-thinking" />Thinking</span>
          <span><i className="is-queued" />Queued</span>
          <span><i className="is-settled" />Completed</span>
          <span><i className="is-pending" />Pending</span>
          <span><i className="is-recorded" />Recorded</span>
          <span><i className="is-rejected" />Rejected</span>
          <span><i className="is-cluster" />Peripheral cluster</span>
          <span><i className="is-construction" />Construction stage</span>
          <span><i />Assigned or resident</span>
          <span><b />Firm footprint</span>
        </div>
        <div className="civic-city__coordinates" aria-hidden="true">
          <span>GRID A-01</span><span>FIELD E-23</span><span>AE / {String(tick).padStart(4, "0")}</span>
        </div>
          {(societySelected || selected || selectedPlace || selectedProject || selectedFirm) && <button
            type="button"
            className="civic-city__mobile-peek"
            onClick={openMobileLens}
          >
            <span>
              <b>{selectedHousehold?.name || selectedInstitution?.name || (societySelected ? "Selected identity unavailable" : null) || selectedFirm?.name || selectedProject?.name || selectedPlace?.name || selected?.name}</b>
              <small>{societySelected ? `Recorded evidence · tick ${model.selectedTick}` : selectedProject
                ? `${humanize(constructionStage(selectedProject))} · ${selectedProjectMetrics.work}/${selectedProjectMetrics.requiredWork} work`
                : selectedFirm ? humanize(selectedFirm.sector) : selectedPlace ? humanize(selectedPlace.kind) : humanize(selected?.activityState)}</small>
            </span>
            <strong>Open evidence ↓</strong>
          </button>}
        </div>
      </div>

      <aside
        ref={lensRef}
        tabIndex={-1}
        className="civic-city__lens"
        aria-live="polite"
        aria-label="Selected city evidence"
      >
        {cityView !== "list" && <div className="city-map-tools">
          <div className="city-follow">
            <button type="button" aria-pressed={Boolean(followId)}
              disabled={!followId && (!selected || loading || Boolean(error) || selected.alive === false || selected.alive === 0)}
              onClick={toggleFollow}>{followId ? "Stop following" : "Follow person"}</button>
            <p role="status" aria-label="City follow status">{cityView === "recorded"
              ? (followId ? `Follow enabled for person #${followId}.` : "Select a person to follow their recorded day.")
              : follow.message || "Select a person to follow across committed ticks. Drag the Atlas background to pan."}</p>
          </div>
          {cityView !== "recorded" && cityView !== "3d" && <CityCameraControls
            getCamera={() => cameraPositionRef.current} onCameraChange={changeCamera}
            canFocus={Boolean(cameraSelection)} disabled={loading || Boolean(error)}
            onFocus={() => cameraSelection && changeCamera({ ...displayCamera, x: cameraSelection.x, y: cameraSelection.y })}
          />}
        </div>}
        {compactCity && <CitySelectionBreadcrumb state={observerState} household={personHousehold}
          workplace={selectedFirm?.place_id == null ? null : model.places.find(place => String(place.id) === String(selectedFirm.place_id))}
          onSelect={onObserverStateChange} />}
        <header>
          <div><p>Evidence lens</p><span>Observed + derived fields</span></div>
          <div className="civic-city__lens-nav">
            <button type="button" onClick={() => moveSelection(-1)} disabled={visibleAgents.length < 2} aria-label="Previous visible agent">←</button>
            <button type="button" onClick={() => moveSelection(1)} disabled={visibleAgents.length < 2} aria-label="Next visible agent">→</button>
          </div>
        </header>
        {!society.households.available && <p className="city-society-availability">Household lens: {society.households.reason}</p>}
        {society.households.available && !society.households.items.length && <p className="city-society-availability">No core household members are exposed at this tick.</p>}
        {societySelected ? <CitySocietyEvidence household={selectedHousehold} institution={selectedInstitution}
          requested={selectedHouseholdId != null ? `Household #${selectedHouseholdId}` : selectedInstitutionId}
          tick={model.selectedTick} onPerson={inspectHouseholdPerson}
          personHref={runId ? id => cityPersonHref(runId, id, commonSuffix) : null}
          reason={selectedHouseholdId != null ? society.households.reason : society.institutions.reason}
        /> : selectedFirm ? <CivicCityFirmEvidence
          selectedFirm={selectedFirm}
          selectedTick={model.selectedTick}
          places={model.places}
          pricesHref={pricesHref}
          firmHref={firmHref}
          onSelectPlace={changePlaceSelection}
        /> : selectedProject ? <>
          <div className="civic-city__identity">
            <span className="civic-city__avatar civic-city__avatar--construction" aria-hidden="true">▧</span>
            <div>
              <p>Construction {selectedProject.privacy === "aggregated_private" ? "aggregate" : `#${selectedProject.id}`}</p>
              <h3>{selectedProject.name}</h3>
              <span>{humanize(selectedProject.target_place_type)}</span>
            </div>
          </div>
          <div className={`civic-city__activity civic-city__activity--construction is-${constructionStage(selectedProject)}`}>
            <span>{selectedProject.privacy === "aggregated_private" ? "Privacy-safe district aggregate" : "Committed construction record"}</span>
            <strong>{humanize(selectedProject.status)} · {humanize(constructionStage(selectedProject))}</strong>
            <small>{selectedProjectMetrics.work}/{selectedProjectMetrics.requiredWork} stored work units · updated tick {selectedProject.updated_tick}</small>
          </div>
          <dl className="civic-city__facts">
            <div><dt>Target</dt><dd>{humanize(selectedProject.target_place_type)}</dd></div>
            <div><dt>Region</dt><dd>{selectedProject.region?.name || (selectedProject.region?.id == null ? "Not exposed" : `Region #${selectedProject.region.id}`)}</dd></div>
            <div><dt>Lifecycle status</dt><dd>{humanize(selectedProject.status)}</dd></div>
            <div><dt>Physical stage</dt><dd>{humanize(constructionStage(selectedProject))}</dd></div>
            <div><dt>Funding</dt><dd>{selectedProjectMetrics.funding}/{selectedProjectMetrics.requiredFunding} cents</dd></div>
            <div><dt>Work</dt><dd>{selectedProjectMetrics.work}/{selectedProjectMetrics.requiredWork} units</dd></div>
            {selectedProject.material_contract && <>
              <div className="civic-city__wide-fact"><dt>Materials consumed</dt><dd>{selectedProject.material_contract.consumed_units}/{selectedProject.material_contract.required_units} {selectedProject.material_contract.product_key} units</dd></div>
              <div className="civic-city__wide-fact"><dt>Supplier paid</dt><dd>{selectedProject.material_contract.supplier_paid_cents} {selectedProject.material_contract.currency_code} cents</dd></div>
              {selectedProject.material_contract.daily_rent_cents != null && <div className="civic-city__wide-fact"><dt>Quoted daily rent</dt><dd>{selectedProject.material_contract.daily_rent_cents} {selectedProject.material_contract.currency_code} cents per household-day</dd></div>}
            </>}
            <div><dt>Milestones</dt><dd>{Number(selectedProject.milestone_count || 0)}</dd></div>
            <div><dt>Privacy</dt><dd>{selectedProject.privacy === "aggregated_private" ? "Owners and exact sites withheld" : "Public or policy-authorized site"}</dd></div>
            {selectedProject.ownership && <>
              <div className="civic-city__ownership-fact"><dt>Owners</dt><dd>{selectedProject.ownership.owners.map(owner =>
                `${owner.name} (${owner.numerator}/${owner.denominator})`).join(", ")}</dd></div>
              <div className="civic-city__ownership-fact"><dt>Manages project</dt><dd>{selectedProject.ownership.operator
                ? `${selectedProject.ownership.operator.name} · ${humanize(selectedProject.ownership.operator.capacity)}` : "Unassigned"}</dd></div>
              <div className="civic-city__ownership-fact"><dt>Original owner</dt><dd>{selectedProject.ownership.original_owner.name}</dd></div>
            </>}
          </dl>
          <section className="civic-city__record">
            <header><span>Stored milestones</span><b>{Number(selectedProject.milestone_count || 0)}</b></header>
            {selectedProject.milestones?.length ? <dl>
              {selectedProject.milestones.map((milestone, index) => <div key={`${milestone.stage}-${milestone.tick}-${index}`}>
                <dt>{humanize(milestone.stage)}</dt><dd>Tick {milestone.tick}</dd>
              </div>)}
            </dl> : <p>{selectedProject.privacy === "aggregated_private"
              ? "Individual project milestones are withheld inside this district aggregate."
              : "No later milestone was committed by this tick."}</p>}
          </section>
          <section className="civic-city__receipt">
            <header><span>Construction evidence</span><b>observer only</b></header>
            <p>Stage geometry is derived from stored work units. This view cannot assign work, fund a project, or mutate the simulation.</p>
          </section>
          <div className="civic-city__lens-actions">
            {projectHref && <Link className="is-primary" to={projectHref}>Open in Live City <span>→</span></Link>}
            {completedPlaceHref && <Link to={completedPlaceHref}>Open completed place <span>↗</span></Link>}
            {selectedProject.ownership?.owners.filter(owner => owner.agent_id != null).map(owner =>
              <button type="button" key={owner.agent_id} onClick={() => changeSelection(owner.agent_id)}>
                Inspect {owner.name}
              </button>)}
            {selectedProject.ownership?.operator && !selectedProject.ownership.owners.some(owner =>
              owner.agent_id === selectedProject.ownership.operator.agent_id) && <button type="button"
              onClick={() => changeSelection(selectedProject.ownership.operator.agent_id)}>
                Inspect {selectedProject.ownership.operator.name}, guardian
              </button>}
          </div>
        </> : selectedPlace ? <CivicCityPlaceEvidence
          selectedPlace={selectedPlace}
          tick={tick}
          historical={historical}
          associatedFirm={associatedFirm}
          associatedInstitution={associatedInstitution}
          placeHref={placeHref}
          onSelectFirm={changeFirmSelection}
          onSelectInstitution={id => changeSocietySelection("institution", id)}
        /> : selected ? <CivicCityAgentEvidence
          selected={selected}
          employer={employer}
          eventFacts={eventFacts}
          semanticReceipt={semanticReceipt}
          peopleHref={peopleHref}
          personHousehold={personHousehold}
          onSelectFirm={changeFirmSelection}
          onSelectHousehold={id => changeSocietySelection("household", id)}
        /> : <div className="civic-city__lens-empty">
          <span aria-hidden="true">⌖</span>
          <h3>Select a city mark</h3>
          <p>The lens will show the agent, placement source, and latest committed event without changing simulation state.</p>
        </div>}
        <CivicCityLensFooter
          coordinateMode={model.coordinateMode}
          lineage={lineage}
          historical={historical}
          tick={tick}
          hasRuntimeActivity={Boolean(selected?.runtimeActivity)}
        />
      </aside>
    </div>

    {compactCity && !props.hideObservations && <CityObservationBar frame={frame} runId={runId} state={observerState}
      event={selected?.event || null} disabled={loading || Boolean(error)} onRestore={onObserverStateChange} />}

    {!props.hideActivityDock && <CivicCityActivityDock
      historical={historical}
      tick={tick}
      liveAgents={liveAgents}
      changedAgents={changedAgents}
      onSelectAgent={changeSelection}
    />}

    <details className="civic-city__instrument-details" open={!compactCity}>
    <summary>City instrumentation</summary>
    <dl className="civic-city__instruments" aria-label="City instrumentation">
      <div><dt>Active marks</dt><dd><span className="civic-city__instrument-value">{model.counts.active}</span><small>live or changed at selected tick</small></dd></div>
      <div><dt>Operating firms</dt><dd><span className="civic-city__instrument-value">{model.counts.firms}</span><small>canonical firm endpoint</small></dd></div>
      <div><dt>Real places</dt><dd><span className="civic-city__instrument-value">{model.counts.places}</span><small>stable city coordinates</small></dd></div>
      <div><dt>Construction</dt><dd><span className="civic-city__instrument-value">{model.counts.construction}</span><small>exact stages from stored work</small></dd></div>
      <div><dt>Permit queue</dt><dd><span className="civic-city__instrument-value">{model.civic?.enabled ? model.counts.queue : "—"}</span><small>{model.civic?.queue ? `oldest ${model.civic.queue.oldest_age_ticks} ticks` : "civic service disabled"}</small></dd></div>
      <div><dt>Office load</dt><dd><span className="civic-city__instrument-value">{busiestOffice ? `${busiestOffice.occupancy}/${busiestOffice.capacity}` : "—"}</span><small>{busiestOffice ? `${busiestOffice.name} · q${busiestOffice.queue_depth}` : "no licensing office"}</small></dd></div>
      <div><dt>AI inference</dt><dd><span className="civic-city__instrument-value">{providerActive == null ? "—" : `${providerActive}/${providerCapacity}`}</span><small>{runtime?.global?.queue_depth == null ? "runtime telemetry unavailable" : `${runtime.global.queue_depth} requests queued`}</small></dd></div>
      <div><dt>World time</dt><dd><span className="civic-city__instrument-value">{historical ? `t${tick}` : runIsActive ? "Live" : "Current"}</span><small>{tick === "live" ? humanize(phase, "between phases") : `tick ${tick} · ${humanize(phase, "between phases")}`}</small></dd></div>
      <div><dt>Layout proof</dt><dd><span className="civic-city__instrument-value">{humanize(model.coordinateMode)}</span><small>{model.counts.assigned} role assignments</small></dd></div>
    </dl>
    </details>
  </section>;
}
