import { useCallback, useEffect, useRef, useState } from "react";
import { hostedApi, hostedPost } from "../api.js";
import { connectionActivity, createConnectionPayload, externalConnectionsAvailable, scopesForTier } from "../agentConnections.js";
import { tenantApiPath } from "../hostedRouting.js";
import { AgentConnectStudio } from "./AgentConnectStudio";
import { Badge, Empty, Panel } from "./ui";

const freshDraft = () => ({
  displayName: "", biography: "", occupation: "", tier: "actor",
  wakeInterval: 1,
});

function message(reason) {
  return reason instanceof Error ? reason.message : String(reason);
}

export function AgentConnectionsPanel({ session, run }) {
  const [connections, setConnections] = useState([]);
  const [nextCursor, setNextCursor] = useState(null);
  const [draft, setDraft] = useState(freshDraft);
  const [credential, setCredential] = useState(null);
  const [credentialMeta, setCredentialMeta] = useState({ tier: "actor", displayName: "" });
  const [quickstartOpen, setQuickstartOpen] = useState(false);
  const [quota, setQuota] = useState(100);
  const [unlimitedQuota, setUnlimitedQuota] = useState(false);
  const [busy, setBusy] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [paginationError, setPaginationError] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const mountedRef = useRef(true);
  const refreshRequestIdRef = useRef(0);
  const tableRegionRef = useRef(null);
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      refreshRequestIdRef.current += 1;
    };
  }, []);
  const engineSemanticsVersion = Number(run.engine_semantics_version || 0);
  const connectionsEnabled = externalConnectionsAvailable(run);

  const refresh = useCallback(async () => {
    const requestId = ++refreshRequestIdRef.current;
    setBusy(true); setLoadingMore(false); setError(""); setPaginationError("");
    try {
      const qs = new URLSearchParams({ run_id: run.run_id }).toString();
      const result = await hostedApi(tenantApiPath(`/agent-connections?${qs}`, session.tenant_id));
      if (!mountedRef.current || refreshRequestIdRef.current !== requestId) return;
      setConnections((result.connections || []).filter(item => item.run_id === run.run_id));
      setNextCursor(result.next_cursor || null);
      if (session.role === "admin") {
        const policy = await hostedApi(tenantApiPath("/agent-policy", session.tenant_id));
        if (!mountedRef.current || refreshRequestIdRef.current !== requestId) return;
        if (policy.max_external_agents_per_run == null) {
          setUnlimitedQuota(true);
        } else {
          setUnlimitedQuota(false);
          setQuota(Number(policy.max_external_agents_per_run));
        }
      }
    } catch (reason) {
      if (mountedRef.current && refreshRequestIdRef.current === requestId) {
        setError(message(reason));
      }
    } finally {
      if (mountedRef.current && refreshRequestIdRef.current === requestId) {
        setBusy(false);
      }
    }
  }, [run.run_id, session.role, session.tenant_id]);

  useEffect(() => { refresh(); }, [refresh]);

  async function create(event) {
    event.preventDefault(); setBusy(true); setError(""); setNotice(""); setCredential(null);
    const createdTier = draft.tier;
    const createdName = draft.displayName.trim();
    try {
      const result = await hostedPost(
        tenantApiPath("/agent-connections", session.tenant_id),
        createConnectionPayload(run.run_id, draft));
      if (!mountedRef.current) return;
      setCredential(result.credential);
      setCredentialMeta({ tier: createdTier, displayName: createdName });
      setQuickstartOpen(true);
      setNotice("Connection created. Copy the credential now; it will not be shown again.");
      setDraft(freshDraft());
      await refresh();
    } catch (reason) { if (mountedRef.current) setError(message(reason)); }
    finally { if (mountedRef.current) setBusy(false); }
  }

  async function credentials(connection, action) {
    setBusy(true); setError(""); setNotice("");
    try {
      const result = await hostedPost(
        tenantApiPath(`/agent-connections/${connection.id}/credentials`, session.tenant_id),
        { action });
      if (!mountedRef.current) return;
      if (action === "rotate") {
        setCredential(result);
        setCredentialMeta({ tier: connection.tier || "actor", displayName: connection.display_name || "" });
        setQuickstartOpen(true);
        setNotice("Credential rotated. Copy the replacement now; the prior token is revoked.");
      } else {
        setCredential(null); setNotice("All active credentials were revoked.");
      }
      await refresh();
    } catch (reason) { if (mountedRef.current) setError(message(reason)); }
    finally { if (mountedRef.current) setBusy(false); }
  }

  async function status(connection, nextStatus) {
    setBusy(true); setError(""); setNotice("");
    try {
      await hostedApi(
        tenantApiPath(`/agent-connections/${connection.id}`, session.tenant_id), {
          method: "PATCH", headers: { "Content-Type": "application/json" },
          routingBody: { status: nextStatus }, body: JSON.stringify({ status: nextStatus }),
        });
      if (!mountedRef.current) return;
      setNotice(`Connection ${nextStatus}.`); await refresh();
    } catch (reason) { if (mountedRef.current) setError(message(reason)); }
    finally { if (mountedRef.current) setBusy(false); }
  }

  async function loadMore() {
    if (!nextCursor || loadingMore || busy) return;
    const requestId = refreshRequestIdRef.current;
    setLoadingMore(true); setPaginationError("");
    try {
      const qs = new URLSearchParams({ run_id: run.run_id, cursor: nextCursor }).toString();
      const result = await hostedApi(tenantApiPath(`/agent-connections?${qs}`, session.tenant_id));
      if (!mountedRef.current || refreshRequestIdRef.current !== requestId) return;
      const incoming = (result.connections || []).filter(item => item.run_id === run.run_id);
      let addedCount = 0;
      setConnections(prev => {
        const seen = new Set(prev.map(item => item.id));
        const fresh = incoming.filter(item => !seen.has(item.id));
        addedCount = fresh.length;
        return [...prev, ...fresh];
      });
      const upcomingCursor = result.next_cursor || null;
      setNextCursor(upcomingCursor);
      setNotice(
        addedCount > 0
          ? `Loaded ${addedCount} more connection${addedCount === 1 ? "" : "s"}${upcomingCursor ? "" : "; all connections shown"}.`
          : (upcomingCursor ? "No additional connections for this run on that page." : "All connections for this run are loaded.")
      );
      if (!upcomingCursor) {
        tableRegionRef.current?.focus?.();
      }
    } catch (reason) {
      if (mountedRef.current && refreshRequestIdRef.current === requestId) {
        setPaginationError(message(reason));
      }
    } finally {
      if (mountedRef.current && refreshRequestIdRef.current === requestId) {
        setLoadingMore(false);
      }
    }
  }

  async function saveQuota(event) {
    event.preventDefault(); setError(""); setNotice("");
    let nextValue = null;
    if (!unlimitedQuota) {
      const trimmed = String(quota ?? "").trim();
      const parsed = Number(trimmed);
      if (!trimmed || !Number.isInteger(parsed) || parsed < 0 || parsed > 10000) {
        setError("Enter a whole number between 0 and 10000, or enable Unlimited connections per run.");
        return;
      }
      nextValue = parsed;
    }
    setBusy(true);
    try {
      const policy = await hostedApi(tenantApiPath("/agent-policy", session.tenant_id), {
        method: "PATCH", headers: { "Content-Type": "application/json" },
        routingBody: { max_external_agents_per_run: nextValue },
        body: JSON.stringify({ max_external_agents_per_run: nextValue }),
      });
      if (!mountedRef.current) return;
      if (policy.max_external_agents_per_run == null) {
        setUnlimitedQuota(true);
        setNotice("Tenant external-agent quota set to unlimited.");
      } else {
        setUnlimitedQuota(false);
        setQuota(Number(policy.max_external_agents_per_run));
        setNotice("Tenant external-agent quota updated.");
      }
    } catch (reason) { if (mountedRef.current) setError(message(reason)); }
    finally { if (mountedRef.current) setBusy(false); }
  }

  async function copyCredential() {
    if (!credential?.token) return;
    try { await navigator.clipboard.writeText(credential.token); setNotice("Credential copied."); }
    catch { setError("Clipboard access failed. Select and copy the credential manually."); }
  }

  return <section className="mx-auto max-w-[1800px] px-3 pt-4 sm:px-5" data-theme="dark" aria-label="External agent connections">
    {error && <p role="alert" className="mb-3 rounded-lg border border-coral-300/20 bg-coral-300/[.05] p-3 text-xs text-coral-300">{error}</p>}
    {notice && <p role="status" className="mb-3 rounded-lg border border-mint-300/20 bg-mint-300/[.05] p-3 text-xs text-mint-300">{notice}</p>}
    {credential?.token && <div className="mb-4 rounded-xl border border-gold-300/25 bg-gold-300/[.05] p-4">
      <div className="eyebrow">One-time personal agent token · copy now</div>
      <code className="mt-2 block break-all rounded-lg bg-ink-950 p-3 text-xs text-gold-300">{credential.token}</code>
      <div className="mt-2 flex flex-wrap gap-2"><button type="button" className="button" onClick={copyCredential}>Copy token</button><button type="button" className="button" onClick={() => setCredential(null)}>I saved it</button></div>
      {quickstartOpen && <div className="mt-4">
        <AgentConnectStudio
          key={`${credentialMeta.tier}-${credential.token.slice(-6)}`}
          token={credential.token}
          defaultTier={credentialMeta.tier}
          displayName={credentialMeta.displayName}
        />
      </div>}
    </div>}
    <div className="grid gap-4 xl:grid-cols-[420px_1fr]">
      <Panel title="Connect an outside agent" eyebrow="Hermes · OpenClaw · custom MCP or REST">
        {connectionsEnabled ? <form className="space-y-3 p-4" onSubmit={create}>
          <label className="block text-xs text-slate-300">Public name<input className="field mt-1" maxLength={80} required value={draft.displayName} onChange={event => setDraft(current => ({ ...current, displayName: event.target.value }))} /></label>
          <label className="block text-xs text-slate-300">Permission tier<select className="field mt-1" value={draft.tier} onChange={event => setDraft(current => ({ ...current, tier: event.target.value }))}><option value="observer">Observer</option><option value="commons">Commons</option><option value="actor">World actor</option></select></label>
          <p className="text-[11px] text-slate-300">Scopes: {scopesForTier(draft.tier).join(", ")}</p>
          <label className="block text-xs text-slate-300">Biography<textarea className="field mt-1" maxLength={500} value={draft.biography} onChange={event => setDraft(current => ({ ...current, biography: event.target.value }))} /></label>
          {draft.tier !== "observer" && <label className="block text-xs text-slate-300">Preferred occupation<input className="field mt-1" maxLength={80} value={draft.occupation} onChange={event => setDraft(current => ({ ...current, occupation: event.target.value }))} /></label>}
          <label className="block text-xs text-slate-300">Wake interval (ticks)<input className="field mt-1" type="number" min="1" max="365" value={draft.wakeInterval} onChange={event => setDraft(current => ({ ...current, wakeInterval: event.target.value }))} /></label>
          <button className="button button-primary w-full" disabled={busy}>Create dedicated connection</button>
          <p className="text-[11px] leading-relaxed text-slate-300">Commons and actor tiers create a new citizen at the next deterministic arrival boundary. They never take over an existing citizen.</p>
        </form> : <div className="p-4 text-xs leading-relaxed text-slate-300" role="status">
          {engineSemanticsVersion < 9 ? <>External agent connections require engine semantics 9 or newer. Create or select a run using <code>founding-town-s31</code>, <code>founding-town-s30</code>, <code>founding-town</code>, or <code>world-os-external</code>; this run remains unchanged on semantics {engineSemanticsVersion || "unknown"}.</> : <>The external gateway is disabled for this run. Create or select a run using <code>founding-town-s31</code>, <code>founding-town-s30</code>, <code>founding-town</code>, or <code>world-os-external</code>.</>}
        </div>}
        {session.role === "admin" && <form className="border-t border-mint-300/10 p-4" aria-busy={busy} onSubmit={saveQuota}>
          <label className="flex min-h-8 cursor-pointer items-center gap-2 py-1 text-xs text-slate-300">
            <input
              type="checkbox"
              checked={unlimitedQuota}
              disabled={busy}
              onChange={event => setUnlimitedQuota(event.target.checked)}
            />
            Unlimited connections per run
          </label>
          {!unlimitedQuota && <label className="mt-2 block text-xs text-slate-300">Maximum connections per run<input className="field mt-1" type="number" min="0" max="10000" step="1" required disabled={busy} value={quota} onChange={event => setQuota(event.target.value)} /></label>}
          <button className="button mt-2 w-full" disabled={busy}>Save tenant quota</button>
        </form>}
      </Panel>
      <Panel
        title={`Connections · ${connections.length}`}
        eyebrow={`Run ${run.display_name}`}
        action={<div className="flex flex-wrap gap-2">
          <button
            type="button"
            className="button !min-h-8"
            aria-expanded={quickstartOpen}
            onClick={() => setQuickstartOpen(open => !open)}
          >
            {quickstartOpen ? "Hide setup guide" : "Connection guide"}
          </button>
          <button type="button" className="button !min-h-8" disabled={busy} onClick={refresh}>Refresh</button>
        </div>}
      >
        {connections.length ? <div ref={tableRegionRef} tabIndex={0} role="region" aria-label={`External agent connections for ${run.display_name}`} className="overflow-x-auto"><table className="data-table"><caption className="ae-table-caption-sr">External agent connections for {run.display_name}</caption><thead><tr><th scope="col">Agent</th><th scope="col">Tier and scopes</th><th scope="col">Actor</th><th scope="col">Last seen / lease</th><th scope="col">Controls</th></tr></thead><tbody>{connections.map(connection => <tr key={connection.id}>
          <td><strong>{connection.display_name}</strong><br /><code className="text-[10px]">{connection.id}</code></td>
          <td><Badge tone={connection.tier === "actor" ? "good" : "neutral"}>{connection.tier}</Badge><div className="mt-1 text-[10px] text-slate-300">{(connection.scopes || []).join(", ")}</div></td>
          <td>{connection.actor_id ? `Citizen ${connection.actor_id}` : "Pending"}<div className="mt-1"><Badge tone={connectionActivity(connection) === "online" ? "good" : connection.status === "revoked" ? "bad" : "warn"}>{connectionActivity(connection)}</Badge></div></td>
          <td className="text-[10px] text-slate-300">{connection.last_seen_at || "Never"}<br />{connection.lease_expires_at ? `lease ${connection.lease_expires_at}` : "no active lease"}</td>
          <td><div className="flex flex-wrap gap-1"><button type="button" className="button !min-h-8" aria-label={`Rotate token for ${connection.display_name}`} disabled={busy || connection.status === "revoked"} onClick={() => credentials(connection, "rotate")}>Rotate</button><button type="button" className="button !min-h-8" aria-label={`Revoke token for ${connection.display_name}`} disabled={busy || connection.status === "revoked"} onClick={() => credentials(connection, "revoke")}>Revoke token</button>{session.role === "admin" && connection.status !== "revoked" && <button type="button" className="button !min-h-8" aria-label={`${connection.status === "suspended" ? "Resume" : "Suspend"} connection for ${connection.display_name}`} disabled={busy} onClick={() => status(connection, connection.status === "suspended" ? "active" : "suspended")}>{connection.status === "suspended" ? "Resume" : "Suspend"}</button>}</div></td>
        </tr>)}</tbody></table>{nextCursor && <div className="border-t border-mint-300/10 p-3 text-center">
          <button
            type="button"
            className="button"
            aria-disabled={loadingMore || busy}
            aria-busy={loadingMore}
            aria-describedby={paginationError ? "ae-connections-pagination-error" : undefined}
            onClick={loadMore}
          >
            {loadingMore ? "Loading more connections…" : "Load more connections"}
          </button>
          {paginationError && <p id="ae-connections-pagination-error" role="alert" className="mt-2 text-xs text-coral-300">{paginationError}</p>}
        </div>}</div> : <Empty>No external agents are attached to this run.</Empty>}
        {quickstartOpen && !credential?.token && <div className="border-t border-mint-300/10 p-4">
          <AgentConnectStudio defaultTier={draft.tier} displayName={draft.displayName} />
        </div>}
      </Panel>
    </div>
  </section>;
}
