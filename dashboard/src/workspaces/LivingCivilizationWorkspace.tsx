import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate, useParams, useSearchParams } from "react-router";
import { workspaceApi } from "../app/api";
import { useHostedSession } from "../app/hostedContext";
import { useTheme } from "../ui/useTheme";
import { useModalFocus } from "../components/useModalFocus";
import { CityDetailPanel } from "../components/CityDetailPanel";
import { usePagination } from "../hooks/usePagination";
import { useWorkspaceOutletContext } from "../components/FreshnessBadge";
import { CivilizationMap, type CivConversation } from "../components/CivilizationMap";
import { CitizenBiographyDrawer } from "../components/CitizenBiographyDrawer";
import {
  TAB_ORDER,
  TERMINAL_STATUSES,
  fmtPauseReason,
  fmtPauseReasonRaw,
  type OverviewResponse,
  type PulseResponse,
  type RunStatusResponse,
  type TabKey,
} from "./livingCivTypes";
import { LivingCivTabs } from "./LivingCivTabs";
import { LivingCivModals } from "./LivingCivModals";
import "../city/city-workspace.css";
import "./living-civilization.css";

export function LivingCivilizationWorkspace({
  panel,
  children,
}: {
  panel?: string;
  children?: ReactNode;
} = {}) {
  const { runId = "" } = useParams();
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const hostedSession = useHostedSession();
  const hosted = Boolean(hostedSession);
  const scopeTenant = hostedSession?.tenant_id ?? "local";
  const scopeRun = hostedSession?.run?.run_id ?? runId;
  const { forkId } = useWorkspaceOutletContext();
  const { theme, toggleTheme } = useTheme();
  const queryClient = useQueryClient();

  const [selectedCityId, setSelectedCityId] = useState<number>(1);
  const [selectedCitizenId, setSelectedCitizenId] = useState<number | null>(() => {
    const raw = searchParams.get("agent");
    if (!raw) return null;
    const parsed = Number(raw);
    return Number.isInteger(parsed) && parsed > 0 ? parsed : null;
  });

  const prevUrlAgentRef = useRef<number | null>(selectedCitizenId);
  useEffect(() => {
    const raw = searchParams.get("agent");
    const parsed = raw ? Number(raw) : NaN;
    const valid = Number.isInteger(parsed) && parsed > 0 ? parsed : null;
    if (valid !== null) {
      setSelectedCitizenId(valid);
    } else if (prevUrlAgentRef.current !== null) {
      setSelectedCitizenId(null);
    }
    prevUrlAgentRef.current = valid;
  }, [searchParams]);

  const closeCitizenDrawer = () => {
    setSelectedCitizenId(null);
    if (searchParams.has("agent")) {
      const next = new URLSearchParams(searchParams);
      next.delete("agent");
      setSearchParams(next, { replace: true });
    }
  };
  const [activeTab, setActiveTab] = useState<TabKey>("comms");
  const [pulseFilter, setPulseFilter] = useState<"all" | "news" | "courts" | "laws">("all");
  const [commFilter, setCommFilter] = useState<"all" | "conversation" | "direct_message">("all");
  const [commQuery, setCommQuery] = useState("");
  const [spotlightConvId, setSpotlightConvId] = useState<string | null>(null);
  const [locateCitizenId, setLocateCitizenId] = useState<number | null>(null);
  const [locateCitizenNonce, setLocateCitizenNonce] = useState(0);
  const [locateConvNonce, setLocateConvNonce] = useState(0);
  const [scrollToConvNonce, setScrollToConvNonce] = useState(0);

  const [citizenQuery, setCitizenQuery] = useState("");
  const [tierFilter, setTierFilter] = useState<string>("all");
  const [activityFilter, setActivityFilter] = useState<string>("all");

  const [forkModalOpen, setForkModalOpen] = useState(false);
  const [modelsModalOpen, setModelsModalOpen] = useState(false);
  const [forkLabel, setForkLabel] = useState("");
  const [forkNotice, setForkNotice] = useState<string | null>(null);
  const [retryNotice, setRetryNotice] = useState<string | null>(null);
  const [copiedPreset, setCopiedPreset] = useState<string | null>(null);
  const [copyErrorPreset, setCopyErrorPreset] = useState<string | null>(null);

  const tabRefs = useRef<Record<TabKey, HTMLButtonElement | null>>({
    comms: null,
    pulse: null,
    economy: null,
    citizens: null,
  });
  const commCardRefs = useRef(new Map<string, HTMLElement>());

  const forkModalRef = useModalFocus({
    active: forkModalOpen,
    onEscape: () => setForkModalOpen(false),
  });
  const modelsModalRef = useModalFocus({
    active: modelsModalOpen,
    onEscape: () => setModelsModalOpen(false),
  });

  // Auto-scroll Comms list to the spotlighted conversation when clicked from the map dock
  // (also handled alongside pagination after filteredComms is derived below)

  const backgroundPaused = Boolean(panel);
  const runStatus = useQuery({
    queryKey: ["city-run-status", runId],
    queryFn: ({ signal }) => workspaceApi<RunStatusResponse>("/api/run/status", { signal }),
    staleTime: 900,
    refetchInterval: backgroundPaused ? false : 2000,
    retry: false,
  });

  const overview = useQuery({
    queryKey: ["living-civ", "overview", scopeTenant, scopeRun],
    queryFn: ({ signal }) => workspaceApi<OverviewResponse>("/api/v2/civilization/overview", { signal }),
    refetchInterval: query => (
      backgroundPaused || TERMINAL_STATUSES.has(String(query.state.data?.meta.status || "").toLowerCase()) ? false : 4000
    ),
    retry: false,
  });

  const isTerminal = TERMINAL_STATUSES.has(String(overview.data?.meta.status || "").toLowerCase());

  const pulse = useQuery({
    queryKey: ["living-civ", "pulse", scopeTenant, scopeRun],
    queryFn: ({ signal }) => workspaceApi<PulseResponse>("/api/v2/civilization/pulse", { signal }),
    refetchInterval: backgroundPaused || isTerminal ? false : 4000,
    retry: false,
  });

  const rawPauseReason = runStatus.data?.pause_reason ?? overview.data?.meta.pause_reason;
  const activePauseText = fmtPauseReason(rawPauseReason);
  const activePauseTitle = fmtPauseReasonRaw(rawPauseReason);

  const operatorSession = useQuery({
    queryKey: ["living-civ", "operator-session"],
    queryFn: ({ signal }) => workspaceApi<{ csrf_token: string }>("/api/v2/operator/session", { signal }),
    enabled: !hosted && (forkModalOpen || Boolean(activePauseText)),
    retry: false,
  });

  const retryMutation = useMutation({
    mutationFn: async () => {
      let token = operatorSession.data?.csrf_token;
      if (!token) {
        const session = await workspaceApi<{ csrf_token?: string }>("/api/v2/operator/session");
        token = session?.csrf_token;
      }
      if (!token) throw new Error("Operator session token unavailable.");
      return workspaceApi<{ status: string; cleared_failed_calls?: number }>("/api/run/retry-failed", {
        method: "POST",
        headers: { "X-CSRF-Token": token },
      });
    },
    onSuccess: res => {
      const n = res.cleared_failed_calls ?? 0;
      if (res.status === "limit_reached") {
        setRetryNotice("Simulation already reached its served tick limit; no calls were cleared.");
      } else if (res.status === "already_running") {
        setRetryNotice("Simulation is already running.");
      } else {
        setRetryNotice(`Invalidated ${n} failed call${n === 1 ? "" : "s"} for retry and resumed simulation.`);
      }
      queryClient.invalidateQueries({ queryKey: ["living-civ"] });
      queryClient.invalidateQueries({ queryKey: ["city-run-status", runId] });
    },
    onError: err => {
      setRetryNotice(err instanceof Error ? err.message : "Could not retry failed calls.");
    },
  });

  const targetRunId = runId || overview.data?.meta.run_id || "";
  const servedRunMatches = Boolean(targetRunId) && runStatus.data?.run_id === targetRunId;

  const forkMutation = useMutation({
    mutationFn: async () => {
      if (!runStatus.data?.run_id) {
        throw new Error("Current served run status is still loading.");
      }
      if (!targetRunId || runStatus.data.run_id !== targetRunId) {
        throw new Error("Forking is only available for the currently served run.");
      }
      const token = operatorSession.data?.csrf_token;
      if (!token) throw new Error("Operator session token unavailable.");
      const tickNow = Math.max(runStatus.data?.tick ?? -1, overview.data?.meta.tick ?? -1, 0);
      return workspaceApi<{ branch?: { run_id?: string } }>(
        "/api/v2/operator/branches/fork",
        {
          method: "POST",
          headers: { "X-CSRF-Token": token },
          body: JSON.stringify({
            source_run_id: targetRunId,
            fork_tick: tickNow,
            label: forkLabel.trim() || `Timeline Fork @ Day ${tickNow}`,
            advance_ticks: 3,
            create_control: true,
          }),
        },
      );
    },
    onSuccess: data => {
      const branchId = data?.branch?.run_id || "branch";
      setForkNotice(`Forked timeline ${branchId} with paired control. Open Multiverse Diff to compare.`);
      setForkLabel("");
      queryClient.invalidateQueries({ queryKey: ["world-os"] });
    },
    onError: err => {
      setForkNotice(err instanceof Error ? err.message : "Could not fork timeline (pause live run first).");
    },
  });

  const data = overview.data;
  const pulseData = pulse.data;
  const syncedTick = Math.max(runStatus.data?.tick ?? -1, data?.meta.tick ?? -1, 0);
  const routedModels = data?.meta.routed_models || { local: "local", flash: "flash", premium: "premium" };
  const duplicateTierModels = new Set([routedModels.local, routedModels.flash, routedModels.premium]).size < 3;
  const tierDisplayName = (tier: string, fallback?: string) => {
    const model = routedModels[tier] || fallback || tier;
    if (!duplicateTierModels) return model;
    const cap = tier.charAt(0).toUpperCase() + tier.slice(1);
    return `${cap} · ${model}`;
  };

  const effectiveCityId = useMemo(() => {
    if (!data?.cities.length) return 1;
    return data.cities.some(c => c.id === selectedCityId) ? selectedCityId : data.cities[0].id;
  }, [data?.cities, selectedCityId]);

  const allComms = useMemo<CivConversation[]>(() => {
    if (pulseData?.communications?.length) return pulseData.communications;
    return data?.active_conversations || [];
  }, [pulseData?.communications, data?.active_conversations]);

  const mapConversations = useMemo<CivConversation[]>(() => {
    const base = data?.active_conversations?.length
      ? data.active_conversations
      : allComms.slice(0, 12);
    if (spotlightConvId && !base.some(c => c.id === spotlightConvId)) {
      const selected = allComms.find(c => c.id === spotlightConvId);
      if (selected) return [selected, ...base];
    }
    return base;
  }, [data?.active_conversations, allComms, spotlightConvId]);

  const filteredComms = useMemo(() => {
    const q = commQuery.trim().toLowerCase();
    return allComms.filter(item => {
      if (commFilter !== "all" && item.source !== commFilter) return false;
      if (!q) return true;
      return (
        item.topic.toLowerCase().includes(q)
        || item.excerpt.toLowerCase().includes(q)
        || item.participants.some(p =>
          p.name.toLowerCase().includes(q)
          || (p.model || "").toLowerCase().includes(q)
          || (p.cohort || "").toLowerCase().includes(q)
        )
        || item.turns.some(t => t.text.toLowerCase().includes(q) || (t.model || "").toLowerCase().includes(q))
      );
    });
  }, [allComms, commFilter, commQuery]);

  const filteredCitizens = useMemo(() => {
    const list = data?.citizens || [];
    const q = citizenQuery.trim().toLowerCase();
    return list.filter(c => {
      if (tierFilter.startsWith("cohort:")) {
        const wanted = tierFilter.slice(7);
        const cohortModel = data?.model_cohorts?.find(m => m.name === wanted)?.model;
        if ((c.model_cohort || "") !== wanted && (!cohortModel || c.assigned_model !== cohortModel)) return false;
      } else if (tierFilter !== "all" && c.model_tier !== tierFilter) {
        return false;
      }
      if (activityFilter !== "all" && (c.activity_state || "commons") !== activityFilter) return false;
      if (!q) return true;
      return (
        c.name.toLowerCase().includes(q)
        || c.occupation.toLowerCase().includes(q)
        || (c.employer_name || "").toLowerCase().includes(q)
        || c.city_name.toLowerCase().includes(q)
        || (c.assigned_model || "").toLowerCase().includes(q)
        || (c.model_cohort || "").toLowerCase().includes(q)
      );
    });
  }, [data?.citizens, citizenQuery, tierFilter, activityFilter]);

  const commsPagination = usePagination(filteredComms, 25, `${commFilter}|${commQuery}`);
  const citizensPagination = usePagination(
    filteredCitizens,
    40,
    `${citizenQuery}|${tierFilter}|${activityFilter}`,
  );
  const filteredCommsRef = useRef(filteredComms);
  filteredCommsRef.current = filteredComms;
  const lastHandledScrollNonceRef = useRef(0);
  const scrollTimerRef = useRef<number | null>(null);

  useEffect(() => () => {
    if (scrollTimerRef.current !== null) window.clearTimeout(scrollTimerRef.current);
  }, []);

  useEffect(() => {
    if (!panel) return;
    setForkModalOpen(false);
    setModelsModalOpen(false);
  }, [panel]);

  useEffect(() => {
    if (!scrollToConvNonce || scrollToConvNonce === lastHandledScrollNonceRef.current) return;
    if (!spotlightConvId || activeTab !== "comms") return;
    lastHandledScrollNonceRef.current = scrollToConvNonce;
    const idx = filteredCommsRef.current.findIndex(c => c.id === spotlightConvId);
    if (idx >= 0) {
      commsPagination.setPage(Math.floor(idx / commsPagination.pageSize));
    }
    const reducedMotion = typeof window !== "undefined"
      && Boolean(window.matchMedia?.("(prefers-reduced-motion: reduce)").matches);
    if (scrollTimerRef.current !== null) window.clearTimeout(scrollTimerRef.current);
    scrollTimerRef.current = window.setTimeout(() => {
      scrollTimerRef.current = null;
      commCardRefs.current.get(spotlightConvId)?.scrollIntoView({
        behavior: reducedMotion ? "auto" : "smooth",
        block: "nearest",
      });
    }, 40);
  }, [scrollToConvNonce, spotlightConvId, activeTab, commsPagination.pageSize, commsPagination.setPage]);

  const maxCohortWealth = useMemo(() => {
    const rows = (data?.model_cohorts?.length || 0) > 0
      ? data!.model_cohorts!
      : (data?.model_iq_leaderboard || []);
    return Math.max(1, ...rows.map(r => r.avg_net_worth_cents ?? 0));
  }, [data?.model_cohorts, data?.model_iq_leaderboard]);
  const maxCohortDegrees = useMemo(() => {
    const rows = (data?.model_cohorts?.length || 0) > 0
      ? data!.model_cohorts!
      : (data?.model_iq_leaderboard || []);
    return Math.max(1, ...rows.map(r => r.degrees_earned));
  }, [data?.model_cohorts, data?.model_iq_leaderboard]);

  const handleLocateCitizen = (agentId: number) => {
    const citizen = data?.citizens.find(c => c.id === agentId);
    if (citizen?.region_id != null && citizen.region_id !== selectedCityId) {
      setSelectedCityId(citizen.region_id);
    }
    setLocateCitizenId(agentId);
    setLocateCitizenNonce(n => n + 1);
  };

  const handleLocateConversation = (conv: CivConversation) => {
    const participantCityId = conv.participants
      .map(p => data?.citizens.find(c => c.id === p.id)?.region_id)
      .find((cid): cid is number => cid != null);
    if (participantCityId != null && participantCityId !== selectedCityId) {
      setSelectedCityId(participantCityId);
    }
    setSpotlightConvId(conv.id);
    setLocateConvNonce(n => n + 1);
  };

  const handleOpenCommInConsole = (convId: string) => {
    setSpotlightConvId(convId);
    setActiveTab("comms");
    setCommFilter("all");
    setCommQuery("");
    setScrollToConvNonce(n => n + 1);
  };

  const onTabKeyDown = (e: React.KeyboardEvent<HTMLButtonElement>, current: TabKey) => {
    const idx = TAB_ORDER.indexOf(current);
    let nextIdx = idx;
    if (e.key === "ArrowRight") nextIdx = (idx + 1) % TAB_ORDER.length;
    else if (e.key === "ArrowLeft") nextIdx = (idx - 1 + TAB_ORDER.length) % TAB_ORDER.length;
    else if (e.key === "Home") nextIdx = 0;
    else if (e.key === "End") nextIdx = TAB_ORDER.length - 1;
    else return;
    e.preventDefault();
    const target = TAB_ORDER[nextIdx];
    setActiveTab(target);
    tabRefs.current[target]?.focus();
  };

  const effectiveRunId = runId || data?.meta.run_id || "run";
  const totalCommsCount = (data?.meta.total_conversations ?? 0) + (data?.meta.total_direct_messages ?? 0);
  const listedCount = data?.stock_market.filter(s => s.status === "listed").length ?? 0;
  const canRetryRun =
    !hosted &&
    (!runStatus.data?.run_id || runStatus.data.run_id === effectiveRunId) &&
    !runStatus.data?.running;
  const closePanel = () => {
    const preserved = new URLSearchParams();
    const tickParam = (searchParams.get("tick") || "").trim();
    const forkParam = (searchParams.get("fork") || "").trim();
    if (tickParam && tickParam !== "live") preserved.set("tick", tickParam);
    if (forkParam) preserved.set("fork", forkParam);
    const qs = preserved.toString();
    const target = qs && !hosted
      ? `/runs/${encodeURIComponent(effectiveRunId)}/world?${qs}`
      : `/runs/${encodeURIComponent(effectiveRunId)}/civilization`;
    navigate(target, { flushSync: true });
  };

  return (
    <div className="lc-workspace" role="region" aria-label="Living Civilization Observatory">
      <div inert={panel ? true : undefined} aria-hidden={panel ? true : undefined}>
      {/* Slim Unified Vitals & Actions Strip (replaces bulky double header + 5 tall KPI cards!) */}
      <header className="lc-slim-bar">
        <div className="lc-slim-left">
          <h1 className="world-os-visually-hidden">
            {data?.cities[0]?.name || "Foundersburg"} Observatory
          </h1>
          <span
            className={`lc-ledger-dot ${data?.meta.ledger_conserved === false ? "is-drift" : ""}`}
            role="img"
            title={data?.meta.ledger_conserved === false ? "Ledger Drift Detected" : "Ledger Conserved (0 drift)"}
            aria-label={data?.meta.ledger_conserved === false ? "Ledger Drift" : "Ledger OK"}
          />

          <nav className="lc-vitals-strip" aria-label="Jump to civilization metrics">
            <button type="button" className="lc-vital-pill" onClick={() => setActiveTab("citizens")}>
              <strong>{data?.meta.living_citizens ?? "—"}</strong> citizens
            </button>
            <button type="button" className="lc-vital-pill" onClick={() => setActiveTab("comms")}>
              <strong>{totalCommsCount || allComms.length || "—"}</strong> comms
            </button>
            <button type="button" className="lc-vital-pill" onClick={() => setActiveTab("economy")}>
              <strong>{data?.meta.firms_count ?? "—"}</strong> firms ({listedCount} IPO)
            </button>
            <button type="button" className="lc-vital-pill" onClick={() => { setActiveTab("pulse"); setPulseFilter("courts"); }}>
              <strong>{data ? `${data.meta.open_court_cases}` : "—"}</strong> cases · <strong>{data?.meta.enacted_bills ?? "—"}</strong> enacted
            </button>
            <span className="lc-vital-pill lc-vital-pill--static">
              <strong>{data?.meta.total_spend_usd != null ? `$${data.meta.total_spend_usd.toFixed(2)}` : "—"}</strong> · {syncedTick}d
            </span>
          </nav>
        </div>

        <div className="lc-slim-actions">
          {!hosted && (
            <>
              <button type="button" className="lc-chip-btn" onClick={() => setModelsModalOpen(true)}>
                Models
              </button>
              <button type="button" className="lc-chip-btn is-on" onClick={() => setForkModalOpen(true)}>
                Fork
              </button>
            </>
          )}
          <button
            type="button"
            className="lc-chip-btn"
            onClick={toggleTheme}
            aria-label={`${theme === "dark" ? "Light Mode" : "Dark Mode"} — switch color theme`}
          >
            {theme === "dark" ? "Light Mode" : "Dark Mode"}
          </button>
        </div>
      </header>

      {/* Pause Reason Alert Banner with 1-Click Recovery */}
      {activePauseText && (
        <div className="lc-alert-bar" role="alert">
          <div title={activePauseTitle || undefined} style={{ minWidth: 0 }}>
            <strong>Simulation Paused:</strong> {activePauseText}
            {retryNotice && <span style={{ marginLeft: 10 }}>({retryNotice})</span>}
          </div>
          {!hosted && (
            <button
              type="button"
              className="lc-btn lc-btn--primary"
              disabled={retryMutation.isPending || !canRetryRun}
              title={!canRetryRun ? "Retry is only available for the currently served paused run." : undefined}
              onClick={() => {
                if (canRetryRun) retryMutation.mutate();
              }}
            >
              {retryMutation.isPending ? "Retrying…" : "Retry Failed & Resume"}
            </button>
          )}
        </div>
      )}

      {overview.isError && (
        <p className="lc-empty" role="alert">
          {hosted
            ? "Could not load civilization overview. Please refresh or try again shortly."
            : "Could not load civilization overview. Make sure the local server is running."}
        </p>
      )}

      {/* Main Split Stage filling 1440×900 above the fold! */}
      <div className="lc-stage">
        <CivilizationMap
          cities={data?.cities || []}
          corridors={data?.corridors || []}
          buildings={data?.buildings || []}
          citizens={data?.citizens || []}
          conversations={mapConversations}
          routedModels={routedModels}
          modelCohorts={data?.model_cohorts}
          selectedCityId={effectiveCityId}
          onSelectCity={setSelectedCityId}
          selectedCitizenId={selectedCitizenId}
          locateCitizenId={locateCitizenId}
          onSelectCitizen={setSelectedCitizenId}
          spotlightConvId={spotlightConvId}
          onSpotlightConv={setSpotlightConvId}
          onOpenCommInConsole={handleOpenCommInConsole}
          locateCitizenNonce={locateCitizenNonce}
          locateConvNonce={locateConvNonce}
          paused={backgroundPaused || forkModalOpen || modelsModalOpen}
          theme={theme}
        />

        <section className="lc-panel lc-console-panel" aria-labelledby="lc-console-heading">
          <h2 id="lc-console-heading" className="world-os-visually-hidden">Observatory Console</h2>
          <header className="lc-panel-head">
            <div className="lc-segmented lc-tabs-row" role="tablist" aria-label="Observatory panels">
              <button
                ref={el => { tabRefs.current.comms = el; }}
                id="lc-tab-comms"
                type="button"
                role="tab"
                className="lc-seg-btn"
                aria-selected={activeTab === "comms"}
                aria-controls="lc-panel-comms"
                tabIndex={activeTab === "comms" ? 0 : -1}
                onKeyDown={e => onTabKeyDown(e, "comms")}
                onClick={() => setActiveTab("comms")}
              >
                Comms ({allComms.length})
              </button>
              <button
                ref={el => { tabRefs.current.pulse = el; }}
                id="lc-tab-pulse"
                type="button"
                role="tab"
                className="lc-seg-btn"
                aria-selected={activeTab === "pulse"}
                aria-controls="lc-panel-pulse"
                tabIndex={activeTab === "pulse" ? 0 : -1}
                onKeyDown={e => onTabKeyDown(e, "pulse")}
                onClick={() => setActiveTab("pulse")}
              >
                City Pulse
              </button>
              <button
                ref={el => { tabRefs.current.economy = el; }}
                id="lc-tab-economy"
                type="button"
                role="tab"
                className="lc-seg-btn"
                aria-selected={activeTab === "economy"}
                aria-controls="lc-panel-economy"
                tabIndex={activeTab === "economy" ? 0 : -1}
                onKeyDown={e => onTabKeyDown(e, "economy")}
                onClick={() => setActiveTab("economy")}
              >
                Economy &amp; IQ
              </button>
              <button
                ref={el => { tabRefs.current.citizens = el; }}
                id="lc-tab-citizens"
                type="button"
                role="tab"
                className="lc-seg-btn"
                aria-selected={activeTab === "citizens"}
                aria-controls="lc-panel-citizens"
                tabIndex={activeTab === "citizens" ? 0 : -1}
                onKeyDown={e => onTabKeyDown(e, "citizens")}
                onClick={() => setActiveTab("citizens")}
              >
                Citizens ({data?.citizens.length ?? 0})
              </button>
            </div>
          </header>

          <LivingCivTabs
            activeTab={activeTab}
            data={data}
            pulseData={pulseData}
            commQuery={commQuery}
            setCommQuery={setCommQuery}
            commFilter={commFilter}
            setCommFilter={setCommFilter}
            totalCommsCount={totalCommsCount}
            allCommsCount={allComms.length}
            filteredCommsCount={filteredComms.length}
            commsPagination={commsPagination}
            spotlightConvId={spotlightConvId}
            commCardRefs={commCardRefs}
            onLocateConversation={handleLocateConversation}
            onSelectCitizen={setSelectedCitizenId}
            pulseFilter={pulseFilter}
            setPulseFilter={setPulseFilter}
            maxCohortWealth={maxCohortWealth}
            maxCohortDegrees={maxCohortDegrees}
            tierDisplayName={tierDisplayName}
            routedModels={routedModels}
            citizenQuery={citizenQuery}
            setCitizenQuery={setCitizenQuery}
            tierFilter={tierFilter}
            setTierFilter={setTierFilter}
            activityFilter={activityFilter}
            setActivityFilter={setActivityFilter}
            citizensPagination={citizensPagination}
            onLocateCitizen={handleLocateCitizen}
          />
        </section>
      </div>

      <LivingCivModals
        forkModalOpen={forkModalOpen}
        onCloseForkModal={() => setForkModalOpen(false)}
        forkModalRef={forkModalRef}
        syncedTick={syncedTick}
        forkLabel={forkLabel}
        setForkLabel={setForkLabel}
        forkNotice={forkNotice}
        effectiveRunId={effectiveRunId}
        forkPending={forkMutation.isPending}
        hasCsrfToken={Boolean(operatorSession.data?.csrf_token)}
        servedRunMatches={servedRunMatches}
        onCreateFork={() => forkMutation.mutate()}
        modelsModalOpen={modelsModalOpen}
        onCloseModelsModal={() => {
          setModelsModalOpen(false);
          setCopiedPreset(null);
          setCopyErrorPreset(null);
        }}
        modelsModalRef={modelsModalRef}
        presets={data?.meta.presets || []}
        copiedPreset={copiedPreset}
        setCopiedPreset={setCopiedPreset}
        copyErrorPreset={copyErrorPreset}
        setCopyErrorPreset={setCopyErrorPreset}
      />

      {/* Slide-Over Citizen Biography Drawer */}
      <CitizenBiographyDrawer
        agentId={selectedCitizenId}
        onClose={closeCitizenDrawer}
        onLocateCitizen={handleLocateCitizen}
        onSelectCitizen={setSelectedCitizenId}
        routedModels={routedModels}
        runId={effectiveRunId}
        asOfTick={syncedTick}
        fork={forkId ?? null}
      />
      </div>
      {panel && <CityDetailPanel title={panel} onClose={closePanel}>{children}</CityDetailPanel>}
    </div>
  );
}
