import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import { shouldInvalidateWorldOsQuery } from "../src/app/projectionSocketInvalidation.js";

const here = dirname(fileURLToPath(import.meta.url));
const src = (...parts) => readFileSync(resolve(here, "../src", ...parts), "utf8");
const rootFile = (name) => readFileSync(resolve(here, "..", name), "utf8");

test("FE-6: WebSocket invalidation skips static metadata and immutable historical ticks", () => {
  const tickMsg = { type: "tick", tick: 42 };
  const deltaMsg = { type: "projection_delta", domain: "world", tick: 42 };
  const commDelta = { type: "projection_delta", domain: "communications", tick: 42 };
  const marketDelta = { type: "projection_delta", domain: "markets", tick: 42 };
  const politicsDelta = { type: "projection_delta", domain: "politics", tick: 42 };
  const helloMsg = { type: "hello", tick: 42 };
  const invMsg = { type: "projection_invalidated" };

  // Static mode & operator session queries are never invalidated by tick/delta frames
  assert.equal(shouldInvalidateWorldOsQuery(["world-os", "mode"], tickMsg), false);
  assert.equal(shouldInvalidateWorldOsQuery(["world-os", "operator-session"], tickMsg), false);
  assert.equal(shouldInvalidateWorldOsQuery(["world-os", "run-1", "multiverse-operator-session"], tickMsg), false);
  assert.equal(shouldInvalidateWorldOsQuery(["world-os", "run-1", "studio-operator-session"], deltaMsg), false);

  // Immutable historical ticks (numeric tick segment) are skipped on steady-state tick/delta
  assert.equal(shouldInvalidateWorldOsQuery(["world-os", "run-1", null, "workspace.world", "/api/v2/workspaces/world", 5], tickMsg), false);
  assert.equal(shouldInvalidateWorldOsQuery(["world-os", "run-1", null, "workspace.markets", "/api/v2/workspaces/markets", "12"], deltaMsg), false);
  assert.equal(shouldInvalidateWorldOsQuery(["world-os", "run-1", null, "world-city", 8, "all"], tickMsg), false);
  assert.equal(shouldInvalidateWorldOsQuery(["world-os", "run-1", null, "communications", 8, "public", "all"], commDelta), false);
  // Live ticks remain invalidated (including city-conversations keyed by snapshot_version)
  assert.equal(shouldInvalidateWorldOsQuery(["world-os", "run-1", null, "workspace.world", "/api/v2/workspaces/world", "live"], tickMsg), true);
  assert.equal(shouldInvalidateWorldOsQuery(["world-os", "run-1", null, "world-city", "live", "all"], deltaMsg), true);
  assert.equal(shouldInvalidateWorldOsQuery(["world-os", "run-1", null, "city-conversations", 14], commDelta), true);

  // Historical ticks still invalidate on full resync (hello / projection_invalidated)
  assert.equal(shouldInvalidateWorldOsQuery(["world-os", "run-1", null, "workspace.world", "/api/v2/workspaces/world", 5], helloMsg), true);
  assert.equal(shouldInvalidateWorldOsQuery(["world-os", "run-1", null, "workspace.world", "/api/v2/workspaces/world", 5], invMsg), true);

  // Domain-scoped deltas avoid invalidating unrelated workspaces and include city-information + communication-thread
  assert.equal(shouldInvalidateWorldOsQuery(["world-os", "run-1", null, "workspace.markets", "/api/v2/workspaces/markets", "live"], commDelta), false);
  assert.equal(shouldInvalidateWorldOsQuery(["world-os", "run-1", null, "communications", "live", "public", "all"], commDelta), true);
  assert.equal(shouldInvalidateWorldOsQuery(["world-os", "run-1", null, "city-information", "all", "live"], commDelta), true);
  assert.equal(shouldInvalidateWorldOsQuery(["world-os", "run-1", null, "city-information", "all", 5], commDelta), false);
  assert.equal(shouldInvalidateWorldOsQuery(["world-os", "run-1", null, "communication-thread", "live", "public", "all", 99], commDelta), true);
  assert.equal(shouldInvalidateWorldOsQuery(["world-os", "run-1", null, "communication-thread", 5, "public", "all", 99], commDelta), false);
  assert.equal(shouldInvalidateWorldOsQuery(["world-os", "run-1", null, "workspace.markets", "/api/v2/workspaces/markets", "live"], marketDelta), true);
  assert.equal(shouldInvalidateWorldOsQuery(["world-os", "run-1", null, "workspace.politics-law", "/api/v2/workspaces/politics-law", "live"], marketDelta), false);
  assert.equal(shouldInvalidateWorldOsQuery(["world-os", "run-1", null, "workspace.politics-law", "/api/v2/workspaces/politics-law", "live"], politicsDelta), true);
  // Historical numeric tick stays skipped even if another segment (e.g. runId) happens to be "live"
  assert.equal(shouldInvalidateWorldOsQuery(["world-os", "live", null, "workspace.world", "/api/v2/workspaces/world", 5], tickMsg), false);
  assert.equal(shouldInvalidateWorldOsQuery(["world-os", "run-1", "search", null, 5, "abc"], tickMsg), false);
  assert.equal(shouldInvalidateWorldOsQuery(["world-os", "run-1", "search", null, "live", "abc"], tickMsg), true);

  // Non-world-os queries never match
  assert.equal(shouldInvalidateWorldOsQuery(["city-run-status", "run-1"], tickMsg), false);
});

test("FE-3 & FE-7: CivilizationMap eliminates React setState rAF loop, pauses when hidden/modal-covered, and cleans timers", () => {
  const mapSource = src("components/CivilizationMap.tsx");
  assert.doesNotMatch(mapSource, /setAnimSec/);
  assert.doesNotMatch(mapSource, /eslint-disable-next-line react-hooks\/exhaustive-deps/);
  assert.match(mapSource, /const StaticIslandGround = memo\(/);
  assert.match(mapSource, /const StaticCityInfrastructure = memo\(/);
  assert.match(mapSource, /const StaticCityTrees = memo\(/);
  assert.match(mapSource, /visibilitychange/);
  assert.match(mapSource, /paused\?:\s*boolean/);
  assert.match(mapSource, /closeFocusTimerRef/);
  assert.match(mapSource, /window\.clearTimeout\(closeFocusTimerRef\.current\)/);
  // WCAG 2.2 roving tabindex + arrow-key citizen navigation + focusable popover + enlarged hit target
  assert.match(mapSource, /activeRovingCitizenId/);
  assert.match(mapSource, /tabIndex=\{citizen\.id === activeRovingCitizenId \? 0 : -1\}/);
  assert.match(mapSource, /e\.key === "ArrowRight" \|\| e\.key === "ArrowDown"/);
  assert.match(mapSource, /moveCitizenFocus\(/);
  assert.match(mapSource, /buildingPopoverRef\.current\?\.focus\(\)/);
  assert.match(mapSource, /<circle cx="0" cy="-7" r="14" fill="transparent" \/>/);
});

test("FE-6: LivingCivilizationWorkspace, WorldWorkspace, WorkspaceShell, and city controls pause polling behind modals", () => {
  const living = src("workspaces/LivingCivilizationWorkspace.tsx");
  assert.match(living, /queryKey:\s*\["city-run-status",\s*runId\]/);
  assert.match(living, /staleTime:\s*900/);
  assert.match(living, /const backgroundPaused = Boolean\(panel\);/);
  assert.match(living, /paused=\{backgroundPaused \|\| forkModalOpen \|\| modelsModalOpen\}/);

  const world = src("workspaces/WorldWorkspace.tsx");
  assert.match(world, /const backgroundPaused=Boolean\(panel\);/);
  assert.match(world, /refetchInterval:backgroundPaused\?false:1000/);
  assert.match(world, /paused=\{backgroundPaused\}/);

  const controls = src("city/CityRunControls.tsx");
  assert.match(controls, /staleTime:\s*900/);
  assert.match(controls, /refetchInterval:paused\?false:1000/);

  const shell = src("app/WorkspaceShell.tsx");
  assert.match(shell, /paused=\{Boolean\(activeSegment && activeSegment !== "world"/);

  const cityControls = src("city/CityControls.tsx");
  assert.match(cityControls, /refetchInterval:hosted\|\|paused\?false:3000/);

  const urban = src("city/UrbanDevelopment.tsx");
  assert.match(urban, /refetchInterval:tick==='live'&&!paused\?3000:false/);

  const wsHook = src("app/useProjectionSocket.ts");
  assert.match(wsHook, /shouldInvalidateWorldOsQuery/);
  assert.match(wsHook, /if \(stopped\) return;/);
});

test("FE-5: Entrypoints, WorldOSApp workspaces, HostedShell panels, and Vite config implement code-splitting", () => {
  const app = src("App.jsx");
  assert.match(app, /lazy\(\(\) =>\s*import\("\.\/components\/HostedShell"\)/);
  assert.match(app, /lazy\(\(\) =>\s*import\("\.\/app\/WorldOSApp"\)/);
  assert.match(app, /lazy\(\(\) =>\s*import\("\.\/app\/LocalCityHome"\)/);

  const lazyWs = src("app/lazyWorkspaces.ts");
  for (const name of [
    "WorldWorkspace",
    "LivingCivilizationWorkspace",
    "MarketsWorkspace",
    "OrganizationsWorkspace",
    "PoliticsLawWorkspace",
    "SeasonBroadcastView",
    "CounterfactualStudioWorkspace",
  ]) {
    assert.match(lazyWs, new RegExp(`export const ${name} = lazy\\(`));
  }

  const worldOs = src("app/WorldOSApp.tsx");
  assert.match(worldOs, /from "\.\/lazyWorkspaces"/);
  assert.match(worldOs, /<ErrorBoundary\b[^>]*>[\s\S]*?<Suspense\b/);

  const hosted = src("components/HostedShell.jsx");
  assert.match(hosted, /const SeasonBroadcastView = lazy\(/);
  assert.match(hosted, /const AgentConnectionsPanel = lazy\(/);
  assert.match(hosted, /const Welcome = lazy\(/);

  const vite = rootFile("vite.config.js");
  assert.match(vite, /codeSplitting:\s*\{/);
  assert.match(vite, /name:\s*"react-vendor"/);
  assert.match(vite, /name:\s*"query-vendor"/);
  assert.match(vite, /name:\s*"recharts-vendor"/);
  assert.match(vite, /d3-\[\^\\\\\/\]\+/);
  assert.match(vite, /name:\s*"three-vendor"/);
});

test("FE-2 & FE-9: LiveCity, CSS focus/contrast rules, HostedShell, AgentConnectionsPanel, and SeasonBroadcastView meet WCAG 2.2 AA", () => {
  const liveCity = src("components/LiveCity.tsx");
  // Controls aside must NOT be aria-live="polite"; only status span is polite live region
  assert.doesNotMatch(liveCity, /<aside className="live-city__clock"[^>]*aria-live="polite"/);
  assert.match(liveCity, /<span role="status" aria-live="polite">/);
  // Clickable resident chips must not sit inside aria-hidden="true"
  assert.doesNotMatch(liveCity, /className="live-city__chips"\s+aria-hidden="true"/);
  assert.match(liveCity, /className="live-city__chips"[\s\S]*?role="group"/);
  assert.match(liveCity, /<button[\s\S]*?className="live-city__chip"/);
  assert.match(liveCity, /activeRovingAgentId/);
  // Scrubber is ref-driven inside paint() (zero React setState re-renders per frame) + companion resident picker
  assert.doesNotMatch(liveCity, /setScrubMs/);
  assert.match(liveCity, /scrubInputRef/);
  assert.match(liveCity, /aria-label="Select a resident on the recorded city map"/);

  const liveCityCss = src("components/live-city.css");
  // C1: .recorded-day button rule must exclude .live-city__chip so dots keep circular geometry and hue encoding
  assert.match(liveCityCss, /\.recorded-day button:not\(\.live-city__chip\), \.recorded-day select/);
  // H1: LiveCity chips always use --ae-city-focus (high contrast on dark sky grounds even under light theme)
  assert.match(liveCityCss, /button\.live-city__chip:focus-visible\s*\{\s*outline:\s*2px solid var\(--ae-city-focus\)/);

  const indexCss = src("index.css");
  assert.doesNotMatch(indexCss, /:focus-visible\s*\{\s*outline:\s*2px solid #79e6bd/);
  assert.match(indexCss, /:focus-visible\s*\{\s*outline:\s*2px solid var\(--ae-focus/);
  assert.doesNotMatch(indexCss, /color:\s*#5a736a/);
  // H3: hardcoded dark .panel/.modal muted utilities use fixed dark-surface ink #98a1af
  assert.match(indexCss, /\.panel \.text-slate-500[\s\S]*?color:\s*#98a1af;/);
  assert.match(indexCss, /\.ae-table-caption-sr/);

  // H2: civic-weather-room scopes --civic-cobalt focus ring to .civic-observatory
  const civicCss = src("civic-weather-room.css");
  assert.match(civicCss, /\.civic-observatory :focus-visible\s*\{/);

  const hosted = src("components/HostedShell.jsx");
  assert.doesNotMatch(hosted, /\btext-slate-[56]00\b/);
  assert.match(hosted, /<caption className="ae-table-caption-sr">Tenant members and role controls<\/caption>/);
  assert.match(hosted, /<th scope="col">User UUID<\/th>/);
  assert.match(hosted, /aria-label=\{`Role for user \$\{member\.user_id\}`\}/);

  const agentPanel = src("components/AgentConnectionsPanel.jsx");
  assert.doesNotMatch(agentPanel, /\btext-slate-[56]00\b/);
  assert.match(agentPanel, /<caption className="ae-table-caption-sr">External agent connections for/);
  assert.match(agentPanel, /<th scope="col">Agent<\/th>/);
  assert.match(agentPanel, /aria-label=\{`Rotate token for \$\{connection\.display_name\}`\}/);

  const season = src("workspaces/SeasonBroadcastView.tsx");
  assert.match(season, /<h1 className="season-broadcast__title">/);
  assert.match(season, /const SectionHeading = publicSpectator \? "h2" : "h3";/);
  assert.match(season, /aria-label="External agent leaderboard"/);
  assert.match(season, /<caption className="ae-table-caption-sr">External agent leaderboard<\/caption>/);
  assert.match(season, /aria-label="Citizen standings"/);
  assert.match(season, /<caption className="ae-table-caption-sr">Citizen standings<\/caption>/);
  assert.match(season, /<th scope="col">Agent<\/th>/);
  assert.match(season, /<th scope="col">Citizen<\/th>/);

  const publicLive = src("components/PublicLiveCity.tsx");
  assert.match(publicLive, /const CardHeading = variant === "broadcast" \? "h3" : "h4";/);
  assert.match(publicLive, /<h2 className="plc-subtitle">/);
});
