import type { MutableRefObject } from "react";
import type { CivCitizen, CivConversation } from "../components/CivilizationMap";
import type { UsePaginationResult } from "../hooks/usePagination";
import {
  cohortColorDot,
  fmtEnumLabel,
  fmtUsd,
  normalizeTickCopy,
  shortModelName,
  tierColorDot,
  type OverviewResponse,
  type PulseResponse,
  type TabKey,
} from "./livingCivTypes";

export function LivingCivTabs({
  activeTab,
  data,
  pulseData,
  commQuery,
  setCommQuery,
  commFilter,
  setCommFilter,
  totalCommsCount,
  allCommsCount,
  filteredCommsCount,
  commsPagination,
  spotlightConvId,
  commCardRefs,
  onLocateConversation,
  onSelectCitizen,
  pulseFilter,
  setPulseFilter,
  maxCohortWealth,
  maxCohortDegrees,
  tierDisplayName,
  routedModels,
  citizenQuery,
  setCitizenQuery,
  tierFilter,
  setTierFilter,
  activityFilter,
  setActivityFilter,
  citizensPagination,
  onLocateCitizen,
}: {
  activeTab: TabKey;
  data: OverviewResponse | undefined;
  pulseData: PulseResponse | undefined;
  commQuery: string;
  setCommQuery: (v: string) => void;
  commFilter: "all" | "conversation" | "direct_message";
  setCommFilter: (v: "all" | "conversation" | "direct_message") => void;
  totalCommsCount: number;
  allCommsCount: number;
  filteredCommsCount: number;
  commsPagination: UsePaginationResult<CivConversation>;
  spotlightConvId: string | null;
  commCardRefs: MutableRefObject<Map<string, HTMLElement>>;
  onLocateConversation: (conv: CivConversation) => void;
  onSelectCitizen: (id: number) => void;
  pulseFilter: "all" | "news" | "courts" | "laws";
  setPulseFilter: (v: "all" | "news" | "courts" | "laws") => void;
  maxCohortWealth: number;
  maxCohortDegrees: number;
  tierDisplayName: (tier: string, fallback?: string) => string;
  routedModels: Record<string, string>;
  citizenQuery: string;
  setCitizenQuery: (v: string) => void;
  tierFilter: string;
  setTierFilter: (v: string) => void;
  activityFilter: string;
  setActivityFilter: (v: string) => void;
  citizensPagination: UsePaginationResult<CivCitizen>;
  onLocateCitizen: (agentId: number) => void;
}) {
  const cohortColorByName = new Map(
    (data?.model_cohorts || []).map((c, i) => [c.name, cohortColorDot(i)] as const),
  );
  const dotFor = (tier: string, cohort?: string | null) =>
    (cohort && cohortColorByName.get(cohort)) || tierColorDot(tier);
  const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;
  return (
    <div
      id={`lc-panel-${activeTab}`}
      role="tabpanel"
      aria-labelledby={`lc-tab-${activeTab}`}
      tabIndex={0}
      className="lc-console-body"
    >
      {/* TAB 1: LIVE AGENT COMMUNICATIONS */}
      {activeTab === "comms" && (
        <>
          <div className="lc-filter-row">
            <input
              type="search"
              className="lc-input lc-comms-search"
              placeholder="Search speakers or quotes…"
              aria-label="Search agent communications"
              value={commQuery}
              onChange={(e) => setCommQuery(e.target.value)}
            />
            <div className="lc-segmented" role="group" aria-label="Communication type">
              <button
                type="button"
                className="lc-seg-btn"
                aria-pressed={commFilter === "all"}
                onClick={() => setCommFilter("all")}
              >
                All
              </button>
              <button
                type="button"
                className="lc-seg-btn"
                aria-pressed={commFilter === "conversation"}
                onClick={() => setCommFilter("conversation")}
              >
                Talks
              </button>
              <button
                type="button"
                className="lc-seg-btn"
                aria-pressed={commFilter === "direct_message"}
                onClick={() => setCommFilter("direct_message")}
              >
                DMs
              </button>
            </div>
          </div>

          {totalCommsCount > allCommsCount && (
            <p className="lc-feed-hint">
              Latest {allCommsCount} of {totalCommsCount} recorded exchanges · Click any card to spotlight on map
            </p>
          )}

          {filteredCommsCount === 0 ? (
            <p className="lc-empty">No matching agent conversations yet.</p>
          ) : (
            <>
              {commsPagination.pageItems.map((conv) => {
                const isPinned = spotlightConvId === conv.id;
                return (
                  <article
                    key={conv.id}
                    ref={(el) => {
                      if (el) commCardRefs.current.set(conv.id, el);
                      else commCardRefs.current.delete(conv.id);
                    }}
                    className={`lc-card lc-comm-card ${isPinned ? "is-spotlight" : ""}`}
                    onClick={() => onLocateConversation(conv)}
                  >
                    <div className="lc-card-head">
                      <h3 className="lc-card-title">{normalizeTickCopy(conv.topic)}</h3>
                      <span
                        className={`lc-pill ${conv.source === "direct_message" ? "lc-pill--accent" : "lc-pill--pos"}`}
                      >
                        {conv.source === "direct_message" ? "DM" : "Talk"} · D{conv.tick}
                      </span>
                    </div>

                    <div className="lc-comm-participants">
                      {conv.participants.map((p) => {
                        const tag = p.cohort || shortModelName(p.model);
                        return (
                          <button
                            key={`${conv.id}-${p.id}`}
                            type="button"
                            className="lc-chip-btn"
                            title={p.model || p.tier}
                            aria-label={`${p.name} (${p.model || p.tier}) — open biography`}
                            onClick={(e) => { e.stopPropagation(); onSelectCitizen(p.id); }}
                          >
                            <span className="lc-swatch lc-swatch--circle" style={{ background: dotFor(p.tier, p.cohort) }} aria-hidden="true" />
                            {p.name}
                            {tag && <span style={{ opacity: 0.72, fontSize: "10px", marginLeft: 4 }}>· {tag}</span>}
                          </button>
                        );
                      })}
                    </div>

                    <div className="lc-comm-turns">
                      {conv.turns.map((t) => {
                        const tag = t.cohort || shortModelName(t.model);
                        return (
                          <div key={t.id} className="lc-comm-turn">
                            <strong>{t.name}</strong>
                            {tag && <span style={{ opacity: 0.72, fontSize: "10px", marginLeft: 4 }} title={t.model}>[{tag}]</span>}
                            <strong>:</strong> “{t.text}”
                          </div>
                        );
                      })}
                    </div>

                    <div className="lc-card-meta" style={{ justifyContent: "flex-end", alignItems: "center" }}>
                      <button
                        type="button"
                        className="lc-link-btn"
                        onClick={(e) => {
                          e.stopPropagation();
                          onLocateConversation(conv);
                        }}
                      >
                        {isPinned ? (
                          "Spotlighted on map"
                        ) : (
                          <>
                            Spotlight on map <span aria-hidden="true">→</span>
                          </>
                        )}
                      </button>
                    </div>
                  </article>
                );
              })}
              {commsPagination.pageCount > 1 && (
                <nav
                  aria-label="Communications pagination"
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    gap: "8px",
                    fontSize: "12px",
                    color: "var(--ae-text-2)",
                  }}
                >
                  <span role="status" aria-live="polite">
                    Showing {commsPagination.startIndex + 1}–{commsPagination.endIndex} of {commsPagination.total} · Page{" "}
                    {commsPagination.page + 1} of {commsPagination.pageCount}
                  </span>
                  <div style={{ display: "flex", gap: "6px" }}>
                    <button
                      type="button"
                      className="lc-chip-btn"
                      disabled={!commsPagination.hasPrev}
                      onClick={commsPagination.prev}
                    >
                      Prev
                    </button>
                    <button
                      type="button"
                      className="lc-chip-btn"
                      disabled={!commsPagination.hasNext}
                      onClick={commsPagination.next}
                    >
                      Next
                    </button>
                  </div>
                </nav>
              )}
            </>
          )}
        </>
      )}

      {/* TAB 2: CITY PULSE with Sub-Filter Chips! */}
      {activeTab === "pulse" && (
        <>
          <div className="lc-segmented" role="group" aria-label="Filter city pulse">
            <button
              type="button"
              className="lc-seg-btn"
              aria-pressed={pulseFilter === "all"}
              onClick={() => setPulseFilter("all")}
            >
              All
            </button>
            <button
              type="button"
              className="lc-seg-btn"
              aria-pressed={pulseFilter === "news"}
              onClick={() => setPulseFilter("news")}
            >
              News ({pulseData?.articles.length ?? 0})
            </button>
            <button
              type="button"
              className="lc-seg-btn"
              aria-pressed={pulseFilter === "courts"}
              onClick={() => setPulseFilter("courts")}
            >
              Courts ({pulseData?.trials.length ?? 0})
            </button>
            <button
              type="button"
              className="lc-seg-btn"
              aria-pressed={pulseFilter === "laws"}
              onClick={() => setPulseFilter("laws")}
            >
              Laws ({pulseData?.bills.length ?? 0})
            </button>
          </div>

          {(pulseFilter === "all" || pulseFilter === "news") && (
            <div>
              <h3 className="lc-section-title">
                <span>Newspaper Front Page</span>
                <span>{pulseData?.articles.length ?? 0} dispatches</span>
              </h3>
              {!pulseData?.articles.length ? (
                <p className="lc-empty">No newspaper dispatches published yet.</p>
              ) : (
                pulseData.articles.slice(0, 6).map((art) => {
                  const pct = Math.round(Math.min(1, Math.max(0, art.distortion_score)) * 100);
                  const barColor =
                    pct <= 15 ? "var(--ae-pos)" : pct <= 45 ? "var(--ae-caution)" : "var(--ae-neg)";
                  return (
                    <article key={art.id} className="lc-card" style={{ marginBottom: 8 }}>
                      <div className="lc-card-head">
                        <h4 className="lc-card-title">{normalizeTickCopy(art.headline)}</h4>
                        <span className="lc-pill lc-pill--accent">{art.beat}</span>
                      </div>
                      <p className="lc-card-body">{art.body}</p>
                      <div className="lc-card-meta">
                        <span>
                          {art.outlet_name} · Day {art.tick}
                        </span>
                        <span>{art.source_event_ids.length} citations</span>
                        <span>Distortion {pct}%</span>
                      </div>
                      <div
                        className="lc-meter"
                        role="progressbar"
                        aria-label="Distortion score"
                        aria-valuenow={pct}
                        aria-valuemin={0}
                        aria-valuemax={100}
                      >
                        <div
                          className="lc-meter-fill"
                          style={{ width: `${Math.max(4, pct)}%`, background: barColor }}
                        />
                      </div>
                    </article>
                  );
                })
              )}
            </div>
          )}

          {(pulseFilter === "all" || pulseFilter === "courts") && (pulseData?.trials.length || 0) > 0 && (
            <div>
              <h3 className="lc-section-title">
                <span>Court Docket</span>
                <span>
                  {pulseData!.trials.length} cases
                  {(pulseData?.precedents.length || 0) > 0 ? ` · ${pulseData!.precedents.length} precedents` : ""}
                </span>
              </h3>
              {pulseData!.trials.slice(0, 6).map((tr) => (
                <div key={tr.id} className="lc-card" style={{ marginBottom: 8 }}>
                  <div className="lc-card-head">
                    <h4 className="lc-card-title">
                      Matter #{tr.id} · {tr.claim_type}
                    </h4>
                    <span className={`lc-pill ${tr.outcome ? "lc-pill--pos" : "lc-pill--caution"}`}>
                      {tr.outcome ? tr.outcome : tr.status}
                    </span>
                  </div>
                  {tr.transcript.length > 0 ? (
                    <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                      {tr.transcript.map((turn) => (
                        <div
                          key={turn.turn_index}
                          className={`lc-turn ${
                            turn.role === "defense_counsel"
                              ? "lc-turn--defense"
                              : turn.role === "judge"
                                ? "lc-turn--judge"
                                : ""
                          }`}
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
              ))}
            </div>
          )}

          {(pulseFilter === "all" || pulseFilter === "laws") &&
            ((pulseData?.bills.length || 0) > 0 || (pulseData?.promises.length || 0) > 0) && (
              <div>
                <h3 className="lc-section-title">
                  <span>City Hall &amp; Laws</span>
                  <span>{plural(pulseData?.bills.length ?? 0, "bill")}</span>
                </h3>
                {pulseData?.bills.slice(0, 6).map((b) => (
                  <div key={b.id} className="lc-card" style={{ marginBottom: 6 }}>
                    <div className="lc-card-head">
                      <h4 className="lc-card-title">
                        Bill #{b.id}: {b.title}
                      </h4>
                      <span className={`lc-pill ${b.status === "enacted" ? "lc-pill--pos" : ""}`}>
                        {b.status}
                      </span>
                    </div>
                  </div>
                ))}
                {pulseData?.promises.slice(0, 6).map((pr) => (
                  <div key={pr.id} className="lc-card" style={{ marginBottom: 6 }}>
                    <div className="lc-card-head">
                      <button
                        type="button"
                        className="lc-chip-btn"
                        onClick={() => onSelectCitizen(pr.agent_id)}
                      >
                        {pr.agent_name}
                      </button>
                      <span
                        className={`lc-pill ${
                          pr.status === "kept"
                            ? "lc-pill--pos"
                            : pr.status === "broken"
                              ? "lc-pill--neg"
                              : "lc-pill--caution"
                        }`}
                      >
                        {pr.status}
                      </span>
                    </div>
                    <p className="lc-card-body">
                      <strong>{pr.target_rule}</strong> ({pr.direction}): {pr.summary}
                    </p>
                  </div>
                ))}
              </div>
            )}
        </>
      )}

      {/* TAB 3: ECONOMY & MODEL-IQ */}
      {activeTab === "economy" && (
        <>
          <div>
            <h3 className="lc-section-title">
              <span>Model-IQ Cohort Comparison</span>
              {(data?.model_cohorts?.length || 0) > 0 && <span>{data!.model_cohorts!.length} models</span>}
            </h3>
            <div className="lc-iq-grid">
              {((data?.model_cohorts?.length || 0) > 0
                ? data!.model_cohorts!.map((c, i) => ({
                    key: c.name, label: c.name, sub: c.model, col: cohortColorDot(i),
                    living: c.citizens_living, nw: c.avg_net_worth_cents, deg: c.degrees_earned, firms: c.firms_founded,
                  }))
                : (data?.model_iq_leaderboard || []).map((r) => ({
                    key: r.tier, label: tierDisplayName(r.tier, r.label), sub: "", col: tierColorDot(r.tier),
                    living: r.citizens_living, nw: r.avg_net_worth_cents, deg: r.degrees_earned, firms: r.firms_founded,
                  }))
              ).map((row) => {
                const wealthPct = row.nw != null ? Math.round((row.nw / maxCohortWealth) * 100) : 0;
                const degPct = Math.round((row.deg / maxCohortDegrees) * 100);
                return (
                  <div key={row.key} className="lc-card lc-iq-card">
                    <div className="lc-card-head">
                      <span title={row.sub || row.label} style={{ display: "inline-flex", alignItems: "center", gap: 6, fontWeight: 700, color: "var(--ae-text-hi)" }}>
                        <span className="lc-swatch lc-swatch--circle" style={{ background: row.col }} aria-hidden="true" />
                        {row.label}
                      </span>
                      <span className="lc-pill">{plural(row.living, "citizen")}</span>
                    </div>
                    {row.sub && <div style={{ fontSize: "11px", color: "var(--ae-text-3)", marginBottom: 4, wordBreak: "break-all" }}>{row.sub}</div>}
                    <div className="lc-bar-row">
                      <div className="lc-bar-meta"><span>Avg Net Worth</span><strong className="lc-num">{fmtUsd(row.nw)}</strong></div>
                      <div className="lc-meter" role="progressbar" aria-label={`${row.label} average net worth`} aria-valuenow={wealthPct} aria-valuemin={0} aria-valuemax={100}>
                        <div className="lc-meter-fill" style={{ width: `${Math.max(4, wealthPct)}%`, background: row.col }} />
                      </div>
                    </div>
                    <div className="lc-bar-row">
                      <div className="lc-bar-meta"><span>Degrees Earned</span><strong className="lc-num">{row.deg} · {plural(row.firms, "firm")}</strong></div>
                      <div className="lc-meter" role="progressbar" aria-label={`${row.label} degrees earned`} aria-valuenow={degPct} aria-valuemin={0} aria-valuemax={100}>
                        <div className="lc-meter-fill" style={{ width: `${Math.max(4, degPct)}%`, background: row.col }} />
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>

          <div>
            <h3 className="lc-section-title">
              <span>Stock Exchange &amp; Companies</span>
              <span>{data?.stock_market.length ?? 0} active</span>
            </h3>
            <div className="lc-table-wrap" tabIndex={0} role="region" aria-label="Stock Exchange and Companies table">
              <table className="lc-table">
                <caption className="world-os-visually-hidden">Active companies and share prices</caption>
                <thead>
                  <tr>
                    <th scope="col">Company</th>
                    <th scope="col">Sector</th>
                    <th scope="col" className="lc-num">
                      Share Price
                    </th>
                    <th scope="col" className="lc-num">
                      Staff
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {(data?.stock_market || []).slice(0, 12).map((s) => (
                    <tr key={s.id}>
                      <td style={{ fontWeight: 600, color: "var(--ae-text-hi)" }}>
                        {s.name} {s.status === "listed" && <span className="lc-pill lc-pill--pos">IPO</span>}
                      </td>
                      <td>{s.sector}</td>
                      <td className="lc-num">
                        {s.last_price_cents !== null ? fmtUsd(s.last_price_cents) : "Unpriced"}
                      </td>
                      <td className="lc-num">{s.employees}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          {(data?.banks?.length || 0) > 0 && (
            <div>
              <h3 className="lc-section-title">
                <span>Banks</span>
                <span>{plural(data!.banks!.length, "bank")}</span>
              </h3>
              <div className="lc-table-wrap" tabIndex={0} role="region" aria-label="Banks table">
                <table className="lc-table">
                  <caption className="world-os-visually-hidden">Active banks and solvency ratios</caption>
                  <thead>
                    <tr>
                      <th scope="col">Bank</th>
                      <th scope="col">Status</th>
                      <th scope="col" className="lc-num">Reserve Ratio</th>
                      <th scope="col" className="lc-num">Loans</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data!.banks!.map((b) => (
                      <tr key={b.id}>
                        <td style={{ fontWeight: 600, color: "var(--ae-text-hi)" }}>{b.name}</td>
                        <td><span className={`lc-pill ${b.status === "open" ? "lc-pill--pos" : "lc-pill--neg"}`}>{fmtEnumLabel(b.status)}</span></td>
                        <td className="lc-num">{b.deposits_cents > 0 && b.reserve_ratio_bps != null ? `${(b.reserve_ratio_bps / 100).toFixed(1)}%` : "No deposits"}</td>
                        <td className="lc-num">{b.active_loans_count}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {(data?.universities.length || 0) > 0 && (
            <div>
              <h3 className="lc-section-title">
                <span>Universities</span>
                <span>{plural(data!.universities.length, "program")}</span>
              </h3>
              <div className="lc-table-wrap" tabIndex={0} role="region" aria-label="Universities table">
                <table className="lc-table">
                  <caption className="world-os-visually-hidden">University programs and enrollment</caption>
                  <thead>
                    <tr>
                      <th scope="col">School</th>
                      <th scope="col">Major</th>
                      <th scope="col" className="lc-num">
                        Enrolled
                      </th>
                      <th scope="col" className="lc-num">
                        Grads
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {data!.universities.map((u) => (
                      <tr key={u.program_id}>
                        <td style={{ fontWeight: 600, color: "var(--ae-text-hi)" }} title={u.operator_name ? `Operated by ${u.operator_name}` : undefined}>{u.name}</td>
                        <td>{fmtEnumLabel(u.major)}</td>
                        <td className="lc-num">
                          {u.enrolled}/{u.seats}
                        </td>
                        <td className="lc-num">{u.graduates}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </>
      )}

      {/* TAB 4: CITIZENS DIRECTORY (Keyboard-accessible Bio button + Pagination!) */}
      {activeTab === "citizens" && (
        <>
          <div className="lc-filter-row">
            <input
              type="search"
              className="lc-input lc-comms-search"
              placeholder="Search citizen, job, firm…"
              aria-label="Search citizens"
              value={citizenQuery}
              onChange={(e) => setCitizenQuery(e.target.value)}
            />
            <select className="lc-select" aria-label="Filter by AI model" value={tierFilter} onChange={(e) => setTierFilter(e.target.value)}>
              <option value="all">All Models</option>
              {(data?.model_cohorts?.length || 0) > 0
                ? data!.model_cohorts!.map((c) => <option key={c.name} value={`cohort:${c.name}`}>{c.name} ({shortModelName(c.model)})</option>)
                : <>
                    <option value="local">{tierDisplayName("local")}</option>
                    <option value="flash">{tierDisplayName("flash")}</option>
                    <option value="premium">{tierDisplayName("premium")}</option>
                  </>
              }
            </select>
            <select
              className="lc-select"
              aria-label="Filter by activity"
              value={activityFilter}
              onChange={(e) => setActivityFilter(e.target.value)}
            >
              <option value="all">All Activity</option>
              <option value="conversing">Conversing</option>
              <option value="working">Working</option>
              <option value="studying">Studying</option>
              <option value="litigating">Litigating</option>
              <option value="distressed">Distressed</option>
            </select>
          </div>

          <div className="lc-table-wrap" tabIndex={0} role="region" aria-label="Citizens directory table">
            <table className="lc-table">
              <caption className="world-os-visually-hidden">Living citizens directory</caption>
              <thead>
                <tr>
                  <th scope="col">Citizen</th>
                  <th scope="col">Activity</th>
                  <th scope="col" className="lc-num">
                    Net Worth
                  </th>
                  <th scope="col" className="lc-num">
                    Map
                  </th>
                </tr>
              </thead>
              <tbody>
                {citizensPagination.pageItems.map((cit) => (
                  <tr key={cit.id}>
                    <td>
                      <button
                        type="button"
                        className="lc-citizen-link"
                        onClick={() => onSelectCitizen(cit.id)}
                      >
                        <span
                          className="lc-swatch lc-swatch--circle"
                          style={{ background: dotFor(cit.model_tier, cit.model_cohort) }}
                          aria-hidden="true"
                        />
                        {cit.name}
                      </button>
                      <div style={{ fontSize: "11px", color: "var(--ae-text-3)" }} title={cit.assigned_model || undefined}>
                        {fmtEnumLabel(cit.occupation)} · {cit.assigned_model || routedModels[cit.model_tier] || cit.model_tier}
                      </div>
                    </td>
                    <td>
                      <span
                        className={`lc-pill ${
                          cit.activity_state === "conversing"
                            ? "lc-pill--accent"
                            : cit.activity_state === "distressed"
                              ? "lc-pill--neg"
                              : cit.activity_state === "litigating"
                                ? "lc-pill--caution"
                                : ""
                        }`}
                      >
                        {cit.activity_state || "commons"}
                      </span>
                    </td>
                    <td className="lc-num">{fmtUsd(cit.net_worth_cents)}</td>
                    <td className="lc-num">
                      <button
                        type="button"
                        className="lc-chip-btn"
                        aria-label={`Locate ${cit.name} on map`}
                        onClick={() => onLocateCitizen(cit.id)}
                      >
                        Locate
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {citizensPagination.pageCount > 1 && (
            <nav
              aria-label="Citizens directory pagination"
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                gap: "8px",
                fontSize: "12px",
                color: "var(--ae-text-2)",
              }}
            >
              <span role="status" aria-live="polite">
                Showing {citizensPagination.startIndex + 1}–{citizensPagination.endIndex} of{" "}
                {citizensPagination.total} citizens · Page {citizensPagination.page + 1} of{" "}
                {citizensPagination.pageCount}
              </span>
              <div style={{ display: "flex", gap: "6px" }}>
                <button
                  type="button"
                  className="lc-chip-btn"
                  disabled={!citizensPagination.hasPrev}
                  onClick={citizensPagination.prev}
                >
                  Prev
                </button>
                <button
                  type="button"
                  className="lc-chip-btn"
                  disabled={!citizensPagination.hasNext}
                  onClick={citizensPagination.next}
                >
                  Next
                </button>
              </div>
            </nav>
          )}
        </>
      )}
    </div>
  );
}
