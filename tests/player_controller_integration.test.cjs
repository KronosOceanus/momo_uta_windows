const assert = require('node:assert/strict');
const test = require('node:test');
const vm = require('node:vm');
const {loadModule} = require('./helpers/frontend.cjs');

function deferred(){
  let resolve;
  const promise = new Promise(r=>{resolve=r;});
  return {promise,resolve};
}
async function tick(){ await new Promise(resolve=>setImmediate(resolve)); }

async function makeIntegrated({accompanimentDuration=20, firstSwitchGate=false, deferApplyTransform=false}={}){
  const context=vm.createContext({setTimeout,clearTimeout,performance});
  const {createPlaybackController}=await loadModule(context,'playback/controller.js');
  const {createPlayer}=await loadModule(context,'playback/player.js');
  const events=new Map();
  const emit=type=>{ for(const fn of events.get(type)||[]) fn(); };
  const firstGate=deferred();
  const applyGate=deferred();
  let accompanimentLoads=0;
  let transformCalls=0;
  const transforms=[], loops=[];
  const accompanimentViews=[];
  const messages=[];
  let source='';
  const song={uid:'a',title:'A',artist:'',audio:'/audio/a'};
  const rows=[{t:2,text:'first'},{t:5,text:'second'},{t:40,text:'last'}];
  const audio={
    isNative:true,
    currentTime:0,duration:20,paused:true,ended:false,playbackRate:1,key:0,
    volume:1,muted:false,loop:false,loopStart:0,loopEnd:0,
    addEventListener(type,fn){(events.get(type)||events.set(type,[]).get(type)).push(fn);},
    removeEventListener(type,fn){events.set(type,(events.get(type)||[]).filter(x=>x!==fn));},
    preload:async function(){
      if(this.src.includes('source=accompaniment')){
        accompanimentLoads++;
        if(firstSwitchGate && accompanimentLoads===1) await firstGate.promise;
        this.duration=accompanimentDuration;
      }else this.duration=20;
    },
    seek:async function(value){ this.currentTime=value; emit('seeked'); return {}; },
    setTransform:async function(rate,key){
      transformCalls++;
      transforms.push([rate,key]);
      if(deferApplyTransform && transformCalls===2) await applyGate.promise;
      this.playbackRate=rate;
      this.key=key;
    },
    applyVolume:async function(volume,muted){this.volume=volume;this.muted=muted;return {};},
    setLoop:async function(start,end,from){this.loop=true;this.loopStart=start;this.loopEnd=end;loops.push([this.src,start,end,from]);return {};},
    clearLoop:async function(){this.loop=false;loops.push([this.src]);return {};},
    play:async function(){this.paused=false;emit('play');},
    pause:async function(){this.paused=true;emit('pause');},
  };
  Object.defineProperty(audio,'src',{enumerable:true,get(){return source;},set(value){
    value=String(value||'');
    if(value!==source){source=value;this.playbackRate=1;this.key=0;this.loop=false;}
  }});
  let key=0;
  const controller=createPlaybackController({audio,getKey:()=>key});
  let viewed=song;
  const player=createPlayer({
    audio,controller,session:{begin(){},isCurrent:()=>true},viewedSong:()=>viewed,
    readerLines:()=>rows,editorRows:()=>rows,viewMode:()=>'normal',lyricOffset:()=>0,
    setCurrentLine(){},selectEditorRow(){},setWavePosition(){},
    view:{syncAccompaniment:state=>accompanimentViews.push(state)},
    songOrder:()=>['a'],findSong:()=>song,markLibraryPlaying(){},
    loadSong:async uid=>{viewed=String(uid)==='a'?song:{uid:String(uid)};return true;},
    api:async()=>({ok:true}),done:message=>messages.push(message),flash(){},reportClientError(){},now:()=>1000,
  });
  player.initPlaybackState();
  player.setAccompanimentPort({
    getState:()=>({cache:'ready',known:true,capability:{state:'available'},job:'none'}),
    refreshState:async()=>({cache:'ready',known:true,capability:{state:'available'},job:'none'}),
  });
  player.commitAudio();
  await tick();
  return {audio,controller,player,firstGate,applyGate,transforms,loops,accompanimentViews,messages};
}

test('real controller and player preserve intent across a rapid second source switch',async()=>{
  const {audio,controller,player,firstGate}=await makeIntegrated({firstSwitchGate:true});
  audio.currentTime=15;
  const first=player.toggleAccompaniment();
  await Promise.resolve();
  await controller.seekSong(10);
  await controller.pause();
  const second=player.toggleAccompaniment();
  firstGate.resolve();
  const [firstResult,secondResult]=await Promise.all([first,second]);
  assert.equal(firstResult,false);
  assert.equal(secondResult,true);
  assert.equal(audio.src,'/audio/a');
  assert.equal(audio.currentTime,10);
  assert.equal(audio.paused,true);
  assert.equal(controller.isSourceTransitioning(),false);
});

test('source switch restores captured volume and mute when native src resets them',async()=>{
  const {audio,player}=await makeIntegrated();
  audio.volume=0.37;
  audio.muted=true;
  const original=audio.preload;
  audio.preload=async function(){
    await original.call(this);
    this.volume=1;
    this.muted=false;
  };
  assert.equal(await player.toggleAccompaniment(),true);
  assert.equal(audio.volume,0.37);
  assert.equal(audio.muted,true);
});

test('ended snapshot never resumes when no newer play intent exists',async()=>{
  const {audio,controller,player}=await makeIntegrated();
  await controller.play();
  audio.ended=true;
  audio.paused=true;
  const sourceTransitionState=controller.sourceTransitionState;
  // Model an ended notification racing with source capture: the old logical
  // play state is stale, so restoration must fall back to snapshot.ended.
  controller.sourceTransitionState=token=>{
    const state=sourceTransitionState(token);
    return state ? {...state,userPlaying:null} : state;
  };
  assert.equal(await player.toggleAccompaniment(),true);
  assert.equal(audio.paused,true);
});

test('real controller effective position clamps a shorter source before player rebuilds loop',async()=>{
  const {audio,controller,player,loops}=await makeIntegrated({accompanimentDuration:8});
  audio.currentTime=15;
  await player.toggleLineLoop();
  const switched=await player.toggleAccompaniment();
  assert.equal(switched,true);
  assert.equal(audio.src,'/audio/a?source=accompaniment');
  assert.equal(audio.currentTime,8);
  assert.equal(controller.playbackContext().time,8);
  assert.equal(controller.playbackContext().duration,8);
  assert.equal(loops.at(-1)[0],'/audio/a?source=accompaniment');
  assert.equal(loops.at(-1)[3],8);
});

test('real controller applyLatest reruns after intent revision changes mid-apply',async()=>{
  const {controller,player,applyGate,transforms}=await makeIntegrated({deferApplyTransform:true});
  const switching=player.toggleAccompaniment();
  await Promise.resolve();
  controller.recordUserIntent({rate:0.8,key:1});
  applyGate.resolve();
  assert.equal(await switching,true);
  assert.ok(transforms.some(([rate,key])=>rate===0.8 && key===1));
});

test('real native-style source reset reapplies the saved rate and key',async()=>{
  const {audio,player,transforms}=await makeIntegrated();
  await player.applySpeed(0.8);
  await player.applyKey(-2);
  transforms.length=0;
  assert.equal(audio.playbackRate,0.8);
  assert.equal(audio.key,-2);
  assert.equal(await player.toggleAccompaniment(),true);
  assert.equal(audio.playbackRate,0.8);
  assert.equal(audio.key,-2);
  assert.ok(transforms.some(([rate,key])=>rate===0.8&&key===-2));
});

test('failed seek reconciles the internal pause to the latest play intent',async()=>{
  const {audio,controller}=await makeIntegrated();
  await controller.play();
  audio.seek=async()=>{throw new Error('seek failed');};
  assert.equal(await controller.seekSong(7),false);
  assert.equal(controller.isPlayingIntent(),true);
  assert.equal(audio.paused,false);
});

test('native ended and error states correct the logical playback intent',async()=>{
  const {audio,controller}=await makeIntegrated();
  await controller.play();
  audio.ended=true;audio.paused=true;
  controller.syncNativePlaybackIntent('ended');
  assert.equal(controller.isPlayingIntent(),false);
  await controller.play();
  audio.ended=false;audio.paused=true;
  controller.syncNativePlaybackIntent('error');
  assert.equal(controller.isPlayingIntent(),false);
});

test('continuous intent churn beyond 32 updates coalesces to the last stable state',async()=>{
  const {audio,controller,player,transforms}=await makeIntegrated();
  await player.applySpeed(0.8);
  transforms.length=0;
  let churn=40;
  controller.setTransform=async(rate,key)=>{
    transforms.push([rate,key]);
    audio.playbackRate=rate;audio.key=key;
    if(churn>0){
      churn--;
      controller.recordUserIntent({rate:rate===0.8?1:0.8,key});
    }
    return {};
  };
  assert.equal(await player.toggleAccompaniment(),true);
  assert.equal(churn,0);
  assert.ok(transforms.length>32);
  assert.equal(audio.playbackRate,player.rate());
  assert.equal(audio.playbackRate,0.8);
});

test('canceling vocals job retries once and then activates requested accompaniment',async()=>{
  const {audio,player,messages,accompanimentViews}=await makeIntegrated();
  let state={cache:'none',known:true,job:'canceling',capability:{state:'available'}};
  const requests=[];
  player.setAccompanimentPort({
    getState:()=>state,
    request:(uid,onTerminal)=>{
      requests.push({uid,onTerminal});
      return {state:requests.length===1?'canceling':'queued',jobId:`job${requests.length}`};
    },
  });

  assert.equal(await player.toggleAccompaniment(),true);
  assert.equal(accompanimentViews.at(-1).intent,true);
  assert.match(messages.at(-1),/正在取消.*自动重新开始/);
  assert.equal(requests.length,1);

  requests[0].onTerminal({uid:'a',jobId:'job1',state:'canceled',retryable:true,userCanceled:false});
  assert.equal(requests.length,2);
  requests[1].onTerminal({uid:'a',jobId:'job1',state:'done',result:{has_vocals:true}});
  await tick();
  assert.equal(audio.src,'/audio/a'); // stale completion for the first job is ignored
  requests[1].onTerminal({uid:'a',jobId:'job2',state:'done',result:{has_vocals:true}});
  await tick();
  assert.equal(audio.src,'/audio/a?source=accompaniment');
  assert.equal(requests.length,2);
});

test('user-canceled accompaniment job does not retry or leave toggle armed',async()=>{
  const {player,messages,accompanimentViews}=await makeIntegrated();
  let callback;
  let requests=0;
  player.setAccompanimentPort({
    getState:()=>({cache:'none',known:true,job:'canceling',capability:{state:'available'}}),
    request:(_uid,onTerminal)=>{ requests++; callback=onTerminal; return {state:'canceling',jobId:'job1'}; },
  });
  assert.equal(await player.toggleAccompaniment(),true);
  callback({uid:'a',jobId:'job1',state:'canceled',retryable:false,userCanceled:true});
  assert.equal(requests,1);
  assert.equal(accompanimentViews.at(-1).intent,false);
  assert.match(messages[0],/正在取消.*自动重新开始/);
  assert.equal(messages.length,1);
});

test('unavailable capability still permits disabling active accompaniment',async()=>{
  const {audio,player}=await makeIntegrated();
  assert.equal(await player.toggleAccompaniment(),true);
  assert.equal(audio.src,'/audio/a?source=accompaniment');
  player.setAccompanimentPort({getState:()=>({cache:'ready',known:true,
    capability:{state:'unavailable'},job:'none'})});
  assert.equal(await player.toggleAccompaniment(),true);
  assert.equal(audio.src,'/audio/a');
});

test('availability update during transition finish sees the atomically committed source',async()=>{
  const {audio,controller,player,accompanimentViews}=await makeIntegrated();
  const end=controller.endSourceTransition.bind(controller);
  controller.endSourceTransition=(...args)=>{
    const result=end(...args);
    player.setAccompanimentPort({getState:()=>({cache:'ready',known:true,
      capability:{state:'unavailable'},job:'none'})});
    return result;
  };
  assert.equal(await player.toggleAccompaniment(),true);
  assert.equal(audio.src,'/audio/a?source=accompaniment');
  const latest=accompanimentViews.at(-1);
  assert.equal(latest.intent,true);
  assert.equal(latest.active,true);
  assert.equal(latest.available,false);
});
