const assert = require('node:assert/strict');
const vm = require('node:vm');
const test = require('node:test');
const {loadModule} = require('./helpers/frontend.cjs');

async function makePlayer(withView = false, {transitionState = false, transformWaitTimeoutMs,
  rows=[{t:-1,text:'first'},{t:2,text:'作詞：credit'},{t:5,text:'verse'},{t:40,text:'last'}],
  otherRows=rows,timelines={},offset=0,duration=20,seekGate=null} = {}) {
  const context = vm.createContext({setTimeout,clearTimeout,performance}); // The owner has no browser DOM globals.
  const {createPlayer} = await loadModule(context, 'playback/player.js');
  const song = {uid:'a', title:'Song A', artist:'Artist'};
  let viewed = song;
  let visibleRows=rows;
  let visibleOffset=offset;
  let mode = 'normal';
  let line = -1;
  const transforms = [], seeks = [], seekOptions = [], modeSaves = [], loopCommands = [], messages = [], logs = [];
  const audio = {isNative:true, paused:true, volume:0, duration, preload:async () => {}};
  const controller = {
    duration: () => duration, snapshot: () => ({songTime:audio.currentTime??5, duration}), currentSongTime: () => audio.currentTime??5,
    setTransform: async (...args) => { transforms.push(args); },
       seekSong: async (time, options) => {
         seeks.push(time); seekOptions.push(options);
         if(seekGate) await seekGate;
         audio.currentTime=time; return true;
       },
     setLoop: async (...args) => { loopCommands.push([audio.src, ...args]); },
     clearLoop: async () => { loopCommands.push([audio.src]); },
     applyVolume: async (volume, muted) => { audio.volume=volume; audio.muted=muted; return true; },
     recordUserIntent() {}, applyInternalIntent() {},
  };
  if(transitionState){
    let userSeek=null, userPlaying=null, userVolume=null, userMuted=null;
    let rate=null,key=null,loopEnabled=null,revision=0,seekRevision=0,appliedSeekRevision=-1;
    let transitioning=false;
    const baseSeek=controller.seekSong;
    Object.assign(controller, {
      beginSourceTransition(){ transitioning=true; userSeek=null; userPlaying=null; userVolume=null; userMuted=null;rate=null;key=null;loopEnabled=null;revision=0;seekRevision=0;appliedSeekRevision=-1; },
      sourceTransitionState(){ return {userSeek,requestedSeek:userSeek,userPlaying,userVolume,userMuted,rate,key,loopEnabled,revision,seekRevision,appliedSeekRevision}; },
      markTransitionSeekApplied(_token,value){appliedSeekRevision=value;},
      endSourceTransition(){ transitioning=false; return {userSeek, userPlaying, userVolume, userMuted}; },
      isSourceTransitioning(){ return transitioning; },
      recordUserIntent(patch){
        if(Object.hasOwn(patch,'requestedSeek')){userSeek=patch.requestedSeek;seekRevision++;}
        if(Object.hasOwn(patch,'userPlaying')) userPlaying=patch.userPlaying;
        if(Object.hasOwn(patch,'userVolume')) userVolume=patch.userVolume;
        if(Object.hasOwn(patch,'userMuted')) userMuted=patch.userMuted;
        if(Object.hasOwn(patch,'rate')) rate=patch.rate;
        if(Object.hasOwn(patch,'key')) key=patch.key;
        if(Object.hasOwn(patch,'loopEnabled')) loopEnabled=patch.loopEnabled;
        revision++;
      },
      seekSong: async (time, options) => { userSeek=time; return baseSeek(time, options); },
      play: async () => { userPlaying=true; audio.paused=false; },
      pause: async () => { userPlaying=false; audio.paused=true; },
      toggle: async () => { if(audio.paused) await controller.play(); else await controller.pause(); },
      setVolume: v => { userVolume=v; audio.volume=v; return v; },
      setMuted: v => { userMuted=!!v; audio.muted=!!v; return !!v; },
    });
  }
  const dom = withView ? await makeView(context) : {};
  const player = createPlayer({
    audio, controller, session:{begin() {},isCurrent:()=>true}, viewedSong:() => viewed,
    viewMode:() => mode, readerLines:() => visibleRows, editorRows:() => visibleRows,
    lyricOffset:() => visibleOffset, setCurrentLine:i => { line=i; }, setWavePosition() {}, view:dom.view,
    songOrder:() => ['a','b'], findSong:() => song, markLibraryPlaying() {},
    api:async (path, body) => { modeSaves.push([path, body.mode]); return {ok:true}; },
    loadSong:async uid=>{
      viewed=String(uid)==='a'?song:{uid:String(uid)};
      visibleRows=String(uid)==='a'?rows:(timelines[String(uid)]?.rows||otherRows);
      visibleOffset=String(uid)==='a'?offset:(timelines[String(uid)]?.offset??0);
      return true;
    },
    flash: message => messages.push(message), done: message => messages.push(message),
    reportClientError: (...args) => logs.push(args),
    now: () => 1000,
    ...(transformWaitTimeoutMs ? {transformWaitTimeoutMs} : {}),
  });
  player.initPlaybackState();
  return {
     ...dom, player, audio, controller, transforms, seeks, seekOptions, modeSaves, loopCommands, messages, logs, current:() => line,
     browseOther(nextRows=otherRows,nextOffset=0) { viewed={uid:'b'}; visibleRows=nextRows; visibleOffset=nextOffset; },
     browsePlaying() { viewed=song; visibleRows=rows; visibleOffset=offset; },
     setVisibleTimeline(nextRows,nextOffset=visibleOffset) { visibleRows=nextRows; visibleOffset=nextOffset; },
     enterEditor() { mode='lrc'; },
  };
}

async function makeView(context) {
  const {createPlayerView} = await loadModule(context, 'playback/player-view.js');
  function element() {
    const classes = new Set();
    const children = [];
    return {
      children, style:{}, scrolls:[], offsetHeight:20, clientHeight:100, scrollHeight:200,
      get offsetTop() { return this.parent?.children.indexOf(this)*20; },
      set innerHTML(html) { this.html=html; children.length=0; },
      get innerHTML() { return this.html; },
      classList:{add:name => classes.add(name), contains:name => classes.has(name),
        toggle(name, on) { if(on) classes.add(name); else classes.delete(name); }},
      appendChild(child) {
        if(child.fragment) { child.children.forEach(node => this.appendChild(node)); return; }
        child.parent=this; children.push(child);
      },
      remove() { const siblings=this.parent.children; siblings.splice(siblings.indexOf(this), 1); },
      scrollIntoView(opts) { this.scrolls.push(opts.block); },
    };
  }
  const ids = ['songloop','loop','prev','next','play2','back10','fwd10','seek','backplaying','ttl','accompaniment',
    'tcur','tdur','fill','thumb','play2ico','mute','ticks','rate','rv','speedpick','keypick'];
  const elements = new Map(ids.map(id => [id, element()]));
  const el = id => elements.get(id);
  el('seek').getBoundingClientRect = () => ({left:20, width:200});
  for(const id of ['speedpick','keypick'])
    el(id).getBoundingClientRect = () => ({left:260, width:80, top:90, bottom:110});
  const readers = [element(), element(), element()];
  const editors = readers.map((_, i) => ({...element(), dataset:{i:String(i)}}));
  const side = [];
  let selected = false;
  const body = element();
  const view = createPlayerView({
    document: {
      body, getElementById:el, createElement:element, createDocumentFragment:() => ({...element(), fragment:true}),
      querySelectorAll:selector => selector==='.ln' ? readers : editors,
      querySelector:selector => editors.find(row => selector===`.lerow[data-i="${row.dataset.i}"]`),
    },
    viewport:() => ({width:300,height:200}), editorHasSelection:() => selected,
    paintReaderLine:i => side.push(i),
  });
  return {el, view, readers, editors, body, side, selectEditor() { selected=true; }};
}

test('player owns source, transform and lyric state without a DOM or view adapter', async () => {
  const {player, audio, transforms, current} = await makePlayer();
  player.bindPlayMode();
  player.commitAudio();
  assert.equal(player.playingUid(), 'a');
  assert.equal(audio.src, '/audio/a');
  player.setPlayMode('one');
  assert.equal(player.playMode(), 'one');
  await new Promise(resolve=>setImmediate(resolve));
  await player.applySpeed(0.8);
  await player.applyKey(-2);
  assert.deepEqual(transforms, [[0.8, 0], [0.8, -2]]);
  assert.equal(player.rate(), 0.8);
  assert.equal(player.key(), -2);
  player.highlight(2);
  assert.equal(current(), 2);
});

function state(cache, capability='available', known=true){
  return {cache,known,job:'none',capability:{state:capability}};
}

test('accompaniment button switches sources transactionally and resets on song change',async()=>{
  const {player,audio,el,browseOther,loopCommands,messages,logs,seeks,transforms}=await makePlayer(true,{transitionState:true});
  const commands=[];
  Object.assign(audio,{currentTime:6,duration:20,paused:false,ended:false,playbackRate:0.9,volume:0.4,
    key:0,
    loop:true,loopStart:4,loopEnd:13,muted:true,
    preload:async()=>{commands.push('load');audio.playbackRate=1;audio.key=0;},
    seek:async value=>{commands.push(['seek',value]);audio.currentTime=value;return {};},
    setTransform:async(...args)=>{commands.push(['transform',...args]);return {};},
    setLoop:async(...args)=>{commands.push(['loop',...args]);return {};},
    applyVolume:async(...args)=>{commands.push(['volume',...args]);return {};},
    play:async()=>{commands.push('play');audio.paused=false;},
  });
  player.setAccompanimentPort({getState:()=>state('ready')});
  player.commitAudio();
  await new Promise(resolve=>setImmediate(resolve));
  await player.applySpeed(0.9);
  await player.applyKey(-2);
  audio.playbackRate=0.9;audio.key=-2;
  transforms.length=0;
  await player.toggleLineLoop();
  commands.length=0;
  assert.equal(el('accompaniment').disabled,false);
  assert.equal(await player.toggleAccompaniment(),true);
  assert.equal(audio.src,'/audio/a?source=accompaniment');
  assert.deepEqual(commands,['load']);
  assert.deepEqual(transforms,[[0.9,-2]]);
  assert.deepEqual(seeks,[6]);
  assert.equal(player.rate(),0.9);
  assert.deepEqual(loopCommands.at(-1),['/audio/a?source=accompaniment',5,20,6]);
  browseOther();
  player.commitAudio();
  assert.equal(audio.src,'/audio/b');
  assert.equal(player.playingItem().uid,'b');
  assert.equal(el('accompaniment').textContent,'伴奏：关');
});

test('viewing another song does not change the playing UID used for cache preflight',async()=>{
  const {player,audio,browseOther}=await makePlayer(true);
  player.commitAudio();
  browseOther();
  let requested=0;
  player.setAccompanimentPort({
    getState:()=>state('none','unknown',false),
    refreshState:async uid=>{assert.equal(uid,'a');return state('ready','unknown');},
    request:()=>{requested++;return {state:'queued'};},
  });
  assert.equal(await player.toggleAccompaniment(),true);
  assert.equal(audio.src,'/audio/a?source=accompaniment');
  assert.equal(requested,0);
});

test('unknown capability permits a task; pure and explicit unavailability do not',async()=>{
  const {player,el,audio}=await makePlayer(true);
  const button=el('accompaniment'), requests=[];
  let info=state('none','unknown');
  player.setAccompanimentPort({getState:()=>info,
    request(uid,callback){requests.push({uid,callback});return {state:'queued'};}});
  assert.equal(button.disabled,true);
  player.commitAudio();
  assert.equal(button.disabled,false);
  assert.equal(player.toggleAccompaniment(),true);
  assert.equal(requests[0].uid,'a');
  player.toggleAccompaniment();
  requests[0].callback({state:'done',result:{has_vocals:true}});
  assert.equal(audio.src,'/audio/a');
  for(info of [state('pure','unknown'),state('none','unavailable')]){
    player.syncAccompaniment();
    assert.equal(button.disabled,true);
    assert.equal(player.toggleAccompaniment(),false);
    assert.equal(button.textContent,'伴奏：不可用');
  }
  assert.equal(requests.length,1);
});

test('failed cache preflight does not toast and permits retry',async()=>{
  const {player,el,audio,messages}=await makePlayer(true);
  player.commitAudio();
  let tries=0;
  player.setAccompanimentPort({getState:()=>state('none','unknown',false),refreshState:async()=>{
    if(++tries===1) throw new Error('offline');
    return state('ready','unknown');
  }});
  assert.equal(await player.toggleAccompaniment(),false);
  assert.equal(el('accompaniment').textContent,'伴奏：关');
  assert.equal(messages.length,0);
  assert.equal(await player.toggleAccompaniment(),true);
  assert.equal(audio.src,'/audio/a?source=accompaniment');
});

test('successful separation completion automatically switches to accompaniment',async()=>{
  const {player,audio,el}=await makePlayer(true);
  player.commitAudio();
  let terminal;
  player.setAccompanimentPort({getState:()=>state('none'),request:(uid,onTerminal)=>{
    assert.equal(uid,'a');
    terminal=onTerminal;
    return {state:'queued',jobId:'job-1'};
  }});
  assert.equal(player.toggleAccompaniment(),true);
  terminal({state:'done',jobId:'job-1',result:{has_vocals:true}});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(audio.src,'/audio/a?source=accompaniment');
  assert.equal(el('accompaniment').textContent,'伴奏：开');
});

test('background pure completion clears pending accompaniment intent and disables the button',async()=>{
  const {player,el}=await makePlayer(true);
  let info=state('none','unknown',true);
  player.setAccompanimentPort({getState:()=>info,
    request:()=>({state:'queued',jobId:'job-1'})});
  player.commitAudio();
  assert.equal(player.toggleAccompaniment(),true);
  assert.equal(el('accompaniment').textContent,'伴奏：开');
  info=state('pure','available',true);
  player.onAccompanimentStateChanged('b'); // another UID must not affect A
  assert.equal(el('accompaniment').textContent,'伴奏：开');
  player.onAccompanimentStateChanged('a');
  assert.equal(el('accompaniment').textContent,'伴奏：不可用');
  assert.equal(el('accompaniment').disabled,true);
  assert.equal(player.toggleAccompaniment(),false);
});

test('same-song reload invalidates an in-flight switch, keeps transforms, and clears loop',async()=>{
  const {player,audio,transforms,loopCommands}=await makePlayer(true);
  player.setAccompanimentPort({getState:()=>state('ready')});
  player.commitAudio();
  await player.applySpeed(0.8);
  await player.applyKey(-2);
  await player.toggleLineLoop();
  transforms.length=0;
  loopCommands.length=0;
  let release;
  const pending=new Promise(resolve=>{release=resolve;});
  let loads=0;
  audio.preload=()=>loads++===0?pending:Promise.resolve();
  const switching=player.toggleAccompaniment();
  player.loadSource(player.playingItem());
  assert.equal(audio.src,'/audio/a?source=accompaniment');
  release();
  assert.equal(await switching,false);
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(audio.src,'/audio/a?source=accompaniment');
  assert.equal(player.rate(),0.8);
  assert.equal(player.key(),-2);
  assert.equal(player.loopEnabled(),false);
  assert.deepEqual(transforms,[[0.8,-2]]);
  assert.deepEqual(loopCommands,[['/audio/a?source=accompaniment']]);
});

test('capability becoming unavailable during accompaniment preload does not mask unavailable',async()=>{
  const {player,audio,el}=await makePlayer(true);
  let info=state('ready','unknown');
  player.setAccompanimentPort({getState:()=>info});
  player.commitAudio();
  await new Promise(resolve=>setImmediate(resolve));
  let release;
  audio.preload=()=>new Promise(resolve=>{release=resolve;});
  const switching=player.toggleAccompaniment();
  await Promise.resolve();
  assert.equal(audio.src,'/audio/a?source=accompaniment');
  info=state('ready','unavailable');
  player.onAccompanimentStateChanged('a');
  assert.equal(el('accompaniment').textContent,'伴奏：不可用');
  assert.equal(el('accompaniment').disabled,true);
  release();
  assert.equal(await switching,true);
  assert.equal(audio.src,'/audio/a?source=accompaniment');
  // Once the accompaniment is actually loaded, it may always be turned off.
  assert.equal(el('accompaniment').textContent,'伴奏：开');
  assert.equal(el('accompaniment').disabled,false);
  audio.preload=async()=>{};
  assert.equal(await player.toggleAccompaniment(),true);
  assert.equal(audio.src,'/audio/a');
});

test('same-song native reset reapplies transform after a busy transform and loop toggle',async()=>{
  const {player,audio,controller,transforms,loopCommands}=await makePlayer(true);
  player.commitAudio();
  await new Promise(resolve=>setImmediate(resolve));
  await player.applySpeed(0.8);
  await player.applyKey(-2);
  let src=audio.src;
  let engineTransform=[0.8,-2], engineLoop=null;
  Object.defineProperty(audio,'src',{configurable:true,get:()=>src,set:value=>{
    src=String(value||'');
    engineTransform=[1,0];
    engineLoop=null;
    audio.currentTime=0;
    audio.loop=false;
  }});
  let releaseTransform;
  let blockNext=true;
  controller.setTransform=async(rate,key)=>{
    const target=audio.src;
    transforms.push([target,rate,key]);
    if(blockNext){
      blockNext=false;
      await new Promise(resolve=>{releaseTransform=resolve;});
    }
    if(audio.src===target) engineTransform=[rate,key];
  };
  controller.setLoop=async(...args)=>{loopCommands.push([audio.src,...args]);engineLoop=args;};
  const busy=player.applySpeed(0.9);
  player.loadSource({...player.playingItem(),audio:'/audio/a-reloaded'});
  await Promise.resolve();
  player.toggleLineLoop();
  releaseTransform();
  await busy;
  await new Promise(resolve=>setImmediate(resolve));
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(engineTransform[0],0.9);
  assert.equal(engineTransform[1],-2);
  assert.equal(player.loopEnabled(),true);
  assert.deepEqual(engineLoop,[-1,5,0]);
  assert.ok(transforms.some(([target,rate,key])=>target==='/audio/a-reloaded'
    && rate===0.9 && key===-2));
  assert.ok(loopCommands.some(([target])=>target==='/audio/a-reloaded'));
});

test('play from start uses the source-load barrier and does not shift the line loop',async()=>{
  const {player,seekOptions,loopCommands}=await makePlayer(true);
  player.commitAudio();
  await new Promise(resolve=>setImmediate(resolve));
  await player.toggleLineLoop();
  const originalLoop=loopCommands.at(-1);
  loopCommands.length=0;
  player.playFromStart();
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(seekOptions.at(-1)?.updateLoop,undefined);
  assert.deepEqual(originalLoop,['/audio/a',5,20,5]);
  assert.deepEqual(loopCommands,[['/audio/a']]);
  assert.equal(player.loopEnabled(),false);
});

test('failed automatic transform restore toasts and rolls back to engine defaults',async()=>{
  const {player,controller,messages}=await makePlayer(true);
  player.commitAudio();
  await new Promise(resolve=>setImmediate(resolve));
  await player.applySpeed(0.8);
  await player.applyKey(-2);
  const calls=[];
  controller.setTransform=async (rate,key)=>{
    calls.push([rate,key]);
    if(rate===0.8) throw new Error('restore failed');
  };
  messages.length=0;
  player.loadSource({...player.playingItem(),audio:'/audio/a-reloaded'});
  await new Promise(resolve=>setImmediate(resolve));
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(player.rate(),1);
  assert.equal(player.key(),0);
  assert.deepEqual(calls.at(-1),[1,0]);
  assert.equal(messages.length,1);
  assert.match(messages[0],/原生变速失败/);
});

test('start proceeds after an in-flight transform wait times out',async()=>{
  const {player,controller,seeks,logs}=await makePlayer(false,{transformWaitTimeoutMs:20});
  player.commitAudio();
  await new Promise(resolve=>setImmediate(resolve));
  controller.setTransform=()=>new Promise(()=>{});
  player.applySpeed(0.8);
  player.loadSource({...player.playingItem(),audio:'/audio/a-reloaded'});
  await new Promise(resolve=>setTimeout(resolve,50));
  player.playFromStart();
  await new Promise(resolve=>setTimeout(resolve,20));
  assert.ok(seeks.includes(0));
  assert.ok(logs.some(([kind])=>kind==='native_transform_timeout'));
});

test('failed source preload stops play-from-start before seek or play',async()=>{
  const {player,audio,seeks}=await makePlayer();
  audio.preload=async()=>{ throw new Error('load failed'); };
  player.commitAudio();
  player.playFromStart();
  await new Promise(resolve=>setImmediate(resolve));
  assert.deepEqual(seeks,[]);
});

test('explicit same-song reload uses native retry after a fatal source error',async()=>{
  const {player,audio,controller}=await makePlayer();
  player.commitAudio();
  let retries=0;
  audio.failed=true;
  controller.retryCurrentSource=async()=>{retries++;audio.failed=false;return true;};
  player.commitAudio();
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(retries,1);
  assert.equal(audio.src,'/audio/a');
});

test('user seek, speed, loop and play during a source switch are applied after it completes',async()=>{
  const {player,audio,controller,transforms,seeks,loopCommands}=await makePlayer(true,{transitionState:true});
  player.setAccompanimentPort({getState:()=>state('ready')});
  player.commitAudio();
  await new Promise(resolve=>setImmediate(resolve));
  let release;
  audio.preload=()=>new Promise(resolve=>{release=resolve;});
  const switching=player.toggleAccompaniment();
  await Promise.resolve();
  assert.equal(audio.src,'/audio/a?source=accompaniment');
  player.seekToClientX(120);
  await player.applySpeed(0.8);
  await player.toggleLineLoop();
  player.togglePlayPause();
  controller.setVolume(0.6);
  controller.setMuted(true);
  await new Promise(resolve=>setImmediate(resolve));
  release();
  assert.equal(await switching,true);
  assert.equal(audio.src,'/audio/a?source=accompaniment');
  assert.equal(seeks.at(-1),10);
  assert.deepEqual(transforms.at(-1),[0.8,0]);
  assert.equal(player.loopEnabled(),true);
  assert.deepEqual(loopCommands.at(-1),['/audio/a?source=accompaniment',5,20,10]);
  assert.equal(audio.paused,false);
  assert.equal(audio.volume,0.6);
  assert.equal(audio.muted,true);
});

test('seek during source switch restores an already-active native loop at latest seek position',async()=>{
  const {player,audio,controller,loopCommands}=await makePlayer(true,{transitionState:true});
  player.setAccompanimentPort({getState:()=>state('ready')});
  player.commitAudio();
  await new Promise(resolve=>setImmediate(resolve));
  await player.toggleLineLoop();
  assert.equal(player.loopEnabled(),true);
  let release;
  audio.preload=()=>new Promise(resolve=>{release=resolve;});
  const switching=player.toggleAccompaniment();
  await Promise.resolve();
  player.seekToClientX(120);
  await new Promise(resolve=>setImmediate(resolve));
  release();
  assert.equal(await switching,true);
  assert.equal(player.loopEnabled(),true);
  assert.deepEqual(loopCommands.at(-1),['/audio/a?source=accompaniment',5,20,10]);
});

test('source switch seek into another sentence rebuilds loop at its target',async()=>{
  const rows=[{t:2,text:'first'},{t:5,text:'second'},{t:40,text:'last'}];
  const {player,audio,loopCommands}=await makePlayer(true,{transitionState:true,rows});
  player.setAccompanimentPort({getState:()=>state('ready')});
  player.commitAudio();
  await new Promise(resolve=>setImmediate(resolve));
  audio.currentTime=10;
  await player.toggleLineLoop();
  let release;
  audio.preload=()=>new Promise(resolve=>{release=resolve;});
  const switching=player.toggleAccompaniment();
  await Promise.resolve();
  player.seekToClientX(40); // duration 20 => target 2, first sentence [2,5]
  release();
  assert.equal(await switching,true);
  assert.equal(player.loopRow(),0);
  assert.deepEqual(loopCommands.at(-1),['/audio/a?source=accompaniment',2,5,2]);
});

test('an enabled loop follows the target sentence instead of shifting its old span',async()=>{
  const rows=[{t:2,text:'first'},{t:5,text:'second'},{t:40,text:'last'}];
  const {player,audio,loopCommands}=await makePlayer(true,{rows,duration:60});
  player.commitAudio();
  await new Promise(resolve=>setImmediate(resolve));
  audio.currentTime=5;
  await player.toggleLineLoop();
  assert.deepEqual(loopCommands.at(-1),['/audio/a',5,40,5]);
  await player.seekPlayback(10);
  assert.deepEqual(loopCommands.at(-1),['/audio/a',5,40,10]);
  await player.seekPlayback(2);
  assert.equal(player.loopRow(),0);
  assert.deepEqual(loopCommands.at(-1),['/audio/a',2,5,2]);
});

test('seek while loop is off does not create a loop; later enabling uses current sentence',async()=>{
  const rows=[{t:2,text:'first'},{t:5,text:'second'},{t:40,text:'last'}];
  const {player,audio,loopCommands}=await makePlayer(true,{rows,duration:60});
  player.commitAudio();
  await new Promise(resolve=>setImmediate(resolve));
  await player.seekPlayback(2);
  assert.deepEqual(loopCommands,[]);
  await player.toggleLineLoop();
  assert.equal(player.loopRow(),0);
  assert.deepEqual(loopCommands.at(-1),['/audio/a',2,5,2]);
});

test('seek recomputes loop after loop is enabled while native seek is pending',async()=>{
  let release;
  const gate=new Promise(resolve=>{release=resolve;});
  const {player,audio,loopCommands}=await makePlayer(true,{duration:60,seekGate:gate});
  player.commitAudio();
  await new Promise(resolve=>setImmediate(resolve));
  const pending=player.seekPlayback(10);
  await Promise.resolve();
  await player.toggleLineLoop();
  release();
  assert.equal(await pending,true);
  assert.equal(player.loopRow(),2);
  assert.deepEqual(loopCommands.at(-1),['/audio/a',5,40,10]);
});

test('relative seeks during source transition accumulate from the latest requested position',async()=>{
  const rows=[{t:2,text:'first'},{t:5,text:'second'},{t:40,text:'last'}];
  const {player,audio,seeks}=await makePlayer(true,{transitionState:true,rows,duration:60});
  player.setAccompanimentPort({getState:()=>state('ready')});
  player.commitAudio();
  await new Promise(resolve=>setImmediate(resolve));
  let release;
  audio.preload=()=>new Promise(resolve=>{release=resolve;});
  const switching=player.toggleAccompaniment();
  await Promise.resolve();
  await player.seekBy(10);
  await player.seekBy(10);
  release();
  assert.equal(await switching,true);
  assert.ok(seeks.includes(25));
});

test('line click and playLine choose loop sentence from their target time',async()=>{
  const rows=[{t:2,text:'first'},{t:5,text:'second'},{t:40,text:'last'}];
  const {player,loopCommands}=await makePlayer(true,{transitionState:true,rows,duration:60});
  player.commitAudio();
  await new Promise(resolve=>setImmediate(resolve));
  await player.toggleLineLoop();
  player.seekIdx(2);
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(player.loopRow(),2);
  assert.deepEqual(loopCommands.at(-1),['/audio/a',40,48,40]);
  await player.playLine(0);
  assert.equal(player.loopRow(),0);
  assert.deepEqual(loopCommands.at(-1),['/audio/a',2,5,2]);
});

test('closing a playing-song loop while viewing another song does not switch the view or position',async()=>{
  const otherRows=[{t:1,text:'B first'},{t:3,text:'B second'},{t:8,text:'B last'}];
  const {player,audio,loopCommands,browseOther}=await makePlayer(true,{duration:60,otherRows});
  player.commitAudio();
  await new Promise(resolve=>setImmediate(resolve));
  audio.currentTime=10;
  await player.toggleLineLoop();
  browseOther(otherRows);
  await player.syncNativeLoop({from:10});
  assert.deepEqual(loopCommands.at(-1),['/audio/a',5,40,10]);
  loopCommands.length=0;
  const position=audio.currentTime, paused=audio.paused;
  await player.toggleLineLoop();
  assert.equal(player.isSelfPlaying(),false);
  assert.equal(player.loopEnabled(),false);
  assert.equal(player.loopRow(),-1);
  assert.equal(audio.currentTime,position);
  assert.equal(audio.paused,paused);
  assert.deepEqual(loopCommands,[['/audio/a']]);
});

test('opening a playing-song loop while viewing another song returns to A and uses A timeline',async()=>{
  const rows=[{t:2,text:'A first'},{t:5,text:'A second'},{t:40,text:'A last'}];
  const otherRows=[{t:1,text:'B first'},{t:3,text:'B second'},{t:8,text:'B last'}];
  const {player,audio,loopCommands,browseOther}=await makePlayer(true,{rows,otherRows,duration:60});
  player.commitAudio();
  await new Promise(resolve=>setImmediate(resolve));
  audio.currentTime=10;
  browseOther(otherRows);
  await player.toggleLineLoop();
  assert.equal(player.isSelfPlaying(),true);
  assert.equal(player.loopRow(),1);
  assert.deepEqual(loopCommands.at(-1),['/audio/a',5,40,10]);
  assert.equal(audio.paused,true);
});

test('playing C from the B view then returning to B seeks against C timeline',async()=>{
  const bRows=[{t:1,text:'B first'},{t:3,text:'B second'},{t:8,text:'B last'}];
  const cRows=[{t:3,text:'C first'},{t:11,text:'C second'},{t:30,text:'C last'}];
  const {player,audio,loopCommands,browseOther}=await makePlayer(true,{otherRows:bRows,
    timelines:{c:{rows:cRows,offset:0}},duration:60});
  player.commitAudio();
  await new Promise(resolve=>setImmediate(resolve));
  browseOther(bRows);
  player.loadSource({uid:'c',title:'Song C',audio:'/audio/c'});
  audio.currentTime=5;
  await player.toggleLineLoop(); // jumps to C and captures C's timeline
  assert.deepEqual(loopCommands.at(-1),['/audio/c',3,11,5]);
  browseOther(bRows);
  await player.seekPlayback(12);
  assert.equal(player.loopRow(),1);
  assert.deepEqual(loopCommands.at(-1),['/audio/c',11,30,12]);
});

test('edited playing-song rows and offset refresh cache before switching to another view',async()=>{
  const rows=[{t:2,text:'A first'},{t:5,text:'A second'},{t:40,text:'A last'}];
  const editedRows=[{t:10,text:'A edited first'},{t:20,text:'A edited second'},{t:50,text:'A edited last'}];
  const bRows=[{t:1,text:'B first'},{t:3,text:'B second'},{t:8,text:'B last'}];
  const {player,audio,loopCommands,browseOther,setVisibleTimeline}=await makePlayer(true,{rows,duration:60});
  player.commitAudio();
  await new Promise(resolve=>setImmediate(resolve));
  audio.currentTime=10;
  await player.toggleLineLoop();
  setVisibleTimeline(editedRows,3); // edited timestamps and LRC offset are both part of the timeline
  assert.equal(player.refreshPlayingTimeline(),true);
  browseOther(bRows,100);
  await player.seekPlayback(25);
  assert.equal(player.loopRow(),1);
  assert.deepEqual(loopCommands.at(-1),['/audio/a',23,53,25]);
});

test('sentence selection follows idxAt across metadata, blank lines, edges and short final duration',async()=>{
  const rows=[
    {t:0,kind:'metadata',text:'credit'},
    {t:1,kind:'blank',text:''},
    {t:2,text:'first'},
    {t:4,kind:'blank',text:''},
    {t:5,text:'second'},
    {t:40,text:'last'},
  ];
  const {player,audio,loopCommands}=await makePlayer(true,{rows,duration:43});
  player.commitAudio();
  await new Promise(resolve=>setImmediate(resolve));
  audio.currentTime=2;
  await player.toggleLineLoop();
  assert.equal(player.loopRow(),2);
  assert.deepEqual(loopCommands.at(-1),['/audio/a',2,5,2]);
  await player.seekPlayback(0); // before first playable line falls back to the first sentence
  assert.equal(player.loopRow(),2);
  assert.deepEqual(loopCommands.at(-1),['/audio/a',2,5,2]);
  await player.seekPlayback(4); // blank timestamp inherits idxAt's previous playable row
  assert.equal(player.loopRow(),2);
  assert.deepEqual(loopCommands.at(-1),['/audio/a',2,5,4]);
  await player.seekPlayback(5); // exact sentence boundary selects the next row
  assert.equal(player.loopRow(),4);
  assert.deepEqual(loopCommands.at(-1),['/audio/a',5,40,5]);
  await player.seekPlayback(42); // final sentence uses start + 8, clamped to duration
  assert.equal(player.loopRow(),5);
  assert.deepEqual(loopCommands.at(-1),['/audio/a',40,43,42]);
  await player.seekPlayback(43); // after the final lyric remains on the last sentence
  assert.equal(player.loopRow(),5);
  assert.deepEqual(loopCommands.at(-1),['/audio/a',40,43,43]);
});

test('failed latest-state application stops without loading the original source',async()=>{
  const rows=[{t:2,text:'first'},{t:5,text:'second'},{t:40,text:'last'}];
  const {player,audio,controller,el,messages,logs,seeks,loopCommands}=await makePlayer(true,{transitionState:true,rows});
  player.setAccompanimentPort({getState:()=>state('ready')});
  player.commitAudio();
  await new Promise(resolve=>setImmediate(resolve));
  audio.currentTime=10;
  await player.toggleLineLoop();
  loopCommands.length=0;
  const seekSong=controller.seekSong;
  let release;
  const loading=new Promise(resolve=>{release=resolve;});
  const loaded=[];
  audio.preload=()=>{loaded.push(audio.src);return loading;};
  const switching=player.toggleAccompaniment();
  await Promise.resolve();
  player.seekToClientX(40);
  let failLatestOnce=true;
  controller.seekSong=async(time,options)=>{
    if(options?.reportFailure===false && failLatestOnce){
      failLatestOnce=false;
      throw new Error('latest seek failed');
    }
    return seekSong(time,options);
  };
  release();
  assert.equal(await switching,false);
  assert.equal(audio.src,'');
  assert.equal(seeks.at(-1),2);
  assert.deepEqual(loaded,['/audio/a?source=accompaniment']);
  assert.equal(el('accompaniment').textContent,'伴奏：关');
  assert.equal(messages.length,1);
  assert.equal(logs.filter(([kind])=>kind==='accompaniment_switch').length,1);
});

for(const action of ['close','change song']){
  test(`stale cache preflight after ${action} cannot start a task or switch source`,async()=>{
    const {player,audio,browseOther,messages}=await makePlayer(true);
    player.commitAudio();
    let finish;
    player.setAccompanimentPort({getState:()=>state('none','unknown',false),
      refreshState:()=>new Promise(resolve=>{finish=resolve;}),
      request:()=>assert.fail('stale task')});
    const pending=player.toggleAccompaniment();
    if(action==='close') player.toggleAccompaniment();
    else {browseOther();player.commitAudio();}
    finish(state(action==='close'?'none':'ready'));
    assert.equal(await pending,false);
    assert.equal(audio.src,action==='close'?'/audio/a':'/audio/b');
    assert.equal(messages.length,0);
  });
}

test('failed source switch stops without loading or restoring the previous source',async()=>{
  const {player,audio,controller,el,logs,messages}=await makePlayer(true);
  player.setAccompanimentPort({getState:()=>state('ready')});
  player.commitAudio();
  const loads=[];
  audio.preload=async()=>{loads.push(audio.src);throw new Error('load failed');};
  assert.equal(await player.toggleAccompaniment(),false);
  assert.equal(audio.src,'');
  assert.deepEqual(loads,['/audio/a?source=accompaniment']);
  assert.equal(el('accompaniment').textContent,'伴奏：关');
  assert.equal(logs[0][0],'accompaniment_switch');
  assert.equal(logs.find(([kind])=>kind==='accompaniment_switch')?.[3].finalSource,null);
  assert.equal(messages.length,1);
  assert.match(messages[0],/已停止播放/);
});

test('a failed target transform stops playback without restoring the previous source',async()=>{
  const {player,audio,controller,el,logs,messages}=await makePlayer(true,{transitionState:true});
  player.setAccompanimentPort({getState:()=>state('ready')});
  player.commitAudio();
  controller.setTransform=async()=>{throw new Error('transform failed');};
  let release;
  audio.preload=()=>new Promise(resolve=>{release=resolve;});
  const switching=player.toggleAccompaniment();
  await Promise.resolve();
  controller.recordUserIntent({rate:0.8});
  release();
  assert.equal(await switching,false);
  assert.equal(audio.src,'');
  assert.equal(el('accompaniment').textContent,'伴奏：关');
  assert.equal(logs.find(([kind])=>kind==='accompaniment_switch')?.[3].finalSource,null);
  assert.equal(messages.length,1);
  assert.match(messages[0],/已停止播放/);
});

test('a failed user transform restores the transition intent to the last confirmed values',async()=>{
  const {player,controller}=await makePlayer(true,{transitionState:true});
  player.commitAudio();
  controller.beginSourceTransition({playing:false},'target-token');
  controller.setTransform=async()=>{throw new Error('transform unavailable');};
  assert.equal(await player.applySpeed(0.8),false);
  assert.equal(controller.sourceTransitionState('target-token').rate,1);
  assert.equal(controller.sourceTransitionState('target-token').key,0);
});

test('timeline refresh keeps a loop intent while duration is unknown and metadata rebuilds it',async()=>{
  const {player,controller,loopCommands}=await makePlayer(false,{duration:0,
    rows:[{t:2,text:'first'},{t:5,text:'second'}]});
  let duration=0;
  controller.playbackContext=()=>({time:3,duration});
  controller.duration=()=>duration;
  player.commitAudio();
  assert.equal(await player.toggleLineLoop(),undefined);
  assert.equal(player.loopEnabled(),true);
  player.refreshPlayingTimeline();
  assert.equal(player.loopEnabled(),true);
  assert.equal(player.loopRow(),0);
  duration=20;
  player.refreshPlayingTimeline();
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(player.loopEnabled(),true);
  assert.ok(loopCommands.some(([,start,end])=>start===2&&end===5));
});

test('failed target stops once and leaves explicit reload available',async()=>{
  const {player,audio,el,logs,messages}=await makePlayer(true);
  const refreshed=[];
  player.setAccompanimentPort({getState:()=>state('ready'),
    refreshState:(uid,opts)=>{refreshed.push([uid,opts]);return Promise.resolve();}});
  player.commitAudio();
  await player.toggleAccompaniment();
  let loads=0,pauses=0;
  audio.preload=async()=>{throw new Error(`fail ${++loads}`);};
  audio.pause=()=>{pauses++;};
  assert.equal(await player.toggleAccompaniment(),false);
  assert.equal(pauses,1);
  assert.equal(loads,1);
  assert.equal(audio.src,'');
  assert.equal(el('accompaniment').textContent,'伴奏：关');
  assert.equal(logs[0][3].finalSource,null);
  assert.equal(messages.length,1);
  assert.match(messages[0],/已停止播放/);
  assert.equal(refreshed.length,1);
  assert.equal(refreshed[0][0],'a');
  assert.equal(refreshed[0][1].force,true);
  audio.preload=async()=>{};
  player.commitAudio();
  assert.equal(audio.src,'/audio/a');
});

test('failed pause is not claimed as rollback recovery',async()=>{
  const {player,audio,messages}=await makePlayer(true);
  player.setAccompanimentPort({getState:()=>state('ready')});
  player.commitAudio();
  await player.toggleAccompaniment();
  audio.preload=async()=>{throw new Error('target load failed');};
  audio.pause=async()=>{throw new Error('pause failed');};
  assert.equal(await player.toggleAccompaniment(),false);
  assert.match(messages[0],/已停止播放/);
});

test('failed target seek clears source and turns accompaniment off without rollback',async()=>{
  const {player,audio,controller,el,logs,messages}=await makePlayer(true);
  player.setAccompanimentPort({getState:()=>state('ready')});
  player.commitAudio();
  const seek=controller.seekSong;
  controller.seekSong=async(...args)=>{
    if(audio.src.includes('source=accompaniment')) throw new Error('target seek failed');
    return seek(...args);
  };
  audio.preload=async()=>{
    if(audio.src==='/audio/a') throw new Error('old source must not be loaded');
  };
  let pauses=0;
  audio.pause=()=>{pauses++;audio.paused=true;};
  assert.equal(await player.toggleAccompaniment(),false);
  assert.equal(pauses,1);
  assert.equal(audio.src,'');
  assert.equal(el('accompaniment').textContent,'伴奏：关');
  assert.equal(logs[0][3].finalSource,null);
  assert.equal(logs[0][3].finalSource,null);
  assert.equal(messages.length,1);
  assert.match(messages[0],/已停止播放/);
});

test('canceling vocals retries once; a later failure returns the button to off',async()=>{
  const {player,audio,el,messages}=await makePlayer(true);
  player.commitAudio();
  const requests=[];
  player.setAccompanimentPort({
    getState:()=>state('none'),
    request:(uid,onTerminal)=>{
      requests.push({uid,onTerminal});
      return {state:requests.length===1?'canceling':'queued',jobId:'job-'+requests.length};
    },
  });
  assert.equal(player.toggleAccompaniment(),true);
  assert.equal(player.playingItem().uid,'a');
  assert.equal(messages.at(-1),'人声分离正在取消，完成后自动重新开始');
  requests[0].onTerminal({state:'canceled',jobId:'job-1',retryable:true,userCanceled:false});
  assert.equal(requests.length,2);
  assert.equal(el('accompaniment').textContent,'伴奏：开');
  requests[1].onTerminal({state:'failed',jobId:'job-2',retryable:false,userCanceled:false});
  assert.equal(el('accompaniment').textContent,'伴奏：关');
  assert.equal(audio.src,'/audio/a');
});

for (const outcome of ['already applied', 'late success', 'late rejection']) {
  test(`switching songs resets transform and loop with ${outcome}`, async () => {
    const {player, audio, controller, el, browseOther, loopCommands, messages} = await makePlayer(true);
    const transformCommands = [];
    let respondToOldRequest;
    controller.setTransform = async (rate, key) => {
      transformCommands.push([audio.src, rate, key]);
      if (rate === 0.8 && audio.src === '/audio/a') {
        await new Promise((resolve, reject) => { respondToOldRequest = {resolve, reject}; });
      }
    };

    player.commitAudio();
    await new Promise(resolve=>setImmediate(resolve));
    await player.applyKey(3);
    await player.applySpeed(1.2);
    await player.toggleLineLoop();
    assert.deepEqual([player.key(), player.rate(), player.loopEnabled()], [3, 1.2, true]);

    let oldRequest;
    if (outcome !== 'already applied') {
      oldRequest = player.applySpeed(0.8);
      await player.applySpeed(0.9); // Queued for A while its first transform is in flight.
      assert.equal(el('rate').disabled, true);
    }

    const messageCount = messages.length;
    browseOther();
    player.commitAudio();
    assert.equal(audio.src, '/audio/b');
    assert.deepEqual([player.key(), player.rate(), player.loopEnabled()], [0, 1, false]);
    assert.equal(el('loop').textContent, '单句循环：关');
    const disabledOnSwitch = el('rate').disabled;

    if (oldRequest) {
      if (outcome === 'late success') respondToOldRequest.resolve(null);
      else respondToOldRequest.reject(new Error('原生音频请求已取消'));
      await oldRequest;
    }

    await player.toggleLineLoop();
    assert.deepEqual([player.key(), player.rate(), player.loopEnabled()], [0, 1, true]);
    assert.equal(el('loop').textContent, '单句循环：开');
    assert.equal(el('speedpick').textContent, '1.0×');
    assert.equal(el('keypick').textContent, '原调');
    assert.equal(disabledOnSwitch, false);
    for (const control of ['rate', 'speedpick', 'keypick']) {
      assert.equal(el(control).disabled, false);
    }
    assert.equal(messages.length, messageCount);
    assert.deepEqual(transformCommands.filter(([src]) => src === '/audio/b'), []);
    const aLoopCommands=loopCommands.filter(([src])=>src==='/audio/a');
    const bLoopCommands=loopCommands.filter(([src])=>src==='/audio/b');
    assert.deepEqual(aLoopCommands.filter(([, ...args])=>args.length===3),
      [['/audio/a',5,20,5]]);
    assert.deepEqual(aLoopCommands.filter(([, ...args])=>args.length===0), [['/audio/a']]);
    assert.deepEqual(bLoopCommands, [['/audio/b',5,20,5]]);

    await player.applyKey(-2);
    assert.deepEqual(transformCommands.at(-1), ['/audio/b', 1, -2]);
  });
}

test('player view paints transport and ticks and converts pointer position without owning a seek', async () => {
  const {player, el, browseOther, seeks} = await makePlayer(true);
  player.commitAudio();
  assert.equal(el('ttl').textContent, '▶ Song A · Artist');
  assert.equal(el('prev').disabled, false);
  assert.equal(el('backplaying').hidden, true);
  assert.deepEqual(el('ticks').children.map(tick => tick.style.left), ['0%', '25%', '100%']);

  player.paintTransport();
  assert.equal(el('tcur').textContent, '0:05');
  assert.equal(el('tdur').textContent, '0:20');
  assert.equal(el('fill').style.width, '25%');
  assert.equal(el('thumb').style.left, '25%');
  assert.equal(el('play2ico').textContent, '▶');
  assert.equal(el('mute').textContent, '🔇');

  browseOther();
  player.paintTicks();
  player.syncBackPlaying();
  assert.equal(el('ticks').children.length, 0);
  assert.equal(el('backplaying').hidden, false);
  player.seekToClientX(70);
  player.seekToClientX(400);
  assert.deepEqual(seeks, [5,20]);
});

test('player view highlights reader and editor lines with their own scroll rules', async () => {
  const {player, audio, readers, editors, side, enterEditor, selectEditor, current} = await makePlayer(true);
  player.highlight(2);
  assert.equal(current(), 2);
  assert.equal(readers[2].classList.contains('on'), true);
  assert.deepEqual(readers[2].scrolls, ['center']);
  player.highlight(1); // Metadata clears the reader highlight without scrolling.
  assert.equal(readers.some(row => row.classList.contains('on')), false);
  assert.deepEqual(readers[1].scrolls, []);
  assert.deepEqual(side, [2,1]);

  enterEditor();
  player.highlight(0);
  assert.equal(editors[0].classList.contains('cur'), true);
  assert.deepEqual(editors[0].scrolls, ['nearest']);
  audio.paused=false;
  player.highlight(2);
  assert.equal(editors[0].classList.contains('cur'), false);
  assert.equal(editors[2].classList.contains('cur'), true);
  assert.deepEqual(editors[2].scrolls, []);
  audio.paused=true;
  selectEditor();
  player.highlight(1);
  assert.deepEqual(editors[1].scrolls, []);
  assert.deepEqual(side, [2,1]);
});

test('play mode and value menu controls invoke the existing player commands', async () => {
  const {player, el, body, transforms, modeSaves} = await makePlayer(true);
  player.bindPlayMode();
  assert.match(el('songloop').innerHTML, /列表循环/);
  el('songloop').onclick();
  assert.equal(player.playMode(), 'one');
  assert.deepEqual(modeSaves, [['/api/play_mode','one']]);
  assert.match(el('songloop').innerHTML, /单曲循环/);

  player.setSpeedUI(1, false);
  player.openSpeedPicker();
  assert.equal(body.children.length, 0); // No speed target yet.
  player.commitAudio();
  player.openSpeedPicker();
  const [speedMenu] = body.children;
  assert.equal(speedMenu.className, 'valmenu');
  assert.equal(speedMenu.style.left, '212px');
  assert.equal(speedMenu.style.top, '64px');
  assert.equal(speedMenu.children.find(b => b.classList.contains('on')).textContent, '1.0×');

  player.openKeyPicker(); // Opening another picker removes the speed menu.
  assert.equal(body.children.length, 1);
  const [keyMenu] = body.children;
  assert.notEqual(keyMenu, speedMenu);
  assert.equal(keyMenu.children.find(b => b.classList.contains('on')).textContent, '原调');
  el('rate').value='0.8'; // An updated range value must be used when changing pitch.
  let stopped = false;
  keyMenu.children.find(b => b.textContent==='-2').onclick({stopPropagation() { stopped=true; }});
  assert.equal(stopped, true);
  assert.equal(body.children.length, 0);
  assert.equal(el('rate').disabled, true);
  assert.deepEqual(transforms, [[0.8,-2]]);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(player.key(), -2);
  assert.equal(el('keypick').textContent, '-2');
  assert.equal(el('rate').disabled, false);

  player.openSpeedPicker();
  body.children[0].children.find(b => b.textContent==='1.25×').onclick({stopPropagation() {}});
  assert.equal(el('rate').value, '1.25');
  assert.deepEqual(transforms.at(-1), [1.25,-2]);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(player.rate(), 1.25);
  assert.equal(el('speedpick').textContent, '1.25×');
});
