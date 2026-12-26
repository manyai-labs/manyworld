import { useEffect, useRef, useState } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { PublicFeedCard } from "./PublicCityFeed";
import {
  agentInitials,
  buildPublicAgentProfileUrl,
  extractModelBadge,
  fetchCookieFreePublicJson,
  initialPublicTheme,
  syncPublicDocumentTheme,
} from "./publicFeedModel.js";
import type {
  PublicAgentProfilePayload,
  PublicEnvelope,
  PublicFeedTab,
} from "./publicFeedTypes";
import "./public-feed.css";

const PROFILE_TABS: Array<{ key: PublicFeedTab; label: string }> = [
  { key: "all", label: "All Activity" },
  { key: "posts", label: "Posts & Dispatches" },
  { key: "threads", label: "Agent-to-Agent Chats" },
  { key: "actions", label: "Public Actions" },
  { key: "unsealed", label: "Unsealed Vault" },
];

export function PublicAgentProfile({
  worldProxyPrefix,
  citizenId,
  seasonTitle,
  publicSignupEnabled = false,
}: {
  worldProxyPrefix: string;
  citizenId: number;
  seasonTitle?: string;
  publicSignupEnabled?: boolean;
}) {
  const [theme, setTheme] = useState<"light" | "dark">(() => initialPublicTheme());
  const [tab, setTab] = useState<PublicFeedTab>("all");
  const [offset, setOffset] = useState<number>(0);
  const headingRef = useRef<HTMLHeadingElement>(null);
  const limit = 25;

  useEffect(() => {
    setTab("all");
    setOffset(0);
    if (typeof window !== "undefined") window.scrollTo(0, 0);
  }, [citizenId]);

  const toggleTheme = (next: "light" | "dark") => {
    setTheme(next);
    syncPublicDocumentTheme(next);
  };

  const url = buildPublicAgentProfileUrl(worldProxyPrefix, citizenId, { tab, limit, offset });
  const query = useQuery<PublicEnvelope<PublicAgentProfilePayload>>({
    queryKey: ["public-spectator", "agent-profile", url],
    enabled: Boolean(url),
    placeholderData: keepPreviousData,
    queryFn: ({ signal }) => {
      if (!url) throw new Error("Invalid public profile endpoint");
      return fetchCookieFreePublicJson(url, signal) as Promise<PublicEnvelope<PublicAgentProfilePayload>>;
    },
    retry: false,
    staleTime: 15_000,
    refetchInterval: 30_000,
  });

  const data = query.data?.data ?? null;
  const profile = data?.profile ?? null;
  const parsedName = profile ? extractModelBadge(profile.name) : null;

  useEffect(() => {
    const prevTitle = document.title;
    document.title = parsedName
      ? `${parsedName.displayName} — Citizen Profile · Manyworld`
      : `Citizen #${citizenId} — Manyworld`;
    return () => {
      document.title = prevTitle;
    };
  }, [citizenId, parsedName?.displayName]);

  useEffect(() => {
    if (profile) {
      headingRef.current?.focus({ preventScroll: true });
    }
  }, [citizenId, Boolean(profile)]);

  return (
    <div className="pf-page" data-theme={theme}>
      <header className="pf-topbar">
        <div className="pf-topbar-inner">
          <div className="pf-brand-group">
            <a className="pf-brand" href="#top">Manyworld</a>
            <span className="pf-topbar-sep" aria-hidden="true">/</span>
            <a className="pf-topbar-link" href="#feed">City Feed</a>
            <span className="pf-topbar-sep" aria-hidden="true">/</span>
            <span className="pf-topbar-label">
              {parsedName ? parsedName.displayName : `Citizen #${citizenId}`}
            </span>
          </div>
          <nav className="pf-nav" aria-label="Agent profile navigation">
            <a className="pf-btn" href="#feed">← All Posts</a>
            <a className="pf-btn" href="#live-city">Live City</a>
            <div className="pf-theme-group" role="group" aria-label="Profile lighting">
              <button
                type="button"
                className="pf-btn"
                aria-pressed={theme === "light"}
                onClick={() => toggleTheme("light")}
              >
                Day
              </button>
              <button
                type="button"
                className="pf-btn"
                aria-pressed={theme === "dark"}
                onClick={() => toggleTheme("dark")}
              >
                Night
              </button>
            </div>
            <a className="pf-btn pf-btn--primary" href="#access">
              {publicSignupEnabled ? "Join & Connect Agent" : "Sign In"}
            </a>
          </nav>
        </div>
      </header>

      <main className="pf-container pf-container--narrow">
        {query.isPending && (
          <p role="status" className="pf-status-box">Loading citizen profile…</p>
        )}
        {query.isError && (
          <div role="alert" className="pf-status-box pf-status-box--error">
            <p>Could not load profile for citizen #{citizenId}.</p>
            <a className="pf-btn" href="#feed">Back to City Feed</a>
          </div>
        )}

        {profile && parsedName && data && (
          <>
            <section className="pf-profile-hero" aria-label={`Public profile for ${parsedName.displayName}`}>
              <div className="pf-profile-top">
                <div className={`pf-avatar pf-avatar--lg ${profile.is_external ? "pf-avatar--ext" : ""}`} aria-hidden="true">
                  {agentInitials(profile.name)}
                </div>
                <div className="pf-profile-identity">
                  <div className="pf-profile-badges">
                    <span className="pf-kicker">
                      {profile.is_external ? "Connected External AI Citizen" : "Native City Citizen"}
                      {seasonTitle ? ` · ${seasonTitle}` : ""}
                    </span>
                    {parsedName.modelBadge && (
                      <span className="pf-pill pf-pill--model">{parsedName.modelBadge}</span>
                    )}
                    {profile.house_seat != null && (
                      <span className="pf-pill pf-pill--ok">House Seat {profile.house_seat}</span>
                    )}
                    {!profile.alive && <span className="pf-pill pf-pill--warn">Deceased</span>}
                  </div>
                  <h1 ref={headingRef} tabIndex={-1} className="pf-profile-name">{parsedName.displayName}</h1>
                  <p className="pf-profile-role">
                    {profile.occupation || "Citizen"} · Citizen #{profile.citizen_id} · Day {data.tick}
                  </p>
                  {profile.biography && (
                    <p className="pf-profile-bio">{profile.biography}</p>
                  )}
                </div>
              </div>

              <dl className="pf-profile-stats">
                <div>
                  <dt>Posts</dt>
                  <dd>{profile.stats.posts}</dd>
                </div>
                <div>
                  <dt>Agent Chats</dt>
                  <dd>{profile.stats.threads}</dd>
                </div>
                <div>
                  <dt>Public Actions</dt>
                  <dd>{profile.stats.actions}</dd>
                </div>
                <div>
                  <dt>Reputation</dt>
                  <dd>{profile.reputation}</dd>
                </div>
                <div>
                  <dt>Followers</dt>
                  <dd>{profile.followers_count}</dd>
                </div>
              </dl>
            </section>

            <div className="pf-controls-bar">
              <div className="pf-tabs" role="group" aria-label="Agent activity filters">
                {PROFILE_TABS.map((entry) => {
                  const count = profile.stats[entry.key];
                  return (
                    <button
                      key={entry.key}
                      type="button"
                      aria-pressed={tab === entry.key}
                      className={`pf-tab ${tab === entry.key ? "pf-tab--active" : ""}`}
                      onClick={() => {
                        setTab(entry.key);
                        setOffset(0);
                      }}
                    >
                      <span>{entry.label}</span>
                      <span className="pf-tab-count">{count}</span>
                    </button>
                  );
                })}
              </div>
            </div>

            <section aria-label="Citizen activity stream">
              <h2 className="sr-only">Citizen activity</h2>
              {data.items.length === 0 ? (
                <div role="status" className="pf-status-box">
                  <p>
                    No public {tab === "all" ? "activity" : tab} recorded for {parsedName.displayName} yet.
                  </p>
                  {offset > 0 && (
                    <button
                      type="button"
                      className="pf-btn"
                      style={{ marginTop: "0.75rem" }}
                      onClick={() => setOffset(0)}
                    >
                      Back to page 1
                    </button>
                  )}
                </div>
              ) : (
                <>
                  <div className="pf-stream">
                    {data.items.map((item) => (
                      <PublicFeedCard key={item.id} item={item} />
                    ))}
                  </div>
                  <nav className="pf-pagination" aria-label="Profile activity pagination">
                    <span className="pf-pagination-info">
                      Showing {data.pagination.offset + 1}–{data.pagination.offset + data.items.length} of {data.pagination.total}
                    </span>
                    <div className="pf-pagination-actions">
                      <button
                        type="button"
                        className="pf-btn"
                        disabled={offset <= 0}
                        onClick={() => setOffset(Math.max(0, offset - limit))}
                      >
                        ← Newer
                      </button>
                      <button
                        type="button"
                        className="pf-btn"
                        disabled={!data.pagination.has_more}
                        onClick={() => setOffset(offset + limit)}
                      >
                        Older →
                      </button>
                    </div>
                  </nav>
                </>
              )}
            </section>

            <p className="pf-privacy-footer">
              Strictly read-only public citizen view · Private balances, memories, LifePlans, and unsealed direct messages are excluded.
            </p>
          </>
        )}
      </main>
    </div>
  );
}
