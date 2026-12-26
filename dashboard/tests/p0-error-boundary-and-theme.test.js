import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const src = (...parts) => readFileSync(resolve(here, "../src", ...parts), "utf8");

test("P0: ErrorBoundary and RouteErrorFallback protect all entrypoints and lazy boundaries", () => {
  const boundary = src("components/ErrorBoundary.tsx");
  assert.match(boundary, /class ErrorBoundary extends Component/);
  assert.match(boundary, /export function RouteErrorFallback/);
  assert.match(boundary, /dashboard\.ui\.render_error/);

  assert.match(src("main.jsx"), /<ErrorBoundary\b/);
  assert.match(src("main.jsx"), /errorElement:\s*<RouteErrorFallback/);
  assert.match(src("intro/main.tsx"), /<StrictMode>/);
  assert.match(src("intro/main.tsx"), /<ErrorBoundary\b/);
  assert.match(src("intro/Welcome.tsx"), /<ErrorBoundary\b[^>]*>[\s\S]*?<Suspense/);
  assert.match(src("workspaces/SeasonBroadcastView.tsx"), /<ErrorBoundary\b[^>]*>[\s\S]*?<Suspense/);
  assert.match(src("workspaces/WorldWorkspace.tsx"), /<ErrorBoundary\b[^>]*><Suspense/);
  assert.match(src("components/CivicCity.jsx"), /<ErrorBoundary\b[^>]*>[\s\S]*?<Suspense/);
  assert.match(src("components/HostedShell.jsx"), /errorElement:\s*<RouteErrorFallback/);
  assert.match(src("components/HostedShell.jsx"), /<ErrorBoundary\b/);
});

test("P0: tokens.css supports nested dark-inside-light theme parity and welcome.css uses defined tokens", () => {
  const tokens = src("design/tokens.css");
  assert.match(tokens, /:root,\s*\[data-theme="dark"\]\s*\{/);

  const welcomeCss = src("intro/welcome.css");
  assert.doesNotMatch(welcomeCss, /var\(--ink-2\)/);
});

test("P0: HostedShell and AgentConnectionsPanel guard async fetches with request nonces and mount checks", () => {
  const hostedShell = src("components/HostedShell.jsx");
  assert.match(hostedShell, /directoryRequestIdRef/);
  assert.match(hostedShell, /const activeSession = session;/);

  const agentPanel = src("components/AgentConnectionsPanel.jsx");
  assert.match(agentPanel, /refreshRequestIdRef/);
  assert.match(agentPanel, /\[run\.run_id,\s*session\.role,\s*session\.tenant_id\]/);
});

test("P0: workspaceApi, useSource, and useProjectionSocket do not silently swallow errors", () => {
  const appApi = src("app/api.ts");
  assert.match(appApi, /new Headers\(options\.headers\)/);
  assert.match(appApi, /Workspace response was not valid JSON/);
  assert.match(appApi, /dashboard\.workspace_api\.invalid_json/);

  const useSource = src("ui/useSource.ts");
  assert.match(useSource, /staleError\?:\s*boolean/);
  assert.match(useSource, /const staleError = Boolean\(envelope && query\.error\)/);
  assert.match(src("ui/primitives.tsx"), /stale · unavailable/);

  const wsHook = src("app/useProjectionSocket.ts");
  assert.match(wsHook, /dashboard\.ws\.message_failed/);
});
