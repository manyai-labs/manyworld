import { useInfiniteQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useState } from 'react';
import { useParams, useSearchParams } from 'react-router';
import { projectionApi } from '../app/api';
import { useObserverViewState, projectionScopeParams } from '../app/observerViewState';
import { NewsCommunicationsWorkspace } from './NewsCommunicationsWorkspace';
import { UnsealingVault } from './UnsealingVault';

function RecordedInformation({kind}:{kind:'news'|'conversations'}) {
  const {runId}=useParams();
  const [state]=useObserverViewState();
  const client=useQueryClient();
  const queryKey=['world-os',runId,state.fork,'city-information',kind,state.tick];
  const query=useInfiniteQuery({
    queryKey,initialPageParam:null as {before:number;tick:number}|null,retry:false,staleTime:Infinity,
    queryFn:async ({pageParam,signal})=>{
      const params=projectionScopeParams({...state,tick:pageParam?String(pageParam.tick):state.tick});
      params.set('limit','30');if(pageParam)params.set('before_id',String(pageParam.before));
      const frame=await projectionApi<any>(`/api/v2/city/${kind}?${params}`,signal);
      if(frame.run_id!==runId || (state.fork!==null&&frame.fork_id!==state.fork)
        || (state.tick!=='live'&&String(frame.tick)!==state.tick))throw new Error('Information belongs to a different City context.');
      return frame;
    },
    getNextPageParam:last=>last.data.next_before_id?{before:last.data.next_before_id,tick:last.tick}:undefined,
  });
  const rows=query.data?.pages.flatMap(page=>page.data.items)||[];
  return <section
    className="cw-card city-recorded-information"
    aria-label={kind==='news'?'City newsroom':'Recorded public conversations'}
    style={{
      background: 'var(--ae-surface-1, #FAFCFA)',
      border: '1px solid var(--ae-border-soft, #C8D0D3)',
      borderRadius: '8px',
      overflow: 'hidden',
      color: 'var(--ae-text, #263A53)',
    }}
  >
    <header
      style={{
        display: 'flex',
        flexWrap: 'wrap',
        alignItems: 'center',
        justifyContent: 'space-between',
        gap: '10px',
        padding: '10px 14px',
        background: 'var(--ae-surface-2, #E5ECE9)',
        borderBottom: '1px solid var(--ae-border-soft, #C8D0D3)',
      }}
    >
      <div style={{ display: 'flex', alignItems: 'baseline', gap: '10px', flexWrap: 'wrap' }}>
        <h3 style={{ margin: 0, fontFamily: 'var(--ae-font-display)', fontSize: '16px', fontWeight: 700, color: 'var(--ae-text-hi, #12233F)' }}>
          {kind==='news'?'Newsroom':'Public conversations'}
        </h3>
        <span
          className="cw-pill cw-pill--neutral"
          style={{
            padding: '2px 7px',
            borderRadius: '3px',
            border: '1px solid var(--ae-border-soft, #C8D0D3)',
            background: 'var(--ae-surface-1, #FAFCFA)',
            fontFamily: 'var(--ae-font-mono)',
            fontSize: '10px',
            fontWeight: 600,
            color: 'var(--ae-text-2, #4A5C6E)',
            whiteSpace: 'nowrap',
          }}
        >
          Day {query.data?.pages[0]?.tick??'…'}
        </span>
      </div>
      {state.tick==='live'&&<button
        type="button"
        className="cw-btn cw-btn--secondary"
        disabled={query.isFetching}
        onClick={()=>client.resetQueries({queryKey,exact:true})}
        style={{
          minHeight: '32px',
          padding: '0 10px',
          borderRadius: '3px',
          border: '1px solid var(--ae-border, #8FA0AA)',
          background: query.isFetching ? 'var(--ae-disabled-bg, #EAEFED)' : 'var(--ae-surface-1, #FAFCFA)',
          color: query.isFetching ? 'var(--ae-disabled-ink, #647485)' : 'var(--ae-text-hi, #12233F)',
          fontSize: '12px',
          fontWeight: 600,
          cursor: query.isFetching ? 'not-allowed' : 'pointer',
          whiteSpace: 'nowrap',
        }}
      >
        Refresh day
      </button>}
    </header>
    <div style={{ padding: '12px 14px', display: 'grid', gap: '12px' }}>
      {query.isPending&&<p role="status" style={{ margin: 0, fontSize: '12px', color: 'var(--ae-text-2, #4A5C6E)' }}>Reading stored {kind}…</p>}
      {query.isError&&<p role="alert" style={{ margin: 0, padding: '8px 10px', borderRadius: '3px', border: '1px solid var(--ae-neg, #E44732)', background: 'var(--ae-wash-neg, #FCECE9)', color: 'var(--ae-ink-neg, #8F1F12)', fontSize: '12px' }}>{query.error.message}</p>}
      {!query.isPending&&!query.isError&&!rows.length&&<p style={{ margin: 0, fontSize: '12px', color: 'var(--ae-text-2, #4A5C6E)' }}>No {kind==='news'?'news stories':'public conversations'} recorded on this day.</p>}
      {rows.map((row:any, rowIdx:number)=><article
        key={row.id}
        style={{
          paddingTop: rowIdx > 0 ? '12px' : 0,
          borderTop: rowIdx > 0 ? '1px solid var(--ae-divider, #DCE3E5)' : 'none',
          display: 'grid',
          gap: '6px',
        }}
      >{kind==='news'?<>
        <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '8px' }}>
          <small style={{ fontFamily: 'var(--ae-font-mono)', fontSize: '11px', color: 'var(--ae-text-3, #526476)' }}>
            {row.outlet_name||'Newsroom'} · day {row.tick}
          </small>
          {row.numeric_claims_redacted&&(
            <span
              style={{
                padding: '1px 6px',
                borderRadius: '3px',
                border: '1px solid var(--ae-caution, #B4690E)',
                background: 'var(--ae-wash-caution, #FDF4E1)',
                color: 'var(--ae-ink-caution, #6E3F04)',
                fontFamily: 'var(--ae-font-mono)',
                fontSize: '10px',
                fontWeight: 600,
              }}
            >
              unsupported numeric claims removed
            </span>
          )}
        </div>
        <h4 style={{ margin: 0, fontSize: '14px', fontWeight: 700, color: 'var(--ae-text-hi, #12233F)' }}>{row.headline}</h4>
        <p style={{ margin: 0, fontSize: '13px', lineHeight: 1.55, color: 'var(--ae-text, #263A53)' }}>{row.body}</p>
      </>:<>
        <h4 style={{ margin: 0, fontSize: '14px', fontWeight: 700, color: 'var(--ae-text-hi, #12233F)' }}>{row.topic||`Conversation #${row.id}`}</h4>
        {row.messages.map((message:any,index:number)=><p key={index} style={{ margin: 0, fontSize: '13px', lineHeight: 1.55, color: 'var(--ae-text, #263A53)' }}>
          <strong style={{ color: 'var(--ae-text-hi, #12233F)' }}>{message.name}: </strong>{message.text}{message.text_truncated?'… [stored text truncated]':''}
        </p>)}
        {row.messages_truncated&&<p style={{ margin: 0, fontFamily: 'var(--ae-font-mono)', fontSize: '11px', color: 'var(--ae-text-3, #526476)' }}>Showing the first 64 messages.</p>}
      </>}</article>)}
      {query.hasNextPage&&<button
        type="button"
        className="cw-btn cw-btn--secondary"
        disabled={query.isFetchingNextPage}
        onClick={()=>query.fetchNextPage()}
        style={{
          justifySelf: 'start',
          minHeight: '36px',
          padding: '0 12px',
          borderRadius: '3px',
          border: '1px solid var(--ae-border, #8FA0AA)',
          background: 'var(--ae-surface-2, #E5ECE9)',
          color: 'var(--ae-text-hi, #12233F)',
          fontSize: '12px',
          fontWeight: 600,
          cursor: 'pointer',
        }}
      >
        Load more {kind}
      </button>}
    </div>
  </section>;
}
export function CityInformationPanel() {
  const {threadId}=useParams();
  const [params]=useSearchParams();
  const requested=Boolean(threadId)||['agent','truth'].includes(params.get('view')||'');
  const [threadsOpen,setThreadsOpen]=useState(requested);
  useEffect(()=>{if(requested)setThreadsOpen(true);},[requested]);
  return <div style={{ display: 'grid', gap: '16px' }}>
    <UnsealingVault/>
    <div className="city-information-grid" style={{ gap: '16px' }}>
      <RecordedInformation kind="conversations"/>
      <RecordedInformation kind="news"/>
    </div>
    <details
      className="cw-card city-secondary"
      open={threadsOpen}
      onToggle={event=>setThreadsOpen(event.currentTarget.open)}
      style={{
        display: 'block',
        background: 'var(--ae-surface-1, #FAFCFA)',
        border: '1px solid var(--ae-border-soft, #C8D0D3)',
        borderRadius: '8px',
        padding: '12px 14px',
        color: 'var(--ae-text, #263A53)',
      }}
    >
      <summary style={{ cursor: 'pointer', fontWeight: 700, fontSize: '14px', color: 'var(--ae-text-hi, #12233F)' }}>
        Authorized communication threads
      </summary>
      <div style={{ marginTop: '12px' }}>
        <NewsCommunicationsWorkspace/>
      </div>
    </details>
  </div>;
}
