import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useRef, useState } from 'react';
import { workspaceApi } from '../app/api';
import { RunReportNotice, type RunReportState } from '../components/RunReportNotice';
import { inferenceMode } from '../lib/inferenceMode.js';

type RunStatus=RunReportState & {run_id:string;status:string;tick:number;running:boolean;remaining_ticks?:number|null;speed_delay_s?:number;provider_readiness?:any};
export function CityRunControls({runId,stale,participantActive=false,hasQueuedAction=false,hosted=false,canControl=true}:{runId:string;stale:boolean;participantActive?:boolean;hasQueuedAction?:boolean;hosted?:boolean;canControl?:boolean}){
  const client=useQueryClient(),[busy,setBusy]=useState(''),[error,setError]=useState('');
  const pending=useRef(new Set<string>());
  const query=useQuery({queryKey:['city-run-status',runId],queryFn:({signal})=>workspaceApi<RunStatus>('/api/run/status',{signal}),refetchInterval:1000});
  const status=query.data;
  const participant=useQuery({queryKey:['city-participant',runId],queryFn:({signal})=>workspaceApi<{active:boolean;queued_action?:unknown}>('/api/participant',{signal}),enabled:!hosted,refetchInterval:3000,retry:false});
  participantActive=hosted?false:(participantActive||Boolean(participant.data?.active));
  hasQueuedAction=hosted?false:(hasQueuedAction||Boolean(participant.data?.queued_action));
  const participantBlocked=!hosted&&(participant.isPending||participant.isError);
  const unavailable=!status||status.run_id!==runId||stale||query.isError||participantBlocked||!canControl;
  const mode=inferenceMode(status?.provider_readiness);
  const compactModeLabel=mode.label.replace(/\s*·\s*no LLM calls/i,'');
  const running=Boolean(status?.running||status?.status==='running'||busy==='step'||busy==='start');
  const terminal=Boolean(status&&!['created','paused','running','active'].includes(status.status));
  const speedDelay=status?.speed_delay_s;
  const speedValue=speedDelay===0?'0':speedDelay===0.25?'0.25':'1';
  async function control(action:'start'|'pause'|'step'|'stop'){
    if(unavailable||pending.current.has(action))return;
    pending.current.add(action);
    setBusy(action);setError('');
    try{await workspaceApi(`/api/run/${action}`,{method:'POST',body:'{}'});await Promise.all([
      client.invalidateQueries({queryKey:['world-os']}),client.invalidateQueries({queryKey:['city-run-status',runId]}),
      ...(hosted?[]:[client.invalidateQueries({queryKey:['city-participant',runId]})]),
    ]);}catch(e){setError(e instanceof Error?e.message:'Run command rejected');}finally{pending.current.delete(action);setBusy([...pending.current].at(-1)||'');}
  }
  async function changeSpeed(delay_s:number){
    if(unavailable||terminal||pending.current.has('speed'))return;
    pending.current.add('speed');
    setBusy('speed');setError('');
    try{await workspaceApi('/api/run/speed',{method:'POST',body:JSON.stringify({delay_s})});
      await client.invalidateQueries({queryKey:['city-run-status',runId]});
    }catch(e){setError(e instanceof Error?e.message:'Speed update rejected');}finally{pending.current.delete('speed');setBusy([...pending.current].at(-1)||'');}
  }
  return <div className="city3d-run-controls" role="group" aria-label="Simulation clock">
    <strong className="city3d-run-controls__status">Day {status?.tick??'—'} · {status?.status??'loading'}</strong>
    <button type="button" aria-label="Advance one tick" title="Advance one tick" disabled={unavailable||terminal||running||!!busy||status?.remaining_ticks===0||(participantActive&&!hasQueuedAction)} onClick={()=>control('step')}>Step</button>
    <button type="button" className="is-run" disabled={unavailable||terminal||running||!!busy||status?.remaining_ticks===0||participantActive} onClick={()=>control('start')}>Run</button>
    <button type="button" disabled={unavailable||!running||busy==='pause'||busy==='stop'} onClick={()=>control('pause')}>Pause</button>
    <button type="button" className="is-stop" aria-label={busy==='stop'?'Stopping…':'Stop + report'} disabled={unavailable||terminal||busy==='stop'} onClick={()=>control('stop')} title="Finish this run and generate its report">{busy==='stop'?'Stopping…':'Stop'}</button>
    {canControl&&!terminal&&<select className="city3d-run-speed" aria-label="Simulation speed" title="Simulation speed" value={speedValue} disabled={unavailable||terminal||!!busy} onChange={e=>changeSpeed(Number(e.target.value))}>
      <option value="1">1×</option>
      <option value="0.25">2×</option>
      <option value="0">4×</option>
    </select>}
    {status&&<span className="city3d-run-mode" title={`Native agents: ${mode.title}`}>{compactModeLabel}</span>}
    {hosted&&!canControl&&<span className="city3d-run-note">Read-only</span>}
    {status&&status.run_id!==runId&&<span className="city3d-run-alert" role="alert">This address names a different run. Controls are disabled.</span>}
    {query.isError&&<span className="city3d-run-alert" role="alert">Run status unavailable.</span>}
    {participantActive&&<span className="city3d-run-note" role="status">{hasQueuedAction?'Citizen action queued. Advance one tick to resolve it.':'Queue a citizen action (including Do nothing) before advancing.'} Release the citizen to use continuous Run.</span>}
    {error&&<p className="city3d-run-alert" role="alert">{error}</p>}
    <RunReportNotice status={status} />
  </div>;
}
