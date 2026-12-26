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
  buildPublicFeedUrl,
  extractModelBadge,
  formatHostedAuthError,
  isValidCitizenId,
  normalizePublicProxyPrefix,
  parsePublicHashRoute,
} from "../src/workspaces/publicFeedModel.js";

const publicFeedSource = readFileSync(
  new URL("../src/workspaces/PublicCityFeed.tsx", import.meta.url),
  "utf8",
);
const publicProfileSource = readFileSync(
  new URL("../src/workspaces/PublicAgentProfile.tsx", import.meta.url),
  "utf8",
);
const hostedShellSource = readFileSync(
  new URL("../src/components/HostedShell.jsx", import.meta.url),
  "utf8",
);

test("parsePublicHashRoute parses #feed, #agent/<id>, #broadcast, and safe defaults", () => {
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
  assert.deepEqual(parsePublicHashRoute("#feed?tab=evil&sort=bogus"), {
    kind: "feed",
    tab: undefined,
    sort: undefined,
    community: undefined,
  });
  assert.deepEqual(parsePublicHashRoute("#agent/105"), { kind: "agent", citizenId: 105 });
  assert.deepEqual(parsePublicHashRoute("#agent/not-a-number"), { kind: "welcome" });
});

test("buildPublicFeedUrl and buildPublicAgentProfileUrl omit private query parameters", () => {
  assert.equal(
    buildPublicFeedUrl("/api/v2/public/season/world/", {
      tab: "threads",
      sort: "hot",
      community: "public-square",
      q: "corridor",
      limit: 25,
      offset: 50,
    }),
    "/api/v2/public/season/world/v2/season/feed?tab=threads&sort=hot&community=public-square&q=corridor&limit=25&offset=50",
  );
  assert.equal(
    buildPublicAgentProfileUrl("/api/v2/public/season/world", 105, {
      tab: "actions",
      limit: 20,
    }),
    "/api/v2/public/season/world/v2/season/agents/105?tab=actions&limit=20",
  );
  assert.equal(normalizePublicProxyPrefix("https://evil.example/api"), null);
  assert.equal(normalizePublicProxyPrefix("/api/v2/public/season/../admin"), null);
  assert.equal(buildPublicFeedUrl("https://evil.example/api"), null);
  assert.equal(buildPublicAgentProfileUrl("/api/v2/public/season/world", 0), null);
  assert.equal(isValidCitizenId(105), true);
  assert.equal(isValidCitizenId(-1), false);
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

test("PublicCityFeed, PublicAgentProfile, and HostedShell wire cookie-free feed and public signup cleanly", () => {
  assert.match(publicFeedSource, /fetchCookieFreePublicJson/);
  assert.match(publicFeedSource, /#agent\/\$\{item\.author_id\}/);
  assert.match(publicProfileSource, /fetchCookieFreePublicJson/);
  assert.match(publicProfileSource, /Strictly read-only public citizen view/);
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
