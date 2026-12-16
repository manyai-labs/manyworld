import { lazy, Suspense, useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useParams } from 'react-router';
import { useObserverViewState, projectionScopeParams } from '../app/observerViewState';
import { projectionApi, workspaceApi } from '../app/api';
import { useHostedSession } from '../app/hostedContext';
import { BanksPanel, FirmsPanel, InstitutionsPanel } from '../components/WorldPanels';
import { OraclePanel, CalibrationPanel, CostPanel } from '../components/OracleAndCost';
import { AcceptancePanel } from '../components/AcceptancePanel';
import { AgentConnectionsPanel } from '../components/AgentConnectionsPanel';
import { ReplayModal } from '../components/ReplayModal';
import { RunReportNotice } from '../components/RunReportNotice';
import { ShockModal } from '../components/ShockModal';

const MacroOverview = lazy(() => import('../components/MacroOverview'));
const ENDPOINTS = {
  economy: { banks: '/api/banks', firms: '/api/firms', institutions: '/api/institutions', metrics: '/api/metrics' },
  tools: { cost: '/api/cost', oracle: '/api/oracle/predictions', acceptance: '/api/acceptance/status', calibration: '/api/oracle/calibration?scope=run', calibrationAll: '/api/oracle/calibration?scope=all' },
};

export function CityOperationsWorkspace({ kind = 'tools' }) {
  const hostedSession = useHostedSession();
  const hosted = Boolean(hostedSession);
  const { runId } = useParams();
  const [state] = useObserverViewState();
  const [replay, setReplay] = useState(false);
  const [shockOpen, setShockOpen] = useState(false);
  const [shockLibrary, setShockLibrary] = useState({ kinds: [], trigger_types: [] });
  const [actionError, setActionError] = useState('');
  const [actionNotice, setActionNotice] = useState('');
  const historical = state.tick !== 'live';

  const query = useQuery({
    queryKey: ['city-operations', runId, state.fork, state.tick, kind],
    enabled: !historical,
    retry: false,
    refetchInterval: kind === 'economy' ? 5000 : 15000,
    queryFn: async ({ signal }) => {
      const frame = await projectionApi(`/api/v2/snapshot?${projectionScopeParams(state)}&domains=summary`, signal);
      if (frame.run_id !== runId) throw new Error('The current server belongs to a different run.');
      const status = await workspaceApi('/api/run/status', { signal });
      if (status.run_id !== runId) throw new Error('Run changed while reading operator data.');
      const entries = await Promise.all(Object.entries(ENDPOINTS[kind]).map(async ([key, path]) => [key, await workspaceApi(path, { signal })]));
      return { status, ...Object.fromEntries(entries) };
    },
  });

  useEffect(() => {
    if (!shockOpen || hosted) return;
    const controller = new AbortController();
    workspaceApi('/api/shocks', { signal: controller.signal })
      .then(result => {
        if (!controller.signal.aborted && result && typeof result === 'object') {
          setShockLibrary(result);
        }
      })
      .catch(() => {
        /* ShockModal falls back to built-in shock defaults when library fetch is unavailable. */
      });
    return () => controller.abort();
  }, [shockOpen, hosted]);

  async function act(path, body = {}) {
    if (historical || query.isError || !query.data) throw new Error('Current run data is unavailable.');
    const status = await workspaceApi('/api/run/status');
    if (status.run_id !== runId) throw new Error('The current run changed.');
    const result = await workspaceApi(path, { method: 'POST', body: JSON.stringify(body) });
    await query.refetch();
    return result;
  }

  if (historical) {
    return (
      <p className="city-capability-note rounded-[8px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-1,#FAFCFA)] px-4 py-3 text-xs leading-relaxed text-[var(--ae-text-2,#4A5C6E)]">
        These operator summaries describe the current run only and are hidden while inspecting day {state.tick}. Use Businesses &amp; banks and Markets for the public evidence available at that day, or return to Live.
      </p>
    );
  }
  if (query.isPending) {
    return (
      <p role="status" className="rounded-[8px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-1,#FAFCFA)] px-4 py-3 text-xs text-[var(--ae-text-2,#4A5C6E)]">
        Reading {kind === 'economy' ? 'economic' : 'operator'} records…
      </p>
    );
  }
  if (query.isError) {
    return (
      <p role="alert" className="flex flex-wrap items-center gap-3 rounded-[8px] border border-[var(--ae-neg,#E44732)] bg-[var(--ae-wash-neg,#FCECE9)] px-4 py-3 text-xs text-[var(--ae-ink-neg,#8F1F12)]">
        <span>{query.error.message}</span>
        <button type="button" className="button whitespace-nowrap" onClick={() => query.refetch()}>Retry</button>
      </p>
    );
  }

  const data = query.data;
  const statusLabel = data.status.running ? 'Running' : (data.status.status || 'Paused');
  const providerMode = data.status.provider_readiness?.mode || 'scripted';
  const hostedRunIdentifiers = hostedSession?.run
    ? [
      hostedSession.run.run_id,
      hostedSession.run.run_key,
      hostedSession.run.slug,
      hostedSession.run.id,
    ].filter(Boolean).map(String)
    : [];
  const hostedRunMatchesRoute = Boolean(
    runId
    && hostedRunIdentifiers.includes(String(runId))
    && (!data.status?.run_id || hostedRunIdentifiers.includes(String(data.status.run_id))),
  );
  const canManageHostedConnections = Boolean(
    hostedSession
    && hostedSession.run
    && hostedRunMatchesRoute
    && (hostedSession.role === 'admin' || hostedSession.role === 'agent_owner'),
  );

  return (
    <section className="city-operator-panels space-y-3 text-[var(--ae-text,#263A53)]">
      <p className="city-capability-note rounded-[8px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-1,#FAFCFA)] px-4 py-2.5 text-xs text-[var(--ae-text-2,#4A5C6E)]">
        Current operator snapshot · day <strong className="font-mono tabular-nums text-[var(--ae-text-hi,#12233F)]">{data.status.tick}</strong>
        {data.status.active_tick > data.status.tick ? ` · day ${data.status.active_tick} is in progress` : ''}. Live balance sheets and operations are separate from the committed-day activity feed.
      </p>

      {kind === 'economy' ? (
        <>
          <Suspense fallback={<p role="status" className="text-xs text-[var(--ae-text-2,#4A5C6E)]">Loading recorded metrics…</p>}>
            <MacroOverview metrics={data.metrics} />
          </Suspense>
          <div className="city-financial-grid">
            <BanksPanel banks={data.banks} />
            <FirmsPanel firms={data.firms} />
            <InstitutionsPanel institutions={data.institutions} />
          </div>
        </>
      ) : (
        <>
          {/* Operator Control Bar */}
          <div
            className="city-context-actions flex flex-wrap items-center justify-between gap-3 rounded-[8px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-1,#FAFCFA)] px-4 py-2.5"
            role="region"
            aria-label="Operator controls"
          >
            <div className="flex flex-wrap items-center gap-2.5">
              <span className="inline-flex items-center gap-1.5 whitespace-nowrap rounded-[3px] border border-[var(--ae-pos,#6A8418)] bg-[var(--ae-wash-pos,#EDF5D1)] px-2.5 py-1 font-mono text-[11px] font-semibold tabular-nums text-[var(--ae-ink-pos,#12233F)]">
                <span className="inline-block h-2 w-2 rounded-full bg-[var(--ae-pos-dot,#B7D64A)]" aria-hidden="true" />
                Live · Day {data.status.tick} · {statusLabel}
              </span>
              <span className="whitespace-nowrap rounded-[3px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-2,#E5ECE9)] px-2.5 py-1 font-mono text-[11px] text-[var(--ae-text-2,#4A5C6E)]">
                Native agents: {providerMode}
              </span>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              {!hosted && (
                <button
                  type="button"
                  className="button button-primary whitespace-nowrap"
                  onClick={() => {
                    setActionError('');
                    setActionNotice('');
                    setShockOpen(true);
                  }}
                >
                  Inject Shock
                </button>
              )}
              <button
                type="button"
                className="button whitespace-nowrap"
                onClick={() => setReplay(true)}
              >
                Replay viewer
              </button>
              <button
                type="button"
                className="button whitespace-nowrap"
                onClick={() => {
                  setActionError('');
                  setActionNotice('');
                  act('/api/report')
                    .then(() => setActionNotice('Run report generated from the committed boundary.'))
                    .catch(error => setActionError(error.message));
                }}
              >
                Generate report
              </button>
            </div>
          </div>

          <RunReportNotice status={data.status} />

          {actionNotice && (
            <p role="status" className="rounded-[3px] border border-[var(--ae-pos,#6A8418)] bg-[var(--ae-wash-pos,#EDF5D1)] px-3 py-2 text-xs font-medium text-[var(--ae-ink-pos,#12233F)]">
              {actionNotice}
            </p>
          )}
          {actionError && (
            <p role="alert" className="rounded-[3px] border border-[var(--ae-neg,#E44732)] bg-[var(--ae-wash-neg,#FCECE9)] px-3 py-2 text-xs font-medium text-[var(--ae-ink-neg,#8F1F12)]">
              {actionError}
            </p>
          )}

          {/* 2-Column Analytical Ops Row: Ask the Oracle + Provider Operations & Acceptance Gates */}
          <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
            <div className="xl:col-span-7">
              <OraclePanel oracle={data.oracle} act={act} readOnly={hosted} className="h-full" />
            </div>
            <div className="flex flex-col gap-3 xl:col-span-5">
              <CostPanel cost={data.cost} readiness={data.status.provider_readiness} className="" />
              <AcceptancePanel acceptance={data.acceptance} className="" />
            </div>
          </div>

          <CalibrationPanel calibration={{ run: data.calibration, all: data.calibrationAll, errors: [] }} />

          {/* Bottom Full-Width Zone: External Agent Connections */}
          {canManageHostedConnections ? (
            <AgentConnectionsPanel session={hostedSession} run={hostedSession.run} />
          ) : !hosted && (
            <section
              className="overflow-hidden rounded-[8px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-1,#FAFCFA)]"
              aria-label="External Agent Connections"
            >
              <header className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-2,#E5ECE9)] px-4 py-2.5">
                <div className="flex flex-wrap items-baseline gap-3">
                  <h2 className="text-sm font-semibold text-[var(--ae-text-hi,#12233F)]">External Agent Connections</h2>
                  <span className="font-mono text-[10.5px] uppercase tracking-[0.06em] text-[var(--ae-text-3,#526476)]">
                    Hermes · OpenClaw · MCP · REST Gateway
                  </span>
                </div>
                <span className="whitespace-nowrap rounded-[3px] border border-[var(--ae-border-soft,#C8D0D3)] bg-[var(--ae-surface-1,#FAFCFA)] px-2.5 py-0.5 font-mono text-[10.5px] font-semibold text-[var(--ae-text-hi,#12233F)]">
                  Local Passport &amp; Hosted Gateway
                </span>
              </header>
              <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 text-xs leading-relaxed text-[var(--ae-text-2,#4A5C6E)]">
                <p className="m-0 max-w-3xl">
                  Attach external agents via the local Passport menu (<strong className="text-[var(--ae-text-hi,#12233F)]">Connections</strong> in the top command bar) or in multi-tenant hosted mode. External actors join at deterministic arrival boundaries and never write money outside the validated ledger.
                </p>
                <span className="whitespace-nowrap rounded-[3px] border border-[var(--ae-cyan,#48AEB0)] bg-[var(--ae-wash-cyan,#E4F4F4)] px-2.5 py-1 font-mono text-[10.5px] font-semibold text-[var(--ae-ink-cyan,#134C4E)]">
                  Gateway boundary enforced
                </span>
              </div>
            </section>
          )}

          {shockOpen && !hosted && (
            <ShockModal
              library={shockLibrary}
              tick={data.status.tick}
              act={act}
              onClose={() => setShockOpen(false)}
            />
          )}
          {replay && <ReplayModal onClose={() => setReplay(false)} />}
        </>
      )}
    </section>
  );
}
