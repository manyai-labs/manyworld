import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useParams } from "react-router";
import { workspaceApi } from "../app/api";
import { useHostedSession } from "../app/hostedContext";
import { useTheme } from "../ui/useTheme";
import {
  CivilizationMap,
  type CivBuilding,
  type CivCitizen,
  type CivCity,
  type CivCorridor,
} from "../components/CivilizationMap";
import { CitizenBiographyDrawer } from "../components/CitizenBiographyDrawer";
import "./living-civilization.css";

type ModelTierRow = {
  tier: "local" | "flash" | "premium";
  label: string;
  citizens_total: number;
  citizens_living: number;
  survival_rate: number;
  avg_cash_cents: number;
  avg_net_worth_cents: number;
  median_net_worth_cents: number;
  firms_founded: number;
  degrees_earned: number;
  court_wins: number;
  court_cases: number;
  court_win_rate: number;
  legislator_seats: number;
};

type StockRow = {
  id: number;
  name: string;
  sector: string;
  status: string;
  city_name: string;
  last_price_cents: number | null;
  market_cap_cents: number | null;
  priced?: boolean;
  employees: number;
};

type UniversityRow = {
  program_id: number;
  name: string;
  major: string;
  seats: number;
  enrolled: number;
  graduates: number;
  tuition_cents: number;
  scholarship_remaining_cents: number;
};

type OverviewResponse = {
  meta: {
    run_id: string;
    tick: number;
    status: string;
    semantics_version: number;
    living_citizens: number;
    cities_count: number;
    corridors_count: number;
    firms_count: number;
    hospitals_count: number;
    universities_count: number;
    open_court_cases: number;
    enacted_bills: number;
    ledger_conserved: boolean;
    grand_sum_cents: number;
  };
  cities: CivCity[];
  corridors: CivCorridor[];
  buildings: CivBuilding[];
  citizens: CivCitizen[];
  model_iq_leaderboard: ModelTierRow[];
  stock_market: StockRow[];
  universities: UniversityRow[];
};

type PulseResponse = {
  tick: number;
  articles: Array<{
    id: number;
    tick: number;
    outlet_name: string;
    headline: string;
    body: string;
    beat: string;
    distortion_score: number;
    source_event_ids: number[];
  }>;
  trials: Array<{
    id: number;
    claim_type: string;
    status: string;
    outcome: string | null;
    rationale_summary: string | null;
    transcript: Array<{
      turn_index: number;
      role: string;
      speaker_name: string;
      argument_text: string;
    }>;
  }>;
  precedents: Array<{
    id: number;
    matter_id: number;
    claim_type: string;
    outcome: string;
    remedy_type: string;
    holding_summary: string;
    judge_name: string | null;
    decided_tick: number;
  }>;
  legislators: Array<{
    id: number;
    agent_id: number;
    name: string;
    kind: string;
    chamber: string;
    seat_number: number;
    party_name: string;
  }>;
  bills: Array<{
    id: number;
    title: string;
    status: string;
    policy_changes: Record<string, unknown>;
  }>;
  promises: Array<{
    id: number;
    agent_id: number;
    agent_name: string;
    target_rule: string;
    direction: string;
    summary: string;
    status: string;
    promised_tick: number;
  }>;
};

const TERMINAL_STATUSES = new Set(["completed", "failed", "finished", "halted", "stopped"]);

function fmtUsd(cents: number): string {
  return `$${(cents / 100).toLocaleString("en-US", { minimumFractionDigits: 0, maximumFractionDigits: 0 })}`;
}

export function LivingCivilizationWorkspace() {
  const { runId = "" } = useParams();
  const hosted = Boolean(useHostedSession());
  const { theme, toggleTheme } = useTheme();
  const queryClient = useQueryClient();

  const [selectedCityId, setSelectedCityId] = useState<number>(1);
  const [selectedCitizenId, setSelectedCitizenId] = useState<number | null>(null);
  const [activeTab, setActiveTab] = useState<"pulse" | "economy" | "citizens">("pulse");
  const [citizenQuery, setCitizenQuery] = useState("");
  const [tierFilter, setTierFilter] = useState<"all" | "local" | "flash" | "premium">("all");
  const [forkLabel, setForkLabel] = useState("");
  const [forkNotice, setForkNotice] = useState<string | null>(null);

  const overview = useQuery({
    queryKey: ["living-civ", "overview", runId],
    queryFn: ({ signal }) => workspaceApi<OverviewResponse>("/api/v2/civilization/overview", { signal }),
    refetchInterval: query => (
      TERMINAL_STATUSES.has(String(query.state.data?.meta.status || "").toLowerCase()) ? false : 4000
    ),
    retry: false,
  });

  const isTerminal = TERMINAL_STATUSES.has(String(overview.data?.meta.status || "").toLowerCase());

  const pulse = useQuery({
    queryKey: ["living-civ", "pulse", runId],
    queryFn: ({ signal }) => workspaceApi<PulseResponse>("/api/v2/civilization/pulse", { signal }),
    refetchInterval: isTerminal ? false : 4000,
    retry: false,
  });

  const operatorSession = useQuery({
    queryKey: ["living-civ", "operator-session"],
    queryFn: ({ signal }) => workspaceApi<{ csrf_token: string }>("/api/v2/operator/session", { signal }),
    enabled: !hosted,
    retry: false,
  });

  const forkMutation = useMutation({
    mutationFn: async () => {
      const token = operatorSession.data?.csrf_token;
      if (!token) throw new Error("Operator session token unavailable.");
      const tickNow = overview.data?.meta.tick ?? 0;
      return workspaceApi<{ branch?: { run_id?: string }; control_branch?: { run_id?: string } }>(
        "/api/v2/operator/branches/fork",
        {
          method: "POST",
          headers: { "X-CSRF-Token": token },
          body: JSON.stringify({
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
      setForkNotice(`Forked timeline ${branchId} with paired control. Open Multiverse to inspect the A/B diff.`);
      setForkLabel("");
      queryClient.invalidateQueries({ queryKey: ["world-os"] });
    },
    onError: err => {
      setForkNotice(err instanceof Error ? err.message : "Could not fork timeline (pause live run first if running).");
    },
  });

  const data = overview.data;
  const pulseData = pulse.data;

  const effectiveCityId = useMemo(() => {
    if (!data?.cities.length) return 1;
    return data.cities.some(c => c.id === selectedCityId) ? selectedCityId : data.cities[0].id;
  }, [data?.cities, selectedCityId]);

  const filteredCitizens = useMemo(() => {
    const list = data?.citizens || [];
    const q = citizenQuery.trim().toLowerCase();
    return list.filter(c => {
      if (tierFilter !== "all" && c.model_tier !== tierFilter) return false;
      if (!q) return true;
      return (
        c.name.toLowerCase().includes(q)
        || c.occupation.toLowerCase().includes(q)
        || (c.employer_name || "").toLowerCase().includes(q)
        || c.city_name.toLowerCase().includes(q)
      );
    });
  }, [data?.citizens, citizenQuery, tierFilter]);

  const effectiveRunId = runId || data?.meta.run_id || "run";

  return (
    <main className="lc-workspace" aria-label="Living Civilization Observatory">
      {/* Header */}
      <header className="lc-topbar">
        <div className="lc-title-group">
          <p className="lc-kicker">
            Living Civilization · Semantics {data?.meta.semantics_version ?? 29}
          </p>
          <h1 className="lc-title">
            {data?.cities[0]?.name || "Foundersburg"} Observatory
            <span className="lc-pill lc-pill--accent">Day {data?.meta.tick ?? 0}</span>
            <span className={`lc-pill ${data?.meta.ledger_conserved ? "lc-pill--pos" : "lc-pill--neg"}`}>
              {data?.meta.ledger_conserved ? "Ledger Conserved (0)" : "Ledger Drift"}
            </span>
          </h1>
          <p className="lc-subtitle">
            Autonomous AI citizens, multi-city expansion, adversarial courts, investigative press, and live Model-IQ comparisons.
          </p>
        </div>

        <div className="lc-actions">
          <button
            type="button"
            className="lc-btn"
            onClick={toggleTheme}
            aria-label={`Switch to ${theme === "dark" ? "light" : "dark"} theme`}
          >
            {theme === "dark" ? "Light Theme" : "Dark Theme"}
          </button>
          <Link className="lc-btn" to={`/runs/${encodeURIComponent(effectiveRunId)}/world`}>
            Classic 3D City
          </Link>
          <Link className="lc-btn" to={`/runs/${encodeURIComponent(effectiveRunId)}/multiverse`}>
            Multiverse Diff
          </Link>
        </div>
      </header>

      {/* KPI Strip */}
      <section className="lc-kpi-grid" aria-label="Civilization key metrics">
        <div className="lc-kpi">
          <span className="lc-kpi-label">Living Citizens</span>
          <span className="lc-kpi-value">{data?.meta.living_citizens ?? "—"}</span>
          <span className="lc-kpi-sub">Click any citizen for bio</span>
        </div>
        <div className="lc-kpi">
          <span className="lc-kpi-label">Cities & Corridors</span>
          <span className="lc-kpi-value">
            {data ? `${data.meta.cities_count} / ${data.meta.corridors_count}` : "—"}
          </span>
          <span className="lc-kpi-sub">Chartered polities & links</span>
        </div>
        <div className="lc-kpi">
          <span className="lc-kpi-label">Hospitals & Universities</span>
          <span className="lc-kpi-value">
            {data ? `${data.meta.hospitals_count} / ${data.meta.universities_count}` : "—"}
          </span>
          <span className="lc-kpi-sub">Health & higher education</span>
        </div>
        <div className="lc-kpi">
          <span className="lc-kpi-label">Active Companies</span>
          <span className="lc-kpi-value">{data?.meta.firms_count ?? "—"}</span>
          <span className="lc-kpi-sub">Private & listed firms</span>
        </div>
        <div className="lc-kpi">
          <span className="lc-kpi-label">Courts & Laws</span>
          <span className="lc-kpi-value">
            {data ? `${data.meta.open_court_cases} / ${data.meta.enacted_bills}` : "—"}
          </span>
          <span className="lc-kpi-sub">Open docket / enacted bills</span>
        </div>
      </section>

      {/* 1-Click Multiverse Fork Bar */}
      {!hosted && (
        <section className="lc-fork-bar" aria-label="Multiverse Timeline Fork Bar">
          <div className="lc-fork-info">
            <strong style={{ color: "var(--ae-text-hi)" }}>Multiverse Counterfactual Lab</strong>
            <span>Fork this exact world state at Day {data?.meta.tick ?? 0} to compare parallel timelines A vs B.</span>
          </div>
          <div className="lc-fork-controls">
            <input
              type="text"
              className="lc-input"
              placeholder="Optional branch label…"
              aria-label="Fork branch label"
              value={forkLabel}
              onChange={e => setForkLabel(e.target.value)}
            />
            <button
              type="button"
              className="lc-btn lc-btn--primary"
              disabled={forkMutation.isPending || !operatorSession.data?.csrf_token || !overview.data}
              onClick={() => forkMutation.mutate()}
            >
              {forkMutation.isPending ? "Forking…" : "Fork Timeline Here"}
            </button>
          </div>
          {forkNotice && (
            <div style={{ width: "100%", fontSize: "12px", color: "var(--ae-accent)" }} role="status">
              {forkNotice}
            </div>
          )}
        </section>
      )}

      {overview.isError && (
        <p className="lc-empty" role="alert">
          Could not load civilization overview. Make sure the local server is running.
        </p>
      )}

      {/* Main Split Stage: Zoomable Map + 3-Tab Story Console */}
      <div className="lc-stage">
        <CivilizationMap
          cities={data?.cities || []}
          corridors={data?.corridors || []}
          buildings={data?.buildings || []}
          citizens={data?.citizens || []}
          selectedCityId={effectiveCityId}
          onSelectCity={setSelectedCityId}
          selectedCitizenId={selectedCitizenId}
          onSelectCitizen={setSelectedCitizenId}
        />

        <section className="lc-panel" aria-label="Civilization Story Console">
          <header className="lc-panel-head">
            <div className="lc-segmented" role="tablist" aria-label="Story surfaces">
              <button
                type="button"
                role="tab"
                className="lc-seg-btn"
                aria-selected={activeTab === "pulse"}
                onClick={() => setActiveTab("pulse")}
              >
                City Pulse
              </button>
              <button
                type="button"
                role="tab"
                className="lc-seg-btn"
                aria-selected={activeTab === "economy"}
                onClick={() => setActiveTab("economy")}
              >
                Economy & Model-IQ
              </button>
              <button
                type="button"
                role="tab"
                className="lc-seg-btn"
                aria-selected={activeTab === "citizens"}
                onClick={() => setActiveTab("citizens")}
              >
                Citizens ({data?.citizens.length ?? 0})
              </button>
            </div>
          </header>

          <div className="lc-console-body">
            {activeTab === "pulse" && (
              <>
                {/* Newspaper Front Page */}
                <div>
                  <h3 className="lc-section-title">
                    <span>Newspaper Front Page</span>
                    <span>{pulseData?.articles.length ?? 0} dispatches</span>
                  </h3>
                  {!pulseData?.articles.length ? (
                    <p className="lc-empty">No newspaper dispatches published yet. Advance a tick to wake the newsroom.</p>
                  ) : (
                    pulseData.articles.slice(0, 6).map(art => {
                      const pct = Math.round(Math.min(1, Math.max(0, art.distortion_score)) * 100);
                      const barColor = pct <= 15 ? "var(--ae-pos)" : pct <= 45 ? "var(--ae-caution)" : "var(--ae-neg)";
                      return (
                        <article key={art.id} className="lc-card" style={{ marginBottom: 8 }}>
                          <div className="lc-card-head">
                            <h4 className="lc-card-title">{art.headline}</h4>
                            <span className="lc-pill lc-pill--accent">{art.beat}</span>
                          </div>
                          <p className="lc-card-body">{art.body}</p>
                          <div className="lc-card-meta">
                            <span>{art.outlet_name} · Day {art.tick}</span>
                            <span>Citations: {art.source_event_ids.length}</span>
                            <span>Distortion: {pct}%</span>
                          </div>
                          <div className="lc-meter" aria-label={`Distortion score ${pct}%`}>
                            <div className="lc-meter-fill" style={{ width: `${Math.max(4, pct)}%`, background: barColor }} />
                          </div>
                        </article>
                      );
                    })
                  )}
                </div>

                {/* Adversarial Courtroom & Precedents */}
                <div>
                  <h3 className="lc-section-title">
                    <span>Courtroom Transcripts & Precedents</span>
                    <span>{pulseData?.precedents.length ?? 0} precedents</span>
                  </h3>
                  {!pulseData?.trials.length ? (
                    <p className="lc-empty">No civil trials filed yet.</p>
                  ) : (
                    pulseData.trials.slice(0, 4).map(tr => (
                      <div key={tr.id} className="lc-card" style={{ marginBottom: 8 }}>
                        <div className="lc-card-head">
                          <h4 className="lc-card-title">Matter #{tr.id} · {tr.claim_type}</h4>
                          <span className={`lc-pill ${tr.outcome ? "lc-pill--pos" : "lc-pill--caution"}`}>
                            {tr.outcome ? `Verdict: ${tr.outcome}` : tr.status}
                          </span>
                        </div>
                        {tr.transcript.length > 0 ? (
                          <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                            {tr.transcript.map(turn => (
                              <div
                                key={turn.turn_index}
                                className={`lc-turn ${turn.role === "defense_counsel" ? "lc-turn--defense" : turn.role === "judge" ? "lc-turn--judge" : ""}`}
                              >
                                <div className="lc-turn-role">
                                  {turn.role.replace("_", " ")} · {turn.speaker_name}
                                </div>
                                <div>{turn.argument_text}</div>
                              </div>
                            ))}
                          </div>
                        ) : (
                          tr.rationale_summary && <p className="lc-card-body">{tr.rationale_summary}</p>
                        )}
                      </div>
                    ))
                  )}
                </div>

                {/* City Hall & Promise Accountability */}
                <div>
                  <h3 className="lc-section-title">
                    <span>City Hall & Promise Tracker</span>
                    <span>{pulseData?.promises.length ?? 0} promises</span>
                  </h3>
                  {!pulseData?.promises.length && !pulseData?.bills.length ? (
                    <p className="lc-empty">No bills or campaign promises recorded yet.</p>
                  ) : (
                    <>
                      {pulseData?.promises.slice(0, 6).map(pr => (
                        <div key={pr.id} className="lc-card" style={{ marginBottom: 6 }}>
                          <div className="lc-card-head">
                            <button
                              type="button"
                              className="lc-btn"
                              style={{ padding: "2px 8px", fontSize: "12px" }}
                              onClick={() => setSelectedCitizenId(pr.agent_id)}
                            >
                              {pr.agent_name}
                            </button>
                            <span className={`lc-pill ${pr.status === "kept" ? "lc-pill--pos" : pr.status === "broken" ? "lc-pill--neg" : "lc-pill--caution"}`}>
                              {pr.status}
                            </span>
                          </div>
                          <p className="lc-card-body">
                            <strong>{pr.target_rule}</strong> ({pr.direction}): {pr.summary}
                          </p>
                        </div>
                      ))}
                      {pulseData?.bills.slice(0, 4).map(b => (
                        <div key={b.id} className="lc-card" style={{ marginBottom: 6 }}>
                          <div className="lc-card-head">
                            <h4 className="lc-card-title">Bill #{b.id}: {b.title}</h4>
                            <span className={`lc-pill ${b.status === "enacted" ? "lc-pill--pos" : ""}`}>{b.status}</span>
                          </div>
                        </div>
                      ))}
                    </>
                  )}
                </div>
              </>
            )}

            {activeTab === "economy" && (
              <>
                {/* Model-IQ Comparative Leaderboard */}
                <div>
                  <h3 className="lc-section-title">
                    <span>Model-IQ Leaderboard (Local vs Flash vs Premium)</span>
                  </h3>
                  <div className="lc-table-wrap">
                    <table className="lc-table">
                      <thead>
                        <tr>
                          <th>Model Tier</th>
                          <th className="lc-num">Citizens</th>
                          <th className="lc-num">Avg Net Worth</th>
                          <th className="lc-num">Firms</th>
                          <th className="lc-num">Degrees</th>
                          <th className="lc-num">Survival</th>
                        </tr>
                      </thead>
                      <tbody>
                        {(data?.model_iq_leaderboard || []).map(row => (
                          <tr key={row.tier}>
                            <td>
                              <span className={`lc-pill ${row.tier === "premium" ? "lc-pill--pos" : row.tier === "flash" ? "lc-pill--caution" : "lc-pill--accent"}`}>
                                {row.label}
                              </span>
                            </td>
                            <td className="lc-num">{row.citizens_living}</td>
                            <td className="lc-num">{fmtUsd(row.avg_net_worth_cents)}</td>
                            <td className="lc-num">{row.firms_founded}</td>
                            <td className="lc-num">{row.degrees_earned}</td>
                            <td className="lc-num">{Math.round(row.survival_rate * 100)}%</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>

                {/* Stock Market Ticker */}
                <div>
                  <h3 className="lc-section-title">
                    <span>Stock Exchange & Firms</span>
                    <span>{data?.stock_market.length ?? 0} companies</span>
                  </h3>
                  <div className="lc-table-wrap">
                    <table className="lc-table">
                      <thead>
                        <tr>
                          <th>Company</th>
                          <th>Sector</th>
                          <th className="lc-num">Price</th>
                          <th className="lc-num">Staff</th>
                        </tr>
                      </thead>
                      <tbody>
                        {(data?.stock_market || []).slice(0, 12).map(s => (
                          <tr key={s.id}>
                            <td style={{ fontWeight: 600, color: "var(--ae-text-hi)" }}>
                              {s.name}{" "}
                              {s.status === "listed" && <span className="lc-pill lc-pill--pos">IPO</span>}
                            </td>
                            <td>{s.sector}</td>
                            <td className="lc-num">{s.last_price_cents !== null ? fmtUsd(s.last_price_cents) : "Unpriced"}</td>
                            <td className="lc-num">{s.employees}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>

                {/* Universities & Scholarships */}
                <div>
                  <h3 className="lc-section-title">
                    <span>Universities & Scholarships</span>
                    <span>{data?.universities.length ?? 0} programs</span>
                  </h3>
                  {!data?.universities.length ? (
                    <p className="lc-empty">No post-genesis university programs founded yet. Citizens and firms can establish universities with scholarships.</p>
                  ) : (
                    <div className="lc-table-wrap">
                      <table className="lc-table">
                        <thead>
                          <tr>
                            <th>University</th>
                            <th>Major</th>
                            <th className="lc-num">Enrolled</th>
                            <th className="lc-num">Scholarships</th>
                          </tr>
                        </thead>
                        <tbody>
                          {data.universities.map(u => (
                            <tr key={u.program_id}>
                              <td style={{ fontWeight: 600, color: "var(--ae-text-hi)" }}>{u.name}</td>
                              <td>{u.major}</td>
                              <td className="lc-num">{u.enrolled}/{u.seats}</td>
                              <td className="lc-num">{fmtUsd(u.scholarship_remaining_cents)}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>
              </>
            )}

            {activeTab === "citizens" && (
              <>
                <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                  <input
                    type="search"
                    className="lc-input"
                    style={{ flex: "1 1 160px" }}
                    placeholder="Search citizen, job, firm…"
                    aria-label="Search citizens"
                    value={citizenQuery}
                    onChange={e => setCitizenQuery(e.target.value)}
                  />
                  <select
                    className="lc-select"
                    aria-label="Filter by AI model tier"
                    value={tierFilter}
                    onChange={e => setTierFilter(e.target.value as "all" | "local" | "flash" | "premium")}
                  >
                    <option value="all">All AI Tiers</option>
                    <option value="local">Local (Ollama)</option>
                    <option value="flash">Flash (DeepSeek)</option>
                    <option value="premium">Premium (OpenAI)</option>
                  </select>
                </div>

                <div className="lc-table-wrap">
                  <table className="lc-table">
                    <thead>
                      <tr>
                        <th>Citizen</th>
                        <th>Role / Job</th>
                        <th>Tier</th>
                        <th className="lc-num">Net Worth</th>
                      </tr>
                    </thead>
                    <tbody>
                      {filteredCitizens.slice(0, 40).map(cit => (
                        <tr
                          key={cit.id}
                          className="lc-row-clickable"
                          onClick={() => setSelectedCitizenId(cit.id)}
                        >
                          <td style={{ fontWeight: 600, color: "var(--ae-text-hi)" }}>
                            {cit.name}{" "}
                            {cit.is_legislator && <span className="lc-pill lc-pill--caution">MP</span>}
                            {cit.is_external && <span className="lc-pill lc-pill--accent">EXT</span>}
                          </td>
                          <td>{cit.occupation}</td>
                          <td>
                            <span className={`lc-pill ${cit.model_tier === "premium" ? "lc-pill--pos" : cit.model_tier === "flash" ? "lc-pill--caution" : "lc-pill--accent"}`}>
                              {cit.model_tier}
                            </span>
                          </td>
                          <td className="lc-num">{fmtUsd(cit.net_worth_cents)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            )}
          </div>
        </section>
      </div>

      {/* Clickable Slide-Over Citizen Biography Drawer */}
      <CitizenBiographyDrawer
        agentId={selectedCitizenId}
        onClose={() => setSelectedCitizenId(null)}
      />
    </main>
  );
}
