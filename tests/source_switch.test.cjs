const assert = require('node:assert/strict');
const test = require('node:test');
const vm = require('node:vm');
const {loadModule} = require('./helpers/frontend.cjs');

function deferred(){
  let resolve, reject;
  const promise = new Promise((res, rej)=>{ resolve=res; reject=rej; });
  return {promise, resolve, reject};
}
async function flush(){ await new Promise(resolve=>setImmediate(resolve)); }
async function makeSwitcher(loaders=[]){
  const commands=[];
  const audio={src:'/audio/u',currentTime:7,duration:30,paused:false,ended:false,
    playbackRate:1,volume:1,muted:false,
    preload(){ commands.push(['load',this.src]); return (loaders.shift()?.promise)||Promise.resolve(); },
    pause(){ commands.push(['pause',this.src]); this.paused=true; },
  };
  const {createSourceSwitcher}=await loadModule(
    vm.createContext({setTimeout,clearTimeout}), 'playback/source-switch.js');
  return {audio,commands,switcher:createSourceSwitcher({audio})};
}

test('source switch loads only the latest source and commits once',async()=>{
  const load=deferred();
  const {audio,commands,switcher}=await makeSwitcher([load]);
  const finishes=[];
  const old=switcher.switchTo('/audio/u?source=accompaniment',{onFinish:(r,t)=>finishes.push([r,t])});
  const latest=switcher.switchTo('/audio/u',{onFinish:(r,t)=>finishes.push([r,t])});
  load.resolve();
  assert.equal((await old).stale,true);
  assert.equal((await latest).finalSource,'mix');
  assert.equal(audio.src,'/audio/u');
  assert.deepEqual(finishes.map(([,token])=>token),[2]);
  assert.deepEqual(commands,[['load','/audio/u']]);
});

test('terminal source state commits before pending ownership is released',async()=>{
  const {switcher}=await makeSwitcher();
  const order=[];
  const result=await switcher.switchTo('/audio/u?source=accompaniment',{
    onCommit:commit=>order.push(['commit',commit.finalSource,switcher.isPending()]),
    onFinish:finish=>order.push(['finish',finish.ok,switcher.isPending()]),
  });
  assert.equal(result.ok,true);
  assert.deepEqual(order,[['commit','accompaniment',true],['finish',true,false]]);
});

test('failed target is stopped and cleared without writing the prior URL',async()=>{
  const failed=deferred();
  const {audio,commands,switcher}=await makeSwitcher([failed]);
  const pending=switcher.switchTo('/audio/u?source=accompaniment');
  failed.reject(new Error('target failed'));
  const result=await pending;
  assert.equal(result.ok,false);
  assert.equal(result.finalSource,null);
  assert.match(result.error.message,/target failed/);
  assert.equal(audio.src,'');
  assert.equal(audio.paused,true);
  assert.deepEqual(commands.map(([kind])=>kind),['load','pause']);
});

test('old terminal completion cannot clear a newer transaction',async()=>{
  const second=deferred(), applying=deferred();
  const {audio,switcher}=await makeSwitcher([undefined,second]);
  const finishes=[];
  const old=switcher.switchTo('/audio/u?source=accompaniment',{
    applyLatest:()=>applying.promise,onFinish:(r,t)=>finishes.push([r,t]),
  });
  await flush();
  const latest=switcher.switchTo('/audio/u',{onFinish:(r,t)=>finishes.push([r,t])});
  second.resolve();
  assert.equal((await latest).ok,true);
  applying.resolve(false);
  assert.equal((await old).stale,true);
  assert.deepEqual(finishes.map(([,token])=>token),[2]);
  assert.equal(switcher.isPending(),false);
  assert.equal(audio.src,'/audio/u');
});

test('invalidate prevents delayed load and releases owner exactly once',async()=>{
  const load=deferred();
  const {audio,commands,switcher}=await makeSwitcher([load]);
  const finishes=[];
  const pending=switcher.switchTo('/audio/u?source=accompaniment',{
    onFinish:(result,token)=>finishes.push([result,token]),
  });
  switcher.invalidate();
  load.resolve();
  assert.equal((await pending).stale,true);
  assert.equal(finishes.length,1);
  assert.equal(finishes[0][0].stale,true);
  assert.deepEqual(commands,[]);
  assert.equal(audio.currentTime,7);
});

test('preload failure never attempts rollback or reload of previous source',async()=>{
  const failed=deferred();
  const {audio,commands,switcher}=await makeSwitcher([failed]);
  const pending=switcher.switchTo('/audio/u?source=accompaniment');
  failed.reject(new Error('unavailable'));
  const result=await pending;
  assert.equal(result.ok,false);
  assert.equal(audio.src,'');
  assert.equal(commands.filter(([kind])=>kind==='load').length,1);
  assert.equal(commands.some(([kind])=>kind==='rollback'),false);
});

test('isCurrent invalidation releases only its own transition',async()=>{
  const load=deferred();
  const {audio,switcher}=await makeSwitcher([load]);
  let valid=true, finishes=0;
  const pending=switcher.switchTo('/audio/u?source=accompaniment',{
    isCurrent:()=>valid,onFinish:()=>finishes++,
  });
  valid=false;
  load.resolve();
  assert.equal((await pending).stale,true);
  assert.equal(finishes,1);
  assert.equal(audio.src,'/audio/u?source=accompaniment');
});
