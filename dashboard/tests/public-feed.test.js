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
