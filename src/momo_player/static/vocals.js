/* 人声任务状态 / 任务列表 / 取消 */
const MODEL_STATUS_MAX_FAILURES = 3;
const VOCALS_DEFAULT_WAIT_TIMEOUT_MS = (600 + 600 + 5) * 1000;
const VOCALS_MAX_WAIT_TIMEOUT_MS = 0x7fffffff;
function normalizeWaitTimeout(value){
  const timeout = Number(value);
  if(!Number.isFinite(timeout) || timeout <= 0) return VOCALS_DEFAULT_WAIT_TIMEOUT_MS;
  return Math.min(timeout, VOCALS_MAX_WAIT_TIMEOUT_MS);
}

export function createVocals({autoStart, modelPrefetch, waitTimeoutMs, viewedSong, librarySongTitle, api, waitJob, refreshSong, done, reportClientError}) {
const vocalsWaitTimeoutMs = normalizeWaitTimeout(waitTimeoutMs);
const state = {
  status: null,
  uid: null,
  songStatuses: new Map(),
  jobs: new Map(),
  pinned: false,
  closeTimer: null,
  model: {state:'unknown', reason:null, modelState:'idle'},
  modelTimer: null,
  modelPollFailures: 0,
  modelProbePaused: false,
  modelProbeSeq: 0,
  signature: null,
  runners: new Map(),
  accompanimentListeners: new Map(),
  refreshSeqs: new Map(),
  statusEpochs: new Map(),
  playbackHooks: null,
};
let mounted = false;
let jobsRevision = 0;

function hasAudio(uid){
  return state.songStatuses.get(String(uid))?.cache === 'ready';
}
function playingUid(){ return state.playbackHooks?.playingUid?.(); }
function shouldDisplayUid(uid){ return isViewedSong(uid); }
function cacheFor(status){
  if(status?.cache_state==='invalid') return 'invalid';
  if(status?.state==='done') return status.has_vocals?'ready':'pure';
  return 'none';
}
const JOB_STATES=new Set(['queued','running','canceling','done','failed','canceled']);
function bumpRefreshSeq(uid){
  const next=(state.refreshSeqs.get(uid)||0)+1;
  state.refreshSeqs.set(uid,next);
  return next;
}
function bumpStatusEpoch(uid){
  const next=(state.statusEpochs.get(uid)||0)+1;
  state.statusEpochs.set(uid,next);
  return next;
}
function statusEpoch(uid){ return state.statusEpochs.get(String(uid))||0; }
function statusToken(uid){
  uid=String(uid);
  return {epoch:statusEpoch(uid),refreshSeq:state.refreshSeqs.get(uid)||0};
}
function setSongStatus(uid,status,{paint=true,known,job,refresh=false,epoch=true}={}){
  uid=String(uid);
  status=status||{state:'none'};
  if(!refresh) bumpRefreshSeq(uid);
  if(epoch) bumpStatusEpoch(uid);
  const prev=state.songStatuses.get(uid);
  const terminal=JOB_STATES.has(status.state);
  const record={status, cache:cacheFor(status),
    known:known===undefined ? (prev?.known ?? (status.state==='done'||!!status.cache_state)) : !!known,
    job:job===undefined ? (terminal?status.state:(prev?.job||'none')) : job};
  state.songStatuses.set(uid,record);
  if(shouldDisplayUid(uid)){
    state.status=status;
    state.uid=uid;
    if(paint) paintVStatus();
  }
  emitAccompanimentStateChanged(uid);
  return record;
}
function emitAccompanimentStateChanged(uid){
  state.playbackHooks?.stateChanged?.(uid == null ? null : String(uid));
}
function showSong(song, token){
  const uid=String(song.uid);
  const prev=state.songStatuses.get(uid);
  const epoch=token && typeof token==='object' ? token.epoch : token;
  const loadRefresh=token && typeof token==='object' ? token.refreshSeq : undefined;
  if(token!==undefined && epoch!==statusEpoch(uid) && prev){
    // The document payload predates a newer job/refresh result. Keep the
    // authoritative record and only resync the visible song.
    if(shouldDisplayUid(uid)){
      state.status=prev.status;
      state.uid=uid;
      paintVStatus();
    }
    return;
  }
  if(prev?.known && prev.status?.state==='done' && prev.status.has_vocals!==undefined
      && (song.vocals?.state!=='done' || song.vocals?.has_vocals!==prev.status.has_vocals)){
    if(shouldDisplayUid(uid)){ state.status=prev.status; state.uid=uid; paintVStatus(); }
    return;
  }
  const status=song.vocals||{state:'none'};
  const job=['done','failed','canceled'].includes(status.state)?status.state:'none';
  // If a refresh started after this document load, let its newer response
  // commit later; otherwise bump refreshSeq to invalidate an older refresh.
  const refreshInFlight=loadRefresh!==undefined
    && loadRefresh!==(state.refreshSeqs.get(uid)||0);
  setSongStatus(uid,status,{paint:false,known:true,job,epoch:false,refresh:refreshInFlight});
  state.status = status;
  state.uid = uid;
  paintVStatus();
}
function accompanimentState(uid){
  uid=String(uid);
  let record=state.songStatuses.get(uid)||null;
  if(!record && String(viewedSong()?.uid||'')===uid){
    const status=viewedSong()?.vocals||null;
    if(status) record=setSongStatus(uid,status,{paint:false,known:true});
  }
  const job=vJobs().find(j=>String(j.uid)===uid);
  const capability=state.model||{state:'unknown',reason:null,modelState:'idle'};
  return {cache:record?.cache||'none', known:!!record?.known, job:job?.state||record?.job||'none', capability:{...capability}};
}
async function refreshAccompanimentState(uid, {force=false}={}){
  uid=String(uid);
  if(!force && state.songStatuses.get(uid)?.known) return accompanimentState(uid);
  const seq=bumpRefreshSeq(uid);
  if(typeof refreshSong==='function'){
    try{
      const song=await refreshSong(uid);
      if(state.refreshSeqs.get(uid)!==seq) return accompanimentState(uid);
      if(song && String(song.uid)===uid){
        setSongStatus(uid,song.vocals||{state:'none'},{known:true,refresh:true});
      }
    }catch(error){
      if(state.refreshSeqs.get(uid)!==seq) return accompanimentState(uid);
      reportClientError?.('vocals_cache_probe',error.message||String(error),'',{uid});
      throw error;
    }
  }
  return accompanimentState(uid);
}
function notifyAccompaniment(uid, outcome, terminal=true){
  const key=String(uid), listeners=state.accompanimentListeners.get(key);
  if(!listeners?.length) return;
  if(terminal) state.accompanimentListeners.delete(key);
  Promise.resolve().then(()=>listeners.forEach(fn=>{
    try{ fn(outcome); }catch(error){ console.error('[vocals subscriber]',error); }
  }));
}
function setPlaybackHooks(hooks){
  state.playbackHooks=hooks||null;
  const uid=state.playbackHooks?.playingUid?.() ?? state.uid ?? '';
  emitAccompanimentStateChanged(uid || null);
}
function isViewedSong(uid){
  const song=viewedSong();
  return !!song && String(song.uid)===String(uid);
}
function vActive(j){ return !!j && (j.state==='queued' || j.state==='running' || j.state==='canceling'); }
function vJobs(){ return [...state.jobs.values()].filter(vActive); }
function vCurrentJob(){
  const song=viewedSong();
  if(!song) return null;
  return vJobs().find(j=>String(j.uid)===String(song.uid)) || null;
}
function vJobTitle(j){
  const song=viewedSong();
  if(song && String(song.uid)===String(j.uid)) return song.title || j.uid;
  return librarySongTitle(j.uid) || j.uid;
}
function vStage(j){
  return (j && (j.stage || j.state)) || '';
}
function vStateText(s){
  return s==='running'?'执行中':s==='queued'?'排队':s==='canceling'?'正在取消…':'';
}
function renderVTasks(){
  const box=document.getElementById('vtasks'), list=document.getElementById('vtasklist'),
        all=document.getElementById('vcancelall');
  if(!box || !list || !all) return;
  const jobs=vJobs().slice().sort((a,b)=>{
    const rank=x=>x.state==='running'?0:x.state==='canceling'?1:2;
    return rank(a)-rank(b) || (a.id>b.id?1:-1);
  });
  if(!jobs.length){ closeVTasks(true); return; }
  const cur=vCurrentJob();
  // 只更新内容；显示/隐藏由 open/close 决定，避免轮询把列表强行打开。
  const sig=jobs.map(j=>`${j.id}:${j.state}:${vStage(j)}:${j.uid}:${vJobTitle(j)}`).join('|')+
            '|cur:'+(cur?cur.id:'');
  if(sig===state.signature) return;
  state.signature=sig;
  list.innerHTML='';
  jobs.forEach(j=>{
    const row=document.createElement('div'); row.className='vrow';
    const nm=document.createElement('span'); nm.className='vnm';
    nm.textContent=(cur && cur.id===j.id ? '当前 · ' : '') + vJobTitle(j);
    const stage=vStage(j);
    const st=document.createElement('span'); st.className='vst '+(stage==='running'?'run':stage==='queued'?'que':'');
    st.textContent=vStateText(stage);
    const b=document.createElement('button'); b.dataset.vcancel=j.id;
    b.textContent=stage==='canceling'?'取消中':'取消'; b.disabled=stage==='canceling';
    row.append(nm,st,b); list.appendChild(row);
  });
  const showAll=jobs.length>1 || !cur;
  all.hidden=!showAll;
  const pending=jobs.some(j=>j.state==='queued' || j.state==='running');
  all.disabled=!pending;
  all.textContent=pending?`取消全部人声 (${jobs.length})`:'正在取消…';
}
function paintVCancel(){
  const bg=document.getElementById('vbackground');
  if(!bg) return;
  const cur=vCurrentJob(), jobs=vJobs();
  const others=jobs.filter(j=>!cur || j.id!==cur.id);
  if(others.length){
    bg.hidden=false;
    bg.textContent=`后台人声 ${others.length}`;
  }else bg.hidden=true;
  renderVTasks();
}
function openVTasks(pin){
  if(!vJobs().length) return;
  clearTimeout(state.closeTimer);
  if(pin) state.pinned=true;
  renderVTasks();
  const box=document.getElementById('vtasks'); if(box) box.hidden=false;
}
function closeVTasks(force){
  if(!force && state.pinned) return;
  state.pinned=false;
  clearTimeout(state.closeTimer);
  const box=document.getElementById('vtasks'); if(box) box.hidden=true;
}
function scheduleCloseVTasks(){
  if(state.pinned) return;
  clearTimeout(state.closeTimer);
  state.closeTimer=setTimeout(()=>{ if(!state.pinned) closeVTasks(true); },180);
}

function paintModelStatus(){
  const el=document.getElementById('modelchip');
  if(!el) return;
  const st=state.model;
  if(!st || !['checking','downloading','failed'].includes(st.modelState)){
    el.hidden=true;
    return;
  }
  el.hidden=false;
  el.textContent=st.modelState==='failed' ? '人声模型准备失败' : '人声模型准备中…';
  el.title=st.modelState==='failed'
    ? (st.error || '模型下载失败，可重启应用后重试')
    : '首次人声分离前会在后台准备模型';
}
function normalizeCapability(st){
  if(!st || typeof st.available!=='boolean') return {state:'unknown',reason:null,modelState:'idle'};
  return {state:st.available?'available':'unavailable',
    reason:st.available?null:(st.reason||'no_demucs'),
    modelState:st.modelState||st.state||'idle'};
}
function pollModelStatus(){
  const chip=document.getElementById('modelchip');
  if(!chip || state.modelProbePaused) return;
  clearTimeout(state.modelTimer);
  state.modelTimer=null;
  const probeSeq=++state.modelProbeSeq;
  api('/api/vocals/model').then(st=>{
    if(probeSeq!==state.modelProbeSeq) return;
    state.modelPollFailures=0;
    state.model=normalizeCapability(st);
    paintModelStatus();
    emitAccompanimentStateChanged(state.playbackHooks?.playingUid?.() ?? null);
    if(st && (state.model.modelState==='checking' || state.model.modelState==='downloading')){
      state.modelTimer=setTimeout(pollModelStatus, 1000);
    }
  }).catch(error=>{
    if(probeSeq!==state.modelProbeSeq) return;
    state.modelPollFailures += 1;
    reportClientError?.('vocals_model_probe',error.message||String(error),'',{});
    if(!state.model) state.model={state:'unknown',reason:null,modelState:'idle'};
    emitAccompanimentStateChanged(state.playbackHooks?.playingUid?.() ?? null);
    if(state.modelPollFailures < MODEL_STATUS_MAX_FAILURES){
      state.modelTimer=setTimeout(pollModelStatus, 1500);
    }else{
      state.modelTimer=null;
      state.modelProbePaused=true;
      chip.hidden=true;
    }
  });
}
function retryModelProbe(){
  state.modelPollFailures=0;
  state.modelProbePaused=false;
  pollModelStatus();
}

function paintVStatus(){
  const el=document.getElementById('vchip');
  if(el){
    // Reset state-specific colors before applying the current state; otherwise
    // a previous "done" chip can stay green while a new job is queued/running.
    el.classList.remove('vdone', 'vinst');
    if(!state.status || state.status.state==='none') el.hidden=true;
    else{
      el.hidden=false;
      if(state.status.state==='done'){
        if(typeof state.status.has_vocals!=='boolean'){
          el.textContent='人声结果确认中…';
          el.classList.toggle('vdone',false);
          el.classList.toggle('vinst',false);
        }else{
          el.textContent = state.status.has_vocals ? '有人声' : '纯音乐';
          el.classList.toggle('vdone', true);
          el.classList.toggle('vinst', !state.status.has_vocals);
        }
      }else if(state.status.state==='failed'){
        el.textContent='人声分离失败';
      }else if(state.status.state==='canceled'){
        el.textContent='已取消';
      }else if(state.status.state==='canceling'){
        el.textContent='正在取消…';
      }else if(state.status.state==='queued'){
        el.textContent='人声分离：排队';
      }else{
        el.textContent='人声分离中…';
      }
    }
  }
  paintVCancel();
}
async function startVocals(uid, {explicit=false}={}){
  uid=String(uid);
  if(autoStart===false && !explicit) return;
  const knownStatus=state.songStatuses.get(uid);
  if(knownStatus?.cache==='ready' || knownStatus?.cache==='pure') return;
  if(state.runners.has(uid)) return state.runners.get(uid);
  const existing=vJobs().find(j=>String(j.uid)===uid);
  const run=async()=>{
    setSongStatus(uid,{state:existing?.state||'running'},{known:state.songStatuses.get(uid)?.known||false,
      job:existing?.state||'running'});
    let rec=existing||null, result=null, terminalError=null;
    try{
      let job=existing;
      if(!job) job=await api('/api/jobs',{kind:'vocals', uid});
      rec=rec||{id:job.id, uid, state:job.state||'queued',
                stage:job.stage||job.state||'queued', userCanceled:false};
      state.jobs.set(rec.id, rec);
      jobsRevision++;
      notifyAccompaniment(uid,{uid,jobId:job.id,state:'started'},false);
      setSongStatus(uid,{state:vStage(rec)});
      result=await waitJob(job.id, j=>{
        rec.state=j.state;
        rec.stage=j.stage || j.state;
        jobsRevision++;
        const status=(j.state==='done')?(j.result||{state:'done'})
          :(j.state==='canceled')?{state:'canceled',error:j.error||'已取消'}
          :(j.state==='failed')?{state:'failed',error:j.error||'人声分离失败'}
          :{state:vStage(j)};
        setSongStatus(uid,status);
        paintVCancel();
      }, {timeoutMs:vocalsWaitTimeoutMs});
      jobsRevision++;
      if(result.state==='done'){
        const committed=result.result||{state:'done'};
        setSongStatus(uid,committed,{known:true,job:'done'});
        // Reread the committed cache metadata, without coupling job completion
        // to whichever song is currently visible.
        if(refreshSong){
          try{
            const song=await refreshSong(uid);
            if(song && String(song.uid)===uid) setSongStatus(uid,song.vocals||committed,{known:true,job:'done'});
          }catch(_){ /* Keep the successful job result if the status reread fails. */ }
        }
        // Per-UID state publication above notifies the source owner; in LRC it
        // reloads the waveform only when its effective source actually changed.
      }else{
        setSongStatus(uid,{state:result.state==='canceled'?'canceled':'failed',
          error:result.error||(result.state==='canceled'?'已取消':'人声分离失败')},{known:false,job:result.state});
      }
      notifyAccompaniment(uid,{uid,jobId:job.id,state:result.state,
        result:result.result||null,error:result.error||null,
        userCanceled:!!rec.userCanceled,retryable:result.state==='canceled'&&!rec.userCanceled});
      return result;
    }catch(err){
      terminalError=err;
      if(rec && state.jobs.delete(rec.id)) jobsRevision++;
      setSongStatus(uid,{state:'failed',error:err.message},{known:false,job:'failed'});
      notifyAccompaniment(uid,{uid,jobId:rec?.id||null,state:'failed',error:err.message,
        userCanceled:!!rec?.userCanceled,retryable:false});
      throw terminalError;
    }finally{
      if(rec) state.jobs.delete(rec.id);
      state.runners.delete(uid);
      paintVCancel();
    }
  };
  const promise=Promise.resolve().then(run);
  state.runners.set(uid,promise);
  return promise;
}
function requestAccompaniment(uid, onTerminal){
  uid=String(uid);
  if(typeof onTerminal==='function'){
    const list=state.accompanimentListeners.get(uid)||[];
    list.push(onTerminal);
    state.accompanimentListeners.set(uid,list);
  }
  const job=vJobs().find(j=>String(j.uid)===uid);
  const cached=state.songStatuses.get(uid);
  if(cached?.cache==='ready' || cached?.cache==='pure'){
    notifyAccompaniment(uid,{uid,jobId:null,state:'done',result:cached.status,
      userCanceled:false,retryable:false});
    return {state:'done',jobId:null,result:cached.status};
  }
  if(job) setSongStatus(uid,{state:vStage(job)});
  startVocals(uid,{explicit:true}).catch(()=>{});
  return {state:job?.state||'queued',jobId:job?.id||null};
}
async function cancelVJob(rec){
  if(!vActive(rec) || rec.state==='canceling') return;
  const previousUserCanceled=!!rec.userCanceled;
  rec.userCanceled=true;
  const old=rec.state, oldStage=rec.stage;
  rec.state='canceling'; rec.stage='canceling';
  jobsRevision++;
  if(shouldDisplayUid(rec.uid)) setSongStatus(rec.uid,{state:'canceling'});
  paintVStatus();
  try{
    const r=await api('/api/jobs/'+encodeURIComponent(rec.id)+'/cancel', {});
    if(!r || !r.ok) throw new Error((r&&r.error)||'取消失败');
    rec.state=(r.job&&r.job.state)||'canceling';
    rec.stage=(r.job&&(r.job.stage||r.job.state))||'canceling';
  }catch(err){
    rec.state=old; rec.stage=oldStage;
    rec.userCanceled=previousUserCanceled;
    if(shouldDisplayUid(rec.uid)) setSongStatus(rec.uid,{state:vStage(rec), error:err.message});
    done('取消失败：'+err.message);
  }
  jobsRevision++;
  paintVStatus();
}
async function cancelAllVocals(){
  const jobs=vJobs(); if(!jobs.length) return;
  const previousUserCanceled=new Map(jobs.map(j=>[j.id,!!j.userCanceled]));
  for(const j of jobs) j.userCanceled=true;
  try{
    const r=await api('/api/jobs/cancel_all',{kind:'vocals'});
    if(!r || !r.ok) throw new Error((r&&r.error)||'取消失败');
    for(const j of jobs){ j.userCanceled=true; j.state='canceling'; j.stage='canceling'; }
    jobsRevision++;
    const viewed=viewedSong();
    const viewedJob=viewed && jobs.find(j=>String(j.uid)===String(viewed.uid));
    if(viewedJob) setSongStatus(viewed.uid,{state:'canceling'},
      {known:state.songStatuses.get(String(viewed.uid))?.known||false,job:'canceling'});
    paintVStatus();
  }catch(err){
    for(const j of jobs) j.userCanceled=previousUserCanceled.get(j.id);
    done('取消失败：'+err.message);
  }
}
function bindVList(){
  const chip=document.getElementById('vchip'), bg=document.getElementById('vbackground'),
        box=document.getElementById('vtasks'), wrap=document.getElementById('vtaskwrap'),
        list=document.getElementById('vtasklist');
  if(!chip || !bg || !box || !wrap || !list) return;
  wrap.addEventListener('mouseenter',hoverVTasks);
  wrap.addEventListener('mouseleave',scheduleCloseVTasks);
  [chip,bg].forEach(el=>{
    el.addEventListener('mouseenter',()=>{ if(vJobs().length) openVTasks(false); });
    el.addEventListener('mouseleave',scheduleCloseVTasks);
    el.addEventListener('click',e=>{ e.stopPropagation();
      if(!vJobs().length) return;
      if(state.pinned) closeVTasks(true);
      else openVTasks(true);
    });
  });
  box.addEventListener('mouseenter',()=>clearTimeout(state.closeTimer));
  box.addEventListener('mouseleave',scheduleCloseVTasks);
  box.addEventListener('click',e=>e.stopPropagation());
  list.addEventListener('click',e=>{
    const b=e.target.closest('button[data-vcancel]'); if(!b) return;
    const rec=state.jobs.get(b.dataset.vcancel); if(rec) cancelVJob(rec);
  });
  document.addEventListener('click',e=>{ if(!e.target.closest('#vtaskwrap')) closeVTasks(true); });
  document.addEventListener('keydown',e=>{ if(e.key==='Escape') closeVTasks(true); });
}

async function hoverVTasks(){
  try{
    if(!vJobs().length && statusIsActive()) await refreshActiveVJobs();
    if(vJobs().length) openVTasks(false);
  }catch(_){ }
}
function statusIsActive(){ return !!state.status && ['queued','running','canceling'].includes(state.status.state); }
async function refreshActiveVJobs(){
  const revision=++jobsRevision;
  try{
    const r=await api('/api/jobs/active');
    // A job may have started, advanced or finished since this request began.
    if(!r || !r.ok || revision!==jobsRevision) return;
    const ids=new Set();
    for(const j of (r.jobs||[])){
      ids.add(j.id);
      const rec=state.jobs.get(j.id);
      if(rec){
        rec.state=j.state;
        rec.stage=j.stage || j.state;
      }else{
        state.jobs.set(j.id, {id:j.id, uid:String(j.key||''), state:j.state,
                             stage:j.stage || j.state});
      }
    }
    for(const id of state.jobs.keys()) if(!ids.has(id)) state.jobs.delete(id);
    const song=viewedSong();
    if(song){
      const cur=[...state.jobs.values()].find(j=>String(j.uid)===String(song.uid) && vActive(j));
      if(cur) setSongStatus(song.uid,{state:vStage(cur)},{known:state.songStatuses.get(String(song.uid))?.known||false,
        job:vStage(cur)});
    }
    paintVStatus();
  }catch(e){}
}

// The task list lives for the lifetime of the page.
function mount(){
  if(mounted) return;
  mounted=true;
  const all=document.getElementById('vcancelall');
  if(all) all.onclick=cancelAllVocals;
  bindVList();
  refreshActiveVJobs();
  if(document.getElementById('modelchip')) pollModelStatus();
}

  return {
  mount,
  vocals: {hasAudio, showSong, statusToken},
  accompanimentState, refreshAccompanimentState, requestAccompaniment, setPlaybackHooks,
  retryModelProbe,
  startVocals, paintVStatus, paintVCancel, renderVTasks,
  openVTasks, closeVTasks, refreshActiveVJobs,
};
}
