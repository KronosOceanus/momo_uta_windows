import {speedLabel} from './player.js';

// Static page controls: the composition root calls each binding step once, in order.
export function createTransportEvents({
  audio, controller,
  player: {
    playingUid, sourceGeneration, playingItem, rate, playMode, idxAt, highlight, commitAudio, playFromStart,
     togglePlayPause, syncPlayBtn, paintTransport, paintTicks, refreshPlayingTimeline, reconcileLoop, seekToClientX, seekPlayback, seekBy, closeValueMenu,
    applySpeed, openKeyPicker, openSpeedPicker, setKeyUI, setSpeedUI, stepPlaying, stepSong, toggleLineLoop,
  },
  viewedSong, readerLines, viewMode, currentLine, resetReaderScroll, waveformHasData, drawWave, done,
  audioSyncStatus = ()=>{}, reportClientError,
  playerConfig = {}, document = globalThis.document,
  schedule = (fn, delay) => setTimeout(fn, delay),
  createInputEvent = () => new Event('input'),
}) {
 const seek=seekPlayback || (async()=>false);
 const relativeSeek=seekBy || (async()=>false);
function bindTransport(){
  const seekBar=document.getElementById('seek');
  let dragging=false;
  seekBar.addEventListener('mousedown', e=>{ dragging=true; seekToClientX(e.clientX); });
  document.addEventListener('mousemove', e=>{ if(dragging) seekToClientX(e.clientX); });
  document.addEventListener('mouseup', ()=>{ dragging=false; });
  document.getElementById('play2').onclick=()=>togglePlayPause();
  document.getElementById('back10').onclick=()=>{ if(playingUid()===null) return;
    relativeSeek(-10); };
  document.getElementById('fwd10').onclick=()=>{ if(playingUid()===null) return;
    relativeSeek(10); };
  document.getElementById('volume').oninput=e=>{ const v=controller.setVolume(e.target.value); controller.setMuted(v===0); paintTransport(); };
  document.getElementById('mute').onclick=()=>{ controller.toggleMuted(); paintTransport(); };
   ['timeupdate','loadedmetadata','play','pause','volumechange'].forEach(ev=>
     audio.addEventListener(ev, ()=>paintTransport()));
   audio.addEventListener('durationchange', ()=>{
     paintTransport();
     controller.markSourceMetadata?.(sourceGeneration?.(),audio.duration);
     refreshPlayingTimeline?.({uid:playingUid(),reason:'durationchange'});
     reconcileLoop?.();
     paintTicks();
   });
}
function initRate(){
  const el=document.getElementById('rate');
  if(!el) return;
  el.min=playerConfig.speed_min ?? 0.5;
  el.max=playerConfig.speed_max ?? 1.25;
  el.step='any';
  const v=Math.min(+el.max, Math.max(+el.min, +el.value||1));
  el.value=v; if(typeof el.dispatchEvent==='function') el.dispatchEvent(createInputEvent());
}

function bindAudioState(){
  audio.onloadedmetadata=()=>{
    controller.markSourceMetadata?.(sourceGeneration?.(),audio.duration);
    refreshPlayingTimeline?.({uid:playingUid(),reason:'loadedmetadata'});
    reconcileLoop?.();
    paintTicks();
    if(controller.isSourceTransitioning?.()) return;
    const song=viewedSong();
    if(!song || String(playingUid())!==String(song.uid)) return;
    const lines=readerLines();
    if(!lines.length) return;
    const last=lines[lines.length-1].t;
    const sourceDur=controller.duration();
    if(sourceDur && last>0 && last/sourceDur<0.7){
      document.getElementById('ttl').textContent += `　⚠ 歌词只覆盖到 ${Math.round(last/sourceDur*100)}%`;
    }
  };
  audio.ontimeupdate=()=>{
    const song=viewedSong();
    if(!song || String(playingUid()) !== String(song.uid)) return;
    const i=idxAt(controller.currentSongTime());
    const editing=viewMode()==='lrc';
    if(i<0){
      if(currentLine()>=0){
        highlight(-1);
        if(!editing) resetReaderScroll();
      }
      return;
    }
    const el=editing ? document.querySelector(`.lerow[data-i="${i}"]`)
                     : document.querySelectorAll('.ln')[i];
    const lit=el && el.classList.contains(editing ? 'cur' : 'on');
    if(i!==currentLine() || !lit) highlight(i);
  };
}

function bindMainControls(){
  document.getElementById('start').onclick=()=>{ if(!viewedSong()) return; commitAudio(); playFromStart(); };
  document.getElementById('play2').addEventListener('pointerdown', e=>{
    if(e.pointerType==='mouse' || e.pointerType==='touch'){
      e.preventDefault();
      togglePlayPause();
    }
  });
  ['play','pause','emptied','loadstart','ended','waiting'].forEach(ev=>audio.addEventListener(ev, syncPlayBtn));
  audio.addEventListener('error', ()=>{
    controller.syncNativePlaybackIntent?.('error');
    // A failed native command can emit error and reject its promise. The
    // current source-switch owner reports the single final outcome.
    if(controller.isSourceTransitioning?.()) return;
    const song=playingItem();
    if(!song || playingUid()==null) return;
    reportClientError?.('audio_error',
      `uid=${song.uid} speed=${rate() || 1}`, '', {uid:song.uid});
    done(audio.lastError || '音频读取失败，请重试');
    syncPlayBtn();
    paintTransport();
  });
  audio.addEventListener('syncwarning', ()=>{
    const song=playingItem();
    if(song) reportClientError?.('audio_event_sync', `uid=${song.uid} ${audio._eventSyncError || ''}`, '', {uid:song.uid});
    audioSyncStatus(audio.syncWarning || '播放状态暂时无法同步');
  });
  audio.addEventListener('syncrecovered', ()=>audioSyncStatus(''));
  ['pause','seeked','loadedmetadata'].forEach(ev=>audio.addEventListener(ev, ()=>{ if(waveformHasData() && viewMode()==='lrc') drawWave(); }));
  audio.addEventListener('play', syncPlayBtn); audio.addEventListener('pause', syncPlayBtn);
}

function bindMenus(){
  document.addEventListener('click', ev=>{
    const a=document.getElementById('keypick'), b=document.getElementById('speedpick');
    if((a && a.contains(ev.target)) || (b && b.contains(ev.target))) return;
    closeValueMenu();
  });
  document.addEventListener('keydown', ev=>{ if(ev.key==='Escape') closeValueMenu(); });
}

function bindRate(){
  document.getElementById('rate').oninput=e=>{
    const v=+e.target.value;
    const sp=document.getElementById('speedpick');
    if(sp) sp.textContent=speedLabel(v);
    const rv=document.getElementById('rv');
    if(rv) rv.textContent=speedLabel(v);
  };
  document.getElementById('rate').onchange=e=>applySpeed(+e.target.value);
  const keyPick=document.getElementById('keypick');
  if(keyPick) keyPick.onclick=openKeyPicker;
  const speedPick=document.getElementById('speedpick');
  if(speedPick) speedPick.onclick=openSpeedPicker;
  setKeyUI(0, false);
  setSpeedUI(1, false);
}

function bindNav(){
  document.getElementById('prev').onclick=()=>stepPlaying(-1);
  document.getElementById('next').onclick=()=>stepPlaying(1);
}

function bindSongModes(){
  document.getElementById('prevSong').onclick=()=>stepSong(-1);
  document.getElementById('nextSong').onclick=()=>stepSong(1);
}

function bindEnded(){
  audio.addEventListener('ended', () => {
    controller.syncNativePlaybackIntent?.('ended');
    const endedUid = playingUid();
    if(endedUid == null) return;
    const endedGeneration = sourceGeneration?.();
    const endedSource = audio.src;
    schedule(async () => {
      if(String(playingUid()) !== String(endedUid)
          || sourceGeneration?.() !== endedGeneration
          || audio.src !== endedSource) return;
      if(playMode() === 'one'){
        seek(0).then(()=>controller.play()).catch(()=>{});
        return;
      }
      await stepSong(1);
    }, 0);
  });
}

function bindLoop(){
  document.getElementById('loop').onclick=()=>toggleLineLoop();
}
function bindEvents(){
  bindAudioState();
  bindMainControls();
  bindMenus();
  bindRate();
  bindNav();
  bindSongModes();
  bindEnded();
  bindLoop();
}
return {bindTransport, initRate, bindEvents};
}
