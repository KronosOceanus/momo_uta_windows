/* Swift 原生音频 helper 的前端 facade。只通过 Python /api/native_audio 通信。 */
export function createNativeAudio({
  authHeaders = headers => headers,
  fetch: fetchRequest = (path, opts) => fetch(path, opts),
  now = () => (typeof performance !== 'undefined' && performance.now)
    ? performance.now() : Date.now(),
  setTimeout: scheduleTimeout = (fn, ms) => setTimeout(fn, ms),
  clearTimeout: cancelTimeout = id => { if(typeof clearTimeout === 'function') clearTimeout(id); },
  setInterval: scheduleInterval = (fn, ms) => setInterval(fn, ms),
  clearInterval: cancelInterval = id => clearInterval(id),
  createAbortController = () => typeof AbortController === 'function' ? new AbortController() : null,
} = {}) {
const isSeq = n => Number.isSafeInteger(n) && n > 0;
const isEpoch = epoch => typeof epoch === 'string' && epoch.length > 0;
const eventKinds = new Set(['state','current','engine','ended','error']);
const EVENT_POLL_TIMEOUT_MS = 2000;
const EVENT_RETRY_BASE_MS = 250;
const EVENT_RETRY_MAX_MS = 4000;
const EVENT_WARN_AFTER_FAILURES = 3;
const CLOCK_CORRECTION_SECONDS = 0.25;
const MAX_CLOCK_RATE_ADJUSTMENT = 0.25;

class NativeAudioEngine {
  constructor(){
    this.isNative=true;
    this._url=''; this._duration=0; this._current=0; this._ready=0;
    this._rate=1; this._pitch=0;
    this._loopStart=0; this._loopEnd=0;
    this._playing=false; this._ended=false; this._volume=1; this._muted=false;
    this._handlers={};
    this._clockAt=0; this._clockOffset=0; this._chain=Promise.resolve();
    this._srcSeq=0; this._playSeq=0; this._loading=null;
    this._failed=false; this._recovering=false; this._recoverTries=0;
    this._stale=false; this._resyncing=false;
    this._engineRunning=true;
    this._abort=null;
    this._eventLoad=null; this._eventObserver=null;
    this._acceptedSeq=0; this._lastSeekAck=0;
    this._eventSyncWarning=''; this._eventSyncError='';
    this.lastError='';
  }
  addEventListener(type, fn){ (this._handlers[type] ||= []).push(fn); }
  removeEventListener(type, fn){ this._handlers[type]=(this._handlers[type]||[]).filter(f=>f!==fn); }
  _emit(type){
    (this._handlers[type]||[]).forEach(f=>{ try{ f(); }catch(e){} });
    const h=this['on'+type]; if(typeof h==='function'){ try{ h(); }catch(e){} }
  }
  _queue(fn){
    const p=this._chain.then(fn, fn);
    this._chain=p.catch(()=>{});
    return p;
  }
  _request(action,extra,ctrl){
    const opts={method:'POST',headers:authHeaders({'Content-Type':'application/json'}),
      body:JSON.stringify({action,...extra})};
    if(ctrl) opts.signal=ctrl.signal;
    return fetchRequest('/api/native_audio',opts);
  }
  async _call(action, extra, accept){
    const timeoutMs=5000;
    if(action==='load'){ this._stopEventObserver(); this._eventLoad=null; }
    let timer=0, timedOut=false, ctrl=null;
    try{
      ctrl=createAbortController();
      if(ctrl) this._abort=ctrl;
      const timeout=new Promise((_,reject)=>{
        timer=scheduleTimeout(()=>{
          timedOut=true;
          try{ ctrl?.abort(); }catch(e){}
          const e=new Error('原生音频请求超时');
          e.code='native_timeout';
          reject(e);
        }, timeoutMs);
      });
      const r=await Promise.race([this._request(action,extra,ctrl), timeout]);
      let d={};
      try{ d=await r.json(); }catch(e){}
      if(!r.ok || d.ok===false){
        const e=new Error(d.error || ('原生音频 HTTP '+r.status));
        e.code=d.kind || 'native_http';
        throw e;
      }
      if(!accept || accept(d)){
        this._observeReply(action,d);
        this._apply(d,action);
      }
      return d;
    }catch(e){
      if(e && e.name==='AbortError'){
        const err=new Error(timedOut ? '原生音频请求超时' : '原生音频请求已取消');
        err.code=timedOut ? 'native_timeout' : 'native_aborted';
        throw err;
      }
      throw e;
    }finally{
      if(timer) cancelTimeout(timer);
      if(this._abort===ctrl) this._abort=null;
    }
  }
  _now(){ return now(); }
  _stopEventObserver(){
    const observer=this._eventObserver;
    if(this._eventSyncWarning){
      this._eventSyncWarning=''; this._eventSyncError='';
      this._emit('syncrecovered');
    }
    if(!observer) return;
    this._eventObserver=null;
    cancelInterval(observer.timer);
    if(observer.timeout) cancelTimeout(observer.timeout);
    observer.requestId=(observer.requestId||0)+1;
    observer.busy=false;
    try{ observer.abort?.abort(); }catch(e){}
  }
  _observeReply(action,d){
    const ipc=d?.ipc;
    if(action==='load'){
      this._stopEventObserver(); this._eventLoad=null;
      this._acceptedSeq=0; this._lastSeekAck=0;
    }
    if(d?.ok!==true || ipc?.v!==1 || !isEpoch(ipc.epoch) || !isSeq(ipc.seq))
      throw new Error('原生音频 helper 返回不兼容协议');
    const load=this._eventLoad;
    if(action!=='load'){
      if(!load) return;
      if(ipc.epoch!==load.epoch || ipc.load_id!==load.id || ipc.seq<=load.replySeq){
        this._stopEventObserver();
        const error=new Error('原生音频 helper 状态世代已变化');
        error.code='helper_bad_response';
        throw error;
      }
      load.replySeq=ipc.seq;
      const observer=this._eventObserver;
      if(observer && !observer.snapshotPending)
        observer.cursor=Math.max(observer.cursor,ipc.seq);
      return;
    }
    if(!isSeq(ipc.load_id)) throw new Error('原生音频 load 回执缺少媒体世代');
    this._eventLoad={epoch:ipc.epoch,id:ipc.load_id,replySeq:ipc.seq};
    this._eventSyncWarning=''; this._eventSyncError='';
    const observer={epoch:ipc.epoch,loadId:ipc.load_id,cursor:ipc.seq,lastEvent:null,abort:null,
      failures:0,retryAt:0,resyncAttempted:false};
    observer.timer=scheduleInterval(()=>this._pollEvents(observer),250);
    this._eventObserver=observer;
  }
  async _pollEvents(o){
    if(this._eventObserver!==o || o.busy) return;
    if(o.snapshotPending){
      if(this._now()>=o.snapshotRetryAt) await this._syncResetSnapshot(o);
      return;
    }
    if(this._now()<o.retryAt) return;
    o.busy=true; const after=o.cursor;
    const requestId=o.requestId=(o.requestId||0)+1;
    let timeout=0;
    const abort=createAbortController();
    o.abort=abort;
    try{
      const request=this._request('events',{epoch:o.epoch,after},abort).then(async r=>{
        if(!r.ok) throw Object.assign(new Error('原生音频事件通道 HTTP '+r.status), {code:'event_http'});
        return r.json();
      });
      const timedOut=new Promise((_,reject)=>{
        timeout=scheduleTimeout(()=>{
          try{abort?.abort();}catch(e){}
          if(this._eventObserver===o && o.requestId===requestId){
            o.busy=false; o.abort=null; o.timeout=0;
          }
          reject(Object.assign(new Error('原生音频事件查询超时'), {code:'event_timeout'}));
        },EVENT_POLL_TIMEOUT_MS);
        o.timeout=timeout;
      });
      const d=await Promise.race([request,timedOut]);
      if(this._eventObserver!==o || o.requestId!==requestId) return;
      if(d?.ok!==true || typeof d.reset!=='boolean' || !Array.isArray(d.events)
        || !Number.isSafeInteger(d.cursor) || d.cursor<0)
        throw Object.assign(new Error('原生音频事件响应无效'), {code:'event_bad_response'});
      if(d.epoch!==o.epoch){
        if(d.reset){
          this._eventPollSucceeded(o);
          this._stopEventObserver();
          await this._recover({code:'helper_dead',message:'原生音频 helper 已重启或退出'});
          return;
        }
        throw Object.assign(new Error('原生音频事件世代不匹配'), {code:'event_bad_response'});
      }
      if(d.cursor<after)
        throw Object.assign(new Error('原生音频事件游标倒退'), {code:'event_bad_response'});
      if(d.reset){
        o.lastEvent=null;
        o.snapshotPending=true; o.snapshotAfter=d.cursor; o.snapshotFailures=0; o.snapshotRetryAt=0;
        if(!this._stale) this.freeze();
        this._stale=true;
        cancelTimeout(timeout); timeout=0; o.timeout=0;
        await this._syncResetSnapshot(o);
        return;
      }
      this._eventPollSucceeded(o);
      let lastSeq=after;
      for(const frame of d.events){
        if(frame?.v!==1 || frame.type!=='event' || !eventKinds.has(frame.event)
          || !isSeq(frame.seq) || frame.seq<=lastSeq || frame.seq>d.cursor
          || (frame.load_id!==null && !isSeq(frame.load_id))
          || ('cause_id' in frame && !isSeq(frame.cause_id))) continue;
        lastSeq=frame.seq;
        if(frame.load_id===o.loadId){
          o.lastEvent=frame;
          this._reduceState(frame,frame.seq,'event',frame.event);
        }
      }
      o.cursor=Math.max(o.cursor,d.cursor);
    }catch(e){
      if(this._eventObserver===o && o.requestId===requestId) this._eventPollFailed(o,e);
    }finally{
      if(timeout) cancelTimeout(timeout);
      if(this._eventObserver===o && o.requestId===requestId){
        o.busy=false; o.abort=null; o.timeout=0;
      }
    }
  }
  async _syncResetSnapshot(o){
    if(this._eventObserver!==o || !o.snapshotPending || o.snapshotBusy) return;
    o.snapshotBusy=true;
    let failure;
    try{
      await this._queue(()=>this._eventObserver===o ? this._call('status',{},snapshot=>{
        if(this._eventObserver!==o) return false;
        if(isEpoch(snapshot.ipc?.epoch) && snapshot.ipc.epoch!==o.epoch)
          throw Object.assign(new Error('原生音频 helper 状态世代已变化'), {code:'helper_dead'});
        if(snapshot.ipc?.load_id!==o.loadId || snapshot.ipc?.seq<=this._eventLoad.replySeq ||
          !Number.isFinite(snapshot.current) || typeof snapshot.ended!=='boolean' ||
          !['playing','paused','ended'].includes(snapshot.state) ||
          !isSeq(snapshot.ipc?.seq) || snapshot.ipc.seq<=o.snapshotAfter)
          throw new Error('reset 状态快照无效');
        return true;
      }) : null);
      if(this._eventObserver!==o) return;
      o.cursor=this._eventLoad.replySeq;
      o.snapshotPending=false;
      this._stale=false;
      this._eventPollSucceeded(o);
      this._emit('timeupdate');
      return;
    }catch(e){
      if(this._eventObserver!==o) return;
      if(this._recoverable(e)){
        this._stopEventObserver();
        await this._recover(e);
        return;
      }
      failure=e;
    }finally{
      o.snapshotBusy=false;
    }
    this._stale=true;
    o.snapshotFailures++;
    const delay=Math.min(EVENT_RETRY_MAX_MS,
      EVENT_RETRY_BASE_MS * (2 ** Math.min(o.snapshotFailures-1,5)));
    o.snapshotRetryAt=this._now()+delay;
    if(o.snapshotFailures===EVENT_WARN_AFTER_FAILURES){
      this._eventSyncError=failure?.message || 'reset 状态快照失败';
      if(!this._eventSyncWarning){
        this._eventSyncWarning='播放状态暂时无法同步';
        this._emit('syncwarning');
      }
    }
  }
  _eventPollFailed(o,e){
    o.failures++;
    const delay=Math.min(EVENT_RETRY_MAX_MS,
      EVENT_RETRY_BASE_MS * (2 ** Math.min(o.failures-1,5)));
    o.retryAt=this._now()+delay;
    if(o.failures===EVENT_WARN_AFTER_FAILURES){
      this._eventSyncWarning='播放状态暂时无法同步';
      this._eventSyncError=e?.message || String(e || 'event_poll_failed');
      this._emit('syncwarning');
      if(!o.resyncAttempted){
        o.resyncAttempted=true;
        this.resync().catch(()=>{});
      }
    }
  }
  _eventPollSucceeded(o){
    o.failures=0; o.retryAt=0; o.resyncAttempted=false;
    if(this._eventSyncWarning){
      this._eventSyncWarning=''; this._eventSyncError='';
      this._emit('syncrecovered');
    }
  }
  _apply(d, action='status'){
    if(!d) return;
    const ipc=d.ipc, load=this._eventLoad;
    if(ipc?.v!==1 || !isEpoch(ipc.epoch) || !isSeq(ipc.seq)
      || load?.epoch!==ipc.epoch || load.id!==ipc.load_id) return;
    const accepted=this._reduceState(d,ipc.seq,'reply',action);
    if(action==='seek' && !accepted && this._lastSeekAck!==ipc.seq){
      this._lastSeekAck=ipc.seq; this._emit('seeked');
    }
  }
  _reduceState(frame,seq,type,action=''){
    if(!isSeq(seq) || seq<=this._acceptedSeq) return false;
    const displayed=this.currentTime;
    const previous={playing:this._playing,ended:this._ended,current:this._current,
      duration:this._duration,engine:this._engineRunning};
    if(Number.isFinite(frame.duration)) this._duration=frame.duration;
    if(Number.isFinite(frame.rate) && frame.rate>0){
      if(this._rate!==frame.rate && !Number.isFinite(frame.current)){
        this._current=displayed;
        this._clockAt=this._now();
        this._clockOffset=0;
      }
      this._rate=frame.rate;
    }
    if(Number.isFinite(frame.pitch)) this._pitch=frame.pitch;
    if(typeof frame.loop==='boolean') this._loop=frame.loop;
    if(Number.isFinite(frame.loop_start)) this._loopStart=frame.loop_start;
    if(Number.isFinite(frame.loop_end)) this._loopEnd=frame.loop_end;
    if(Number.isFinite(frame.current)){
      const current=frame.current;
      const periodic=type==='event' && frame.event==='current' && this._playing && !this._stale;
      const loopWrapped=this._loop && this._loopEnd>this._loopStart
        && current<this._current && displayed>=this._loopEnd-0.05 && current<=this._loopStart+0.5;
      // Carry the displayed position across a periodic update and ease out its error.
      this._clockOffset=periodic && !loopWrapped ? displayed-current : 0;
      this._current=current; this._clockAt=this._now();
    }
    if(frame.state==='playing'||frame.state==='paused'||frame.state==='ended') this._playing=frame.state==='playing';
    if(frame.event==='ended') this._playing=false;
    if(typeof frame.engine==='boolean') this._engineRunning=frame.engine;
    if(typeof frame.ended==='boolean') this._ended=frame.ended;
    if(this._ended) this._current=this._duration;
    this._acceptedSeq=seq;
    const engineLost=previous.engine!==false && this._engineRunning===false;
    const naturalEnd=!previous.ended && this._ended;
    if(engineLost){
      this._playing=false; this._ended=false; this._stale=true;
      this.lastError='音频输出已变化，请重新播放';
      this._emit('pause'); this._emit('error');
    }else if(previous.playing!==this._playing && !naturalEnd){
      if(this._playing){ this._emit('play'); this._emit('playing'); }
      else this._emit('pause');
    }
    if(naturalEnd){ this._emit('ended'); this._emit('pause'); }
    if(previous.current!==this._current || previous.duration!==this._duration) this._emit('timeupdate');
    if(type==='reply' && action==='seek' && this._lastSeekAck!==seq){
      this._lastSeekAck=seq; this._emit('seeked');
    }
    if(type==='event' && frame.event==='error'
      && !(frame.code==='native_engine_stopped' && previous.engine===false)){
      this.lastError=frame.error || '原生音频操作失败'; this._emit('error');
    }
    return true;
  }
  get src(){ return this._url; }
  set src(u){
    u=String(u||'');
    if(u===this._url) return;
    if(this._abort){ try{ this._abort.abort(); }catch(e){} this._abort=null; }
    this._stopEventObserver(); this._eventLoad=null;
    this._srcSeq++; this._playSeq++;
    this._url=u; this._duration=0; this._current=0; this._clockOffset=0; this._ready=0;
    this._playing=false; this._ended=false; this._loading=null;
    this._rate=1; this._pitch=0; this._loop=false;
    this._loopStart=0; this._loopEnd=0;
    this._failed=false; this._recovering=false; this._recoverTries=0; this.lastError='';
    this._eventSyncWarning=''; this._eventSyncError='';
    this._stale=false; this._resyncing=false; this._abort=null;
  }
  get duration(){ return this._duration; }
  get readyState(){ return this._ready; }
  get failed(){ return this._failed; }
  get syncWarning(){ return this._eventSyncWarning; }
  get paused(){ return !this._playing; }
  get ended(){ return this._ended; }
  get currentTime(){
    if(this._stale) return this._current;
    if(this._playing && !this._ended){
      const elapsed=Math.max(0,(this._now()-this._clockAt)/1000);
      // 定时器被系统暂停后不要用一个巨大的 elapsed 外推
      if(elapsed > 0.8) return this._current;
      const correctionTime=Math.max(CLOCK_CORRECTION_SECONDS,
        Math.abs(this._clockOffset)/(this._rate*MAX_CLOCK_RATE_ADJUSTMENT));
      const offset=this._clockOffset*Math.max(0,1-elapsed/correctionTime);
      return Math.min(this._duration||Infinity,this._current+offset+elapsed*this._rate);
    }
    return this._current;
  }
  set currentTime(t){ this.seek(t); }
  get volume(){ return this._volume; }
  set volume(v){
    this._volume=Math.max(0,Math.min(1,+v||0));
    this._queue(()=>this._call('volume',{value:this._muted?0:this._volume})).catch(()=>{});
  }
  get muted(){ return this._muted; }
  set muted(m){
    this._muted=!!m;
    this._queue(()=>this._call('volume',{value:this._muted?0:this._volume})).catch(()=>{});
  }
  applyVolume(value, muted){
    const seq=this._srcSeq, url=this._url;
    this._volume=Math.max(0,Math.min(1,+value||0));
    this._muted=!!muted;
    return this._queue(()=>{
      if(seq!==this._srcSeq || url!==this._url) return null;
      return this._call('volume',{value:this._muted?0:this._volume},
        ()=>seq===this._srcSeq && url===this._url);
    });
  }
  get playbackRate(){ return this._rate; }
  get key(){ return this._pitch/100; }
  set playbackRate(v){ this.setTransform(+v || 1, this._pitch / 100).catch(()=>{}); }
  get loop(){ return !!this._loop; }
  get loopStart(){ return this._loopStart; }
  get loopEnd(){ return this._loopEnd; }
  setLoop(start, end, from){
    const seq=this._srcSeq, url=this._url;
    const s=Math.max(0,+start||0), e=Math.max(0,+end||0);
    const f=from==null ? s : Math.max(0,+from||0);
    this._loop=true; this._loopStart=s; this._loopEnd=e;
    return this._queue(()=>{
      if(seq!==this._srcSeq || url!==this._url) return null;
      return this._call('loop',{start:s, end:e, from:f},
        ()=>seq===this._srcSeq && url===this._url);
    });
  }
  clearLoop(){
    const seq=this._srcSeq, url=this._url;
    this._loop=false; this._loopStart=0; this._loopEnd=0;
    return this._queue(()=>{
      if(seq!==this._srcSeq || url!==this._url) return null;
      return this._call('clear_loop',{},()=>seq===this._srcSeq && url===this._url);
    });
  }
  setTransform(rate, key){
    const seq=this._srcSeq, url=this._url;
    const nextRate=Math.max(0.5, Math.min(1.25, +rate || 1));
    const nextPitch=Math.max(-1200, Math.min(1200, (+key || 0) * 100));
    return this._queue(()=>{
      if(seq!==this._srcSeq || url!==this._url) return null;
      return this._call('transform',{rate:nextRate, key:nextPitch/100},
        ()=>seq===this._srcSeq && url===this._url);
    });
  }

  freeze(){
    if(this._stale || !this._playing) return;
    this._current=this.currentTime;
    this._clockAt=this._now();
    this._clockOffset=0;
    this._stale=true;
  }
  async resync({recover=true}={}){
    if(this._resyncing || this._eventObserver?.snapshotPending || !this._url) return;
    this._resyncing=true;
    this._stale=true;
    this._clockAt=this._now();
    const seq=this._srcSeq;
    try{
      const d=await this._queue(()=>{
        if(seq!==this._srcSeq) return null;
        return this._call('status',{},()=>seq===this._srcSeq);
      });
      if(!d || seq!==this._srcSeq || this._eventObserver?.snapshotPending) return;
      this._stale=false;
      this._emit('timeupdate');
    }catch(e){
      if(seq!==this._srcSeq || this._eventObserver?.snapshotPending) return;
      if(recover && this._recoverable(e)) await this._recover(e);
      else this._stale=false;
    }finally{
      if(seq===this._srcSeq) this._resyncing=false;
    }
  }
  _recoverable(e){
    return !!e && (e.code==='helper_dead' || e.code==='helper_timeout'
      || e.code==='helper_bad_response' || e.code==='native_timeout');
  }
  _fatal(e){
    if(this._failed) return;
    this._failed=true;
    this.lastError=(e && e.message) || '原生音频不可用';
    this._playing=false;
    this._stopEventObserver();
    this._emit('error');
  }
  async _recover(e){
    if(this._failed || this._recovering || !this._recoverable(e)) return false;
    if(this._recoverTries>=1){ this._fatal(e); return false; }
    const src=this._url, cur=this.currentTime, wasPlaying=this._playing;
    const loopStart=this._loopStart, loopEnd=this._loopEnd;
    const restoreLoop=this._loop && loopEnd>loopStart;
    const seq=this._srcSeq, playSeq=this._playSeq;
    if(!src) return false;
    this._recovering=true; this._recoverTries++;
    this._stopEventObserver();
    this._playing=false; this._ready=0; this._loading=null;
    const current=()=>seq===this._srcSeq && playSeq===this._playSeq;
    try{
      if(!current()) return false;
      await this._queue(()=>this._load(seq, src, false));
      if(!current()) return false;
      await this._queue(()=>{
        if(!current()) return null;
        return this._call('seek',{seconds:cur},current);
      });
      if(!current()) return false;
      if(restoreLoop){
        await this._queue(()=>{
          if(!current()) return null;
          return this._call('loop',{start:loopStart, end:loopEnd, from:cur},current);
        });
      }
      if(!current()) return false;
      if(wasPlaying){
        await this._queue(()=>{
          if(!current()) return null;
          return this._call('play',{},current);
        });
        if(!current()) return false;
      }
      this._stale=false;
      this._emit('recovered');
      return true;
    }catch(err){
      if(current()) this._fatal(err);
      return false;
    }finally{
      if(seq===this._srcSeq) this._recovering=false;
    }
  }
  _load(seq, url, restoreLoop=true){
    const current=()=>seq===this._srcSeq && url===this._url;
    if(!url || !current()) return Promise.resolve(null);
    const from=this.currentTime, rate=this._rate, key=this._pitch/100;
    const start=this._loopStart, end=this._loopEnd;
    const loop=restoreLoop && this._loop && end>start;
    return this._call('load',{src:url},current).then(async d=>{
      if(!current()) return null;
      // A freshly spawned helper starts at unity gain. Restore the user's
      // setting before this load can be played or resumed.
      const gain=this._muted ? 0 : this._volume;
      if(gain!==1) await this._call('volume',{value:gain},current);
      if(current() && (rate!==1 || key!==0)){
        await this._call('transform',{rate, key},current);
      }
      if(loop && current()){
        await this._call('loop',{start, end, from},current);
      }
      if(!current()) return null;
      this._ready=4;
      this._emit('loadedmetadata'); this._emit('durationchange'); this._emit('canplay');
      return d;
    }).catch(e=>{
      if(!current()) return null;
      throw e;
    });
  }
  preload(){
    if(this._ready>=1) return Promise.resolve();
    if(!this._url) return Promise.resolve();
    if(this._loading) return this._loading;
    const seq=this._srcSeq, url=this._url;
    const p=this._queue(()=>this._load(seq,url));
    this._loading=p;
    p.then(()=>{ if(this._loading===p) this._loading=null; },
           (e)=>{ if(this._loading===p) this._loading=null;
                  if(!this._recoverable(e)) this._fatal(e); });
    return p;
  }
  async retry(){
    const url=this._url;
    if(!url) return false;
    const seq=this._srcSeq, position=this._current;
    const loopStart=this._loopStart, loopEnd=this._loopEnd;
    const restoreLoop=this._loop && loopEnd>loopStart;
    this._failed=false; this._recovering=false; this._recoverTries=0;
    this.lastError=''; this._ready=0; this._loading=null; this._playing=false;
    this._stopEventObserver();
    const current=()=>seq===this._srcSeq && url===this._url;
    try{
      await this._queue(()=>current()?this._load(seq,url,false):null);
      if(!current()) return false;
      if(position>0) await this._queue(()=>current()
        ? this._call('seek',{seconds:position},current) : null);
      if(!current()) return false;
      if(restoreLoop) await this._queue(()=>current()
        ? this._call('loop',{start:loopStart,end:loopEnd,from:position},current) : null);
      if(!current()) return false;
      this._stale=false;
      return this._ready>=1;
    }catch(error){
      if(current()) this._fatal(error);
      return false;
    }
  }
  async play(){
    const playSeq=++this._playSeq;
    const seq=this._srcSeq, url=this._url;
    await this.preload();
    const current=()=>playSeq===this._playSeq && seq===this._srcSeq && url===this._url;
    if(!current() || this._ready<1) return;
    await this._queue(()=>{
      if(!current()) return null;
      return this._call('play',{},current);
    });
  }
  pause(){
    const seq=this._srcSeq, url=this._url;
    this._playSeq++;
    const current=()=>seq===this._srcSeq && url===this._url;
    const p=this._queue(()=>current() ? this._call('pause',{},current) : null);
    return p.catch(e=>{ if(current()) this._fatal(e); throw e; });
  }
  seek(t){
    const seq=this._srcSeq, url=this._url;
    const v=Math.max(0, Math.min(this._duration||Infinity, +t||0));
    if(seq!==this._srcSeq || url!==this._url) return Promise.resolve(null);
    const p=this._queue(()=>{
      if(seq!==this._srcSeq || url!==this._url) return null;
      return this._call('seek',{seconds:v},
        ()=>seq===this._srcSeq && url===this._url);
    }).catch(e=>{
      if(seq===this._srcSeq && url===this._url){
        this.lastError=(e && e.message) || 'seek failed'; this._fatal(e);
      }
      throw e;
    });
    return p;
  }
}

return new NativeAudioEngine();
}
