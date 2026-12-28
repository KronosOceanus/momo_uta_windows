/* Latest-wins source load. Only the owner can commit or stop a failed load. */
export function createSourceSwitcher({audio, metadataTimeoutMs=8000,
  scheduleTimeout=(fn,ms)=>setTimeout(fn,ms), cancelTimeout=id=>clearTimeout(id)}) {
  let sequence=0;
  let pending=null;

  function capture(key=0){
    return {
      current:Math.max(0,+audio?.currentTime||0),
      duration:Math.max(0,+audio?.duration||0),
      playing:!!audio && !audio.paused && !audio.ended,
      ended:!!audio?.ended,
      rate:+audio?.playbackRate||1,
      key:+key||0,
      volume:Math.max(0,Math.min(1,+audio?.volume||0)),
      muted:!!audio?.muted,
    };
  }

  function sourceKind(source){
    return /(?:[?&])source=accompaniment(?:&|$)/.test(String(source||''))
      ? 'accompaniment' : 'mix';
  }

  async function preload(current){
    if(typeof audio?.preload!=='function') return;
    let timer;
    try{
      await Promise.race([
        Promise.resolve().then(()=>current() ? audio.preload() : null),
        new Promise((_,reject)=>{
          timer=scheduleTimeout(()=>reject(new Error('音频加载超时')),metadataTimeoutMs);
        }),
      ]);
    }finally{
      if(timer!==undefined) cancelTimeout(timer);
    }
  }

  async function switchTo(source, {key=0, getCurrentTime, getDuration, getPlaying,
    isCurrent=()=>true, onBegin=()=>{}, onMetadata=()=>{}, applyLatest=()=>{},
    isAppliedCurrent=()=>true, onCommit=()=>{}, onFinish=()=>{}}={}){
    const token=++sequence;
    let snapshot=pending?.snapshot;
    if(!snapshot){
      snapshot=capture(key);
      if(getCurrentTime) snapshot.current=Math.max(0,+getCurrentTime()||0);
      if(getDuration) snapshot.duration=Math.max(0,+getDuration()||0);
      if(getPlaying) snapshot.playing=!!getPlaying();
    }
    pending={token,snapshot,onFinish,source};
    const current=()=>pending?.token===token && isCurrent();
    const commit=result=>{
      if(!current()) return stale();
      onCommit(result,token);
      return finish({...result,token});
    };
    const finish=result=>{
      if(pending?.token===token){
        pending=null;
        onFinish(result,token);
      }
      return result;
    };
    const stale=()=>finish({ok:false,stale:true,finalSource:null});
    try{
      onBegin(snapshot,token);
      if(!current()) return stale();
      audio.src=source;
      await preload(current);
      if(!current()) return stale();
      onMetadata(Math.max(0,+audio.duration||0),token);
      let appliedCurrent=false;
      while(current()){
        if(!current()) return stale();
        const applied=await applyLatest(snapshot,token,current);
        if(!current()) return stale();
        if(applied===false) throw new Error('应用切源期间的最新播放状态失败');
        // Revision validation and commit share a synchronous turn.
        if(isAppliedCurrent(applied,token)){ appliedCurrent=true; break; }
      }
      if(!appliedCurrent) return stale();
    }catch(error){
      if(!current()) return stale();
      // Confirm the fail-closed stop before clearing the source. A newer
      // transaction supersedes this await and owns the facade from then on.
      try{ await audio?.pause?.(); }catch(_){}
      if(!current()) return stale();
      audio.src='';
      return commit({ok:false,stale:false,finalSource:null,error});
    }
    return commit({ok:true,stale:false,finalSource:sourceKind(source)});
  }

  function invalidate(){
    const previous=pending;
    sequence++;
    pending=null;
    previous?.onFinish({ok:false,stale:true,finalSource:null},previous.token);
  }
  return {switchTo, invalidate, isPending:()=>!!pending,
    pendingSource:()=>pending?sourceKind(pending.source):null};
}
