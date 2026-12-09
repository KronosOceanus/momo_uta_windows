const assert = require('node:assert/strict');
const test = require('node:test');
const vm = require('node:vm');
const {loadModule} = require('./helpers/frontend.cjs');

async function fixture({source='mix', fetches, job, afterJob, navItems=[]}={}) {
  const context = vm.createContext({Date, setTimeout, clearTimeout, console});
  const module = await loadModule(context, 'waveform.js');
  const calls=[];
  const noop = () => {};
  const cx = new Proxy({}, {get:(_t, key) => (...args)=>calls.push([key,...args]), set:()=>true});
  const canvas = {style:{}, getContext:()=>cx, getBoundingClientRect:()=>({width:500}), addEventListener:noop};
  const elements = new Map([['wave', canvas]]);
  const element = id => {
    if(!elements.has(id)) elements.set(id, {textContent:'', classList:{toggle:noop}, onclick:null});
    return elements.get(id);
  };
  const dom = {getElementById:element, querySelectorAll:()=>[], createCanvas:()=>({width:0,height:0,getContext:()=>cx}), onResize:noop};
  let uid='u1', generation=0;
  const view = {songUid:()=>uid, songDuration:()=>12, offset:()=>0, activeRowTime:()=>0,
    rowTimes:()=>[], navItems:()=>navItems, selectRow:noop, waveSource:()=>source};
  const requests = {begin:()=>++generation, isCurrent:seq=>seq===generation};
  const got=[];
  const waveform = module.createWaveform({dom, view, playback:{isSelfPlaying:()=>false}, offset:{canEdit:()=>false},
    requests, settings:{timeout_s:1, poll_ms:1},
    fetchWave:async (id, src, key)=>{got.push(['get',id,src,key]); return fetches.shift();},
    createWaveJob:async (id, src)=>{got.push(['create',id,src]); const result=await job; afterJob?.(); return result;},
    getWaveJob:async id=>{got.push(['poll',id]); return {id,state:'done',result:{uid:'u1',key:'k1',source:'vocals'}};},
    ui:{fmt:x=>String(x), themeColor:name=>{calls.push(['themeColor',name]); return name==='--c'?'#c8843f':'';}, inlineEdit:noop, paintTicks:noop, done:noop},
  });
  waveform.init();
  return {waveform, got, calls, elements, setUid:v=>{uid=v;}};
}

test('wave draws a continuous filled envelope instead of periodic peak ticks', async()=>{
  const f=await fixture({source:'mix', fetches:[{duration:1,step:.005,
    peaks:[[-.1,.1],[-.2,.2],[-.15,.3],[-.1,.2]],source:'mix'}]});
  await f.waveform.load();
  assert.equal(f.calls.filter(([name])=>name==='fill').length, 1);
  assert.equal(f.calls.filter(([name])=>name==='stroke').length, 1); // playback cursor only
  assert.equal(f.calls.filter(([name])=>name==='moveTo').length, 2); // envelope + cursor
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
