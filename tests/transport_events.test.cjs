const assert = require('node:assert/strict');
const test = require('node:test');
const vm = require('node:vm');
const {loadModule} = require('./helpers/frontend.cjs');

test('transport back/fwd controls call player-relative seek after binding', async()=>{
  const elements=new Map();
  const make=()=>({onclick:null,oninput:null,addEventListener(){},classList:{},contains(){return false;}});
  for(const id of ['seek','play2','back10','fwd10','volume','mute','rate','keypick','speedpick']) elements.set(id,make());
  const document={getElementById:id=>elements.get(id),addEventListener(){},querySelector(){return null;}};
  const audio={addEventListener(){}};
  const {createTransportEvents}=await loadModule(vm.createContext({document}), 'playback/transport-events.js');
  const relative=[];
  const player={playingUid:()=> 'a',playingItem:()=>({uid:'a'}),rate:()=>1,playMode:()=> 'list',idxAt(){},highlight(){},commitAudio(){},playFromStart(){},
    togglePlayPause(){},syncPlayBtn(){},paintTransport(){},paintTicks(){},seekToClientX(){},seekPlayback(){},seekBy:delta=>relative.push(delta),closeValueMenu(){},
    applySpeed(){},openKeyPicker(){},openSpeedPicker(){},setKeyUI(){},setSpeedUI(){},stepPlaying(){},stepSong(){},toggleLineLoop(){}};
  const transport=createTransportEvents({audio,controller:{setVolume(){},setMuted(){},toggleMuted(){}},player,
    viewedSong:()=>({uid:'a'}),readerLines:()=>[],viewMode:()=>'normal',currentLine:()=>-1,resetReaderScroll(){},waveformHasData:()=>false,drawWave(){},done(){}});
  transport.bindTransport();
  elements.get('back10').onclick();
  elements.get('fwd10').onclick();
  assert.deepEqual(relative,[-10,10]);
});

async function endedFixture(){
  const elements=new Map();
  const make=id=>({id,onclick:null,oninput:null,onchange:null,value:'1',disabled:false,textContent:'',
    addEventListener(){},dispatchEvent(){},classList:{toggle(){},contains(){return false}},contains(){return false}});
  const document={getElementById:id=>{
    if(!elements.has(id)) elements.set(id,make(id));
    return elements.get(id);
  },addEventListener(){},querySelector(){return null;}};
  const handlers={};
  const audio={src:'/audio/a',paused:false,ended:false,duration:10,playbackRate:1,
    addEventListener(type,fn){(handlers[type]||=[]).push(fn);}};
  const scheduled=[], syncs=[], steps=[], metadata=[], refreshes=[], reconciles=[];
  let uid='a', generation=1;
  const player={playingUid:()=>uid,sourceGeneration:()=>generation,playingItem:()=>({uid}),
    rate:()=>1,playMode:()=> 'list',idxAt(){},highlight(){},commitAudio(){},playFromStart(){},
    togglePlayPause(){},syncPlayBtn(){},paintTransport(){},paintTicks(){},
    refreshPlayingTimeline:options=>refreshes.push(options),reconcileLoop:()=>reconciles.push(1),
    seekToClientX(){},seekPlayback(){},seekBy(){},closeValueMenu(){},
    applySpeed(){},openKeyPicker(){},openSpeedPicker(){},setKeyUI(){},setSpeedUI(){},
    stepPlaying(){},stepSong:direction=>steps.push(direction),toggleLineLoop(){}};
  const controller={syncNativePlaybackIntent:reason=>syncs.push(reason),setVolume(){},setMuted(){},
    toggleMuted(){},play(){},pause(){},toggle(){},
    markSourceMetadata:(generation,duration)=>metadata.push([generation,duration])};
  const {createTransportEvents}=await loadModule(vm.createContext({document}),'playback/transport-events.js');
  const transport=createTransportEvents({audio,controller,player,viewedSong:()=>({uid}),
    readerLines:()=>[],viewMode:()=> 'normal',currentLine:()=>-1,resetReaderScroll(){},
    waveformHasData:()=>false,drawWave(){},done(){},schedule:fn=>scheduled.push(fn)});
  transport.bindTransport();
  transport.bindEvents();
  return {audio,handlers,scheduled,syncs,steps,metadata,refreshes,reconciles,
    setGeneration:value=>{generation=value;}};
}

test('native metadata emits are handled once with source generation and timeline reconcile', async()=>{
  const f=await endedFixture();
  const emit=type=>{
    (f.handlers[type]||[]).forEach(fn=>fn());
    const handler=f.audio['on'+type];
    if(typeof handler==='function') handler();
  };
  emit('loadedmetadata');
  assert.deepEqual(f.metadata,[[1,10]]);
  assert.equal(f.refreshes.length,1);
  assert.equal(f.refreshes[0].uid,'a');
  assert.equal(f.refreshes[0].reason,'loadedmetadata');
  assert.equal(f.reconciles.length,1);
  emit('durationchange');
  assert.deepEqual(f.metadata,[[1,10],[1,10]]);
  assert.equal(f.refreshes.length,2);
  assert.equal(f.refreshes.at(-1).reason,'durationchange');
  assert.equal(f.reconciles.length,2);
});

test('ended callback is ignored after the playing source or generation changes', async()=>{
  const staleGeneration=await endedFixture();
  staleGeneration.handlers.ended.forEach(fn=>fn());
  staleGeneration.setGeneration(2);
  await staleGeneration.scheduled[0]();
  assert.deepEqual(staleGeneration.steps,[]);

  const staleSource=await endedFixture();
  staleSource.handlers.ended.forEach(fn=>fn());
  staleSource.audio.src='/audio/a?source=accompaniment';
  await staleSource.scheduled[0]();
  assert.deepEqual(staleSource.steps,[]);

  const current=await endedFixture();
  current.handlers.ended.forEach(fn=>fn());
  await current.scheduled[0]();
  assert.deepEqual(current.steps,[1]);
  assert.deepEqual(current.syncs,['ended']);
});
