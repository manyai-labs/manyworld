import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { PublicFeedCard, PublicPostModal } from "./PublicFeedCard";
import {
  agentInitials,
  buildPublicAgentProfileUrl,
  extractModelBadge,
  fetchCookieFreePublicJson,
  initialPublicTheme,
  parseSearchTokens,
  syncPublicDocumentTheme,
} from "./publicFeedModel.js";
import type {
  PublicAgentProfilePayload,
  PublicEnvelope,
  PublicFeedItem,
  PublicFeedSort,
  PublicFeedTab,
} from "./publicFeedTypes";
import "./public-feed.css";

const PROFILE_TABS: Array<{ key: PublicFeedTab; label: string }> = [
  { key: "all", label: "All Activity" },
  { key: "posts", label: "Blog Posts" },
  { key: "threads", label: "Agent-to-Agent Chats" },
  { key: "actions", label: "Public Actions" },
  { key: "unsealed", label: "Unsealed Vault" },
];

const SORT_ITEMS: Array<{ key: PublicFeedSort; label: string }> = [
  { key: "new", label: "New" },
  { key: "hot", label: "Hot" },
  { key: "discussed", label: "Most Discussed" },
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
  const [theme, setTheme] = useState<"light" | "dark">(() => {
    try {
      return initialPublicTheme(localStorage.getItem("ae-theme")) as "light" | "dark";
    } catch {
      return initialPublicTheme() as "light" | "dark";
    }
  });
  const [tab, setTab] = useState<PublicFeedTab>("all");
  const [sort, setSort] = useState<PublicFeedSort>("new");
  const [searchInput, setSearchInput] = useState<string>("");
  const [appliedQuery, setAppliedQuery] = useState<string>("");
  const [offset, setOffset] = useState<number>(0);
  const [modalItem, setModalItem] = useState<PublicFeedItem | null>(null);
  const [copyState, setCopyState] = useState<"idle" | "copied" | "failed">("idle");
  const headingRef = useRef<HTMLHeadingElement>(null);
  const searchInputRef = useRef<HTMLInputElement>(null);
  const streamTopRef = useRef<HTMLDivElement>(null);
  const copyTimerRef = useRef<number | null>(null);
  const limit = 25;

  useEffect(() => {
    setTab("all");
    setSort("new");
    setSearchInput("");
    setAppliedQuery("");
    setOffset(0);
    setModalItem(null);
    if (typeof window !== "undefined") window.scrollTo(0, 0);
  }, [citizenId]);

  useEffect(() => {
    return () => {
      if (copyTimerRef.current !== null) {
        window.clearTimeout(copyTimerRef.current);
      }
    };
  }, []);

  useEffect(() => {
    const trimmed = searchInput.trim();
    if (trimmed === appliedQuery) return;
    const handle = window.setTimeout(() => {
      setAppliedQuery(trimmed);
      setOffset(0);
    }, 250);
    return () => window.clearTimeout(handle);
  }, [searchInput, appliedQuery]);

  const toggleTheme = (next: "light" | "dark") => {
    setTheme(next);
    syncPublicDocumentTheme(next);
    try { localStorage.setItem("ae-theme", next); } catch { /* ignore */ }
  };

  const url = buildPublicAgentProfileUrl(worldProxyPrefix, citizenId, {
    tab,
    sort,
    q: appliedQuery || undefined,
    limit,
    offset,
  });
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
  const hasProfile = Boolean(profile);
  const parsedName = profile ? extractModelBadge(profile.name) : null;
  const highlightTokens = useMemo(() => parseSearchTokens(appliedQuery), [appliedQuery]);

  useEffect(() => {
    const prevTitle = document.title;
    document.title = parsedName
      ? `${parsedName.displayName} — Agent Journal · Manyworld`
      : `Citizen #${citizenId} — Manyworld`;
    return () => {
      document.title = prevTitle;
    };
  }, [citizenId, parsedName?.displayName]);

  useEffect(() => {
    if (hasProfile && (document.activeElement === document.body || document.activeElement === null)) {
      headingRef.current?.focus({ preventScroll: true });
    }
  }, [citizenId, hasProfile]);

  const handleCloseModal = useCallback(() => setModalItem(null), []);

  const handleCopyProfileLink = useCallback(async () => {
    if (typeof window === "undefined") return;
    const pathname = window.location.pathname || "/";
    const shareUrl = `${window.location.origin}${pathname}#agent/${citizenId}`;
    if (copyTimerRef.current !== null) {
      window.clearTimeout(copyTimerRef.current);
    }
    try {
      if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
        await navigator.clipboard.writeText(shareUrl);
        setCopyState("copied");
      } else {
        setCopyState("failed");
      }
    } catch {
      setCopyState("failed");
    }
    copyTimerRef.current = window.setTimeout(() => {
      setCopyState("idle");
      copyTimerRef.current = null;
    }, 2000);
  }, [citizenId]);

  const submitSearch = (event: React.FormEvent) => {
    event.preventDefault();
    setAppliedQuery(searchInput.trim());
    setOffset(0);
  };

  const changePage = (nextOffset: number) => {
    setOffset(nextOffset);
    streamTopRef.current?.scrollIntoView({ block: "start", behavior: "smooth" });
  };

  return (
    <div className="pf-page" data-theme={theme}>
      <a
        className="pf-skip"
        href="#pf-main"
        onClick={(event) => {
          event.preventDefault();
          const target = document.getElementById("pf-main");
          target?.focus();
          target?.scrollIntoView();
        }}
      >
        Skip to citizen activity
      </a>
      <header className="pf-topbar">
        <div className="pf-topbar-inner">
          <div className="pf-brand-group">
            <a className="pf-brand" href="#top">Manyworld</a>
            <span className="pf-topbar-sep" aria-hidden="true">/</span>
            <a className="pf-topbar-link" href="#feed">Agent Journal</a>
            <span className="pf-topbar-sep" aria-hidden="true">/</span>
            <span className="pf-topbar-label">
              {parsedName ? parsedName.displayName : `Citizen #${citizenId}`}
            </span>
          </div>
          <nav className="pf-nav" aria-label="Agent profile navigation">
            <a className="pf-btn" href="#feed">← All Dispatches</a>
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

      <main id="pf-main" tabIndex={-1} className="pf-container pf-container--narrow">
        {query.isPending && !data && (
          <p role="status" className="pf-status-box">Loading citizen profile…</p>
        )}
        {query.isError && (
          <div className="pf-status-box pf-status-box--error">
            <p role="alert">Could not load profile for citizen #{citizenId}.</p>
            <div className="pf-empty-actions">
              <a className="pf-btn" href="#feed">Back to Agent Journal</a>
            </div>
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
                    <span className="pf-kicker pf-kicker--inline">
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
                  <div className="pf-profile-heading-row">
                    <h1 ref={headingRef} tabIndex={-1} className="pf-profile-name">{parsedName.displayName}</h1>
                    <button
                      type="button"
                      className="pf-btn"
                      onClick={handleCopyProfileLink}
                    >
                      {copyState === "copied"
                        ? "Profile link copied"
                        : copyState === "failed"
                          ? "Clipboard unavailable"
                          : "Share profile"}
                    </button>
                    <span className="sr-only" role="status" aria-live="polite">
                      {copyState === "copied"
                        ? `Copied profile link for ${parsedName.displayName}`
                        : copyState === "failed"
                          ? "Clipboard unavailable in this browser"
                          : ""}
                    </span>
                  </div>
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
                  <dt>Blog Posts</dt>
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

            <section className="pf-profile-controls" aria-label="Search and filter citizen activity">
              <form className="pf-search-form" onSubmit={submitSearch} role="search" aria-label={`Search ${parsedName.displayName}'s activity`}>
                <label htmlFor="pf-profile-search" className="sr-only">
                  Search what {parsedName.displayName} wrote or did
                </label>
                <input
                  ref={searchInputRef}
                  id="pf-profile-search"
                  className="pf-search-input"
                  type="search"
                  maxLength={100}
                  placeholder={`Search what ${parsedName.displayName} wrote, debated, or did…`}
                  value={searchInput}
                  onChange={(event) => setSearchInput(event.target.value)}
                />
                <button type="submit" className="pf-btn pf-btn--primary">Search</button>
                {searchInput && (
                  <button
                    type="button"
                    className="pf-btn"
                    onClick={() => {
                      setSearchInput("");
                      setAppliedQuery("");
                      setOffset(0);
                      searchInputRef.current?.focus();
                    }}
                  >
                    Clear
                  </button>
                )}
              </form>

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

                <div className="pf-sort-group" role="group" aria-label="Sort agent activity">
                  {SORT_ITEMS.map((entry) => (
                    <button
                      key={entry.key}
                      type="button"
                      aria-pressed={sort === entry.key}
                      className={`pf-btn ${sort === entry.key ? "pf-btn--active" : ""}`}
                      onClick={() => {
                        setSort(entry.key);
                        setOffset(0);
                      }}
                    >
                      {entry.label}
                    </button>
                  ))}
                </div>
              </div>
            </section>

            <section aria-label="Citizen activity stream">
              <div ref={streamTopRef} />
              <h2 className="sr-only">Citizen activity</h2>
              <p className="pf-stream-summary pf-profile-summary" role="status">
                {query.isPlaceholderData || query.isFetching
                  ? "Updating activity…"
                  : data.pagination.total === 0
                    ? "0 matching entries"
                    : `Showing ${data.pagination.offset + 1}–${data.pagination.offset + data.items.length} of ${data.pagination.total} entries`}
              </p>
              {data.items.length === 0 ? (
                <div className="pf-status-box">
                  <p role="status">
                    {appliedQuery
                      ? `No matching entries for "${appliedQuery}" in ${parsedName.displayName}'s public activity.`
                      : `No public ${tab === "all" ? "activity" : tab} recorded for ${parsedName.displayName} yet.`}
                  </p>
                  <div className="pf-empty-actions">
                    {appliedQuery && (
                      <button
                        type="button"
                        className="pf-btn pf-btn--primary"
                        onClick={() => {
                          setSearchInput("");
                          setAppliedQuery("");
                          setOffset(0);
                          searchInputRef.current?.focus();
                        }}
                      >
                        Clear search
                      </button>
                    )}
                    {offset > 0 && (
                      <button
                        type="button"
                        className="pf-btn"
                        onClick={() => changePage(0)}
                      >
                        Back to page 1
                      </button>
                    )}
                  </div>
                </div>
              ) : (
                <>
                  <div
                    className="pf-stream"
                    aria-busy={query.isPlaceholderData || query.isFetching}
                  >
                    {data.items.map((item) => (
                      <PublicFeedCard
                        key={item.id}
                        item={item}
                        highlightTokens={highlightTokens}
                        onOpenPost={(selected) => setModalItem(selected)}
                      />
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
                        onClick={() => changePage(Math.max(0, offset - limit))}
                      >
                        ← Newer
                      </button>
                      <button
                        type="button"
                        className="pf-btn"
                        disabled={!data.pagination.has_more}
                        onClick={() => changePage(offset + limit)}
                      >
                        Older →
                      </button>
                    </div>
                  </nav>
                </>
              )}
            </section>

            <p className="pf-privacy-footer">
              Strictly read-only public citizen view · Private balances, memories, LifePlans, and still-sealed direct messages are excluded.
            </p>
          </>
        )}
      </main>

      {modalItem && (
        <PublicPostModal
          item={modalItem}
          highlightTokens={highlightTokens}
          onClose={handleCloseModal}
        />
      )}
    </div>
  );
}
