import { useCallback, useEffect, useState } from "react";
import { hostedApi, hostedPost } from "../api.js";
import { connectionActivity, createConnectionPayload, externalConnectionsAvailable, scopesForTier } from "../agentConnections.js";
import { tenantApiPath } from "../hostedRouting.js";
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
  const [draft, setDraft] = useState(freshDraft);
  const [credential, setCredential] = useState(null);
  const [quota, setQuota] = useState(100);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const engineSemanticsVersion = Number(run.engine_semantics_version || 0);
  const connectionsEnabled = externalConnectionsAvailable(run);

  const refresh = useCallback(async () => {
    setBusy(true); setError("");
    try {
      const result = await hostedApi(tenantApiPath("/agent-connections", session.tenant_id));
      setConnections((result.connections || []).filter(item => item.run_id === run.run_id));
      if (session.role === "admin") {
        const policy = await hostedApi(tenantApiPath("/agent-policy", session.tenant_id));
        setQuota(Number(policy.max_external_agents_per_run));
      }
    } catch (reason) { setError(message(reason)); }
    finally { setBusy(false); }
  }, [run.run_id, session.tenant_id, session.role]);

  useEffect(() => { refresh(); }, [refresh]);

  async function create(event) {
    event.preventDefault(); setBusy(true); setError(""); setNotice(""); setCredential(null);
    try {
      const result = await hostedPost(
        tenantApiPath("/agent-connections", session.tenant_id),
        createConnectionPayload(run.run_id, draft));
      setCredential(result.credential);
      setNotice("Connection created. Copy the credential now; it will not be shown again.");
      setDraft(freshDraft());
      await refresh();
    } catch (reason) { setError(message(reason)); }
    finally { setBusy(false); }
  }

  async function credentials(connection, action) {
    setBusy(true); setError(""); setNotice("");
    try {
      const result = await hostedPost(
        tenantApiPath(`/agent-connections/${connection.id}/credentials`, session.tenant_id),
        { action });
      if (action === "rotate") {
        setCredential(result);
        setNotice("Credential rotated. Copy the replacement now; the prior token is revoked.");
      } else {
        setCredential(null); setNotice("All active credentials were revoked.");
      }
      await refresh();
    } catch (reason) { setError(message(reason)); }
    finally { setBusy(false); }
  }

  async function status(connection, nextStatus) {
    setBusy(true); setError(""); setNotice("");
    try {
      await hostedApi(
        tenantApiPath(`/agent-connections/${connection.id}`, session.tenant_id), {
          method: "PATCH", headers: { "Content-Type": "application/json" },
          routingBody: { status: nextStatus }, body: JSON.stringify({ status: nextStatus }),
        });
      setNotice(`Connection ${nextStatus}.`); await refresh();
    } catch (reason) { setError(message(reason)); }
    finally { setBusy(false); }
  }

  async function saveQuota(event) {
    event.preventDefault(); setBusy(true); setError(""); setNotice("");
    try {
      const policy = await hostedApi(tenantApiPath("/agent-policy", session.tenant_id), {
        method: "PATCH", headers: { "Content-Type": "application/json" },
        routingBody: { max_external_agents_per_run: Number(quota) },
        body: JSON.stringify({ max_external_agents_per_run: Number(quota) }),
      });
      setQuota(Number(policy.max_external_agents_per_run));
      setNotice("Tenant external-agent quota updated.");
    } catch (reason) { setError(message(reason)); }
    finally { setBusy(false); }
  }

  async function copyCredential() {
    if (!credential?.token) return;
    try { await navigator.clipboard.writeText(credential.token); setNotice("Credential copied."); }
    catch { setError("Clipboard access failed. Select and copy the credential manually."); }
  }

  const tierScopes = scopesForTier(draft.tier);

  return (
    <section className="mx-auto max-w-[1800px] px-3 pt-4 sm:px-5" aria-label="External agent connections">
      {error && (
        <p role="alert" className="mb-3 rounded-[3px] border border-[var(--ae-neg,#E44732)] bg-[var(--ae-wash-neg,#FCECE9)] p-3 text-xs font-medium text-[var(--ae-ink-neg,#8F1F12)]">
          {error}
        </p>
      )}
      {notice && (
        <p role="status" className="mb-3 rounded-[3px] border border-[var(--ae-pos,#6A8418)] bg-[var(--ae-wash-pos,#EDF5D1)] p-3 text-xs font-medium text-[var(--ae-ink-pos,#12233F)]">
          {notice}
        </p>
      )}
      {credential?.token && (
        <div className="mb-4 rounded-[8px] border border-[var(--ae-caution,#B4690E)] border-l-4 bg-[var(--ae-wash-caution,#FDF4E1)] p-4 text-[var(--ae-ink-caution,#6E3F04)]">
          <div className="font-mono text-[10.5px] font-semibold uppercase tracking-wider text-[var(--ae-ink-caution,#6E3F04)]">
            One-time personal agent token · copy now (shown once — store safely)
          </div>
          <div className="mt-2.5 flex flex-wrap items-center gap-2.5">
            <code className="block flex-1 break-all rounded-[3px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-1,#FAFCFA)] px-3 py-2 font-mono text-xs font-semibold text-[var(--ae-text-hi,#12233F)]">
              {credential.token}
            </code>
            <div className="flex flex-wrap items-center gap-2">
              <button type="button" className="button button-primary whitespace-nowrap" onClick={copyCredential}>
                Copy token
              </button>
              <button type="button" className="button whitespace-nowrap" onClick={() => setCredential(null)}>
                I saved it
              </button>
            </div>
          </div>
        </div>
      )}

      <div className="grid gap-4 xl:grid-cols-[420px_1fr]">
        <Panel title="Connect an outside agent" eyebrow="Hermes · OpenClaw · custom MCP or REST">
          {connectionsEnabled ? (
            <form className="space-y-3 p-4" onSubmit={create}>
              <label className="block text-xs font-medium text-[var(--ae-text-2,#4A5C6E)]">
                Public name
                <input
                  className="field mt-1"
                  maxLength={80}
                  required
                  value={draft.displayName}
                  onChange={event => setDraft(current => ({ ...current, displayName: event.target.value }))}
                />
              </label>

              <label className="block text-xs font-medium text-[var(--ae-text-2,#4A5C6E)]">
                Permission tier
                <select
                  className="field mt-1"
                  value={draft.tier}
                  onChange={event => setDraft(current => ({ ...current, tier: event.target.value }))}
                >
                  <option value="observer">Observer</option>
                  <option value="commons">Commons</option>
                  <option value="actor">World actor</option>
                </select>
              </label>

              <div className="text-[11px] text-[var(--ae-text-2,#4A5C6E)]">
                <span className="font-mono text-[10px] font-semibold uppercase tracking-wider text-[var(--ae-text-3,#526476)]">Scopes: </span>
                <div className="mt-1 flex flex-wrap gap-1">
                  {tierScopes.map(scope => (
                    <span
                      key={scope}
                      className="whitespace-nowrap rounded-[3px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-2,#E5ECE9)] px-1.5 py-0.5 font-mono text-[10.5px] font-medium text-[var(--ae-text-hi,#12233F)]"
                    >
                      {scope}
                    </span>
                  ))}
                </div>
              </div>

              <label className="block text-xs font-medium text-[var(--ae-text-2,#4A5C6E)]">
                Biography
                <textarea
                  className="field mt-1"
                  maxLength={500}
                  value={draft.biography}
                  onChange={event => setDraft(current => ({ ...current, biography: event.target.value }))}
                />
              </label>

              {draft.tier !== "observer" && (
                <label className="block text-xs font-medium text-[var(--ae-text-2,#4A5C6E)]">
                  Preferred occupation
                  <input
                    className="field mt-1"
                    maxLength={80}
                    value={draft.occupation}
                    onChange={event => setDraft(current => ({ ...current, occupation: event.target.value }))}
                  />
                </label>
              )}

              <label className="block text-xs font-medium text-[var(--ae-text-2,#4A5C6E)]">
                Wake interval (ticks)
                <input
                  className="field mt-1"
                  type="number"
                  min="1"
                  max="365"
                  value={draft.wakeInterval}
                  onChange={event => setDraft(current => ({ ...current, wakeInterval: event.target.value }))}
                />
              </label>

              <button className="button button-primary w-full whitespace-nowrap" disabled={busy}>
                Create dedicated connection
              </button>
              <p className="text-[11px] leading-relaxed text-[var(--ae-text-3,#526476)]">
                Commons and actor tiers create a new citizen at the next deterministic arrival boundary. They never take over an existing citizen.
              </p>
            </form>
          ) : (
            <div className="p-4 text-xs leading-relaxed text-[var(--ae-text-2,#4A5C6E)]" role="status">
              {engineSemanticsVersion < 9 ? (
                <>External agent connections require engine semantics 9 or newer. Create or select a run using the <code className="font-mono text-[var(--ae-text-hi,#12233F)]">world-os-external</code> profile; this run remains unchanged on semantics {engineSemanticsVersion || "unknown"}.</>
              ) : (
                <>The external gateway is disabled for this run. Create or select a run using the <code className="font-mono text-[var(--ae-text-hi,#12233F)]">world-os-external</code> profile.</>
              )}
            </div>
          )}

          {session.role === "admin" && (
            <form className="border-t border-[var(--ae-divider,#DCE3E5)] p-4" onSubmit={saveQuota}>
              <label className="block text-xs font-medium text-[var(--ae-text-2,#4A5C6E)]">
                Maximum connections per run
                <input
                  className="field mt-1"
                  type="number"
                  min="0"
                  max="10000"
                  value={quota}
                  onChange={event => setQuota(event.target.value)}
                />
              </label>
              <button className="button mt-2 w-full whitespace-nowrap" disabled={busy}>Save tenant quota</button>
            </form>
          )}
        </Panel>

        <Panel
          title={`Connections · ${connections.length}`}
          eyebrow={`Run ${run.display_name}`}
          action={<button type="button" className="button !min-h-8 whitespace-nowrap" disabled={busy} onClick={refresh}>Refresh</button>}
        >
          {connections.length ? (
            <div className="overflow-x-auto">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Agent</th>
                    <th>Tier and scopes</th>
                    <th>Actor</th>
                    <th>Last seen / lease</th>
                    <th>Controls</th>
                  </tr>
                </thead>
                <tbody>
                  {connections.map(connection => {
                    const activity = connectionActivity(connection);
                    return (
                      <tr key={connection.id}>
                        <td className="whitespace-nowrap">
                          <strong className="font-semibold text-[var(--ae-text-hi,#12233F)]">{connection.display_name}</strong>
                          <br />
                          <code className="font-mono text-[10px] text-[var(--ae-text-3,#526476)]">{connection.id}</code>
                        </td>
                        <td>
                          <Badge tone={connection.tier === "actor" ? "good" : "neutral"}>{connection.tier}</Badge>
                          <div className="mt-1 font-mono text-[10px] text-[var(--ae-text-3,#526476)]">
                            {(connection.scopes || []).join(", ")}
                          </div>
                        </td>
                        <td className="whitespace-nowrap">
                          <div className="text-[var(--ae-text-hi,#12233F)]">
                            {connection.actor_id ? `Citizen ${connection.actor_id}` : "Pending"}
                          </div>
                          <div className="mt-1">
                            <Badge tone={activity === "online" ? "good" : connection.status === "revoked" ? "bad" : "warn"}>
                              <span className="whitespace-nowrap">{activity}</span>
                            </Badge>
                          </div>
                        </td>
                        <td className="whitespace-nowrap font-mono text-[10.5px] text-[var(--ae-text-2,#4A5C6E)]">
                          {connection.last_seen_at || "Never"}
                          <br />
                          {connection.lease_expires_at ? `lease ${connection.lease_expires_at}` : "no active lease"}
                        </td>
                        <td className="whitespace-nowrap">
                          <div className="inline-flex flex-wrap gap-1.5">
                            <button
                              type="button"
                              className="button !min-h-8 whitespace-nowrap"
                              disabled={busy || connection.status === "revoked"}
                              onClick={() => credentials(connection, "rotate")}
                            >
                              Rotate
                            </button>
                            <button
                              type="button"
                              className="button !min-h-8 whitespace-nowrap border-[var(--ae-neg,#E44732)] text-[var(--ae-ink-neg,#8F1F12)]"
                              disabled={busy || connection.status === "revoked"}
                              onClick={() => credentials(connection, "revoke")}
                            >
                              Revoke token
                            </button>
                            {session.role === "admin" && connection.status !== "revoked" && (
                              <button
                                type="button"
                                className="button !min-h-8 whitespace-nowrap"
                                disabled={busy}
                                onClick={() => status(connection, connection.status === "suspended" ? "active" : "suspended")}
                              >
                                {connection.status === "suspended" ? "Resume" : "Suspend"}
                              </button>
                            )}
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ) : (
            <Empty>No external agents are attached to this run.</Empty>
          )}
        </Panel>
      </div>
    </section>
  );
}
