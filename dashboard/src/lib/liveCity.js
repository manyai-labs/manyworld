/*
 * LIVE CITY — the recorded day, and nothing but the recorded day.
 *
 * Public barrel re-exporting geometry/constants, payload normalization, and
 * pacing/projection/layout helpers from their focused submodules.
 */

export {
  CROWD_MIN,
  DAY_MS,
  DAY_SLOTS,
  DECOLLISION_PITCH_PX,
  DENSE_COHORT,
  DETAIL_ZOOM,
  GLIDE_LINEARITY,
  GOLDEN_ANGLE,
  MAX_DECOLLISION_RADIUS_PX,
  cityBounds,
  conversationPlacements,
  convexHull,
  distanceToRecordedPath,
  hullPath,
  offsetKey,
  packBubbles,
  platePosition,
  segmentDistance,
} from "./liveCityGeometry.js";

export {
  crowdCensus,
  normalizeLiveCity,
} from "./liveCityCore.js";

export {
  chipScreenPoint,
  dayClock,
  decollisionLayout,
  detailWindow,
  easeTravel,
  fitProjection,
  legPlan,
  liveCounts,
  offsetFor,
  placeCohorts,
  recordedPointAt,
  slotWeights,
  zoomProjection,
} from "./liveCityLayout.js";
