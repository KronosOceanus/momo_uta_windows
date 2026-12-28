const assert = require('node:assert/strict');
const test = require('node:test');
const vm = require('node:vm');
const {loadModule} = require('./helpers/frontend.cjs');

async function fixture(waitTimeoutMs=1205000, refreshSong=async()=>null, autoStart=true) {
  const chip = {hidden:true, textContent:'', classes:new Set(), classList:{
    toggle(name, enabled){ if(enabled) chip.classes.add(name); else chip.classes.delete(name); },
    remove(...names){ for(const name of names) chip.classes.delete(name); },
  }};
  const context = vm.createContext({
    document:{getElementById(id){ return id==='vchip' ? chip : null; }},
    setTimeout, clearTimeout,
  });
  const module = await loadModule(context, 'vocals.js');
  const viewed = {uid:'u1', title:'song'};
  let waitOptions;
  const vocals = module.createVocals({
    autoStart,
    waitTimeoutMs,
    refreshSong,
    viewedSong:()=>viewed,
    librarySongTitle:()=>'',
    viewMode:()=> 'lrc',
    api:async path=>path==='/api/jobs' ? {id:'job1',state:'queued'} : {ok:true},
    waitJob:async(_id,onState,opts)=>{
      waitOptions=opts;
      const result={state:'done',has_vocals:true,created:2};
      onState({id:'job1',uid:'u1',state:'done',stage:'done',result});
      return {state:'done',result};
    },
    loadWave:()=>{},
    done:()=>{},
  });
  return {vocals, chip, get waitOptions(){ return waitOptions; }};
}

test('stale model probe failure cannot replace a newer successful retry', async()=>{
  const requests=[];
  const modelChip={hidden:true,textContent:'',title:''};
  const context=vm.createContext({
    document:{getElementById:id=>id==='modelchip'?modelChip:null},
    setTimeout,clearTimeout,
  });
  const module=await loadModule(context,'vocals.js');
  const vocals=module.createVocals({
    autoStart:false,modelPrefetch:false,waitTimeoutMs:1000,
    viewedSong:()=>({uid:'u1',title:'song'}),librarySongTitle:()=>'',
    api:path=>{
      assert.equal(path,'/api/vocals/model');
      return new Promise((resolve,reject)=>requests.push({resolve,reject}));
    },
    waitJob:async()=>({state:'done'}),done:()=>{},
  });
  vocals.setPlaybackHooks({playingUid:()=>'u1'});
  vocals.retryModelProbe();
  vocals.retryModelProbe();
  assert.equal(requests.length,2);
  requests[1].resolve({available:true,modelState:'idle'});
  await Promise.resolve();
  requests[0].reject(new Error('stale unavailable response'));
  await Promise.resolve();
  await Promise.resolve();
  assert.equal(vocals.accompanimentState('u1').capability.state,'available');
  assert.equal(vocals.accompanimentState('u1').capability.modelState,'idle');
});

test('late cached song payload cannot roll back a completed vocal result', async()=>{
  const {vocals,chip}=await fixture();
  vocals.vocals.showSong({uid:'u1',vocals:{state:'none'}});
  await vocals.startVocals('u1');
  assert.equal(chip.textContent,'有人声');
  vocals.vocals.showSong({uid:'u1',vocals:{state:'done',has_vocals:false,created:1}});
  assert.equal(chip.textContent,'有人声');
});

test('vocal completion refreshes the same UID and accepts its committed status', async()=>{
  const requested=[];
  const {vocals,chip}=await fixture(1205000,async uid=>{
    requested.push(uid);
    return {uid:'u1',vocals:{state:'done',has_vocals:false,created:2}};
  });
  vocals.vocals.showSong({uid:'u1',vocals:{state:'none'}});
  await vocals.startVocals('u1');
  assert.deepEqual(requested,['u1']);
  assert.equal(chip.textContent,'纯音乐');
});

test('vocal completion ignores a refreshed payload for another UID', async()=>{
  const requested=[];
  const {vocals,chip}=await fixture(1205000,async uid=>{
    requested.push(uid);
    return {uid:'u2',vocals:{state:'done',has_vocals:false,created:2}};
  });
  vocals.vocals.showSong({uid:'u1',vocals:{state:'none'}});
  await vocals.startVocals('u1');
  assert.deepEqual(requested,['u1']);
  assert.equal(chip.textContent,'有人声');
});

test('vocal completion wait uses the queue and runtime deadline', async()=>{
  const ctx=await fixture((600+600+5)*1000);
  ctx.vocals.vocals.showSong({uid:'u1',vocals:{state:'none'}});
  await ctx.vocals.startVocals('u1');
  assert.equal(ctx.waitOptions.timeoutMs,1205000);
  assert.equal(ctx.chip.textContent,'有人声');
});

test('vocal completion normalizes invalid and overflowing wait timeouts', async()=>{
  for(const value of [Infinity, NaN, 0, -1]){
    const ctx=await fixture(value);
    ctx.vocals.vocals.showSong({uid:'u1',vocals:{state:'none'}});
    await ctx.vocals.startVocals('u1');
    assert.equal(ctx.waitOptions.timeoutMs,1205000);
  }
  const capped=await fixture(Number.MAX_VALUE);
  capped.vocals.vocals.showSong({uid:'u1',vocals:{state:'none'}});
  await capped.vocals.startVocals('u1');
  assert.equal(capped.waitOptions.timeoutMs,0x7fffffff);
});

test('hover on an active chip reconciles a missing job before opening the task panel', async()=>{
  const nodes=new Map();
  const makeNode=()=>({hidden:true,textContent:'',innerHTML:'',className:'',dataset:{},
    children:[],events:{},classList:{toggle(){},remove(){}},
    addEventListener(name,fn){ this.events[name]=fn; },
    append(...items){ this.children.push(...items); },
    appendChild(item){ this.children.push(item); },
  });
  for(const id of ['vchip','vbackground','vtasks','vtaskwrap','vtasklist','vcancelall']) nodes.set(id,makeNode());
  let queryCount=0, activeCalls=0;
  const doc={
    getElementById:id=>nodes.get(id)||null,
    createElement:makeNode,
    addEventListener(){},
  };
  const context=vm.createContext({document:doc,setTimeout,clearTimeout,setInterval:()=>1});
  const module=await loadModule(context,'vocals.js');
  const vocals=module.createVocals({autoStart:true,viewedSong:()=>({uid:'u1',title:'song'}),
    librarySongTitle:()=>'',viewMode:()=> 'lrc',waitJob:async()=>({state:'done'}),
    loadWave:()=>{},done:()=>{},api:async path=>{
      if(path==='/api/jobs/active'){
        queryCount++;
        return {ok:true,jobs:++activeCalls===1?[]:[{id:'job1',key:'u1',state:'running',stage:'running'}]};
      }
      return {ok:true};
    }});
  vocals.vocals.showSong({uid:'u1',vocals:{state:'running'}});
  vocals.mount();
  await vocals.refreshActiveVJobs(); // mounting made the first empty query
  nodes.get('vtaskwrap').events.mouseenter();
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(queryCount,2);
  assert.equal(nodes.get('vtasks').hidden,false);
  assert.equal(nodes.get('vtasklist').children.length,1);
});

test('auto_start false blocks implicit LRC work but explicit accompaniment requests still start vocals', async()=>{
  let creates=0;
  const freshContext=vm.createContext({document:{getElementById:()=>null},setTimeout,clearTimeout});
  const module=await loadModule(freshContext,'vocals.js');
  const explicit=module.createVocals({autoStart:false,waitTimeoutMs:1205000,
    viewedSong:()=>({uid:'u1',title:'song'}),librarySongTitle:()=>'',
    api:async path=>{if(path==='/api/jobs'){creates++;return {id:'job-explicit',state:'queued'};}return {ok:true};},
    waitJob:async()=>new Promise(()=>{}),done:()=>{}});
  await explicit.startVocals('u1');
  assert.equal(creates,0);
  explicit.requestAccompaniment('u1');
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(creates,1);
});

test('completed vocal state without a boolean result is not mislabeled as instrumental', async()=>{
  const {vocals,chip}=await fixture();
  vocals.vocals.showSong({uid:'u1',vocals:{state:'done'}});
  assert.equal(chip.textContent,'人声结果确认中…');
  assert.equal(chip.classes.has('vinst'),false);
});
