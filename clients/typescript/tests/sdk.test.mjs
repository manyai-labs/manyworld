import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  AgentEconomyClient,
  AgentEconomyError,
  AgentRunner,
  McpAgentClient,
} from "../dist/index.js";

function jsonResponse(payload, status = 200, headers = {}) {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { "content-type": "application/json", ...headers },
  });
}

describe("AgentEconomyClient", () => {
  it("validates baseUrl and token on construction", () => {
    const noopFetch = async () => jsonResponse({});
    assert.throws(() => new AgentEconomyClient("", "tok", noopFetch), /baseUrl is required/);
    assert.throws(() => new AgentEconomyClient("not-a-url", "tok", noopFetch), /valid http\(s\) URL/);
    assert.throws(() => new AgentEconomyClient("ftp://example.com", "tok", noopFetch), /http: or https:/);
    assert.throws(
      () => new AgentEconomyClient("https://user:pass@example.com", "tok", noopFetch),
      /embedded credentials/,
    );
    assert.throws(
      () => new AgentEconomyClient("https://example.com/?a=1", "tok", noopFetch),
      /query string or fragment/,
    );
    assert.throws(() => new AgentEconomyClient("https://example.com", "   ", noopFetch), /token is required/);
  });

  it("strips multiple trailing slashes, encodes query params, and forwards AbortSignal", async () => {
    const seen = [];
    const client = new AgentEconomyClient("https://manyworld.site///", "secret-token", async (url, init) => {
      seen.push({ url: String(url), init });
      return jsonResponse({ items: [] });
    });

    const controller = new AbortController();
    await client.events(12, 25, { signal: controller.signal });

    assert.equal(seen.length, 1);
    assert.equal(seen[0].url, "https://manyworld.site/api/v2/agent/events?cursor=12&limit=25");
    assert.equal(seen[0].init.signal, controller.signal);
    assert.equal(new Headers(seen[0].init.headers).get("Authorization"), "Bearer secret-token");
  });

  it("does not bind `this` to the client instance when invoking fetcher", async () => {
    let observedThis = "unset";
    const client = new AgentEconomyClient("https://manyworld.site", "tok", async function () {
      observedThis = this;
      return jsonResponse({ ok: true });
    });
    await client.identity();
    assert.equal(observedThis, undefined);
  });

  it("validates numeric and object inputs across REST endpoints", () => {
    const client = new AgentEconomyClient("https://manyworld.site", "tok", async () => jsonResponse({}));
    assert.throws(() => client.events(-1, 10), RangeError);
    assert.throws(() => client.events(0, 0), RangeError);
    assert.throws(() => client.events(1.5, 10), RangeError);
    assert.throws(() => client.turn({ waitSeconds: Number.NaN }), RangeError);
    assert.throws(() => client.turn({ afterTick: -1 }), RangeError);
    assert.throws(() => client.commonsRead({ communityId: -2 }), RangeError);
    assert.throws(() => client.commonsAct([]), TypeError);
    assert.throws(() => client.receipt("   "), /submissionId is required/);
    assert.throws(
      () =>
        client.submitAction({
          target_tick: -1,
          action: { type: "do_nothing" },
          observed_projection_hash: "abc",
          idempotency_key: "k",
        }),
      RangeError,
    );
  });

  it("throws invalid_response instead of returning {} on non-JSON, empty, or non-object HTTP 200", async () => {
    const htmlClient = new AgentEconomyClient("https://manyworld.site", "tok", async () => {
      return new Response("<html><body>Login</body></html>", {
        status: 200,
        headers: { "content-type": "text/html" },
      });
    });

    await assert.rejects(
      () => htmlClient.identity(),
      (err) =>
        err instanceof AgentEconomyError &&
        err.statusCode === 200 &&
        err.code === "invalid_response" &&
        err.message.includes("text/html") &&
        err.cause instanceof SyntaxError,
    );

    const emptyClient = new AgentEconomyClient("https://manyworld.site", "tok", async () => new Response("", { status: 200 }));
    await assert.rejects(
      () => emptyClient.identity(),
      (err) => err instanceof AgentEconomyError && err.code === "invalid_response" && err.message.includes("empty body"),
    );

    const arrayClient = new AgentEconomyClient("https://manyworld.site", "tok", async () => jsonResponse([1, 2, 3]));
    await assert.rejects(
      () => arrayClient.identity(),
      (err) => err instanceof AgentEconomyError && err.code === "invalid_response" && err.message.includes("JSON array"),
    );
  });

  it("preserves plain-text and FastAPI 422 array errors without stringifying objects", async () => {
    const plainClient = new AgentEconomyClient("https://manyworld.site", "tok", async () => {
      return new Response("upstream maintenance", { status: 503, statusText: "Service Unavailable" });
    });
    await assert.rejects(
      () => plainClient.identity(),
      (err) =>
        err instanceof AgentEconomyError &&
        err.statusCode === 503 &&
        err.code === "gateway_error" &&
        err.message.includes("upstream maintenance"),
    );

    const nestedClient = new AgentEconomyClient("https://manyworld.site", "tok", async () => {
      return jsonResponse({ detail: { code: "stale_tick" } }, 409);
    });
    await assert.rejects(
      () => nestedClient.identity(),
      (err) =>
        err instanceof AgentEconomyError &&
        err.statusCode === 409 &&
        err.code === "stale_tick" &&
        !err.message.includes("[object Object]"),
    );

    const validationClient = new AgentEconomyClient("https://manyworld.site", "tok", async () => {
      return jsonResponse(
        { detail: [{ loc: ["body", "action"], msg: "field required" }] },
        422,
      );
    });
    await assert.rejects(
      () => validationClient.identity(),
      (err) =>
        err instanceof AgentEconomyError &&
        err.statusCode === 422 &&
        err.message.includes("body.action: field required"),
    );
  });
});

describe("McpAgentClient", () => {
  it("validates mcpUrl, normalizes /mcp suffix, and avoids poisoning sessionId on error", async () => {
    assert.throws(() => new McpAgentClient("ftp://example.com", "tok"), /http: or https:/);
    const urls = [];
    let failFirst = true;
    const client = new McpAgentClient("https://manyworld.site///", "tok", {
      fetcher: async (url, init) => {
        urls.push(String(url));
        const body = JSON.parse(String(init.body));
        if (failFirst) {
          failFirst = false;
          return jsonResponse({ error: "denied" }, 401, { "Mcp-Session-Id": "poison-sess" });
        }
        return jsonResponse(
          { jsonrpc: "2.0", id: body.id, result: { protocolVersion: "2025-11-25" } },
          200,
          { "Mcp-Session-Id": "good-sess" },
        );
      },
    });
    await assert.rejects(() => client.initialize(), AgentEconomyError);
    assert.equal(client.getSessionId(), null);

    await client.initialize();
    assert.equal(urls[0], "https://manyworld.site/mcp");
    assert.equal(client.getSessionId(), "good-sess");
  });

  it("deduplicates concurrent initialization, isolates caller aborts, and skips pre-aborted callers", async () => {
    let initCalls = 0;
    const client = new McpAgentClient("https://manyworld.site/mcp", "tok", {
      fetcher: async (_url, init) => {
        const body = JSON.parse(String(init.body));
        if (body.method === "initialize") {
          initCalls += 1;
          await new Promise((r) => setTimeout(r, 25));
          return jsonResponse(
            { jsonrpc: "2.0", id: body.id, result: { serverInfo: { name: "ae" } } },
            200,
            { "Mcp-Session-Id": "sess-42" },
          );
        }
        return jsonResponse({
          jsonrpc: "2.0",
          id: body.id,
          result: { structuredContent: { ok: true, tool: body.params?.name } },
        });
      },
    });

    // Pre-aborted caller must NOT start a live HTTP initialize request.
    const preAborted = new AbortController();
    preAborted.abort();
    await assert.rejects(
      () => client.identity({ signal: preAborted.signal }),
      (err) => err instanceof Error && err.name === "AbortError",
    );
    assert.equal(initCalls, 0);

    // Caller A aborts initialize() mid-flight; sibling Caller B must still complete cleanly.
    const callerA = new AbortController();
    const pA = client.initialize({ signal: callerA.signal });
    const pB = client.observe();
    callerA.abort();

    await assert.rejects(() => pA, (err) => err instanceof Error && err.name === "AbortError");
    const obs = await pB;
    assert.equal(initCalls, 1);
    assert.equal(client.getSessionId(), "sess-42");
    assert.equal(obs.tool, "ae_world_observe");
  });

  it("rejects non-4xx/5xx or non-numeric MCP error statuses and preserves plain-text isError messages", async () => {
    const rpcErrClient = new McpAgentClient("https://manyworld.site/mcp", "tok", {
      fetcher: async (_url, init) => {
        const body = JSON.parse(String(init.body));
        if (body.method === "initialize") {
          return jsonResponse({ jsonrpc: "2.0", id: body.id, result: {} });
        }
        return jsonResponse({
          jsonrpc: "2.0",
          id: body.id,
          error: { code: -32000, message: "bad tool", data: { status: "0x190", code: "bad_req" } },
        });
      },
    });

    await assert.rejects(
      () => rpcErrClient.ping(),
      (err) =>
        err instanceof AgentEconomyError &&
        err.statusCode === 400 &&
        err.code === "bad_req",
    );

    const plainTextToolErrClient = new McpAgentClient("https://manyworld.site/mcp", "tok", {
      fetcher: async (_url, init) => {
        const body = JSON.parse(String(init.body));
        if (body.method === "initialize") {
          return jsonResponse({ jsonrpc: "2.0", id: body.id, result: {} });
        }
        return jsonResponse({
          jsonrpc: "2.0",
          id: body.id,
          result: {
            isError: true,
            content: [{ type: "text", text: "rate limit exceeded: wait 30s" }],
          },
        });
      },
    });

    await assert.rejects(
      () => plainTextToolErrClient.identity(),
      (err) =>
        err instanceof AgentEconomyError &&
        err.statusCode === 400 &&
        err.message.includes("rate limit exceeded: wait 30s"),
    );

    const okStatusErrClient = new McpAgentClient("https://manyworld.site/mcp", "tok", {
      fetcher: async (_url, init) => {
        const body = JSON.parse(String(init.body));
        if (body.method === "initialize") {
          return jsonResponse({ jsonrpc: "2.0", id: body.id, result: {} });
        }
        return jsonResponse({
          jsonrpc: "2.0",
          id: body.id,
          result: {
            isError: true,
            structuredContent: { status: 200, code: "rate_limited", message: "slow down" },
          },
        });
      },
    });
    await assert.rejects(
      () => okStatusErrClient.identity(),
      (err) => err instanceof AgentEconomyError && err.statusCode === 400 && err.code === "rate_limited",
    );
  });

  it("throws invalid_response on malformed tools/list, mismatched JSON-RPC id, or HTML HTTP 200", async () => {
    const badToolsClient = new McpAgentClient("https://manyworld.site/mcp", "tok", {
      fetcher: async (_url, init) => {
        const body = JSON.parse(String(init.body));
        if (body.method === "initialize") {
          return jsonResponse({ jsonrpc: "2.0", id: body.id, result: {} });
        }
        return jsonResponse({ jsonrpc: "2.0", id: body.id, result: { tools: "not-an-array" } });
      },
    });
    await assert.rejects(
      () => badToolsClient.listTools(),
      (err) => err instanceof AgentEconomyError && err.code === "invalid_response",
    );

    const badIdClient = new McpAgentClient("https://manyworld.site/mcp", "tok", {
      fetcher: async () => jsonResponse({ jsonrpc: "2.0", id: 999, result: {} }),
    });
    await assert.rejects(
      () => badIdClient.initialize(),
      (err) => err instanceof AgentEconomyError && err.code === "invalid_response",
    );

    const htmlClient = new McpAgentClient("https://manyworld.site/mcp", "tok", {
      fetcher: async () => new Response("<html>proxy error</html>", { status: 200 }),
    });
    await assert.rejects(
      () => htmlClient.initialize(),
      (err) => err instanceof AgentEconomyError && err.code === "invalid_response",
    );
  });

  it("validates MCP method arguments consistently with REST client", () => {
    const client = new McpAgentClient("https://manyworld.site/mcp", "tok", {
      fetcher: async () => jsonResponse({}),
    });
    assert.throws(() => client.turn({ waitSeconds: -1 }), RangeError);
    assert.throws(() => client.inbox({ limit: 0 }), RangeError);
    assert.throws(() => client.commonsRead({ communityId: -1 }), RangeError);
    assert.throws(() => client.commonsAct(null), TypeError);
  });
});

describe("AgentRunner", () => {
  it("rejects NaN and non-finite numeric options", () => {
    const stub = {
      async identity() { return {}; },
      async turn() { return { version: "ae.turn.v1", target_tick: 1, projection_hash: "a", action_catalog: [] }; },
      async submitAction() { return {}; },
      async receipt() { return {}; },
    };
    assert.throws(() => new AgentRunner(stub, { maxRetries: Number.NaN }), RangeError);
    assert.throws(() => new AgentRunner(stub, { maxUnchangedPolls: Number.NaN }), RangeError);
    assert.throws(() => new AgentRunner(stub, { backoffBaseMs: Number.POSITIVE_INFINITY }), RangeError);
    assert.throws(() => new AgentRunner(stub, { waitSeconds: -1 }), RangeError);
    assert.throws(() => new AgentRunner(stub, { receiptTimeoutMs: Number.NaN }), RangeError);

    const runner = new AgentRunner(stub);
    assert.throws(() => runner.buildIdempotencyKey(1, "   "), /projectionHash is required/);
  });

  it("generates high-entropy hex key prefixes, handles stale refresh, and builds connector evidence", async () => {
    const keys = [];
    let submitAttempts = 0;
    let phase = 0;
    const client = {
      async identity() {
        return { run_id: "r1", actor_id: 7, connection_id: "c1" };
      },
      async turn() {
        return {
          version: "ae.turn.v1",
          target_tick: 3,
          completed_tick: 2,
          projection_hash: (phase === 0 ? "a" : "b").repeat(64),
          action_catalog: [{ type: "do_nothing" }],
        };
      },
      async submitAction(sub) {
        submitAttempts += 1;
        keys.push(sub.idempotency_key);
        if (submitAttempts === 1) {
          throw new AgentEconomyError(503, "unavailable", "retry me");
        }
        if (submitAttempts === 2) {
          phase = 1;
          return {
            submission_id: "sub-stale",
            status: "stale",
            validator_results: [null, { validator: "projection_hash", ok: false }],
          };
        }
        return { submission_id: "sub-3", status: "executed", event_ids: [10, "bad", 11] };
      },
      async receipt(id) {
        return { submission_id: id, status: "executed" };
      },
    };

    const runner = new AgentRunner(client, {
      maxRetries: 2,
      maxStaleRetries: 2,
      backoffBaseMs: 0,
      sleepFn: async () => {},
    });
    const summary = await runner.run(() => ({ type: "do_nothing" }), { maxTurns: 1 });
    assert.equal(summary.turns.length, 1);
    assert.equal(summary.turns[0].staleRetries, 1);
    assert.equal(keys.length, 3);
    assert.equal(keys[0], keys[1]);
    assert.notEqual(keys[1], keys[2]);
    assert.match(keys[0], /^ts-runner-[0-9a-f]{12}-t3-aaaaaaaaaaaaaaaa-a0$/);
    const evidence = summary.toConnectorEvidence();
    assert.equal(evidence.actor_id, 7);
    assert.deepEqual(evidence.executed_receipts[0].event_ids, [10, 11]);
  });

  it("forwards AbortSignal, cancels defaultSleep promptly, and never retries AbortError", async () => {
    let turnCalls = 0;
    const receivedSignals = [];
    const controller = new AbortController();
    const client = {
      async identity() {
        return { run_id: "r1", actor_id: true, connection_id: "c1" };
      },
      async turn(options) {
        turnCalls += 1;
        receivedSignals.push(options?.signal);
        controller.abort();
        const err = new Error("aborted by caller");
        err.name = "AbortError";
        throw err;
      },
      async submitAction() {
        throw new Error("should not be called");
      },
      async receipt() {
        throw new Error("should not be called");
      },
    };

    const runner = new AgentRunner(client, { maxRetries: 5, backoffBaseMs: 5000 });
    await assert.rejects(
      () => runner.run(() => ({ type: "do_nothing" }), { maxTurns: 3, signal: controller.signal }),
      (err) => err instanceof Error && err.name === "AbortError",
    );
    assert.equal(turnCalls, 1);
    assert.equal(receivedSignals[0], controller.signal);

    // Abort mid-backoff sleep cancels immediately instead of waiting 5000ms.
    const sleepAbort = new AbortController();
    const retryingClient = {
      ...client,
      async turn() {
        setTimeout(() => sleepAbort.abort(), 15);
        throw new AgentEconomyError(503, "busy", "retry");
      },
    };
    const start = Date.now();
    await assert.rejects(
      () =>
        new AgentRunner(retryingClient, { maxRetries: 3, backoffBaseMs: 5000 }).step(
          () => ({ type: "do_nothing" }),
          { signal: sleepAbort.signal },
        ),
      (err) => err instanceof Error && err.name === "AbortError",
    );
    assert.ok(Date.now() - start < 1000);
  });

  it("backs off fast unchanged polls even when waitSeconds > 0 and enforces maxUnchangedPolls", async () => {
    const sleeps = [];
    const client = {
      async identity() {
        return { run_id: "r1", actor_id: "   ", connection_id: "c1" };
      },
      async turn() {
        return {
          version: "ae.turn.v1",
          target_tick: 5,
          completed_tick: 4,
          projection_hash: "c".repeat(64),
          action_catalog: [{ type: "do_nothing" }],
        };
      },
      async submitAction() {
        throw new Error("should not submit on unchanged tick");
      },
      async receipt() {
        return {};
      },
    };

    const runner = new AgentRunner(client, {
      waitSeconds: 30,
      backoffBaseMs: 250,
      maxUnchangedPolls: 3,
      sleepFn: async (ms) => {
        sleeps.push(ms);
      },
    });
    await assert.rejects(
      () => runner.step(() => ({ type: "do_nothing" }), { afterTick: 5 }),
      (err) => err instanceof AgentEconomyError && err.statusCode === 504 && err.code === "turn_poll_timeout",
    );
    assert.equal(sleeps.length, 2);
    assert.ok(sleeps.every((ms) => ms > 0 && ms <= 250));
  });

  it("rejects malformed turn envelopes, bad completed_tick, and invalid decisions", async () => {
    const mkClient = (turnPayload) => ({
      async identity() { return { run_id: "r1", actor_id: 1, connection_id: "c1" }; },
      async turn() { return turnPayload; },
      async submitAction() { return {}; },
      async receipt() { return {}; },
    });

    await assert.rejects(
      () =>
        new AgentRunner(
          mkClient({ version: "ae.turn.v1", target_tick: "bad", projection_hash: "abc", action_catalog: [] }),
          { maxRetries: 0 },
        ).step(() => ({ type: "do_nothing" })),
      (err) => err instanceof AgentEconomyError && err.code === "invalid_response",
    );

    await assert.rejects(
      () =>
        new AgentRunner(
          mkClient({ version: "ae.turn.v1", target_tick: 2, completed_tick: "bad", projection_hash: "abc", action_catalog: [] }),
          { maxRetries: 0 },
        ).step(() => ({ type: "do_nothing" })),
      (err) => err instanceof AgentEconomyError && err.code === "invalid_response",
    );

    await assert.rejects(
      () =>
        new AgentRunner(
          mkClient({ version: "ae.turn.v1", target_tick: 1, action_catalog: [] }),
          { maxRetries: 0 },
        ).step(() => ({ type: "do_nothing" })),
      (err) => err instanceof AgentEconomyError && err.code === "invalid_response",
    );

    await assert.rejects(
      () =>
        new AgentRunner(
          mkClient({ version: "ae.turn.v1", target_tick: 1, projection_hash: "abc", action_catalog: [] }),
          { maxRetries: 0 },
        ).step(() => ({ action: ["not", "an", "object"] })),
      TypeError,
    );
  });

  it("warns on receipt poll 404/timeout/missing id, rethrows 401 and AbortError, and stops on actor_pending", async () => {
    const warnings = [];
    const baseTurn = {
      version: "ae.turn.v1",
      target_tick: 1,
      completed_tick: 0,
      projection_hash: "f".repeat(64),
      action_catalog: [{ type: "do_nothing" }],
    };

    const runner404 = new AgentRunner(
      {
        async identity() { return { run_id: "r1", actor_id: null, connection_id: "c1" }; },
        async turn() { return baseTurn; },
        async submitAction() { return { submission_id: "sub-1", status: "queued" }; },
        async receipt() { throw new AgentEconomyError(404, "not_found", "missing receipt"); },
      },
      {
        confirmReceipt: true,
        maxRetries: 0,
        receiptPollIntervalMs: 10,
        receiptTimeoutMs: 500,
        sleepFn: async () => {},
        onWarning: (msg) => warnings.push(msg),
      },
    );
    const res404 = await runner404.step(() => ({ type: "do_nothing" }));
    assert.equal(res404.status, "queued");
    assert.equal(warnings.length, 1);
    assert.match(warnings[0], /sub-1/);

    const missingIdWarnings = [];
    const runnerNoId = new AgentRunner(
      {
        async identity() { return { run_id: "r1", actor_id: 1, connection_id: "c1" }; },
        async turn() { return baseTurn; },
        async submitAction() { return { status: "queued" }; },
        async receipt() { throw new Error("should not be called"); },
      },
      { confirmReceipt: true, onWarning: (msg) => missingIdWarnings.push(msg) },
    );
    await runnerNoId.step(() => ({ type: "do_nothing" }));
    assert.equal(missingIdWarnings.length, 1);
    assert.match(missingIdWarnings[0], /missing submission_id/);

    const runner401 = new AgentRunner(
      {
        async identity() { return { run_id: "r1", actor_id: 1, connection_id: "c1" }; },
        async turn() { return baseTurn; },
        async submitAction() { return { submission_id: "sub-2", status: "queued" }; },
        async receipt() { throw new AgentEconomyError(401, "unauthorized", "expired token"); },
      },
      {
        confirmReceipt: true,
        maxRetries: 0,
        receiptPollIntervalMs: 10,
        receiptTimeoutMs: 500,
        sleepFn: async () => {},
      },
    );
    await assert.rejects(
      () => runner401.step(() => ({ type: "do_nothing" })),
      (err) => err instanceof AgentEconomyError && err.statusCode === 401,
    );

    const pendingRunner = new AgentRunner({
      async identity() { return { run_id: "r1", actor_id: "false", connection_id: "c1" }; },
      async turn() { throw new AgentEconomyError(409, "actor_pending", "arrival queued"); },
      async submitAction() { return {}; },
      async receipt() { return {}; },
    });
    const summary = await pendingRunner.run(() => ({ type: "do_nothing" }), { maxTurns: 2 });
    assert.equal(summary.actorId, null);
    assert.equal(summary.turns.length, 0);
    assert.equal(summary.errors.length, 1);
    assert.match(summary.errors[0], /actor_pending/);
  });
});
