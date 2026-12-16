import { useQuery } from "@tanstack/react-query";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { Link, Outlet, useLocation, useNavigate, useParams, useSearchParams } from "react-router";
import worldOsEmblem from "../assets/world-os-emblem.png";
import { CityRunControls } from "../city/CityRunControls";
import { cityEvidenceParams } from "./cityNavigation.js";
import { CitizenMenu } from "../components/CitizenMenu";
import { FreshnessBadge, type ProjectionTransport } from "../components/FreshnessBadge";
import { useModalFocus } from "../components/useModalFocus";
import { useTheme } from "../ui/useTheme";
import { projectionApi, workspaceApi } from "./api";
import { searchResultPath, workspacePath, type SearchResultItem, type SearchResultKind } from "./commandNavigation";
import { useHostedSession } from "./hostedContext";
import { parseObserverViewState, projectionScopeParams } from "./observerViewState";
import { useProjectionSocket } from "./useProjectionSocket";
import { workspaceRouteSegment } from "./worldOSRouting.js";

type GlyphName =
  | "overview" | "world" | "people" | "organizations" | "markets"
  | "politics" | "communications" | "commons" | "investigations"
  | "experiments" | "panel" | "search" | "street" | "menu" | "close";

type RouteItem = {
  path: string;
  label: string;
  caption: string;
  icon: GlyphName;
};

type SearchGroup = {
  kind: SearchResultKind;
  items: SearchResultItem[];
  truncated: boolean;
};

type SearchData = { groups: SearchGroup[] };

type ProductNavigation = {
  run_id?: string;
  world_slug?: string;
  observatory?: string;
  world_os?: string;
  commons?: string;
  join?: string;
  my_agents?: string;
};

type ModeDocument = {
  navigation?: ProductNavigation | null;
};

type CommandChoice = {
  key: string;
  label: string;
  caption: string;
  icon: GlyphName;
  route?: RouteItem;
  result?: SearchResultItem;
};

type CommandGroup = {
  key: string;
  label: string;
  truncated: boolean;
  choices: CommandChoice[];
};

const routeGroups: Array<{ label: string; items: RouteItem[] }> = [
  { label: "Civic Atlas", items: [
    { path: "world", label: "City", caption: "Explore places, recorded days, and evidence", icon: "street" },
    { path: "season", label: "Season Broadcast", caption: "Live AgentsCity dossiers & leaderboard", icon: "world" },
    { path: "people", label: "People", caption: "Living Agents, projects, and evidence", icon: "people" },
    { path: "commons", label: "Commons", caption: "The public information economy", icon: "commons" },
    { path: "investigations", label: "Evidence Lab", caption: "Trace cause and inspect proof", icon: "investigations" },
  ] },
  { label: "Deep dives", items: [
    { path: "economy", label: "Economy", caption: "Macroeconomic overview and municipal balances", icon: "markets" },
    { path: "organizations", label: "Institutions", caption: "Firms and public organizations", icon: "organizations" },
    { path: "markets", label: "Markets", caption: "Goods, capital, and prices", icon: "markets" },
    { path: "politics-law", label: "Politics & Law", caption: "Power and public rules", icon: "politics" },
    { path: "news-communications", label: "Communications", caption: "Authorized information flow", icon: "communications" },
  ] },
  { label: "Research & operations", items: [
    { path: "experiments", label: "Experiments", caption: "Fork and compare worlds", icon: "experiments" },
    { path: "counterfactual-studio", label: "Counterfactual Studio", caption: "Run deterministic what-if interventions", icon: "experiments" },
    { path: "multiverse", label: "Multiverse", caption: "Compare forked city outcomes and entity fates", icon: "world" },
    { path: "operations", label: "Operations", caption: "Oracle telemetry, run diagnostics, and shocks", icon: "panel" },
  ] },
];

const routes = routeGroups.flatMap(group => group.items.map(item => ({ ...item, group: group.label })));

const entityGroupOrder: Array<{
  kind: SearchResultKind;
  label: string;
  icon: GlyphName;
}> = [
  { kind: "agent", label: "People", icon: "people" },
  { kind: "firm", label: "Institutions", icon: "organizations" },
  { kind: "event", label: "Events", icon: "investigations" },
  { kind: "communication_thread", label: "Public Communications", icon: "communications" },
];

function Glyph({ name }: { name: GlyphName }) {
  let paths;
  switch (name) {
    case "overview": paths = <><rect x="3" y="3" width="7" height="7" rx="2" /><rect x="14" y="3" width="7" height="7" rx="2" /><rect x="3" y="14" width="7" height="7" rx="2" /><path d="M14 17.5h7M17.5 14v7" /></>; break;
    case "world": paths = <><circle cx="12" cy="12" r="9" /><path d="M3.5 9h17M3.5 15h17M12 3c2.2 2.5 3.3 5.5 3.3 9S14.2 18.5 12 21M12 3C9.8 5.5 8.7 8.5 8.7 12s1.1 6.5 3.3 9" /></>; break;
    case "people": paths = <><circle cx="9" cy="8" r="3" /><circle cx="17" cy="9" r="2.5" /><path d="M3.5 20c.4-4 2.2-6 5.5-6s5.1 2 5.5 6M14 15.5c.8-.7 1.8-1 3-1 2.4 0 3.7 1.5 4 4.5" /></>; break;
    case "organizations": paths = <><path d="M4 21V6l8-3 8 3v15M8 8h2M14 8h2M8 12h2M14 12h2M8 16h2M14 16h2M10 21v-3h4v3" /></>; break;
    case "markets": paths = <><path d="M4 20V10M10 20V4M16 20v-7M22 20V7M2 20h21" /></>; break;
    case "politics": paths = <><path d="M12 3v18M5 6h14M7 6l-4 8h8L7 6ZM17 6l-4 8h8l-4-8ZM8 21h8" /></>; break;
    case "communications": paths = <><path d="M4 5h16v11H9l-5 4V5Z" /><path d="M8 9h8M8 12h5" /></>; break;
    case "commons": paths = <><circle cx="12" cy="5" r="2.5" /><circle cx="5" cy="17" r="2.5" /><circle cx="19" cy="17" r="2.5" /><path d="m10.8 7.2-4.6 7.6M13.2 7.2l4.6 7.6M7.5 17h9" /></>; break;
    case "investigations": paths = <><circle cx="10.5" cy="10.5" r="6.5" /><path d="m15.5 15.5 5 5M8 10.5h5M10.5 8v5" /></>; break;
    case "experiments": paths = <><path d="M9 3h6M10 3v6l-6 10a1.4 1.4 0 0 0 1.2 2h13.6a1.4 1.4 0 0 0 1.2-2L14 9V3" /><path d="M7.5 15h9" /></>; break;
    case "street": paths = <><path d="M3 20h18M6 20V9l4-3v14M14 20V4l4 3v13" /><circle cx="8" cy="12.5" r=".6" /><circle cx="16" cy="11" r=".6" /></>; break;
    case "panel": paths = <><rect x="3" y="4" width="18" height="16" rx="2" /><path d="M9 4v16M5.5 8h1M5.5 12h1" /></>; break;
    case "menu": paths = <><path d="M4 7h16M4 12h16M4 17h16" /></>; break;
    case "close": paths = <><path d="M6 6l12 12M18 6 6 18" /></>; break;
    default: paths = <><circle cx="10.5" cy="10.5" r="6.5" /><path d="m15.5 15.5 5 5" /></>;
  }
  return <svg className="world-os-glyph" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{paths}</svg>;
}

export function WorkspaceShell() {
  const hostedSession = useHostedSession();
  const hosted = Boolean(hostedSession);
  const canControl = !hosted || hostedSession?.role === "admin";
  const { theme, toggleTheme } = useTheme();
  const { runId: routeRunId } = useParams();
  const location = useLocation();
  const navigate = useNavigate();
  const [search, setSearch] = useSearchParams();
  const observerState = useMemo(() => parseObserverViewState(search), [search]);
  const tick = observerState.tick;
  const transport = useProjectionSocket(tick !== "live", tick === "live") as ProjectionTransport;
  const modeQuery = useQuery({
    queryKey: ["world-os", "mode"],
    queryFn: () => workspaceApi<ModeDocument>("/api/v2/mode"),
    staleTime: Infinity,
    retry: false,
  });
  /*
   * Bare `/commons` carries no `:runId`. The run is still knowable: the mode
   * document's navigation block names it, and so does the server hello on the
   * projection socket. Until one of them has answered there is no run id at all,
   * and the header must say so rather than link to a made-up "run".
   */
  const runId = routeRunId
    ?? modeQuery.data?.navigation?.run_id
    ?? transport.runId
    ?? null;
  const [commandOpen, setCommandOpen] = useState(false);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [commandQuery, setCommandQuery] = useState("");
  const [debouncedCommandQuery, setDebouncedCommandQuery] = useState("");
  const [activeCommandIndex, setActiveCommandIndex] = useState(0);
  const [draftTick, setDraftTick] = useState(tick === "live" ? "" : tick);
  const commandInput = useRef<HTMLInputElement>(null);
  const commandTrigger = useRef<HTMLButtonElement>(null);
  const commandReturnFocus = useRef<HTMLElement | null>(null);
  const activeSegment = workspaceRouteSegment(location.pathname);
  const activeRoute = routes.find(route => route.path === activeSegment) || routes[0];
  const normalizedCommandQuery = commandQuery.trim().toLowerCase();
  const filteredRoutes = useMemo(() => routes.filter(route =>
    (route.label + " " + route.caption).toLowerCase().includes(normalizedCommandQuery),
  ), [normalizedCommandQuery]);

  useEffect(() => {
    setMobileMenuOpen(false);
  }, [location.pathname, location.search]);

  useEffect(() => {
    if (!mobileMenuOpen) return;
    const onEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") setMobileMenuOpen(false);
    };
    window.addEventListener("keydown", onEscape);
    return () => window.removeEventListener("keydown", onEscape);
  }, [mobileMenuOpen]);

  useEffect(() => {
    if (normalizedCommandQuery.length < 2) {
      setDebouncedCommandQuery("");
      return;
    }
    const timer = window.setTimeout(
      () => setDebouncedCommandQuery(normalizedCommandQuery),
      200,
    );
    return () => window.clearTimeout(timer);
  }, [normalizedCommandQuery]);

  const entitySearch = useQuery({
    queryKey: [
      "world-os", runId ?? "", "search", observerState.fork, tick,
      debouncedCommandQuery, "agent,firm,event,communication_thread",
    ],
    queryFn: ({ signal }) => {
      const params = projectionScopeParams(observerState);
      params.set("q", debouncedCommandQuery);
      params.set("kinds", "agent,firm,event,communication_thread");
      params.set("limit", "8");
      return projectionApi<SearchData>(`/api/v2/search?${params}`, signal);
    },
    enabled: commandOpen && debouncedCommandQuery.length >= 2,
    retry: false,
  });
  const visibleEntitySearch = debouncedCommandQuery === normalizedCommandQuery
    ? entitySearch.data
    : undefined;

  const commandGroups = useMemo<CommandGroup[]>(() => {
    const groups: CommandGroup[] = [];
    if (filteredRoutes.length) {
      groups.push({
        key: "routes",
        label: "Routes",
        truncated: false,
        choices: filteredRoutes.map(route => ({
          key: `route:${route.path}`,
          label: route.label,
          caption: route.caption,
          icon: route.icon,
          route,
        })),
      });
    }
    for (const metadata of entityGroupOrder) {
      const group = visibleEntitySearch?.data.groups.find(item => item.kind === metadata.kind);
      if (!group?.items.length) continue;
      groups.push({
        key: metadata.kind,
        label: metadata.label,
        truncated: group.truncated,
        choices: group.items.map(result => ({
          key: `${result.kind}:${result.id}`,
          label: result.label,
          caption: result.sublabel,
          icon: metadata.icon,
          result,
        })),
      });
    }
    return groups;
  }, [filteredRoutes, visibleEntitySearch]);
  const commandChoices = useMemo(
    () => commandGroups.flatMap(group => group.choices),
    [commandGroups],
  );
  const entityPending = normalizedCommandQuery.length >= 2
    && (debouncedCommandQuery !== normalizedCommandQuery || entitySearch.isFetching);
  const visibleEntityError = debouncedCommandQuery === normalizedCommandQuery
    ? entitySearch.error
    : null;

  const openCommand = useCallback((returnTarget?: HTMLElement | null) => {
    commandReturnFocus.current = returnTarget
      || (document.activeElement instanceof HTMLElement ? document.activeElement : commandTrigger.current);
    setMobileMenuOpen(false);
    setCommandQuery("");
    setDebouncedCommandQuery("");
    setActiveCommandIndex(0);
    setCommandOpen(true);
  }, []);
  const closeCommand = useCallback(() => {
    setCommandOpen(false);
  }, []);
  const commandDialogRef = useModalFocus({
    active: commandOpen,
    initialFocusRef: commandInput,
    returnFocusRef: commandReturnFocus,
    onEscape: closeCommand,
  });

  useEffect(() => setDraftTick(tick === "live" ? "" : tick), [tick]);
  useLayoutEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if ((activeSegment === "world" || activeSegment === "overview") && (event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        if (commandOpen) closeCommand();
        else openCommand();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [activeSegment, closeCommand, commandOpen, openCommand]);
  useEffect(() => {
    setActiveCommandIndex(commandChoices.length ? 0 : -1);
  }, [commandChoices]);

  const workspaceUrl = (path: string) => (runId === null ? null : workspacePath(runId, path, activeSegment === "world" ? cityEvidenceParams(observerState) : search));
  const setTick = (value: string | null) => {
    setSearch(prev => {
      const next = new URLSearchParams(prev);
      if (value) next.set("tick", value); else next.delete("tick");
      return next;
    });
    setMobileMenuOpen(false);
  };
  const submitTick = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const value = draftTick.replace(/\D/g, "");
    if (value) setTick(value);
  };
  const openChoice = (choice: CommandChoice) => {
    const destination = choice.route
      ? workspaceUrl(choice.route.path)
      : choice.result && runId !== null
        ? searchResultPath(runId, choice.result, activeSegment === "world" ? cityEvidenceParams(observerState) : search)
        : null;
    if (!destination) return;
    closeCommand();
    navigate(destination);
  };
  const moveCommandSelection = (direction: number) => {
    if (!commandChoices.length) return;
    setActiveCommandIndex(current => (
      (Math.max(0, current) + direction + commandChoices.length) % commandChoices.length
    ));
  };

  const runLabel = runId ? `Run ${runId}` : "Identifying run…";
  const toolPaths = hosted ? ["commons"] : ["operations", "experiments", "commons", "investigations"];
  const toolLabel = (path: string) => (
    path === "operations"
      ? "Oracle & diagnostics"
      : path === "experiments"
        ? "Research & experiments"
        : path === "commons"
          ? "Public commons"
          : "Evidence search"
  );

  return <div className="world-os-shell city-shell min-h-screen" data-workspace={activeRoute.path}>
    <a href="#workspace-main" className="world-os-skip">Skip to workspace</a>

    <section className="world-os-workbench">
      <header className="world-os-topbar cw-header" inert={activeSegment && activeSegment !== "world" && activeSegment !== "overview" ? true : undefined}>
        <div className="cw-header__left">
          <div className="world-os-context city-brand">
            <img className="cw-header__emblem" src={worldOsEmblem} alt="" />
            <div>
              <p className="world-os-kicker cw-header__kicker">Manyworld</p>
              <h1>City</h1>
              <small className="world-os-run-pill cw-header__run-pill" title={runLabel}>{runId ?? "Identifying run…"}</small>
            </div>
          </div>
          <FreshnessBadge
            transport={transport}
            tick={tick}
            placement="global"
          />
        </div>

        <div id="cw-mobile-drawer" className={`cw-header__drawer${mobileMenuOpen ? " is-open" : ""}`}>
          <div className="cw-header__drawer-run">
            <span>{runLabel}</span>
            <span>Tick {tick}</span>
          </div>

          {runId && tick === "live" && <div className="cw-header__clock">
            <CityRunControls runId={runId} stale={transport.status !== "live"} hosted={hosted} canControl={canControl} />
          </div>}

          <div className="world-os-top-actions cw-header__right">
            <form className="world-os-tick-control" onSubmit={submitTick} aria-label="Simulation tick travel">
              <button type="button" className={tick === "live" ? "active" : ""} onClick={() => setTick(null)} aria-pressed={tick === "live"}>Live</button>
              <label><span className="world-os-visually-hidden">Inspect tick</span><input aria-label="Inspect tick" inputMode="numeric" value={draftTick} onChange={event => setDraftTick(event.target.value.replace(/\D/g, ""))} placeholder="Tick" /></label>
              <button type="submit" aria-label="Go to tick">Go</button>
            </form>

            <div className="cw-header__menus">
              <details className="city-tools-menu">
                <summary>Tools <span className="cw-header__chevron" aria-hidden="true">▾</span></summary>
                <nav aria-label="City tools">
                  {toolPaths.map(path => {
                    const to = workspaceUrl(path);
                    return to
                      ? <Link key={path} to={to} onClick={e => {
                        e.currentTarget.closest("details")?.removeAttribute("open");
                        setMobileMenuOpen(false);
                      }}>{toolLabel(path)}</Link>
                      : null;
                  })}
                </nav>
              </details>
              {!hosted && <CitizenMenu
                runId={runId ?? ""}
                navigation={modeQuery.data?.navigation ?? null}
                variant="connections"
              />}
            </div>
          </div>
        </div>

        <div className="cw-header__pinned">
          <button ref={commandTrigger} className="world-os-command-button" type="button" onClick={event => openCommand(event.currentTarget)} aria-label="Open command menu" aria-haspopup="dialog">
            <Glyph name="search" /><span>Search</span><kbd>Ctrl K</kbd>
          </button>
          <button
            type="button"
            className="cw-theme-toggle"
            onClick={toggleTheme}
            aria-pressed={theme === "dark"}
            aria-label={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"}
            title={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"}
          >
            <span aria-hidden="true">{theme === "dark" ? "☾" : "☀"}</span>
            <span className="cw-theme-toggle__label">{theme === "dark" ? "Dark" : "Light"}</span>
          </button>
          <button
            type="button"
            className="cw-mobile-menu-btn"
            aria-label={mobileMenuOpen ? "Close navigation menu" : "Open navigation menu"}
            aria-expanded={mobileMenuOpen}
            aria-controls="cw-mobile-drawer"
            onClick={() => setMobileMenuOpen(open => !open)}
          >
            <Glyph name={mobileMenuOpen ? "close" : "menu"} />
          </button>
        </div>
      </header>

      {transport.status === "stale" && <p className="world-os-alert" role="alert">
        Live updates are stale. The workspace is refetching the canonical
        projection: {transport.staleReason}.
      </p>}
      <main id="workspace-main" className="world-os-main" tabIndex={-1}>
        <Outlet context={{ tick, forkId: observerState.fork, transport }} />
      </main>
    </section>

    {commandOpen && <div className="world-os-command-backdrop" onMouseDown={event => { if (event.currentTarget === event.target) closeCommand(); }}>
      <section ref={commandDialogRef} className="world-os-command" role="dialog"
        aria-modal="true" aria-labelledby="world-os-command-title" tabIndex={-1}>
        <header><div><p className="world-os-kicker">World OS command</p><h2 id="world-os-command-title">Navigate and inspect</h2></div><button type="button" onClick={closeCommand} aria-label="Close command menu">Esc</button></header>
        <label className="world-os-command-search"><Glyph name="search" /><input
          ref={commandInput}
          value={commandQuery}
          onChange={event => setCommandQuery(event.target.value)}
          onKeyDown={event => {
            if (event.key === "ArrowDown") { event.preventDefault(); moveCommandSelection(1); }
            if (event.key === "ArrowUp") { event.preventDefault(); moveCommandSelection(-1); }
            if (event.key === "Home" && commandChoices.length) { event.preventDefault(); setActiveCommandIndex(0); }
            if (event.key === "End" && commandChoices.length) { event.preventDefault(); setActiveCommandIndex(commandChoices.length - 1); }
            if (event.key === "Enter" && commandChoices[activeCommandIndex]) {
              event.preventDefault();
              openChoice(commandChoices[activeCommandIndex]);
            }
          }}
          placeholder="Search routes, people, firms, events…"
          role="combobox"
          aria-autocomplete="list"
          aria-expanded="true"
          aria-controls="world-os-command-results"
          aria-activedescendant={activeCommandIndex >= 0 ? `world-os-command-option-${activeCommandIndex}` : undefined}
        /></label>
        <div id="world-os-command-results" className="world-os-command-results" role="listbox" aria-busy={entityPending}>
          {commandGroups.map(group => <section className="world-os-command-group" role="group" aria-labelledby={`world-os-command-group-${group.key}`} key={group.key}>
            <header id={`world-os-command-group-${group.key}`}><span>{group.label}</span>{group.truncated && <small>Results capped</small>}</header>
            {group.choices.map(choice => {
              const index = commandChoices.findIndex(item => item.key === choice.key);
              return <button
                id={`world-os-command-option-${index}`}
                type="button"
                role="option"
                aria-selected={activeCommandIndex === index}
                tabIndex={-1}
                className={activeCommandIndex === index ? "active" : ""}
                key={choice.key}
                onMouseEnter={() => setActiveCommandIndex(index)}
                onClick={() => openChoice(choice)}
              >
                <span className="world-os-nav-icon"><Glyph name={choice.icon} /></span>
                <span><strong>{choice.label}</strong><small>{choice.caption}</small></span>
                <span className="world-os-command-arrow" aria-hidden="true">↗</span>
              </button>;
            })}
          </section>)}
          {entityPending && <p className="world-os-command-status" role="status">Searching authorized entities…</p>}
          {visibleEntityError && normalizedCommandQuery.length >= 2 && <p className="world-os-command-error" role="status">Entity search is unavailable. Route navigation remains available.</p>}
          {!entityPending && !commandGroups.length && <p className="world-os-command-empty">No route or authorized entity matches “{commandQuery}”.</p>}
        </div>
        <footer><span><kbd>↑↓</kbd> select</span><span><kbd>Enter</kbd> open</span><span><kbd>Esc</kbd> close</span><span>Tick {tick}</span></footer>
      </section>
    </div>}
  </div>;
}
