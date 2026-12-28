const assert = require('node:assert/strict');
const test = require('node:test');
const vm = require('node:vm');
const {loadModule} = require('./helpers/frontend.cjs');

async function fixture({source='mix', fetches, job, afterJob, navItems=[], selfPlaying=false, currentTime=3, duration=12}={}) {
  const context = vm.createContext({Date, setTimeout, clearTimeout, console});
  const module = await loadModule(context, 'waveform.js');
  const calls=[];
  const noop = () => {};
  const cx = new Proxy({}, {get:(_t, key) => (...args)=>calls.push([key,...args]), set:()=>true});
  const canvasEvents={};
  const canvas = {style:{}, getContext:()=>cx, getBoundingClientRect:()=>({left:0,width:500}),
    addEventListener:(name,fn)=>{canvasEvents[name]=fn;}};
  const elements = new Map([['wave', canvas]]);
  const element = id => {
    if(!elements.has(id)) elements.set(id, {textContent:'', classList:{toggle:noop}, onclick:null});
    return elements.get(id);
  };
  const dom = {getElementById:element, querySelectorAll:()=>[], createCanvas:()=>({width:0,height:0,getContext:()=>cx}), onResize:noop};
  let uid='u1', generation=0, currentSource=source, offsetValue=0;
  const offsetSaves=[], highlighted=[], offsetSyncs=[];
  const view = {songUid:()=>uid, songDuration:()=>12, offset:()=>offsetValue, activeRowTime:()=>0,
    navItems:()=>navItems, selectRow:noop, waveSource:()=>currentSource};
  const requests = {begin:()=>++generation, isCurrent:seq=>seq===generation};
  const got=[], seeks=[];
  const playback={isSelfPlaying:()=>selfPlaying,currentSongTime:()=>currentTime,duration:()=>duration,
    seekPlayback:time=>seeks.push(time)};
  const offset={canEdit:()=>true,set:value=>{offsetValue=value;},syncModes:()=>offsetSyncs.push(1),
    highlightAt:time=>highlighted.push(time),save:(id,value)=>{offsetSaves.push([id,value]);return {ok:true};}};
  const waveform = module.createWaveform({dom, view, playback, offset,
    requests, settings:{timeout_s:1, poll_ms:1},
    fetchWave:async (id, src, key)=>{got.push(['get',id,src,key]); return fetches.shift();},
    createWaveJob:async (id, src)=>{got.push(['create',id,src]); const result=await job; afterJob?.(); return result;},
    getWaveJob:async id=>{got.push(['poll',id]); return {id,state:'done',result:{uid:'u1',key:'k1',source:'vocals'}};},
    ui:{fmt:x=>String(x), themeColor:name=>{calls.push(['themeColor',name]); return name==='--c'?'#c8843f':'';}, inlineEdit:noop, paintTicks:noop, done:noop},
  });
  waveform.init();
  return {waveform, got, calls, elements, canvasEvents, seeks, offsetSaves, highlighted, offsetSyncs,
    setSelfPlaying:value=>{selfPlaying=value;}, setUid:v=>{uid=v;}, setSource:v=>{currentSource=v;}};
}

test('wave draws a continuous filled envelope instead of periodic peak ticks', async()=>{
  const f=await fixture({source:'mix', fetches:[{duration:1,step:.005,
    peaks:[[-.1,.1],[-.2,.2],[-.15,.3],[-.1,.2]],source:'mix'}]});
  await f.waveform.load();
  assert.equal(f.calls.filter(([name])=>name==='fill').length, 1);
  assert.equal(f.calls.filter(([name])=>name==='stroke').length, 1); // playback cursor only
  assert.equal(f.calls.filter(([name])=>name==='moveTo').length, 2); // envelope + cursor
});

test('wave click and step use the player seekPlayback port while playing',async()=>{
  const f=await fixture({source:'mix',selfPlaying:true,currentTime:7,duration:12,
    fetches:[{duration:12,step:.02,peaks:[],source:'mix'}]});
  await f.waveform.load();
  f.canvasEvents.click({button:0,clientX:250});
  f.elements.get('jumpback').onclick();
  assert.deepEqual(f.seeks,[7,2]);
});

test('wave applyOffset uses the offset owner and persists rounded seconds',async()=>{
  const f=await fixture({source:'mix',selfPlaying:true,currentTime:4,duration:12,
    fetches:[{duration:12,step:.02,peaks:[],source:'mix'}]});
  await f.waveform.load();
  await f.waveform.applyOffset(1.236);
  assert.equal(f.elements.get('offval').textContent,'1.24s');
  assert.deepEqual(f.offsetSaves,[['u1',1.24]]);
  assert.deepEqual(f.highlighted,[4]);
  assert.equal(f.offsetSyncs.length,1);
});

test('wave applyOffset does not highlight the viewed song while another song is playing',async()=>{
  const f=await fixture({source:'mix',selfPlaying:false,currentTime:4,duration:12,
    fetches:[{duration:12,step:.02,peaks:[],source:'mix'}]});
  await f.waveform.load();
  const result=await f.waveform.applyOffset(0.5);
  assert.deepEqual(result,{ok:true});
  assert.deepEqual(f.offsetSaves,[['u1',0.5]]);
  assert.deepEqual(f.highlighted,[]);
});

test('wave applyOffset without a loaded song returns null and does not save',async()=>{
  const f=await fixture({source:'mix',selfPlaying:true,currentTime:4,duration:12,
    fetches:[{duration:12,step:.02,peaks:[],source:'mix'}]});
  await f.waveform.load();
  f.setUid(null);
  const result=await f.waveform.applyOffset(0.5);
  assert.equal(result,null);
  assert.deepEqual(f.offsetSaves,[]);
});

test('wave overlays lyric sentence dividers at their actual timestamps', async()=>{
  const f=await fixture({source:'mix', navItems:[{i:0,t:.25},{i:1,t:.75}],
    fetches:[{duration:1,step:.005,peaks:[[-.1,.1],[-.2,.2]],source:'mix'}]});
  await f.waveform.load();
  const marks=f.calls.filter(([name])=>name==='moveTo').map(([,x])=>x);
  assert.ok(marks.includes(125.5));
  assert.ok(marks.includes(375.5));
  assert.equal(f.calls.filter(([name])=>name==='stroke').length, 2); // sentence dividers + playhead
  assert.ok(f.calls.some(([name,color])=>name==='themeColor' && color==='--c'));
});

test('wave miss creates a job and rereads with returned key and actual source', async()=>{
  const f=await fixture({source:'mix', fetches:[{pending:true,source:'mix'},{duration:12,step:.02,peaks:[],source:'vocals'}],
    job:Promise.resolve({id:'wave1',state:'queued'})});
  await f.waveform.load();
  assert.deepEqual(f.got.map(x=>x[0]), ['get','create','poll','get']);
  assert.deepEqual(f.got[3], ['get','u1','vocals','k1']);
  assert.equal(f.waveform.hasData(), true);
});

test('stale view leaves shared waveform job running and ignores its result', async()=>{
  let resolveJob;
  const job=new Promise(resolve=>{resolveJob=resolve;});
  let setUid;
  const f=await fixture({source:'mix', fetches:[{pending:true,source:'mix'}], job,
    afterJob:()=>setUid('u2')});
  setUid=f.setUid;
  const loading=f.waveform.load();
  await new Promise(resolve=>setImmediate(resolve));
  resolveJob({id:'shared',state:'queued'});
  await loading;
  assert.equal(f.got.some(x=>x[0]==='poll'), false);
  assert.equal(f.got.some(x=>x[0]==='cancel'), false);
  assert.equal(f.waveform.hasData(), false);
});

test('waveform reloads when the audio source changes without a force flag',async()=>{
  const f=await fixture({source:'mix',fetches:[
    {duration:12,step:.02,peaks:[],source:'mix'},
    {duration:12,step:.02,peaks:[],source:'vocals'},
  ]});
  await f.waveform.load();
  assert.deepEqual(f.got.at(-1),['get','u1','mix',undefined]);
  f.setSource('vocals');
  await f.waveform.load();
  assert.deepEqual(f.got.at(-1),['get','u1','vocals',undefined]);
  assert.equal(f.waveform.hasData(),true);
});

test('waveform source sync supersedes an in-flight mix load',async()=>{
  let resolveMix;
  const mixPromise=new Promise(resolve=>{resolveMix=resolve;});
  const vocals={duration:12,step:.02,peaks:[],source:'vocals'};
  const f=await fixture({source:'mix',fetches:[mixPromise,vocals]});
  const loading=f.waveform.load();
  await new Promise(resolve=>setImmediate(resolve));
  f.setSource('vocals');
  const syncing=f.waveform.syncSource();
  resolveMix({duration:12,step:.02,peaks:[],source:'mix'});
  await Promise.all([loading,syncing]);
  assert.equal(f.waveform.hasData(),true);
  assert.equal(f.got.filter(([kind])=>kind==='get').at(-1)[2],'vocals');
});

test('clear invalidates a pending waveform result before leaving LRC',async()=>{
  let resolveMix;
  const pending=new Promise(resolve=>{resolveMix=resolve;});
  const f=await fixture({source:'mix',fetches:[pending]});
  const loading=f.waveform.load();
  await new Promise(resolve=>setImmediate(resolve));
  f.waveform.clear();
  resolveMix({duration:12,step:.02,peaks:[],source:'mix'});
  await loading;
  assert.equal(f.waveform.hasData(),false);
});
