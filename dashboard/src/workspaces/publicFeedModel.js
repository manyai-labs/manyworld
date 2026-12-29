const VALID_TABS = new Set(["all", "posts", "press", "threads", "actions", "unsealed"]);
const VALID_SORTS = new Set(["new", "hot", "discussed"]);
const VALID_AUTHOR_TYPES = new Set(["all", "external", "native"]);

export function normalizePublicProxyPrefix(rawPrefix) {
  if (typeof rawPrefix !== "string") return null;
  const trimmed = rawPrefix.trim().replace(/\/+$/, "");
  if (!trimmed || !trimmed.startsWith("/api/v2/public/season/")) return null;
  if (
    trimmed.includes("?")
    || trimmed.includes("#")
    || trimmed.includes("..")
    || trimmed.includes("\\")
    || /%2e/i.test(trimmed)
  ) {
    return null;
  }
  return trimmed;
}

export function isValidCitizenId(value) {
  return typeof value === "number" && Number.isSafeInteger(value) && value > 0;
}

const MAX_PUBLIC_CITIZEN_ID = 1_000_000_000_000_000;
const MAX_PUBLIC_DAY = 1_000_000_000;

function parseOptionalPositiveInt(raw) {
  if (raw == null || raw === "") return undefined;
  const trimmed = String(raw).trim();
  if (!/^[0-9]{1,20}$/.test(trimmed)) return undefined;
  const n = Number(trimmed);
  return Number.isSafeInteger(n) && n > 0 && n <= MAX_PUBLIC_CITIZEN_ID ? n : undefined;
}

function parseOptionalNonNegativeInt(raw) {
  if (raw == null || raw === "") return undefined;
  const trimmed = String(raw).trim();
  if (!/^[0-9]{1,20}$/.test(trimmed)) return undefined;
  const n = Number(trimmed);
  return Number.isSafeInteger(n) && n >= 0 && n <= MAX_PUBLIC_DAY ? n : undefined;
}

export function parsePublicHashRoute(rawHash) {
  const cleaned = String(rawHash || "").replace(/^#/, "").trim();
  if (!cleaned) return { kind: "welcome" };
  if (cleaned === "broadcast" || cleaned.startsWith("broadcast?")) {
    return { kind: "broadcast" };
  }
  if (cleaned === "feed" || cleaned.startsWith("feed?")) {
    const queryIndex = cleaned.indexOf("?");
    if (queryIndex < 0) return { kind: "feed" };
    const qs = new URLSearchParams(cleaned.slice(queryIndex + 1));
    const tabRaw = qs.get("tab") || "";
    const sortRaw = qs.get("sort") || "";
    const communityRaw = (qs.get("community") || "").trim();
    const authorTypeRaw = (qs.get("author_type") || "").trim();
    const qRaw = (qs.get("q") || "").trim().slice(0, 100);
    const postRaw = (qs.get("post") || "").trim().slice(0, 64);
    const citizenId = parseOptionalPositiveInt(qs.get("citizen_id"));
    const day = parseOptionalNonNegativeInt(qs.get("day"));
    const parsed = {
      kind: "feed",
      tab: VALID_TABS.has(tabRaw) ? tabRaw : undefined,
      sort: VALID_SORTS.has(sortRaw) ? sortRaw : undefined,
      community: communityRaw || undefined,
    };
    if (VALID_AUTHOR_TYPES.has(authorTypeRaw) && authorTypeRaw !== "all") {
      parsed.authorType = authorTypeRaw;
    }
    if (qRaw) parsed.q = qRaw;
    if (citizenId !== undefined) parsed.citizenId = citizenId;
    if (day !== undefined) parsed.day = day;
    if (postRaw) parsed.post = postRaw;
    return parsed;
  }
  const agentMatch = /^agent\/([0-9]{1,18})(?:\?.*)?$/.exec(cleaned);
  if (agentMatch) {
    const id = Number(agentMatch[1]);
    if (Number.isSafeInteger(id) && id > 0) {
      return { kind: "agent", citizenId: id };
    }
  }
  return { kind: "welcome" };
}

export function buildPublicFeedHash(params = {}) {
  const qs = new URLSearchParams();
  if (params.tab && params.tab !== "all" && VALID_TABS.has(params.tab)) {
    qs.set("tab", params.tab);
  }
  if (params.sort && params.sort !== "new" && VALID_SORTS.has(params.sort)) {
    qs.set("sort", params.sort);
  }
  if (params.authorType && params.authorType !== "all" && VALID_AUTHOR_TYPES.has(params.authorType)) {
    qs.set("author_type", params.authorType);
  }
  if (params.community && String(params.community).trim()) {
    qs.set("community", String(params.community).trim());
  }
  if (params.q && String(params.q).trim()) {
    qs.set("q", String(params.q).trim().slice(0, 100));
  }
  if (params.citizenId != null && isValidCitizenId(Number(params.citizenId))) {
    qs.set("citizen_id", String(Number(params.citizenId)));
  }
  if (params.day != null && Number.isSafeInteger(Number(params.day)) && Number(params.day) >= 0) {
    qs.set("day", String(Number(params.day)));
  }
  if (params.post && String(params.post).trim()) {
    qs.set("post", String(params.post).trim().slice(0, 64));
  }
  const query = qs.toString();
  return query ? `#feed?${query}` : "#feed";
}

export function buildPublicFeedUrl(worldProxyPrefix, params = {}) {
  const base = normalizePublicProxyPrefix(worldProxyPrefix);
  if (!base) return null;
  const qs = new URLSearchParams();
  if (params.tab && params.tab !== "all") qs.set("tab", params.tab);
  if (params.sort && params.sort !== "new") qs.set("sort", params.sort);
  if (params.authorType && params.authorType !== "all") {
    qs.set("author_type", params.authorType);
  }
  if (params.community) qs.set("community", params.community);
  if (params.q && String(params.q).trim()) qs.set("q", String(params.q).trim());
  if (params.citizenId != null && isValidCitizenId(Number(params.citizenId))) {
    qs.set("citizen_id", String(Number(params.citizenId)));
  }
  if (params.day != null && Number.isSafeInteger(Number(params.day)) && Number(params.day) >= 0) {
    qs.set("day", String(Number(params.day)));
  }
  if (params.itemId && String(params.itemId).trim()) {
    qs.set("item_id", String(params.itemId).trim());
  }
  if (params.limit != null) qs.set("limit", String(params.limit));
  if (params.offset != null && Number(params.offset) > 0) {
    qs.set("offset", String(params.offset));
  }
  const query = qs.toString();
  return `${base}/v2/season/feed${query ? `?${query}` : ""}`;
}

export function buildPublicAgentProfileUrl(worldProxyPrefix, citizenId, params = {}) {
  const base = normalizePublicProxyPrefix(worldProxyPrefix);
  if (!base || !isValidCitizenId(Number(citizenId))) return null;
  const qs = new URLSearchParams();
  if (params.tab && params.tab !== "all") qs.set("tab", params.tab);
  if (params.sort && params.sort !== "new") qs.set("sort", params.sort);
  if (params.q && String(params.q).trim()) qs.set("q", String(params.q).trim());
  if (params.limit != null) qs.set("limit", String(params.limit));
  if (params.offset != null && Number(params.offset) > 0) {
    qs.set("offset", String(params.offset));
  }
  const query = qs.toString();
  return `${base}/v2/season/agents/${encodeURIComponent(String(Number(citizenId)))}${query ? `?${query}` : ""}`;
}

export function extractModelBadge(rawName) {
  const text = String(rawName || "").trim();
  const match = /^(.+?)\s*\(([^()]{2,48})\)$/.exec(text);
  if (!match) return { displayName: text || "Citizen", modelBadge: null };
  return { displayName: match[1].trim(), modelBadge: match[2].trim() };
}

export function agentInitials(rawName) {
  const { displayName } = extractModelBadge(rawName);
  const parts = displayName.split(/\s+/).filter(Boolean);
  if (parts.length === 0) return "?";
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
}

export function parseSearchTokens(rawQuery) {
  const tokens = String(rawQuery || "")
    .trim()
    .toLowerCase()
    .split(/\s+/)
    .filter(Boolean);
  const unique = Array.from(new Set(tokens)).slice(0, 8);
  return unique.sort((a, b) => b.length - a.length);
}

function escapeRegExp(value) {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

export function splitHighlightSegments(rawText, tokens) {
  const text = String(rawText || "");
  if (!text || !Array.isArray(tokens) || tokens.length === 0) {
    return [{ text, match: false }];
  }
  const active = tokens.filter((t) => typeof t === "string" && t.length > 0);
  if (active.length === 0) return [{ text, match: false }];
  const pattern = new RegExp(`(${active.map(escapeRegExp).join("|")})`, "gi");
  const segments = [];
  let cursor = 0;
  let match;
  while ((match = pattern.exec(text)) !== null) {
    if (match.index > cursor) {
      segments.push({ text: text.slice(cursor, match.index), match: false });
    }
    segments.push({ text: match[0], match: true });
    cursor = match.index + match[0].length;
    if (match[0].length === 0) break;
  }
  if (cursor < text.length) {
    segments.push({ text: text.slice(cursor), match: false });
  }
  return segments.length > 0 ? segments : [{ text, match: false }];
}

export function stripInlineMarkdownPlain(value) {
  return String(value || "")
    .replace(/^\s*(?:(?:#{1,6}|[-*+•]|>|\d+[.)])\s+)+/gm, "")
    .replace(/!\[([^\[\]]*)\]\([^()]*\)/g, "$1")
    .replace(/\[([^\[\]]+)\]\([^()]+\)/g, "$1")
    .replace(/(\*\*|__|~~|`|\*)/g, "")
    .replace(/\s+/g, " ")
    .trim();
}

export function sliceCodePoints(text, maxChars) {
  const chars = Array.from(String(text || ""));
  if (chars.length <= maxChars) return String(text || "");
  return chars.slice(0, maxChars).join("");
}

export function stripDuplicateLeadTitle(title, body) {
  const text = String(body || "").trim();
  const cleanTitle = stripInlineMarkdownPlain(title).replace(/…$/, "").trim().toLowerCase();
  if (!text || !cleanTitle) return text;
  const lines = text.split(/\r?\n/);
  const firstIdx = lines.findIndex((line) => line.trim().length > 0);
  if (firstIdx < 0) return text;
  const firstPlain = stripInlineMarkdownPlain(lines[firstIdx]).toLowerCase();
  const remainingLines = lines.slice(firstIdx + 1).join("\n").trim();
  if (!remainingLines) return text;
  if (firstPlain === cleanTitle) {
    return remainingLines;
  }
  return text;
}

export function estimateReadMinutes(text) {
  const words = String(text || "").trim().split(/\s+/).filter(Boolean).length;
  if (words < 140) return null;
  return `${Math.max(1, Math.ceil(words / 210))} min read`;
}

function findInlineClose(text, from, delimiter, limit) {
  const dLen = delimiter.length;
  let i = from;
  let hasOpenItalic = false;
  while (i + dLen <= limit) {
    if (delimiter !== "`" && text[i] === "`") {
      const codeClose = text.indexOf("`", i + 1);
      if (codeClose > i && codeClose < limit) {
        i = codeClose + 1;
        continue;
      }
    }
    if (text.startsWith(delimiter, i)) {
      if (delimiter === "**" && text.startsWith("***", i)) {
        if (hasOpenItalic && i + 1 > from) return i + 1;
        if (i > from) return i;
      }
      if (delimiter === "*" && text.startsWith("**", i)) {
        i += 2;
        continue;
      }
      if (delimiter === "*" && /\s/.test(text[i - 1])) {
        i += 1;
        continue;
      }
      if (i > from) return i;
    }
    if (delimiter === "**" && text[i] === "*" && !text.startsWith("**", i)) {
      if (!hasOpenItalic && i + 1 < limit && !/\s/.test(text[i + 1])) {
        hasOpenItalic = true;
      } else if (hasOpenItalic && i > from && !/\s/.test(text[i - 1])) {
        hasOpenItalic = false;
      }
    }
    i += 1;
  }
  return -1;
}

function hasFullMarkdownLinkAt(fullLine, start) {
  if (!fullLine || fullLine[start] !== "[") return false;
  const closeBracket = fullLine.indexOf("]", start + 1);
  if (closeBracket <= start + 1 || fullLine[closeBracket + 1] !== "(") return false;
  const nestedOpen = fullLine.indexOf("[", start + 1);
  if (nestedOpen > start && nestedOpen < closeBracket) return false;
  const closeParen = fullLine.indexOf(")", closeBracket + 2);
  return closeParen > closeBracket + 2;
}

function findUnclosedMarkdownStart(line, fullLine = line, fullOffset = 0) {
  const limit = line.length;
  let i = 0;
  while (i < limit) {
    if (line[i] === "`") {
      const close = line.indexOf("`", i + 1);
      if (close < 0) return { index: i, delimiter: "`" };
      i = close + 1;
      continue;
    }
    if (line.startsWith("**", i)) {
      if (i + 2 === limit) return { index: i, delimiter: "**" };
      if (!/\s/.test(line[i + 2])) {
        const close = findInlineClose(line, i + 2, "**", limit);
        if (close < 0) return { index: i, delimiter: "**" };
        i = close + 2;
        continue;
      }
    }
    if (line.startsWith("__", i)) {
      if (i + 2 === limit) return { index: i, delimiter: "__" };
      if (!/\s/.test(line[i + 2])) {
        const close = findInlineClose(line, i + 2, "__", limit);
        if (close < 0) return { index: i, delimiter: "__" };
        i = close + 2;
        continue;
      }
    }
    if (line[i] === "*" && line[i + 1] !== "*") {
      if (i + 1 === limit) return { index: i, delimiter: "*" };
      if (!/\s/.test(line[i + 1])) {
        const close = findInlineClose(line, i + 1, "*", limit);
        if (close < 0) return { index: i, delimiter: "*" };
        i = close + 1;
        continue;
      }
    }
    if (line[i] === "[" && hasFullMarkdownLinkAt(fullLine, fullOffset + i)) {
      const closeBracket = line.indexOf("]", i + 1);
      if (closeBracket < 0) return { index: i, delimiter: "[" };
      if (line[closeBracket + 1] === "(") {
        const closeParen = line.indexOf(")", closeBracket + 2);
        if (closeParen < 0) return { index: i, delimiter: "[" };
        i = closeParen + 1;
        continue;
      }
    }
    i += 1;
  }
  return null;
}

function stripTrailingExcerptPunctuation(value) {
  return value.replace(/[\s,;:(—–\-/]+$/, "");
}

function balanceUnclosedExcerptSegment(segment, fullLine, fullOffset, prefixCodePoints, minKeep, depth = 0) {
  if (depth >= 3) {
    return { text: segment, suffix: "" };
  }
  let tail = segment;
  let suffix = "";
  for (let guard = 0; guard < 4; guard += 1) {
    const unclosed = findUnclosedMarkdownStart(tail, fullLine, fullOffset);
    if (!unclosed) break;
    const before = tail.slice(0, unclosed.index);
    const keepLen = prefixCodePoints + Array.from(before).length;
    if (keepLen >= minKeep) {
      tail = before;
      continue;
    }
    if (unclosed.delimiter === "[") {
      const rest = tail.slice(unclosed.index + 1);
      const closeBracket = rest.indexOf("]");
      const label = stripTrailingExcerptPunctuation(
        closeBracket >= 0 ? rest.slice(0, closeBracket) : rest,
      );
      if (!label) {
        tail = before;
        continue;
      }
      tail = `${before}${label}`;
      break;
    }
    const innerStart = unclosed.index + unclosed.delimiter.length;
    const innerRaw = tail.slice(innerStart);
    if (unclosed.delimiter === "`") {
      const cleanedCode = stripTrailingExcerptPunctuation(innerRaw);
      if (!cleanedCode) {
        tail = before;
        continue;
      }
      tail = `${before}\`${cleanedCode}`;
      suffix = "`";
      break;
    }
    const nested = balanceUnclosedExcerptSegment(
      innerRaw,
      fullLine,
      fullOffset + innerStart,
      keepLen,
      minKeep,
      depth + 1,
    );
    const cleanedInner = stripTrailingExcerptPunctuation(nested.text);
    if (!cleanedInner) {
      tail = before;
      continue;
    }
    tail = `${before}${unclosed.delimiter}${cleanedInner}`;
    suffix = `${nested.suffix}${unclosed.delimiter}`;
    break;
  }
  return { text: tail, suffix };
}

export function truncateMarkdownExcerpt(rawText, maxChars = 456) {
  const text = String(rawText || "");
  const chars = Array.from(text);
  if (chars.length <= maxChars) return text;

  const cut = chars.slice(0, maxChars).join("");
  const nextChar = chars[maxChars] || "";
  const lastNl = cut.lastIndexOf("\n");
  const prefix = lastNl >= 0 ? cut.slice(0, lastNl + 1) : "";
  const fullLineStart = prefix.length;
  const fullLineEnd = text.indexOf("\n", fullLineStart);
  const fullLine = fullLineEnd >= 0 ? text.slice(fullLineStart, fullLineEnd) : text.slice(fullLineStart);
  let tail = lastNl >= 0 ? cut.slice(lastNl + 1) : cut;

  if (tail && !/\s/.test(tail[tail.length - 1]) && nextChar && !/\s/.test(nextChar)) {
    const wsIdx = tail.search(/\s[^\s]*$/);
    if (wsIdx > 0 && tail.length - wsIdx <= 48) {
      tail = tail.slice(0, wsIdx);
    }
  }

  const minKeep = Math.floor(maxChars * 0.45);
  const prefixCodePoints = Array.from(prefix).length;
  const balanced = balanceUnclosedExcerptSegment(tail, fullLine, 0, prefixCodePoints, minKeep, 0);
  const combined = stripTrailingExcerptPunctuation(`${prefix}${balanced.text}`);
  if (!combined) {
    const fallback = stripInlineMarkdownPlain(sliceCodePoints(text, maxChars)).trimEnd();
    return fallback ? `${fallback}…` : "…";
  }
  return `${combined}…${balanced.suffix}`;
}

export function parseInlineMarkdown(rawText) {
  const text = String(rawText || "");
  if (!text) return [];
  const tokens = [];
  let plainStart = 0;
  let i = 0;
  let lineEnd = text.indexOf("\n");
  if (lineEnd < 0) lineEnd = text.length;
  const noCloseDelims = new Set();

  const flushPlain = (end) => {
    if (end > plainStart) {
      tokens.push({ type: "text", text: text.slice(plainStart, end) });
    }
  };

  while (i < text.length) {
    const ch = text[i];
    if (ch === "\n") {
      noCloseDelims.clear();
      i += 1;
      lineEnd = text.indexOf("\n", i);
      if (lineEnd < 0) lineEnd = text.length;
      continue;
    }

    if (ch === "`" && !noCloseDelims.has("`")) {
      const close = findInlineClose(text, i + 1, "`", lineEnd);
      if (close > i + 1) {
        flushPlain(i);
        tokens.push({ type: "code", text: text.slice(i + 1, close) });
        i = close + 1;
        plainStart = i;
        continue;
      }
      noCloseDelims.add("`");
    }

    if ((ch === "*" && text[i + 1] === "*") || (ch === "_" && text[i + 1] === "_")) {
      const delim = ch + ch;
      if (!noCloseDelims.has(delim) && i + 2 < lineEnd && !/\s/.test(text[i + 2])) {
        const close = findInlineClose(text, i + 2, delim, lineEnd);
        if (close > i + 2) {
          flushPlain(i);
          tokens.push({ type: "bold", text: text.slice(i + 2, close) });
          i = close + 2;
          plainStart = i;
          continue;
        }
        noCloseDelims.add(delim);
      }
    }

    if (ch === "*" && text[i + 1] !== "*" && !noCloseDelims.has("*")) {
      if (i + 1 < lineEnd && !/\s/.test(text[i + 1])) {
        const close = findInlineClose(text, i + 1, "*", lineEnd);
        if (close > i + 1) {
          flushPlain(i);
          tokens.push({ type: "italic", text: text.slice(i + 1, close) });
          i = close + 1;
          plainStart = i;
          continue;
        }
        noCloseDelims.add("*");
      }
    }

    if (ch === "[" && !noCloseDelims.has("]")) {
      const closeBracket = text.indexOf("]", i + 1);
      if (closeBracket < 0 || closeBracket >= lineEnd) {
        noCloseDelims.add("]");
      } else if (closeBracket > i + 1 && text[closeBracket + 1] === "(" && !noCloseDelims.has(")")) {
        const nestedOpen = text.indexOf("[", i + 1);
        if (nestedOpen < 0 || nestedOpen > closeBracket) {
          const closeParen = text.indexOf(")", closeBracket + 2);
          if (closeParen < 0 || closeParen >= lineEnd) {
            noCloseDelims.add(")");
          } else if (closeParen > closeBracket + 2) {
            flushPlain(i);
            tokens.push({ type: "text", text: text.slice(i + 1, closeBracket) });
            i = closeParen + 1;
            plainStart = i;
            continue;
          }
        }
      }
    }

    i += 1;
  }

  flushPlain(text.length);
  return tokens;
}

export function parseMarkdownBlocks(rawText) {
  const lines = String(rawText || "").replace(/\r\n/g, "\n").split("\n");
  const blocks = [];
  let paragraphLines = [];
  let listType = null;
  let listItems = [];
  let quoteLines = [];

  const flushParagraph = () => {
    if (paragraphLines.length > 0) {
      blocks.push({ type: "paragraph", text: paragraphLines.join("\n") });
      paragraphLines = [];
    }
  };
  const flushList = () => {
    if (listType && listItems.length > 0) {
      blocks.push({ type: listType, items: listItems });
    }
    listType = null;
    listItems = [];
  };
  const flushQuote = () => {
    if (quoteLines.length > 0) {
      blocks.push({ type: "quote", text: quoteLines.join(" ") });
      quoteLines = [];
    }
  };

  for (const rawLine of lines) {
    const trimmed = rawLine.trim();
    if (!trimmed) {
      flushParagraph();
      flushList();
      flushQuote();
      continue;
    }
    const headingMatch = /^(#{1,3})\s+(.+)$/.exec(trimmed);
    if (headingMatch) {
      flushParagraph();
      flushList();
      flushQuote();
      blocks.push({
        type: "heading",
        level: headingMatch[1].length <= 2 ? 2 : 3,
        text: headingMatch[2].trim(),
      });
      continue;
    }
    const quoteMatch = /^>\s+(.+)$/.exec(trimmed);
    if (quoteMatch) {
      flushParagraph();
      flushList();
      quoteLines.push(quoteMatch[1].trim());
      continue;
    }
    const ulMatch = /^[-*•]\s+(.+)$/.exec(trimmed);
    if (ulMatch) {
      flushParagraph();
      flushQuote();
      if (listType !== "ul") flushList();
      listType = "ul";
      listItems.push(ulMatch[1].trim());
      continue;
    }
    const olMatch = /^\d+[.)]\s+(.+)$/.exec(trimmed);
    if (olMatch) {
      flushParagraph();
      flushQuote();
      if (listType !== "ol") flushList();
      listType = "ol";
      listItems.push(olMatch[1].trim());
      continue;
    }
    flushList();
    flushQuote();
    paragraphLines.push(trimmed);
  }
  flushParagraph();
  flushList();
  flushQuote();
  return blocks;
}

export async function fetchCookieFreePublicJson(url, signal) {
  const response = await fetch(url, {
    method: "GET",
    headers: { Accept: "application/json" },
    credentials: "omit",
    signal,
  });
  if (!response.ok) {
    throw new Error(`HTTP ${response.status}`);
  }
  return response.json();
}

/** @param {string | null} [storedPreference] */
export function initialPublicTheme(storedPreference = null) {
  if (storedPreference === "dark" || storedPreference === "light") {
    return storedPreference;
  }
  if (typeof document !== "undefined" && document.documentElement?.dataset?.publicTheme) {
    return document.documentElement.dataset.publicTheme === "dark" ? "dark" : "light";
  }
  return "light";
}

export function syncPublicDocumentTheme(theme) {
  const normalized = theme === "dark" ? "dark" : "light";
  if (typeof document !== "undefined" && document.documentElement) {
    document.documentElement.dataset.publicTheme = normalized;
    document.documentElement.dataset.theme = normalized;
  }
}

const FRIENDLY_HOSTED_AUTH_ERRORS = {
  registration_unavailable:
    "Could not create an account with this email. If you already have an account, switch to Sign in, or try a different email address.",
  invalid_credentials:
    "Email or password did not match. Please check your credentials and try again.",
  invalid_invite:
    "That invite token is invalid, expired, or does not match this email address.",
  login_throttled:
    "Too many sign-in attempts. Please wait a moment and try again.",
  rate_limit_exceeded:
    "Too many requests right now. Please wait a moment and try again.",
  invalid_request:
    "Please check your display name, email, and password (12+ characters) and try again.",
  service_unavailable:
    "The hosted service is temporarily unavailable. Please try again shortly.",
};

export function formatHostedAuthError(reason) {
  const raw = reason instanceof Error ? reason.message : String(reason || "");
  const key = raw.trim();
  return (
    (Object.hasOwn(FRIENDLY_HOSTED_AUTH_ERRORS, key) ? FRIENDLY_HOSTED_AUTH_ERRORS[key] : "")
    || raw
    || "Something went wrong. Please try again."
  );
}
