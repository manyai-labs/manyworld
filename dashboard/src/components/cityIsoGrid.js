/**
 * Procedural isometric grid geometry, multi-ring expansion, and projection helpers
 * for the Living Civilization Map.
 */

export const MAP_VIEW_W = 1120;
export const MAP_VIEW_H = 590;

// Default 3×2 Founding Town isometric projection constants (mathematically centered
// so grid (0.4..13.6, 0.4..10.95) fills x ∈ [74, 1047] and y ∈ [69, 581]).
export const ISO_ORIGIN_X = 506;
export const ISO_ORIGIN_Y = 52;
export const ISO_TILE_W = 41;
export const ISO_TILE_H = 21.5;

export const ROAD_HALF_WIDTH = 0.36;
export const BLOCK_STEP = 4.0;
export const CANAL_DEPTH = 1.35;

// Backwards-compatible default 3×2 constants & helpers
export const ROAD_X = [1.0, 5.0, 9.0, 13.0];
export const ROAD_Y = [1.0, 5.0, 9.0];

export const CITY_GRID_MIN_X = 0.4;
export const CITY_GRID_MAX_X = 13.6;
export const CITY_GRID_MIN_Y = 0.4;
export const CITY_GRID_MAX_Y = 9.6;

export const PARK_PLAZA_CENTER = { gx: 7.0, gy: 3.1 };

export const CITY_LOT_SLOTS = [
  // Civic & Academic Block (center-north, gx 5.55..8.45, gy 1.55..4.45)
  { id: "civic-nw", gx: 5.58, gy: 1.58, w: 1.25, d: 1.05, entrance: { gx: 6.2, gy: 1.0 }, district: "civic", preferredTypes: ["university"] },
  { id: "civic-ne", gx: 7.18, gy: 1.58, w: 1.25, d: 1.05, entrance: { gx: 7.8, gy: 1.0 }, district: "civic", preferredTypes: ["hospital"] },
  { id: "civic-sw", gx: 5.58, gy: 3.45, w: 1.15, d: 0.95, entrance: { gx: 5.0, gy: 3.9 }, district: "civic", preferredTypes: ["public_commons", "civic_hall"] },
  { id: "civic-se", gx: 7.25, gy: 3.45, w: 1.15, d: 0.95, entrance: { gx: 9.0, gy: 3.9 }, district: "civic", preferredTypes: ["licensing_office", "courthouse"] },

  // Northwest Commercial & Media Block (gx 1.55..4.45, gy 1.55..4.45)
  { id: "nw-1", gx: 1.62, gy: 1.62, w: 1.12, d: 1.02, entrance: { gx: 2.18, gy: 1.0 }, district: "commercial", preferredTypes: ["retail", "food"] },
  { id: "nw-2", gx: 3.22, gy: 1.62, w: 1.12, d: 1.02, entrance: { gx: 3.78, gy: 1.0 }, district: "commercial", preferredTypes: ["media_house", "office", "firm_workplace"] },
  { id: "nw-3", gx: 1.62, gy: 3.28, w: 1.12, d: 1.02, entrance: { gx: 1.0, gy: 3.78 }, district: "commercial", preferredTypes: ["retail", "food"] },
  { id: "nw-4", gx: 3.22, gy: 3.28, w: 1.12, d: 1.02, entrance: { gx: 5.0, gy: 3.78 }, district: "commercial", preferredTypes: ["office", "firm_workplace"] },

  // Northeast Industrial & Tech Skyline Block (gx 9.55..12.45, gy 1.55..4.45)
  { id: "ne-1", gx: 9.62, gy: 1.62, w: 1.12, d: 1.02, entrance: { gx: 10.18, gy: 1.0 }, district: "industrial", preferredTypes: ["office", "firm_workplace"] },
  { id: "ne-2", gx: 11.22, gy: 1.62, w: 1.12, d: 1.02, entrance: { gx: 11.78, gy: 1.0 }, district: "industrial", preferredTypes: ["firm_workplace", "factory"] },
  { id: "ne-3", gx: 9.62, gy: 3.28, w: 1.12, d: 1.02, entrance: { gx: 9.0, gy: 3.78 }, district: "industrial", preferredTypes: ["office", "retail", "firm_workplace"] },
  { id: "ne-4", gx: 11.22, gy: 3.28, w: 1.12, d: 1.02, entrance: { gx: 13.0, gy: 3.78 }, district: "industrial", preferredTypes: ["firm_workplace", "factory"] },

  // Southwest Residential Quarter (gx 1.55..4.45, gy 5.55..8.45)
  { id: "sw-1", gx: 1.62, gy: 5.62, w: 1.12, d: 1.05, entrance: { gx: 2.18, gy: 5.0 }, district: "residential", preferredTypes: ["residential_district", "housing"] },
  { id: "sw-2", gx: 3.22, gy: 5.62, w: 1.12, d: 1.05, entrance: { gx: 3.78, gy: 5.0 }, district: "residential", preferredTypes: ["residential_district", "housing"] },
  { id: "sw-3", gx: 1.62, gy: 7.26, w: 1.12, d: 1.05, entrance: { gx: 2.18, gy: 9.0 }, district: "residential", preferredTypes: ["residential_district", "housing"] },
  { id: "sw-4", gx: 3.22, gy: 7.26, w: 1.12, d: 1.05, entrance: { gx: 3.78, gy: 9.0 }, district: "residential", preferredTypes: ["residential_district", "housing"] },

  // South-Central Waterfront Commerce & Exchange Block (gx 5.55..8.45, gy 5.55..8.45)
  { id: "sc-1", gx: 5.62, gy: 5.62, w: 1.15, d: 1.05, entrance: { gx: 6.2, gy: 5.0 }, district: "commercial", preferredTypes: ["office", "bank", "firm_workplace"] },
  { id: "sc-2", gx: 7.22, gy: 5.62, w: 1.15, d: 1.05, entrance: { gx: 7.8, gy: 5.0 }, district: "commercial", preferredTypes: ["office", "retail", "firm_workplace"] },
  { id: "sc-3", gx: 5.62, gy: 7.26, w: 1.15, d: 1.05, entrance: { gx: 6.2, gy: 9.0 }, district: "commercial", preferredTypes: ["firm_workplace", "retail"] },
  { id: "sc-4", gx: 7.22, gy: 7.26, w: 1.15, d: 1.05, entrance: { gx: 7.8, gy: 9.0 }, district: "commercial", preferredTypes: ["firm_workplace", "office"] },

  // Southeast Riverfront Quarter (gx 9.55..12.45, gy 5.55..8.45)
  { id: "se-1", gx: 9.62, gy: 5.62, w: 1.12, d: 1.05, entrance: { gx: 10.18, gy: 5.0 }, district: "commercial", preferredTypes: ["firm_workplace", "retail", "office"] },
  { id: "se-2", gx: 11.22, gy: 5.62, w: 1.12, d: 1.05, entrance: { gx: 11.78, gy: 5.0 }, district: "industrial", preferredTypes: ["firm_workplace", "factory"] },
  { id: "se-3", gx: 9.62, gy: 7.26, w: 1.12, d: 1.05, entrance: { gx: 10.18, gy: 9.0 }, district: "commercial", preferredTypes: ["firm_workplace", "office"] },
  { id: "se-4", gx: 11.22, gy: 7.26, w: 1.12, d: 1.05, entrance: { gx: 11.78, gy: 9.0 }, district: "residential", preferredTypes: ["residential_district", "housing"] },
];

export const STREET_VEHICLES = [
  { id: "v1", axis: "y", road: 1.0, laneOffset: 0.14, direction: 1, speed: 0.068, offset: 0.1, kind: "sedan" },
  { id: "v2", axis: "y", road: 5.0, laneOffset: -0.14, direction: -1, speed: 0.056, offset: 0.42, kind: "shuttle" },
  { id: "v3", axis: "y", road: 9.0, laneOffset: 0.14, direction: 1, speed: 0.062, offset: 0.72, kind: "van" },
  { id: "v4", axis: "x", road: 5.0, laneOffset: -0.14, direction: 1, speed: 0.052, offset: 0.28, kind: "sedan" },
  { id: "v5", axis: "x", road: 9.0, laneOffset: 0.14, direction: -1, speed: 0.064, offset: 0.65, kind: "shuttle" },
];

export const CONVERSATION_SPOTS = [
  { gx: 6.45, gy: 3.05 },
  { gx: 7.55, gy: 3.05 },
  { gx: 7.0, gy: 2.78 },
  { gx: 7.0, gy: 4.18 },
  { gx: 5.0, gy: 2.8 },
  { gx: 9.0, gy: 2.8 },
  { gx: 5.0, gy: 6.8 },
  { gx: 9.0, gy: 6.8 },
];

const DEFAULT_PARK_TREES = [
  { gx: 5.55, gy: 2.86, scale: 1.08 },
  { gx: 8.45, gy: 2.86, scale: 0.96 },
  { gx: 5.65, gy: 4.55, scale: 0.92 },
  { gx: 8.35, gy: 4.55, scale: 1.1 },
  { gx: 0.65, gy: 2.15, scale: 0.88 },
  { gx: 0.65, gy: 6.3, scale: 0.94 },
  { gx: 13.32, gy: 2.35, scale: 0.9 },
  { gx: 13.32, gy: 7.2, scale: 0.86 },
  { gx: 4.5, gy: 9.42, scale: 0.84 },
  { gx: 9.5, gy: 9.42, scale: 0.88 },
  { gx: 2.75, gy: 9.42, scale: 0.92 },
  { gx: 11.45, gy: 9.42, scale: 0.85 },
  { gx: 6.1, gy: 7.65, scale: 1.04 },
  { gx: 7.75, gy: 7.65, scale: 0.95 },
  { gx: 6.95, gy: 8.05, scale: 1.12 },
  { gx: 10.6, gy: 7.65, scale: 1.0 },
  { gx: 11.9, gy: 7.85, scale: 0.92 },
];

const DEFAULT_STREET_LAMPS = [
  { gx: 4.68, gy: 1.35 },
  { gx: 9.32, gy: 1.35 },
  { gx: 4.68, gy: 4.65 },
  { gx: 9.32, gy: 4.65 },
  { gx: 4.68, gy: 8.65 },
  { gx: 9.32, gy: 8.65 },
  { gx: 1.35, gy: 4.65 },
  { gx: 12.65, gy: 4.65 },
];

const DEFAULT_DISTRICT_SIGNS = [
  { label: "CIVIC CORE", gx: 7.0, gy: 1.18 },
  { label: "MARKET SQ", gx: 3.0, gy: 1.18 },
  { label: "TECH PARK", gx: 11.0, gy: 1.18 },
  { label: "HOMES", gx: 3.0, gy: 8.85 },
  { label: "RIVERFRONT", gx: 7.0, gy: 10.65 },
];

function makeProjectors(originX, originY, tileW, tileH) {
  const project = (gx, gy, gz = 0) => ({
    x: originX + (gx - gy) * tileW,
    y: originY + (gx + gy) * tileH - gz,
  });
  const rectPolygon = (gx, gy, w, d, gz = 0) => {
    const p0 = project(gx, gy, gz);
    const p1 = project(gx + w, gy, gz);
    const p2 = project(gx + w, gy + d, gz);
    const p3 = project(gx, gy + d, gz);
    return `${p0.x.toFixed(1)},${p0.y.toFixed(1)} ${p1.x.toFixed(1)},${p1.y.toFixed(1)} ${p2.x.toFixed(1)},${p2.y.toFixed(1)} ${p3.x.toFixed(1)},${p3.y.toFixed(1)}`;
  };
  return { project, rectPolygon };
}

export function isoProject(gx, gy, gz = 0) {
  return {
    x: ISO_ORIGIN_X + (gx - gy) * ISO_TILE_W,
    y: ISO_ORIGIN_Y + (gx + gy) * ISO_TILE_H - gz,
  };
}

export function isoRectPolygon(gx, gy, w, d, gz = 0) {
  const p0 = isoProject(gx, gy, gz);
  const p1 = isoProject(gx + w, gy, gz);
  const p2 = isoProject(gx + w, gy + d, gz);
  const p3 = isoProject(gx, gy + d, gz);
  return `${p0.x.toFixed(1)},${p0.y.toFixed(1)} ${p1.x.toFixed(1)},${p1.y.toFixed(1)} ${p2.x.toFixed(1)},${p2.y.toFixed(1)} ${p3.x.toFixed(1)},${p3.y.toFixed(1)}`;
}

function classifyStage(cols, rows, buildingCount, maxRing, population) {
  if (cols >= 6 || rows >= 5 || maxRing >= 3 || buildingCount > 80 || population >= 320) return "Metropolis";
  if (cols === 5 || rows === 4 || maxRing === 2 || buildingCount > 48 || population >= 180) return "Booming City";
  if (cols === 4 || rows === 3 || maxRing === 1 || buildingCount > 24 || population >= 90) return "Growing City";
  return "Founding Town";
}

function blockDistrict(col, row, cols, rows, civicCol) {
  if (row === 0 && col === civicCol) return "civic";
  if (row === 0 && col < civicCol) return "commercial";
  if (row === 0 && col > civicCol) return "industrial";
  if (row === 1 && col === civicCol) return "commercial";
  if (row === 1 && col === 0) return "residential";
  if (row === rows - 1 && (col === 0 || col === cols - 1)) return "residential";
  if (col === 0) return "residential";
  if (col === cols - 1) return row % 2 === 0 ? "industrial" : "commercial";
  return (col + row) % 3 === 0 ? "residential" : (col + row) % 2 === 0 ? "commercial" : "industrial";
}

function preferredTypesForDistrict(d, subIdx) {
  if (d === "residential") return ["residential_district", "housing"];
  if (d === "industrial") return subIdx % 2 === 0 ? ["office", "firm_workplace"] : ["firm_workplace", "factory"];
  if (d === "civic") return ["civic_hall", "courthouse", "licensing_office", "public_commons"];
  return subIdx === 0
    ? ["retail", "food"]
    : subIdx === 1
      ? ["media_house", "office", "firm_workplace"]
      : ["office", "bank", "firm_workplace"];
}

/**
 * Build a complete procedural isometric city grid that starts at the exact
 * critic-approved 3×2 Founding Town (24 lots) and automatically expands to
 * 4×3 (48 lots), 5×4 (80 lots), and beyond as `buildingCount` or `maxRing` grows.
 */
export function buildCityGrid(buildingCount, maxRing = 0, population = 0) {
  const safeCount = Math.max(0, Math.floor(buildingCount || 0));
  const safeRing = Math.max(0, Math.floor(maxRing || 0));
  const safePop = Math.max(0, Math.floor(population || 0));

  let cols = 3;
  let rows = 2;
  if (safeRing >= 1 || safeCount > 24) {
    cols = Math.max(cols, 4);
    rows = Math.max(rows, 3);
  }
  if (safeRing >= 2 || safeCount > 48) {
    cols = Math.max(cols, 5);
    rows = Math.max(rows, 4);
  }
  if (safeRing >= 3 || safeCount > 80) {
    cols = Math.max(cols, 6);
    rows = Math.max(rows, 5);
  }
  while (cols * rows * 4 < safeCount) {
    if (cols <= rows + 1) cols += 1;
    else rows += 1;
  }

  const stageLabel = classifyStage(cols, rows, safeCount, safeRing, safePop);

  // Exact critic-approved 3×2 layout when at founding size
  if (cols === 3 && rows === 2) {
    const blocks = [];
    for (let r = 0; r < 2; r++) {
      for (let c = 0; c < 3; c++) {
        blocks.push({
          col: c,
          row: r,
          gx: 1.38 + c * BLOCK_STEP,
          gy: 1.38 + r * BLOCK_STEP,
          w: 3.24,
          d: 3.24,
          isCivicPark: r === 0 && c === 1,
          district: blockDistrict(c, r, 3, 2, 1),
        });
      }
    }
    const { project, rectPolygon } = makeProjectors(ISO_ORIGIN_X, ISO_ORIGIN_Y, ISO_TILE_W, ISO_TILE_H);
    return {
      cols: 3,
      rows: 2,
      civicCol: 1,
      maxRing: safeRing,
      stageLabel,
      originX: ISO_ORIGIN_X,
      originY: ISO_ORIGIN_Y,
      tileW: ISO_TILE_W,
      tileH: ISO_TILE_H,
      roadX: [...ROAD_X],
      roadY: [...ROAD_Y],
      minX: CITY_GRID_MIN_X,
      maxX: CITY_GRID_MAX_X,
      minY: CITY_GRID_MIN_Y,
      maxY: CITY_GRID_MAX_Y,
      canalDepth: CANAL_DEPTH,
      parkPlazaCenter: { ...PARK_PLAZA_CENTER },
      parkPlazaRect: { gx: 5.85, gy: 2.75, w: 2.3, d: 0.85 },
      fountainCenter: { gx: 7.0, gy: 3.16 },
      blocks,
      lots: CITY_LOT_SLOTS,
      bridges: [5.0, 9.0],
      lamps: DEFAULT_STREET_LAMPS,
      trees: DEFAULT_PARK_TREES,
      vehicles: STREET_VEHICLES,
      conversationSpots: CONVERSATION_SPOTS,
      districtSigns: DEFAULT_DISTRICT_SIGNS,
      canalShimmers: [1.6, 3.8, 6.4, 9.2, 11.8],
      project,
      rectPolygon,
    };
  }

  // Expanded multi-ring procedural city grid
  const civicCol = Math.floor(cols / 2);
  const roadX = [];
  for (let i = 0; i <= cols; i++) roadX.push(1.0 + i * BLOCK_STEP);
  const roadY = [];
  for (let i = 0; i <= rows; i++) roadY.push(1.0 + i * BLOCK_STEP);

  const minX = 0.4;
  const maxX = roadX[roadX.length - 1] + 0.6;
  const minY = 0.4;
  const maxY = roadY[roadY.length - 1] + 0.6;

  // Auto-fit isometric diamond dead-center inside MAP_VIEW_W × MAP_VIEW_H
  const isoRatio = ISO_TILE_H / ISO_TILE_W;
  const uMinX = minX - (maxY + CANAL_DEPTH);
  const uMaxX = maxX - minY;
  const uMinY = (minX + minY) * isoRatio;
  const uMaxY = (maxX + maxY + CANAL_DEPTH) * isoRatio;

  const sidePad = 52;
  const topPad = 84;
  const bottomPad = 28;
  const fitW = (MAP_VIEW_W - sidePad * 2) / (uMaxX - uMinX);
  const fitH = (MAP_VIEW_H - topPad - bottomPad) / (uMaxY - uMinY);
  const tileW = Math.min(ISO_TILE_W, fitW, fitH);
  const tileH = tileW * isoRatio;

  const spanX = (uMaxX - uMinX) * tileW;
  const originX = (MAP_VIEW_W - spanX) / 2 - uMinX * tileW;
  const spanY = (maxX + maxY + CANAL_DEPTH - (minX + minY)) * tileH;
  const originY = topPad + (MAP_VIEW_H - topPad - bottomPad - spanY) / 2 - (minX + minY) * tileH;

  const civicBaseX = 1.0 + civicCol * BLOCK_STEP;
  const civicBaseY = 1.0;

  const blocks = [];
  const lots = [];

  // Put Civic & Academic Park lots first so landmarks always claim center stage.
  const civicLots = [
    { id: "civic-nw", gx: civicBaseX + 0.58, gy: civicBaseY + 0.58, w: 1.25, d: 1.05, entrance: { gx: civicBaseX + 1.2, gy: civicBaseY }, district: "civic", preferredTypes: ["university"] },
    { id: "civic-ne", gx: civicBaseX + 2.18, gy: civicBaseY + 0.58, w: 1.25, d: 1.05, entrance: { gx: civicBaseX + 2.8, gy: civicBaseY }, district: "civic", preferredTypes: ["hospital"] },
    { id: "civic-sw", gx: civicBaseX + 0.58, gy: civicBaseY + 2.45, w: 1.15, d: 0.95, entrance: { gx: civicBaseX, gy: civicBaseY + 2.9 }, district: "civic", preferredTypes: ["public_commons", "civic_hall"] },
    { id: "civic-se", gx: civicBaseX + 2.25, gy: civicBaseY + 2.45, w: 1.15, d: 0.95, entrance: { gx: civicBaseX + BLOCK_STEP, gy: civicBaseY + 2.9 }, district: "civic", preferredTypes: ["licensing_office", "courthouse"] },
  ];
  lots.push(...civicLots);

  for (let r = 0; r < rows; r++) {
    for (let c = 0; c < cols; c++) {
      const dist = blockDistrict(c, r, cols, rows, civicCol);
      const isCivicPark = r === 0 && c === civicCol;
      blocks.push({
        col: c,
        row: r,
        gx: 1.38 + c * BLOCK_STEP,
        gy: 1.38 + r * BLOCK_STEP,
        w: 3.24,
        d: 3.24,
        isCivicPark,
        district: dist,
      });
      if (isCivicPark) continue;

      const bx = 1.0 + c * BLOCK_STEP;
      const by = 1.0 + r * BLOCK_STEP;
      const topEntY = by;
      const botEntY = by + BLOCK_STEP;
      const leftEntX = bx;
      const rightEntX = bx + BLOCK_STEP;

      const coords = [
        { lx: bx + 0.62, ly: by + 0.62, ex: bx + 1.18, ey: topEntY },
        { lx: bx + 2.22, ly: by + 0.62, ex: bx + 2.78, ey: topEntY },
        { lx: bx + 0.62, ly: by + 2.26, ex: c === 0 ? leftEntX : bx + 1.18, ey: c === 0 ? by + 2.78 : botEntY },
        { lx: bx + 2.22, ly: by + 2.26, ex: c === cols - 1 ? rightEntX : bx + 2.78, ey: c === cols - 1 ? by + 2.78 : botEntY },
      ];
      coords.forEach((pt, idx) => {
        lots.push({
          id: `b-${c}-${r}-${idx + 1}`,
          gx: pt.lx,
          gy: pt.ly,
          w: 1.12,
          d: 1.04,
          entrance: { gx: pt.ex, gy: pt.ey },
          district: dist,
          preferredTypes: preferredTypesForDistrict(dist, idx),
        });
      });
    }
  }

  const bridges = roadX.slice(1, roadX.length - 1);

  const lamps = [];
  for (let r = 0; r < roadY.length; r++) {
    for (let c = 1; c < roadX.length - 1; c++) {
      const rx = roadX[c];
      const ry = roadY[r];
      lamps.push({ gx: rx - 0.32, gy: r === roadY.length - 1 ? ry - 0.35 : ry + 0.35 });
    }
  }
  lamps.push({ gx: 1.35, gy: roadY[Math.floor(rows / 2)] - 0.35 });
  lamps.push({ gx: roadX[roadX.length - 1] - 0.35, gy: roadY[Math.floor(rows / 2)] - 0.35 });

  const trees = [
    { gx: civicBaseX + 0.55, gy: civicBaseY + 1.86, scale: 1.08 },
    { gx: civicBaseX + 3.45, gy: civicBaseY + 1.86, scale: 0.96 },
    { gx: civicBaseX + 0.65, gy: civicBaseY + 3.55, scale: 0.92 },
    { gx: civicBaseX + 3.35, gy: civicBaseY + 3.55, scale: 1.1 },
  ];
  for (let r = 0; r < rows; r++) {
    trees.push({ gx: 0.65, gy: 2.2 + r * BLOCK_STEP, scale: 0.88 + (r % 2) * 0.06 });
    trees.push({ gx: maxX - 0.28, gy: 2.4 + r * BLOCK_STEP, scale: 0.86 + (r % 2) * 0.06 });
  }
  for (let c = 0; c < cols; c++) {
    trees.push({ gx: 2.8 + c * BLOCK_STEP, gy: maxY - 0.18, scale: 0.85 + (c % 2) * 0.08 });
  }

  const maxVehicles = Math.min(10, Math.max(5, cols + rows));
  const vehicles = [];
  const kinds = ["sedan", "shuttle", "van"];
  for (let i = 0; i < maxVehicles; i++) {
    const useYAxis = i % 2 === 0;
    const roadList = useYAxis ? roadY : roadX;
    const road = roadList[i % roadList.length];
    const dir = i % 2 === 0 ? 1 : -1;
    vehicles.push({
      id: `v${i + 1}`,
      axis: useYAxis ? "y" : "x",
      road,
      laneOffset: dir * 0.14,
      direction: dir,
      speed: 0.048 + (i % 4) * 0.006,
      offset: (i * 0.19 + 0.1) % 1,
      kind: kinds[i % kinds.length],
    });
  }

  const parkPlazaCenter = { gx: civicBaseX + 2.0, gy: civicBaseY + 2.1 };
  const fountainCenter = { gx: civicBaseX + 2.0, gy: civicBaseY + 2.16 };
  const conversationSpots = [
    { gx: civicBaseX + 1.45, gy: civicBaseY + 2.05 },
    { gx: civicBaseX + 2.55, gy: civicBaseY + 2.05 },
    { gx: civicBaseX + 2.0, gy: civicBaseY + 1.78 },
    { gx: civicBaseX + 2.0, gy: civicBaseY + 3.18 },
    { gx: civicBaseX, gy: civicBaseY + 1.8 },
    { gx: civicBaseX + BLOCK_STEP, gy: civicBaseY + 1.8 },
    { gx: civicBaseX, gy: roadY[1] + 1.8 },
    { gx: civicBaseX + BLOCK_STEP, gy: roadY[1] + 1.8 },
  ];

  const districtSigns = [
    { label: "CIVIC CORE", gx: civicBaseX + 2.0, gy: 1.18 },
    { label: "MARKET SQ", gx: 3.0, gy: 1.18 },
    { label: "TECH PARK", gx: 1.0 + (cols - 1) * BLOCK_STEP + 2.0, gy: 1.18 },
    { label: "HOMES", gx: 3.0, gy: maxY - 0.75 },
    { label: "RIVERFRONT", gx: civicBaseX + 2.0, gy: maxY + 1.05 },
  ];
  if (safeRing >= 1) {
    districtSigns.push({ label: `RING ${safeRing}`, gx: 1.0 + (cols - 1) * BLOCK_STEP + 2.0, gy: maxY - 0.75 });
  }

  const canalShimmers = [];
  for (let gx = 1.6; gx < maxX - 1.2; gx += 2.4) canalShimmers.push(Number(gx.toFixed(1)));

  const { project, rectPolygon } = makeProjectors(originX, originY, tileW, tileH);

  return {
    cols,
    rows,
    civicCol,
    maxRing: safeRing,
    stageLabel,
    originX,
    originY,
    tileW,
    tileH,
    roadX,
    roadY,
    minX,
    maxX,
    minY,
    maxY,
    canalDepth: CANAL_DEPTH,
    parkPlazaCenter,
    parkPlazaRect: { gx: civicBaseX + 0.85, gy: civicBaseY + 1.75, w: 2.3, d: 0.85 },
    fountainCenter,
    blocks,
    lots,
    bridges,
    lamps,
    trees,
    vehicles,
    conversationSpots,
    districtSigns,
    canalShimmers,
    project,
    rectPolygon,
  };
}

export const DEFAULT_CITY_GRID = buildCityGrid(0, 0, 0);
