import type { MutableRefObject } from "react";
import { CROWD_MIN, DENSE_COHORT } from "../lib/liveCity.js";
import { EmptyState, count } from "../ui";
import {
  DETAIL_PANEL,
  type CityAgent,
  type CityModel,
  type ConversationRow,
  type Detail,
  type DetailCrowdMark,
  type DetailSlot,
  type Plan,
  type Talk,
} from "./liveCityTypes";

export function LiveCityDetailInset({
  detail,
  detailSlot,
  detailMembers,
  detailCrowdMarks,
  detailRefs,
  detailClass,
  detailWakeRefs,
  detailParked,
  crowdRefs,
  unresolved,
  mapError,
  model,
  mapTick,
  leg,
  nearCopy,
}: {
  detail: Detail | null;
  detailSlot: DetailSlot | null;
  detailMembers: CityAgent[];
  detailCrowdMarks: DetailCrowdMark[];
  detailRefs: MutableRefObject<Map<number, HTMLElement>>;
  detailClass: MutableRefObject<Map<number, string>>;
  detailWakeRefs: MutableRefObject<Map<number, HTMLElement>>;
  detailParked: MutableRefObject<Set<number>>;
  crowdRefs: MutableRefObject<Map<string, HTMLElement>>;
  unresolved: boolean;
  mapError: Error | null;
  model: CityModel;
  mapTick: number | null;
  leg: Plan["legs"][number] | undefined;
  nearCopy: { label: string; note: string };
}) {
  return (
    <>
      {detail && detailSlot && (
        <aside
          className="live-city__detail"
          style={{
            left: `${detailSlot.left}px`,
            top: `${detailSlot.top}px`,
            width: `${DETAIL_PANEL.width}px`,
            height: `${DETAIL_PANEL.height}px`,
          }}
        >
          <div className="live-city__detail-stage" aria-hidden="true">
            <svg width={DETAIL_PANEL.width} height={DETAIL_PANEL.height}>
              {detail.places.map(place => {
                const point = detail.camera.project(place.x, place.y);
                return (
                  <circle
                    key={`detail-place-${place.id}`}
                    className={`live-city__place live-city__place--${place.kind}`}
                    cx={point.x} cy={point.y}
                    r={place.kind === "firm_workplace" ? 3.2 : place.kind === "residential_district" ? 5 : 6.4}
                  />
                );
              })}
            </svg>
            <div className="live-city__chips live-city__chips--detail">
              {detailMembers.map(agent => (
                <div
                  key={`detail-${agent.id}`}
                  className="live-city__chip live-city__chip--detail"
                  ref={node => {
                    if (node) detailRefs.current.set(agent.id, node);
                    else {
                      detailRefs.current.delete(agent.id);
                      detailClass.current.delete(agent.id);
                      detailParked.current.delete(agent.id);
                    }
                  }}
                >
                  <i
                    className="live-city__wake"
                    ref={node => {
                      if (node) detailWakeRefs.current.set(agent.id, node);
                      else detailWakeRefs.current.delete(agent.id);
                    }}
                  />
                </div>
              ))}
            </div>
            <div className="live-city__marks live-city__marks--crowds">
              {detailCrowdMarks.map(mark => (
                <div
                  key={`detail-crowd-${mark.key}`}
                  className={`live-city__crowd${mark.count >= DENSE_COHORT ? " is-major" : ""}`}
                  style={{
                    left: `${mark.x}px`,
                    top: `${mark.y}px`,
                    width: `${mark.radius * 2}px`,
                    height: `${mark.radius * 2}px`,
                  }}
                  ref={node => {
                    if (node) crowdRefs.current.set(`detail:${mark.key}`, node);
                    else crowdRefs.current.delete(`detail:${mark.key}`);
                  }}
                >
                  <i />
                  <b className="ae-num">
                    {mark.count}
                    {mark.count >= DENSE_COHORT && mark.short ? <em>{mark.short}</em> : null}
                  </b>
                </div>
              ))}
            </div>
          </div>
          <p className="ae-cap live-city__detail-cap">
            Detail · {detail.zoom}× · the boxed ground, magnified
          </p>
          <p className="live-city__detail-note">
            The boxed ground holds {count(detail.places.length)} places and{" "}
            {count(detail.crowds.length)} crowds, the busiest in the tick among them —{" "}
            <b>{detail.anchor.name}</b>, {detail.anchor.peak} people. At whole-city zoom their discs
            overlap and read as one mass. Same placements, same offsets, one camera closer.
          </p>
        </aside>
      )}

      {unresolved && !mapError && (
        <div className="live-city__veil" role="status">
          <span className="ae-cap">Surveying the recorded day</span>
          <p>Loading the selected tick’s recorded placements.</p>
        </div>
      )}
      {mapError && (
        <div className="live-city__veil" role="alert">
          <EmptyState title="The city cannot be drawn">
            {mapError.message}. A city frame requires recorded placements.
          </EmptyState>
        </div>
      )}
      {!unresolved && !mapError && !model.agents.length && (
        <div className="live-city__veil" role="status">
          <EmptyState title="No recorded placements at this tick">
            This view needs civic places and recorded daily presence. Choose a civic city profile or a tick with recorded activity.
          </EmptyState>
        </div>
      )}

      <p className="live-city__sr" role="status">
        {model.counts.agents
          ? `${model.counts.agents} people with ${model.counts.recordedPlacements} recorded placements across `
            + `${model.counts.places} places in ${model.regions.length} regions at tick ${mapTick ?? "unknown"}. `
            + `Now showing the leg from the recorded ${leg?.fromSlot} placement to the recorded `
            + `${leg?.toSlot} placement, which moves ${leg?.movers ?? 0} people. `
            + `${model.counts.commuters} move between places during the day, `
            + `${model.counts.longHaul} of them across a regional border. `
            + `The field is nearest the ${nearCopy.label.toLowerCase()} placement. `
            + `Positions between recorded placements are interpolated.`
          : "No recorded placements have been received yet."}
      </p>
    </>
  );
}

export function LiveCityFooterNotes({
  statRefs,
  statText,
  conversations,
  conversationsLoading,
  conversationsError,
  legSeconds,
  leg,
  dayMoves,
  talk,
  nearIndex,
  model,
  detail,
  drawnTalk,
  mapTick,
  runId,
  reducedMotion,
}: {
  statRefs: MutableRefObject<Map<string, HTMLElement>>;
  statText: MutableRefObject<Map<string, string>>;
  conversations: { items: ConversationRow[]; has_more: boolean; content_truncated: boolean } | null;
  conversationsLoading: boolean;
  conversationsError: string;
  legSeconds: number;
  leg: Plan["legs"][number] | undefined;
  dayMoves: number;
  talk: Talk[];
  nearIndex: number;
  model: CityModel;
  detail: Detail | null;
  drawnTalk: { kept: Array<Talk & { left: number; top: number }>; dropped: number };
  mapTick: number | null;
  runId: string;
  reducedMotion: boolean;
}) {
  return (
    <>
      <dl className="live-city__readout">
        {([
          ["transit", "In transit"],
          ["placed", "At a place"],
          ["leg", "Leg run"],
          ["day", "Day run"],
          ["left", "Leg ends in"],
        ] as [string, string][]).map(([key, label]) => (
          <div key={key}>
            <dt>{label}</dt>
            <dd
              className="ae-num"
              ref={node => {
                if (node) statRefs.current.set(key, node);
                else { statRefs.current.delete(key); statText.current.delete(key); }
              }}
            >
              —
            </dd>
          </div>
        ))}
      </dl>
      {conversationsLoading && (
        <p className="recorded-day__notice" role="status">
          Loading recorded conversations for this day…
        </p>
      )}
      {conversationsError && (
        <p className="recorded-day__notice" role="status">
          Recorded conversations unavailable: {conversationsError}
        </p>
      )}
      {(conversations?.has_more || conversations?.content_truncated) && (
        <p className="recorded-day__notice">
          Conversation coverage is limited: only the newest 60 conversations and bounded transcript excerpts are available.
        </p>
      )}
      <details className="recorded-day__notes">
        <summary>How this day is drawn</summary>
        <p>
          At 1× playback, this leg takes {legSeconds} seconds: {count(leg?.movers ?? 0)} of
          the day's {count(dayMoves)} recorded changes of place. These durations describe
          the animation, not recorded travel times.
        </p>
        <div className="live-city__legend">
          <p className="ae-cap">Where each person is</p>
          <p>
            Click a person to keep their recorded day highlighted. Escape releases the highlight; the shared inspector retains its selection.
          </p>
          <ul>
            <li><i className="live-city__key live-city__key--routine_home" />At home</li>
            <li><i className="live-city__key live-city__key--routine_work" />At work</li>
            <li><i className="live-city__key live-city__key--public_commons" />In the commons</li>
            {talk.length > 0 && nearIndex === 2 && (
              <li>
                <i className="live-city__key live-city__key--talk" />
                {count(talk.length)} recorded conversation{talk.length === 1 ? "" : "s"} this evening,
                each at the address the world places both speakers at
              </li>
            )}
            <li>
              <i className="live-city__key live-city__key--haul" />
              {count(model.counts.longHaul)} whose day crosses a border — drawn a size up, and while
              they travel, the rest of their segment and the recorded place at the end of it
            </li>
            <li>
              <i className="live-city__key live-city__key--crowd" />
              A ring and a count wherever {CROWD_MIN} or more share one place — drawn over the people,
              never under them
            </li>
            {detail && (
              <li>
                <i className="live-city__key live-city__key--detail" />
                Where places sit closer than their crowds are wide, the boxed ground is magnified
                {" "}{detail.zoom}× in the inset. Nobody is moved to make room
              </li>
            )}
            {model.counts.withoutFullDay > 0 && (
              <li>
                <i className="live-city__key live-city__key--unrecorded" />
                {count(model.counts.withoutFullDay)} with no business placement recorded — held at their last
                recorded place, never moved
              </li>
            )}
            {model.counts.anonymised > 0 && (
              <li>
                <i className="live-city__key live-city__key--anon" />
                {count(model.counts.anonymised)} anonymised at licensing offices — a count in the slot it was
                recorded in, never people
              </li>
            )}
          </ul>
        </div>

        <footer className="live-city__disclosure">
          <p>
            <b>Movement between recorded points is interpolated.</b> The world records three placements per person
            per tick — morning, business, evening. Chips glide in a straight line between those points; the journey
            itself is not recorded. Someone whose consecutive placements name the same place does not move. A
            traveller in transit also carries the rest of that same straight line and a ring on the recorded place
            at the end of it — the destination is recorded, the route between is not.
          </p>
          {talk.length > 0 && (
            <p className="ae-cap live-city__talk-note">
              <b>What people say is recorded; when inside the evening it is not.</b>{" "}
              {count(talk.length)} conversation{talk.length === 1 ? "" : "s"} this tick, each drawn at the
              address the world places <em>both</em> speakers at. The words and the speakers are the
              world&rsquo;s own — a pair the map places apart, or anyone it does not carry, is not drawn
              at all rather than positioned by guess.{drawnTalk.dropped > 0 && (
                <>
                  {" "}Every one is marked where it happened; {count(drawnTalk.kept.length)} had room to be quoted
                  and {count(drawnTalk.dropped)} did not, because moving a quote off its address to make it
                  fit would misplace a recorded fact.
                </>
              )}
            </p>
          )}
          <p className="live-city__provenance">
            <span>
              <b>{count(model.counts.recordedPlacements) ?? "0"}</b> placements ·
              {" "}<b>{count(model.counts.agents) ?? "0"}</b> people ·
              {" "}<b>{count(model.counts.commuters) ?? "0"}</b> commuting ·
              {" "}<b>{count(model.counts.longHaul) ?? "0"}</b> across a border
            </span>
            <span>tick {mapTick ?? "—"} · <span className="mono">{runId}</span></span>
            {reducedMotion && <span>Reduced motion: chips step between placements without gliding.</span>}
          </p>
        </footer>
      </details>
    </>
  );
}
