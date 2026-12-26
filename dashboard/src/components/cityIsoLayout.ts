/**
 * Shared deterministic 2.5D isometric city layout, procedurally expanding
 * multi-ring boulevard road graph, residential density scaling, and purposeful
 * citizen locomotion engine for the Living Civilization Map.
 *
 * NOTE: Written in pure erasable TypeScript importing pure ES `.js` submodules
 * so Node v24 can import it directly from unit tests via native strip-types.
 */

import {
  BLOCK_STEP as _BLOCK_STEP,
  CANAL_DEPTH as _CANAL_DEPTH,
  CITY_GRID_MAX_X as _CITY_GRID_MAX_X,
  CITY_GRID_MAX_Y as _CITY_GRID_MAX_Y,
  CITY_GRID_MIN_X as _CITY_GRID_MIN_X,
  CITY_GRID_MIN_Y as _CITY_GRID_MIN_Y,
  CITY_LOT_SLOTS as _CITY_LOT_SLOTS,
  CONVERSATION_SPOTS as _CONVERSATION_SPOTS,
  DEFAULT_CITY_GRID as _DEFAULT_CITY_GRID,
  ISO_ORIGIN_X as _ISO_ORIGIN_X,
  ISO_ORIGIN_Y as _ISO_ORIGIN_Y,
  ISO_TILE_H as _ISO_TILE_H,
  ISO_TILE_W as _ISO_TILE_W,
  MAP_VIEW_H as _MAP_VIEW_H,
  MAP_VIEW_W as _MAP_VIEW_W,
  PARK_PLAZA_CENTER as _PARK_PLAZA_CENTER,
  ROAD_HALF_WIDTH as _ROAD_HALF_WIDTH,
  ROAD_X as _ROAD_X,
  ROAD_Y as _ROAD_Y,
  STREET_VEHICLES as _STREET_VEHICLES,
  buildCityGrid as _buildCityGrid,
  isoProject as _isoProject,
  isoRectPolygon as _isoRectPolygon,
} from "./cityIsoGrid.js";
import {
  assignBuildingsToLots as _assignBuildingsToLots,
  buildingHeightPx as _buildingHeightPx,
  entranceStandPoint as _entranceStandPoint,
  isResidentialBuilding as _isResidentialBuilding,
  residentialTier as _residentialTier,
  samplePolyline as _samplePolyline,
  shortBuildingLabel as _shortBuildingLabel,
  shortestStreetPath as _shortestStreetPath,
  stableUnit as _stableUnit,
} from "./cityIsoPlacement.js";
import {
  computeCitizenMotion as _computeCitizenMotion,
  computeVehiclePosition as _computeVehiclePosition,
} from "./cityIsoMotion.js";

export type IsoPoint = { x: number; y: number };
export type GridPoint = { gx: number; gy: number };

export type LotSlot = {
  id: string;
  gx: number;
  gy: number;
  w: number;
  d: number;
  /** Safe outdoor sidewalk waypoint strictly on an adjacent boulevard. */
  entrance: GridPoint;
  district: "civic" | "commercial" | "industrial" | "residential";
  preferredTypes: string[];
};

export type StreetVehicleSpec = {
  id: string;
  axis: "x" | "y";
  road: number;
  laneOffset: number;
  direction: 1 | -1;
  speed: number;
  offset: number;
  kind: "sedan" | "shuttle" | "van";
};

export type CityBlockSpec = {
  col: number;
  row: number;
  gx: number;
  gy: number;
  w: number;
  d: number;
  isCivicPark: boolean;
  district: "civic" | "commercial" | "industrial" | "residential";
};

export type ResidentialTier = "cottage" | "townhouse" | "apartment" | "highrise";

export type CityStageLabel =
  | "Founding Town"
  | "Growing City"
  | "Booming City"
  | "Metropolis";

export type CityGrid = {
  cols: number;
  rows: number;
  civicCol: number;
  maxRing: number;
  stageLabel: CityStageLabel;
  originX: number;
  originY: number;
  tileW: number;
  tileH: number;
  roadX: number[];
  roadY: number[];
  minX: number;
  maxX: number;
  minY: number;
  maxY: number;
  canalDepth: number;
  parkPlazaCenter: GridPoint;
  parkPlazaRect: { gx: number; gy: number; w: number; d: number };
  fountainCenter: GridPoint;
  blocks: CityBlockSpec[];
  lots: LotSlot[];
  bridges: number[];
  lamps: GridPoint[];
  trees: Array<GridPoint & { scale: number }>;
  vehicles: StreetVehicleSpec[];
  conversationSpots: GridPoint[];
  districtSigns: Array<{ label: string; gx: number; gy: number }>;
  canalShimmers: number[];
  project: (gx: number, gy: number, gz?: number) => IsoPoint;
  rectPolygon: (gx: number, gy: number, w: number, d: number, gz?: number) => string;
};

export type PlacedBuilding<T> = {
  data: T;
  lot: LotSlot;
  center: GridPoint;
  screenCenter: IsoPoint;
  heightPx: number;
  depthKey: number;
  resTier: ResidentialTier | null;
  constructionProgress: number | null;
};

export type BuildingLike = {
  id: string;
  place_id: number | null;
  building_type: string;
  firm_status?: string | null;
  is_university?: boolean;
  last_price_cents?: number | null;
  zone_key: string;
  status?: string | null;
  occupant_count?: number | null;
  construction_progress?: number | null;
};

export type CitizenMotionFrame = {
  id: number;
  point: GridPoint;
  screen: IsoPoint;
  moving: boolean;
  facing: -1 | 1;
  stride: number;
  conversing: boolean;
  phaseLabel: "talking" | "at_venue" | "commuting" | "home";
};

export const MAP_VIEW_W: number = _MAP_VIEW_W;
export const MAP_VIEW_H: number = _MAP_VIEW_H;
export const ISO_ORIGIN_X: number = _ISO_ORIGIN_X;
export const ISO_ORIGIN_Y: number = _ISO_ORIGIN_Y;
export const ISO_TILE_W: number = _ISO_TILE_W;
export const ISO_TILE_H: number = _ISO_TILE_H;
export const ROAD_HALF_WIDTH: number = _ROAD_HALF_WIDTH;
export const BLOCK_STEP: number = _BLOCK_STEP;
export const CANAL_DEPTH: number = _CANAL_DEPTH;
export const ROAD_X = _ROAD_X as unknown as readonly [1.0, 5.0, 9.0, 13.0];
export const ROAD_Y = _ROAD_Y as unknown as readonly [1.0, 5.0, 9.0];
export const CITY_GRID_MIN_X: number = _CITY_GRID_MIN_X;
export const CITY_GRID_MAX_X: number = _CITY_GRID_MAX_X;
export const CITY_GRID_MIN_Y: number = _CITY_GRID_MIN_Y;
export const CITY_GRID_MAX_Y: number = _CITY_GRID_MAX_Y;
export const PARK_PLAZA_CENTER: GridPoint = _PARK_PLAZA_CENTER;
export const CITY_LOT_SLOTS: LotSlot[] = _CITY_LOT_SLOTS as LotSlot[];
export const STREET_VEHICLES: StreetVehicleSpec[] = _STREET_VEHICLES as StreetVehicleSpec[];
export const CONVERSATION_SPOTS: GridPoint[] = _CONVERSATION_SPOTS;
export const DEFAULT_CITY_GRID: CityGrid = _DEFAULT_CITY_GRID as CityGrid;

export const isoProject = _isoProject as (gx: number, gy: number, gz?: number) => IsoPoint;
export const isoRectPolygon = _isoRectPolygon as (
  gx: number,
  gy: number,
  w: number,
  d: number,
  gz?: number,
) => string;
export const buildCityGrid = _buildCityGrid as (
  buildingCount: number,
  maxRing?: number,
  population?: number,
) => CityGrid;

export const residentialTier = _residentialTier as (
  b: BuildingLike,
  avgPerResBlock?: number,
) => ResidentialTier;
export const isResidentialBuilding = _isResidentialBuilding as (b: BuildingLike) => boolean;
export const buildingHeightPx = _buildingHeightPx as (
  b: BuildingLike,
  avgPerResBlock?: number,
) => number;
export const assignBuildingsToLots = _assignBuildingsToLots as <T extends BuildingLike>(
  buildings: T[],
  grid?: CityGrid,
  population?: number,
) => {
  placed: PlacedBuilding<T>[];
  byPlaceId: Map<number, PlacedBuilding<T>>;
  byId: Map<string, PlacedBuilding<T>>;
};
export const shortestStreetPath = _shortestStreetPath as (
  from: GridPoint,
  to: GridPoint,
  grid?: CityGrid,
) => GridPoint[];
export const samplePolyline = _samplePolyline as (
  path: GridPoint[],
  t: number,
  grid?: CityGrid,
) => { point: GridPoint; moving: boolean; facing: -1 | 1 };
export const stableUnit = _stableUnit as (id: number, salt?: number) => number;
export const entranceStandPoint = _entranceStandPoint as (
  entrance: GridPoint,
  citizenId: number,
  grid?: CityGrid,
) => GridPoint;
export const shortBuildingLabel = _shortBuildingLabel as (
  rawName: string,
  buildingType: string,
  isUniversity?: boolean,
) => string;

export const computeVehiclePosition = _computeVehiclePosition as (
  v: StreetVehicleSpec,
  animSec: number,
  grid?: CityGrid,
) => { point: GridPoint; facing: "x" | "y" };
export const computeCitizenMotion = _computeCitizenMotion as <T extends BuildingLike>(
  citizen: {
    id: number;
    current_place_id?: number | null;
    work_place_id?: number | null;
    home_place_id?: number | null;
  },
  byPlaceId: Map<number, PlacedBuilding<T>>,
  conversationAnchor: { point: GridPoint; facing: -1 | 1 } | undefined,
  animSec: number,
  motionEnabled: boolean,
  grid?: CityGrid,
) => CitizenMotionFrame;
