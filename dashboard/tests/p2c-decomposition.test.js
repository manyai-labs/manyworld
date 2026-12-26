import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import { clampPage, normalizePageSize, paginateSlice } from "../src/hooks/pagination.ts";

const here = dirname(fileURLToPath(import.meta.url));
const srcPath = (...parts) => resolve(here, "../src", ...parts);
const readSrc = (...parts) => readFileSync(srcPath(...parts), "utf8");

const DECOMPOSED_P2C_MODULES = [
  "components/CityDetailPanel.tsx",
  "hooks/pagination.ts",
  "hooks/usePagination.ts",
  "components/cityIsoLayout.ts",
  "components/cityIsoGrid.js",
  "components/cityIsoPlacement.js",
  "components/cityIsoMotion.js",
  "lib/liveCity.js",
  "lib/liveCityGeometry.js",
  "lib/liveCityCore.js",
  "lib/liveCityLayout.js",
  "workspaces/PeopleWorkspace.tsx",
  "workspaces/peopleWorkspaceTypes.tsx",
  "workspaces/CounterfactualStudioWorkspace.tsx",
  "workspaces/counterfactualStudioTypes.ts",
  "workspaces/MultiSeedFanChart.tsx",
  "workspaces/CounterfactualStudioResults.tsx",
  "workspaces/MultiverseDiffWorkspace.tsx",
  "workspaces/multiverseDiffTypes.ts",
  "workspaces/MultiverseForkForm.tsx",
  "workspaces/MultiverseDiffCharts.tsx",
  "workspaces/LivingCivilizationWorkspace.tsx",
  "workspaces/livingCivTypes.ts",
  "workspaces/LivingCivTabs.tsx",
  "workspaces/LivingCivModals.tsx",
  "components/CivicCity.jsx",
  "components/civicCityHelpers.js",
  "components/CivicCityToolbar.jsx",
  "components/CivicCityStage.jsx",
  "components/CivicCityInspector.jsx",
  "components/LiveCity.tsx",
  "components/liveCityTypes.ts",
  "components/liveCityGeometryDerived.ts",
  "components/liveCityRuntime.ts",
  "components/LiveCitySvgLayers.tsx",
  "components/LiveCityDetailOverlay.tsx",
  "components/CivilizationMap.tsx",
  "components/civilizationMapTypes.ts",
  "components/CivilizationMapStaticLayers.tsx",
  "components/civilizationMapAnimation.ts",
  "components/CivilizationMapBuildings.tsx",
  "components/CivilizationMapOverlays.tsx",
];

test("P2C: all 9 decomposed frontend monoliths and extracted submodules stay <= 800 lines", () => {
  const over = [];
  for (const rel of DECOMPOSED_P2C_MODULES) {
    const abs = srcPath(rel);
    assert.ok(existsSync(abs), `missing expected module: ${rel}`);
    const lines = readFileSync(abs, "utf8").split("\n").length;
    if (lines > 800) over.push(`${rel} (${lines}L)`);
  }
  assert.deepEqual(over, [], `Modules exceeding 800-line ceiling: ${over.join(", ")}`);
});

test("P2C: colliding cityNavigation and cityProjection files are disambiguated", () => {
  assert.equal(existsSync(srcPath("city/cityNavigation.js")), false);
  assert.equal(existsSync(srcPath("city/cityRoadNavigation.js")), true);
  assert.equal(existsSync(srcPath("app/cityProjection.js")), false);
  assert.equal(existsSync(srcPath("app/cityProjectionApi.js")), true);
  // Surviving counterparts stay intact
  assert.equal(existsSync(srcPath("app/cityNavigation.js")), true);
  assert.equal(existsSync(srcPath("city/cityProjection.ts")), true);
});

test("P2C: CityDetailPanel is shared by WorldWorkspace and LivingCivilizationWorkspace", () => {
  const world = readSrc("workspaces/WorldWorkspace.tsx");
  const living = readSrc("workspaces/LivingCivilizationWorkspace.tsx");
  assert.match(world, /import\s+\{\s*CityDetailPanel\s*\}\s+from\s+["']\.\.\/components\/CityDetailPanel["']/);
  assert.match(living, /import\s+\{\s*CityDetailPanel\s*\}\s+from\s+["']\.\.\/components\/CityDetailPanel["']/);
  assert.doesNotMatch(world, /function CityDetailPanel\(/);
  assert.doesNotMatch(living, /function CityDetailPanel\(/);
});

test("P2C FE-9: zero-dependency pagination clamps boundaries and replaces showAllCitizens", () => {
  assert.equal(normalizePageSize(0, 40), 40);
  assert.equal(normalizePageSize(-5, 25), 25);
  assert.equal(normalizePageSize(12.9), 12);
  assert.equal(clampPage(-1, 100, 40), 0);
  assert.equal(clampPage(99, 100, 40), 2);
  assert.equal(clampPage(1, 0, 40), 0);

  const empty = paginateSlice([], 3, 40);
  assert.deepEqual(empty, {
    page: 0,
    pageCount: 1,
    pageItems: [],
    startIndex: 0,
    endIndex: 0,
    total: 0,
    hasPrev: false,
    hasNext: false,
  });

  const items = Array.from({ length: 95 }, (_, idx) => idx + 1);
  const p0 = paginateSlice(items, 0, 40);
  assert.equal(p0.page, 0);
  assert.equal(p0.pageCount, 3);
  assert.equal(p0.startIndex, 0);
  assert.equal(p0.endIndex, 40);
  assert.equal(p0.pageItems.length, 40);
  assert.equal(p0.hasPrev, false);
  assert.equal(p0.hasNext, true);

  const p2 = paginateSlice(items, 5, 40);
  assert.equal(p2.page, 2);
  assert.equal(p2.startIndex, 80);
  assert.equal(p2.endIndex, 95);
  assert.equal(p2.pageItems.length, 15);
  assert.equal(p2.pageItems[0], 81);
  assert.equal(p2.pageItems[14], 95);
  assert.equal(p2.hasPrev, true);
  assert.equal(p2.hasNext, false);

  const living = readSrc("workspaces/LivingCivilizationWorkspace.tsx");
  const tabs = readSrc("workspaces/LivingCivTabs.tsx");
  assert.doesNotMatch(living, /showAllCitizens/);
  assert.match(living, /usePagination\(filteredComms,\s*25/);
  assert.match(living, /usePagination\(\s*filteredCitizens,\s*40/);
  assert.match(living, /lastHandledScrollNonceRef/);
  assert.match(tabs, /aria-label="Communications pagination"/);
  assert.match(tabs, /aria-label="Citizens directory pagination"/);
  assert.match(tabs, /role="region"\s+aria-label="Citizens directory table"/);

  const detailOverlay = readSrc("components/LiveCityDetailOverlay.tsx");
  assert.match(detailOverlay, /detailParked\.current\.delete\(agent\.id\)/);

  const buildings = readSrc("components/CivilizationMapBuildings.tsx");
  assert.match(buildings, /aria-pressed=\{isSelected\}/);
});
