/* 人声任务状态 / 任务列表 / 取消 */
const MODEL_STATUS_MAX_FAILURES = 3;
export function createVocals({autoStart, modelPrefetch, waitTimeoutMs, viewedSong, librarySongTitle, viewMode, api, waitJob, loadWave, refreshSong, done}) {
const state = {
  status: null,
  uid: null,
  jobs: new Map(),
  pinned: false,
  closeTimer: null,
  model: null,
  modelTimer: null,
  modelPollFailures: 0,
  signature: null,
};
let mounted = false;
let jobsRevision = 0;
let refreshTimer = null;
let refreshPromise = null;

function hasAudio(uid){
  return state.uid === String(uid) && state.status?.state === 'done' && !!state.status.has_vocals;
}
function showSong(song){
  const uid=String(song.uid), incoming=song.vocals || {state:'none'};
  if(state.uid===uid){
    const current=state.status;
    const active=vJobs().some(j=>String(j.uid)===uid);
    if(active || current && ['queued','running','canceling'].includes(current.state)){
      paintVStatus();
      return;
    }
    // A delayed song payload must not roll back a completed, authoritative result.
    if(current?.state==='done' && typeof current.has_vocals==='boolean' &&
       (incoming.state!=='done' || incoming.has_vocals!==current.has_vocals)){
      paintVStatus();
      return;
    }
  }
  state.status = incoming;
  state.uid = uid;
  paintVStatus();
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
  if(!st || !['checking','downloading','failed'].includes(st.state)){
    el.hidden=true;
    return;
  }
  el.hidden=false;
  el.textContent=st.state==='failed' ? '人声模型准备失败' : '人声模型准备中…';
  el.title=st.state==='failed'
    ? (st.error || '模型下载失败，可重启应用后重试')
    : '首次人声分离前会在后台准备模型';
}
function pollModelStatus(){
  const chip=document.getElementById('modelchip');
  if(!chip || !modelPrefetch) return;
  clearTimeout(state.modelTimer);
  state.modelTimer=null;
  api('/api/vocals/model').then(st=>{
    state.modelPollFailures=0;
    state.model=st;
    paintModelStatus();
    if(st && (st.state==='checking' || st.state==='downloading')){
      state.modelTimer=setTimeout(pollModelStatus, 1000);
    }
  }).catch(()=>{
    state.modelPollFailures += 1;
    state.model={state:'idle'};
    paintModelStatus();
    if(state.modelPollFailures < MODEL_STATUS_MAX_FAILURES){
      state.modelTimer=setTimeout(pollModelStatus, 1500);
    }else{
      state.modelTimer=null;
      chip.hidden=true;
    }
  });
}

function paintVStatus(){
  const el=document.getElementById('vchip');
  if(el){
    el.classList.remove('vdone', 'vinst');
    if(!state.status || state.status.state==='none') el.hidden=true;
    else{
      el.hidden=false;
      el.hidden=false;
      if(state.status.state==='done'){
        if(typeof state.status.has_vocals!=='boolean'){
          el.textContent='人声结果确认中…';
          el.classList.toggle('vdone', false);
          el.classList.toggle('vinst', false);
        }else{
          el.textContent = state.status.has_vocals ? '有人声' : '纯音乐';
          el.classList.toggle('vdone', true);
          el.classList.toggle('vinst', !state.status.has_vocals);
        }
      }else if(state.status.state==='failed'){
        el.textContent='人声分离失败';
        el.classList.toggle('vdone', false);
        el.classList.toggle('vinst', false);
      }else if(state.status.state==='canceled'){
        el.textContent='已取消';
        el.classList.toggle('vdone', false);
        el.classList.toggle('vinst', false);
      }else if(state.status.state==='canceling'){
        el.textContent='正在取消…';
        el.classList.toggle('vdone', false);
        el.classList.toggle('vinst', false);
      }else if(state.status.state==='queued'){
        el.textContent='人声分离：排队';
        el.classList.toggle('vdone', false);
        el.classList.toggle('vinst', false);
      }else{
        el.textContent='人声分离中…';
        el.classList.toggle('vdone', false);
        el.classList.toggle('vinst', false);
      }
    }
  }
  paintVCancel();
}
async function startVocals(uid){
  if(autoStart===false) return;
  const st=state.status;
  if(state.uid===String(uid) && st && (st.state==='queued' || st.state==='running' || st.state==='done')) return;
  state.uid=String(uid);
  state.status={state:'running'};
  paintVStatus();
  let job=null;
  try{
    job=await api('/api/jobs',{kind:'vocals', uid});
    const rec={id:job.id, uid:String(uid), state:job.state||'queued',
               stage:job.stage||job.state||'queued'};
    state.jobs.set(rec.id, rec);
    jobsRevision++;
    if(isViewedSong(uid)){ state.status={state:vStage(rec)}; paintVStatus(); }
    const result=await waitJob(job.id, (j)=>{
      rec.state=j.state;
      rec.stage=j.stage || j.state;
      jobsRevision++;
      if(isViewedSong(uid)){
        state.status = (j.state==='done') ? (j.result || {state:'done'})
          : (j.state==='canceled') ? {state:'canceled', error:j.error||'已取消'}
          : (j.state==='failed') ? {state:'failed', error:j.error||'人声分离失败'}
          : {state:vStage(j)};
        paintVStatus();
      }
      paintVCancel();
    }, {timeoutMs: waitTimeoutMs});
    state.jobs.delete(job.id);
    jobsRevision++;
    if(!isViewedSong(uid)){ paintVCancel(); return; }
    if(result.state==='done'){
      state.status=result.result || {state:'done'};
      paintVStatus();
      if(refreshSong){
         try{
           const song=await refreshSong(uid);
           if(isViewedSong(uid) && song && String(song.uid)===String(uid)) showSong(song);
         }catch(_){ /* Keep the successful job result if the status reread fails. */ }
       }
       if(isViewedSong(uid) && viewMode()==='lrc') loadWave(true);
    }else{
      state.status={state:result.state==='canceled'?'canceled':'failed',
                error:result.error || (result.state==='canceled'?'已取消':'人声分离失败')};
      paintVStatus();
    }
  }catch(err){
    if(job && state.jobs.delete(job.id)) jobsRevision++;
    if(!isViewedSong(uid)){ paintVCancel(); return; }
    state.status={state:'failed', error:err.message};
    paintVStatus();
  }
}
async function cancelVJob(rec){
  if(!vActive(rec) || rec.state==='canceling') return;
  const old=rec.state, oldStage=rec.stage;
  rec.state='canceling'; rec.stage='canceling';
  jobsRevision++;
  if(vCurrentJob()===rec) state.status={state:'canceling'};
  paintVStatus();
  try{
    const r=await api('/api/jobs/'+encodeURIComponent(rec.id)+'/cancel', {});
    if(!r || !r.ok) throw new Error((r&&r.error)||'取消失败');
    rec.state=(r.job&&r.job.state)||'canceling';
    rec.stage=(r.job&&(r.job.stage||r.job.state))||'canceling';
  }catch(err){
    rec.state=old; rec.stage=oldStage;
    if(vCurrentJob()===rec) state.status={state:vStage(rec), error:err.message};
    done('取消失败：'+err.message);
  }
  jobsRevision++;
  paintVStatus();
}
async function cancelAllVocals(){
  const jobs=vJobs(); if(!jobs.length) return;
  try{
    const r=await api('/api/jobs/cancel_all',{kind:'vocals'});
    if(!r || !r.ok) throw new Error((r&&r.error)||'取消失败');
    for(const j of jobs){ j.state='canceling'; j.stage='canceling'; }
    jobsRevision++;
    if(vCurrentJob()) state.status={state:'canceling'};
    paintVStatus();
  }catch(err){
    done('取消失败：'+err.message);
  }
}
function statusIsActive(){
  return !!state.status && ['queued','running','canceling'].includes(state.status.state);
}
async function hoverVTasks(){
  try{
    if(!vJobs().length && statusIsActive()) await refreshActiveVJobs();
    if(vJobs().length) openVTasks(false);
  }catch(e){}
}
function bindVList(){
  const chip=document.getElementById('vchip'), bg=document.getElementById('vbackground'),
        box=document.getElementById('vtasks'), wrap=document.getElementById('vtaskwrap'),
        list=document.getElementById('vtasklist');
  if(!chip || !bg || !box || !wrap || !list) return;
  wrap.addEventListener('mouseenter',hoverVTasks);
  wrap.addEventListener('mouseleave',scheduleCloseVTasks);
  [chip,bg].forEach(el=>el.addEventListener('click',e=>{ e.stopPropagation();
    if(!vJobs().length && statusIsActive()) { hoverVTasks(); return; }
    if(!vJobs().length) return;
    if(state.pinned) closeVTasks(true);
    else openVTasks(true);
  }));
  box.addEventListener('mouseenter',()=>clearTimeout(state.closeTimer));
  box.addEventListener('click',e=>e.stopPropagation());
  list.addEventListener('click',e=>{
    const b=e.target.closest('button[data-vcancel]'); if(!b) return;
    const rec=state.jobs.get(b.dataset.vcancel); if(rec) cancelVJob(rec);
  });
  document.addEventListener('click',e=>{ if(!e.target.closest('#vtaskwrap')) closeVTasks(true); });
  document.addEventListener('keydown',e=>{ if(e.key==='Escape') closeVTasks(true); });
}

async function refreshActiveVJobs(){
  if(refreshPromise) return refreshPromise;
  const revision=++jobsRevision;
  refreshPromise=(async()=>{
    try{
      const r=await api('/api/jobs/active');
      // A job may have started, advanced or finished since this request began.
      if(!r || !r.ok || revision!==jobsRevision) return false;
      const ids=new Set();
      for(const j of (r.jobs||[])){
        ids.add(j.id);
        const rec=state.jobs.get(j.id);
        if(rec){
          rec.uid=String(j.key||rec.uid||'');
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
        const cur=vCurrentJob();
        if(cur && (state.uid!==String(song.uid) || !statusIsActive())){
          state.status={state:vStage(cur)};
          state.uid=String(song.uid);
        }
      }
      paintVStatus();
      return true;
    }catch(e){ return false; }
  })();
  try{ return await refreshPromise; }
  finally{ refreshPromise=null; }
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
  if(typeof setInterval==='function') refreshTimer=setInterval(refreshActiveVJobs, 2000);
}

return {
  mount,
  vocals: {hasAudio, showSong},
  startVocals, paintVStatus, paintVCancel, renderVTasks,
  openVTasks, closeVTasks, refreshActiveVJobs,
};
}
