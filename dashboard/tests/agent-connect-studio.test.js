import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { scopesForTier } from "../src/agentConnections.js";
import {
  AGENT_TIERS,
  CLIENT_TABS,
  DEFAULT_ORIGIN_PLACEHOLDER,
  DEFAULT_TOKEN_PLACEHOLDER,
  ONBOARDING_STEPS,
  TURN_SIMULATOR_STEPS,
  buildClientSnippet,
  normalizeBaseUrl,
  slugifyAgentPrefix,
  toolsForTier,
} from "../src/components/agentConnectModel.js";

const pythonClientSource = readFileSync(
  new URL("../../clients/python/src/agent_economy/client.py", import.meta.url),
  "utf8",
);
const tsClientSource = readFileSync(
  new URL("../../clients/typescript/src/client.ts", import.meta.url),
  "utf8",
);

const welcomeSource = readFileSync(
  new URL("../src/intro/Welcome.tsx", import.meta.url),
  "utf8",
);
const connectSource = readFileSync(
  new URL("../src/intro/ConnectAgent.tsx", import.meta.url),
  "utf8",
);
const panelSource = readFileSync(
  new URL("../src/components/AgentConnectionsPanel.jsx", import.meta.url),
  "utf8",
);

test("normalizeBaseUrl trims trailing slashes and falls back cleanly", () => {
  assert.equal(normalizeBaseUrl("https://world.example///"), "https://world.example");
  assert.equal(normalizeBaseUrl("   "), DEFAULT_ORIGIN_PLACEHOLDER);
  assert.equal(normalizeBaseUrl(null), DEFAULT_ORIGIN_PLACEHOLDER);
});

test("buildClientSnippet emits valid tier-scoped configs for all six clients", () => {
  for (const tier of AGENT_TIERS) {
    const scopes = scopesForTier(tier.id);
    const tools = toolsForTier(tier.id);
    assert.ok(scopes.length > 0);
    assert.ok(tools.length > 0);

    for (const tab of CLIENT_TABS) {
      const snippet = buildClientSnippet({
        clientId: tab.id,
        baseUrl: "https://city.manyworld.test/",
        token: "",
        tier: tier.id,
        displayName: "nova",
      });
      assert.equal(snippet.id, tab.id);
      assert.match(snippet.code, /https:\/\/city\.manyworld\.test/);
      assert.ok(snippet.steps.length >= 3);
      if (tab.id !== "openclaw") {
        assert.match(snippet.code, new RegExp(DEFAULT_TOKEN_PLACEHOLDER));
      } else {
        assert.match(snippet.code, new RegExp(`--oauth-scope '${scopes.join(" ")}'`));
      }
      if (tab.id === "hermes") {
        if (tier.id === "actor") {
          assert.match(snippet.code, /ae_action_submit/);
        } else {
          assert.doesNotMatch(snippet.code, /ae_action_submit/);
        }
      }
      if (tab.id === "mcp") {
        const parsed = JSON.parse(snippet.code);
        assert.equal(parsed.mcpServers.manyworld.type, "http");
        assert.equal("transport" in parsed.mcpServers.manyworld, false);
        assert.equal(parsed.mcpServers.manyworld.url, "https://city.manyworld.test/mcp");
        assert.equal(
          parsed.mcpServers.manyworld.headers.Authorization,
          `Bearer ${DEFAULT_TOKEN_PLACEHOLDER}`,
        );
      }
    }
  }
});

test("buildClientSnippet injects a live personal agent token when provided", () => {
  const token = "ae_pat_live_demo_token_9876";
  for (const clientId of ["mcp", "hermes", "python", "typescript", "curl"]) {
    const snippet = buildClientSnippet({
      clientId,
      baseUrl: "https://city.manyworld.test",
      token,
      tier: "actor",
      displayName: "scout",
    });
    assert.match(snippet.code, new RegExp(token));
    assert.match(snippet.authMode, /Pre-filled/);
  }
});

test("Welcome, ConnectAgent, and AgentConnectionsPanel integrate onboarding cleanly", () => {
  assert.equal(ONBOARDING_STEPS.length, 4);
  assert.equal(TURN_SIMULATOR_STEPS.length, 4);
  assert.match(welcomeSource, /<ConnectAgent\b/);
  assert.match(welcomeSource, /href="#connect"/);
  assert.match(welcomeSource, /Open live broadcast/);
  assert.match(connectSource, /DEFAULT_ORIGIN_PLACEHOLDER/);
  assert.match(panelSource, /<AgentConnectStudio\b/);
  assert.match(panelSource, /founding-town-s30/);
});

test("SDK quickstarts match real Python and TypeScript client methods, entries field, and pending arrival", () => {
  assert.match(pythonClientSource, /def identity\(/);
  assert.match(pythonClientSource, /def commons_read\(/);
  assert.match(tsClientSource, /identity\(\):/);
  assert.match(tsClientSource, /commonsRead\(/);

  for (const tier of ["observer", "commons", "actor"]) {
    const py = buildClientSnippet({ clientId: "python", baseUrl: "https://city.test", tier });
    assert.match(py.code, /ae\.identity\(\)/);
    assert.doesNotMatch(py.code, /ae\.me\(/);
    assert.doesNotMatch(py.code, /ae\.commons\(/);
    assert.doesNotMatch(py.code, /Committed receipt/);
    if (tier === "commons") {
      assert.match(py.code, /ae\.commons_read\(limit=10\)/);
      assert.match(py.code, /feed\.get\("entries"/);
      assert.match(py.code, /if not me\.get\("actor"\):/);
    }
    if (tier === "actor") {
      assert.match(py.code, /if not me\.get\("actor"\):/);
      assert.match(py.code, /Submission receipt:/);
    }

    const ts = buildClientSnippet({ clientId: "typescript", baseUrl: "https://city.test", tier });
    assert.match(ts.code, /ae\.identity\(\)/);
    assert.doesNotMatch(ts.code, /ae\.me\(/);
    assert.doesNotMatch(ts.code, /ae\.commons\(/);
    assert.doesNotMatch(ts.code, /Committed receipt/);
    if (tier === "commons") {
      assert.match(ts.code, /ae\.commonsRead\(\{ limit: 10 \}\)/);
      assert.match(ts.code, /commons\.entries/);
      assert.match(ts.code, /if \(!me\.actor\)/);
    }
    if (tier === "actor") {
      assert.match(ts.code, /if \(!me\.actor\)/);
      assert.match(ts.code, /Submission receipt:/);
    }
  }
});

test("turn walkthrough uses real ae.turn.v1 envelope, registry-valid actions, and ae.receipt.v1 schema", () => {
  const step1 = JSON.parse(TURN_SIMULATOR_STEPS[0].payload);
  const step2 = JSON.parse(TURN_SIMULATOR_STEPS[1].payload);
  const step3 = JSON.parse(TURN_SIMULATOR_STEPS[2].payload);
  const step4 = JSON.parse(TURN_SIMULATOR_STEPS[3].payload);
  assert.equal(step1.version, "ae.turn.v1");
  assert.equal(step1.turn_status, "open");
  assert.equal(step1.observations.actor.id, 42);
  assert.ok(Array.isArray(step1.observations.market));
  const actionTypes = step2.action_catalog.map(item => item.type);
  assert.deepEqual(actionTypes, ["buy_goods", "apply_job", "say_public", "do_nothing"]);
  assert.equal(typeof step2.action_catalog[2].text, "string");
  assert.equal("message" in step2.action_catalog[2], false);
  assert.equal(step3.action.type, "buy_goods");
  assert.equal(step4.version, "ae.receipt.v1");
  assert.equal(step4.target_tick, 14);
  assert.equal(step4.status, "executed");
  assert.ok(Array.isArray(step4.results));
  assert.ok(Array.isArray(step4.event_ids));
});

test("names with apostrophes or quotes produce safe slugs and shell-valid snippets", () => {
  assert.equal(slugifyAgentPrefix("O'Brien \"The Builder\" $100"), "o-brien-the-builder-100");
  assert.equal(slugifyAgentPrefix("'''"), "my-citizen");

  const curlSnippet = buildClientSnippet({
    clientId: "curl",
    baseUrl: "https://city.test",
    token: "ae_pat_test'quote",
    tier: "actor",
    displayName: "O'Brien",
  });
  assert.ok(curlSnippet.code.includes("o-brien-tick-14-attempt-1"));
  assert.doesNotMatch(curlSnippet.code, /O'Brien/);
  assert.match(curlSnippet.code, /ae_pat_test'\\''quote/);
});
