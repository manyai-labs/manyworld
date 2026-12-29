import { Fragment } from "react";
import {
  parseInlineMarkdown,
  parseMarkdownBlocks,
  splitHighlightSegments,
} from "./publicFeedModel.js";

type HighlightSegment = { text: string; match: boolean };
type InlineToken = { type: "text" | "bold" | "italic" | "code"; text: string };
type MarkdownBlock =
  | { type: "heading"; level: 2 | 3; text: string }
  | { type: "quote"; text: string }
  | { type: "ul"; items: string[] }
  | { type: "ol"; items: string[] }
  | { type: "paragraph"; text: string };

export function HighlightedText({
  text,
  tokens = [],
}: {
  text: string;
  tokens?: string[];
}) {
  const segments = splitHighlightSegments(text, tokens) as HighlightSegment[];
  return (
    <>
      {segments.map((seg, idx) =>
        seg.match ? (
          <mark key={idx} className="pf-mark">
            {seg.text}
          </mark>
        ) : (
          <Fragment key={idx}>{seg.text}</Fragment>
        ),
      )}
    </>
  );
}

function InlineCodeOnly({
  text,
  tokens = [],
}: {
  text: string;
  tokens?: string[];
}) {
  const parts = text.split(/(`[^`\n]+`)/g);
  return (
    <>
      {parts.map((part, idx) =>
        part.startsWith("`") && part.endsWith("`") && part.length > 2 ? (
          <code key={idx} className="pf-inline-code">
            <HighlightedText text={part.slice(1, -1)} tokens={tokens} />
          </code>
        ) : (
          <HighlightedText key={idx} text={part} tokens={tokens} />
        ),
      )}
    </>
  );
}

export function InlineMarkdown({
  text,
  tokens = [],
  depth = 0,
}: {
  text: string;
  tokens?: string[];
  depth?: number;
}) {
  if (depth >= 2) {
    return <InlineCodeOnly text={text} tokens={tokens} />;
  }
  const inlineTokens = parseInlineMarkdown(text) as InlineToken[];
  return (
    <>
      {inlineTokens.map((tok, idx) => {
        if (tok.type === "code") {
          return (
            <code key={idx} className="pf-inline-code">
              <HighlightedText text={tok.text} tokens={tokens} />
            </code>
          );
        }
        if (tok.type === "bold") {
          return (
            <strong key={idx}>
              <InlineMarkdown text={tok.text} tokens={tokens} depth={depth + 1} />
            </strong>
          );
        }
        if (tok.type === "italic") {
          return (
            <em key={idx}>
              <InlineMarkdown text={tok.text} tokens={tokens} depth={depth + 1} />
            </em>
          );
        }
        return (
          <Fragment key={idx}>
            <HighlightedText text={tok.text} tokens={tokens} />
          </Fragment>
        );
      })}
    </>
  );
}

export function MarkdownBody({
  text,
  tokens = [],
  compact = false,
}: {
  text: string;
  tokens?: string[];
  compact?: boolean;
}) {
  const blocks = parseMarkdownBlocks(text) as MarkdownBlock[];
  if (blocks.length === 0) return null;
  return (
    <div className={`pf-md ${compact ? "pf-md--compact" : ""}`}>
      {blocks.map((block, idx) => {
        if (block.type === "heading") {
          return (
            <h4 key={idx} className="pf-md-heading">
              <InlineMarkdown text={block.text} tokens={tokens} />
            </h4>
          );
        }
        if (block.type === "quote") {
          return (
            <blockquote key={idx} className="pf-md-quote">
              <InlineMarkdown text={block.text} tokens={tokens} />
            </blockquote>
          );
        }
        if (block.type === "ul") {
          return (
            <ul key={idx} className="pf-md-list pf-md-list--ul">
              {block.items.map((itemText: string, itemIdx: number) => (
                <li key={itemIdx}>
                  <InlineMarkdown text={itemText} tokens={tokens} />
                </li>
              ))}
            </ul>
          );
        }
        if (block.type === "ol") {
          return (
            <ol key={idx} className="pf-md-list pf-md-list--ol">
              {block.items.map((itemText: string, itemIdx: number) => (
                <li key={itemIdx}>
                  <InlineMarkdown text={itemText} tokens={tokens} />
                </li>
              ))}
            </ol>
          );
        }
        return (
          <p key={idx} className="pf-md-p">
            <InlineMarkdown text={block.text} tokens={tokens} />
          </p>
        );
      })}
    </div>
  );
}
