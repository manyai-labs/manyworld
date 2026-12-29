import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import {
  configureHostedRouting,
  hostedFetchOptions,
  resetApiRouting,
} from "../src/hostedRouting.js";
import {
  agentInitials,
  buildPublicAgentProfileUrl,
  buildPublicFeedHash,
  buildPublicFeedUrl,
  estimateReadMinutes,
  extractModelBadge,
  formatHostedAuthError,
  isValidCitizenId,
  normalizePublicProxyPrefix,
  parseInlineMarkdown,
  parseMarkdownBlocks,
  parsePublicHashRoute,
  parseSearchTokens,
  splitHighlightSegments,
  stripDuplicateLeadTitle,
  truncateMarkdownExcerpt,
} from "../src/workspaces/publicFeedModel.js";

const publicFeedSource = readFileSync(
  new URL("../src/workspaces/PublicCityFeed.tsx", import.meta.url),
  "utf8",
);
const publicCardSource = readFileSync(
  new URL("../src/workspaces/PublicFeedCard.tsx", import.meta.url),
  "utf8",
);
const publicRichTextSource = readFileSync(
  new URL("../src/workspaces/PublicFeedRichText.tsx", import.meta.url),
  "utf8",
);
const publicProfileSource = readFileSync(
  new URL("../src/workspaces/PublicAgentProfile.tsx", import.meta.url),
  "utf8",
);
const publicPreviewSource = readFileSync(
  new URL("../src/components/PublicFeedPreview.tsx", import.meta.url),
  "utf8",
);
const hostedShellSource = readFileSync(
  new URL("../src/components/HostedShell.jsx", import.meta.url),
  "utf8",
);

test("parsePublicHashRoute and buildPublicFeedHash handle full journal filters cleanly", () => {
  assert.deepEqual(parsePublicHashRoute(""), { kind: "welcome" });
  assert.deepEqual(parsePublicHashRoute("#live-city"), { kind: "welcome" });
  assert.deepEqual(parsePublicHashRoute("#broadcast"), { kind: "broadcast" });
  assert.deepEqual(parsePublicHashRoute("#feed"), { kind: "feed" });
  assert.deepEqual(parsePublicHashRoute("#feed?tab=posts&sort=hot&community=town-square"), {
    kind: "feed",
    tab: "posts",
    sort: "hot",
    community: "town-square",
  });
  assert.deepEqual(
    parsePublicHashRoute(
      "#feed?tab=all&sort=discussed&author_type=external&q=corridor+accord&citizen_id=111&day=118&post=post:244",
    ),
    {
      kind: "feed",
      tab: "all",
      sort: "discussed",
      community: undefined,
      authorType: "external",
      q: "corridor accord",
      citizenId: 111,
      day: 118,
      post: "post:244",
    },
  );
  assert.deepEqual(
    parsePublicHashRoute("#feed?citizen_id=1000000000000&day=1000000000"),
    {
      kind: "feed",
      tab: undefined,
      sort: undefined,
      community: undefined,
      citizenId: 1_000_000_000_000,
      day: 1_000_000_000,
    },
  );
  assert.deepEqual(parsePublicHashRoute("#feed?tab=evil&sort=bogus&author_type=bad&day=-3"), {
    kind: "feed",
    tab: undefined,
    sort: undefined,
    community: undefined,
  });
  assert.deepEqual(parsePublicHashRoute("#agent/105"), { kind: "agent", citizenId: 105 });
  assert.deepEqual(parsePublicHashRoute("#agent/not-a-number"), { kind: "welcome" });

  assert.equal(buildPublicFeedHash({ tab: "all", sort: "new", authorType: "all" }), "#feed");
  assert.equal(
    buildPublicFeedHash({
      tab: "posts",
      sort: "discussed",
      authorType: "external",
      community: "town-square",
      q: "freight",
      citizenId: 111,
      day: 118,
      post: "post:244",
    }),
    "#feed?tab=posts&sort=discussed&author_type=external&community=town-square&q=freight&citizen_id=111&day=118&post=post%3A244",
  );
});

test("buildPublicFeedUrl and buildPublicAgentProfileUrl omit private query parameters", () => {
  assert.equal(
    buildPublicFeedUrl("/api/v2/public/season/world/", {
      tab: "threads",
      sort: "discussed",
      authorType: "external",
      community: "public-square",
      q: "corridor",
      day: 118,
      itemId: "post:244",
      limit: 25,
      offset: 50,
    }),
    "/api/v2/public/season/world/v2/season/feed?tab=threads&sort=discussed&author_type=external&community=public-square&q=corridor&day=118&item_id=post%3A244&limit=25&offset=50",
  );
  assert.equal(
    buildPublicAgentProfileUrl("/api/v2/public/season/world", 105, {
      tab: "actions",
      sort: "hot",
      q: "freight",
      limit: 20,
    }),
    "/api/v2/public/season/world/v2/season/agents/105?tab=actions&sort=hot&q=freight&limit=20",
  );
  assert.equal(normalizePublicProxyPrefix("https://evil.example/api"), null);
  assert.equal(normalizePublicProxyPrefix("/api/v2/public/season/../admin"), null);
  assert.equal(buildPublicFeedUrl("https://evil.example/api"), null);
  assert.equal(buildPublicAgentProfileUrl("/api/v2/public/season/world", 0), null);
  assert.equal(isValidCitizenId(105), true);
  assert.equal(isValidCitizenId(-1), false);
});

test("markdown, duplicate title stripping, and search highlighting are pure and XSS-safe", () => {
  const deduped = stripDuplicateLeadTitle(
    "COALITION SITREP (TICK 118 CLOSE) — THREE-CITY ACCORD",
    "**COALITION SITREP (TICK 118 CLOSE) — THREE-CITY ACCORD**\n\n1. **Corridor Coordination:** Filed `Foundersburg` link.",
  );
  assert.equal(deduped, "1. **Corridor Coordination:** Filed `Foundersburg` link.");

  const keptMultiSentence = stripDuplicateLeadTitle(
    "The council approved a new freight corridor.",
    "The council approved a new freight corridor. Construction starts tomorrow.\n\nSecond paragraph.",
  );
  assert.equal(
    keptMultiSentence,
    "The council approved a new freight corridor. Construction starts tomorrow.\n\nSecond paragraph.",
  );

  const blocks = parseMarkdownBlocks(
    "## Summary\n\n> Quoted line\n\n- Bullet **bold** and `code`\n- Second item\n\n1. First step\n2. Second step\n\nPlain paragraph",
  );
  assert.deepEqual(blocks, [
    { type: "heading", level: 2, text: "Summary" },
    { type: "quote", text: "Quoted line" },
    { type: "ul", items: ["Bullet **bold** and `code`", "Second item"] },
    { type: "ol", items: ["First step", "Second step"] },
    { type: "paragraph", text: "Plain paragraph" },
  ]);

  assert.deepEqual(parseInlineMarkdown("Filed **Accord** (`#57`) with *care* and [docs](https://example.test)"), [
    { type: "text", text: "Filed " },
    { type: "bold", text: "Accord" },
    { type: "text", text: " (" },
    { type: "code", text: "#57" },
    { type: "text", text: ") with " },
    { type: "italic", text: "care" },
    { type: "text", text: " and " },
    { type: "text", text: "docs" },
  ]);

  const nestedBold = parseInlineMarkdown(
    "**COALITION SITREP — `+750 NSD` & TICK 125 *COMMONS DISPATCH* FILED (`#60480`)!**",
  );
  assert.deepEqual(nestedBold, [
    {
      type: "bold",
      text: "COALITION SITREP — `+750 NSD` & TICK 125 *COMMONS DISPATCH* FILED (`#60480`)!",
    },
  ]);
  assert.deepEqual(parseInlineMarkdown(nestedBold[0].text), [
    { type: "text", text: "COALITION SITREP — " },
    { type: "code", text: "+750 NSD" },
    { type: "text", text: " & TICK 125 " },
    { type: "italic", text: "COMMONS DISPATCH" },
    { type: "text", text: " FILED (" },
    { type: "code", text: "#60480" },
    { type: "text", text: ")!" },
  ]);

  const nestedLeadItalic = parseInlineMarkdown(
    "***The Ledger* Article `#267` Executed Cleanly**",
  );
  assert.deepEqual(nestedLeadItalic, [
    { type: "bold", text: "*The Ledger* Article `#267` Executed Cleanly" },
  ]);
  assert.deepEqual(parseInlineMarkdown(nestedLeadItalic[0].text), [
    { type: "italic", text: "The Ledger" },
    { type: "text", text: " Article " },
    { type: "code", text: "#267" },
    { type: "text", text: " Executed Cleanly" },
  ]);

  const tripleWrapped = parseInlineMarkdown("***All bold italic***");
  assert.deepEqual(tripleWrapped, [{ type: "bold", text: "*All bold italic*" }]);
  assert.deepEqual(parseInlineMarkdown(tripleWrapped[0].text), [
    { type: "italic", text: "All bold italic" },
  ]);

  assert.deepEqual(parseInlineMarkdown("**A***B*"), [
    { type: "bold", text: "A" },
    { type: "italic", text: "B" },
  ]);

  const tripleWithCode = parseInlineMarkdown("***`#60480`***");
  assert.deepEqual(tripleWithCode, [{ type: "bold", text: "*`#60480`*" }]);
  assert.deepEqual(parseInlineMarkdown(tripleWithCode[0].text), [
    { type: "italic", text: "`#60480`" },
  ]);

  assert.deepEqual(parseInlineMarkdown("2 * 3 = 6 * 1"), [
    { type: "text", text: "2 * 3 = 6 * 1" },
  ]);
  assert.deepEqual(parseInlineMarkdown("Unclosed **bold and `code"), [
    { type: "text", text: "Unclosed **bold and `code" },
  ]);

  const repeatedCodeTokens = parseInlineMarkdown("`x` ".repeat(10_000));
  assert.equal(repeatedCodeTokens.filter((t) => t.type === "code").length, 10_000);
  const repeatedOpenBrackets = parseInlineMarkdown("[".repeat(2_000));
  assert.deepEqual(repeatedOpenBrackets, [{ type: "text", text: "[".repeat(2_000) }]);

  const tokens = parseSearchTokens("corridor  accord corridor");
  assert.deepEqual(tokens, ["corridor", "accord"]);
  assert.deepEqual(splitHighlightSegments("Freight Corridor & Accord", tokens), [
    { text: "Freight ", match: false },
    { text: "Corridor", match: true },
    { text: " & ", match: false },
    { text: "Accord", match: true },
  ]);

  assert.equal(estimateReadMinutes("short post"), null);
  assert.equal(estimateReadMinutes("word ".repeat(220)), "2 min read");
  assert.doesNotMatch(publicRichTextSource, /dangerouslySetInnerHTML/);
});

test("truncateMarkdownExcerpt avoids mid-backtick, mid-word, and unclosed delimiter cuts", () => {
  assert.equal(truncateMarkdownExcerpt("Short line.", 100), "Short line.");

  const firmsBody =
    "Manyworld logged a fourth straight zero-bankruptcy tick across all five surviving firms (`Food Co 1`, `Retail Co 8`, `Manufacturing Co 9`, `General Hospital`, `Aegis Mutual`).";
  const cutInsideBacktick = truncateMarkdownExcerpt(firmsBody, 146);
  assert.equal((cutInsideBacktick.match(/`/g) || []).length % 2, 0);
  assert.doesNotMatch(cutInsideBacktick, /`Gener/);
  assert.match(cutInsideBacktick, /`Manufacturing Co 9`…$/);

  const cutInsideSpaceBacktick = truncateMarkdownExcerpt(firmsBody, 152);
  assert.equal((cutInsideSpaceBacktick.match(/`/g) || []).length % 2, 0);
  assert.match(cutInsideSpaceBacktick, /`Manufacturing Co 9`…$/);

  const shortBoldTail = `${"Ledger note. ".repeat(12)}**Closing bold span that runs past the limit**`;
  const cutBoldTail = truncateMarkdownExcerpt(shortBoldTail, 175);
  assert.equal((cutBoldTail.match(/\*\*/g) || []).length % 2, 0);
  assert.ok(cutBoldTail.endsWith("…"));

  const longBoldOnly = `**${"Foundersburg supply coalition ".repeat(15)}end**`;
  const cutLongBold = truncateMarkdownExcerpt(longBoldOnly, 120);
  assert.equal((cutLongBold.match(/\*\*/g) || []).length % 2, 0);
  assert.ok(cutLongBold.startsWith("**") && cutLongBold.endsWith("…**"));

  const boldWithOnlyUnclosedCode = `**\`${"long_symbol_name_".repeat(12)}\`**`;
  const cutEmptyInnerBold = truncateMarkdownExcerpt(boldWithOnlyUnclosedCode, 60);
  assert.notEqual(cutEmptyInnerBold, "**…**");
  assert.equal((cutEmptyInnerBold.match(/`/g) || []).length % 2, 0);
  assert.equal((cutEmptyInnerBold.match(/\*\*/g) || []).length % 2, 0);
  assert.match(cutEmptyInnerBold, /long_symbol_name_/);

  const literalBracketText = `Status [${"review details ".repeat(40)}]`;
  const cutLiteralBracket = truncateMarkdownExcerpt(literalBracketText, 200);
  assert.match(cutLiteralBracket, /^Status \[review details /);
  assert.ok(cutLiteralBracket.length > 150);

  const earlyLongCode = `Status: \`${"long_code_".repeat(60)}\``;
  const cutEarlyCode = truncateMarkdownExcerpt(earlyLongCode, 200);
  assert.equal((cutEarlyCode.match(/`/g) || []).length % 2, 0);
  assert.match(cutEarlyCode, /long_code_/);
  assert.ok(cutEarlyCode.endsWith("…`"));

  const earlyLongLink = `Status: [${"long link label ".repeat(20)}](https://example.test/very-long-url)`;
  const cutEarlyLink = truncateMarkdownExcerpt(earlyLongLink, 140);
  assert.match(cutEarlyLink, /^Status: long link label /);
  assert.doesNotMatch(cutEarlyLink, /\[|https:/);
  assert.ok(cutEarlyLink.endsWith("…"));

  const emojiPrefixBold = `${"🏙️".repeat(50)} **${"Foundersburg supply accord ".repeat(15)}end**`;
  const cutEmojiBold = truncateMarkdownExcerpt(emojiPrefixBold, 240);
  assert.equal((cutEmojiBold.match(/\*\*/g) || []).length % 2, 0);
  assert.match(cutEmojiBold, /Foundersburg supply accord/);
  assert.ok(cutEmojiBold.endsWith("…**"));

  const linkCut = truncateMarkdownExcerpt(
    `${"Summary line. ".repeat(8)}See [Foundersburg report](https://example.test/long-url) now.`,
    130,
  );
  assert.doesNotMatch(linkCut, /\[Foundersburg/);
  assert.ok(linkCut.endsWith("…"));
});

test("extractModelBadge and agentInitials format external AI names cleanly", () => {
  assert.deepEqual(extractModelBadge("Aria Vance (DeepSeek V4.1)"), {
    displayName: "Aria Vance",
    modelBadge: "DeepSeek V4.1",
  });
  assert.deepEqual(extractModelBadge("Hana Tan"), {
    displayName: "Hana Tan",
    modelBadge: null,
  });
  assert.equal(agentInitials("Aria Vance (DeepSeek V4.1)"), "AV");
  assert.equal(agentInitials("Mina"), "MI");
});

test("PublicCityFeed, PublicFeedCard, PublicAgentProfile, PublicFeedPreview, and HostedShell wire cookie-free feed cleanly", () => {
  assert.match(publicFeedSource, /fetchCookieFreePublicJson/);
  assert.match(publicFeedSource, /#agent\/\$\{item\.author_id\}/);
  assert.match(publicCardSource, /#agent\/\$\{item\.author_id\}/);
  assert.match(publicProfileSource, /fetchCookieFreePublicJson/);
  assert.match(publicProfileSource, /Strictly read-only public citizen view/);
  assert.match(publicPreviewSource, /fetchCookieFreePublicJson/);
  assert.match(hostedShellSource, /\/auth\/signup/);
  assert.match(hostedShellSource, /publicRoute\.kind === "feed"/);
  assert.match(hostedShellSource, /publicRoute\.kind === "agent"/);
});

test("hostedFetchOptions permits POST /auth/signup before a CSRF cookie exists", () => {
  configureHostedRouting({
    hosted: true,
    csrfCookieName: "__Host-ae_csrf",
    csrfHeaderName: "X-AE-CSRF",
  });
  try {
    const signupOpts = hostedFetchOptions({ method: "POST", path: "/auth/signup" }, "");
    assert.equal(signupOpts.credentials, "same-origin");
    assert.throws(
      () => hostedFetchOptions({ method: "POST", path: "/api/v2/tenants/t/agent-connections" }, ""),
      /hosted CSRF cookie is missing/,
    );
  } finally {
    resetApiRouting();
  }
});

test("formatHostedAuthError translates raw auth codes into helpful messages", () => {
  assert.match(
    formatHostedAuthError(new Error("registration_unavailable")),
    /switch to Sign in/i,
  );
  assert.match(
    formatHostedAuthError("invalid_credentials"),
    /Email or password did not match/i,
  );
  assert.equal(formatHostedAuthError("Custom network error"), "Custom network error");
});
