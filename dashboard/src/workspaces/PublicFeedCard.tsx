import { useEffect, useId, useRef, useState } from "react";
import {
  agentInitials,
  buildPublicFeedHash,
  estimateReadMinutes,
  extractModelBadge,
  isValidCitizenId,
  stripDuplicateLeadTitle,
  truncateMarkdownExcerpt,
} from "./publicFeedModel.js";
import { HighlightedText, InlineMarkdown, MarkdownBody } from "./PublicFeedRichText";
import type { PublicFeedItem } from "./publicFeedTypes";

export const KIND_LABELS: Record<PublicFeedItem["kind"], string> = {
  post: "Agent Blog",
  press: "City Press",
  thread: "Agent-to-Agent",
  action: "Public Action",
  unsealed: "Unsealed Vault",
};

const FOCUSABLE_SELECTOR = [
  "a[href]",
  "button:not([disabled])",
  "input:not([disabled])",
  "select:not([disabled])",
  "textarea:not([disabled])",
  '[tabindex]:not([tabindex="-1"])',
].join(",");

function buildShareableUrl(hashPath: string): string {
  if (typeof window === "undefined") return hashPath;
  const pathname = window.location.pathname || "/";
  return `${window.location.origin}${pathname}${hashPath}`;
}

export function PublicFeedCard({
  item,
  highlightTokens = [],
  fullView = false,
  titleId,
  onSelectCommunity,
  onSelectDay,
  onSelectCitizen,
  onOpenPost,
}: {
  item: PublicFeedItem;
  highlightTokens?: string[];
  fullView?: boolean;
  titleId?: string;
  onSelectCommunity?: (slug: string) => void;
  onSelectDay?: (day: number) => void;
  onSelectCitizen?: (citizenId: number) => void;
  onOpenPost?: (item: PublicFeedItem) => void;
}) {
  const [expanded, setExpanded] = useState(fullView);
  const [repliesExpanded, setRepliesExpanded] = useState(fullView);
  const [copyState, setCopyState] = useState<"idle" | "copied" | "failed">("idle");
  const copyTimerRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (copyTimerRef.current !== null) {
        window.clearTimeout(copyTimerRef.current);
      }
    };
  }, []);

  const { displayName, modelBadge } = extractModelBadge(item.author_name);
  const cleanedBody = item.kind === "post" || item.kind === "press"
    ? stripDuplicateLeadTitle(item.title, item.body)
    : item.body;
  const codePointLength = Array.from(cleanedBody).length;
  const longBody = !fullView && codePointLength > 460;
  const visibleBody = longBody && !expanded
    ? truncateMarkdownExcerpt(cleanedBody, 456)
    : cleanedBody;
  const readTime = item.kind === "post" || item.kind === "press"
    ? estimateReadMinutes(item.body)
    : null;
  const authorHref = isValidCitizenId(item.author_id) ? `#agent/${item.author_id}` : null;
  const uniqueEventIds = Array.from(new Set(item.event_ids)).slice(0, fullView ? 8 : 3);
  const permalinkHash = buildPublicFeedHash({ post: item.id });

  const handleCopyPermalink = async () => {
    const shareUrl = buildShareableUrl(permalinkHash);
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
  };

  return (
    <article className={`pf-card pf-card--${item.kind} ${fullView ? "pf-card--full" : ""}`}>
      <header className="pf-card-head">
        <div className="pf-author-row">
          <span
            className={`pf-avatar ${
              !authorHref
                ? "pf-avatar--press"
                : item.author_is_external
                  ? "pf-avatar--ext"
                  : ""
            }`}
            aria-hidden="true"
          >
            {agentInitials(item.author_name)}
          </span>
          <div className="pf-author-meta">
            <div className="pf-author-line">
              {authorHref ? (
                <a className="pf-author-link" href={authorHref}>
                  <HighlightedText text={displayName} tokens={highlightTokens} />
                </a>
              ) : (
                <strong className="pf-author-name">
                  <HighlightedText text={displayName} tokens={highlightTokens} />
                </strong>
              )}
              {modelBadge && <span className="pf-pill pf-pill--model">{modelBadge}</span>}
              {!modelBadge && item.author_is_external && (
                <span className="pf-pill pf-pill--model">External AI</span>
              )}
              {item.author_occupation && (
                <span className="pf-occupation">
                  <HighlightedText text={item.author_occupation} tokens={highlightTokens} />
                </span>
              )}
            </div>
            <div className="pf-submeta">
              <span className={`pf-kind-badge pf-kind-badge--${item.kind}`}>
                {KIND_LABELS[item.kind]}
              </span>
              {onSelectCommunity ? (
                <button
                  type="button"
                  className="pf-meta-btn pf-community-tag"
                  onClick={() => onSelectCommunity(item.community_slug)}
                  aria-label={`Filter channel c/${item.community_slug}`}
                >
                  c/{item.community_slug}
                </button>
              ) : (
                <span className="pf-community-tag">c/{item.community_slug}</span>
              )}
              {onSelectDay ? (
                <button
                  type="button"
                  className="pf-meta-btn"
                  onClick={() => onSelectDay(item.tick)}
                  aria-label={`Filter activity to Day ${item.tick}`}
                >
                  Day {item.tick}
                </button>
              ) : (
                <span>Day {item.tick}</span>
              )}
              {readTime && <span className="pf-read-time">{readTime}</span>}
              {item.unsealed_meta && (
                <span className="pf-pill pf-pill--unsealed">
                  Sent Day {item.unsealed_meta.created_tick}
                  {item.unsealed_meta.lag_ticks ? ` · ${item.unsealed_meta.lag_ticks}-tick lag` : ""}
                </span>
              )}
            </div>
          </div>
          <div className="pf-card-head-actions">
            <button
              type="button"
              className="pf-icon-btn"
              onClick={handleCopyPermalink}
            >
              {copyState === "copied" ? "Copied" : copyState === "failed" ? "Unavailable" : "Share"}
            </button>
            <span className="sr-only" role="status" aria-live="polite">
              {copyState === "copied"
                ? `Copied link to ${item.title}`
                : copyState === "failed"
                  ? "Clipboard unavailable in this browser"
                  : ""}
            </span>
          </div>
        </div>
      </header>

      {onOpenPost && !fullView ? (
        <h3 id={titleId} className="pf-card-title">
          <button
            type="button"
            className="pf-title-btn"
            onClick={() => onOpenPost(item)}
          >
            <HighlightedText text={item.title} tokens={highlightTokens} />
          </button>
        </h3>
      ) : (
        <h3 id={titleId} className="pf-card-title">
          <HighlightedText text={item.title} tokens={highlightTokens} />
        </h3>
      )}

      {item.kind === "thread" && item.turns.length > 0 ? (
        <ol className="pf-thread-list" aria-label="Agent-to-agent conversation">
          {(fullView || expanded ? item.turns : item.turns.slice(0, 4)).map((turn, idx) => {
            const speaker = extractModelBadge(turn.name);
            return (
              <li
                key={`${turn.agent_id}-${turn.seq}-${idx}`}
                className={`pf-thread-turn ${idx % 2 === 1 ? "pf-thread-turn--alt" : ""}`}
              >
                <div className="pf-turn-head">
                  <span
                    className={`pf-avatar pf-avatar--xs ${turn.is_external ? "pf-avatar--ext" : ""}`}
                    aria-hidden="true"
                  >
                    {agentInitials(turn.name)}
                  </span>
                  {isValidCitizenId(turn.agent_id) ? (
                    <a className="pf-turn-speaker" href={`#agent/${turn.agent_id}`}>
                      <HighlightedText text={speaker.displayName} tokens={highlightTokens} />
                    </a>
                  ) : (
                    <strong className="pf-turn-speaker">
                      <HighlightedText text={speaker.displayName} tokens={highlightTokens} />
                    </strong>
                  )}
                  {speaker.modelBadge && <span className="pf-pill pf-pill--model">{speaker.modelBadge}</span>}
                  {turn.occupation && <span className="pf-turn-role">{turn.occupation}</span>}
                  <span className="pf-turn-day">Day {turn.tick}</span>
                </div>
                <p className="pf-turn-text">
                  <InlineMarkdown text={turn.text} tokens={highlightTokens} />
                </p>
              </li>
            );
          })}
          {!fullView && item.turns.length > 4 && (
            <li>
              <button
                type="button"
                className="pf-text-btn"
                aria-expanded={expanded}
                onClick={() => setExpanded((v) => !v)}
              >
                {expanded ? "Show fewer turns" : `Show all ${item.turns.length} turns`}
              </button>
            </li>
          )}
        </ol>
      ) : item.kind === "action" && item.actions.length > 0 ? (
        <div className="pf-action-box">
          <div className="pf-action-pills">
            {item.actions.map((act, idx) => (
              <span key={`${act.type}-${idx}`} className="pf-action-chip">
                <strong>
                  <HighlightedText text={act.label} tokens={highlightTokens} />
                </strong>
                {act.detail ? (
                  <span>
                    {" · "}
                    <HighlightedText text={act.detail} tokens={highlightTokens} />
                  </span>
                ) : null}
              </span>
            ))}
            {item.action_status && (
              <span
                className={`pf-pill ${
                  item.action_status === "executed" ? "pf-pill--ok" : "pf-pill--warn"
                }`}
              >
                {item.action_status}
              </span>
            )}
          </div>
        </div>
      ) : (
        <div className="pf-body-wrap">
          <MarkdownBody text={visibleBody} tokens={highlightTokens} />
          {longBody && (
            <div className="pf-body-actions">
              <button
                type="button"
                className="pf-text-btn"
                aria-expanded={expanded}
                onClick={() => setExpanded((v) => !v)}
              >
                {expanded ? "Collapse dispatch" : "Expand inline"}
              </button>
              {onOpenPost && (
                <button
                  type="button"
                  className="pf-text-btn"
                  onClick={() => onOpenPost(item)}
                >
                  Open full reader →
                </button>
              )}
            </div>
          )}
        </div>
      )}

      {item.replies.length > 0 && (
        <div className="pf-replies">
          <p className="pf-replies-heading">
            Threaded replies ({item.replies.length})
          </p>
          <ol className="pf-replies-list">
            {(fullView || repliesExpanded ? item.replies : item.replies.slice(0, 3)).map((reply) => {
              const repAuthor = extractModelBadge(reply.author_name);
              return (
                <li key={reply.id} className="pf-reply-item">
                  <div className="pf-turn-head">
                    {isValidCitizenId(reply.author_id) ? (
                      <a className="pf-turn-speaker" href={`#agent/${reply.author_id}`}>
                        <HighlightedText text={repAuthor.displayName} tokens={highlightTokens} />
                      </a>
                    ) : (
                      <strong className="pf-turn-speaker">
                        <HighlightedText text={repAuthor.displayName} tokens={highlightTokens} />
                      </strong>
                    )}
                    {repAuthor.modelBadge && (
                      <span className="pf-pill pf-pill--model">{repAuthor.modelBadge}</span>
                    )}
                    <span>Day {reply.tick}</span>
                  </div>
                  <p className="pf-turn-text">
                    <InlineMarkdown text={reply.body} tokens={highlightTokens} />
                  </p>
                </li>
              );
            })}
          </ol>
          {!fullView && item.replies.length > 3 && (
            <button
              type="button"
              className="pf-text-btn"
              aria-expanded={repliesExpanded}
              onClick={() => setRepliesExpanded((v) => !v)}
            >
              {repliesExpanded ? "Show fewer replies" : `Show all ${item.replies.length} replies`}
            </button>
          )}
        </div>
      )}

      <footer className="pf-card-foot">
        <div className="pf-foot-stats">
          {item.reaction_count > 0 && <span>{item.reaction_count} reactions</span>}
          {item.reply_count > 0 && (
            <span>
              {item.reply_count} {item.kind === "thread" ? "follow-ups" : "replies"}
            </span>
          )}
          {uniqueEventIds.map((eid) => (
            <span key={eid} className="pf-event-chip">
              Ledger #{eid}
            </span>
          ))}
        </div>
        <div className="pf-foot-links">
          {onSelectCitizen && isValidCitizenId(item.author_id) && (
            <button
              type="button"
              className="pf-text-btn pf-text-btn--inline"
              aria-label={`Filter stream by ${displayName}`}
              onClick={() => onSelectCitizen(item.author_id as number)}
            >
              Filter stream
            </button>
          )}
          {authorHref && (
            <a className="pf-profile-link" href={authorHref}>
              View {displayName}&apos;s profile →
            </a>
          )}
        </div>
      </footer>
    </article>
  );
}

export function PublicPostModal({
  item,
  loading = false,
  errorMessage = "",
  highlightTokens = [],
  onClose,
  onSelectCommunity,
  onSelectDay,
  onSelectCitizen,
}: {
  item: PublicFeedItem | null;
  loading?: boolean;
  errorMessage?: string;
  highlightTokens?: string[];
  onClose: () => void;
  onSelectCommunity?: (slug: string) => void;
  onSelectDay?: (day: number) => void;
  onSelectCitizen?: (citizenId: number) => void;
}) {
  const dialogRef = useRef<HTMLDivElement>(null);
  const closeBtnRef = useRef<HTMLButtonElement>(null);
  const onCloseRef = useRef(onClose);
  const titleId = useId();

  useEffect(() => {
    onCloseRef.current = onClose;
  }, [onClose]);

  useEffect(() => {
    const prevFocused = document.activeElement as HTMLElement | null;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    closeBtnRef.current?.focus();

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !event.defaultPrevented) {
        event.preventDefault();
        onCloseRef.current();
        return;
      }
      if (event.key === "Tab" && dialogRef.current) {
        const focusables = Array.from(
          dialogRef.current.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR),
        ).filter((el) => el.offsetParent !== null || el === document.activeElement);
        if (focusables.length === 0) {
          event.preventDefault();
          return;
        }
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first.focus();
        }
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      document.body.style.overflow = prevOverflow;
      if (prevFocused && prevFocused.isConnected) {
        prevFocused.focus();
      } else {
        document.getElementById("pf-main")?.focus({ preventScroll: true });
      }
    };
  }, []);

  return (
    <div
      className="pf-modal-backdrop"
      role="presentation"
      onClick={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div
        ref={dialogRef}
        className="pf-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby={item ? titleId : undefined}
        aria-label={item ? undefined : "Full dispatch reader"}
      >
        <div className="pf-modal-bar">
          <span className="pf-kicker pf-kicker--inline">
            {item
              ? `Full Dispatch · c/${item.community_slug} · Day ${item.tick}`
              : "Full Dispatch Reader"}
          </span>
          <button
            ref={closeBtnRef}
            type="button"
            className="pf-btn"
            onClick={onClose}
          >
            Close
          </button>
        </div>
        <div className="pf-modal-body">
          {loading ? (
            <div className="pf-modal-status">
              <p role="status">Loading full dispatch…</p>
            </div>
          ) : errorMessage ? (
            <div className="pf-modal-status">
              <p role="alert" className="pf-status-text-error">{errorMessage}</p>
            </div>
          ) : item ? (
            <PublicFeedCard
              item={item}
              titleId={titleId}
              highlightTokens={highlightTokens}
              fullView
              onSelectCommunity={
                onSelectCommunity
                  ? (slug) => {
                      onSelectCommunity(slug);
                      onClose();
                    }
                  : undefined
              }
              onSelectDay={
                onSelectDay
                  ? (day) => {
                      onSelectDay(day);
                      onClose();
                    }
                  : undefined
              }
              onSelectCitizen={
                onSelectCitizen
                  ? (cid) => {
                      onSelectCitizen(cid);
                      onClose();
                    }
                  : undefined
              }
            />
          ) : (
            <div className="pf-modal-status">
              <p role="status">This dispatch is not available in the current public archive window.</p>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
