const assert = require('node:assert/strict');
const test = require('node:test');
const vm = require('node:vm');
const {loadModule} = require('./helpers/frontend.cjs');

async function fixture({result, refreshed, current='u1', mode='normal', duringWait, autoStart=true,
  modelResponses, reportClientError, refreshError, refreshSong, activeJobs=[], terminalState='done'}={}) {
  const classes=new Set();
  const chip={hidden:true,textContent:'',classList:{
    toggle(name, force){ const on=force===undefined? !classes.has(name):!!force; if(on) classes.add(name); else classes.delete(name); },
    remove(...names){ for(const name of names) classes.delete(name); },
    contains(name){ return classes.has(name); },
  }};
  const modelchip={hidden:true,textContent:'',title:''};
  const cancelAll={onclick:null};
  const context=vm.createContext({document:{getElementById:id=>id==='vchip'?chip:id==='modelchip'?modelchip:id==='vcancelall'?cancelAll:null}, setTimeout, clearTimeout});
  const module=await loadModule(context,'vocals.js');
  const calls=[];
  const song={uid:'u1',title:'Song',vocals:{state:'none'}};
  const service=module.createVocals({autoStart, viewedSong:()=>current==='u1'?song:{uid:current},
    librarySongTitle:()=>'', viewMode:()=>mode,
    api:async(path,body)=>{
      calls.push([path,body]);
      if(path==='/api/jobs') return {id:'v1',state:'queued'};
      if(path==='/api/jobs/active') return {ok:true,jobs:activeJobs};
      if(path==='/api/jobs/cancel_all') return {ok:true};
      if(path==='/api/vocals/model'){
        const value=typeof modelResponses==='function'?modelResponses():modelResponses;
        if(value instanceof Error) throw value;
        return value||{available:true,reason:null,modelState:'ready'};
      }
      if(path==='/api/song/u1') return refreshed;
      throw new Error('unexpected request '+path);
    },
    waitJob:async(id,onState)=>{
      await duringWait?.();
      const job={id,state:terminalState,result};
      onState(job);
      return job;
    },
     refreshSong:refreshSong || (uid=>{calls.push(['refreshSong',uid]);
       return refreshError ? Promise.reject(refreshError) : Promise.resolve(refreshed);}),
      done:()=>{}, reportClientError,
  });
  return {service, chip, modelchip, cancelAll, calls, setCurrent:value=>{current=value;}};
}

test('vocal completion rereads committed song state and refreshes the visible badge',async()=>{
  const refreshed={uid:'u1',vocals:{state:'done',has_vocals:true}};
  const f=await fixture({result:refreshed.vocals,refreshed});
  await f.service.startVocals('u1');
  assert.equal(f.chip.textContent,'有人声');
  assert.equal(f.chip.hidden,false);
  assert.equal(f.service.vocals.hasAudio('u1'),true);
  assert.ok(f.calls.some(([path])=>path==='refreshSong'));
});

test('vocal completion keeps the committed no-vocals result',async()=>{
  const refreshed={uid:'u1',vocals:{state:'done',has_vocals:false}};
  const f=await fixture({result:refreshed.vocals,refreshed});
  await f.service.startVocals('u1');
  assert.equal(f.chip.textContent,'纯音乐');
  assert.equal(f.service.vocals.hasAudio('u1'),false);
});

test('completion for a song no longer viewed does not overwrite the visible song',async()=>{
  const refreshed={uid:'u1',vocals:{state:'done',has_vocals:true}};
  const f=await fixture({result:refreshed.vocals,refreshed,
    duringWait:async()=>{f.setCurrent('u2');f.service.vocals.showSong({uid:'u2',vocals:{state:'none'}});}});
  await f.service.startVocals('u1');
  assert.equal(f.chip.hidden,true);
  assert.equal(f.service.vocals.hasAudio('u1'),true);
});

test('background playing UID completion emits owner state refresh without changing viewed badge',async()=>{
  const refreshed={uid:'u1',vocals:{state:'done',has_vocals:false}};
  const f=await fixture({current:'u2',result:refreshed.vocals,refreshed});
  const changes=[];
  f.service.setPlaybackHooks({playingUid:()=> 'u1', stateChanged:uid=>changes.push(uid)});
  await f.service.startVocals('u1');
  assert.ok(changes.includes('u1'));
  assert.equal(f.chip.hidden,true);
  assert.equal(f.service.accompanimentState('u1').cache,'pure');
});

test('viewing B keeps A cache status addressable by A UID',async()=>{
  const f=await fixture({});
  f.service.vocals.showSong({uid:'A',vocals:{state:'done',has_vocals:true}});
  f.setCurrent('B');
  f.service.vocals.showSong({uid:'B',vocals:{state:'none'}});
  assert.equal(f.service.accompanimentState('A').cache,'ready');
  assert.equal(f.service.accompanimentState('B').cache,'none');
});

test('showSong preserves terminal job state for failed and canceled songs',async()=>{
  const f=await fixture({});
  f.service.vocals.showSong({uid:'u9',vocals:{state:'failed'}});
  assert.equal(f.service.accompanimentState('u9').job,'failed');
  f.service.vocals.showSong({uid:'u9',vocals:{state:'canceled'}});
  assert.equal(f.service.accompanimentState('u9').job,'canceled');
});

test('stale document payload cannot overwrite a newer job result',async()=>{
  const refreshed={uid:'u1',vocals:{state:'done',has_vocals:true}};
  const f=await fixture({result:refreshed.vocals,refreshed});
  const loadToken=f.service.vocals.statusToken('u1');
  await f.service.startVocals('u1');
  assert.equal(f.service.vocals.hasAudio('u1'),true);
  assert.equal(f.chip.textContent,'有人声');
  assert.notEqual(f.service.vocals.statusToken('u1').epoch,loadToken.epoch);
  f.service.vocals.showSong({uid:'u1',vocals:{state:'none'}},loadToken);
  assert.equal(f.service.vocals.hasAudio('u1'),true);
  assert.equal(f.chip.textContent,'有人声');
});

test('matching document token applies payload and authoritative updates advance the token',async()=>{
  const refreshed={uid:'u1',vocals:{state:'done',has_vocals:false}};
  const f=await fixture({refreshed});
  const token=f.service.vocals.statusToken('u1');
  f.service.vocals.showSong({uid:'u1',vocals:{state:'done',has_vocals:true}},token);
  assert.equal(f.service.vocals.hasAudio('u1'),true);
  const beforeRefresh=f.service.vocals.statusToken('u1');
  await f.service.refreshAccompanimentState('u1',{force:true});
  assert.equal(f.service.vocals.hasAudio('u1'),false);
  assert.notEqual(f.service.vocals.statusToken('u1').epoch,beforeRefresh.epoch);
});

test('a refresh started after document load wins when the older document payload arrives first',async()=>{
  let resolveRefresh;
  const pendingRefresh=new Promise(resolve=>{resolveRefresh=resolve;});
  const f=await fixture({refreshSong:()=>pendingRefresh});
  const loadToken=f.service.vocals.statusToken('u1');
  const refreshing=f.service.refreshAccompanimentState('u1',{force:true});
  f.service.vocals.showSong({uid:'u1',vocals:{state:'none'}},loadToken);
  assert.equal(f.service.vocals.hasAudio('u1'),false);
  resolveRefresh({uid:'u1',vocals:{state:'done',has_vocals:true}});
  await refreshing;
  assert.equal(f.service.vocals.hasAudio('u1'),true);
  assert.equal(f.chip.textContent,'有人声');
});

test('forced accompaniment refresh re-probes a previously known stale cache',async()=>{
  const refreshed={uid:'u1',vocals:{state:'done',has_vocals:true}};
  const f=await fixture({refreshed});
  f.service.vocals.showSong({uid:'u1',vocals:{state:'done',has_vocals:false}});
  assert.equal(f.service.accompanimentState('u1').cache,'pure');
  const info=await f.service.refreshAccompanimentState('u1',{force:true});
  assert.equal(info.cache,'ready');
  assert.equal(info.known,true);
});

test('late refresh response cannot overwrite a newer forced refresh result',async()=>{
  const pending=[];
  const f=await fixture({refreshSong:uid=>new Promise(resolve=>pending.push([uid,resolve]))});
  f.service.vocals.showSong({uid:'u1',vocals:{state:'done',has_vocals:false}});
  const older=f.service.refreshAccompanimentState('u1',{force:true});
  const newer=f.service.refreshAccompanimentState('u1',{force:true});
  pending[1][1]({uid:'u1',vocals:{state:'done',has_vocals:true}});
  await newer;
  pending[0][1]({uid:'u1',vocals:{state:'done',has_vocals:false}});
  await older;
  assert.equal(f.service.accompanimentState('u1').cache,'ready');
});

test('unknown playing-song status is refreshed by its UID before separation',async()=>{
  const refreshed={uid:'u1',vocals:{state:'done',has_vocals:true}};
  const f=await fixture({refreshed});
  const info=await f.service.refreshAccompanimentState('u1');
  assert.equal(info.cache,'ready');
  assert.equal(info.known,true);
  assert.ok(f.calls.some(([path,value])=>path==='refreshSong'&&value==='u1'));
});

test('a task failure leaves status unknown and the next preflight rereads the cache',async()=>{
  const refreshed={uid:'u1',vocals:{state:'done',has_vocals:true}};
  const f=await fixture({result:{state:'failed'},refreshed,terminalState:'failed'});
  await f.service.startVocals('u1');
  assert.equal(f.service.accompanimentState('u1').known,false);
  const state=await f.service.refreshAccompanimentState('u1');
  assert.equal(state.known,true);
  assert.equal(state.cache,'ready');
  assert.ok(f.calls.some(([path,value])=>path==='refreshSong'&&value==='u1'));
});

test('model capability is grouped and model probe failure remains unknown',async()=>{
  const errors=[];
  const f=await fixture({modelResponses:new Error('temporary unavailable'),reportClientError:(...args)=>errors.push(args)});
  f.service.mount();
  await new Promise(resolve=>setImmediate(resolve));
  const state=f.service.accompanimentState('u1');
  assert.equal(state.capability.state,'unknown');
  assert.equal(state.capability.reason,null);
  assert.equal(state.cache,'none');
  assert.equal(state.known,true);
  assert.ok(errors.some(([kind])=>kind==='vocals_model_probe'));
});

test('a transient model probe failure preserves the last confirmed capability',async()=>{
  let response={available:true,reason:null,modelState:'ready'};
  const f=await fixture({modelResponses:()=>response});
  f.service.mount();
  await new Promise(resolve=>setTimeout(resolve,0));
  assert.equal(f.service.accompanimentState('u1').capability.state,'available');
  response=new Error('temporary unavailable');
  f.service.retryModelProbe();
  await new Promise(resolve=>setTimeout(resolve,0));
  assert.equal(f.service.accompanimentState('u1').capability.state,'available');
});

test('explicit unavailable capability is distinct from unknown',async()=>{
  const f=await fixture({modelResponses:{available:false,reason:'no_demucs',modelState:'unavailable'}});
  f.service.mount();
  await new Promise(resolve=>setImmediate(resolve));
  const state=f.service.accompanimentState('u1');
  assert.equal(state.capability.state,'unavailable');
  assert.equal(state.capability.reason,'no_demucs');
  assert.equal(state.capability.modelState,'unavailable');
});

test('cache preflight failure logs and rejects without inventing a cache state',async()=>{
  const errors=[];
  const f=await fixture({reportClientError:(...args)=>errors.push(args),refreshError:new Error('temporary cache failure')});
  await assert.rejects(f.service.refreshAccompanimentState('other'),/temporary cache failure/);
  assert.ok(errors.some(([kind])=>kind==='vocals_cache_probe'));
  assert.equal(f.service.accompanimentState('other').known,false);
});

test('playing A completion does not overwrite the viewed B badge',async()=>{
  const refreshed={uid:'u1',vocals:{state:'done',has_vocals:true}};
  const f=await fixture({result:refreshed.vocals,refreshed,current:'u2',
    duringWait:async()=>{f.service.vocals.showSong({uid:'u2',vocals:{state:'none'}});}});
  f.service.setPlaybackHooks({playingUid:()=> 'u1',stateChanged:()=>{}});
  await f.service.startVocals('u1');
  assert.equal(f.chip.hidden,true);
  assert.equal(f.service.accompanimentState('u1').cache,'ready');
});

test('active A job refresh does not overwrite viewed B badge',async()=>{
  const f=await fixture({current:'B',activeJobs:[{id:'job-a',key:'A',state:'running',stage:'running'}]});
  f.service.vocals.showSong({uid:'B',vocals:{state:'none'}});
  await f.service.refreshActiveVJobs();
  assert.equal(f.chip.hidden,true);
  assert.equal(f.service.accompanimentState('A').job,'running');
});

test('cancel all for active A does not mark viewed B canceling',async()=>{
  const f=await fixture({current:'B',activeJobs:[{id:'job-a',key:'A',state:'running',stage:'running'}]});
  f.service.vocals.showSong({uid:'B',vocals:{state:'none'}});
  await f.service.refreshActiveVJobs();
  f.service.mount();
  await new Promise(resolve=>setImmediate(resolve));
  await f.cancelAll.onclick();
  assert.equal(f.chip.hidden,true);
  assert.notEqual(f.service.accompanimentState('B').job,'canceling');
});

test('an explicit accompaniment request bypasses auto_start=false and reports completion',async()=>{
  const refreshed={uid:'u1',vocals:{state:'done',has_vocals:true}};
  const f=await fixture({autoStart:false,result:refreshed.vocals,refreshed});
  assert.equal(f.calls.some(([path])=>path==='/api/jobs'),false);
  let outcome=null;
  const request=f.service.requestAccompaniment('u1',value=>{outcome=value;});
  assert.equal(request.state,'queued');
  await new Promise(resolve=>setTimeout(resolve,0));
  assert.equal(f.calls.filter(([path])=>path==='/api/jobs').length,1);
  assert.equal(outcome.state,'done');
  assert.equal(outcome.jobId,'v1');
  assert.equal(outcome.result.has_vocals,true);
});

test('an accompaniment click subscribes to an already running LRC task without starting another',async()=>{
  const refreshed={uid:'u1',vocals:{state:'done',has_vocals:true}};
  let entered;
  const started=new Promise(resolve=>{entered=resolve;});
  let release;
  const gate=new Promise(resolve=>{release=resolve;});
  const f=await fixture({result:refreshed.vocals,refreshed,
    duringWait:async()=>{entered();await gate;}});
  const lrcTask=f.service.startVocals('u1');
  await started;
  let outcome=null;
  f.service.requestAccompaniment('u1',value=>{outcome=value;});
  release();
  await lrcTask;
  await new Promise(resolve=>setTimeout(resolve,0));
  assert.equal(f.calls.filter(([path])=>path==='/api/jobs').length,1);
  assert.equal(outcome.state,'done');
  assert.equal(outcome.jobId,'v1');
});
