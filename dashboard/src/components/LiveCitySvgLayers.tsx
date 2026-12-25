import type { MutableRefObject } from "react";
import { DENSE_COHORT } from "../lib/liveCity.js";
import { count } from "../ui";
import {
  CHROME_INSET,
  type AnonMark,
  type CityPlace,
  type CorridorLine,
  type CrowdMark,
  type GraticuleLines,
  type Projection,
  type Talk,
  type TerritoryMark,
} from "./liveCityTypes";

export function LiveCityTerrainAndTalk({
  projection,
  size,
  graticule,
  territories,
  places,
  corridors,
  detailFrame,
  focusDay,
  nearIndex,
  talk,
  drawnTalk,
}: {
  projection: Projection | null;
  size: { width: number; height: number };
  graticule: GraticuleLines;
  territories: TerritoryMark[];
  places: CityPlace[];
  corridors: CorridorLine[];
  detailFrame: { x: number; y: number; width: number; height: number } | null;
  focusDay: { path: string; points: Array<{ x: number; y: number }> } | null;
  nearIndex: number;
  talk: Talk[];
  drawnTalk: { kept: Array<Talk & { left: number; top: number }>; dropped: number };
}) {
  if (!projection) return null;
  return (
    <>
      <svg
        className="live-city__terrain"
        width={size.width}
        height={size.height}
        aria-hidden="true"
      >
        <g className="live-city__graticule">
          {graticule.vertical.map(line => (
            <line
              key={`gx-${line.value}`}
              x1={line.x} y1={CHROME_INSET.top - 24}
              x2={line.x} y2={size.height - CHROME_INSET.bottom + 24}
            />
          ))}
          {graticule.horizontal.map(line => (
            <line
              key={`gy-${line.value}`}
              x1={CHROME_INSET.left - 24} y1={line.y}
              x2={size.width - CHROME_INSET.right + 24} y2={line.y}
            />
          ))}
        </g>
        {territories.map(territory => (
          <path
            key={`land-${territory.region.id}`}
            className="live-city__land"
            d={territory.path}
          />
        ))}
        {places.map(place => {
          const point = projection.project(place.x, place.y);
          return (
            <circle
              key={`place-${place.id}`}
              className={`live-city__place live-city__place--${place.kind}`}
              cx={point.x} cy={point.y}
              r={place.kind === "firm_workplace" ? 2.1 : place.kind === "residential_district" ? 3.4 : 4.6}
            />
          );
        })}
        <g className="live-city__corridors">
          {corridors.map(line => (
            <line
              key={`corridor-${line.id}`}
              x1={line.x1.toFixed(1)} y1={line.y1.toFixed(1)}
              x2={line.x2.toFixed(1)} y2={line.y2.toFixed(1)}
            />
          ))}
          {corridors.map(line => (
            <circle
              key={`arrival-${line.id}`}
              className="live-city__arrival"
              cx={line.x2.toFixed(1)} cy={line.y2.toFixed(1)} r={4}
            />
          ))}
        </g>
        {detailFrame && (
          <rect
            className="live-city__detail-frame"
            x={detailFrame.x} y={detailFrame.y}
            width={detailFrame.width} height={detailFrame.height}
            rx="3"
          />
        )}
        {focusDay && <path className="live-city__focus-day" d={focusDay.path} />}
        {focusDay?.points.map((point, index) => (
          <circle
            key={`focus-anchor-${index}`}
            className="live-city__focus-anchor"
            cx={point.x} cy={point.y} r={4.5}
          />
        ))}
      </svg>

      {nearIndex === 2 && talk.length > 0 && (
        <div className="live-city__talk-marks" aria-hidden="true">
          {talk.map(item => {
            const point = projection.project(item.x, item.y);
            return (
              <i
                key={item.id}
                className="live-city__talk-mark"
                style={{ transform: `translate3d(${point.x.toFixed(1)}px, ${point.y.toFixed(1)}px, 0)` }}
              />
            );
          })}
        </div>
      )}

      {nearIndex === 2 && drawnTalk.kept.length > 0 && (
        <div className="live-city__talk">
          {drawnTalk.kept.map(item => (
            <article
              key={item.id}
              className="live-city__bubble"
              style={{ transform: `translate3d(${item.left.toFixed(1)}px, ${item.top.toFixed(1)}px, 0)` }}
            >
              <p className="live-city__bubble-who">{item.people.join(" · ")}</p>
              {item.lines[0]
                ? <p className="live-city__bubble-line">&ldquo;{item.lines[0].text}&rdquo;</p>
                : <p className="live-city__bubble-line">{item.topic}</p>}
            </article>
          ))}
        </div>
      )}
    </>
  );
}

export function LiveCityOverlayMarks({
  projection,
  crowdMarks,
  anonMarks,
  territories,
  crowdRefs,
  anonRefs,
}: {
  projection: Projection | null;
  crowdMarks: CrowdMark[];
  anonMarks: AnonMark[];
  territories: TerritoryMark[];
  crowdRefs: MutableRefObject<Map<string, HTMLElement>>;
  anonRefs: MutableRefObject<Map<string, HTMLElement>>;
}) {
  if (!projection) return null;
  return (
    <>
      <div className="live-city__marks live-city__marks--crowds" aria-hidden="true">
        {crowdMarks.map(mark => (
          <div
            key={`crowd-${mark.key}`}
            className={`live-city__crowd${mark.count >= DENSE_COHORT ? " is-major" : ""}`}
            style={{
              left: `${mark.x}px`,
              top: `${mark.y}px`,
              width: `${mark.radius * 2}px`,
              height: `${mark.radius * 2}px`,
            }}
            ref={node => {
              if (node) crowdRefs.current.set(`crowd:${mark.key}`, node);
              else crowdRefs.current.delete(`crowd:${mark.key}`);
            }}
          >
            <i />
            <b className="ae-num">{mark.count}</b>
          </div>
        ))}
      </div>

      <div className="live-city__marks live-city__marks--anon" aria-hidden="true">
        {anonMarks.map(mark => (
          <div
            key={`anon-${mark.key}`}
            className="live-city__anon"
            style={{ left: `${mark.x}px`, top: `${mark.y}px` }}
            ref={node => {
              if (node) anonRefs.current.set(`anon:${mark.key}`, node);
              else anonRefs.current.delete(`anon:${mark.key}`);
            }}
          >
            <i />
            <b className="ae-num">{mark.occupancy}</b>
          </div>
        ))}
      </div>

      <div className="live-city__marks live-city__marks--plates" aria-hidden="true">
        {territories.map(territory => (
          <div
            key={`label-${territory.region.id}`}
            className={`live-city__territory${territory.below ? " is-below" : ""}`}
            style={{ left: `${territory.label.x}px`, top: `${territory.label.y}px` }}
          >
            <strong>{territory.region.name}</strong>
            <span>
              {count(territory.region.population) ?? "—"} residents ·
              {" "}{count(territory.places)} places ·
              {" "}{territory.region.currency || "—"}
            </span>
          </div>
        ))}
      </div>
    </>
  );
}
