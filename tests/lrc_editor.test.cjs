const assert = require('node:assert/strict');
const {getEventListeners} = require('node:events');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const test = require('node:test');
const vm = require('node:vm');
const {loadModule, staticDir} = require('./helpers/frontend.cjs');

function deferred() {
  let resolve;
  const promise = new Promise(r => { resolve = r; });
  return {promise, resolve};
}

async function player(checkBridge, nativeState = () => ({})) {
  const elements = new Map();
  const classes = {add() {}, remove() {}, toggle() {}};
  const handlers = new Map();
  const playlistHandlers = new Map();
  const window = new EventTarget();
  const document = {
    getElementById(id) {
      if (!elements.has(id)) elements.set(id, {
        addEventListener(type, handler) { if (id === 'list') playlistHandlers.set(type, handler); },
        getContext() {}, querySelectorAll: () => [],
        appendChild() {}, dispatchEvent(ev) {
          const fn = this['on' + ev.type];
          if (typeof fn === 'function') fn({target: this, type: ev.type});
          return true;
        }, classList: classes, textContent: '', style: {}
      });
      return elements.get(id);
    },
    body: {classList: classes},
    createDocumentFragment: () => ({appendChild() {}}),
    createElement: () => ({style: {}, appendChild() {}}),
    querySelector: () => null,
    querySelectorAll: () => [],
    addEventListener(event, handler) {
      if (!handlers.has(event)) handlers.set(event, []);
      handlers.get(event).push(handler);
    },
    removeEventListener(event, handler) {
      handlers.set(event, (handlers.get(event) || []).filter(fn => fn !== handler));
    }
  };
  const calls = [];
  const requests = [];
  let audioSeq = 0;
  let audioLoadId = null;
  const context = vm.createContext({
    document, window, requestAnimationFrame() {},
    Event: class { constructor(type, opts={}) { this.type=type; Object.assign(this, opts); } },
    setTimeout() {}, clearTimeout() {}, setInterval() {}, clearInterval() {}, messages: [],
    fetch(path, options) {
      // 模拟 v1 原生音频回执和事件批次。
      if (path === '/api/native_audio') {
        const body = JSON.parse(options && options.body || '{}');
        if (body.action === 'events') return Promise.resolve({ok: true,
          json: async () => ({ok: true, epoch: 'test', reset: false, events: [], cursor: audioSeq})});
        const seq = ++audioSeq;
        if (body.action === 'load') audioLoadId = seq;
        const ipc = {v: 1, epoch: 'test', seq, load_id: audioLoadId};
        return Promise.resolve({ok: true,
          json: async () => ({ok: true, ipc, state: 'paused',
            current: body.action === 'seek' ? (body.seconds || 0) : 0,
            duration: 10, volume: 1, rate: 1, pitch: 0, loop: false, ended: false, ...nativeState(body)})});
      }
      // 播放引擎预载 / 人声状态请求不参与断言（测试环境没有这些后端）
      if (path.startsWith('/audio/')) return Promise.resolve({ok: false, status: 404,
        arrayBuffer: async () => new ArrayBuffer(0)});
      if (path === '/api/vocals/model') return Promise.resolve({ok:true,
        json:async()=>({state:'idle',available:true,reason:null,modelState:'idle'})});
      if (path === '/api/jobs' && JSON.parse(options?.body || '{}').kind==='rematch') {
        calls.push({path, body:JSON.parse(options.body)});
        const pending = deferred();
        requests.push(pending);
        return pending.promise.then(data => ({ok:true, json:async()=>data}));
      }
      if (path.startsWith('/api/jobs') && path.endsWith('/cancel')) {
        calls.push({path, body:JSON.parse(options?.body || '{}')});
        return Promise.resolve({ok:true, json:async()=>({ok:true, job:{state:'canceling'}})});
      }
      if (path.startsWith('/api/jobs')) return Promise.resolve({ok: true, json: async () => ({id:'job', state:'done', result:{state:'done'}})});
      if (path === '/api/pl' && !options) return Promise.resolve({ok: true, json: async () => []});
      calls.push({path, body: options ? JSON.parse(options.body) : undefined});
      const pending = deferred();
      requests.push(pending);
      return pending.promise.then(data => ({ok: true, json: async () => data}));
    }
  });
  const editorState = {}, viewedState = {}, playingState = {}, libraryState = {};
  const fixture = {activeWaveSource:'mix', waveLoads:[], waveHasData:false};
  const run = code => vm.runInContext(`with (fixture) { ${code}\n }`, context);
  context.fixture = fixture;
  if (checkBridge) {
    // Verify the unmodified production module, without any substituted owners.
    const namespace = await loadModule(context, 'app.js');
    checkBridge(context.window, namespace, handlers);
    return;
  }
  const [ui, http, lyrics, reader, audio, controller, playback, library, editor, session, rows, waveform, vocals, workflows] = await Promise.all([
    'ui.js', 'platform/http.js', 'lyrics/document.js', 'lyrics/reader-view.js',
    'playback/native-audio.js', 'playback/controller.js', 'playback/player.js', 'library.js',
    'editor/view.js', 'editor/session.js', 'editor/rows.js', 'waveform.js', 'vocals.js', 'workflows.js',
  ].map(path => loadModule(context, path)));
  const forward = name => (...args) => fixture[name](...args);
  const exposed = (owner, names) => { for (const name of names) fixture[name] = owner[name]; };
  const substitutes = {
    './ui.js': {createUi(ports) {
      const view = ui.createUi(ports);
      fixture.done = msg => context.messages.push(msg);
      exposed(view, ['flash', 'busy', 'creditHtml', 'uiConfirm', 'uiLrcConflict']);
      return {...view, done: forward('done'), busy: forward('busy'),
        flash: msg => context.messages.push(msg), uiConfirm: forward('uiConfirm'), uiLrcConflict: forward('uiLrcConflict')};
    }},
    './platform/http.js': {createApi(ports) {
      const service = http.createApi(ports);
      exposed(service, ['api', 'reportClientError']);
      return {...service, api: forward('api')};
    }},
    './lyrics/document.js': {createLyricsDocument(ports) {
      const doc = lyrics.createLyricsDocument(ports, viewedState);
      exposed(doc, ['waitJob', 'persistCurrentLyrics', 'openRematchMenu', 'cancelRematch']);
      return doc;
    }},
    './lyrics/reader-view.js': {createReader(ports) {
      const view = reader.createReader(ports);
      exposed(view, ['applyEdit', 'clearMenus', 'lockRematch']);
      return {...view, clearMenus:forward('clearMenus'), lockRematch:forward('lockRematch')};
    }},
    './playback/native-audio.js': {createNativeAudio(ports) {
      return fixture.audio = audio.createNativeAudio(ports);
    }},
    './playback/controller.js': {...controller, createPlaybackController(ports) {
      return fixture.controller = controller.createPlaybackController(ports);
    }},
    './playback/player.js': {...playback, createPlayer(ports) {
      const player = playback.createPlayer({...ports, playing: playingState});
      exposed(player, ['idxAt', 'navItems', 'nextIdx', 'setPlayMode', 'cyclePlayMode', 'stepSong',
        'takeShuffleUid', 'playTarget', 'syncNativeLoop', 'setSpeedUI', 'selectLine']);
      exposed(playback, ['SPEED_VALUES', 'speedLabel']);
      return player;
    }},
    './library.js': {createLibrary(ports) { return library.createLibrary(ports, libraryState); }},
    './editor/view.js': {createEditorView(ports) {
      const view = editor.createEditorView({...ports, draft: editorState});
      exposed(view, ['markDirty', 'snapshot', 'undo', 'redo', 'openLrcEditor', 'rowHtml', 'lrcText',
        'beginTextEdit', 'lrcPayload', 'mergeSavedIds', 'updateTransRow', 'renderLrcTable',
        'replaceLrc', 'timeFitsRow', 'timeFitsInsert']);
      return view;
    }},
    './editor/session.js': {createEditorSession(ports) {
      const save = session.createEditorSession(ports);
      exposed(save, ['saveLrc', 'resolveLrcConflict']);
      return save;
    }},
    './waveform.js': {createWaveform(ports) {
      const view = waveform.createWaveform(ports);
      fixture.waveform=view;
      Object.assign(fixture, {
        syncWaveSource() { fixture.waveLoads.push(fixture.activeWaveSource); },
        measureCanvas() {}, syncWaveLabels() {}, syncFollow() {},
      });
      return {...view, hasData:()=>fixture.waveHasData,
        clear:()=>{ view.clear(); fixture.waveHasData=false; },
        syncSource: forward('syncWaveSource'), measureCanvas: forward('measureCanvas'),
        syncWaveLabels: forward('syncWaveLabels'), syncFollow: forward('syncFollow')};
    }},
    './vocals.js': {createVocals(ports) {
      const service = vocals.createVocals(ports);
      fixture.startVocals = service.startVocals;
      return {...service, startVocals: forward('startVocals')};
    }},
    './workflows.js': {...workflows, createViewWorkflows(ports) {
      const service = workflows.createViewWorkflows(ports);
      fixture.load = service.switchViewedSong;
      return {...service, switchViewedSong: forward('load')};
    }},
  };
  await loadModule(context, 'app.js', path => substitutes[path]);
  exposed(rows, ['rowKind', 'editorRowIndex', 'splitRow', 'mergeRows', 'retokenizeRow']);
  Object.assign(fixture, {viewed: viewedState, playing: playingState, draft: editorState, library: libraryState});
  run(`viewed.song={idx:'0',uid:'u0'}; viewed.mode='lrc'; draft.rows=[{t:1,text:'original'}];`);
  const edit = text => run(`draft.rows[0].text=${JSON.stringify(text)}; markDirty()`);
  const dispatch = (type, event) => handlers.get(type).forEach(handler => handler(event));
  const clickSong = uid => playlistHandlers.get('click')({target:{closest(selector) {
    if(selector === '.it') return {dataset:{u:uid}, closest:() => ({dataset:{id:'list'}})};
    return null;
  }}});
  const lyr = document.getElementById('lyr');
  const rmcol = document.getElementById('rmcol');
  const side = rmcol.parentElement = {scrollTop:0};
  const scroll = {
    set(left = 320, right = 480) { lyr.scrollTop = left; side.scrollTop = right; },
    get() { return [lyr.scrollTop, side.scrollTop]; },
  };
  return {calls, requests, run, edit, dispatch, document, clickSong, scroll,
    waveform:fixture.waveform, waveLoads:fixture.waveLoads,
    setWaveSource:source=>{fixture.activeWaveSource=source;},
    setWaveData:value=>{fixture.waveHasData=!!value;}};
}

async function rematchDocument({createJob, transitioning = false, onPick, searchResult, searchState} = {}) {
  let chooseCandidate;
  let menuCandidates, menuSources;
  const messages=[], flashes=[];
  let pickPolls = 0;
  const context = vm.createContext({AbortController, setTimeout, clearTimeout, Date, console});
  const module = await loadModule(context, 'lyrics/document.js');
  const calls = [];
  let currentRequest = 1;
  const viewed = {noMatch:new Set()};
  const api = async (path, body, opts) => {
    calls.push({path, body, opts});
    if(path==='/api/jobs') return createJob ? createJob(body) : body?.kind==='pick'
      ? {id:'p1',state:'running'} : {id:'j1', state:'running', stage:'searching'};
    if(path==='/api/jobs/j1') return searchState ?? {id:'j1', state:'done', result:searchResult || {status:'ok', candidates:[{source:'netease', id:42, name:'Candidate', artist:'Artist', duration:120, score:9}], sources:[{name:'netease',status:'ok'},{name:'qq',status:'no_match'}]}};
    if(path==='/api/jobs/p1'){
      pickPolls++;
      return onPick ? onPick(pickPolls) : {id:'p1', state:'done', result:{ok:true,uid:'u0',lines:4}};
    }
    if(path.endsWith('/cancel')) return {ok:true};
    throw new Error('unexpected request '+path);
  };
  const doc = module.createLyricsDocument({
    api, jobs:{rematch_timeout_s:30, poll_ms:1}, dispatch(){}, loadRequest:()=>currentRequest,
    isLoadCurrent:request=>request===currentRequest, isLoadTransitioning:()=>transitioning,
    switchViewedSong:async()=>true, syncLyricMark(){}, syncModes(){}, clearWaveform(){}, markViewing(){},
    showVocals(){}, syncBackPlaying(){}, paintTicks(){}, renderLrcTable(){}, render(){},
    showPendingSong(){}, clearLyrics(){}, showOffset(){}, clearMenus(){}, lockRematch(){},
    showRematchCandidates:(candidates, choose, _dismiss, sources)=>{ menuCandidates=candidates; menuSources=sources; chooseCandidate=choose; return ()=>{}; },
    busy:()=>()=>{}, done:message=>messages.push(message), flash:message=>flashes.push(message), viewedDuration:()=>120,
    refreshLibrary(){},
  }, viewed);
  viewed.song={uid:'u0', version:'v1', duration:120};
  viewed.mode='normal';
  return {doc, calls, viewed, api, messages, flashes, menuCandidates:()=>menuCandidates, menuSources:()=>menuSources, choose:()=>chooseCandidate};
}

const nextTurn = () => new Promise(resolve => setImmediate(resolve));
const song = idx => ({idx, uid: 'u' + idx, lines: [], title: 'Test song', version: 'v' + idx});

test('bootstrap publishes only the frozen desktop facade', async () => {
  await player((window, namespace, handlers) => {
    const bridge = window.MomoApp;
    assert.deepEqual(Object.keys(namespace), []);
    assert.equal(Object.isFrozen(bridge), true);
    assert.deepEqual(Object.keys(bridge).sort(), [
      'checkUpdate', 'done', 'mediaNext', 'mediaPrev', 'mediaToggle', 'prepareBackgroundFlush', 'prepareShutdown', 'showAbout',
    ]);
    assert.equal(window.NH, undefined);
    assert.equal(window.__MOMO_DEMO_API__, undefined);
    assert.equal(handlers.get('keydown').filter(handler => handler.name === 'onKeyDown').length, 1);
  });
});

test('page exit cleans up shortcut and playback listeners while cached pages retain them', async () => {
  await player((window, _namespace, handlers) => {
    const shortcuts = () => handlers.get('keydown').filter(fn => fn.name === 'onKeyDown');
    const playbackListeners = () => handlers.get('visibilitychange') || [];
    const visibilityListeners = [...playbackListeners()];
    const wakeListeners = getEventListeners(window, 'pageshow');
    assert.equal(shortcuts().length, 1);
    assert.equal(visibilityListeners.length, 1);
    assert.equal(wakeListeners.length, 1);

    window.dispatchEvent(Object.assign(new Event('pagehide'), {persisted: true}));
    assert.equal(shortcuts().length, 1);
    assert.deepEqual(playbackListeners(), visibilityListeners);
    assert.deepEqual(getEventListeners(window, 'pageshow'), wakeListeners);

    window.dispatchEvent(Object.assign(new Event('pagehide'), {persisted: false}));
    assert.equal(shortcuts().length, 0);
    assert.equal(playbackListeners().length, 0);
    assert.equal(getEventListeners(window, 'pageshow').length, 0);
    assert.equal(getEventListeners(window, 'pagehide').length, 0);
  });
});

test('meta lines do not become the playback current line', async () => {
  const p = await player();
  p.run(`viewed.mode='normal';
    viewed.lines=[{t:1,text:'作詞: A',kind:'metadata'},
           {t:2,text:'第一句'},
           {t:3,text:'編曲: B'},
           {t:4,text:'第二句'}];`);
  assert.equal(p.run('idxAt(1.5)'), -1);
  assert.equal(p.run('idxAt(2.5)'), 1);
  assert.equal(p.run('idxAt(3.5)'), 1);
  assert.equal(p.run('idxAt(4.5)'), 3);
});

test('V2 playback sorts playable rows without reordering the draft', async () => {
  const p = await player();
  p.run(`draft.rows=[{t:5,kind:'lyric',text:'later'}, {t:4,kind:'blank',text:''},
                {t:2,kind:'metadata',text:'credit'}, {t:1,kind:'lyric',text:'earlier'}]`);
  assert.equal(p.run('navItems().map(item=>item.i).join(",")'), '3,0');
  assert.equal(p.run('idxAt(4.5)'), 3);
  assert.equal(p.run('idxAt(5.5)'), 0);
  assert.equal(p.run('draft.rows.map(row=>row.t).join(",")'), '5,4,2,1');
});

test('viewing another song preserves the playing source and its loop', async () => {
  const p = await player();
  p.run(`viewed.mode='normal'; playing.uid='u0'; playing.item={uid:'u0'};
         audio._url='/audio/u0'; playing.loop=true; playing.loopRow=0;`);
  const opened = p.run("load('u1')");
  p.requests[0].resolve(song('1'));
  assert.equal(await opened, true);
  assert.equal(p.run('viewed.song.uid'), 'u1');
  assert.equal(p.run('playing.uid'), 'u0');
  assert.equal(p.run('audio.src'), '/audio/u0');
  assert.equal(p.run('playing.loop'), true);
  p.run("document.getElementById('start').onclick()");
  assert.equal(p.run('playing.uid'), 'u1');
  assert.equal(p.run('playing.loop'), false);
});

for (const origin of ['normal', 'lrc', 'another song']) {
  test(`viewing a non-playing song resets both scroll containers from ${origin}`, async () => {
    const p = await player();
    p.run(`playing.uid='u0'; playing.item={uid:'u0'}; audio._url='/audio/u0';
      viewed.mode=${JSON.stringify(origin === 'lrc' ? 'lrc' : 'normal')};
      if (${origin === 'another song'}) viewed.song={uid:'u2'};`);
    p.scroll.set();
    await p.clickSong('u1');
    await nextTurn();
    assert.deepEqual(p.scroll.get(), [320, 480]);
    p.requests[0].resolve({...song('1'), lines:[{t:1, ruby:'歌詞', rm:'kashi'}]});
    await nextTurn();
    assert.deepEqual(p.scroll.get(), [0, 0]);
    assert.equal(p.run('viewed.mode'), 'normal');
    assert.equal(p.run('playing.uid'), 'u0');
    assert.equal(p.run('audio.src'), '/audio/u0');
    assert.equal(p.run('viewed.current'), -1);
    assert.match(p.document.getElementById('lyr').innerHTML, /歌詞/);
    assert.match(p.document.getElementById('rmcol').innerHTML, /kashi/);
    p.scroll.set();
    p.run('audio._current=5; audio.ontimeupdate()');
    assert.deepEqual(p.scroll.get(), [320, 480]);
    assert.equal(p.run('viewed.current'), -1);
  });
}

for (const [tab, reading] of [['rm', 'kashi'], ['ky', 'K A']]) {
  test(`clicking the same non-playing song preserves both panes in ${tab} mode`, async () => {
    const p = await player();
    p.run("playing.uid='u1'; viewed.mode='normal'");
    p.document.getElementById(`t-${tab}`).onclick();
    const data = {...song('0'), lines:[{t:1, ruby:'歌詞', rm:'kashi', ky:'K A'}]};
    const refreshed = p.run("load('u0')");
    p.requests[0].resolve(data);
    assert.equal(await refreshed, true);
    assert.ok(p.document.getElementById('rmcol').innerHTML.includes(reading));
    p.scroll.set();
    await p.clickSong('u0');
    await nextTurn();
    assert.equal(p.requests.length, 1);
    assert.deepEqual(p.scroll.get(), [320, 480]);
    assert.equal(p.run('playing.uid'), 'u1');
  });
}

test('clicking the current song supersedes a pending switch to another song', async () => {
  const p = await player();
  p.run("playing.uid='u1'; viewed.mode='normal'");
  p.scroll.set();
  await p.clickSong('u2');
  await p.clickSong('u0');
  p.requests[1].resolve(song('0'));
  await nextTurn();
  p.requests[0].resolve(song('2'));
  await nextTurn();
  assert.equal(p.run('viewed.song.uid'), 'u0');
  assert.deepEqual(p.scroll.get(), [320, 480]);
});

test('refreshing the same non-playing song preserves scrolling and opening it from LRC exits editing', async () => {
  const p = await player();
  p.run("playing.uid='u1'; viewed.mode='normal'");
  p.scroll.set();
  const refreshed = p.run("load('u0')");
  p.requests[0].resolve(song('0'));
  assert.equal(await refreshed, true);
  assert.deepEqual(p.scroll.get(), [320, 480]);
  p.run("viewed.mode='lrc'");
  await p.clickSong('u0');
  await nextTurn();
  p.requests[1].resolve(song('0'));
  await nextTurn();
  assert.equal(p.run('viewed.mode'), 'normal');
  assert.deepEqual(p.scroll.get(), [0, 0]);
});

function playbackRow(index, classes = []) {
  const active = new Set(classes);
  const scrolls = [];
  return {
    dataset:{n:String(index), i:String(index)},
    classList:{contains: name => active.has(name), toggle(name, on) {
      if (on) active.add(name);
      else active.delete(name);
    }},
    active, scrolls,
    scrollIntoView({block}) { scrolls.push(block); },
  };
}

for (const time of [1, 5]) {
  test(`returning to the paused song synchronizes the lyrics at time ${time}`, async () => {
    const p = await player();
    p.run(`viewed.mode='normal'; playing.uid='u1'; playing.item={uid:'u1'}; audio._current=${time}`);
    p.scroll.set();
    const lyrics = playbackRow(0), reading = playbackRow(0);
    p.document.querySelectorAll = selector => selector === '.ln' ? [lyrics] : [];
    p.document.getElementById('rmcol').querySelectorAll = () => [reading];
    const returning = p.document.getElementById('backplaying').onclick();
    p.requests[0].resolve({...song('1'), lines:[{t:4, ruby:'歌詞', rm:'kashi'}]});
    assert.equal(await returning, true);
    assert.equal(p.run('audio.paused'), true);
    assert.equal(p.run('viewed.current'), time<4 ? -1 : 0);
    assert.deepEqual(p.scroll.get(), time<4 ? [0, 0] : [320, 480]);
    for (const row of [lyrics, reading]) {
      assert.equal(row.active.has('on'), time>=4);
      assert.deepEqual(row.scrolls, time<4 ? [] : ['center']);
    }
  });
}

test('resuming at a paused lyric jump keeps both highlights until the next lyric', async () => {
  let position = 1;
  let state = 'paused';
  const p = await player(undefined, ({action, seconds}) => {
    if (action === 'seek') position = seconds;
    if (action === 'play') state = 'playing';
    if (action === 'pause') state = 'paused';
    return {current:position, state};
  });
  const lyrics = [0, 1, 2].map(i => playbackRow(i));
  const reading = [0, 1, 2].map(i => playbackRow(i));
  p.document.querySelectorAll = selector => selector === '.ln' ? lyrics : [];
  p.document.getElementById('rmcol').querySelectorAll = () => reading;
  p.run(`globalThis.performance={now:()=>1000};
    viewed.mode='normal'; playing.uid='u0'; audio.src='/audio/u0';
    viewed.lines=[{t:1,ruby:'previous'}, {t:2.123,ruby:'target'}, {t:3,ruby:'next'}]`);
  await p.run('controller.play()');
  assert.equal(p.run('viewed.current'), 0);
  await p.run('controller.pause()');
  p.run('selectLine(1)');
  await nextTurn();
  assert.equal(p.run('viewed.current'), 1);
  assert.equal(position, 2.123);

  p.document.getElementById('play2').onclick();
  await nextTurn();
  assert.equal(p.run('audio.paused'), false);
  assert.equal(p.run('viewed.current'), 1);
  position = 2.999;
  await p.run('controller.resync()');
  assert.equal(p.run('viewed.current'), 1);
  position = 3;
  await p.run('controller.resync()');
  assert.equal(p.run('viewed.current'), 2);
  for (const rows of [lyrics, reading]) {
    assert.deepEqual(rows.map(row => row.active.has('on')), [false, false, true]);
    assert.deepEqual(rows[0].scrolls, ['center']); // The previous line was only highlighted before the jump.
  }
});

test('entering the intro clears both reader highlights and resets scroll once', async () => {
  const p = await player();
  p.run(`viewed.mode='normal'; playing.uid='u0'; viewed.offset=1;
    viewed.lines=[{t:2,ruby:'first'},{t:9,ruby:'last'}]; audio.src='/audio/u0'`);
  await p.run('audio.preload()');
  const lyrics = [playbackRow(0), playbackRow(1)], reading = [playbackRow(0), playbackRow(1)];
  p.document.querySelectorAll = selector => selector === '.ln' ? lyrics : [];
  p.document.getElementById('rmcol').querySelectorAll = () => reading;
  assert.equal(await p.run('controller.seekSong(10)'), true);
  assert.equal(p.run('viewed.current'), 1);
  p.scroll.set();
  assert.equal(await p.run('controller.seekSong(2.5)'), true);
  assert.equal(p.run('viewed.current'), -1);
  assert.deepEqual(p.scroll.get(), [0, 0]);
  assert.deepEqual([...lyrics[1].active, ...reading[1].active], []);
  p.scroll.set(80, 90);
  p.run('audio._current=2.8; audio.ontimeupdate()');
  assert.deepEqual(p.scroll.get(), [80, 90]);
  p.run('audio._current=3; audio.ontimeupdate()');
  assert.equal(p.run('viewed.current'), 0);
  for (const row of [lyrics[0], reading[0]]) {
    assert.equal(row.active.has('on'), true);
    assert.deepEqual(row.scrolls, ['center']);
  }
});

test('entering the intro in LRC mode clears only the playback highlight', async () => {
  const p = await player();
  p.run(`playing.uid='u0'; viewed.current=1; draft.selected=1; draft.selection.add(1);
    draft.rows=[{t:3,text:'first'}, {t:9,text:'last'}]; audio._current=0`);
  const editing = playbackRow(1, ['cur', 'sel', 'picked']);
  p.document.querySelectorAll = selector => selector === '.lerow' ? [editing] : [];
  p.scroll.set();
  p.run('audio.ontimeupdate()');
  assert.equal(p.run('viewed.current'), -1);
  assert.equal(p.run('draft.selected'), 1);
  assert.equal(p.run('draft.selection.has(1)'), true);
  assert.deepEqual([...editing.active], ['sel', 'picked']);
  assert.deepEqual(editing.scrolls, []);
  assert.deepEqual(p.scroll.get(), [320, 480]);
});

test('opening a song for playback leaves scrolling to its highlight', async () => {
  const p = await player();
  p.run("viewed.mode='normal'; playing.uid='u0'; playing.item={uid:'u0'}");
  p.scroll.set();
  const opened = p.run("load('u1', true)");
  p.requests[0].resolve(song('1'));
  assert.equal(await opened, true);
  assert.equal(p.run('playing.uid'), 'u1');
  assert.deepEqual(p.scroll.get(), [320, 480]);
});

test('pending lyrics reset at the first commit without resetting again on match completion', async () => {
  const p = await player();
  p.run("viewed.mode='normal'; playing.uid='u0'; playing.item={uid:'u0'}");
  p.scroll.set();
  const pending = p.run("load('u1')");
  p.requests[0].resolve({...song('1'), pending:true});
  await nextTurn();
  assert.deepEqual(p.scroll.get(), [0, 0]);
  assert.equal(p.document.getElementById('lyr').innerHTML, '');
  assert.equal(p.document.getElementById('rmcol').innerHTML, '');
  p.scroll.set();
  p.requests[1].resolve(song('1'));
  await nextTurn();
  p.requests[2].resolve(song('1'));
  assert.equal(await pending, true);
  assert.deepEqual(p.scroll.get(), [320, 480]);
});

test('failed and superseded song loads do not reset scrolling', async () => {
  const p = await player();
  p.run("viewed.mode='normal'; playing.uid='u0'; playing.item={uid:'u0'}");
  p.scroll.set();
  const stale = p.run("load('u1')");
  const failed = p.run("api=async()=>{throw new Error('song unavailable')}; load('u2')");
  assert.equal(await failed, false);
  p.requests[0].resolve(song('1'));
  assert.equal(await stale, false);
  assert.equal(p.run('viewed.song.uid'), 'u0');
  assert.deepEqual(p.scroll.get(), [320, 480]);
});

test('a late persist response cannot supersede an in-flight song switch', async () => {
  const p = await player();
  p.run("viewed.mode='normal'; viewed.song.version='v0'; draft.baseVersion='draft-base'");
  const saving = p.run('persistCurrentLyrics()');
  const opening = p.run("load('u1')");
  p.requests[0].resolve({ok:true, version:'v0-new'});
  assert.equal(await saving, false);
  assert.deepEqual(p.calls.map(call=>call.path), ['/api/lrc', '/api/song/u1']);
  assert.equal(p.run('viewed.song.version'), 'v0');
  p.requests[1].resolve(song('1'));
  assert.equal(await opening, true);
  assert.equal(p.run('viewed.song.version'), 'v1');
  assert.equal(p.run('draft.baseVersion'), 'draft-base');
});

test('leaving LRC mode saves before fetching the ordinary lyrics', async () => {
  const p = await player();
  p.edit('changed');
  const leaving = p.run("document.getElementById('lrcedit').onclick({})");
  assert.equal(p.calls[0]?.path, '/api/lrc');
  assert.equal(p.calls[0].body.rows[0].text, 'changed');
  assert.equal(p.run('viewed.mode===\'lrc\''), true);
  p.requests[0].resolve({ok: true});
  await nextTurn();
  assert.equal(p.calls[1].path, '/api/song/u0');
  p.requests[1].resolve(song('0'));
  await leaving;
  assert.equal(p.run('viewed.mode===\'lrc\''), false);
});

for (const [tab, reading] of [['rm', 'selected-romaji'], ['ky', 'selected-keys']]) {
  test(`returning from B's LRC editor highlights the saved line by lid in ${tab} mode`, async () => {
    const p = await player();
    p.run(`playing.uid='u1'; playing.item={uid:'u1'}; audio._url='/audio/u1'; audio._current=7;
      draft.rows=[{kind:'metadata',t:null,text:'[ar:artist]'},
        {kind:'lyric',t:4,text:'duplicate'}, {kind:'lyric',t:4,text:'duplicate',lid:'draft-lid'}];
      draft.selected=2; markDirty()`);
    p.document.getElementById(`t-${tab}`).onclick();
    p.scroll.set();
    const lyrics = [playbackRow(0), playbackRow(1)], side = [playbackRow(0), playbackRow(1)];
    p.document.querySelectorAll = selector => selector === '.ln' ? lyrics : [];
    p.document.getElementById('rmcol').querySelectorAll = () => side;
    const leaving = p.run("document.getElementById('lrcedit').onclick({})");
    assert.equal(p.calls[0].body.rows[2].lid, 'draft-lid');
    p.requests[0].resolve({ok:true, ids:[{i:2, text:'duplicate', lid:'saved-lid'}]});
    await nextTurn();
    assert.deepEqual(p.calls.map(call => call.path), ['/api/lrc', '/api/song/u0']);
    p.requests[1].resolve({...song('0'), lines:[
      {t:4, text:'duplicate', ruby:'duplicate', lid:'other-lid'},
      {t:4, text:'duplicate', ruby:'duplicate', lid:'saved-lid', rm:'selected-romaji', ky:'selected-keys'},
    ]});
    assert.equal(await leaving, true);
    assert.equal(p.run('viewed.mode'), 'normal');
    assert.match(p.document.getElementById('rmcol').innerHTML, new RegExp(reading));
    p.run('audio.ontimeupdate()');
    assert.equal(p.run('viewed.current'), 1);
    for (const rows of [lyrics, side]) {
      assert.equal(rows[0].active.has('on'), false);
      assert.equal(rows[1].active.has('on'), true);
      assert.deepEqual(rows[1].scrolls, ['center']);
    }
    assert.equal(p.run('playing.uid'), 'u1');
    assert.equal(p.run('audio.src'), '/audio/u1');
    assert.equal(p.run('audio.currentTime'), 7);
  });
}

for (const selected of [-1, 0]) {
  test(`returning from B's LRC editor resets both panes when selection ${selected} has no reader line`, async () => {
    const p = await player();
    p.run(`playing.uid='u1'; draft.selected=${selected};
      draft.rows=[{kind:'lyric',t:null,text:'untimed',lid:'untimed-lid'}]`);
    p.scroll.set();
    const leaving = p.run("document.getElementById('lrcedit').onclick({})");
    await nextTurn();
    p.requests[0].resolve({...song('0'), lines:[{t:1, ruby:'timed', lid:'timed-lid'}]});
    assert.equal(await leaving, true);
    assert.equal(p.run('viewed.current'), -1);
    assert.deepEqual(p.scroll.get(), [0, 0]);
  });
}

for (const [scenario, timeAtCommit, expectedLine] of [
  ['the loop has returned to the intro', 1, -1],
  ['playback reached a lyric during loading', 7, 1],
]) {
  test(`leaving LRC mode positions the playing song when ${scenario}`, async () => {
    const p = await player();
    p.run("playing.uid='u0'; playing.item={uid:'u0'}; viewed.current=35; audio._current=80");
    p.scroll.set();
    const highlights = [];
    const row = (pane, i) => ({
      dataset:{n:String(i)},
      classList:{contains:() => false, toggle() {}},
      scrollIntoView({block}) { highlights.push([pane, i, block]); },
    });
    p.document.querySelectorAll = selector => selector === '.ln' ? [row('lyrics', 0), row('lyrics', 1)] : [];
    p.document.getElementById('rmcol').querySelectorAll = () => [row('reading', 0), row('reading', 1)];
    const leaving = p.run("document.getElementById('lrcedit').onclick({})");
    await nextTurn();
    assert.deepEqual(p.scroll.get(), [320, 480]);
    p.run(`audio._current=${timeAtCommit}`);
    p.requests[0].resolve({...song('0'), offset:2, lines:[
      {t:0, kind:'metadata', ruby:'歌手'}, {t:4, ruby:'歌詞', rm:'kashi'},
    ]});
    assert.equal(await leaving, true);
    assert.equal(p.run('viewed.mode'), 'normal');
    assert.equal(p.run('viewed.current'), expectedLine);
    if (expectedLine < 0) {
      assert.deepEqual(p.scroll.get(), [0, 0]);
      assert.deepEqual(highlights, []);
      p.run('audio._current=7; audio.ontimeupdate()');
      assert.equal(p.run('viewed.current'), 1);
    } else {
      assert.deepEqual(p.scroll.get(), [320, 480]);
    }
    assert.deepEqual(highlights, [['lyrics', 1, 'center'], ['reading', 1, 'center']]);
  });
}

test('a failed save keeps the editor open when switching songs or modes', async () => {
  for (const action of ["load('u1')", "document.getElementById('edit').onclick()",
    "document.getElementById('lrcedit').onclick({})"]){
    const p = await player();
    p.run("playing.uid='u1'; draft.selected=0");
    p.edit('keep this');
    p.scroll.set();
    const leaving = p.run(action);
    assert.equal(p.calls[0]?.path, '/api/lrc');
    p.requests[0].resolve({ok: false, error: 'disk full'});
    await nextTurn();
    assert.equal(p.calls.length, 1);
    await leaving;
    assert.equal(p.run('viewed.mode===\'lrc\' && draft.dirty && viewed.song.idx === "0"'), true);
    assert.equal(p.run('draft.rows[0].text'), 'keep this');
    assert.deepEqual(p.scroll.get(), [320, 480]);
    assert.equal(p.document.getElementById('lyr').inert, false);
    p.document.getElementById('lrcadd').onclick();
    assert.equal(p.run('draft.rows.length'), 2);
    assert.match(p.run('messages.at(-1)'), /保存失败/);
  }
});

test('saving serializes writes and leaves edits made in flight dirty', async () => {
  const p = await player();
  p.edit('first');
  const first = p.run('saveLrc(true)');
  p.edit('second');
  const second = p.run('saveLrc(true)');
  assert.equal(p.calls.length, 1);
  p.requests[0].resolve({ok: true});
  await first;
  assert.equal(p.run('draft.dirty'), true);
  assert.equal(p.calls[1].body.rows[0].text, 'second');
  p.requests[1].resolve({ok: true});
  await second;
  assert.equal(p.run('draft.dirty'), false);
});

test('switching commits the focused timestamp before locking editing and fetches once', async () => {
  const p = await player();
  p.document.activeElement = {
    closest: selector => selector === '#lyr',
    blur() { p.run('draft.rows[0].t=4.5; markDirty()'); }
  };
  const leaving = p.run("load('u1')");
  assert.equal(p.document.getElementById('lyr').inert, true);
  assert.equal(p.document.getElementById('lrcrow2').inert, true);
  assert.equal(p.calls[0].body.rows[0].t, 4.5);
  p.requests[0].resolve({ok: true});
  await nextTurn();
  p.document.getElementById('lrcadd').onclick();
  p.dispatch('keydown', {target: {tagName: 'BODY'}, key: 'Enter', preventDefault() {}});
  p.dispatch('paste', {
    target: {tagName: 'BODY'}, clipboardData: {getData: () => 'untimed'}, preventDefault() {}
  });
  assert.equal(p.run('draft.rows.length'), 1);
  p.requests[1].resolve(song('1'));
  await leaving;
  assert.deepEqual(p.calls.map(call => call.path), ['/api/lrc', '/api/song/u1']);
  assert.equal(p.run('viewed.mode!==\'lrc\' && viewed.song.idx === "1"'), true);
  assert.equal(p.document.getElementById('lyr').inert, false);
});

test('an earlier song response cannot unlock a newer song transition', async () => {
  const p = await player();
  const first = p.run("load('u1')");
  await nextTurn();
  const second = p.run("load('u2')");
  await nextTurn();
  p.requests[0].resolve(song('1'));
  assert.equal(await first, false);
  assert.equal(p.document.getElementById('lyr').inert, true);
  p.requests[1].resolve(song('2'));
  assert.equal(await second, true);
  assert.equal(p.document.getElementById('lyr').inert, false);
});

test('undo and redo mark persisted changes dirty, and history resets on open', async () => {
  const p = await player();
  p.run('snapshot()');
  p.edit('changed');
  const save = p.run('saveLrc(true)');
  p.requests[0].resolve({ok: true});
  await save;
  p.run('undo()');
  assert.equal(p.run('draft.dirty && draft.rows[0].text === "original"'), true);
  const undoSave = p.run('saveLrc(true)');
  p.requests[1].resolve({ok: true});
  await undoSave;
  p.run('redo()');
  assert.equal(p.run('draft.dirty && draft.rows[0].text === "changed"'), true);
  const reopen = p.run('openLrcEditor()');
  p.requests[2].resolve({ok: true});              // 打开前先保存 redo 草稿
  await nextTurn();
  p.requests[3].resolve({ok: true, lines: [{t: 1, text: 'reopened'}]});
  await reopen;
  assert.equal(p.run('draft.undo.length + draft.redo.length'), 0);
});

test('editor classifies credit text and exports metadata timestamps', async () => {
  const p = await player();
  assert.equal(p.run("rowKind('作詞: X')"), 'metadata');
  assert.equal(p.run("rowKind('作詞の歌を歌う')"), 'lyric');
  p.run("draft.rows=[{kind:'metadata',t:0,text:'作詞: X'},{kind:'lyric',t:1,text:'君'}]");
  assert.equal(p.run('lrcText()'), '[00:00.00]作詞: X\n[00:01.00]君\n');
});

test('lyrics page credits are rendered separately from lyric lines', async () => {
  const p = await player();
  const html = p.run("creditHtml([{text:'作詞: X'},{text:'作曲: Y'}])");
  assert.match(html, /class="lmeta"/);
  assert.match(html, /作詞: X/);
  assert.match(html, /作曲: Y/);
});

test('meta text prefix list matches the backend samples', async () => {
  const p = await player();
  const samples = {
    '作詞: X': 'metadata',
    '作詞の歌を歌う': 'lyric',
    'Lyrics by: X': 'metadata',
    'Produced by: X': 'metadata',
    'Composed by: X': 'metadata',
    '[ar:X]hello': 'metadata',
    '普通歌词': 'lyric',
  };
  for (const [text, kind] of Object.entries(samples))
    assert.equal(p.run(`rowKind(${JSON.stringify(text)})`), kind, text);
});

test('play mode button keeps its label and switches mode icons', async () => {
  const p = await player();
  const read = () => p.document.getElementById('songloop').innerHTML;
  p.run("setPlayMode('list', false)");
  assert.match(read(), /列表循环/);
  assert.match(read(), /pm-icon/);
  p.run("setPlayMode('one', false)");
  assert.match(read(), /单曲循环/);
  assert.match(read(), /M11 10h1v4/);
  p.run("setPlayMode('shuffle', false)");
  assert.match(read(), /随机播放/);
  assert.match(read(), /pm-icon/);
});

test('api shows parsed JSON error text instead of raw body', async () => {
  const p = await player();
  p.run("fetch=async()=>({ok:false,status:400,clone(){return this},async json(){return {ok:false,error:'这个候选没有带时间轴的可用歌词'}},async text(){return '{\"ok\":false,\"error\":\"raw\"}'}})");
  await assert.rejects(p.run("api('/api/pick',{})"), /这个候选没有带时间轴的可用歌词/);
});

test('api returns conflict objects without throwing', async () => {
  const p = await player();
  p.run("fetch=async()=>({ok:false,status:409,clone(){return this},async json(){return {ok:false,conflict:true,error:'歌词已更新'}},async text(){return 'raw'}})");
  const d = await p.run("api('/api/lrc',{})");
  assert.equal(d.conflict, true);
  assert.equal(d.error, '歌词已更新');
});

test('api falls back to text only when the error body is not JSON', async () => {
  const p = await player();
  p.run("fetch=async()=>({ok:false,status:500,clone(){return this},async json(){throw new Error('bad json')},async text(){return 'Internal Server Error'}})");
  await assert.rejects(p.run("api('/api/bad')"), /Internal Server Error/);
});

test('normal lyrics load only syncs vocals status and does not start a job', async () => {
  const p = await player();
  p.run("globalThis.vstarted=0; startVocals=async()=>{globalThis.vstarted++;};");
  const loading = p.run("load('u0')");
  await nextTurn();
  p.requests[0].resolve(song('0'));
  await loading;
  await nextTurn();
  assert.equal(p.run('globalThis.vstarted'), 0);
});

test('entering LRC mode starts vocals for the viewed song', async () => {
  const p = await player();
  p.run("viewed.song={uid:'u0',version:'v'}; viewed.mode='normal'; globalThis.vstarted=null; startVocals=async uid=>{globalThis.vstarted=uid;}; measureCanvas=()=>{}; syncWaveLabels=()=>{}; syncFollow=()=>{}; syncWaveSource=()=>{};");
  const opening = p.run('openLrcEditor(true)');
  p.requests[0].resolve({ok:true, rows:[]});
  await opening;
  await nextTurn();
  assert.equal(p.run('globalThis.vstarted'), 'u0');
});

test('leaving LRC, changing waveform source, and reopening LRC reloads the new source', async () => {
  const p = await player();
  p.run("viewed.song={uid:'u0',version:'v'}; viewed.mode='normal';");
  const firstOpen = p.run('openLrcEditor(true)');
  assert.equal(p.calls[0]?.path, '/api/lrc');
  p.requests[0].resolve({ok:true, rows:[]});
  assert.equal(await firstOpen, true);
  assert.ok(p.waveLoads.includes('mix'));

  // Model the mix cache becoming ready, then leave through the real LRC button
  // path; document.load must clear it before a different source is selected.
  p.setWaveData(true);
  p.waveLoads.length=0;
  const leaving = p.run("document.getElementById('lrcedit').onclick({})");
  await nextTurn();
  assert.equal(p.calls.at(-1).path, '/api/song/u0');
  p.requests[1].resolve(song('0'));
  assert.equal(await leaving, true);
  if(p.requests[2]) p.requests[2].resolve(song('0'));
  p.setWaveSource('vocals');

  const secondOpen = p.run('openLrcEditor(true)');
  assert.equal(p.calls.at(-1).path, '/api/lrc');
  p.requests.at(-1).resolve({ok:true, rows:[]});
  assert.equal(await secondOpen, true);
  assert.ok(p.waveLoads.length>0);
  assert.ok(p.waveLoads.includes('vocals'));
  assert.equal(p.waveLoads.at(-1), 'vocals');
});

test('opening the editor keeps untimed file rows absent from playback', async () => {
  const p = await player();
  p.run(`viewed.lines=[{t:1,text:'timed'}]`);
  const opening = p.run('openLrcEditor()');
  const rows = [{kind:'blank', t: null, text: 'draft', trans: ''}, {kind:'lyric', t: 1, text: 'timed', trans: ''}];
  p.requests[0].resolve({ok: true, exists: true, rows});
  await opening;
  assert.equal(p.run('draft.rows.length'), 2);
  assert.equal(p.run('draft.rows[0].text'), 'draft');
  assert.equal(p.run('draft.rows[1].text'), 'timed');
  assert.equal(p.run('lrcText()'), 'draft\n[00:01.00]timed\n');
});

test('export keeps metadata rows in the editor payload', async () => {
  const p = await player();
  const opening = p.run('openLrcEditor()');
  p.requests[0].resolve({ok: true, rows: [
    {kind: 'metadata', t: null, text: '[ar:歌手]'},
    {kind: 'metadata', t: null, text: ' [offset:500] '},
    {kind: 'lyric', t: null, text: '[Chorus]', trans: ''},
  ]});
  await opening;
  assert.equal(p.run('lrcText()'), '[ar:歌手]\n [offset:500] \n[Chorus]\n');
  p.run("draft.rows.at(-1).text='new verse'; markDirty();");
  const saving = p.run('saveLrc(true)');
  assert.equal(p.calls[1].body.action, 'save_rows');
  assert.equal(p.calls[1].body.rows.at(-1).text, 'new verse');
  p.requests[1].resolve({ok: true});
  await saving;
});

test('replacing lyrics waits for a sent save and blocks song transitions', async () => {
  const p = await player();
  p.run('busy=()=>{}');
  p.edit('draft');
  const saving = p.run('saveLrc(true)');
  const replacing = p.run("replaceLrc({action:'restore',uid:viewed.song.uid}, 'restoring', ()=> 'restored')");
  assert.equal(await p.run("load('u1')"), false);
  assert.equal(p.calls.length, 1);
  p.requests[0].resolve({ok: true});
  await saving;
  await nextTurn();
  assert.equal(p.calls[1].body.action, 'restore');
  p.requests[1].resolve({ok: true});
  await nextTurn();
  assert.equal(p.calls[2].body.action, 'load');
  p.requests[2].resolve({ok: true, rows: [{kind:'lyric', t: 1, text: 'restored'}]});
  await replacing;
  assert.equal(p.run('draft.rows[0].text'), 'restored');
  assert.equal(p.document.getElementById('lyr').inert, false);
});

test('waitJob rejects instead of polling forever', async () => {
  const p = await player();
  await assert.rejects(p.run("waitJob('job', null, {timeoutMs: -1})"), /timeout/);
});

for (const [error, message] of [['error', '匹配失败，请重试'], ['timeout', '匹配超时，请重试']]) {
  const cause = error === 'timeout' ? 'a local timeout' : 'a failed status GET';
  test(`automatic match leaves the shared job running after ${cause}`, async () => {
    let now = 0;
    const context = vm.createContext({Date: {now: () => now}});
    const {createLyricsDocument} = await loadModule(context, 'lyrics/document.js');
    const failingPoll = deferred(), healthyPoll = deferred();
    const calls = [];
    let state = 'running';

    function waiter(name, statusResponse) {
      const view = {}, events = [], messages = [], refreshes = [];
      const doc = createLyricsDocument({
        async api(path, body) {
          calls.push({name, path, body});
          if (path === '/api/song/u0') return {...song('0'), pending: state !== 'done'};
          if (path === '/api/jobs') return {id: 'shared', state};
          if (path === '/api/jobs/shared/cancel') { state = 'canceled'; return {state}; }
          if (path === '/api/jobs/shared') {
            await statusResponse();
            return {state};
          }
          throw new Error('unexpected request ' + path);
        },
        jobs: {match_timeout_ms: name === 'failing' ? 100 : 200},
        dispatch: event => events.push(event), isLoadCurrent: () => true,
        switchViewedSong: async (...args) => { refreshes.push(args); return true; },
        syncLyricMark() {}, syncModes() {}, invalidateWaveRequest() {}, showOffset() {},
        clearWaveform() {}, markViewing() {}, showVocals() {}, syncBackPlaying() {}, paintTicks() {},
        showPendingSong() {}, clearLyrics() {}, busy() {}, done: text => messages.push(text),
      }, view);
      return {load: () => doc.loadDocument('u0', undefined, 1, () => {}), view, events, messages, refreshes};
    }

    const failing = waiter('failing', async () => {
      await failingPoll.promise;
      if (error === 'error') throw new Error('HTTP 503');
      now = 100; // The local deadline expires while the job is still running.
    });
    const healthy = waiter('healthy', async () => {
      await healthyPoll.promise;
      if (state === 'running') state = 'done';
    });
    const failedLoad = failing.load(), healthyLoad = healthy.load();
    await nextTurn();
    assert.deepEqual(calls.filter(call => call.path === '/api/jobs').map(({body}) => [body.kind, body.uid]), [
      ['match', 'u0'], ['match', 'u0'],
    ]);
    assert.deepEqual(calls.filter(call => call.path === '/api/jobs/shared').map(call => call.name), ['failing', 'healthy']);

    failingPoll.resolve();
    assert.equal(await failedLoad, true);
    healthyPoll.resolve();
    assert.equal(await healthyLoad, true);

    assert.equal(calls.some(call => call.path.endsWith('/cancel')), false);
    assert.equal(failing.events.at(-1).type, 'MATCH_FAILED');
    assert.equal(failing.events.at(-1).error, error);
    assert.deepEqual(failing.messages, [message]);
    assert.equal(failing.view.noMatch.has('u0'), false);
    assert.deepEqual(healthy.refreshes, [['u0', false, undefined]]);
    assert.deepEqual(healthy.messages, []);
  });
}

test('rematch refuses to start while a view transition is in flight', async () => {
  const p = await rematchDocument({transitioning:true});
  await p.doc.openRematchMenu();
  assert.equal(p.calls.length, 0);
});

test('rematch sends the async job contract and exposes filtering phases', async () => {
  const p = await rematchDocument();
  await p.doc.openRematchMenu();
  assert.equal(JSON.stringify(p.calls[0].body), JSON.stringify({kind:'rematch', uid:'u0', duration:120}));
  assert.match(p.calls[1].path, /\/api\/jobs\/j1$/);
});

test('rematch applies candidates through pick jobs and captures uid/id/version', async () => {
  const p = await rematchDocument();
  await p.doc.openRematchMenu();
  const choose = p.choose();
  assert.equal(typeof choose, 'function');
  await choose({source:'netease',id:99,name:'Chosen'});
  const pick = p.calls.find(call=>call.path==='/api/jobs' && call.body?.kind==='pick');
  assert.deepEqual(JSON.parse(JSON.stringify(pick.body)), {kind:'pick',uid:'u0',source:'netease',id:99,version:'v1'});
  assert.equal(p.calls.some(call=>call.path==='/api/pick'), false);
  assert.equal(p.calls.some(call=>call.path==='/api/jobs/p1'), true);
});

test('rematch keeps flat candidates, reports partial provider failure, and sends QQ source on pick', async () => {
  const result={status:'partial',candidates:[
    {source:'qq',id:'001Ccan43JWRdJ',name:'QQ Track',artist:'QQ Artist',duration:121,score:9},
    {source:'netease',id:42,name:'Netease Track',artist:'Netease Artist',duration:120,score:8},
  ],sources:[{name:'netease',status:'timeout'},{name:'extra',status:'bad_response'},{name:'qq',status:'ok'}]};
  const p=await rematchDocument({searchResult:result});
  await p.doc.openRematchMenu();
  assert.deepEqual(p.menuCandidates().map(candidate=>candidate.source), ['qq','netease']);
  assert.deepEqual(p.menuSources(), result.sources);
  assert.deepEqual(p.flashes, ['找到 2 个候选（结果可能不完整）']);
  await p.choose()(p.menuCandidates()[0]);
  const pick=p.calls.find(call=>call.path==='/api/jobs' && call.body?.kind==='pick');
  assert.deepEqual(JSON.parse(JSON.stringify(pick.body)), {
    kind:'pick',uid:'u0',source:'qq',id:'001Ccan43JWRdJ',version:'v1'
  });
});

test('rematch with an empty success and another source failure reports incomplete search', async () => {
  const p=await rematchDocument({searchResult:{status:'partial',candidates:[],sources:[
    {name:'netease',status:'network_error'},{name:'qq',status:'no_match'},
  ]}});
  await p.doc.openRematchMenu();
  assert.deepEqual(p.messages, ['搜索未完整，网易云音乐搜索失败；没找到候选']);
});

test('complete no-match rematch reports no candidates without a source failure', async () => {
  const p=await rematchDocument({searchResult:{status:'no_match',candidates:[],sources:[
    {name:'netease',status:'no_match'},{name:'qq',status:'no_match'},
  ]}});
  await p.doc.openRematchMenu();
  assert.deepEqual(p.messages, ['没找到候选，可以试试手动导入 lrc']);
});

test('failed rematch reports a QQ rate limit separately from a network failure', async () => {
  const p=await rematchDocument({searchState:{id:'j1',state:'failed',error_code:'network_error',result:{sources:[
    {name:'netease',status:'network_error'}, {name:'qq',status:'rate_limited'},
  ]}}});
  await p.doc.openRematchMenu();
  assert.deepEqual(p.messages, ['网易云音乐搜索失败、QQ 音乐请求频率受限']);
});

test('candidate menu follows result source order, appends unlisted sources, and bounds scrolling', async () => {
  const {createReader}=await loadModule(vm.createContext({}), 'lyrics/reader-view.js');
  const makeNode=(tag)=>({tag,style:{},children:[],className:'',textContent:'',offsetWidth:300,offsetHeight:900,
    set innerHTML(value){ assert.fail(`Candidate menu wrote HTML: ${value}`); },
    appendChild(child){this.children.push(child);},remove(){this.removed=true;},
  });
  const rem=makeNode('button');
  rem.getBoundingClientRect=()=>({left:740,right:770,top:570,bottom:600});
  const body=makeNode('body');
  const document={getElementById:()=>rem,createElement:makeNode,body};
  let chosen;
  const reader=createReader({document,viewport:()=>({width:800,height:640})});
  const unknownSource='<b>extra</b>';
  const unknown={source:unknownSource,id:'004',name:'<b>Track</b>',artist:'A & B',duration:60,score:3};
  reader.showRematchCandidates([
    {source:'netease',id:2,name:'Netease',artist:'Artist',duration:60,score:1},
    {source:'zeta',id:3,name:'Zeta',artist:'Artist',duration:60,score:1},
    {source:'qq',id:'001',name:'QQ',artist:'Artist',duration:60,score:1},
    {source:'alpha',id:5,name:'Alpha',artist:'Artist',duration:60,score:1},
    unknown,
    {source:'zeta',id:6,name:'Zeta later',artist:'Artist',duration:60,score:2},
  ],candidate=>{chosen=candidate;},()=>{},[
    {name:'qq',status:'ok'},{name:'empty',status:'no_match'},
    {name:unknownSource,status:'timeout'},{name:'netease',status:'network_error'},
  ]);
  const box=body.children[0];
  assert.deepEqual(box.children.filter(node=>node.className==='rematch-source' || node.tag==='button')
    .map(node=>node.tag==='button' ? node.textContent.split(' · ')[0] : node.textContent), [
    'QQ 音乐','QQ',unknownSource,'<b>Track</b>','网易云音乐','Netease','zeta','Zeta','Zeta later','alpha','Alpha',
  ]);
  assert.deepEqual(box.children.filter(node=>node.className==='rematch-failure').map(node=>node.textContent), [
    '搜索超时', '搜索失败',
  ]);
  assert.ok(parseFloat(box.style.top)>=12);
  assert.ok(parseFloat(box.style.maxHeight)<=616);
  const unknownButton=box.children.find(node=>node.tag==='button' && node.textContent.startsWith('<b>Track</b> · A & B'));
  unknownButton.onclick({stopPropagation(){}});
  assert.equal(chosen, unknown);

  reader.showRematchCandidates([
    {source:'qq',id:'001',name:'QQ',artist:'Artist',duration:60,score:1},
    {source:'netease',id:2,name:'Netease',artist:'Artist',duration:60,score:1},
  ],()=>{},()=>{});
  assert.deepEqual(body.children[1].children.filter(node=>node.className==='rematch-source')
    .map(node=>node.textContent), ['QQ 音乐','网易云音乐']);
});

test('empty failed source keeps its own group instead of warning under the previous source', async () => {
  const {createReader}=await loadModule(vm.createContext({}), 'lyrics/reader-view.js');
  const makeNode=(tag)=>({tag,style:{},children:[],className:'',textContent:'',offsetWidth:300,offsetHeight:300,
    set innerHTML(value){ assert.fail(`Candidate menu wrote HTML: ${value}`); },
    appendChild(child){this.children.push(child);},remove(){this.removed=true;},
  });
  const rem=makeNode('button');
  rem.getBoundingClientRect=()=>({left:20,right:50,top:20,bottom:50});
  const body=makeNode('body');
  const document={getElementById:()=>rem,createElement:makeNode,body};
  const reader=createReader({document,viewport:()=>({width:800,height:640})});
  reader.showRematchCandidates([
    {source:'netease',id:2,name:'Netease',artist:'Artist',duration:60,score:1},
  ],()=>{},()=>{},[
    {name:'netease',status:'ok'},{name:'qq',status:'network_error'},
  ]);
  const box=body.children[0];
  assert.deepEqual(box.children.filter(node=>node.className==='rematch-source')
    .map(node=>node.textContent), ['网易云音乐','QQ 音乐']);
  const failures=box.children.filter(node=>node.className==='rematch-failure');
  assert.deepEqual(failures.map(node=>node.textContent), ['搜索失败']);
});

test('partial source is rendered as a light notice, not a failure', async () => {
  const {createReader}=await loadModule(vm.createContext({}), 'lyrics/reader-view.js');
  const makeNode=(tag)=>({tag,style:{},children:[],className:'',textContent:'',offsetWidth:300,offsetHeight:200,
    set innerHTML(value){ assert.fail(`Candidate menu wrote HTML: ${value}`); },
    appendChild(child){this.children.push(child);},remove(){this.removed=true;},
  });
  const rem=makeNode('button');
  rem.getBoundingClientRect=()=>({left:20,right:50,top:20,bottom:50});
  const body=makeNode('body');
  const document={getElementById:()=>rem,createElement:makeNode,body};
  const reader=createReader({document,viewport:()=>({width:800,height:640})});
  reader.showRematchCandidates([
    {source:'qq',id:'001',name:'QQ',artist:'Artist',duration:60,score:1},
  ],()=>{},()=>{},[{name:'qq',status:'partial'}]);
  const box=body.children[0];
  assert.deepEqual(box.children.filter(node=>node.className==='rematch-source')
    .map(node=>node.textContent), ['QQ 音乐']);
  assert.deepEqual(box.children.filter(node=>node.className==='rematch-partial')
    .map(node=>node.textContent), ['部分结果不可用，结果可能不完整']);
  assert.deepEqual(box.children.filter(node=>node.className==='rematch-failure'), []);
});

test('editing a repeated word highlights its own merged reading span', async () => {
  const {createReader} = await loadModule(vm.createContext({setTimeout(){}}), 'lyrics/reader-view.js');
  const flashes = [];
  const node = (name, dataset) => ({dataset, classList:{add(){flashes.push(name);}}});
  const first = node('first word', {word:'2', start:'1', base:'願'});
  const edited = node('edited word', {word:'12', start:'5', base:'願'});
  const sideA = node('first span', {words:'[1,2]', base:'お願い'});
  const sideB = node('edited span', {words:'[11,12]', base:'お願い'});
  const bad = node('invalid span', {words:'{'});
  const bodyRow = {dataset:{n:'0', lid:'l1'}, querySelectorAll:()=>[first, edited]};
  const sideRow = {dataset:{n:'0'}, querySelectorAll:()=>[sideA, bad, sideB]};
  const ids = {lyr:{querySelectorAll:()=>[bodyRow]}, rmcol:{querySelectorAll:()=>[sideRow]}};
  const row = {ruby:'updated', rmH:'new readings'};
  let request;
  const reader = createReader({document:{getElementById:id=>ids[id]}, lines:()=>[row], currentLine:()=>-1,
    editReading(params, applied){ request = params; applied({index:0, row}); }});
  const oldWord = {dataset:{...edited.dataset, word:'7'}, closest:()=>bodyRow};
  reader.doEdit(oldWord, 'ねが');
  assert.deepEqual(JSON.parse(JSON.stringify(request)), {line:0, lid:'l1', start:5, reading:'ねが'});
  assert.deepEqual(flashes, ['edited word', 'edited span']);

  flashes.length = 0;
  reader.flashAt(0, '2');
  assert.deepEqual(flashes, ['first word', 'first span']);
  flashes.length = 0;
  reader.flashAt(0, '1');
  assert.deepEqual(flashes, ['first span']);
  flashes.length = 0;
  reader.flashAt(0, '99');
  assert.deepEqual(flashes, []);
});

test('a reading edit can clear existing side-column markup', async () => {
  const {doc, viewed} = await rematchDocument();
  viewed.lines = [{lid:'l1', ruby:'old', rm:'old', ky:'old', rmH:'old romanization', kyH:'old keys'}];
  const {row} = doc.applyReadingEdit({lid:'l1', ruby:'new', rm:'', ky:'', rmH:'', kyH:''});
  assert.equal(row.rmH, '');
  assert.equal(row.kyH, '');
});

test('stale pick job is canceled after the create receipt arrives', async () => {
  const created=deferred();
  const p=await rematchDocument({createJob:body=>body?.kind==='pick' ? created.promise : {id:'j1',state:'done',result:{status:'ok',candidates:[{source:'netease',id:42,name:'Candidate',artist:'Artist',duration:120,score:9}]}}});
  await p.doc.openRematchMenu();
  const selection=p.choose()({id:99,name:'Chosen'});
  p.doc.cancelRematch();
  created.resolve({id:'p1',state:'running'});
  await selection;
  await nextTurn();
  assert.equal(p.calls.some(call=>call.path==='/api/jobs/p1/cancel'), true);
  assert.equal(p.calls.some(call=>call.path==='/api/jobs/p1'), false);
});

test('pick failures identify the selected provider', async () => {
  const p=await rematchDocument({onPick:()=>({id:'p1',state:'failed',error_code:'timeout'})});
  await p.doc.openRematchMenu();
  await p.choose()({source:'qq',id:'001',name:'Chosen'});
  assert.match(p.messages[0], /QQ 音乐歌词获取超时/);
});

test('pick version conflict is surfaced from failed job result', async () => {
  const p = await rematchDocument({onPick:()=>({id:'p1',state:'failed',error_code:'version_conflict',result:{conflict:true,error:'stale version'}})});
  await p.doc.openRematchMenu();
  await p.choose()({id:99,name:'Chosen'});
  assert.equal(p.messages.includes('stale version'), true);
  assert.equal(p.calls.some(call=>call.path==='/api/pick'), false);
});

test('view mode is a single mutually exclusive enum', async () => {
  const p = await player();
  p.run("viewed.mode='normal'");
  p.run("document.getElementById('edit').onclick()");
  assert.equal(p.run('viewed.mode'), 'kana');
  p.run("document.getElementById('edit').onclick()");
  assert.equal(p.run('viewed.mode'), 'normal');
});

test('save sends and advances the editor draft base version', async () => {
  const p = await player();
  p.run("viewed.song.version='viewed'; draft.baseVersion='v1'");
  p.edit('changed');
  const saving = p.run('saveLrc(false, true)');
  assert.equal(p.calls[0].body.version, 'v1');
  p.requests[0].resolve({ok: true, version: 'v2'});
  assert.equal(await saving, true);
  assert.equal(p.run('draft.baseVersion'), 'v2');
  assert.equal(p.run('viewed.song.version'), 'viewed');
});
test('skipped empty lyrics save keeps the draft dirty', async () => {
  const p = await player();
  p.edit('draft');
  const saving = p.run('saveLrc(true)');
  p.requests[0].resolve({ok: true, skipped: true});
  assert.equal(await saving, false);
  assert.equal(p.run('draft.dirty'), true);
  assert.match(p.document.getElementById('savehint').textContent, /没有歌词内容/);
});


test('version conflict keeps the draft dirty', async () => {
  const p = await player();
  p.run("draft.baseVersion='v1'");
  p.edit('draft');
  const saving = p.run('saveLrc(false, true)');
  p.requests[0].resolve({ok: false, conflict: true, error: '歌词已更新'});
  assert.equal(await saving, false);
  assert.equal(p.run('draft.dirty'), true);
  assert.equal(p.run("draft.rows[0].text"), 'draft');
});

test('delete failure keeps the draft dirty', async () => {
  const p = await player();
  p.run("uiConfirm=async()=>true; viewed.mode='lrc'; draft.baseVersion='v1'; draft.dirty=true;");
  const deleting = p.run("document.getElementById('lrcfiledel').onclick()");
  await nextTurn();
  assert.equal(p.calls[0].path, '/api/lrc');
  p.requests[0].resolve({ok: false, error: 'conflict'});
  await deleting;
  assert.equal(p.run('draft.dirty'), true);
});

test('replace takes the version after pending save', async () => {
  const p = await player();
  p.run("draft.baseVersion='v1'; viewed.mode='lrc'; draft.pendingSave=Promise.resolve().then(()=>{draft.baseVersion='v2'; return true;});");
  const replacing = p.run("replaceLrc({action:'import_lrc',uid:'u0',text:'x'},'x',()=> 'ok')");
  await nextTurn();
  assert.equal(p.calls[0].body.version, 'v2');
  p.requests[0].resolve({ok: false, error: 'stop'});
  await replacing;
});


test('loading a different song refreshes the viewed version and preserves the draft base', async () => {
  const p = await player();
  p.run("viewed.song.version='v0'; draft.baseVersion='draft-base'");
  const loading = p.run("load('u1')");
  await nextTurn();
  assert.equal(p.calls[0].path, '/api/song/u1');
  p.requests[0].resolve(song('1'));
  assert.equal(await loading, true);
  assert.equal(p.run('viewed.song.uid'), 'u1');
  assert.equal(p.run('viewed.song.version'), 'v1');
  assert.equal(p.run('draft.baseVersion'), 'draft-base');
});

test('delete locks song switching until the response', async () => {
  const p = await player();
  p.run("uiConfirm=async()=>true; viewed.mode='lrc'; draft.dirty=true;");
  const deleting = p.run("document.getElementById('lrcfiledel').onclick()");
  await nextTurn();
  assert.equal(await p.run("load('u1')"), false);
  p.requests[0].resolve({ok: false, error: 'conflict'});
  await deleting;
  assert.equal(p.run('draft.dirty'), true);
});

test('reset response does not cancel a switch already in flight', async () => {
  const p = await player();
  p.run("viewed.mode='normal'; viewed.song.version='v0'; draft.baseVersion='draft-base'; uiConfirm=async()=>true;");
  const resetting = p.run("document.getElementById('resetall').onclick()");
  await nextTurn();
  assert.deepEqual(p.calls[0], {path: '/api/pl', body: {action: 'edit_clear', uid: 'u0', version: 'v0'}});
  const loading = p.run("load('u1')");
  await nextTurn();
  assert.equal(p.calls.length, 2);          // reset + B load
  p.requests[0].resolve({ok: true, version: 'v2'});
  await nextTurn();
  assert.equal(p.calls.length, 2);          // 不能插进 load(A)
  p.requests[1].resolve(song('1'));
  await loading;
  await resetting;
  assert.equal(p.run('viewed.song.uid'), 'u1');
});

test('translation column is opt-in and keeps the second input', async () => {
  const p = await player();
  p.run("draft.translation=false");
  const off = p.run("rowHtml({t:1,text:'原文',trans:'译文'},0)");
  assert.ok(!off.includes('tx trans'));
  p.run("draft.translation=true");
  const on = p.run("rowHtml({t:1,text:'原文',trans:'译文'},0)");
  assert.ok(on.includes('tx trans'));
  assert.ok(on.includes('译文'));
});

test('editing text keeps tokens fully outside the changed span', async () => {
  const p = await player();
  p.run(`draft.rows=[{t:1,text:'君の名前',lid:'l_aaaaaaaa',tokens:[
    {tid:'t_aaaaaaaa',start:0,end:1,base:'君',ruby:'きみ',level:'A'},
    {tid:'t_bbbbbbbb',start:1,end:2,base:'の',ruby:null,level:'K'},
    {tid:'t_cccccccc',start:2,end:4,base:'名前',ruby:'なまえ',level:'A'}]}];
    retokenizeRow(draft.rows[0],'君の名');
    globalThis.__tokens = JSON.stringify(draft.rows[0].tokens);
    globalThis.__payload = JSON.stringify(lrcPayload());`);
  assert.equal(p.run('draft.rows[0].text'), '君の名');
  const tokens = JSON.parse(p.run('__tokens'));
  assert.deepEqual(tokens.map(t => t.tid), ['t_aaaaaaaa', 't_bbbbbbbb']);
  const payload = JSON.parse(p.run('__payload'));
  assert.equal(payload[0].lid, 'l_aaaaaaaa');
  assert.deepEqual(payload[0].tokens.map(t => [t.start, t.end, t.tid]), [
    [0, 1, 't_aaaaaaaa'], [1, 2, 't_bbbbbbbb']
  ]);
});

test('editing inside a token drops that token but shifts later tokens', async () => {
  const p = await player();
  p.run(`draft.rows=[{t:1,text:'君の名前を呼ぶ',tokens:[
    {tid:'t_aaaaaaaa',start:0,end:1,base:'君',ruby:'きみ',level:'A'},
    {tid:'t_bbbbbbbb',start:1,end:2,base:'の',ruby:null,level:'K'},
    {tid:'t_cccccccc',start:2,end:4,base:'名前',ruby:'なまえ',level:'A'},
    {tid:'t_dddddddd',start:4,end:5,base:'を',ruby:null,level:'K'},
    {tid:'t_eeeeeeee',start:5,end:7,base:'呼ぶ',ruby:'よぶ',level:'A'}]}];
    retokenizeRow(draft.rows[0],'君の名を呼ぶ');
    globalThis.__tokens = JSON.stringify(draft.rows[0].tokens);`);
  const tokens = JSON.parse(p.run('__tokens'));
  assert.deepEqual(tokens.map(t => t.tid), ['t_aaaaaaaa', 't_bbbbbbbb', 't_dddddddd', 't_eeeeeeee']);
  assert.deepEqual(tokens.at(-1), {tid:'t_eeeeeeee', start:4, end:6, base:'呼ぶ', ruby:'よぶ', level:'A'});
});

test('splitting a row moves right-side tokens to the new row', async () => {
  const p = await player();
  p.run(`draft.rows=[{t:1,text:'君の名前',lid:'l_aaaaaaaa',tokens:[
    {tid:'t_aaaaaaaa',start:0,end:1,base:'君'},
    {tid:'t_bbbbbbbb',start:1,end:2,base:'の'},
    {tid:'t_cccccccc',start:2,end:4,base:'名前'}]}];
    globalThis.__right = splitRow(draft.rows[0], 2);
    globalThis.__state = JSON.stringify(draft.rows[0]) + '|' + JSON.stringify(__right);`);
  const [left, right] = p.run('__state').split('|').map(JSON.parse);
  assert.equal(left.text, '君の');
  assert.deepEqual(left.tokens.map(t => t.tid), ['t_aaaaaaaa', 't_bbbbbbbb']);
  assert.equal(right.text, '名前');
  assert.deepEqual(right.tokens, [{tid:'t_cccccccc', start:0, end:2, base:'名前'}]);
});

test('merging rows keeps both sides token ids and shifts the right side', async () => {
  const p = await player();
  p.run(`draft.rows=[{t:1,text:'君の',tokens:[{tid:'t_aaaaaaaa',start:0,end:1,base:'君'}]},
                 {t:2,text:'名前',tokens:[{tid:'t_cccccccc',start:0,end:2,base:'名前'}]}];
    mergeRows(draft.rows[0], ER0WS_PLACEHOLDER);`.replace('ER0WS_PLACEHOLDER', 'draft.rows[1]'));
  assert.equal(p.run('draft.rows[0].text'), '君の名前');
  assert.deepEqual(JSON.parse(p.run('JSON.stringify(draft.rows[0].tokens)')).map(t => [t.tid, t.start, t.end]), [
    ['t_aaaaaaaa', 0, 1], ['t_cccccccc', 2, 4]
  ]);
});

test('save response ids are merged back into matching rows', async () => {
  const p = await player();
  p.run(`draft.rows=[{t:1,text:'君の名'}];
    mergeSavedIds([{i:0,text:'君の名',lid:'l_aaaaaaaa',tokens:[
      {tid:'t_bbbbbbbb',start:0,end:1,base:'君'}]}]);
    globalThis.__row = JSON.stringify(draft.rows[0]);`);
  assert.deepEqual(JSON.parse(p.run('__row')), {
    t: 1, text: '君の名', lid: 'l_aaaaaaaa',
    tokens: [{tid: 't_bbbbbbbb', start: 0, end: 1, base: '君'}]
  });
  p.run(`draft.rows=[{t:1,text:'changed'}];
    mergeSavedIds([{i:0,text:'old',lid:'l_aaaaaaaa',tokens:[]}]);
    globalThis.__row = JSON.stringify(draft.rows[0]);`);
  assert.equal(JSON.parse(p.run('__row')).lid, undefined);
});

test('split at line start keeps the content lid on the right row', async () => {
  const p = await player();
  p.run(`draft.rows=[{t:1,text:'君の名',lid:'l_aaaaaaaa',tokens:[]}];
    globalThis.__right = splitRow(draft.rows[0], 0);
    globalThis.__left = JSON.stringify(draft.rows[0]) + '|' + JSON.stringify(__right);`);
  const [left, right] = p.run('__left').split('|').map(JSON.parse);
  assert.equal(left.text, '');
  assert.equal(right.text, '君の名');
  assert.equal(right.lid, 'l_aaaaaaaa');
  assert.notEqual(left.lid, 'l_aaaaaaaa');
});

test('merging into an empty row takes the content lid from the right row', async () => {
  const p = await player();
  p.run(`draft.rows=[{t:1,text:'',lid:'l_empty'}, {t:2,text:'君の名',lid:'l_content',tokens:[]}];
    mergeRows(draft.rows[0], ER0WS_PLACEHOLDER);`.replace('ER0WS_PLACEHOLDER', 'draft.rows[1]'));
  assert.equal(p.run('draft.rows[0].text'), '君の名');
  assert.equal(p.run('draft.rows[0].lid'), 'l_content');
});

test('one text edit burst creates one undo snapshot', async () => {
  const p = await player();
  p.run(`draft.rows=[{t:1,text:'old'}]; draft.undo=[]; draft.redo=[]; draft.textEditRow=null;
    beginTextEdit(0); beginTextEdit(0); beginTextEdit(0);
    globalThis.__undo = draft.undo.length;`);
  assert.equal(p.run('__undo'), 1);
});

test('merge response carries ruby and level', async () => {
  const p = await player();
  p.run(`draft.rows=[{t:1,text:'君'}];
    mergeSavedIds([{i:0,text:'君',lid:'l_aaaaaaaa',tokens:[
      {tid:'t_bbbbbbbb',start:0,end:1,base:'君',ruby:'きみ',level:'A'}]}]);
    globalThis.__token = JSON.stringify(draft.rows[0].tokens[0]);`);
  assert.deepEqual(JSON.parse(p.run('__token')), {
    tid:'t_bbbbbbbb', start:0, end:1, base:'君', ruby:'きみ', level:'A'
  });
});

test('save ids do not merge when the editor revision changed', async () => {
  const p = await player();
  p.run(`viewed.mode='lrc'; viewed.song={idx:'0',uid:'u0'};
    draft.rows=[{t:1,text:'old'}]; draft.dirty=true; draft.revision=0;`);
  const saving = p.run('saveLrc(true)');
  p.run(`draft.rows[0].text='new'; markDirty();`);
  p.requests[0].resolve({ok:true, version:'v2', ids:[
    {i:0,text:'old',lid:'l_old',tokens:[
      {tid:'t_old',start:0,end:3,base:'old'}]}]});
  await saving;
  assert.equal(p.run('draft.rows[0].text'), 'new');
  assert.equal(p.run('draft.rows[0].lid'), undefined);
});

test('v2 rows mode loads, serializes and saves rows', async () => {
  const p = await player();
  p.run("viewed.mode='lrc';");
  const opening = p.run('openLrcEditor()');
  p.requests[0].resolve({ok:true, version:'v2', model:2, rows:[
    {id:'r1', kind:'metadata', text:'[ar:X]', t:null},
    {id:'r2', kind:'lyric', text:'君', t:1, lid:'l_aaa',
     tokens:[{tid:'t_aaa',start:0,end:1,base:'君',ruby:'きみ',level:'A'}], trans:'你'},
    {id:'r3', kind:'blank', text:'', t:null},
    {id:'r4', kind:'lyric', text:'花', t:3, lid:'l_bbb', tokens:[], trans:''},
  ]});
  await opening;
  assert.equal(p.run('draft.rows.length'), 4);
  assert.equal(p.run('lrcText()'), '[ar:X]\n[00:01.00]君\n\n[00:03.00]花\n');
  const saving = p.run('saveLrc(true, true)');
  assert.equal(p.calls.at(-1).body.action, 'save_rows');
  assert.equal(p.calls.at(-1).body.rows[1].lid, 'l_aaa');
  assert.equal(p.calls.at(-1).body.rows[1].trans, '你');
  p.requests[1].resolve({ok:true, version:'v3'});
  await saving;
  assert.equal(p.run('draft.dirty'), false);
});

test('split at line start gives lid, time and translation to content side', async () => {
  const p = await player();
  const result = p.run(`(() => {
    const row={t:1.0,text:'君',lid:'l_old',trans:'你',tokens:[]};
    const right=splitRow(row,0);
    return {leftT:row.t,leftTrans:row.trans,leftLid:row.lid,leftKind:row.kind,
            rightT:right.t,rightTrans:right.trans,rightLid:right.lid,rightKind:right.kind};
  })()`);
  assert.equal(result.leftKind, 'blank');
  assert.equal(result.leftTrans, '');
  assert.equal(result.leftT, null);
  assert.notEqual(result.leftLid, 'l_old');
  assert.equal(result.rightKind, 'lyric');
  assert.equal(result.rightTrans, '你');
  assert.equal(result.rightT, 1.0);
  assert.equal(result.rightLid, 'l_old');
});

test('clear then retype gives a new identity and empty translation', async () => {
  const p = await player();
  const result = p.run(`(() => {
    const row={t:1.0,text:'君',lid:'l_old',trans:'你',
               tokens:[{tid:'t1',start:0,end:1,base:'君',ruby:'きみ',level:'A'}]};
    retokenizeRow(row,'');
    const cleared={lid:row.lid,trans:row.trans,tokens:row.tokens.length,kind:row.kind};
    retokenizeRow(row,'花');
    return {cleared,lid:row.lid,trans:row.trans,tokens:row.tokens.length,kind:row.kind};
  })()`);
  assert.equal(result.cleared.kind, 'blank');
  assert.equal(result.cleared.lid, null);
  assert.equal(result.cleared.trans, '');
  assert.equal(result.cleared.tokens, 0);
  assert.equal(result.kind, 'lyric');
  assert.notEqual(result.lid, 'l_old');
  assert.equal(result.trans, '');
  assert.equal(result.tokens, 0);
});

test('applyEdit updates the version used by the next line edit', async () => {
  const p = await player();
  p.run(`viewed.song={idx:'0',uid:'u0',version:'v1'}; viewed.lines=[{lid:'l_a',ruby:'',rm:'',ky:''}];`);
  p.run(`applyEdit({line:0,lid:'l_a',version:'v2',ruby:'<span></span>',rm:'',ky:''})`);
  assert.equal(p.run('viewed.song.version'), 'v2');
});

test('play mode cycles list -> one -> shuffle -> list', async () => {
  const p = await player();
  assert.equal(p.run('playing.mode'), 'list');
  p.run('cyclePlayMode()');
  assert.equal(p.run('playing.mode'), 'one');
  p.run('cyclePlayMode()');
  assert.equal(p.run('playing.mode'), 'shuffle');
  p.run('cyclePlayMode()');
  assert.equal(p.run('playing.mode'), 'list');
});

test('shuffle plays every song once before reshuffling', async () => {
  const p = await player();
  const list = ['a','b','c','d','e'];
  p.run(`library.lists=[{id:'x',items:${JSON.stringify(list.map(uid=>({uid})))} }];
         library.selectedList='x'; playing.uid='a'; setPlayMode('shuffle');`);
  assert.equal(p.run('playing.shufflePool.length'), 4);
  assert.equal(p.run("playing.shufflePool.includes('a')"), false);
  let cur = 'a';
  const seen = new Set(['a']);
  for(let i=0; i<4; i++){
    cur = p.run(`takeShuffleUid(${JSON.stringify(list)}, '${cur}')`);
    seen.add(cur);
  }
  assert.deepEqual([...seen].sort(), list);
  // 池空后开始新一轮，且不会立刻重复上一首
  const next = p.run(`takeShuffleUid(${JSON.stringify(list)}, '${cur}')`);
  assert.notEqual(next, cur);
});

test('next/prev line clamps at first and last', async () => {
  const p = await player();
  p.run(`viewed.lines=[{t:1,text:'一'},{t:2,text:'二'},{t:3,text:'三'}]; viewed.mode='normal'; audio.src='/audio/a';`);
  await p.run('audio.preload()');
  const at = async (time, direction) => {
    await p.run(`audio.seek(${time})`);
    return p.run(`nextIdx(${direction})`);
  };
  assert.equal(await at(0, 1), 0);
  assert.equal(await at(0, -1), 0);
  assert.equal(await at(1, 1), 1);
  assert.equal(await at(1, -1), 0);
  assert.equal(await at(3.5, 1), 2);
  assert.equal(await at(3.5, -1), 1);
});

test('second-row target changes audio without changing viewed song', async () => {
  const p = await player();
  p.run(`library.lists=[{id:'x',items:[
    {uid:'a',title:'A song',artist:'A artist'},
    {uid:'b',title:'B song',artist:'B artist'}]}];
    library.selectedList='x';
    viewed.song={idx:'1',uid:'b',title:'B song',artist:'B artist',lines:[]};
    playing.uid='b';`);
  p.run("playTarget('a')");
  assert.equal(p.run('viewed.song.uid'), 'b');
  assert.equal(p.run('playing.uid'), 'a');
  assert.equal(p.run('playing.item.uid'), 'a');
  assert.match(p.document.getElementById('ttl').textContent, /A song/);
  assert.equal(p.document.getElementById('backplaying').hidden, false);
});

test('second-row follows view only when viewing the playing song', async () => {
  const p = await player();
  p.run(`library.lists=[{id:'x',items:[
    {uid:'a',title:'A',artist:'x'},
    {uid:'b',title:'B',artist:'x'},
    {uid:'c',title:'C',artist:'x'}]}]; library.selectedList='x';`);
  // 查看 B，播放 A：只切音频，不改查看
  p.run(`viewed.song={idx:'1',uid:'b',title:'B',artist:'x',lines:[]}; playing.uid='a';
         load=()=>{ globalThis._loaded=true; return Promise.resolve(true); };
         globalThis._loaded=false; stepSong(1);`);
  assert.equal(p.run('viewed.song.uid'), 'b');
  assert.equal(p.run('playing.uid'), 'b');
  assert.equal(p.run('globalThis._loaded'), false);
  // 查看 A，播放 A：跟随切歌
  p.run(`viewed.song={idx:'0',uid:'a',title:'A',artist:'x',lines:[]}; playing.uid='a';
         globalThis._loaded=false; stepSong(1);`);
  assert.equal(p.run('globalThis._loaded'), true);
});

test('transport seek works while viewing another song', async () => {
  const p = await player();
  p.run(`viewed.song={idx:'1',uid:'b',title:'B',artist:'x',lines:[]};
         playing.uid='a'; audio.src='/audio/a';`);
  await p.run('audio.preload()');
  await p.run('controller.seekSong(5)');
  assert.equal(p.run('audio.currentTime'), 5);
  assert.equal(p.run('viewed.song.uid'), 'b');
});

test('failed play mode persistence rolls back', async () => {
  const p = await player();
  p.run("api=()=>Promise.resolve({ok:false,error:'disk'}); setPlayMode('one', true);");
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(p.run('playing.mode'), 'list');
  assert.match(p.run('messages.at(-1)'), /disk/);
});

test('playTarget reports missing target', async () => {
  const p = await player();
  p.run("done=(m)=>globalThis._msg=m; playTarget('missing-uid')");
  assert.equal(p.run('globalThis._msg'), '歌曲不可用');
});

test('editor follows normal-view line by lid or nearest time', async () => {
  const p = await player();
  assert.equal(p.run("editorRowIndex({lid:'l20'},[{lid:'l1'},{lid:'l20'}])"), 1);
  assert.equal(p.run("editorRowIndex({t:9.5},[{t:1},{t:8},{t:10}])"), 2);
  assert.equal(p.run("editorRowIndex({t:100},[{t:1},{t:2}])"), 1);
});

test('replace does not overwrite when draft save fails', async () => {
  const p = await player();
  p.run(`viewed.mode='lrc'; viewed.song={idx:'0',uid:'u1',title:'X',version:'v',lines:[]};
         draft.rows=[{t:1,text:'draft',trans:''}]; draft.dirty=true; draft.baseVersion='v';`);
  const replacing = p.run(`replaceLrc({action:'import_lrc',uid:viewed.song.uid,text:'[00:02.00]new'},'导入中…',
                    ()=>'ok')`);
  assert.equal(p.calls[0]?.path, '/api/lrc');
  assert.equal(p.calls[0].body.action, 'save_rows');
  p.requests[0].resolve({ok:false,error:'disk'});
  await replacing;
  assert.equal(p.calls.length, 1);          // 没有发起 import
  assert.equal(p.run('draft.dirty'), true);
});

test('openLrcEditor keeps draft when pre-open save fails', async () => {
  const p = await player();
  p.run(`viewed.mode='lrc'; viewed.song={idx:'0',uid:'u1',title:'X',version:'v',lines:[]};
         draft.rows=[{t:1,text:'draft',trans:''}]; draft.dirty=true; draft.baseVersion='v';`);
  const opening = p.run('openLrcEditor(true)');
  assert.equal(p.calls[0].body.action, 'save_rows');
  p.requests[0].resolve({ok:false,error:'disk'});
  await opening;
  assert.equal(p.calls.length, 1);
  assert.equal(p.run('draft.rows[0].text'), 'draft');
  assert.equal(p.run('draft.dirty'), true);
});

test('conflict keeps draft dirty and pauses automatic retry', async () => {
  const p = await player();
  p.run("draft.baseVersion='v1'");
  p.edit('draft');
  const saving = p.run('saveLrc(true)');
  p.requests[0].resolve({ok:false, conflict:true, error:'歌词已更新'});
  assert.equal(await saving, false);
  assert.equal(p.run('draft.dirty'), true);
  assert.equal(p.run('draft.conflict'), true);
});

test('conflict reload discards local draft after confirmation', async () => {
  const p = await player();
  p.run("viewed.mode='lrc'; draft.dirty=true; draft.conflict=true; uiLrcConflict=async()=>'reload';");
  assert.equal(await p.run('resolveLrcConflict(false)'), true);
  assert.equal(p.run('draft.dirty'), false);
  assert.equal(p.run('draft.conflict'), false);
});

test('a failed conflict reload preserves the local draft and its base version', async () => {
  const p = await player();
  p.run("draft.dirty=true; draft.conflict=true; draft.baseVersion='base'; uiLrcConflict=async()=>'reload'");
  const resolving = p.run('resolveLrcConflict()');
  await nextTurn();
  p.requests[0].resolve({ok:false, error:'unavailable'});
  assert.equal(await resolving, false);
  assert.equal(p.run('draft.rows[0].text'), 'original');
  assert.equal(p.run('draft.dirty'), true);
  assert.equal(p.run('draft.conflict'), true);
  assert.equal(p.run('draft.baseVersion'), 'base');
});

test('conflict overwrite loads new version then saves local rows', async () => {
  const p = await player();
  p.run(`viewed.mode='lrc'; viewed.song={idx:'0',uid:'u1',title:'X',version:'v1',lines:[]};
         draft.rows=[{t:1,text:'local',trans:''}]; draft.dirty=true; draft.baseVersion='v1';
         draft.conflict=true; uiLrcConflict=async()=>true;`);
  const resolving = p.run('resolveLrcConflict(false)');
  await nextTurn();
  p.requests[0].resolve({ok:true, version:'v2'});
  await nextTurn();
  p.requests[1].resolve({ok:true});
  await nextTurn();
  p.requests[2].resolve({ok:true, version:'v3'});
  assert.equal(await resolving, true);
  assert.equal(p.run('draft.baseVersion'), 'v3');
  assert.equal(p.run('draft.dirty'), false);
  assert.equal(p.run('draft.rows[0].text'), 'local');
  assert.deepEqual(p.calls.map(call => call.body.action), ['load', 'snapshot', 'save_rows']);
});

test('openLrcEditor keeps edits made while its request is in flight', async () => {
  const p = await player();
  p.run(`viewed.mode='lrc'; viewed.song={idx:'0',uid:'u1',title:'X',version:'v',lines:[]};
         draft.rows=[{t:1,text:'before',trans:''}]; draft.dirty=false;`);
  const opening = p.run('openLrcEditor(true)');
  p.edit('during');
  p.requests[0].resolve({ok:true, version:'v2', rows:[{kind:'lyric',t:1,text:'server',trans:''}]});
  assert.equal(await opening, false);
  assert.equal(p.run('draft.rows[0].text'), 'during');
  assert.equal(p.run('draft.dirty'), true);
});

test('merging into an empty row falls back to the right row time', async () => {
  const p = await player();
  const r = p.run(`(() => {
    const cases = [
      [{t:null,text:''},{t:2,text:'君'}],
      [{t:1,text:'前'},{t:2,text:'君'}],
      [{t:null,text:'前'},{t:null,text:'君'}],
      [{t:0,text:'前'},{t:2,text:'君'}],
    ];
    return cases.map(([a,b])=>{ mergeRows(a,b); return a.t; });
  })()`);
  assert.equal(JSON.stringify(r), JSON.stringify([2, 1, null, 0]));
});

test('time order guards reject out-of-order values', async () => {
  const p = await player();
  const r = p.run(`(() => {
    draft.rows=[{t:1,text:'a'},{t:5,text:'b'},{t:10,text:'c'}];
    return {
      ok: timeFitsRow(1,3),
      low: timeFitsRow(1,0),
      high: timeFitsRow(1,11),
      insertOk: timeFitsInsert(1,[{t:2},{t:4}]),
      insertBad: timeFitsInsert(1,[{t:6}]),
      tailBad: timeFitsInsert(3,[{t:9}]),
    };
  })()`);
  assert.equal(r.ok, true);
  assert.equal(r.low, false);
  assert.equal(r.high, false);
  assert.equal(r.insertOk, true);
  assert.equal(r.insertBad, false);
  assert.equal(r.tailBad, false);
});

test('redo clears the text edit cursor', async () => {
  const p = await player();
  p.run(`draft.rows=[{t:1,text:'old'}];
    draft.undo=[JSON.stringify([{t:2,text:'undo'}])];
    draft.redo=[JSON.stringify([{t:3,text:'redo'}])];
    draft.textEditRow=0; redo();`);
  assert.equal(p.run('draft.textEditRow'), null);
});

test('translation edits are undoable and default column is on', async () => {
  const p = await player();
  assert.equal(p.run('draft.translation'), true);
  p.run(`draft.rows=[{t:1,text:'君',trans:'old'}]; draft.undo=[]; draft.redo=[]; draft.textEditRow=null;
    updateTransRow({dataset:{i:0}, value:'new'});
    updateTransRow({dataset:{i:0}, value:'newer'});`);
  assert.equal(p.run('draft.rows[0].trans'), 'newer');
  assert.equal(p.run('draft.undo.length'), 1);
});

test('redo clamps the selected row to the restored row count', async () => {
  const p = await player();
  p.run(`draft.rows=[{t:1,text:'a'},{t:2,text:'b'},{t:3,text:'c'}];
    draft.selected=2; draft.redo=[JSON.stringify([{t:1,text:'only'}])];
    redo();`);
  assert.equal(p.run('draft.selected'), 0);
});

test('rendering the table clears the text edit cursor', async () => {
  const p = await player();
  p.run("draft.rows=[{t:1,text:'old'}]; draft.textEditRow=0; renderLrcTable();");
  assert.equal(p.run('draft.textEditRow'), null);
});

test('B returns to the playing song only when the back button is visible', async () => {
  const p = await player();
  const back = p.document.getElementById('backplaying');
  let clicked = 0;
  back.click = () => { clicked++; };
  back.hidden = false;
  p.dispatch('keydown', {target: {tagName: 'BODY'}, key: 'b', preventDefault() {}});
  assert.equal(clicked, 1);
  back.hidden = true;
  p.dispatch('keydown', {target: {tagName: 'BODY'}, key: 'B', preventDefault() {}});
  assert.equal(clicked, 1);
});

test('key shortcuts are no-op without playback', async () => {
  const p = await player();
  p.run("playing.uid=null; playing.item=null;");
  p.dispatch('keydown', {target:{tagName:'BODY'}, key:'=', code:'Equal', preventDefault(){}});
  assert.equal(p.calls.length, 0);
});

test('shortcut help contains the key controls', () => {
  const src = readFileSync(join(staticDir, 'shortcuts.js'), 'utf8');
  assert.match(src, /降 \/ 升 key/);
  assert.match(src, /k\('-'\)/);
});

test('Cmd+viewed.song on the lyrics page persists cache lyrics and updates version', async () => {
  const p = await player();
  p.run("viewed.song={uid:'u0',version:'old'}; playing.uid='playing'; viewed.mode='normal'; draft.baseVersion='draft-base'; globalThis.reloaded=false; load=async()=>{globalThis.reloaded=true; return true;}");
  p.dispatch('keydown', {target:{tagName:'BUTTON'}, metaKey:true, key:'s', preventDefault(){}});
  assert.equal(p.calls[0].path, '/api/lrc');
  assert.equal(p.calls[0].body.action, 'persist');
  assert.equal(p.calls[0].body.version, 'old');
  assert.equal(p.calls[0].body.uid, 'u0');
  p.requests[0].resolve({ok:true, version:'v2'});
  await nextTurn();
  assert.equal(p.run('viewed.song.version'), 'v2');
  assert.equal(p.run('draft.baseVersion'), 'draft-base');
  assert.equal(p.run('globalThis.reloaded'), true);
  assert.match(p.run('messages.at(-1)'), /歌词已保存/);
});

test('Cmd+viewed.song on the lyrics page reports an existing nhlrc', async () => {
  const p = await player();
  p.run("viewed.song={uid:'u0',version:'v1'}; viewed.mode='normal'; draft.baseVersion='v1'; globalThis.reloaded=false; load=async()=>{globalThis.reloaded=true; return true;}");
  p.dispatch('keydown', {target:{tagName:'BODY'}, metaKey:true, key:'s', preventDefault(){}});
  p.requests[0].resolve({ok:true, already:true, version:'v1'});
  await nextTurn();
  assert.match(p.run('messages.at(-1)'), /nhlrc/);
  assert.equal(p.calls.length, 1);
  assert.equal(p.run('globalThis.reloaded'), false);
});

test('persist conflict reloads the viewed song instead of overwriting', async () => {
  const p = await player();
  p.run("viewed.song={uid:'u0',version:'old'}; viewed.mode='normal'; draft.baseVersion=null; globalThis.reloaded=false; load=async()=>{globalThis.reloaded=true; return true;}");
  p.dispatch('keydown', {target:{tagName:'BODY'}, metaKey:true, key:'s', preventDefault(){}});
  p.requests[0].resolve({ok:false, conflict:true, error:'lyrics changed'});
  await nextTurn();
  assert.equal(p.run('globalThis.reloaded'), true);
  assert.match(p.run('messages.at(-1)'), /重新加载/);
});

test('client error reporting uses the shared dedupe map', async () => {
  const p = await player();
  const before = p.calls.length;
  p.run("reportClientError('probe', 'boom')");
  assert.equal(p.calls.length, before + 1);
  assert.equal(p.calls.at(-1).path, '/api/log');
  p.run("reportClientError('probe', 'boom')");
  assert.equal(p.calls.length, before + 1);
});

test('1.25 is not clamped by the hidden range step', async () => {
  const p = await player();
  p.run("setSpeedUI(1.25, false)");
  assert.equal(p.run("document.getElementById('rate').step"), 'any');
  assert.equal(p.run("document.getElementById('rate').value"), '1.25');
  assert.equal(p.run("document.getElementById('speedpick').textContent"), '1.25×');
});

test('speed choices use one canonical 10 percent list', async () => {
  const p = await player();
  assert.equal(p.run('JSON.stringify(SPEED_VALUES)'),
    JSON.stringify([1.25,1.2,1.1,1.0,0.9,0.8,0.7,0.6,0.5]));
  assert.equal(p.run('speedLabel(1.25)'), '1.25×');
  assert.equal(p.run('speedLabel(1.2)'), '1.2×');
  assert.equal(p.run('speedLabel(1.0)'), '1.0×');
  assert.equal(p.run('speedLabel(0.5)'), '0.5×');
});

test('speed shortcut follows canonical list endpoints', async () => {
  const p = await player();
  p.run("playing.uid='u0'; playing.item={uid:'u0'}; document.getElementById('rate').value='1.2';");
  p.dispatch('keydown', {target:{tagName:'BODY'}, key:']', preventDefault(){}});
  assert.equal(Number(p.run("document.getElementById('rate').value")), 1.25);
  p.dispatch('keydown', {target:{tagName:'BODY'}, key:']', preventDefault(){}});
  assert.equal(Number(p.run("document.getElementById('rate').value")), 1.25);
  p.run("document.getElementById('rate').value='0.5';");
  p.dispatch('keydown', {target:{tagName:'BODY'}, key:'[', preventDefault(){}});
  assert.equal(Number(p.run("document.getElementById('rate').value")), 0.5);
});

test('audio engine errors surface a message and a client log', async () => {
  const p = await player();
  p.run("viewed.song={uid:'u0',title:'A'}; playing.uid='u0'; playing.item={uid:'u0',title:'A'};");
  p.run("audio._emit('error')");
  assert.match(p.run('messages.at(-1)'), /音频读取失败/);
  assert.equal(p.calls.at(-1).path, '/api/log');
});

test('native loop button passes current position as lead-in', async () => {
  const p = await player();
  p.run("viewed.mode='normal'; viewed.song={uid:'u0'}; playing.uid='u0'; viewed.lines=[{t:2,text:'a'},{t:4,text:'b'}]; playing.loop=true; playing.loopRow=0; audio._playing=true; audio._current=2.5; audio._duration=10; audio._src='';");
  p.run("audio.setLoop=(a,b,c)=>{window.__loop=[a,b,c]; return Promise.resolve(true);}; syncNativeLoop();");
  assert.equal(p.run('JSON.stringify(window.__loop)'), '[2,4,2.5]');
});

test('document load captures the vocals status token before awaiting the song payload', async () => {
  const {createLyricsDocument} = await loadModule(vm.createContext({}), 'lyrics/document.js');
  const calls = [];
  const pending = deferred();
  let token = 0;
  const doc = createLyricsDocument({
    api: async path => {
      if (path === '/api/song/u0') return pending.promise;
      throw new Error('unexpected request ' + path);
    },
    jobs: {}, dispatch() {}, isLoadCurrent: () => true, switchViewedSong: async () => true,
    invalidateWaveRequest() {},
    syncLyricMark() {}, syncModes() {}, clearWaveform() {}, markViewing() {},
    showVocals: (song, statusToken) => calls.push([song.uid, statusToken]),
    vocalsStatusToken: () => ++token,
    syncBackPlaying() {}, paintTicks() {}, renderLrcTable() {}, render() {},
    showPendingSong() {}, clearLyrics() {}, showOffset() {}, clearMenus() {},
    lockRematch() {}, showRematchCandidates() {}, busy() {}, done() {}, flash() {},
    viewedDuration: () => 0, refreshLibrary() {},
  }, {});
  const loading = doc.loadDocument('u0', undefined, 1, () => {});
  await new Promise(resolve => setImmediate(resolve));
  token = 99; // a status update lands while the song payload is still in flight
  pending.resolve({uid: 'u0', lines: [{t: 0, text: 'x'}], version: 'v'});
  await loading;
  assert.deepEqual(calls.at(-1), ['u0', 1]);
});
