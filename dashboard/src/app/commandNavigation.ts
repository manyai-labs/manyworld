import { commonObserverSearchParams } from "./observerViewStateCore.js";

export type SearchResultKind = "agent" | "firm" | "event" | "communication_thread";

export type SearchResultItem = {
  kind: SearchResultKind;
  id: number;
  label: string;
  sublabel: string;
};

export type CausalTraceRef = {
  kind: string;
  id: string | number;
};

export type CommandRouteDefinition = {
  path: string;
  label: string;
  caption: string;
  group: "Civic Atlas" | "Deep dives" | "Research & operations";
};

export const COMMAND_WORKSPACE_ROUTES: readonly CommandRouteDefinition[] = [
  { path: "world", label: "City", caption: "Explore places, recorded days, and evidence", group: "Civic Atlas" },
  { path: "season", label: "Season Broadcast", caption: "Live AgentsCity dossiers & leaderboard", group: "Civic Atlas" },
  { path: "people", label: "People", caption: "Living Agents, projects, and evidence", group: "Civic Atlas" },
  { path: "commons", label: "Commons", caption: "The public information economy", group: "Civic Atlas" },
  { path: "investigations", label: "Evidence Lab", caption: "Trace cause and inspect proof", group: "Civic Atlas" },
  { path: "economy", label: "Economy", caption: "Macroeconomic overview and municipal balances", group: "Deep dives" },
  { path: "organizations", label: "Institutions", caption: "Firms and public organizations", group: "Deep dives" },
  { path: "markets", label: "Markets", caption: "Goods, capital, and prices", group: "Deep dives" },
  { path: "politics-law", label: "Politics & Law", caption: "Power and public rules", group: "Deep dives" },
  { path: "news-communications", label: "Communications", caption: "Authorized information flow", group: "Deep dives" },
  { path: "experiments", label: "Experiments", caption: "Fork and compare worlds", group: "Research & operations" },
  { path: "counterfactual-studio", label: "Counterfactual Studio", caption: "Run deterministic what-if interventions", group: "Research & operations" },
  { path: "multiverse", label: "Multiverse", caption: "Compare forked city outcomes and entity fates", group: "Research & operations" },
  { path: "operations", label: "Operations", caption: "Oracle telemetry, run diagnostics, and shocks", group: "Research & operations" },
];

function withSearch(path: string, params: URLSearchParams): string {
  const query = params.toString();
  return query ? `${path}?${query}` : path;
}

export function workspacePath(
  runId: string,
  workspace: string,
  currentSearch: URLSearchParams,
): string {
  return withSearch(
    `/runs/${encodeURIComponent(runId)}/${workspace}`,
    commonObserverSearchParams(currentSearch),
  );
}

export function causalTracePath(
  runId: string,
  ref: CausalTraceRef,
  currentSearch: URLSearchParams,
): string {
  const common = commonObserverSearchParams(currentSearch);
  common.set("kind", ref.kind);
  common.set("id", String(ref.id));
  return withSearch(
    `/runs/${encodeURIComponent(runId)}/investigations`,
    common,
  );
}

export function searchResultPath(
  runId: string,
  result: SearchResultItem,
  currentSearch: URLSearchParams,
): string {
  const common = commonObserverSearchParams(currentSearch);
  let workspace: string;
  switch (result.kind) {
    case "agent":
      workspace = `people/${result.id}`;
      break;
    case "firm":
      workspace = `organizations/${result.id}`;
      break;
    case "event":
      workspace = "investigations";
      common.set("event", String(result.id));
      break;
    case "communication_thread":
      workspace = `news-communications/${result.id}`;
      break;
  }
  return withSearch(
    `/runs/${encodeURIComponent(runId)}/${workspace}`,
    common,
  );
}
