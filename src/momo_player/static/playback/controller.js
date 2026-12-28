/* 播放时间/seek 的唯一入口。UI 只读 snapshot，不再直接拼时间。 */
export function createPlaybackController({
  audio,
  getKey = () => 0,
  reportClientError,
  showError,
  paintTransport,
  shouldDrawWaveFrame = () => false,
  drawWaveFrame,
  setTimeout: scheduleTimeout = (fn, ms) => setTimeout(fn, ms),
  clearTimeout: cancelTimeout = id => { if(typeof clearTimeout === 'function') clearTimeout(id); },
  requestAnimationFrame: requestFrame = typeof requestAnimationFrame === 'function'
    ? fn => requestAnimationFrame(fn) : undefined,
  cancelAnimationFrame: cancelFrame = typeof cancelAnimationFrame === 'function'
    ? id => cancelAnimationFrame(id) : undefined,
}) {
const TICK_MS = 16;

let pendingSeek=null;
let sourceTransition=null;
let sourceGeneration=0;
let effectivePosition={sourceGeneration:0,sourceToken:null,time:0,duration:0,ready:false};
let sourceDuration=Math.max(0,+audio?.duration||0);
const clampTime=(time,duration)=>{
  const value=Math.max(0,+time||0);
  return duration>0?Math.min(value,duration):value;
};
function intentPatch(patch, {user=true}={}){
  if(!sourceTransition) return;
  if(user && patch && Object.hasOwn(patch,'requestedSeek') && patch.seekRevision===undefined)
    sourceTransition.intent.seekRevision++;
  Object.entries(patch||{}).forEach(([key,value])=>{
    if(value!==undefined) sourceTransition.intent[key]=value;
  });
  if(user) sourceTransition.intent.revision++;
}
function setEffectivePosition(time,duration,token){
  if(token!==undefined && (!sourceTransition || sourceTransition.token!==token)) return false;
  const nextDuration=Math.max(0,+duration||0);
  if(nextDuration>0) sourceDuration=nextDuration;
  effectivePosition={sourceGeneration,sourceToken:token??effectivePosition.sourceToken,
    time:clampTime(time,nextDuration),duration:nextDuration,ready:true};
  if(sourceTransition && (token===undefined || sourceTransition.token===token)){
    sourceTransition.effective={...effectivePosition};
  }
  return true;
}
function beginSourceGeneration(generation,{preserveIntent=false}={}){
  sourceGeneration=generation;
  sourceDuration=0;
  effectivePosition={sourceGeneration,sourceToken:null,time:0,duration:0,ready:false};
  pendingSeek=null;
  intentSeq++;
  if(!preserveIntent) desiredPlaying=false;
}
function markSourceMetadata(generation,duration){
  if(generation!==sourceGeneration) return false;
  const nextDuration=Math.max(0,+duration||0);
  if(nextDuration<=0) return false;
  sourceDuration=nextDuration;
  if(effectivePosition.sourceGeneration===generation){
    effectivePosition={...effectivePosition,duration:nextDuration,
      time:clampTime(effectivePosition.time,nextDuration)};
  }
  if(sourceTransition?.effective?.sourceGeneration===generation){
    sourceTransition.effective={...sourceTransition.effective,duration:nextDuration,
      time:clampTime(sourceTransition.effective.time,nextDuration)};
  }
  return true;
}
function isPlayingIntent(){
  if(sourceTransition?.intent?.userPlaying!==null
      && sourceTransition?.intent?.userPlaying!==undefined)
    return !!sourceTransition.intent.userPlaying;
  if(desiredPlaying!==null) return !!desiredPlaying;
  return !!(audio && !audio.paused && !audio.ended);
}
function playbackState(){
  return {playing:isPlayingIntent(),paused:!isPlayingIntent(),transitioning:!!sourceTransition,
    revision:sourceTransition?.intent?.revision||0,sourceToken:sourceTransition?.token??null};
}
function playbackContext(){
  const duration=sourceDuration;
  const requested=sourceTransition?.intent?.seekRevision!==sourceTransition?.appliedSeekRevision
    ? sourceTransition?.intent?.requestedSeek : null;
  const seeking=pendingSeek?.generation===sourceGeneration && pendingSeek.url===audio?.src;
  const actual=sourceTransition
    ? (sourceTransition.effective?.ready
      ? sourceTransition.effective.time
      : (seeking ? pendingSeek.target
        : sourceTransition.snapshot?.songTime ?? audio?.currentTime))
    : (seeking ? pendingSeek.target : (sourceGeneration===0 || duration>0 || effectivePosition.ready
      ? audio?.currentTime : 0));
  return {time:clampTime(requested!==null && requested!==undefined ? requested : actual,duration),
    duration, transitioning:!!sourceTransition,
    revision:sourceTransition?.intent?.revision||0,
    sourceToken:sourceTransition?.token ?? effectivePosition.sourceToken,sourceGeneration};
}
function snapshot(){
  if(sourceTransition){
    return {...sourceTransition.snapshot, playing:isPlayingIntent(),error:audio?.lastError||''};
  }
  const {time:songTime,duration}=playbackContext();
  return {
    songTime,
    duration,
    playing:isPlayingIntent(),
    ended:!!audio?.ended,
    rate:audio ? (+audio.playbackRate || 1) : 1,
    key:+(getKey() || 0),
    loop:!!audio?.loop,
    error:audio?.lastError || '',
  };
}
function beginSourceTransition(snapshot, token){
  const previous=sourceTransition?.intent;
  sourceDuration=0;
  sourceTransition={token,appliedSeekRevision:-1,intent:{
    revision:previous?.revision||0,
    requestedSeek:previous?.requestedSeek ?? null,
    seekRevision:previous?.seekRevision ?? 0,
    userPlaying:previous?.userPlaying ?? desiredPlaying ?? !!snapshot?.playing,
    userVolume:previous?.userVolume ?? null,
    userMuted:previous?.userMuted ?? null,
    rate:previous?.rate ?? null,
    key:previous?.key ?? null,
    loopEnabled:previous?.loopEnabled ?? null,
  },effective:{sourceGeneration,sourceToken:token,time:0,duration:0,ready:false},snapshot:{
    songTime:Math.max(0,+snapshot?.current||0),
    duration:Math.max(0,+snapshot?.duration||0),
    playing:!!snapshot?.playing,
    ended:!!snapshot?.ended,
    rate:+snapshot?.rate||1,
    key:+snapshot?.key||0,
    loop:!!snapshot?.loop,
    error:audio?.lastError||'',
  }};
  effectivePosition={...sourceTransition.effective};
}
function markTransitionSeekApplied(token,revision){
  if(sourceTransition?.token!==token) return;
  sourceTransition.appliedSeekRevision=revision;
}
function endSourceTransition(token,{ok=true}={}){
  if(!sourceTransition || sourceTransition.token!==token) return false;
  const state={...sourceTransition.intent,userSeek:sourceTransition.intent.requestedSeek,
    effective:{...sourceTransition.effective},sourceToken:token};
  desiredPlaying=ok ? isPlayingIntent() : false;
  if(ok) effectivePosition={...sourceTransition.effective,sourceGeneration,sourceToken:token};
  sourceTransition=null;
  if(!ok) beginSourceGeneration(sourceGeneration);
  paintTransport?.();
  if(shouldDrawWaveFrame()) drawWaveFrame?.();
  return state;
}
function sourceTransitionState(token){
  if(!sourceTransition || (token!==undefined && sourceTransition.token!==token)) return null;
  return {...sourceTransition.intent,appliedSeekRevision:sourceTransition.appliedSeekRevision,
    userSeek:sourceTransition.intent.requestedSeek,
    effective:{...sourceTransition.effective},sourceToken:sourceTransition.token};
}
function isSourceTransitioning(){ return !!sourceTransition; }
function currentSongTime(){ return playbackContext().time; }
function currentDuration(){ return playbackContext().duration; }
let seekSeq=0;
let desiredPlaying=null;
let intentSeq=0;
function syncNativePlaybackIntent(reason){
  if(sourceTransition || !['ended','error'].includes(reason)) return false;
  desiredPlaying=false;
  intentSeq++;
  paintTransport?.();
  return true;
}
function waitEvent(name, ms){
  return new Promise(resolve=>{
    let done=false, timer=0;
    const onEvent=()=>finish(true);
    const finish=(ok=false)=>{
      if(done) return;
      done=true;
      if(timer) cancelTimeout(timer);
      audio.removeEventListener(name, onEvent);
      resolve(ok);
    };
    audio.addEventListener(name, onEvent);
    timer=scheduleTimeout(()=>finish(false), ms);
  });
}
function seekFailed(e, timeout){
  const msg=timeout ? '跳转超时' : ('跳转失败：'+((e && e.message) || e || '未知错误'));
  reportClientError?.('playback_seek', msg, '', {});
  showError?.(msg);
}
async function seekSong(t, {reportFailure=true,recordIntent=true}={}){
  if(!audio) return false;
  let target=Math.max(0, +t || 0);
  if(recordIntent && sourceTransition){
    intentPatch({requestedSeek:target,seekRevision:sourceTransition.intent.seekRevision+1});
    return true;
  }
  const seq=++seekSeq;
  const url=audio.src;
  const generation=sourceGeneration;
  const token=sourceTransition?.token;
  if(desiredPlaying===null) desiredPlaying=isPlayingIntent();
  const same=()=>seq===seekSeq && generation===sourceGeneration && audio.src===url
    && sourceTransition?.token===token;
  const settleFailedSeek=async()=>{
    if(!same() || sourceTransition) return;
    const version=intentSeq;
    const shouldPlay=isPlayingIntent();
    try{
      if(shouldPlay && audio.paused) await audio.play();
      else if(!shouldPlay && !audio.paused) await audio.pause();
      if(!same() || intentSeq!==version) return;
      if(shouldPlay && audio.paused){
        desiredPlaying=false;intentSeq++;paintTransport?.();
      }
    }catch(_){
      if(same() && intentSeq===version){
        desiredPlaying=false;intentSeq++;paintTransport?.();
      }
    }
  };
  pendingSeek={seq,target,url,generation};
  try{
    if(!audio.paused) await audio.pause();
    if(!same()) return false;
    await audio.preload();
    if(!same()) return false;
     if(audio.readyState<1 && !await waitEvent('canplay',900)){
       await settleFailedSeek();
       if(same() && reportFailure) seekFailed(null,true);
       return false;
    }
    if(!same()) return false;
    const duration=Math.max(0, +audio.duration || 0);
    if(duration > 0) target=Math.min(target, duration);
    if(typeof audio.seek==='function'){
      const result=await audio.seek(target);
      if(result===false || result===null){ await settleFailedSeek(); return false; }
    }else{
      const seeked=waitEvent('seeked',900);
      audio.currentTime=target;
      if(!await seeked){
        await settleFailedSeek();
        if(same() && reportFailure) seekFailed(null,true);
        return false;
      }
    }
    if(!same()) return false;
    setEffectivePosition(Number.isFinite(+audio.currentTime)?+audio.currentTime:target,duration,token);
    if(token===undefined && isPlayingIntent()) await audio.play();
    if(!same()) return false;
    paintTransport?.();
    return true;
  }catch(e){
    if(same()){
      await settleFailedSeek();
      if(reportFailure) seekFailed(e,false);
    }
    return false;
  }finally{
    if(pendingSeek?.seq===seq) pendingSeek=null;
    if(same()){
      paintTransport?.();
      if(shouldDrawWaveFrame()) drawWaveFrame?.();
    }
  }
}
function play({reportFailure=true,recordIntent=true}={}){
  if(recordIntent){
    desiredPlaying=true;
    intentSeq++;
    intentPatch({userPlaying:true});
    paintTransport?.();
    if(sourceTransition || pendingSeek) return Promise.resolve();
  }
  const intent=intentSeq, generation=sourceGeneration;
  return Promise.resolve().then(()=>{
    if(generation===sourceGeneration && intent===intentSeq) return audio?.play();
    return null;
  }).catch(e=>{
    if(recordIntent && generation===sourceGeneration && intent===intentSeq){
      desiredPlaying=false;
      paintTransport?.();
    }
    if(reportFailure && generation===sourceGeneration && intent===intentSeq){
      reportClientError?.('playback_play', e.message, '', {});
      showError?.('播放失败：'+e.message);
    }
    throw e;
  });
}
function pause({recordIntent=true}={}){
  if(recordIntent){
    desiredPlaying=false;
    intentSeq++;
    intentPatch({userPlaying:false});
    paintTransport?.();
    if(sourceTransition && audio?.paused) return;
  }
  return audio?.pause();
}
function toggle(){
  if(!audio) return;
  return isPlayingIntent() ? pause() : play();
}
function setVolume(v,{recordIntent=true}={}){
  const n=Math.max(0, Math.min(1, +v || 0));
  if(audio) audio.volume=n;
  if(recordIntent) intentPatch({userVolume:n});
  return n;
}
function getVolume(){ return audio ? audio.volume : 1; }
function setMuted(m,{recordIntent=true}={}){
  const v=!!m;
  if(audio) audio.muted=v;
  if(recordIntent) intentPatch({userMuted:v});
  return v;
}
function applyVolume(value, muted,{recordIntent=true}={}){
  const n=Math.max(0,Math.min(1,+value||0)), m=!!muted;
  if(recordIntent) intentPatch({userVolume:n,userMuted:m});
  if(audio?.applyVolume) return audio.applyVolume(n,m);
  if(audio){ audio.volume=n; audio.muted=m; }
  return true;
}
function getMuted(){ return !!audio?.muted; }
function toggleMuted(){ return setMuted(!getMuted()); }
function setLoop(start,end,from){ return audio?.setLoop ? audio.setLoop(start,end,from) : Promise.resolve(false); }
function clearLoop(){ return audio?.clearLoop ? audio.clearLoop() : Promise.resolve(false); }
function setTransform(rate,key){ return audio?.setTransform ? audio.setTransform(rate,key) : Promise.resolve(false); }
function resync(){ return audio?.resync ? audio.resync() : Promise.resolve(); }

let raf=0, last=0;
function stop(){
  if(raf) cancelFrame?.(raf);
  raf=0;
}
function frame(ts){
  raf=0;
  if(!audio || audio.paused){ stop(); return; }
  if(ts-last>=TICK_MS){
    last=ts;
    paintTransport?.();
    if(shouldDrawWaveFrame()) drawWaveFrame?.();
  }
  if(requestFrame && raf===0) raf=requestFrame(frame);
}
function kick(){
  if(!audio || audio.paused || raf) return;
  if(requestFrame){
    last=0;
    raf=requestFrame(frame);
  }
}
if(audio){
  ['play','playing','seeked','loadedmetadata'].forEach(ev=>audio.addEventListener(ev,kick));
  ['pause','ended','emptied'].forEach(ev=>audio.addEventListener(ev,stop));
}

 return {snapshot, currentSongTime, duration:currentDuration, playbackContext,
        seekSong, play, pause, toggle,
        setVolume, getVolume, setMuted, getMuted, toggleMuted, applyVolume,
        setLoop, clearLoop, setTransform, resync, kick, stop,
          beginSourceTransition, endSourceTransition, sourceTransitionState, isSourceTransitioning,
          beginSourceGeneration, markSourceMetadata, markTransitionSeekApplied,
           playbackState, isPlayingIntent, syncNativePlaybackIntent,
          recordUserIntent:patch=>intentPatch(patch),
          retryCurrentSource:()=>audio?.retry ? audio.retry() : Promise.resolve(false),
         setEffectivePosition, effectivePosition:()=>({...effectivePosition})};
}

/* DOM lifecycle binding is separate from the engine and transport owners. */
export function mountPlaybackLifecycle({audio, playback, documentTarget, windowTarget}) {
  const wake = () => {
    if(!audio.paused) audio.resync();
  };
  const focus = () => {
    wake();
    playback.kick();
  };
  const visibility = () => {
    if(documentTarget.hidden) audio.freeze();
    else focus();
  };
  documentTarget?.addEventListener?.('visibilitychange', visibility);
  windowTarget?.addEventListener?.('focus', focus);
  windowTarget?.addEventListener?.('pageshow', wake);
  return {destroy(){
    documentTarget?.removeEventListener?.('visibilitychange', visibility);
    windowTarget?.removeEventListener?.('focus', focus);
    windowTarget?.removeEventListener?.('pageshow', wake);
  }};
}
