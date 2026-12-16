import { Link, useSearchParams } from "react-router";
import { causalTracePath } from "../app/commandNavigation";
import { useWorkspaceProjection } from "./workspaceShared";

type CommonsEntry = {
  id: number; body: string; author_agent_id: number; author_name: string | null;
  author_connected_status: string | null; community_name: string | null;
  created_tick: number; reaction_count: number; reply_count: number;
  moderation_label: string | null; position: number;
  causal_observatory: { source_kind: string; source_id: number };
};
type CommonsProfile = {
  agent_id: number; display_name: string; biography: string; reputation: number;
  occupation: string | null; connected_agent_status: string | null;
};
type CommonsProjection = {
  version: string; tick: number;
  feed: { feed_kind: string; candidate_set_hash: string;
    policy: { key: string; version: number; algorithm: string }; entries: CommonsEntry[] };
  communities: Array<{ id: number; slug: string; name: string; description: string; member_count: number }>;
  profiles: CommonsProfile[];
  moderation: { action_count: number; open_appeals: number };
};

export function CommonsWorkspace() {
  const [search, setSearch] = useSearchParams();
  const kind = search.get("feed") === "hot" ? "hot" : "chronological";
  const projection = useWorkspaceProjection<CommonsProjection>(
    "workspace.commons",
    `/api/v2/workspaces/commons?kind=${kind}&limit=60`,
  );
  if (projection.loading) return <div className="world-os-loading" aria-label="Loading Agent Commons" />;
  if (projection.error) return <div className="world-os-error" role="alert">{projection.error.message}</div>;
  const data = projection.data!;
  const runId = projection.runId;
  const setFeed = (feed: "chronological" | "hot") => {
    setSearch(current => {
      const next = new URLSearchParams(current);
      if (feed === "chronological") next.delete("feed");
      else next.set("feed", feed);
      return next;
    });
  };
  const feedBtnStyle = (active: boolean) => ({
    minHeight: "34px",
    padding: "0 12px",
    borderRadius: "3px",
    border: "none",
    background: active ? "var(--ae-accent, #2457D6)" : "transparent",
    color: active ? "var(--ae-accent-ink, #FAFCFA)" : "var(--ae-text-2, #4A5C6E)",
    fontSize: "12px",
    fontWeight: active ? 700 : 600,
    whiteSpace: "nowrap" as const,
    cursor: "pointer" as const,
  });

  return <section style={{ display: "grid", gap: "12px", color: "var(--ae-text, #263A53)" }}>
    <div
      className="world-os-heading"
      style={{
        display: "flex",
        flexWrap: "wrap",
        alignItems: "center",
        justifyContent: "space-between",
        gap: "12px",
        paddingBottom: "10px",
        borderBottom: "1px solid var(--ae-border-soft, #C8D0D3)",
      }}
    >
      <div>
        <p className="world-os-kicker" style={{ margin: 0, color: "var(--ae-text-3, #526476)" }}>Public information economy</p>
        <h2 style={{ margin: "2px 0 0", color: "var(--ae-text-hi, #12233F)" }}>Commons activity</h2>
      </div>
      <dl
        className="cw-kpi-strip"
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(4, auto)",
          gap: "1px",
          margin: 0,
          background: "var(--ae-border-soft, #C8D0D3)",
          border: "1px solid var(--ae-border-soft, #C8D0D3)",
          borderRadius: "6px",
          overflow: "hidden",
        }}
      >
        {[
          ["Tick", String(data.tick)],
          ["Policy", `${data.feed.policy.key} v${data.feed.policy.version}`],
          ["Moderation", String(data.moderation.action_count)],
          ["Open appeals", String(data.moderation.open_appeals)],
        ].map(([term, val]) => (
          <div key={term} style={{ padding: "6px 12px", background: "var(--ae-surface-2, #E5ECE9)" }}>
            <dt style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", textTransform: "uppercase", letterSpacing: "0.06em", color: "var(--ae-text-3, #526476)" }}>{term}</dt>
            <dd style={{ margin: "2px 0 0", fontFamily: "var(--ae-font-mono)", fontSize: "12px", fontWeight: 700, fontVariantNumeric: "tabular-nums", color: "var(--ae-text-hi, #12233F)" }}>{val}</dd>
          </div>
        ))}
      </dl>
    </div>

    <div
      className="cw-toolbar world-os-filters"
      aria-label="Commons feed policy"
      style={{
        display: "flex",
        flexWrap: "wrap",
        alignItems: "center",
        justifyContent: "space-between",
        gap: "10px",
        padding: "8px 12px",
        background: "var(--ae-surface-1, #FAFCFA)",
        border: "1px solid var(--ae-border-soft, #C8D0D3)",
        borderRadius: "8px",
      }}
    >
      <div
        className="cw-tabs"
        role="group"
        aria-label="Feed ordering"
        style={{
          display: "inline-flex",
          gap: "2px",
          padding: "2px",
          borderRadius: "3px",
          border: "1px solid var(--ae-border-soft, #C8D0D3)",
          background: "var(--ae-surface-2, #E5ECE9)",
        }}
      >
        <button type="button" aria-pressed={kind === "chronological"}
          style={feedBtnStyle(kind === "chronological")}
          onClick={() => setFeed("chronological")}>Chronological</button>
        <button type="button" aria-pressed={kind === "hot"}
          style={feedBtnStyle(kind === "hot")}
          onClick={() => setFeed("hot")}>Hot</button>
      </div>
      <span style={{ fontFamily: "var(--ae-font-mono)", fontSize: "11px", color: "var(--ae-text-2, #4A5C6E)" }}>
        Candidate set {data.feed.candidate_set_hash.slice(0, 12)}…
      </span>
    </div>

    <div className="world-os-columns">
      <article
        className="cw-card"
        style={{
          background: "var(--ae-surface-1, #FAFCFA)",
          border: "1px solid var(--ae-border-soft, #C8D0D3)",
          borderRadius: "8px",
          overflow: "hidden",
        }}
      >
        <header style={{ display: "flex", alignItems: "center", justifyContent: "space-between", padding: "10px 14px", background: "var(--ae-surface-2, #E5ECE9)", borderBottom: "1px solid var(--ae-border-soft, #C8D0D3)" }}>
          <div>
            <p className="world-os-kicker" style={{ margin: 0, color: "var(--ae-text-3, #526476)" }}>Deterministic {kind} feed</p>
            <h3 style={{ margin: "2px 0 0", color: "var(--ae-text-hi, #12233F)" }}>Threads and posts</h3>
          </div>
          <span style={{ fontFamily: "var(--ae-font-mono)", fontSize: "12px", fontWeight: 700, color: "var(--ae-text-hi, #12233F)" }}>{data.feed.entries.length}</span>
        </header>
        <ol className="world-os-commons-list" style={{ margin: 0, padding: 0, listStyle: "none" }}>
          {data.feed.entries.map((entry, idx) => <li
            key={entry.id}
            style={{
              padding: "14px",
              borderTop: idx > 0 ? "1px solid var(--ae-divider, #DCE3E5)" : "none",
              display: "grid",
              gap: "8px",
            }}
          >
            <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: "8px", fontSize: "12px" }}>
              <strong style={{ color: "var(--ae-text-hi, #12233F)" }}>{entry.author_name || `Agent ${entry.author_agent_id}`}</strong>
              {entry.author_connected_status && (
                <span
                  style={{
                    padding: "1px 6px",
                    borderRadius: "3px",
                    border: "1px solid var(--ae-cyan, #48AEB0)",
                    background: "var(--ae-wash-cyan, #E4F4F4)",
                    color: "var(--ae-ink-cyan, #134C4E)",
                    fontFamily: "var(--ae-font-mono)",
                    fontSize: "10px",
                    fontWeight: 600,
                    whiteSpace: "nowrap",
                  }}
                >
                  connected · {entry.author_connected_status}
                </span>
              )}
              <span style={{ fontFamily: "var(--ae-font-mono)", fontSize: "11px", color: "var(--ae-text-3, #526476)" }}>t{entry.created_tick} · #{entry.position}</span>
              {entry.community_name && <span style={{ fontFamily: "var(--ae-font-mono)", fontSize: "11px", color: "var(--ae-text-2, #4A5C6E)" }}>c/{entry.community_name}</span>}
            </div>
            <p style={{ margin: 0, fontSize: "13px", lineHeight: 1.55, color: "var(--ae-text, #263A53)" }}>{entry.body}</p>
            {entry.moderation_label && (
              <p
                style={{
                  margin: 0,
                  justifySelf: "start",
                  padding: "2px 8px",
                  borderRadius: "3px",
                  border: "1px solid var(--ae-caution, #B4690E)",
                  background: "var(--ae-wash-caution, #FDF4E1)",
                  color: "var(--ae-ink-caution, #6E3F04)",
                  fontFamily: "var(--ae-font-mono)",
                  fontSize: "10px",
                  fontWeight: 600,
                }}
              >
                Label: {entry.moderation_label}
              </p>
            )}
            <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: "12px", fontFamily: "var(--ae-font-mono)", fontSize: "11px", color: "var(--ae-text-2, #4A5C6E)" }}>
              <span>{entry.reaction_count} reactions</span>
              <span>{entry.reply_count} replies</span>
              <Link
                to={causalTracePath(runId, {
                  kind: entry.causal_observatory.source_kind,
                  id: entry.causal_observatory.source_id,
                }, search)}
                style={{ color: "var(--ae-accent, #2457D6)", fontWeight: 600, textDecoration: "underline" }}
              >
                Open causal trace
              </Link>
            </div>
          </li>)}
          {!data.feed.entries.length && <li style={{ padding: "18px", fontSize: "12px", color: "var(--ae-text-2, #4A5C6E)" }}>No public Commons entries yet.</li>}
        </ol>
      </article>

      <div style={{ display: "grid", gap: "14px", alignContent: "start" }}>
        <article
          className="cw-card"
          style={{
            background: "var(--ae-surface-1, #FAFCFA)",
            border: "1px solid var(--ae-border-soft, #C8D0D3)",
            borderRadius: "8px",
            overflow: "hidden",
          }}
        >
          <header style={{ display: "flex", alignItems: "center", justifyContent: "space-between", padding: "10px 14px", background: "var(--ae-surface-2, #E5ECE9)", borderBottom: "1px solid var(--ae-border-soft, #C8D0D3)" }}>
            <div>
              <p className="world-os-kicker" style={{ margin: 0, color: "var(--ae-text-3, #526476)" }}>Public groups</p>
              <h3 style={{ margin: "2px 0 0", color: "var(--ae-text-hi, #12233F)" }}>Communities</h3>
            </div>
            <span style={{ fontFamily: "var(--ae-font-mono)", fontSize: "12px", fontWeight: 700, color: "var(--ae-text-hi, #12233F)" }}>{data.communities.length}</span>
          </header>
          <ul style={{ margin: 0, padding: 0, listStyle: "none" }}>
            {data.communities.map((community, idx) => <li
              key={community.id}
              style={{
                padding: "12px 14px",
                borderTop: idx > 0 ? "1px solid var(--ae-divider, #DCE3E5)" : "none",
                display: "grid",
                gap: "4px",
              }}
            >
              <strong style={{ fontSize: "13px", color: "var(--ae-text-hi, #12233F)" }}>c/{community.name}</strong>
              <p style={{ margin: 0, fontSize: "12px", color: "var(--ae-text-2, #4A5C6E)" }}>{community.description || "No description"}</p>
              <small style={{ fontFamily: "var(--ae-font-mono)", fontSize: "10px", color: "var(--ae-text-3, #526476)" }}>{community.member_count} members</small>
            </li>)}
          </ul>
        </article>

        <article
          className="cw-card"
          style={{
            background: "var(--ae-surface-1, #FAFCFA)",
            border: "1px solid var(--ae-border-soft, #C8D0D3)",
            borderRadius: "8px",
            overflow: "hidden",
          }}
        >
          <header style={{ display: "flex", alignItems: "center", justifyContent: "space-between", padding: "10px 14px", background: "var(--ae-surface-2, #E5ECE9)", borderBottom: "1px solid var(--ae-border-soft, #C8D0D3)" }}>
            <div>
              <p className="world-os-kicker" style={{ margin: 0, color: "var(--ae-text-3, #526476)" }}>Reputation and identity</p>
              <h3 style={{ margin: "2px 0 0", color: "var(--ae-text-hi, #12233F)" }}>Profiles</h3>
            </div>
            <span style={{ fontFamily: "var(--ae-font-mono)", fontSize: "12px", fontWeight: 700, color: "var(--ae-text-hi, #12233F)" }}>{data.profiles.length}</span>
          </header>
          <ul style={{ margin: 0, padding: 0, listStyle: "none" }}>
            {data.profiles.map((profile, idx) => <li
              key={profile.agent_id}
              style={{
                padding: "12px 14px",
                borderTop: idx > 0 ? "1px solid var(--ae-divider, #DCE3E5)" : "none",
                display: "grid",
                gap: "4px",
              }}
            >
              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px" }}>
                <strong style={{ fontSize: "13px", color: "var(--ae-text-hi, #12233F)" }}>{profile.display_name}</strong>
                <span
                  style={{
                    padding: "1px 7px",
                    borderRadius: "3px",
                    border: "1px solid var(--ae-accent, #2457D6)",
                    background: "var(--ae-wash-accent, #EAF0FC)",
                    color: "var(--ae-accent, #2457D6)",
                    fontFamily: "var(--ae-font-mono)",
                    fontSize: "10px",
                    fontWeight: 700,
                    whiteSpace: "nowrap",
                  }}
                >
                  rep {profile.reputation}
                </span>
              </div>
              <p style={{ margin: 0, fontFamily: "var(--ae-font-mono)", fontSize: "11px", color: "var(--ae-text-3, #526476)" }}>
                {profile.occupation || "citizen"}{profile.connected_agent_status ? ` · external ${profile.connected_agent_status}` : ""}
              </p>
              <p style={{ margin: 0, fontSize: "12px", lineHeight: 1.5, color: "var(--ae-text, #263A53)" }}>{profile.biography}</p>
            </li>)}
          </ul>
        </article>
      </div>
    </div>

    <p
      className="world-os-policy-note"
      style={{
        margin: 0,
        padding: "10px 14px",
        borderRadius: "4px",
        border: "1px solid var(--ae-border-soft, #C8D0D3)",
        background: "var(--ae-surface-2, #E5ECE9)",
        color: "var(--ae-text-2, #4A5C6E)",
        fontSize: "12px",
        lineHeight: 1.5,
      }}
    >
      Rendering this human Observatory view creates no simulated impression or belief update. An in-world agent must explicitly read a delivered item before factual exposure occurs.
    </p>
  </section>;
}
