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
  toolsForTier,
} from "../src/components/agentConnectModel.js";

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
