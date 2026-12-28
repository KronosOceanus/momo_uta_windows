/**
 * Owns the waveform data, per-song positions, edit mark, and canvas viewport.
 * Create one instance for the page and call init once at boot to bind its controls.
 *
 * @param {object} ports
 * @param {object} [ports.settings] Canvas height (height), initial zoom (initialSpan),
 *   and zoom bounds (minSpan, maxSpan). Spans are in seconds.
 * @param {object} ports.dom Page controls via getElementById and querySelectorAll,
 *   offscreen canvas via createCanvas(), and page resize subscription via onResize(fn).
 * @param {object} ports.view songUid() returns the viewed UID or nullish, and songDuration()
 *   and offset() read its timing. activeRowTime() supplies the raw active lyric timestamp.
 *   navItems() yields playable {i, t} entries whose times include the offset.
 *   whose times include the offset. selectRow(i) selects in the active view.
 * @param {object} ports.playback isSelfPlaying() tests whether the viewed song is the
 *   current audio source, even when paused. currentSongTime(), duration(), and
 *   seekPlayback(seconds) use the source timeline.
 * @param {object} ports.offset canEdit() gates inline offset editing. set(seconds)
 *   updates the viewed offset synchronously, syncModes() refreshes the mode UI,
 *   highlightAt(seconds) updates the active row, and save(uid, seconds) persists it.
 * @param {object} ports.requests begin() and isCurrent(token) track waveform requests.
 *   The document flow invalidates the same request scope when it changes songs.
 * @param {function} ports.fetchWave Fetches {duration, step, peaks, source} or {error}
 *   for a viewed UID. The caller chooses the active waveform source.
 * @param {object} ports.ui fmt(seconds), themeColor(name, fallback), inlineEdit(el,
 *   value, options), paintTicks(), and done(message) provide view utilities.
 */
export function createWaveform({settings = {}, dom, view, playback, offset, requests, fetchWave, createWaveJob, getWaveJob, ui}) {
  const wave = {mark:null, positions:Object.create(null), data:null, loading:null};
  const height = settings.height || 120;
  const spanMin = settings.minSpan || 2;
  const spanMax = settings.maxSpan || 10;
  const waveTimeoutMs = Math.max(1000, (Number(settings.timeout_s) || 60) * 1000 + 10000);
  const pollMs = Math.max(50, Number(settings.poll_ms) || 1000);
  const cv = dom.getElementById('wave');
  const cx = cv.getContext('2d');
  if(cv.style) cv.style.height=height+'px';

  function clampStart(start, span){
    const dur=wave.data?.duration || 0;
    return Math.max(0, Math.min(Math.max(0, dur-span), start));
  }
  function spanText(v){ return (Math.round(v*10)/10).toString().replace(/\.0$/,'')+'s'; }

  function waveStep(delta){
    const uid=view.songUid();
    if(uid==null) return;
    const self=playback.isSelfPlaying();
    const base=self ? playback.currentSongTime() : (wave.positions[uid] ?? 0);
    const dur=self ? playback.duration() : (wave.data?.duration || view.songDuration() || 0);
    const t=Math.max(0, dur ? Math.min(dur, base+delta) : base+delta);
    wave.positions[uid]=t; wave.mark=t;
    if(self) playback.seekPlayback(t);
    else { ui.paintTicks(); drawFrame(); }
  }
  function waveTime(){
    if(playback.isSelfPlaying()) return playback.currentSongTime();
    const m=wave.positions[view.songUid()];
    if(m!=null) return m;
    const rowTime=view.activeRowTime();
    if(rowTime!=null) return rowTime + view.offset();
    return wave.mark ?? 0;
  }
  function viewStart(){
    const viewport=wave.viewport||(wave.viewport={span:5});
    const dur=wave.data?.duration || 0;
    const span=Math.min(viewport.span, dur||viewport.span);
    if(!wave.follow) return {start:clampStart(wave.pan, span), span};
    const start=Math.max(0, Math.min(dur-span, waveTime()-span/2));
    return {start, span};
  }
  function nearestWaveRow(time){
    let index = -1;
    let distance = Infinity;
    for (const item of view.navItems()) {
      const delta = Math.abs(item.t - time);
      if (delta < distance) { index = item.i; distance = delta; }
    }
    return index;
  }
  function setWaveMarker(time){
    const uid=view.songUid();
    if(uid==null) return;
    const dur=wave.data?.duration || view.songDuration() || 0;
    const t=Math.max(0, dur ? Math.min(dur, +time||0) : +time||0);
    wave.positions[uid]=t; wave.mark=t;
    const i=nearestWaveRow(t);
    if(i>=0) view.selectRow(i);
    draw();
  }

  function updateWaveHint(){
    const h=dom.getElementById('wavehint');
    if(!h) return;
    const src=wave.data?.source==='vocals' ? '人声波形' : '原曲波形';
    h.textContent=wave.data ? `${src} ${ui.fmt(wave.data.duration)} · 窗口 ${spanText(wave.viewport.span)}` : '';
  }
  function syncWaveLabels(){
    const z=dom.getElementById('zoomval'); if(z) z.textContent=spanText(wave.viewport.span);
    const b=dom.getElementById('jumpback'), f=dom.getElementById('jumpfwd');
    if(b) b.textContent='◀ '+spanText(wave.viewport.span);
    if(f) f.textContent=spanText(wave.viewport.span)+' ▶';
    updateWaveHint();
  }
  function syncFollow(){
    const b=dom.getElementById('wavefollow');
    if(!b) return;
    b.textContent='跟随：'+(wave.follow?'开':'关');
    b.classList.toggle('on', wave.follow);
  }
  function setWaveSpan(v){
    wave.viewport.span=Math.max(spanMin, Math.min(spanMax, +v||wave.viewport.span));
    if(!wave.follow) wave.pan=clampStart(wave.pan, wave.viewport.span);
    syncWaveLabels();
    draw();
  }
  wave.canvasWidth = 0; wave.canvasHeight = 0; wave.width = 0;
  function measureCanvas(){ wave.width=cv.getBoundingClientRect().width; }
  function fitCanvas(){
    // 用缓存宽度：避免每帧 getBoundingClientRect 触发同步布局（换行时最容易卡一下）
    if(!wave.width) measureCanvas();
    const dpr=1;                                            // 波形是细线，1x 足够，合成压力最小
    const w=Math.max(1,Math.round(wave.width*dpr)), h=Math.max(1,Math.round(height*dpr));
    if(w!==wave.canvasWidth || h!==wave.canvasHeight){
      cv.width=w; cv.height=h; wave.canvasWidth=w; wave.canvasHeight=h;
      cx.setTransform(dpr,0,0,dpr,0,0);
    }
    return wave.width;
  }
  let WAVE_STATIC=null, WAVE_STATIC_W=0, WAVE_STATIC_H=0, WAVE_COLORS=null;
  let WAVE_DIVIDERS=[];
  let WAVE_RANGE=null;   // 静态波形覆盖的时间范围（比视口左右各多一屏）
  function waveColors(){
    if(WAVE_COLORS) return WAVE_COLORS;
    WAVE_COLORS={
      fill: ui.themeColor('--wave-fill','#4a7f6b'),
      play: ui.themeColor('--accent-soft','#7fbfa6'),
      divider: ui.themeColor('--c','#c8843f'),
    };
    return WAVE_COLORS;
  }
  function drawWaveStatic(v){
    const h=height;
    const w=fitCanvas();
    if(!WAVE_STATIC){
      WAVE_STATIC=dom.createCanvas();
      const scx=WAVE_STATIC?.getContext?.('2d');
      if(!scx){ WAVE_STATIC=null; return false; }
      WAVE_STATIC._cx=scx;
    }
    if(!wave.data || !wave.data.peaks){
      WAVE_STATIC=null; WAVE_RANGE=null;
      return false;
    }
    const duration=wave.data.duration || v.start+v.span;
    const rangeStart=Math.max(0, v.start-v.span);
    const rangeEnd=Math.min(duration+0.001, v.start+v.span*2);
    const rangeSpan=Math.max(0.001, rangeEnd-rangeStart);
    const sw=Math.max(1, Math.round(w*rangeSpan/v.span));
    if(WAVE_STATIC.width!==sw || WAVE_STATIC.height!==cv.height){
      WAVE_STATIC.width=sw; WAVE_STATIC.height=cv.height;
      WAVE_STATIC_W=sw; WAVE_STATIC_H=cv.height;
    }
    const scx=WAVE_STATIC._cx;
    scx.clearRect(0,0,sw,h);
    const {step, peaks}=wave.data;
    const perPx=rangeSpan/sw, mid=h/2;
    const i0=Math.max(0,Math.floor(rangeStart/step)), i1=Math.min(peaks.length, Math.ceil(rangeEnd/step));
    const colors=waveColors();
    WAVE_DIVIDERS=Array.from(view.navItems?.() || [], item=>Number(item?.t))
      .filter(Number.isFinite);
    scx.fillStyle=colors.fill; scx.beginPath();
    let started=false;
    for(let i=i0;i<i1;i++){
      const x=(i*step-rangeStart)/perPx;
      const [mn,mx]=peaks[i];
      const top=mid-mx*mid*0.95;
      if(!started){ scx.moveTo(x,top); started=true; }
      else scx.lineTo(x,top);
    }
    for(let i=i1-1;i>=i0;i--){
      const x=(i*step-rangeStart)/perPx;
      const [mn]=peaks[i];
      scx.lineTo(x,mid-mn*mid*0.95);
    }
    if(started){ scx.closePath(); scx.fill(); }
    WAVE_RANGE={start:rangeStart, end:rangeEnd, span:rangeSpan, viewSpan:v.span};
    return true;
  }
  function drawFrame(){
    const h=height;
    const w=fitCanvas();
    const v=viewStart();
    const duration=wave.data?.duration || v.start+v.span;
    const covered=WAVE_RANGE && WAVE_STATIC && WAVE_STATIC_W===WAVE_STATIC.width
      && WAVE_STATIC_H===cv.height
      && v.start>=WAVE_RANGE.start
      && Math.min(v.start+v.span, duration+0.001)<=WAVE_RANGE.end;
    if(!covered || WAVE_RANGE.viewSpan!==v.span){
      if(!drawWaveStatic(v)){ cx.clearRect(0,0,w,h); return; }
    }
    const r=WAVE_RANGE;
    if(!r) return;
    cx.clearRect(0,0,w,h);
    const sx=(v.start-r.start)/r.span*WAVE_STATIC_W;
    const sw=v.span/r.span*WAVE_STATIC_W;
    cx.drawImage(WAVE_STATIC, sx,0,sw,WAVE_STATIC_H, 0,0,w,h);
    let hasDividers=false;
    cx.beginPath();
    cx.strokeStyle=waveColors().divider;
    for(const t of WAVE_DIVIDERS){
      if(t<v.start || t>=v.start+v.span) continue;
      const x=Math.round((t-v.start)/v.span*w)+0.5;
      cx.moveTo(x,0); cx.lineTo(x,h); hasDividers=true;
    }
    if(hasDividers) cx.stroke();
    const perPx=v.span/w;
    const x=Math.round((waveTime()-v.start)/perPx);
    cx.strokeStyle=waveColors().play; cx.beginPath(); cx.moveTo(x+0.5,0); cx.lineTo(x+0.5,h); cx.stroke();
  }
  function draw(){
    if(!drawWaveStatic(viewStart())) return;
    drawFrame();
  }

  async function applyOffsetValues(seconds){
    return applyOffset(dom.getElementById('offval'), seconds);
  }
  async function applyOffset(el, seconds){
    offset.set(Math.round(seconds*100)/100);
    if(el) el.textContent=view.offset().toFixed(2)+'s';
    offset.syncModes();
    draw();
    ui.paintTicks();
    if(playback.isSelfPlaying()) offset.highlightAt(playback.currentSongTime());
    const uid=view.songUid();
    if(uid==null) return null;
    const r=await offset.save(uid, view.offset());
    if(r && r.ok===false) ui.done(r.error||'歌曲已不可用');
    return r;
  }

  function bindControls(){
    dom.getElementById('wavefollow').onclick=()=>{
      if(wave.follow){
        wave.pan = viewStart().start;    // 先冻结当前窗口，再关
        wave.follow = false;
      }else{
        wave.follow = true;
      }
      syncFollow();
    };
    cv.addEventListener('contextmenu', e=>e.preventDefault());
    // 双指滑动（触控板）/ 滚轮：左右平移窗口（竖向滑动也当横向用）
    cv.addEventListener('wheel', e=>{
      if(!wave.data) return;
      e.preventDefault();
      const d=e.deltaX || e.deltaY;
      if(!d) return;
      const v=viewStart();                   // 先记住当前看到的窗口
      if(wave.follow){                         // 手动拖 → 自动关跟随，冻结原地
        wave.pan=v.start;
        wave.follow=false;
        syncFollow();
      }
      const w=cv.getBoundingClientRect().width || 1;
      wave.pan=clampStart(v.start + d*v.span/w, v.span);
      draw();
    }, {passive:false});
    cv.addEventListener('click', e=>{
      if(!wave.data || e.button===2) return;
      const r=cv.getBoundingClientRect();
      const ratio=Math.max(0, Math.min(1,(e.clientX-r.left)/r.width));
      const v=viewStart();                             // 点击时以当前屏幕窗口为准
      const t=Math.round((v.start + ratio*v.span)*100)/100;
      setWaveMarker(t);
      if(playback.isSelfPlaying()) playback.seekPlayback(t);
      draw();
    });
    dom.onResize(()=>{ measureCanvas(); draw(); });

    dom.getElementById('zoomout').onclick=()=>setWaveSpan(wave.viewport.span-1);
    dom.getElementById('zoomin').onclick=()=>setWaveSpan(wave.viewport.span+1);
    dom.getElementById('zoomval').onclick=()=>{
      ui.inlineEdit(dom.getElementById('zoomval'), wave.viewport.span,
        {min:spanMin, max:spanMax, fmt:v=>String(v), apply:setWaveSpan});
    };
    dom.querySelectorAll('#wavebar [data-seek]').forEach(b=>b.onclick=()=>{
      waveStep(parseFloat(b.dataset.seek));
    });
    dom.getElementById('jumpback').onclick=()=>{ waveStep(-wave.viewport.span); };
    dom.getElementById('jumpfwd').onclick=()=>{ waveStep(wave.viewport.span); };
    dom.querySelectorAll('.off button').forEach(b=>b.onclick=async()=>{
      if(view.songUid()==null) return;
      await applyOffset(dom.getElementById('offval'), view.offset()+parseFloat(b.dataset.off));
    });
    dom.getElementById('offval').onclick=()=>{
      if(!offset.canEdit()) return;
      const el=dom.getElementById('offval');
      ui.inlineEdit(el, view.offset(), {min:-10, max:10, fmt:v=>v.toFixed(2), apply:v=>applyOffset(el, v)});
    };
  }

  async function waitWaveJob(id, {uid, source, seq, deadline}){
    for(;;){
      if(!requests.isCurrent(seq) || String(view.songUid())!==String(uid) || getWaveSource(uid)!==source) return null;
      if(Date.now()>=deadline) throw Object.assign(new Error('timeout'), {code:'timeout'});
      const state=await getWaveJob(id);
      const remaining=deadline-Date.now();
      if(remaining<=0) throw Object.assign(new Error('timeout'), {code:'timeout'});
      if(state.state==='done' || state.state==='failed' || state.state==='canceled') return state;
      await new Promise(resolve=>setTimeout(resolve, Math.min(pollMs, remaining)));
      // Source and view identity may change while a shared job continues in the backend.
      if(!requests.isCurrent(seq) || String(view.songUid())!==String(uid) || getWaveSource(uid)!==source) return null;
    }
  }
  function getWaveSource(uid){ return String(view.waveSource?.(uid) || 'mix'); }
  function syncSource(){
    const uid=view.songUid();
    if(uid==null) return;
    const source=getWaveSource(uid);
    if(wave.data && String(wave.data.uid)===String(uid)
        && String(wave.data.source ?? 'mix')===source) return;
    if(wave.loading && wave.loading.uid===String(uid) && wave.loading.source===source) return;
    return load(true);
  }
  async function load(force){
    const uid=view.songUid();
    if(uid==null) return;
    const source=getWaveSource(uid);
    if(!force && wave.data && String(wave.data.uid)===String(uid)
        && String(wave.data.source ?? 'mix')===source) return;
    if(wave.loading && wave.loading.uid===String(uid) && wave.loading.source===source) return;
    const seq=requests.begin();
    const loading={uid:String(uid),source,seq};
    wave.loading=loading;
    const current=()=>requests.isCurrent(seq) && view.songUid()!=null &&
      String(view.songUid())===String(uid) && getWaveSource(uid)===source;
    wave.data=null;
    WAVE_RANGE=null;
    const hint=dom.getElementById('wavehint');
    if(hint) hint.textContent='正在加载波形…';
    const deadline=Date.now()+waveTimeoutMs;
    let jobId=null;
    try{
      let d=await fetchWave(uid, source);
      if(!current()) return;
      if(d.pending){
        if(!createWaveJob || !getWaveJob){
          if(hint) hint.textContent='波形正在生成，请稍后重试';
          return;
        }
        const job=await createWaveJob(uid, source);
        jobId=job.id;
        const state=await waitWaveJob(jobId, {uid, source, seq, deadline});
        if(!current() || !state) return; // Do not cancel a shared waveform job on stale view/source.
        if(state.state==='failed' || state.state==='canceled'){
          if(hint) hint.textContent=state.error_code==='timeout' ? '波形生成超时' : '波形生成失败';
          return;
        }
        const result=state.result || {};
        const actualSource=String(result.source || source);
        d=await fetchWave(uid, actualSource, result.key);
      }
      if(!current()) return;
      if(d.error){
        if(hint) hint.textContent=d.error_code==='audio_changed' ? '音频已变化，请重新加载波形' : '无法生成波形：'+d.error;
        return;
      }
      if(d.pending){ if(hint) hint.textContent='波形仍在生成'; return; }
      wave.data={...d, uid:String(uid), source:d.source || source};
      updateWaveHint();
      draw();
    }catch(e){
      if(!current()) return;
      if(hint) hint.textContent=e.code==='timeout' || e.message==='timeout' ? '波形生成超时' : '波形加载失败';
    }finally{
      if(wave.loading===loading) wave.loading=null;
    }
  }

  return Object.freeze({
    clear(){
      requests.begin();
      wave.data=null;
      wave.loading=null;
      WAVE_RANGE=null;
      const hint=dom.getElementById('wavehint');
      if(hint) hint.textContent='';
    },
    hasData: () => !!wave.data,
    mark: () => wave.mark,
    clearMark(){ wave.mark = null; },
    setPosition(uid, time){ wave.positions[uid] = time; },
    init(){
      wave.viewport = {span:settings.initialSpan || 5};
      wave.follow = true;
      wave.pan = 0;
      bindControls();
    },
    invalidateTheme(){ WAVE_COLORS = null; WAVE_STATIC = null; },
    load, syncSource, applyOffset: applyOffsetValues, measureCanvas, syncWaveLabels, syncFollow, draw, drawFrame,
  });
}
