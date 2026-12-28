import * as timeline from "../lyrics/timeline.js";
import {createSourceSwitcher} from './source-switch.js';
import {SPEED_VALUES, normalizeSpeed, speedLabel, keyLabel, fmtTime} from './player-values.js';

export {SPEED_VALUES, normalizeSpeed, speedLabel, keyLabel};
const PLAY_MODE_ORDER = ['list', 'one', 'shuffle'];
const KEY_MIN = -6, KEY_MAX = 6;
const TOGGLE_DEBOUNCE_MS = 320;

// Viewed-song identity is stable for one document; line and library ports are read-only.
// The owner creates its own playing state unless a standalone fixture supplies one.
// The optional view port can be omitted for DOM-free playback.
export function createPlayer({
  audio, controller, session, viewedSong, readerLines, viewMode, lyricOffset, setCurrentLine,
  editorRows, selectEditorRow, setWavePosition, view = {},
  songOrder, findSong, markLibraryPlaying, loadSong, api, done, flash, reportClientError,
  playerConfig = {}, playing = {}, now = () => performance.now(), transformWaitTimeoutMs = 6000,
}) {
let txBusy = false;
let txToken = 0;
let txWantSpeed = null;
let txWantKey = null;
let txWantQuiet = false;
let txIdleWaiters = [];
let accompanimentPort=null;
let sourceLoadPromise=Promise.resolve();
// The switch can be on while separation is pending and the mix is still loaded.
let activeSource='mix';
let accompanimentIntent=0;
let sourceTx=0;
const sourceSwitcher=createSourceSwitcher({audio});
let playingTimelineRows=[];
let playingTimelineOffset=0;
let playingTimelineUid=null;

/* 播放模式：列表/单曲/随机 */
function syncPlayMode(){ view.syncPlayMode?.(playing.mode); }
// The composition root binds this static control once per page.
function bindPlayMode(){
  view.bindPlayMode?.(cyclePlayMode);
  syncPlayMode();
}
function bindAccompaniment(){
  view.bindAccompaniment?.(toggleAccompaniment);
  syncAccompaniment();
}
let modeSaveSeq=0;
function resetShufflePool(uids,current){ const uniq=[...new Set((uids||[]).map(String).filter(Boolean))]; playing.shuffleListKey=uniq.slice().sort().join('\n'); playing.shufflePool=uniq.filter(u=>u!==String(current||'')).sort(()=>Math.random()-0.5); }
function currentPlayUid(){
  if(playing.uid != null) return String(playing.uid);
  const viewed = viewedSong();
  return viewed ? String(viewed.uid) : '';
}
function applyPlayMode(mode){
  playing.mode=mode;
  if(mode==='shuffle') resetShufflePool(songOrderUids(),currentPlayUid());
  else { playing.shufflePool=[]; playing.shuffleListKey=''; }
  syncPlayMode();
}
function setPlayMode(mode,persist){
  if(!PLAY_MODE_ORDER.includes(mode)) mode='list';
  const prev=playing.mode;
  applyPlayMode(mode);
  if(persist&&api){
    const seq=++modeSaveSeq;
    api('/api/play_mode',{mode}).then(r=>{
      if(seq!==modeSaveSeq) return;
      if(r&&r.ok===false){ applyPlayMode(prev); done(r.error||'播放模式保存失败'); }
      else if(r&&r.warning) done(r.warning);
    }).catch(e=>{
      if(seq!==modeSaveSeq) return;
      applyPlayMode(prev);
      done('播放模式保存失败：'+e.message);
    });
  }
}
function cyclePlayMode(){ setPlayMode(PLAY_MODE_ORDER[(PLAY_MODE_ORDER.indexOf(playing.mode)+1)%PLAY_MODE_ORDER.length],true); }
function markShufflePlayed(uid){ if(playing.mode!=='shuffle'||!uid)return; const u=String(uid); playing.shufflePool=(playing.shufflePool||[]).filter(x=>String(x)!==u); }
function takeShuffleUid(uids,current){ const list=[...new Set((uids||[]).map(String).filter(Boolean))]; const key=list.slice().sort().join('\n'); if(key!==playing.shuffleListKey) resetShufflePool(list,current); else playing.shufflePool=(playing.shufflePool||[]).filter(u=>list.includes(String(u))&&String(u)!==String(current||'')); if(!playing.shufflePool.length) resetShufflePool(list,current); return playing.shufflePool.length?playing.shufflePool.shift():(list[0]||null); }
function isSelfPlaying(){
  const viewed = viewedSong();
  return !!(viewed && playing.uid !== null && String(playing.uid) === String(viewed.uid));
}
function currentTimeline(){
  return {rows:viewMode()==='lrc' ? editorRows() : readerLines(),offset:lyricOffset()};
}
function refreshPlayingTimeline(options={}){
  if(options?.uid!=null && String(options.uid)!==String(playing.uid)) return false;
  if(!isSelfPlaying()) return false;
  const current=currentTimeline();
  playingTimelineRows=(current.rows||[]).map(row=>row&&typeof row==='object'?{...row}:row);
  playingTimelineOffset=current.offset;
  playingTimelineUid=String(playing.uid);
  if(options?.reconcile!==false) reconcileLoop();
  return true;
}
function playingTimeline(){
  if(refreshPlayingTimeline({reconcile:false})) return {rows:playingTimelineRows,offset:playingTimelineOffset};
  if(playingTimelineUid===String(playing.uid))
    return {rows:playingTimelineRows,offset:playingTimelineOffset};
  return {rows:[],offset:0};
}
function playingItems(){
  const {rows,offset}=playingTimeline();
  return timeline.navItems(rows,offset);
}
function playingIdxAt(time){
  const {rows,offset}=playingTimeline();
  return timeline.idxAt(rows,time,offset);
}
function loopRowAt(time){
  const items=playingItems();
  if(!items.length) return -1;
  const index=playingIdxAt(time);
  return items.find(item=>item.i===index)?.i ?? items[0].i;
}
// 播放器 · 统一播放层与播放条
function syncPlayControls(){ view.syncPlayControls?.(playing.uid != null); }
function syncLoopBtn(){ view.syncLoopBtn?.(playing.loop); }
function loopTimelineDuration(){
  const context=controller.playbackContext?.();
  return Math.max(0,+(context?.duration>0?context.duration:controller.duration?.()||audio.duration)||0);
}
function lineLoopBounds(){
  const items=playingItems();
  const at=items.findIndex(x=>x.i===playing.loopRow);
  if(at<0) return null;
  const start=items[at].t;
  const end=(at+1<items.length) ? items[at+1].t : start+8;
  const duration=loopTimelineDuration();
  if(!(duration>start)) return null;
  return {start,end:Math.min(end,duration)};
}
let loopReconcileSeq=0;
async function reconcileLoop(){
  const seq=++loopReconcileSeq;
  const uid=playing.uid==null?null:String(playing.uid);
  if(!playing.loop){
    const ok=await syncNativeLoop();
    return seq===loopReconcileSeq && ok;
  }
  const items=playingItems();
  if(!items.length){
    playing.loop=false;
    playing.loopRow=-1;
    controller.recordUserIntent?.({loopEnabled:false});
    syncLoopBtn();
    const cleared=await syncNativeLoop();
    return seq===loopReconcileSeq && cleared;
  }
  const time=controller.playbackContext?.().time ?? controller.currentSongTime();
  const row=loopRowAt(time);
  const bounds=row<0?null:(playing.loopRow=row,lineLoopBounds());
  if(!bounds && !(loopTimelineDuration()>0)){
    // Unknown duration is not proof that the selected lyric row is invalid.
    // Keep the user toggle and wait for metadata before creating a native loop.
    playing.loopRow=row;
    const cleared=await syncNativeLoop();
    return seq===loopReconcileSeq && cleared;
  }
  if(!bounds){
    playing.loop=false;
    playing.loopRow=-1;
    controller.recordUserIntent?.({loopEnabled:false});
    syncLoopBtn();
    await controller.clearLoop?.();
    return seq===loopReconcileSeq;
  }
  const ok=await syncNativeLoop({from:time});
  return seq===loopReconcileSeq && uid===(playing.uid==null?null:String(playing.uid)) && ok;
}
function syncNativeLoop({from}={}){
  if(!audio || !audio.isNative || !controller) return Promise.resolve(false);
  if(!playing.loop){
    try{return Promise.resolve(controller.clearLoop?.()).then(result=>result!==false && result!==null).catch(()=>false);}
    catch(_){return Promise.resolve(false);}
  }
  const range=lineLoopBounds();
  if(!range) return Promise.resolve(controller.clearLoop?.()).then(result=>result!==false && result!==null).catch(()=>false);
  const {start,end}=range;
  const loopFrom=from===undefined ? controller.currentSongTime() : Math.max(start,Math.min(end,+from||0));
  try{
    return Promise.resolve(controller.setLoop(start, end, loopFrom)).then(result=>result!==false && result!==null).catch(e=>{
    reportClientError?.('native_loop', e.message, '', {start, end});
    return false;
    });
  }catch(e){
    reportClientError?.('native_loop', e.message, '', {start, end});
    return Promise.resolve(false);
  }
}
function closeLineLoop(){
  if(!playing.loop) return;
  playing.loop=false; playing.loopRow=-1;
  controller.recordUserIntent?.({loopEnabled:false});
  syncLoopBtn(); syncNativeLoop();
}
async function seekPlayback(time,{reportFailure=true}={}){
  if(playing.uid==null) return false;
  const context=controller.playbackContext?.() || {time:controller.currentSongTime?.()||0,duration:controller.duration?.()||0};
  const duration=+context.duration||0;
  const requested=Math.max(0,+time||0);
  const target=duration>0?Math.min(requested,duration):requested;
  const ok=await controller.seekSong(target,{reportFailure});
  if(!ok) return false;
  const latest=controller.playbackContext?.() || {time:target,duration};
  const effective=Math.max(0,+latest.time||0);
  if(playing.loop){
    playing.loopRow=loopRowAt(effective);
    if(controller.isSourceTransitioning?.()) return true;
    if(playing.loopRow<0){
      playing.loop=false; playing.loopRow=-1; syncLoopBtn(); await syncNativeLoop();
      return true;
    }
    await syncNativeLoop({from:effective});
  }
  return true;
}
function playbackContext(){
  return controller.playbackContext?.() || {
    time:Math.max(0,+controller.currentSongTime?.()||0),
    duration:Math.max(0,+controller.duration?.()||0),
    transitioning:!!controller.isSourceTransitioning?.(), revision:0,
  };
}
function seekBy(delta){
  const context=playbackContext();
  const requested=Math.max(0,context.time+ (+delta||0));
  return seekPlayback(context.duration>0?Math.min(requested,context.duration):requested);
}
function seekRatio(ratio){
  const context=playbackContext();
  if(!(context.duration>0)) return false;
  return seekPlayback(Math.max(0,Math.min(1,+ratio||0))*context.duration);
}
function waitForTransformIdle(){
  if(!txBusy) return Promise.resolve();
  return new Promise(resolve=>{
    let settled=false;
    let timer=null;
    const finish=()=>{
      if(settled) return;
      settled=true;
      if(timer!==null) clearTimeout(timer);
      const index=txIdleWaiters.indexOf(finish);
      if(index>=0) txIdleWaiters.splice(index,1);
      resolve();
    };
    timer=setTimeout(()=>{
      if(txBusy){
        txToken++;
        txBusy=false;
        txWantSpeed=txWantKey=null;
        txWantQuiet=false;
        setTransformBusy(false);
        reportClientError?.('native_transform_timeout','等待在途变速超时','',{});
      }
      signalTransformIdle();
      finish();
    }, transformWaitTimeoutMs);
    txIdleWaiters.push(finish);
  });
}
function signalTransformIdle(){
  if(txBusy || !txIdleWaiters.length) return;
  const waiters=txIdleWaiters;
  txIdleWaiters=[];
  waiters.forEach(resolve=>resolve());
}
async function restoreLoadedPlayback(sourceToken){
  if(playing.source!==sourceToken) return;
  await waitForTransformIdle();
  if(playing.source!==sourceToken) return;
  const rate=normalizeSpeed(playing.rate ?? 1);
  const key=Math.max(KEY_MIN, Math.min(KEY_MAX, parseInt(playing.key, 10) || 0));
  if((rate!==1 || key!==0) && typeof controller?.setTransform==='function'){
    const applied=await applyTransform(rate,key,{quiet:true});
    await waitForTransformIdle();
    if(applied===false && playing.source===sourceToken){
      playing.rate=1; playing.key=0;
      setSpeedUI(1,false); setKeyUI(0,false);
      try{ await controller.setTransform(1,0); }catch(_){}
    }
  }
}

function sourceUrl(song, accompaniment=false){
  const base=song?.audio || ('/audio/'+encodeURIComponent(song?.uid ?? ''));
  if(!accompaniment) return base;
  const hashAt=base.indexOf('#');
  let withoutHash=hashAt<0?base:base.slice(0,hashAt);
  const hash=hashAt<0?'':base.slice(hashAt);
  withoutHash=withoutHash.replace(/([?&])source=[^&]*&?/g,(_m,prefix)=>prefix==='?'&&withoutHash.includes('&')?'?':'');
  withoutHash=withoutHash.replace(/[?&]$/,'');
  return withoutHash+(withoutHash.includes('?')?'&':'?')+'source=accompaniment'+hash;
}
function canAccompaniment(info){
  return !!info && info.capability?.state!=='unavailable' && info.cache!=='pure';
}
function syncAccompaniment(){
  const uid=playing.uid;
  const info=uid==null?null:accompanimentPort?.getState(uid);
  const available=canAccompaniment(info);
  const active=activeSource==='accompaniment';
  const pendingAccompaniment=sourceSwitcher.pendingSource?.()==='accompaniment';
  // Preserve an intent once its source transaction has started: availability
  // updates must not invalidate a URL already being loaded by the switcher.
  if(playing.accompaniment && !available && !active && !pendingAccompaniment){
    playing.accompaniment=false;
    accompanimentIntent++;
    sourceTx++;
  }
  view.syncAccompaniment?.({hasSong:uid!=null, intent:!!playing.accompaniment,
    active, available, cache:info?.cache, job:info?.job || 'none'});
}
function onAccompanimentStateChanged(uid){
  if(uid != null && (playing.uid == null || String(uid)!==String(playing.uid))) return;
  syncAccompaniment();
}
function setAccompanimentPort(port){
  accompanimentPort=port;
  syncAccompaniment();
}
async function applyLatestPlaybackAfterSwitch(userSource,snapshot,sourceToken,isCurrent=()=>true){
  const readUser=()=>{
    const value=typeof userSource==='function' ? userSource() : userSource;
    return value || {revision:0,seekRevision:0,requestedSeek:null,userSeek:null,
      userPlaying:null,userVolume:null,userMuted:null,rate:null,key:null,loopEnabled:null,
      appliedSeekRevision:-1};
  };
  while(isCurrent()){
    if(!isCurrent()) return {stale:true};
    const user=readUser();
    if(!user) return {stale:true};
    const before=user.revision??0;
    const seekRevision=user.seekRevision??0;
    const requested=user.requestedSeek ?? user.userSeek;
    if(user.appliedSeekRevision!==seekRevision){
      const duration=+controller.playbackContext?.().duration || 0;
      const requestedTarget=requested!==null && requested!==undefined
        ? requested : snapshot?.current ?? snapshot?.songTime ?? 0;
      const target=duration>0?Math.min(Math.max(0,+requestedTarget||0),duration):Math.max(0,+requestedTarget||0);
      let sought=false;
      try{ sought=await controller.seekSong(target,{reportFailure:false,recordIntent:false}); }
      catch(_){ sought=false; }
      if(!isCurrent()) return {stale:true};
      const afterSeek=readUser();
      if(!afterSeek) return {stale:true};
      if(!sought){
        if((afterSeek.revision??0)!==before || (afterSeek.seekRevision??0)!==seekRevision) continue;
        return false;
      }
      controller.markTransitionSeekApplied?.(sourceToken,seekRevision);
      if((afterSeek.revision??0)!==before || (afterSeek.seekRevision??0)!==seekRevision) continue;
    }
    await waitForTransformIdle();
    if(!isCurrent()) return {stale:true};
    const latest=readUser();
    if(!latest) return {stale:true};
    if((latest.revision??0)!==before) continue;
    if(latest.rate!==null && latest.rate!==undefined) playing.rate=normalizeSpeed(latest.rate);
    if(latest.key!==null && latest.key!==undefined) playing.key=Math.max(KEY_MIN,Math.min(KEY_MAX,parseInt(latest.key,10)||0));
    if(latest.loopEnabled!==null && latest.loopEnabled!==undefined){
      playing.loop=!!latest.loopEnabled;
      syncLoopBtn();
    }
    const rate=normalizeSpeed(latest.rate ?? snapshot?.rate ?? playing.rate ?? 1);
    const key=Math.max(KEY_MIN, Math.min(KEY_MAX, parseInt(latest.key ?? snapshot?.key ?? playing.key ?? 0, 10) || 0));
    playing.rate=rate;
    playing.key=key;
    // Native src assignment resets the helper transform. Compare against the
    // loaded target engine, not the pre-switch snapshot used as fallback.
    const engineRate=normalizeSpeed(audio?.playbackRate ?? 1);
    const engineKey=Math.max(KEY_MIN,Math.min(KEY_MAX,parseInt(audio?.key,10)||0));
    const transformChanged=rate!==engineRate || key!==engineKey;
    if(transformChanged && typeof controller?.setTransform==='function'){
      try{
        const result=await controller.setTransform(rate,key);
        if(result===false || result===null) return false;
      }catch(_){ return false; }
      if(!isCurrent()) return {stale:true};
      if((readUser()?.revision??0)!==before) continue;
    }
    if(!isCurrent()) return {stale:true};
    const effective=controller.playbackContext?.() || {
      time:controller.currentSongTime?.() ?? snapshot?.current ?? 0,
      duration:controller.duration?.() ?? snapshot?.duration ?? 0,
    };
    const target=Math.max(0,+effective.time||0);
    if(playing.loop){
      playing.loopRow=loopRowAt(target);
      if(playing.loopRow<0){
        playing.loop=false;
        playing.loopRow=-1;
        syncLoopBtn();
        try{ await syncNativeLoop(); }catch(_){ }
        if(!isCurrent()) return {stale:true};
        if((readUser()?.revision??0)!==before) continue;
      }else if(!await syncNativeLoop({from:target})) return false;
    }else if(!await syncNativeLoop()) return false;
    if(!isCurrent()) return {stale:true};
    if((readUser()?.revision??0)!==before) continue;
    const volume=latest.userVolume ?? snapshot.volume;
    const muted=latest.userMuted ?? snapshot.muted;
    try{
      const result=await controller.applyVolume(volume,muted,{recordIntent:false});
      if(result===false || result===null) return false;
    }catch(_){ return false; }
    if(!isCurrent()) return {stale:true};
    if((readUser()?.revision??0)!==before) continue;
    const shouldPlay=latest.userPlaying===null || latest.userPlaying===undefined
      ? (!!snapshot?.playing && !snapshot?.ended) : !!latest.userPlaying;
    try{
      if(shouldPlay) await controller.play?.({reportFailure:false,recordIntent:false});
      else await controller.pause?.({recordIntent:false});
    }catch(_){ return false; }
    if(!isCurrent()) return {stale:true};
    if((readUser()?.revision??0)!==before) continue;
    const confirmed=readUser();
    if(confirmed && (confirmed.revision??0)===before){
      return {revision:before,seekRevision:confirmed.seekRevision??0,sourceToken};
    }
  }
  return {stale:true};
}
async function sourceSwitchTarget(uid, enabled, transaction){
  const current=()=>sourceTx===transaction && String(playing.uid)===uid;
  const result=await sourceSwitcher.switchTo(sourceUrl(playing.item,enabled),{
    key:playing.key,
    getCurrentTime:()=>controller.currentSongTime?.(),
    getDuration:()=>controller.duration?.(),
    getPlaying:()=>controller.isPlayingIntent?.() ?? !audio.paused,
    isCurrent:current,
    onBegin:(snapshot,token)=>controller.beginSourceTransition?.(snapshot,token),
    onMetadata:(duration)=>controller.markSourceMetadata?.(playing.source,duration),
    applyLatest:(snapshot,token,stillCurrent)=>applyLatestPlaybackAfterSwitch(
      ()=>controller.sourceTransitionState?.(token),snapshot,token,current),
    isAppliedCurrent:(applied)=>{
      const state=controller.sourceTransitionState?.();
      return !!applied && !applied.stale && current()
        && (state?.revision===undefined || state.revision===applied.revision);
    },
    onCommit:result=>{
      activeSource=result.ok ? result.finalSource : null;
      playing.accompaniment=result.ok && activeSource==='accompaniment';
    },
    onFinish:(result,token)=>controller.endSourceTransition?.(token,{ok:result.ok}),
  });
  if(result.stale || !current()) return false;
  if(!result.ok){
    accompanimentIntent++;
    const detail=result.error?.message || '音频读取失败';
    reportClientError?.('accompaniment_switch',detail,result.error?.stack,{uid,enabled,finalSource:null});
    done?.(`音源切换失败，已停止播放；请重新加载后重试：${detail}`);
    try{
      const refreshed=accompanimentPort.refreshState?.(uid,{force:true});
      refreshed?.catch?.(()=>{});
    }catch(_){}
    syncAccompaniment();
    syncPlayBtn();
    paintTicks();
    return false;
  }
  syncAccompaniment();
  syncPlayBtn();
  paintTicks();
  return result.ok;
}
function toggleAccompaniment(){
  if(playing.uid==null || !playing.item || !accompanimentPort) return false;
  const uid=String(playing.uid), next=!playing.accompaniment;
  const info=accompanimentPort.getState(uid);
  if(next && !canAccompaniment(info)) return false;
  const intent=++accompanimentIntent;
  const transaction=++sourceTx;
  playing.accompaniment=next;
  syncAccompaniment();
  if(!next){
    // Turning off during a cache probe or a job only revokes the intent.
    if(activeSource==='mix' && !sourceSwitcher.isPending?.()) return true;
    return sourceSwitchTarget(uid,false,transaction);
  }
  accompanimentPort.retryModelProbe?.();
  const stillCurrent=()=>intent===accompanimentIntent && String(playing.uid)===uid
    && playing.accompaniment;
  const clearIntent=()=>{
    if(!stillCurrent()) return;
    playing.accompaniment=false;
    accompanimentIntent++;
    sourceTx++;
    syncAccompaniment();
  };
  const activate=resolved=>{
    if(!stillCurrent()) return false;
    if(!canAccompaniment(resolved)){
      clearIntent();
      return false;
    }
    if(resolved.cache==='ready') return sourceSwitchTarget(uid,true,transaction);
    return requestForAccompaniment(uid,intent);
  };
  if(!info.known && !['queued','running','canceling'].includes(info.job)){
    return accompanimentPort.refreshState(uid).then(activate,error=>{
      if(!stillCurrent()) return false;
      clearIntent();
      // The vocals owner logs failed refreshes; the player only restores the
      // prior intent and keeps this non-playback failure out of the error UI.
      return false;
    });
  }
  return activate(info);
}
function requestForAccompaniment(uid,intent){
  let cancelRetry=0;
  let expectedJobId=null;
  let terminalHandled=false;
  const onTerminal=(outcome)=>{
    if(terminalHandled) return;
    if(outcome?.state==='started'){
      expectedJobId=outcome.jobId||expectedJobId;
      return;
    }
    if(expectedJobId && outcome?.jobId && String(expectedJobId)!==String(outcome.jobId)) return;
    if(intent!==accompanimentIntent || String(playing.uid)!==uid || !playing.accompaniment) return;
    if(outcome?.state==='done' && outcome.result?.has_vocals){
      sourceSwitchTarget(uid,true,++sourceTx);
      return;
    }
    if(outcome?.state==='canceled' && outcome?.retryable && !outcome?.userCanceled
        && cancelRetry===0){
      cancelRetry++;
      const retry=accompanimentPort.request(uid,onTerminal);
      expectedJobId=retry?.jobId||null;
      return;
    }
    playing.accompaniment=false;
    accompanimentIntent++;
    sourceTx++;
    syncAccompaniment();
  };
  const requested=accompanimentPort.request(uid,onTerminal);
  expectedJobId=requested?.jobId||expectedJobId;
  if(requested?.state==='done'){
    terminalHandled=true;
    if(requested.result?.has_vocals){
      sourceSwitchTarget(uid,true,sourceTx);
    }else{
      playing.accompaniment=false;
      accompanimentIntent++;
      sourceTx++;
      syncAccompaniment();
    }
    return true;
  }
  if(requested?.state==='canceling') done?.('人声分离正在取消，完成后自动重新开始');
  else done?.('人声分离中，完成后自动开启伴奏');
  return true;
}

function loadSource(song){
  if(!song) return;
  const viewed=viewedSong();
  const viewingTarget=!!viewed && String(viewed.uid)===String(song.uid);
  if(!viewingTarget && playingTimelineUid!==String(song.uid)){
    playingTimelineRows=[];
    playingTimelineOffset=0;
    playingTimelineUid=String(song.uid);
  }
  // Reload/restart deliberately does not preserve the single-line loop.
  // Source-switch transactions use source-switch.js and retain their loop.
  closeLineLoop();
  const prev=playing.uid;
  session.begin('seek'); session.begin('lineplay');
  const switched = prev !== null && prev !== undefined
    && String(prev) !== String(song.uid);
  const transitioning=!!sourceSwitcher.isPending?.();
  if(sourceSwitcher.isPending?.()) sourceSwitcher.invalidate();
  if(switched) resetSpeedTo1();
  if(switched || transitioning){
    sourceTx++;
    accompanimentIntent++;
    if(switched){
      playing.accompaniment=false;
      activeSource='mix';
    }else{
      activeSource=playing.accompaniment?'accompaniment':'mix';
    }
  }
  playing.uid = song.uid;
  if(viewingTarget) refreshPlayingTimeline({reconcile:false});
  playing.item = {uid: song.uid, title: song.title, artist: song.artist, audio: song.audio};
  playing.source++;
  controller.beginSourceGeneration?.(playing.source);
  markShufflePlayed(song.uid);
  setTransformBusy(txBusy);
  markLibraryPlaying();
  if(!activeSource) activeSource='mix';
  audio.src = sourceUrl(song, activeSource==='accompaniment');
  const sourceToken=playing.source;
  let loading;
  try{
    if(audio.failed && controller.retryCurrentSource){
      loading=Promise.resolve(controller.retryCurrentSource()).then(ok=>{
        if(!ok) throw new Error(audio.lastError||'原生音频重试失败');
      });
    }else loading=audio.preload();
  }
  catch(error){ loading=Promise.reject(error); }
  // Keep rejection visible to playFromStart: failed preload must not be
  // followed by a second seek/play attempt.
  sourceLoadPromise=Promise.resolve(loading)
    .then(()=>{
      if(playing.source===sourceToken){
        controller.markSourceMetadata?.(sourceToken,audio.duration);
        controller.setEffectivePosition?.(audio.currentTime,audio.duration);
      }
      return restoreLoadedPlayback(sourceToken);
    });
  // A plain source commit may not be followed by playFromStart immediately;
  // consume the side-channel rejection while keeping the original promise for
  // callers that do want to start playback.
  sourceLoadPromise.catch(()=>{});
  paintTicks();
  view.paintTitle?.(song.title, song.artist);
  syncPlayBtn(); syncPlayControls();
  syncBackPlaying();
  syncAccompaniment();
}

function commitAudio(song = viewedSong()){ return loadSource(song); }

function playTarget(uid){
  const item = findSong(uid);
  if(!item){
    done?.('歌曲不可用');
    return false;
  }
  commitAudio(item);
  playFromStart(item);
  return true;
}

function syncBackPlaying(){
  const song = viewedSong();
  const diff = playing.uid != null && playing.item && song
    && String(playing.uid) !== String(song.uid);
  view.syncBackPlaying?.(!!diff);
}

// ── 统一播放层
// ── 统一播放层：普通视图与编辑表格共用同一套时间语义 ──
function viewLines(){ return viewMode()==='lrc' ? editorRows() : readerLines(); }
const lineT = row => timeline.lineT(row, lyricOffset());
const {isMetaLine} = timeline;
const idxAt = time => timeline.idxAt(viewLines(), time, lyricOffset());
const navItems = () => timeline.navItems(viewLines(), lyricOffset());
// ── 精确定位：旧声音立刻停 → 定位 → 能出声了再继续播 ──
function seekIdx(i){
  const ls=viewLines(); const l=ls[i];
  if(timeline.playableTime(l, lyricOffset())===null) return;
  if(playing.uid!==viewedSong().uid) commitAudio();
  const t=Math.max(0, lineT(l));
  seekPlayback(t);                                  // 统一按 songTime 定位
  highlight(i);
  if(viewMode()==='lrc') selectEditorRow(i, {clearSelection:true});
}
function selectLine(i){
  const ls=viewLines(); const l=ls[i];
  if(timeline.playableTime(l, lyricOffset())===null) return;
  const song = viewedSong();
  if(song && String(playing.uid) === String(song.uid)){
    seekIdx(i);                         // 正在播这首：跳转，保持播放/暂停状态
  }else{
    setWavePosition(song.uid, lineT(l));        // 查看另一首：只移动波形头
    highlight(i);                       // 只高亮，不碰音频
  }
}

async function playLine(i){
  const song = viewedSong();
  if(!song) return;
  const ls=viewLines(); const l=ls[i];
  if(timeline.playableTime(l, lyricOffset())===null) return;
  setWavePosition(song.uid, lineT(l));
  if(String(playing.uid)!==String(song.uid)) commitAudio();
  const seq=session.begin('lineplay');
  const ok=await seekPlayback(Math.max(0, lineT(l)));
  if(!ok || !session.isCurrent('lineplay', seq) || viewedSong() !== song) return;
  await controller.play().catch(()=>{});
  if(!session.isCurrent('lineplay', seq) || viewedSong() !== song) return;
  highlight(i);
}

function nextIdx(dir){
  const items=navItems(); if(!items.length) return null;
  const i=idxAt(controller.currentSongTime());
  const at=items.findIndex(x=>x.i===i);
  if(at<0) return items[0].i;              // 开头之前：上一句/下一句都停在第一句
  if(dir>0) return items[Math.min(at+1, items.length-1)].i;
  return items[Math.max(at-1, 0)].i;
}
function highlight(i){
  const mode=viewMode();
  const line=mode==='lrc' ? null : readerLines()[i];
  setCurrentLine(i);
  view.highlight?.(i, {editing:mode==='lrc', paused:!(controller.isPlayingIntent?.() ?? !audio.paused), metadata:!!isMetaLine(line)});
}

// ── 自绘播放条 ────────────────────────────────
function paintTransport(){
  const state=controller.snapshot();
  view.paintTransport?.(state, !state.playing, audio.muted || audio.volume===0);
}
function paintTicks(){
  // 只有正在查看的歌就是正在播放的歌，竖线才有意义。
  const duration=playing.uid!==undefined && isSelfPlaying() ? controller.duration() : 0;
  view.paintTicks?.(duration ? navItems() : [], duration);
}
function seekToClientX(x){
  if(playing.uid===null) return;
  const ratio=view.seekRatioAt?.(x);
  if(ratio == null) return;
  seekRatio(ratio);
  paintTransport();
}
let toggleAt=0;
function togglePlayPause(){
  const at=now();
  if(at-toggleAt<TOGGLE_DEBOUNCE_MS) return;              // 防止 pointerdown + click 连发
  toggleAt=at;
  if(playing.uid===null || playing.uid===undefined){
    // 底部播放按钮 / 空格 / 全局媒体键：没有播放源时从当前查看歌曲开始。
    if(viewedSong()){ commitAudio(); playFromStart(); }
    return;
  }
  if(!activeSource){
    loadSource(playing.item);
    playFromStart(playing.item);
    return;
  }
  controller.toggle();
}
function syncPlayBtn(){ view.syncPlayBtn?.(!(controller.isPlayingIntent?.() ?? !audio.paused)); }
function playFromStart(song){
  song = song || viewedSong();
  if(!song) return;
  closeLineLoop();
  const uid = String(song.uid);
  const source = playing.source;
  const current = () => playing.source === source && String(playing.uid) === uid;
  const ready=sourceLoadPromise;
  Promise.resolve(ready).then(async () => {
    if (!current()) return;
    if (await seekPlayback(0) && current()) await controller.play();
  }).catch(()=>{});
}

function playingSong(){
  if(playing.uid===null || playing.uid===undefined) return null;
  if(playing.item && String(playing.item.uid)===String(playing.uid)) return playing.item;
  return findSong(playing.uid);
}
function speedTarget(){
  return playingSong();
}
function resetSpeedTo1(){
  // Retire the previous song's in-flight transform and any queued adjustment.
  txToken++;
  txBusy=false;
  txWantSpeed=null;
  txWantKey=null;
  txWantQuiet=false;
  signalTransformIdle();
  setSpeedUI(1, false);
  view.resetRateInput?.();
  playing.rate=1; playing.key=0;
  setKeyUI(0, false);
  if(controller) controller.setTransform(1, 0).catch(()=>{});
}
function currentTransformSpeed(){
  // The range may hold a not-yet-applied value (e.g. during a keyboard change).
  return normalizeSpeed(view.readRateInput?.() ?? playing.rate);
}
function setSpeedUI(speed, busy){
  view.paintSpeed?.(normalizeSpeed(speed), !!busy || !speedTarget());
}
function setKeyUI(key, busy){
  key = Math.max(KEY_MIN, Math.min(KEY_MAX, parseInt(key, 10) || 0));
  playing.key = key;
  view.paintKey?.(key, !!busy || !speedTarget());
}
function setTransformBusy(busy){
  if(busy) closeValueMenu();
  view.setRateDisabled?.(!!busy);
  setKeyUI(playing.key || 0, !!busy);
  view.paintSpeedPicker?.(currentTransformSpeed(), !!busy || !speedTarget());
}

function closeValueMenu(){ view.closeValueMenu?.(); }
function openKeyPicker(){
  if(txBusy) return;
  view.openKeyPicker?.([6,5,4,3,2,1,0,-1,-2,-3,-4,-5,-6], playing.key || 0, applyKey);
}
function openSpeedPicker(){
  if(txBusy) return;
  view.openSpeedPicker?.(SPEED_VALUES, currentTransformSpeed(), v=>{ setSpeedUI(v, false); applySpeed(v); });
}


async function applyTransform(speed, key, {quiet=false}={}){
  speed = normalizeSpeed(speed);
  key = Math.max(KEY_MIN, Math.min(KEY_MAX, parseInt(key, 10) || 0));
  if(!quiet) controller.recordUserIntent?.({rate:speed,key});
  if(txBusy){ txWantSpeed=speed; txWantKey=key; txWantQuiet=quiet; return; }
  const target=speedTarget();
  if(!target){ setKeyUI(key, false); setSpeedUI(speed, false); return; }
  const token=++txToken;
  const prevSpeed=+playing.rate || 1;
  const prevKey=playing.key || 0;
  txBusy=true;
  setTransformBusy(true);
  try{
    if(!controller || typeof controller.setTransform!=='function')
      throw new Error('原生变速不可用');
    await controller.setTransform(speed, key);
    if(token!==txToken) return;
    playing.rate=speed; playing.key=key;
    setSpeedUI(speed, false);
    setKeyUI(key, false);
    if(!quiet) flash('原生变速：'+speedLabel(speed)+(key ? ' '+keyLabel(key) : ''));
    return true;
  }catch(e){
    if(token===txToken){
      if(controller.isSourceTransitioning?.())
        controller.recordUserIntent?.({rate:prevSpeed,key:prevKey});
      setSpeedUI(prevSpeed, false);
      setKeyUI(prevKey, false);
      reportClientError?.('native_transform', e.message, '', {speed, key});
      done('原生变速失败：'+e.message);
      return false;
    }
  }finally{
    if(token===txToken){
      txBusy=false;
      setTransformBusy(false);
      if(txWantSpeed!==null || txWantKey!==null){
       const nextS=txWantSpeed == null ? speed : txWantSpeed;
       const nextK=txWantKey == null ? key : txWantKey;
        const nextQuiet=txWantQuiet;
        txWantSpeed=txWantKey=null;
        txWantQuiet=false;
        Promise.resolve(applyTransform(nextS,nextK,{quiet:nextQuiet})).finally(signalTransformIdle);
      }else signalTransformIdle();
    }
  }
}

async function applySpeed(speed){
  return applyTransform(speed, playing.key || 0);
}
async function applyKey(key){
  key = Math.max(KEY_MIN, Math.min(KEY_MAX, parseInt(key, 10) || 0));
  if(key === (playing.key || 0)) return false;
  return applyTransform(currentTransformSpeed(), key);
}


async function stepPlaying(dir){
  if(playing.uid===null) return;
  if(!isSelfPlaying()){
    const ok=await loadSong(playing.uid, false);   // 页面跳到 A，不打断 A
    if(!ok) return;
  }
  const n=nextIdx(dir); if(n!==null) seekIdx(n);
}

const songOrderUids = () => songOrder(currentPlayUid());
function stepSong(dir){
  const uids=songOrderUids();
  if(!uids.length) return;
  if(playing.mode === 'shuffle'){
    const target = takeShuffleUid(uids, currentPlayUid());
    if(!target) return;
    const follow = viewedSong() && String(viewedSong().uid) === String(playing.uid);
    if(follow) loadSong(target, true);
    else playTarget(target);
    return;
  }
  let at=uids.indexOf(currentPlayUid());
  if(at<0) at=dir>0?-1:0;
  const target=uids[(at+dir+uids.length)%uids.length];
  if(!target) return;
  const follow = viewedSong() && String(viewedSong().uid) === String(playing.uid);
  if(follow) loadSong(target, true);
  else playTarget(target);
}

async function toggleLineLoop(){
  if(playing.uid===null) return;
  const willEnable=!playing.loop;
  if(willEnable && !isSelfPlaying()){
    const ok=await loadSong(playing.uid, false);
    if(!ok) return;
  }
  if(willEnable && !playingItems().length) return false;
  playing.loop=willEnable;
  if(playing.loop){
    const target=controller.playbackContext?.().time ?? controller.currentSongTime();
    playing.loopRow=loopRowAt(target);
    const duration=loopTimelineDuration();
    if(duration>0 && !lineLoopBounds()){
      playing.loop=false;playing.loopRow=-1;syncLoopBtn();
      await syncNativeLoop();
      return false;
    }
  }else playing.loopRow=-1;
  controller.recordUserIntent?.({loopEnabled:playing.loop});
  syncLoopBtn();
  if(!controller.isSourceTransitioning?.())
    await syncNativeLoop(playing.loop ? {from:controller.currentSongTime()} : {});
}

// ── 播放模式：列表循环 / 单曲循环 / 随机播放 ──────────
const initialPlayMode = playerConfig.ui?.play_mode;
function initPlaybackState(){
  playing.uid = null;
  playingTimelineRows=[];
  playingTimelineOffset=0;
  playingTimelineUid=null;
  playing.source = 0;
  playing.loop = false;
  playing.loopRow = -1;
  playing.rate = 1;
  playing.key = 0;
  playing.mode = PLAY_MODE_ORDER.includes(initialPlayMode) ? initialPlayMode : 'list';
  playing.item = null;
  playing.accompaniment = false;
  playing.shufflePool = [];
  playing.shuffleListKey = '';
}

  return {
  sourceGeneration: () => playing.source,
  playingUid: () => playing.uid,
  playingItem: () => playing.item && {uid: playing.item.uid, title: playing.item.title,
    artist: playing.item.artist, audio: playing.item.audio},
  playMode: () => playing.mode,
  rate: () => playing.rate,
  key: () => playing.key,
  loopEnabled: () => playing.loop,
  loopRow: () => playing.loopRow,
  isSelfPlaying,
  initPlaybackState, bindPlayMode, bindAccompaniment,
  loadSource, commitAudio, playTarget, playFromStart, stepSong, togglePlayPause,
  toggleAccompaniment, setAccompanimentPort, syncAccompaniment, onAccompanimentStateChanged,
  closeLineLoop, toggleLineLoop, syncNativeLoop, reconcileLoop, stepPlaying, seekPlayback, seekBy, seekRatio, refreshPlayingTimeline,
  setPlayMode, cyclePlayMode, syncPlayMode, takeShuffleUid, songOrderUids,
  syncPlayBtn, syncBackPlaying, paintTransport, paintTicks, seekToClientX,
  applySpeed, applyKey, setKeyUI, setSpeedUI, openKeyPicker, openSpeedPicker, closeValueMenu,
  viewLines,
  lineT, isMetaLine, navItems, idxAt, seekIdx, selectLine, playLine, nextIdx, highlight, fmtTime,
};
}
