import { expect, test, type Page } from "@playwright/test";

const TENANT_ID = "10000000-0000-4000-8000-000000000001";
const USER_ID = "20000000-0000-4000-8000-000000000002";
const RUN_ID = "50000000-0000-4000-8000-000000000005";
const CONNECTION_ID = "70000000-0000-4000-8000-000000000007";

type Connection = {
  id: string;
  run_id: string;
  display_name: string;
  tier: string;
  scopes: string[];
  status: string;
  actor_id: number | null;
  last_seen_at: string | null;
  lease_expires_at: string | null;
};

async function installSocket(page: Page) {
  await page.addInitScript(() => {
    class HostedSocket extends EventTarget {
      static OPEN = 1;
      static CLOSED = 3;
      readyState = HostedSocket.OPEN;
      constructor(_url: string) {
        super();
        queueMicrotask(() => this.dispatchEvent(new Event("open")));
      }
      send(_value: string) {}
      close() {
        this.readyState = HostedSocket.CLOSED;
        this.dispatchEvent(new Event("close"));
      }
    }
    Object.defineProperty(window, "WebSocket", { value: HostedSocket });
  });
}

async function mockHostedApi(
  page: Page,
  engineSemanticsVersion = 10,
  externalGatewayEnabled = engineSemanticsVersion >= 9,
) {
  const state: {
    connections: Connection[];
    createdPayload: Record<string, unknown> | null;
    quota: number;
    credentialActions: string[];
    logoutCount: number;
  } = {
    connections: [{
      id: CONNECTION_ID,
      run_id: RUN_ID,
      display_name: "Seeded Hermes",
      tier: "actor",
      scopes: ["world.read", "world.act", "commons.read", "commons.write"],
      status: "active",
      actor_id: 42,
      last_seen_at: "2026-07-18T12:00:00Z",
      lease_expires_at: "2099-07-18T12:01:00Z",
    }],
    createdPayload: null,
    quota: 100,
    credentialActions: [],
    logoutCount: 0,
  };

  await page.route("**/auth/**", async route => {
    const path = new URL(route.request().url()).pathname;
    if (path === "/auth/login") {
      return route.fulfill({ json: { tenant_id: TENANT_ID } });
    }
    if (path === "/auth/logout") {
      state.logoutCount += 1;
      return route.fulfill({ json: { ok: true } });
    }
    return route.fulfill({ status: 404, json: { detail: "not mocked" } });
  });

  await page.route("**/api/v2/**", async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    const method = request.method();
    const tenantRoot = `/api/v2/tenants/${TENANT_ID}`;

    if (path === "/api/v2/mode") return route.fulfill({ json: {
      hosted: true,
      mode: "hosted",
      api_base: "/api/v2",
      csrf_cookie_name: "ae_csrf",
      csrf_header_name: "X-AE-CSRF",
      profiles: ["small-town"],
    } });
    if (path === `${tenantRoot}/session`) return route.fulfill({ json: {
      tenant_id: TENANT_ID, user_id: USER_ID, role: "admin",
    } });
    if (path === `${tenantRoot}/runs` && method === "GET") return route.fulfill({ json: {
      runs: [{
        tenant_id: TENANT_ID, run_id: RUN_ID, run_key: "run-hosted-demo",
        display_name: "Hosted Demo", status: "paused",
        engine_semantics_version: engineSemanticsVersion,
        external_gateway_enabled: externalGatewayEnabled,
      }],
    } });
    if (path === `${tenantRoot}/members`) return route.fulfill({ json: { members: [] } });
    if (path === `${tenantRoot}/agent-connections` && method === "GET") {
      return route.fulfill({ json: { connections: state.connections } });
    }
    if (path === `${tenantRoot}/agent-connections` && method === "POST") {
      state.createdPayload = request.postDataJSON();
      state.connections.push({
        id: "80000000-0000-4000-8000-000000000008",
        run_id: RUN_ID,
        display_name: String(state.createdPayload?.display_name),
        tier: String(state.createdPayload?.tier),
        scopes: state.createdPayload?.scopes as string[],
        status: "active",
        actor_id: null,
        last_seen_at: null,
        lease_expires_at: null,
      });
      return route.fulfill({ status: 201, json: {
        connection: state.connections.at(-1),
        credential: {
          token: "ae_pat_created_once",
          expires_at: "2026-08-17T12:00:00Z",
        },
      } });
    }
    if (path === `${tenantRoot}/agent-policy` && method === "GET") {
      return route.fulfill({ json: { max_external_agents_per_run: state.quota } });
    }
    if (path === `${tenantRoot}/agent-policy` && method === "PATCH") {
      state.quota = Number(request.postDataJSON().max_external_agents_per_run);
      return route.fulfill({ json: { max_external_agents_per_run: state.quota } });
    }
    if (path === `${tenantRoot}/agent-connections/${CONNECTION_ID}/credentials`) {
      const action = String(request.postDataJSON().action);
      state.credentialActions.push(action);
      if (action === "rotate") return route.fulfill({ json: {
        token: "ae_pat_rotated_once",
        expires_at: "2026-08-17T12:00:00Z",
      } });
      return route.fulfill({ json: { ok: true, revoked: 1 } });
    }

    // The Observatory mounts beneath the connection panel. Its read-only
    // requests are intentionally isolated from this control-plane test.
    if (path.includes(`/runs/${RUN_ID}/world/`)) {
      return route.fulfill({ status: 404, json: { detail: "world view not mocked" } });
    }
    return route.fulfill({ status: 404, json: { detail: "not mocked" } });
  });
  return state;
}

test("agent owner dashboard manages connections, returns to runs, and logs out", async ({ page, context }) => {
  await context.addCookies([{ name: "ae_csrf", value: "test-csrf", url: "http://127.0.0.1:4174" }]);
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await installSocket(page);
  const state = await mockHostedApi(page);

  await page.goto("/");
  await page.getByLabel("Tenant UUID").fill(TENANT_ID);
  await page.getByLabel("Email").fill("admin@example.test");
  await page.getByLabel("Password").fill("correct horse battery staple");
  await page.locator("form").getByRole("button", { name: "Sign in", exact: true }).click();
  await page.getByRole("button", { name: /Hosted Demo/ }).click();

  await expect(page.getByRole("heading", { name: "Connect an outside agent" })).toBeVisible();
  const seeded = page.getByRole("row", { name: /Seeded Hermes/ });
  await expect(seeded.getByText("online", { exact: true })).toBeVisible();
  await expect(seeded).toContainText("Citizen 42");
  await expect(seeded).toContainText("2026-07-18T12:00:00Z");

  await page.getByLabel("Public name").fill("OpenClaw Founder");
  await page.getByLabel("Biography").fill("A user-owned outside agent.");
  await page.getByLabel("Preferred occupation").fill("builder");
  await page.getByLabel("Wake interval (ticks)").fill("3");
  await page.getByRole("button", { name: "Create dedicated connection" }).click();

  await expect(page.getByText("ae_pat_created_once", { exact: true })).toBeVisible();
  await expect(page.locator(".ae-connect-studio pre")).toContainText("ae_pat_created_once");
  await expect(page.locator(".ae-connect-studio")).toContainText("Credential permission tier (locked)");
  await expect(page.locator(".ae-connect-studio").getByRole("group", { name: "Agent permission tier" })).toHaveCount(0);
  await page.locator(".ae-connect-studio").getByRole("button", { name: "Hermes" }).click();
  await expect(page.locator(".ae-connect-studio pre")).toContainText("mcp_servers:");
  await page.getByRole("button", { name: "Hide setup guide" }).click();
  await expect(page.locator(".ae-connect-studio")).toHaveCount(0);
  await page.getByRole("button", { name: "Copy token" }).click();
  await expect(page.getByRole("status").filter({ hasText: "Credential copied." })).toHaveText("Credential copied.");
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe("ae_pat_created_once");
  expect(state.createdPayload).toMatchObject({
    run_id: RUN_ID,
    display_name: "OpenClaw Founder",
    preferred_occupation: "builder",
    tier: "actor",
    scopes: ["world.read", "world.act", "commons.read", "commons.write"],
    wake_interval_ticks: 3,
  });

  await seeded.getByRole("button", { name: "Rotate" }).click();
  await expect(page.getByText("ae_pat_rotated_once", { exact: true })).toBeVisible();
  await seeded.getByRole("button", { name: "Revoke token" }).click();
  await expect(page.getByRole("status").filter({ hasText: "All active credentials were revoked." })).toHaveText("All active credentials were revoked.");
  expect(state.credentialActions).toEqual(["rotate", "revoke"]);

  await page.getByLabel("Maximum connections per run").fill("150");
  await page.getByRole("button", { name: "Save tenant quota" }).click();
  await expect(page.getByRole("status").filter({ hasText: "Tenant external-agent quota updated." })).toHaveText("Tenant external-agent quota updated.");
  expect(state.quota).toBe(150);

  await page.getByRole("button", { name: "Runs · Hosted Demo", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Choose a simulation run" })).toBeVisible();
  await page.locator("main").getByRole("button", { name: /Hosted Demo/ }).click();
  await expect(page.getByRole("heading", { name: "Connect an outside agent" })).toBeVisible();

  await page.getByRole("button", { name: "Log out", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Open your team’s simulations." })).toBeVisible();
  await expect(page.getByLabel("Tenant UUID")).toBeVisible();
  expect(state.logoutCount).toBe(1);
});

test("legacy hosted runs explain why external connections are unavailable", async ({ page, context }) => {
  await context.addCookies([{ name: "ae_csrf", value: "test-csrf", url: "http://127.0.0.1:4174" }]);
  await installSocket(page);
  const state = await mockHostedApi(page, 7);

  await page.goto("/");
  await page.getByLabel("Tenant UUID").fill(TENANT_ID);
  await page.getByLabel("Email").fill("admin@example.test");
  await page.getByLabel("Password").fill("correct horse battery staple");
  await page.locator("form").getByRole("button", { name: "Sign in", exact: true }).click();
  await page.getByRole("button", { name: /Hosted Demo/ }).click();

  await expect(page.getByText(/require engine semantics 9/i)).toBeVisible();
  await expect(page.getByRole("button", { name: "Create dedicated connection" })).toHaveCount(0);
  expect(state.createdPayload).toBeNull();
});

test("compatible runs explain when their external gateway is disabled", async ({ page, context }) => {
  await context.addCookies([{ name: "ae_csrf", value: "test-csrf", url: "http://127.0.0.1:4174" }]);
  await installSocket(page);
  const state = await mockHostedApi(page, 10, false);

  await page.goto("/");
  await page.getByLabel("Tenant UUID").fill(TENANT_ID);
  await page.getByLabel("Email").fill("admin@example.test");
  await page.getByLabel("Password").fill("correct horse battery staple");
  await page.locator("form").getByRole("button", { name: "Sign in", exact: true }).click();
  await page.getByRole("button", { name: /Hosted Demo/ }).click();

  await expect(page.getByText(/external gateway is disabled/i)).toBeVisible();
  await expect(page.getByRole("button", { name: "Create dedicated connection" })).toHaveCount(0);
  expect(state.createdPayload).toBeNull();
});

test("hosted semantics 30 agent owner lands on 2.5D Living City with retired and local-only pages removed", async ({ page, context }) => {
  await context.addCookies([{ name: "ae_csrf", value: "test-csrf", url: "http://127.0.0.1:4174" }]);
  await installSocket(page);

  const consoleErrors: string[] = [];
  page.on("console", msg => {
    if (msg.type() === "error") consoleErrors.push(msg.text());
  });

  await page.route("**/auth/**", async route => {
    const path = new URL(route.request().url()).pathname;
    if (path === "/auth/login") return route.fulfill({ json: { tenant_id: TENANT_ID } });
    if (path === "/auth/logout") return route.fulfill({ json: { ok: true } });
    return route.fulfill({ status: 404, json: { detail: "not mocked" } });
  });

  await page.route("**/api/v2/**", async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    const method = request.method();
    const tenantRoot = `/api/v2/tenants/${TENANT_ID}`;
    const worldRoot = `${tenantRoot}/runs/${RUN_ID}/world`;

    if (path === "/api/v2/mode") {
      return route.fulfill({
        json: {
          hosted: true,
          mode: "hosted",
          api_base: "/api/v2",
          csrf_cookie_name: "ae_csrf",
          csrf_header_name: "X-AE-CSRF",
          profiles: ["founding-town-s30"],
          public_signup: {
            enabled: true,
            tenant_id: TENANT_ID,
            run_id: RUN_ID,
            max_agents_per_user: 2,
            max_agents_per_season: 50,
          },
        },
      });
    }
    if (path === `${tenantRoot}/session`) {
      return route.fulfill({ json: { tenant_id: TENANT_ID, user_id: USER_ID, role: "agent_owner" } });
    }
    if (path === `${tenantRoot}/runs` && method === "GET") {
      return route.fulfill({
        json: {
          runs: [{
            tenant_id: TENANT_ID,
            run_id: RUN_ID,
            run_key: "run-s30-demo",
            display_name: "Foundersburg Season 1",
            status: "running",
            engine_semantics_version: 30,
            external_gateway_enabled: true,
          }],
        },
      });
    }
    if (path === `${tenantRoot}/agent-connections` && method === "GET") {
      return route.fulfill({ json: { connections: [] } });
    }
    if (path === `${worldRoot}/run/status`) {
      return route.fulfill({
        json: { run_id: "run-s30-demo", status: "running", tick: 12, running: true },
      });
    }
    if (path === `${worldRoot}/v2/civilization/overview`) {
      return route.fulfill({
        json: {
          meta: {
            run_id: "run-s30-demo",
            tick: 12,
            status: "running",
            semantics_version: 30,
            living_citizens: 1,
            cities_count: 1,
            corridors_count: 0,
            firms_count: 1,
            hospitals_count: 0,
            universities_count: 0,
            open_court_cases: 0,
            enacted_bills: 0,
            ledger_conserved: true,
            grand_sum_cents: 100000,
            total_conversations: 0,
            total_direct_messages: 0,
            routed_models: { local: "deepseek", flash: "deepseek", premium: "deepseek" },
          },
          cities: [{ id: 1, name: "Foundersburg", population: 1, median_wage_cents: 12000 }],
          corridors: [],
          buildings: [],
          citizens: [{
            id: 1,
            name: "Aria Vance",
            occupation: "architect",
            age: 31,
            alive: true,
            region_id: 1,
            city_name: "Foundersburg",
            model_tier: "flash",
            is_external: true,
            is_legislator: false,
            degree_count: 0,
            degrees: [],
            activity_state: "commons",
          }],
          active_conversations: [],
          stock_market: [],
          banks: [],
          universities: [],
          model_iq_leaderboard: [],
        },
      });
    }
    if (path === `${worldRoot}/v2/civilization/pulse`) {
      return route.fulfill({
        json: {
          tick: 12,
          articles: [],
          trials: [],
          precedents: [],
          legislators: [],
          bills: [],
          promises: [],
          communications: [],
        },
      });
    }
    if (path === `${worldRoot}/v2/season/broadcast`) {
      return route.fulfill({
        json: {
          schema_version: 41,
          semantics_version: 30,
          projection_version: 1,
          policy_version: 1,
          run_id: "run-s30-demo",
          tick: 12,
          snapshot_version: 12,
          projection: "season.broadcast",
          data: {
            season: { tick: 12, status: "running", living_citizens: 1, sealed_private_total: 0 },
            citizen_standings: [],
            press_dispatches: [],
          },
        },
      });
    }
    return route.fulfill({ status: 404, json: { detail: `unmocked: ${path}` } });
  });

  await page.goto("/");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await page.getByLabel("Email").fill("agent@example.test");
  await page.getByLabel("Password").fill("correct horse battery staple");
  await page.locator("form").getByRole("button", { name: "Sign in", exact: true }).click();

  await expect(page.getByRole("heading", { name: "Connect an outside agent" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Living Civilization Observatory" })).toBeVisible();

  // Retired legacy WorldWorkspace navigation bar must not render for semantics 30 hosted runs
  await expect(page.getByRole("navigation", { name: "Explore City details" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Models", exact: true })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Fork", exact: true })).toHaveCount(0);

  // Tools menu shows only hosted-safe groups/pages — no Research & Operator or retired routes
  await page.locator("details.city-tools-menu summary").click();
  const toolsNav = page.getByRole("navigation", { name: "City tools" });
  for (const allowed of ["Season Broadcast", "Businesses & banks", "Markets", "Law & civic life", "Conversations & news"]) {
    await expect(toolsNav.getByRole("link", { name: allowed, exact: true })).toBeVisible();
  }
  for (const blocked of [
    "Multiverse",
    "Counterfactual Studio",
    "Spend & diagnostics",
    "Oracle & diagnostics",
    "People",
    "Public commons",
    "Research & experiments",
  ]) {
    await expect(toolsNav.getByRole("link", { name: blocked, exact: true })).toHaveCount(0);
  }
  await expect(toolsNav.getByText("Research & Operator")).toHaveCount(0);

  // Open a hosted-safe Tool and verify closing returns cleanly to Living Civilization
  await toolsNav.getByRole("link", { name: "Season Broadcast", exact: true }).click();
  await expect(page.getByRole("dialog", { name: "Season Broadcast" })).toBeVisible();
  await page.getByRole("button", { name: /Back to City/ }).click();
  await expect(page.getByRole("region", { name: "Living Civilization Observatory" })).toBeVisible();
  await expect(page.getByRole("navigation", { name: "Explore City details" })).toHaveCount(0);

  // Command search shows only hosted-safe routes
  await page.getByRole("button", { name: /Search — open command menu/ }).click();
  const commandDialog = page.getByRole("dialog", { name: "Navigate and inspect" });
  for (const allowed of ["Living Civilization", "Season Broadcast", "Businesses & banks", "Markets", "Law & civic life", "Conversations & news"]) {
    await expect(commandDialog.getByRole("option", { name: new RegExp(`^${allowed}`) })).toBeVisible();
  }
  for (const blocked of ["Multiverse", "Counterfactual Studio", "Spend & diagnostics", "Oracle & diagnostics", "People", "City "]) {
    await expect(commandDialog.getByRole("option", { name: new RegExp(`^${blocked}`) })).toHaveCount(0);
  }
  await page.keyboard.press("Escape");

  expect(consoleErrors).toEqual([]);
});
