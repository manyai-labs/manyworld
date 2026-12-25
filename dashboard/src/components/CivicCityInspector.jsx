import { Link } from "react-router";
import { humanize } from "../lib/civicCity.js";
import { initials } from "./civicCityHelpers.js";

export function CivicCityFirmEvidence({
  selectedFirm,
  selectedTick,
  places,
  pricesHref,
  firmHref,
  onSelectPlace,
}) {
  return <>
    <div className="civic-city__identity">
      <span className="civic-city__avatar civic-city__avatar--work" aria-hidden="true">{initials(selectedFirm.name)}</span>
      <div><p>Business #{selectedFirm.id}</p><h3>{selectedFirm.name}</h3><span>{humanize(selectedFirm.sector)}</span></div>
    </div>
    <div className="civic-city__activity civic-city__activity--place">
      <span>Committed business record</span><strong>{humanize(selectedFirm.status)}</strong>
      <small>Observed at tick {selectedTick}</small>
    </div>
    <dl className="civic-city__facts">
      <div><dt>Sector</dt><dd>{humanize(selectedFirm.sector)}</dd></div>
      <div><dt>Status</dt><dd>{humanize(selectedFirm.status)}</dd></div>
      <div><dt>Region</dt><dd>{selectedFirm.region_id == null ? "Not exposed" : `Region #${selectedFirm.region_id}`}</dd></div>
      <div><dt>Workplace</dt><dd>{selectedFirm.place_name || (selectedFirm.place_id == null ? "Not exposed" : `Place #${selectedFirm.place_id}`)}</dd></div>
      <div><dt>Employees</dt><dd>{selectedFirm.employees ?? "Not exposed by this map"}</dd></div>
      <div><dt>Placement</dt><dd>{selectedFirm.coordinateSource === "derived" ? "Derived district layout"
        : selectedFirm.place_id != null ? "Recorded workplace" : selectedFirm.region_id != null ? "Regional anchor" : "Projected map point"}</dd></div>
    </dl>
    <section className="civic-city__record">
      <header><span>Price discovery</span><b>goods + equity</b></header>
      <p>Inspect posted offers, actual sale prices, trading volume and execution age for this business at the same observation. Unlisted shares and periods without trades remain explicit.</p>
    </section>
    <div className="civic-city__lens-actions">
      {pricesHref && <Link className="is-primary" to={pricesHref}>Inspect goods and equity prices <span>→</span></Link>}
      {firmHref && <Link to={firmHref}>Open business dossier <span>↗</span></Link>}
      {selectedFirm.place_id != null && places.some(place => String(place.id) === String(selectedFirm.place_id)) && (
        <button type="button" onClick={() => onSelectPlace(selectedFirm.place_id)}>Inspect workplace</button>
      )}
    </div>
  </>;
}

export function CivicCityPlaceEvidence({
  selectedPlace,
  tick,
  historical,
  associatedFirm,
  associatedInstitution,
  placeHref,
  onSelectFirm,
  onSelectInstitution,
}) {
  return <>
    <div className="civic-city__identity">
      <span className="civic-city__avatar civic-city__avatar--place" aria-hidden="true">⌂</span>
      <div>
        <p>Place #{selectedPlace.id}</p>
        <h3>{selectedPlace.name}</h3>
        <span>{humanize(selectedPlace.kind)}</span>
      </div>
    </div>
    <div className="civic-city__activity civic-city__activity--place">
      <span>Committed public place</span>
      <strong>{selectedPlace.businessOccupancy} present · queue {selectedPlace.queueDepth}</strong>
      <small>
        {historical ? `Reconstructed at tick ${tick}` : `Observed at ${tick === "live" ? "the current tick" : `tick ${tick}`}`}
      </small>
    </div>
    <dl className="civic-city__facts">
      <div><dt>Kind</dt><dd>{humanize(selectedPlace.kind)}</dd></div>
      <div><dt>Owner</dt><dd>{associatedFirm?.name || (
        selectedPlace.owner_type && selectedPlace.owner_id != null
          ? `${humanize(selectedPlace.owner_type)} #${selectedPlace.owner_id}`
          : "Not exposed"
      )}</dd></div>
      <div><dt>Region</dt><dd>{selectedPlace.region_id == null ? "Not exposed" : `Region #${selectedPlace.region_id}`}</dd></div>
      <div><dt>Capacity</dt><dd>{selectedPlace.capacity || "Unbounded"}</dd></div>
      <div><dt>Business occupancy</dt><dd>{selectedPlace.businessOccupancy}</dd></div>
      <div><dt>Queue depth</dt><dd>{selectedPlace.queueDepth}</dd></div>
      <div><dt>Queue history</dt><dd>{humanize(selectedPlace.case_status_resolution, "Not applicable")}</dd></div>
    </dl>
    {selectedPlace.education && <section className="civic-city__record civic-city__record--education" aria-label="School evidence">
      <header><span>Funded school</span><b>{humanize(selectedPlace.education.status)} · tick {selectedPlace.education.as_of_tick}</b></header>
      <dl>
        <div><dt>Curriculum</dt><dd>{selectedPlace.education.curriculum_key} v{selectedPlace.education.version}</dd></div>
        <div><dt>Reserved seats</dt><dd>{selectedPlace.education.active_enrollments} / {selectedPlace.education.seats}</dd></div>
        <div><dt>Applications</dt><dd>{selectedPlace.education.accepted_count} accepted · {selectedPlace.education.refused_count} refused</dd></div>
        <div><dt>Teacher work today</dt><dd>{selectedPlace.education.teaching_minutes_today} min · {selectedPlace.education.supported_seats_today ?? "not scheduled"} supported seats</dd></div>
        <div><dt>Attendance to date</dt><dd>{selectedPlace.education.attendance_count} delivered · {selectedPlace.education.missed_count} missed</dd></div>
        <div><dt>Learning to date</dt><dd>{selectedPlace.education.learner_minutes} min · {selectedPlace.education.xp_awarded} XP · {selectedPlace.education.credentials_awarded} credentials</dd></div>
        <div><dt>Tuition per session</dt><dd>{selectedPlace.education.fee_per_session_cents} {selectedPlace.education.currency_code} cents</dd></div>
        <div><dt>Funding to date (cents)</dt><dd>{selectedPlace.education.prepaid_cents} prepaid · {selectedPlace.education.earned_cents} earned · {selectedPlace.education.refunded_cents} refunded · {selectedPlace.education.escrow_cents} in escrow</dd></div>
      </dl>
      <p>Aggregate journal evidence. No pupil or payer identities are exposed. Credentials do not guarantee jobs.</p>
    </section>}
    {selectedPlace.production_network && <section className="civic-city__record civic-city__record--production" aria-label="Production evidence">
      <header><span>Physical production</span><b>tick {selectedPlace.production_network.as_of_tick}</b></header>
      <dl>
        <div><dt>Output product</dt><dd>{selectedPlace.production_network.product_key}</dd></div>
        <div><dt>Finished stock</dt><dd>{selectedPlace.production_network.finished_stock_units} units</dd></div>
        {selectedPlace.production_network.resource_remaining_units != null && <div><dt>Finite resource reserve</dt><dd>{selectedPlace.production_network.resource_remaining_units} units remaining</dd></div>}
        {Object.entries(selectedPlace.production_network.recipe).map(([key, units]) =>
          <div key={key}><dt>{key} input stock</dt><dd>{selectedPlace.production_network.material_stock[key]} units · {units} per output</dd></div>)}
        {selectedPlace.production_network.capital && <div><dt>Installed capital</dt><dd>{selectedPlace.production_network.capital.usable_machines} usable / {selectedPlace.production_network.capital.installed_units} installed · {selectedPlace.production_network.capital.remaining_lifetime_units} lifetime output units left · {selectedPlace.production_network.capital.uninstalled_units} uninstalled</dd></div>}
        {selectedPlace.production_network.batch ? <>
          <div><dt>Production today</dt><dd>{selectedPlace.production_network.batch.produced_units} produced / {selectedPlace.production_network.batch.desired_units} labor-supported units</dd></div>
          <div><dt>Input and capital-use cost today</dt><dd>{selectedPlace.production_network.batch.material_cost_cents} + {selectedPlace.production_network.batch.capital_use_cost_cents} {selectedPlace.production_network.currency_code} cents</dd></div>
          <div><dt>Physical limits today</dt><dd>{[
            ["materials", selectedPlace.production_network.batch.material_capacity],
            ["reserve", selectedPlace.production_network.batch.resource_capacity],
            ["capital", selectedPlace.production_network.batch.capital_capacity],
          ].filter(([, value]) => value != null).map(([name, value]) => name + ": " + value).join(" · ")}</dd></div>
        </> : <div><dt>Production today</dt><dd>No recorded production batch</dd></div>}
        <div><dt>Sales to date</dt><dd>{selectedPlace.production_network.supplier_sales_to_date} supplier · {selectedPlace.production_network.retail_sales_to_date} retail units</dd></div>
        {selectedPlace.production_network.suppliers.map(supplier => <div key={supplier.supplier_firm_id + ":" + supplier.product_key + ":" + supplier.currency_code}>
          <dt>Supplier firm #{supplier.supplier_firm_id} · {supplier.product_key}</dt><dd>{supplier.delivered_units} delivered · {supplier.paid_cents} {supplier.currency_code} cents paid</dd>
        </div>)}
      </dl>
      <p>Recorded physical inputs, output and payments. Capital-use cost allocates paid equipment; it is not another cash charge.</p>
    </section>}
    <section className="civic-city__record">
      <header><span>Presence evidence</span><b>tick {tick}</b></header>
      {selectedPlace.occupants?.length ? <dl>
        {selectedPlace.occupants.slice(0, 8).map(occupant => <div key={occupant.agent_id}>
          <dt>Agent #{occupant.agent_id}</dt>
          <dd>{occupant.name || humanize(occupant.role)}</dd>
        </div>)}
      </dl> : selectedPlace.privacyOccupancy > 0
        ? <p>{selectedPlace.privacyOccupancy} occupants are exposed only as a privacy aggregate.</p>
        : <p>No public occupant identities are projected at this tick.</p>}
    </section>
    <section className="civic-city__receipt">
      <header><span>Visual encoding</span><b>derived</b></header>
      <p>In 2.5D, building height derives from exposed capacity, occupancy, and queue magnitude. Shape and height are not canonical world geometry.</p>
    </section>
    <div className="civic-city__lens-actions">
      {placeHref && <Link className="is-primary" to={placeHref}>Open in Live City <span>→</span></Link>}
      {associatedFirm && <button type="button" onClick={() => onSelectFirm(associatedFirm.id)}>Inspect owning business</button>}
      {associatedInstitution && <button type="button" onClick={() => onSelectInstitution(associatedInstitution.id)}>Inspect public bank status</button>}
      <span className="civic-city__no-trace">Associations are labelled separately from direct event records.</span>
    </div>
  </>;
}

export function CivicCityAgentEvidence({
  selected,
  employer,
  eventFacts,
  semanticReceipt,
  peopleHref,
  personHousehold,
  onSelectFirm,
  onSelectHousehold,
}) {
  return <>
    <div className="civic-city__identity">
      <span className={`civic-city__avatar civic-city__avatar--${selected.layer}`}>{initials(selected.name)}</span>
      <div><p>Agent #{selected.id}</p><h3>{selected.name}</h3><span>{humanize(selected.role || selected.occupation || selected.kind)}</span></div>
    </div>
    <div className={`civic-city__activity civic-city__activity--${
      selected.runtimeActivity
        ? selected.activityState
        : selected.transitionEvent
          ? selected.activityState
          : selected.event ? "event" : "assigned"
    }`}>
      <span>{selected.runtimeActivity
        ? "Live runtime telemetry"
        : selected.transitionEvent
          ? "Committed this tick"
          : selected.event ? "Latest committed record" : "Current placement"}</span>
      <strong>{selected.runtimeActivity || selected.transitionEvent
        ? humanize(selected.activityState)
        : selected.event ? humanize(selected.event.kind) : humanize(selected.activityState)}</strong>
      <small>{selected.runtimeActivity
        ? `Tick ${selected.runtimeActivity.tick} · ${selected.runtimeActivity.active_calls} active call${selected.runtimeActivity.active_calls === 1 ? "" : "s"} · ${selected.runtimeActivity.oldest_elapsed_ms}ms observed`
        : selected.event
          ? `Tick ${selected.event.tick} · ${humanize(selected.event.phase)}`
          : `${selected.district} · no recent actor-linked event`}</small>
    </div>
    <dl className="civic-city__facts">
      <div><dt>District</dt><dd>{selected.district}</dd></div>
      <div><dt>Occupation</dt><dd>{humanize(selected.occupation || selected.role)}</dd></div>
      <div><dt>Employer</dt><dd>{employer?.name || (selected.employer_id != null ? `Firm #${selected.employer_id}` : "No employer linked")}</dd></div>
      <div><dt>Effective place</dt><dd>{selected.place_name || selected.district}</dd></div>
      <div><dt>Health</dt><dd>{humanize(selected.health)}</dd></div>
      <div><dt>Compute tier</dt><dd>{humanize(selected.model_tier, "Not exposed")}</dd></div>
      <div><dt>Placement</dt><dd>{humanize(selected.coordinateSource)}</dd></div>
    </dl>
    {selected.event && <section className="civic-city__record">
      <header><span>Event record</span><b>#{selected.event.id}</b></header>
      {selected.event.title ? <><p>{selected.event.title}</p>{selected.event.detail && <p>{selected.event.detail}</p>}</> : eventFacts.length
        ? <dl>{eventFacts.map(([key, value]) => <div key={key}><dt>{humanize(key)}</dt><dd>{String(value)}</dd></div>)}</dl>
        : <p>The committed event exposes no scalar payload fields.</p>}
    </section>}
    {semanticReceipt && <section className="civic-city__receipt">
      <header><span>Semantic receipt</span><b>{semanticReceipt.eventId ? `#${semanticReceipt.eventId}` : "committed"}</b></header>
      <p>
        <strong>{humanize(semanticReceipt.actor?.type)} #{semanticReceipt.actor?.id}</strong>
        <i>→</i>
        <strong>{humanize(semanticReceipt.verb)}</strong>
        <i>→</i>
        <strong>{humanize(semanticReceipt.object?.type)} #{semanticReceipt.object?.id}</strong>
        <i>→</i>
        <strong>{humanize(semanticReceipt.outcome)}</strong>
      </p>
    </section>}
    <div className="civic-city__lens-actions">
      {peopleHref && <Link to={peopleHref}>Open citizen dossier <span>↗</span></Link>}
      {employer && <button type="button" onClick={() => onSelectFirm(employer.id)}>Inspect employer</button>}
      {personHousehold && <button type="button" onClick={() => onSelectHousehold(personHousehold.id)}>Inspect household</button>}
    </div>
  </>;
}
