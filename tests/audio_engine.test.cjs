const assert = require('node:assert/strict');
const vm = require('node:vm');
const test = require('node:test');
const {loadModule} = require('./helpers/frontend.cjs');

async function makeNativeEngine(fetchImpl, timers = {}) {
  const calls = [];
  const intervals = [];
  const timeouts = [];
  let now = 0;
  let ipcSeq = 0;
  let loadId = null, playing = false;
  const advanceClock = ms => { now += ms; };
  const {createNativeAudio} = await loadModule(vm.createContext({}), 'playback/native-audio.js');
  const engine = createNativeAudio({
    authHeaders: headers => ({...headers, 'X-Momo-Token': 't'}),
    now: () => now,
    fetch: fetchImpl || (async (path, opts) => {
      const body = JSON.parse(opts.body);
      calls.push({path, method: opts.method, body, headers: opts.headers});
      if (body.action === 'events') return {ok: true, json: async () => ({
        ok: true, epoch: 'e1', reset: false, cursor: ipcSeq, events: []
      })};
      const seq = ++ipcSeq;
      if (body.action === 'load') loadId = seq;
      if (body.action === 'play') playing = true;
      if (body.action === 'load' || body.action === 'pause') playing = false;
      return {ok: true, json: async () => ({
        ok: true, ipc: {v: 1, epoch: 'e1', seq, load_id: loadId},
        state: playing ? 'playing' : 'paused',
        current: body.action === 'seek' ? body.seconds : 0,
        ...(body.action === 'transform' ? {rate: body.rate, pitch: body.key*100} : {}),
        duration: 10, ended: false
      })};
    }),
    setInterval(fn, ms) { const entry={fn,ms,id:intervals.length+1,active:true}; intervals.push(entry); return entry.id; },
    clearInterval(id) { const entry=intervals.find(x=>x.id===id); if(entry) entry.active=false; },
    setTimeout(fn, ms) { const entry={fn,ms,id:timeouts.length+1,active:true}; timeouts.push(entry); return entry.id; },
    clearTimeout(id) { const entry=timeouts.find(x=>x.id===id); if(entry) entry.active=false; },
    ...timers,
  });
  return {engine, calls, advanceClock, intervals, timeouts};
}

test('native audio facade loads through the Python bridge', async () => {
  const {engine, calls} = await makeNativeEngine();
  assert.equal(engine.isNative, true);
  engine.src = '/audio/abc';
  await engine.preload();
  assert.equal(calls[0].path, '/api/native_audio');
  assert.equal(calls[0].method, 'POST');
  assert.deepEqual(calls[0].body, {action: 'load', src: '/audio/abc'});
  assert.deepEqual(calls[0].headers, {'Content-Type': 'application/json', 'X-Momo-Token': 't'});
  assert.equal(engine.duration, 10);
  assert.equal(engine.readyState, 4);
});

test('native audio facade queues seek and play in order', async () => {
  const {engine, calls} = await makeNativeEngine();
  engine.src = '/audio/abc';
  await engine.preload();
  engine.currentTime = 3;
  await engine._chain;
  assert.equal(engine.currentTime, 3);
  await engine.play();
  assert.deepEqual(calls.slice(1).map(c => c.body.action), ['seek', 'play']);
});

test('native audio facade interpolates currentTime while playing', async () => {
  const {engine, advanceClock} = await makeNativeEngine();
  engine._duration = 10; engine._current = 1; engine._playing = true;
  engine._clockAt = engine._now();
  advanceClock(500);
  assert.equal(engine.currentTime, 1.5);
  engine._playing = false;
  assert.equal(engine.currentTime, 1);
});

test('native audio drops a queued load after the source changes', async () => {
  const {engine, calls} = await makeNativeEngine();
  engine.src = '/audio/A';
  const stale = engine.preload();
  engine.src = '/audio/B';
  await stale;
  assert.equal(calls.length, 0);
  await engine.preload();
  assert.equal(calls[0].body.src, '/audio/B');
});

test('native audio pause invalidates a pending play', async () => {
  let release;
  const calls = [];
  const {engine} = await makeNativeEngine(async (path, opts) => {
    const body = JSON.parse(opts.body);
    calls.push({body});
    if (body.action === 'load') await new Promise(resolve => { release = resolve; });
    return {ok: true, json: async () => ({
      ok: true, ipc: {v: 1, epoch: 'e1', seq: calls.length, load_id: 1},
      state: 'paused', current: 0, duration: 10, ended: false
    })};
  });
  engine.src = '/audio/A';
  const playing = engine.play();
  await Promise.resolve();
  const pausing = engine.pause();
  release();
  await Promise.all([playing, pausing]);
  assert.ok(!calls.some(c => c.body.action === 'play'));
  assert.ok(calls.some(c => c.body.action === 'pause'));
});

test('native audio emits error for a missing helper', async () => {
  const {engine} = await makeNativeEngine(async () => ({
    ok: false, json: async () => ({ok: false, error: 'helper missing', kind: 'helper_missing'})
  }));
  let errors = 0;
  engine.addEventListener('error', () => { errors++; });
  engine.src = '/audio/A';
  await engine.preload().catch(() => {});
  assert.equal(errors, 1);
  assert.equal(engine.lastError, 'helper missing');
});

test('native audio retries the same failed URL and stays paused at its confirmed position', async () => {
  let loads=0,loadId=0;
  const calls=[];
  const {engine}=await makeNativeEngine(async (_path,opts)=>{
    const body=JSON.parse(opts.body); calls.push(body);
    if(body.action==='load'){
      loads++;
      if(loads===1) return {ok:false,json:async()=>({ok:false,error:'first load failed',kind:'helper_missing'})};
      loadId++;
    }
    const seq=calls.length;
    return {ok:true,json:async()=>({ok:true,ipc:{v:1,epoch:'e1',seq,load_id:loadId},
      state:'paused',current:body.action==='seek'?body.seconds:0,duration:12,ended:false})};
  });
  engine.src='/audio/retry';
  await engine.preload().catch(()=>{});
  engine._current=4;
  assert.equal(engine._failed,true);
  assert.equal(await engine.retry(),true,engine.lastError);
  assert.equal(engine.src,'/audio/retry');
  assert.equal(engine.lastError,'');
  assert.equal(engine.paused,true);
  assert.deepEqual(calls.map(call=>call.action),['load','load','seek']);
  assert.equal(calls[1].src,'/audio/retry');
  assert.equal(calls[2].seconds,4);
});

test('native audio retry failure remains failed and a changed source supersedes retry', async () => {
  const {engine}=await makeNativeEngine(async()=>({ok:false,
    json:async()=>({ok:false,error:'helper missing',kind:'helper_missing'})}));
  engine.src='/audio/retry';
  await engine.preload().catch(()=>{});
  assert.equal(await engine.retry(),false);
  assert.equal(engine._failed,true);
  engine.src='/audio/new';
  assert.equal(engine._failed,false);
});

test('a source change during same-URL retry invalidates its late load completion', async () => {
  let loads=0,release;
  const {engine}=await makeNativeEngine(async (_path,opts)=>{
    const body=JSON.parse(opts.body);
    if(body.action==='load' && ++loads===1)
      return {ok:false,json:async()=>({ok:false,error:'first load failed',kind:'helper_missing'})};
    if(body.action==='load' && loads===2)
      await new Promise(resolve=>{release=resolve;});
    return {ok:true,json:async()=>({ok:true,ipc:{v:1,epoch:'e1',seq:loads+1,load_id:loads},
      state:'paused',current:0,duration:8,ended:false})};
  });
  engine.src='/audio/retry';
  await engine.preload().catch(()=>{});
  const retrying=engine.retry();
  await new Promise(resolve=>setImmediate(resolve));
  engine.src='/audio/new';
  release();
  assert.equal(await retrying,false);
  assert.equal(engine.src,'/audio/new');
  assert.equal(engine._failed,false);
});

test('native audio recovers once by reloading, seeking, and resuming', async () => {
  const {engine, calls} = await makeNativeEngine();
  engine.src = '/audio/A';
  await engine.preload();
  await engine.play();
  engine._current = 3;
  calls.length = 0;
  const ok = await engine._recover({code: 'helper_dead'});
  assert.equal(ok, true);
  assert.deepEqual(calls.map(c => c.body.action), ['load', 'seek', 'play']);
  assert.equal(calls[0].body.src, '/audio/A');
  assert.ok(calls[1].body.seconds >= 0);
});

test('native audio restores mute or reduced gain before helper recovery resumes', async () => {
  for(const muted of [true,false]){
    const {engine,calls}=await makeNativeEngine();
    engine.src='/audio/A'; await engine.play();
    engine.volume=0.25;
    engine.muted=muted;
    await engine._chain;
    calls.length=0;
    assert.equal(await engine._recover({code:'helper_dead'}),true);
    assert.deepEqual(calls.map(({body})=>body.action),['load','volume','seek','play']);
    assert.equal(calls[1].body.value,muted?0:0.25);
    assert.equal(engine.muted,muted);
    assert.equal(engine.volume,0.25);
  }
});

test('native audio refuses to resume when helper gain cannot be restored', async () => {
  const actions=[];
  let recovering=false;
  const {engine}=await makeNativeEngine(async (path,opts)=>{
    const {action}=JSON.parse(opts.body); actions.push(action);
    if(recovering && action==='volume') return {ok:false,status:503,json:async()=>({})};
    return {ok:true,json:async()=>({ok:true,ipc:{v:1,epoch:'e1',seq:actions.length,load_id:1},
      state:action==='play'||action==='volume'?'playing':'paused',current:0,duration:10,ended:false})};
  });
  engine.src='/audio/A'; await engine.play();
  engine.muted=true;
  await engine._chain;
  recovering=true;
  assert.equal(await engine._recover({code:'helper_dead'}),false);
  assert.deepEqual(actions.slice(-2),['load','volume']);
  assert.equal(engine.paused,true);
});

test('native audio freezes interpolation and resyncs after visibility changes', async () => {
  const {engine, calls, advanceClock} = await makeNativeEngine();
  engine.src = '/audio/A';
  await engine.preload();
  await engine.play();
  engine._current = 3;
  calls.length = 0;
  engine.freeze();
  const held = engine.currentTime;
  advanceClock(20);
  assert.equal(engine.currentTime, held);
  await engine.resync();
  assert.equal(engine._stale, false);
  assert.equal(calls[0].body.action, 'status');
});

test('native audio sends rate and pitch through the transform command', async () => {
  const {engine, calls} = await makeNativeEngine();
  engine.src = '/audio/A';
  await engine.preload();
  await engine.setTransform(0.8, -2);
  const last = calls[calls.length - 1].body;
  assert.equal(last.action, 'transform');
  assert.equal(last.rate, 0.8);
  assert.equal(last.key, -2);
  assert.equal(engine.playbackRate, 0.8);
});

test('native audio sends loop and clear_loop commands', async () => {
  const {engine, calls} = await makeNativeEngine();
  engine.src = '/audio/A';
  await engine.preload();
  assert.equal(engine.loop, false);
  await engine.setLoop(2, 4);
  assert.deepEqual([engine.loop, engine.loopStart, engine.loopEnd], [true, 2, 4]);
  assert.equal(calls[calls.length - 1].body.action, 'loop');
  assert.equal(calls[calls.length - 1].body.start, 2);
  assert.equal(calls[calls.length - 1].body.end, 4);
  assert.equal(calls[calls.length - 1].body.from, 2);
  await engine.clearLoop();
  assert.deepEqual([engine.loop, engine.loopStart, engine.loopEnd], [false, 0, 0]);
  assert.equal(calls[calls.length - 1].body.action, 'clear_loop');
});

test('native audio reapplies transform and loop after reload', async () => {
  const {engine, calls} = await makeNativeEngine();
  engine.src = '/audio/A';
  await engine.preload();
  await engine.setTransform(0.8, -2);
  await engine.setLoop(2, 4);
  calls.length = 0;
  engine._ready = 0;
  await engine.preload();
  const actions = calls.map(c => c.body.action);
  assert.deepEqual(actions.slice(0, 3), ['load', 'transform', 'loop']);
  assert.equal(calls[1].body.rate, 0.8);
  assert.equal(calls[1].body.key, -2);
  assert.equal(calls[2].body.start, 2);
  assert.equal(calls[2].body.end, 4);
});

test('native audio recovery reapplies transform and loop', async () => {
  const {engine, calls} = await makeNativeEngine();
  engine.src = '/audio/A';
  await engine.preload();
  await engine.setTransform(0.8, -2);
  await engine.setLoop(2, 4);
  await engine.play();
  engine._current = 3;
  calls.length = 0;
  const ok = await engine._recover({code: 'helper_dead'});
  assert.equal(ok, true);
  const actions = calls.map(c => c.body.action);
  assert.ok(actions.includes('transform'));
  assert.ok(actions.lastIndexOf('loop') > actions.indexOf('seek'));
  assert.equal(calls.filter(c => c.body.action === 'loop').at(-1).body.from, 3);
  assert.equal(actions[actions.length - 1], 'play');
});

test('native audio surfaces seek helper failures', async () => {
  const calls = [];
  const {engine} = await makeNativeEngine(async (path, opts) => {
    const body = JSON.parse(opts.body);
    calls.push(body);
    if (body.action === 'seek') {
      return {ok: false, json: async () => ({ok: false, error: 'dead', kind: 'helper_dead'})};
    }
    return {ok: true, json: async () => ({
      ok: true, ipc: {v: 1, epoch: 'e1', seq: 2, load_id: 1},
      state: 'paused', current: 0, duration: 10, ended: false
    })};
  });
  engine.src = '/audio/A';
  await engine.preload();
  let errors = 0;
  engine.addEventListener('error', () => errors++);
  await assert.rejects(engine.seek(3));
  assert.equal(errors, 1);
  assert.equal(engine.lastError, 'dead');
});

test('native audio surfaces a stopped output engine', async () => {
  const {engine} = await makeNativeEngine();
  let errors = 0;
  engine.addEventListener('error', () => errors++);
  engine._playing = true;
  engine._eventLoad={epoch:'e1',id:1,replySeq:1};
  engine._apply({ipc:{v:1,epoch:'e1',seq:2,load_id:1},
    state:'playing',engine:false,current:1,duration:10,ended:false});
  assert.equal(engine.paused, true);
  assert.equal(errors, 1);
  assert.match(engine.lastError, /音频输出/);
});

test('native audio request times out and releases the queue', async () => {
  let timeout;
  let requests = 0;
  const {engine} = await makeNativeEngine(() => {
    if (++requests === 1) return new Promise(() => {});
    return Promise.resolve({ok: true, json: async () => ({
      ok: true, ipc: {v: 1, epoch: 'e1', seq: 2, load_id: 1},
      state: 'paused', current: 0, duration: 10, ended: false
    })});
  }, {
    setTimeout(fn, ms) { assert.equal(ms, 5000); timeout = fn; return 1; },
    clearTimeout(id) { assert.equal(id, 1); timeout = null; },
  });
  engine.src = '/audio/A';
  const pending = engine.preload();
  await Promise.resolve();
  timeout();
  await assert.rejects(pending, {code: 'native_timeout'});
  assert.equal(timeout, null);
  await engine.preload();
  assert.equal(requests, 2);
  assert.equal(engine.readyState, 4);
});

test('native audio applies v1 event batches through the confirmed state reducer', async () => {
  const requests=[];
  const {engine,intervals}=await makeNativeEngine(async (path,opts)=>{
    const body=JSON.parse(opts.body); requests.push(body);
    if(body.action==='events') return {ok:true,json:async()=>({ok:true,epoch:'e1',reset:false,cursor:14,events:[
      {v:1,type:'event',seq:12,event:'current',load_id:1,current:7},
      {v:1,type:'event',seq:14,event:'ended',load_id:1,ended:true},
    ]})};
    const ipc=body.action==='load' ? {v:1,epoch:'e1',seq:10,load_id:1} : {v:1,epoch:'e1',seq:11,load_id:1};
    return {ok:true,json:async()=>({ok:true,ipc,state:'paused',current:2,duration:10,ended:false})};
  });
  let ended=0; engine.addEventListener('ended',()=>ended++);
  engine.src='/audio/A'; await engine.preload();
  const observer=intervals.find(x=>x.active && x.ms===250);
  assert.ok(observer);
  observer.fn(); await new Promise(resolve=>setImmediate(resolve));
  assert.equal(requests.at(-1).action,'events');
  assert.equal(requests.at(-1).after,10);
  assert.equal(engine.currentTime,10);
  assert.equal(engine.ended,true); assert.equal(ended,1);
  assert.equal(intervals.some(x=>x.active && x.ms===100),false);
});

for (const error of [-0.04, 0.04]) {
  test(`native audio keeps drawing time moving after seek with a ${error}s sample error`, async () => {
    const {engine, advanceClock} = await makeNativeEngine();
    engine._reduceState({state:'playing', duration:30, current:5, rate:1}, 1, 'reply', 'play');
    engine._reduceState({current:10}, 2, 'reply', 'seek');
    assert.equal(engine.currentTime, 10);
    advanceClock(200);
    const displayed = engine.currentTime;
    const sample = displayed + error;
    assert.equal(engine._reduceState({event:'current', current:sample}, 3, 'event', 'current'), true);
    assert.equal(engine.currentTime, displayed, 'the sample does not jump the visible position');
    for (let i=0; i<5; i++) {
      const before = engine.currentTime;
      advanceClock(16);
      const elapsed = engine.currentTime - before;
      assert.ok(elapsed > 0 && elapsed < 0.024, `the clock advanced ${elapsed}s in one frame`);
    }
    advanceClock(170);
    assert.ok(Math.abs(engine.currentTime - (sample + 0.25)) < 1e-9, 'the clock converges to the native anchor');
  });
}

test('native audio follows confirmed source time at slow and fast rates', async () => {
  const {engine,advanceClock}=await makeNativeEngine();
  engine._reduceState({state:'playing',current:10,rate:0.5,duration:100},1,'reply');
  let position=10, seq=1;
  for(const rate of [0.5,1.25]){
    engine._reduceState({current:position,rate},++seq,'reply','transform');
    for(let i=0;i<4;i++){
      advanceClock(250);
      position+=0.25*rate;
      assert.equal(engine.currentTime,position);
      engine._reduceState({event:'current',current:position,rate},++seq,'event');
    }
  }
  engine._reduceState({current:2},++seq,'reply','seek');
  advanceClock(200);
  assert.equal(engine.currentTime,2.25,'seek resets the display clock at the confirmed rate');
});

test('native audio permits backward time at an actual loop wrap', async () => {
  const {engine, advanceClock} = await makeNativeEngine();
  engine._playing=true;
  engine._loop=true;
  engine._loopStart=10;
  engine._loopEnd=12;
  engine._duration=30;
  engine._current=11.6;
  engine._clockAt=engine._now();
  advanceClock(200);
  engine._reduceState({event:'current',current:11.76},11,'event','current');
  advanceClock(210);
  assert.equal(engine._reduceState({event:'current',current:10.1},12,'event','current'),true);
  assert.equal(engine.currentTime,10.1);
  advanceClock(100);
  assert.ok(Math.abs(engine.currentTime-10.2)<1e-9);
});

test('native audio v1 confirms play pause and seek without 100ms polling', async () => {
  const requests=[];
  const {engine,intervals}=await makeNativeEngine(async (path,opts)=>{
    const body=JSON.parse(opts.body); requests.push(body);
    const seq={load:10,play:12,pause:14,seek:16,status:18}[body.action] || 20;
    const state=body.action==='play' ? 'playing' : 'paused';
    return {ok:true,json:async()=>({ok:true,ipc:{v:1,epoch:'e1',seq,load_id:1},
      state,current:body.action==='seek'?body.seconds:0,duration:10,ended:false})};
  });
  const seen=[];
  for(const name of ['play','playing','pause','seeked']) engine.addEventListener(name,()=>seen.push(name));
  engine.src='/audio/A'; await engine.preload();
  assert.equal(intervals.filter(x=>x.active && x.ms===100).length,0);
  await engine.play();
  await engine.pause();
  await engine.seek(4);
  assert.deepEqual(seen,['play','playing','pause','seeked']);
  assert.equal(engine.currentTime,4);
  assert.deepEqual(requests.map(x=>x.action),['load','play','pause','seek']);
});

test('native audio polls from the latest same-track reply sequence', async () => {
  const requests=[];
  const {engine,intervals}=await makeNativeEngine(async (path,opts)=>{
    const body=JSON.parse(opts.body); requests.push(body);
    return {ok:true,json:async()=>body.action==='events'
      ? {ok:true,epoch:'e1',reset:false,cursor:13,events:[]}
      : {ok:true,ipc:{v:1,epoch:'e1',seq:body.action==='load'?10:12,load_id:1},state:'paused',current:0,duration:10}};
  });
  engine.src='/audio/A'; await engine.preload();
  await engine._call('status',{});
  intervals.find(x=>x.active && x.ms===250).fn();
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(requests.at(-1).after,12);
});

test('native audio ignores old-load events and permits sequence gaps', async () => {
  let batches=0;
  const {engine,intervals}=await makeNativeEngine(async (path,opts)=>{
    const body=JSON.parse(opts.body);
    if(body.action==='events'){
      batches++;
      return {ok:true,json:async()=>({ok:true,epoch:'e1',reset:false,cursor:25,events:[
        {v:1,type:'event',seq:22,event:'current',load_id:77,current:9},
        {v:1,type:'event',seq:25,event:'state',load_id:2,state:'playing'},
      ]})};
    }
    return {ok:true,json:async()=>({ok:true,ipc:{v:1,epoch:'e1',seq:20,load_id:2},state:'paused',current:1,duration:10})};
  });
  engine.src='/audio/A'; await engine.preload();
  intervals.find(x=>x.active && x.ms===250).fn(); await new Promise(resolve=>setImmediate(resolve));
  assert.equal(batches,1);
  const observer=engine._eventObserver;
  assert.equal(observer.cursor,25); assert.equal(observer.lastEvent.event,'state');
});

test('native audio resyncs an event reset and reloads after the helper restarts', async () => {
  let epoch = 'e1';
  let seq = 0;
  const actions = [];
  const {engine, intervals} = await makeNativeEngine(async (path, opts) => {
    const {action, seconds} = JSON.parse(opts.body);
    actions.push(action);
    if (action === 'events') return {ok: true, json: async () => ({
      ok: true, epoch, reset: true, events: [], cursor: seq
    })};
    return {ok: true, json: async () => ({
      ok: true, ipc: {v: 1, epoch, seq: ++seq, load_id: 1},
      state: action === 'play' || action === 'status' ? 'playing' : 'paused', current: seconds ?? 3,
      duration: 10, ended: false
    })};
  });
  engine.src = '/audio/A';
  await engine.play();
  const seen = [];
  for (const event of ['play', 'playing', 'ended', 'recovered']) {
    engine.addEventListener(event, () => seen.push(event));
  }
  const observer = engine._eventObserver;
  await engine._pollEvents(observer);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(actions.at(-1), 'status');
  epoch = 'e2';
  seq = 0;
  await engine._pollEvents(observer);
  assert.deepEqual(actions.slice(-4), ['events', 'load', 'seek', 'play']);
  assert.equal(intervals.find(x => x.id === observer.timer).active, false);
  assert.equal(engine._eventObserver.epoch, 'e2');
  assert.equal(engine.currentTime, 3);
  assert.deepEqual(seen, ['play', 'playing', 'recovered']);
});

test('native audio retries a failed reset snapshot before trusting the new cursor', async () => {
  const actions=[];
  let polls=0, snapshots=0, ended=0;
  const {engine,advanceClock}=await makeNativeEngine(async (path,opts)=>{
    const {action,after}=JSON.parse(opts.body); actions.push(action);
    if(action==='events'){
      const reset=++polls===1;
      if(!reset) assert.equal(after,201);
      return {ok:true,json:async()=>({ok:true,epoch:'e1',reset,events:[],cursor:reset?200:201})};
    }
    if(action==='status' && ++snapshots<=3) return {ok:false,status:503,json:async()=>({})};
    const done=action==='status';
    return {ok:true,json:async()=>({ok:true,ipc:{v:1,epoch:'e1',seq:done?201:actions.length,load_id:1},
      state:done?'ended':action==='play'?'playing':'paused',current:done?10:0,duration:10,ended:done})};
  });
  engine.src='/audio/A'; await engine.play();
  engine.addEventListener('ended',()=>ended++);
  const warnings=[];
  engine.addEventListener('syncwarning',()=>warnings.push('warned'));
  engine.addEventListener('syncrecovered',()=>warnings.push('recovered'));
  const observer=engine._eventObserver;
  const oldCursor=observer.cursor;
  await engine._pollEvents(observer);
  assert.equal(engine._stale,true);
  assert.equal(observer.cursor,oldCursor,'do not confirm the reset cursor before status succeeds');
  advanceClock(249); await engine._pollEvents(observer);
  assert.equal(snapshots,1);
  advanceClock(1); await engine._pollEvents(observer);
  advanceClock(500); await engine._pollEvents(observer);
  assert.deepEqual(warnings,['warned']);
  assert.equal(polls,1,'empty event batches cannot clear a pending reset');
  assert.equal(ended,0);
  advanceClock(1000); await engine._pollEvents(observer);
  assert.equal(engine.ended,true);
  assert.equal(ended,1);
  assert.deepEqual(warnings,['warned','recovered']);
  await engine._pollEvents(observer);
  assert.equal(polls,2);
  assert.equal(ended,1);
});

test('native audio retries event HTTP failures, resyncs status once, and applies terminal events', async () => {
  let failures=0;
  let statusCalls=0;
  const {engine,advanceClock}=await makeNativeEngine(async (path,opts)=>{
    const body=JSON.parse(opts.body);
    if(body.action==='events'){
      failures++;
      if(failures<=6) return {ok:false,status:503,json:async()=>({})};
      return {ok:true,json:async()=>({ok:true,epoch:'e1',reset:false,cursor:31,events:[
        {v:1,type:'event',seq:31,event:'ended',load_id:1,state:'ended',ended:true,current:10,duration:10},
      ]})};
    }
    if(body.action==='status'){
      statusCalls++;
      return {ok:true,json:async()=>({ok:true,ipc:{v:1,epoch:'e1',seq:30,load_id:1},
        state:'playing',current:7,duration:10,ended:false})};
    }
    const seq=body.action==='load'?10:11;
    return {ok:true,json:async()=>({ok:true,ipc:{v:1,epoch:'e1',seq,load_id:1},
      state:body.action==='play'?'playing':'paused',current:0,duration:10,ended:false})};
  });
  engine.src='/audio/A'; await engine.play();
  const warnings=[];
  engine.addEventListener('syncwarning',()=>warnings.push(engine.syncWarning));
  engine.addEventListener('syncrecovered',()=>warnings.push('recovered'));
  const observer=engine._eventObserver;
  await engine._pollEvents(observer);
  assert.equal(observer.failures,1);
  assert.equal(observer.cursor,engine._eventLoad.replySeq);
  await engine._pollEvents(observer);
  assert.equal(failures,1, 'does not poll before retry delay');
  advanceClock(250); await engine._pollEvents(observer);
  assert.equal(observer.failures,2);
  advanceClock(500); await engine._pollEvents(observer);
  assert.equal(observer.failures,3);
  assert.equal(engine.syncWarning,'播放状态暂时无法同步');
  assert.deepEqual(warnings,['播放状态暂时无法同步']);
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(statusCalls,1,'one status snapshot on sustained event failure');
  assert.equal(engine.paused,false,'status snapshot corrects stale playback state');
  assert.equal(engine.currentTime,7);
  assert.equal(observer.failures,3,'status success does not reset event retry failures');
  advanceClock(1000); await engine._pollEvents(observer);
  assert.equal(observer.failures,4);
  assert.equal(observer.retryAt-engine._now(),2000);
  advanceClock(2000); await engine._pollEvents(observer);
  assert.equal(observer.failures,5);
  assert.equal(observer.retryAt-engine._now(),4000);
  advanceClock(4000); await engine._pollEvents(observer);
  assert.equal(observer.failures,6);
  assert.equal(observer.retryAt-engine._now(),4000,'backoff remains bounded');
  advanceClock(4000); await engine._pollEvents(observer);
  assert.equal(observer.failures,0);
  assert.equal(engine.syncWarning,'');
  assert.equal(engine.paused,true);
  assert.equal(engine.ended,true);
  assert.deepEqual(warnings,['播放状态暂时无法同步','recovered']);
});

test('native audio event request timeout aborts request and releases observer', async () => {
  let rejectRequest;
  const {engine,timeouts}=await makeNativeEngine((path,opts)=>{
    const body=JSON.parse(opts.body);
    if(body.action==='events') return new Promise((_,reject)=>{
      rejectRequest=reject;
      opts.signal?.addEventListener('abort',()=>reject(new Error('aborted')));
    });
    return {ok:true,json:async()=>({ok:true,ipc:{v:1,epoch:'e1',seq:1,load_id:1},
      state:'paused',current:0,duration:10,ended:false})};
  },{createAbortController:()=>new AbortController()});
  engine.src='/audio/A'; await engine.preload();
  const observer=engine._eventObserver;
  const pending=engine._pollEvents(observer);
  await Promise.resolve();
  const timeout=timeouts.find(t=>t.active && t.ms===2000);
  assert.ok(timeout);
  timeout.fn();
  await pending;
  assert.equal(observer.busy,false);
  assert.equal(observer.failures,1);
  assert.equal(observer.abort,null);
  assert.equal(engine._failed,false);
  assert.equal(engine._eventObserver,observer);
  assert.equal(typeof rejectRequest,'function');
  // A timed-out fetch that ignores AbortSignal may settle later; it cannot
  // release or overwrite the next request's observer state.
  let nextRelease;
  const calls=[];
  const replacement=await makeNativeEngine(async (path,opts)=>{
    const body=JSON.parse(opts.body); calls.push(body.action);
    if(body.action==='events' && calls.filter(x=>x==='events').length===1)
      return new Promise(()=>{});
    if(body.action==='events' && calls.filter(x=>x==='events').length===2)
      return new Promise(resolve=>{nextRelease=()=>resolve({ok:true,json:async()=>({
        ok:true,epoch:'e1',reset:false,cursor:1,events:[]})});});
    return {ok:true,json:async()=>({ok:true,ipc:{v:1,epoch:'e1',seq:1,load_id:1},
      state:'paused',current:0,duration:10,ended:false})};
  },{createAbortController:()=>new AbortController()});
  replacement.engine.src='/audio/A'; await replacement.engine.preload();
  const obs=replacement.engine._eventObserver;
  const hung=replacement.engine._pollEvents(obs); await Promise.resolve();
  replacement.timeouts.find(t=>t.active && t.ms===2000).fn(); await hung;
  replacement.advanceClock(250);
  const next=replacement.engine._pollEvents(obs); await Promise.resolve();
  const nextTimeout=replacement.timeouts.find(t=>t.active && t.ms===2000);
  nextRelease(); await next;
  assert.equal(obs.busy,false);
  assert.equal(obs.failures,0);
  assert.equal(nextTimeout.active,false);
});

test('native audio source changes prevent stale event failures from updating warning state', async () => {
  let rejectRequest;
  const {engine}=await makeNativeEngine((path,opts)=>{
    const body=JSON.parse(opts.body);
    if(body.action==='events') return new Promise((_,reject)=>{rejectRequest=reject;});
    return {ok:true,json:async()=>({ok:true,ipc:{v:1,epoch:'e1',seq:1,load_id:1},
      state:'paused',current:0,duration:10,ended:false})};
  });
  engine.src='/audio/A'; await engine.preload();
  const old=engine._eventObserver;
  const pending=engine._pollEvents(old);
  await Promise.resolve();
  engine.src='/audio/B';
  rejectRequest(new Error('connection reset'));
  await pending;
  assert.equal(engine._eventObserver,null);
  assert.equal(old.failures,0);
  assert.equal(engine.syncWarning,'');
});

test('native audio rejects replies from the removed protocol', async () => {
  const {engine} = await makeNativeEngine(async () => ({
    ok: true, json: async () => ({ok: true, state: 'paused', current: 0, duration: 10})
  }));
  engine.src = '/audio/A';
  await assert.rejects(engine.preload(), /不兼容协议/);
  assert.equal(engine.readyState, 0);
  assert.equal(engine._eventObserver, null);
});

test('native audio source changes cancel event observer timer and in-flight batch', async () => {
  let release;
  const {engine,intervals}=await makeNativeEngine(async (path,opts)=>{
    const body=JSON.parse(opts.body);
    if(body.action==='events') return new Promise(resolve=>{release=()=>resolve({ok:true,json:async()=>({ok:true,epoch:'e1',reset:false,cursor:11,events:[]})});});
    return {ok:true,json:async()=>({ok:true,ipc:{v:1,epoch:'e1',seq:10,load_id:1},state:'paused',current:0,duration:10})};
  }, {createAbortController:()=>new AbortController()});
  engine.src='/audio/A'; await engine.preload();
  const old=engine._eventObserver, timer=intervals.find(x=>x.id===old.timer);
  const pending=engine._pollEvents(old); await Promise.resolve();
  engine.src='/audio/B';
  assert.equal(timer.active,false); assert.equal(old.abort.signal.aborted,true);
  release(); await pending;
  assert.equal(engine._eventObserver,null);
});

test('native audio aborts a running request when the source changes', async () => {
  const requests = [];
  const {engine} = await makeNativeEngine((path, opts) => {
    const {src} = JSON.parse(opts.body);
    requests.push({src, signal: opts.signal});
    if (src === '/audio/B') {
      return Promise.resolve({ok: true, json: async () => ({
        ok: true, ipc: {v: 1, epoch: 'e1', seq: 2, load_id: 1},
        state: 'paused', current: 0, duration: 12, ended: false
      })});
    }
    return new Promise((_, reject) => {
      opts.signal.addEventListener('abort', () => reject(opts.signal.reason));
    });
  }, {createAbortController: () => new AbortController()});
  engine.src = '/audio/A';
  const stale = engine.preload();
  await Promise.resolve();
  engine.src = '/audio/B';
  await stale;
  assert.equal(requests[0].signal.aborted, true);
  await engine.preload();
  assert.deepEqual(requests.map(r => r.src), ['/audio/A', '/audio/B']);
  assert.equal(engine.duration, 12);
});
