const assert = require('node:assert/strict');
const vm = require('node:vm');
const test = require('node:test');
const {loadModule} = require('./helpers/frontend.cjs');

async function makePlayback(opts = {}) {
  const handlers = {};
  const emit = type => { for (const fn of handlers[type] || []) fn(); };
  const audio = {
    duration: 10, paused: false, ended: false, playbackRate: 1,
    readyState: 4, src: '/audio/A', lastError: '',
    loop: false, loopStart: 0, loopEnd: 0,
    addEventListener(type, fn) { (handlers[type] ||= []).push(fn); },
    count(type) { return (handlers[type] || []).length; },
    removeEventListener(type, fn) {
      handlers[type] = (handlers[type] || []).filter(x => x !== fn);
    },
    preload() { return Promise.resolve(); },
    play() { this.paused = false; emit('play'); return Promise.resolve(); },
    pause() { this.paused = true; emit('pause'); },
    setLoop() { return Promise.resolve(true); },
    clearLoop() { return Promise.resolve(true); },
    setTransform() { return Promise.resolve(true); },
    resync() { return Promise.resolve(); },
  };
  let current = 0;
  Object.defineProperty(audio, 'currentTime', {
    get() { return current; },
    set(v) {
      current = v;
      if (opts.emitSeeked !== false) emit('seeked');
    },
  });
  const {createPlaybackController} = await loadModule(vm.createContext({}), 'playback/controller.js');
  const playback = createPlaybackController({
    audio,
    setTimeout(fn) { if (opts.immediateTimeout) fn(); }, clearTimeout() {},
    ...opts.ports,
  });
  return {audio, playback, emit};
}

test('playback snapshot is the single time source', async () => {
  let key = 0;
  const {audio, playback} = await makePlayback({ports: {getKey: () => key}});
  const snap = playback.snapshot();
  assert.equal(snap.songTime, 0);
  assert.equal(snap.duration, 10);
  assert.equal(snap.playing, true);
  assert.equal(snap.key, 0);
  key = -2;
  audio.loop = true;
  audio.lastError = 'helper error';
  assert.equal(playback.snapshot().key, -2);
  assert.equal(playback.snapshot().loop, true);
  assert.equal(playback.snapshot().error, 'helper error');
});

test('source transition uses target-source metadata and commits its effective position', async()=>{
  let paints=0;
  const {audio,playback}=await makePlayback({ports:{paintTransport:()=>{paints++;}}});
  audio.currentTime=4.5;
  playback.beginSourceTransition({current:4.5,duration:10,playing:true,ended:false,
    rate:1,key:0,loop:false},7);
  audio.src='/audio/A?source=accompaniment';
  audio.currentTime=0;
  audio.duration=12;
  audio.paused=true;
  assert.equal(playback.currentSongTime(),4.5);
  assert.equal(playback.duration(),0);
  assert.equal(playback.snapshot().playing,true);
  assert.equal(playback.endSourceTransition(6),false);
  assert.equal(playback.currentSongTime(),4.5);
  audio.currentTime=5;
  audio.paused=false;
  playback.markSourceMetadata(0,12);
  playback.setEffectivePosition(5,12,7);
  const endState=playback.endSourceTransition(7);
  assert.equal(endState.userSeek,null);
  assert.equal(endState.userPlaying,true);
  assert.equal(endState.userVolume,null);
  assert.equal(endState.userMuted,null);
  assert.equal(playback.currentSongTime(),5);
  assert.equal(playback.duration(),12);
  assert.equal(paints,1);
});

test('source transition inherits only pending intent and clears it after commit',async()=>{
  const {playback}=await makePlayback();
  playback.beginSourceTransition({current:4,duration:10,playing:true,ended:false,rate:1,key:0,loop:false},1);
  playback.recordUserIntent({requestedSeek:9,rate:0.8,key:-2,loopEnabled:true});
  const first=playback.sourceTransitionState(1);
  assert.equal(first.userSeek,9);
  assert.equal(first.rate,0.8);
  assert.equal(first.key,-2);
  assert.equal(first.loopEnabled,true);
  assert.ok(first.revision>0);
  playback.beginSourceTransition({current:4,duration:10,playing:true,ended:false,rate:1,key:0,loop:false},2);
  const inherited=playback.sourceTransitionState(2);
  assert.equal(inherited.userSeek,9);
  assert.equal(inherited.rate,0.8);
  playback.endSourceTransition(2);
  playback.beginSourceTransition({current:4,duration:10,playing:true,ended:false,rate:1,key:0,loop:false},3);
  const fresh=playback.sourceTransitionState(3);
  assert.equal(fresh.userSeek,null);
  assert.equal(fresh.rate,null);
});

test('effective playback context does not borrow duration from the previous source',async()=>{
  const {playback}=await makePlayback();
  playback.beginSourceTransition({current:4,duration:8,playing:true,ended:false,rate:1,key:0,loop:false},1);
  playback.recordUserIntent({requestedSeek:39.2});
  assert.equal(playback.playbackContext().time,39.2);
  assert.equal(playback.playbackContext().duration,0);
});

test('playback seekSong seeks and preserves playing state', async () => {
  const {audio, playback} = await makePlayback();
  const ok = await playback.seekSong(3.5);
  assert.equal(ok, true);
  assert.equal(audio.currentTime, 3.5);
  assert.equal(audio.paused, false);
});

test('toggle during seek internal pause follows logical play intent',async()=>{
  let finishSeek;
  let plays=0;
  const {audio,playback}=await makePlayback();
  const play=audio.play.bind(audio);
  audio.play=()=>{plays++;return play();};
  audio.seek=()=>new Promise(resolve=>{finishSeek=resolve;});
  const seeking=playback.seekSong(4);
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(audio.paused,true);
  assert.equal(playback.isPlayingIntent(),true);
  playback.toggle();
  assert.equal(playback.isPlayingIntent(),false);
  finishSeek(true);
  assert.equal(await seeking,true);
  assert.equal(audio.paused,true);
  assert.equal(plays,0);
});

test('playback keeps lyric and waveform time at the seek target until helper confirmation', async () => {
  const {audio, playback, emit} = await makePlayback();
  let confirmSeek;
  let started;
  const seekStarted = new Promise(resolve => { started = resolve; });
  audio.seek = target => new Promise(resolve => {
    confirmSeek = () => { audio.currentTime = target; resolve(); };
    emit('seeked');
    started();
  });
  const pending = playback.seekSong(4.25);
  await seekStarted;
  assert.equal(audio.currentTime, 0);
  assert.equal(playback.currentSongTime(), 4.25);
  confirmSeek();
  assert.equal(await pending, true);
  assert.equal(playback.currentSongTime(), 4.25);
});

test('playback seekSong keeps a paused player paused', async () => {
  const {audio, playback} = await makePlayback();
  audio.paused = true;
  const ok = await playback.seekSong(4);
  assert.equal(ok, true);
  assert.equal(audio.currentTime, 4);
  assert.equal(audio.paused, true);
});

test('playback loop and transform delegate to audio', async () => {
  const {audio, playback} = await makePlayback();
  let loop = null, transform = null;
  audio.setLoop = (s, e) => { loop = [s, e]; return Promise.resolve(true); };
  audio.setTransform = (r, k) => { transform = [r, k]; return Promise.resolve(true); };
  await playback.setLoop(2, 4);
  await playback.setTransform(0.8, -2);
  assert.deepEqual(loop, [2, 4]);
  assert.deepEqual(transform, [0.8, -2]);
});

test('native seek keeps playing when two seeks overlap', async () => {
  const {audio, playback} = await makePlayback();
  const a = playback.seekSong(2);
  const b = playback.seekSong(5);
  assert.deepEqual(await Promise.all([a, b]), [false, true]);
  assert.equal(audio.currentTime, 5);
  assert.equal(audio.paused, false);
});

test('playback does not resume or repaint a stale seek after the source changes', async () => {
  let beginSeek, finishSeek;
  const started = new Promise(resolve => { beginSeek = resolve; });
  const result = new Promise(resolve => { finishSeek = resolve; });
  let paints = 0;
  const {audio, playback} = await makePlayback({ports: {paintTransport: () => { paints++; }}});
  audio.seek = target => {
    audio.currentTime = target;
    beginSeek();
    return result;
  };
  const pending = playback.seekSong(4);
  await started;
  audio.src = '/audio/B';
  finishSeek();
  assert.equal(await pending, false);
  assert.equal(audio.paused, true);
  assert.equal(paints, 0);
});

test('playback owns toggle, volume, and mute', async () => {
  const {audio, playback} = await makePlayback();
  audio.paused = true;
  await playback.toggle();
  assert.equal(audio.paused, false);
  playback.toggle();
  assert.equal(audio.paused, true);
  assert.equal(playback.setVolume(0.4), 0.4);
  assert.equal(playback.getVolume(), 0.4);
  assert.equal(playback.setMuted(true), true);
  assert.equal(playback.getMuted(), true);
  assert.equal(playback.toggleMuted(), false);
});

test('playback seek does not independently shift a native loop span', async () => {
  const {audio, playback} = await makePlayback({ports: {isLineLoopActive: () => true}});
  audio.loop = true;
  audio.loopStart = 2;
  audio.loopEnd = 4;
  let loop = null;
  audio.setLoop = (a, b, f) => { loop = [a, b, f]; return Promise.resolve(true); };
  const ok = await playback.seekSong(3);
  assert.equal(ok, true);
  assert.equal(loop, null);
  assert.equal(audio.currentTime, 3);
});

test('playback seek leaves sentence-loop decisions to the player owner', async () => {
  let closed = 0;
  const {audio, playback} = await makePlayback({ports: {
    isLineLoopActive: () => true,
    closeLineLoop: () => { closed++; },
  }});
  Object.assign(audio, {loop: true, loopStart: 2, loopEnd: 4});
  assert.equal(await playback.seekSong(10), true);
  assert.equal(closed, 0);
});

test('playback seek clamps target to duration', async () => {
  const {audio, playback} = await makePlayback();
  const ok = await playback.seekSong(999);
  assert.equal(ok, true);
  assert.equal(audio.currentTime, 10);
});

test('playback seek removes its seeked listener', async () => {
  const {audio, playback} = await makePlayback();
  const before = audio.count('seeked');
  await playback.seekSong(3);
  assert.equal(audio.count('seeked'), before);
});

test('playback seek timeout removes the listener and reports the error', async () => {
  const reports = [], messages = [];
  const {audio, playback} = await makePlayback({emitSeeked: false, immediateTimeout: true, ports: {
    reportClientError: (kind, msg) => reports.push([kind, msg]),
    showError: msg => messages.push(msg),
  }});
  const before = audio.count('seeked');
  const ok = await playback.seekSong(3);
  assert.equal(ok, false);
  assert.equal(audio.count('seeked'), before);
  assert.deepEqual(reports, [['playback_seek', '跳转超时']]);
  assert.deepEqual(messages, ['跳转超时']);
});

test('playback reports a failed play without swallowing its rejection', async () => {
  const reports = [], messages = [];
  const {audio, playback} = await makePlayback({ports: {
    reportClientError: (kind, msg) => reports.push([kind, msg]),
    showError: msg => messages.push(msg),
  }});
  const error = new Error('helper missing');
  audio.play = () => Promise.reject(error);
  await assert.rejects(playback.play(), e => e === error);
  assert.deepEqual(reports, [['playback_play', 'helper missing']]);
  assert.deepEqual(messages, ['播放失败：helper missing']);
});

test('playback throttles frame paints, draws waves conditionally, and stops on pause', async () => {
  let sequence = 0, draws = 0, paints = 0, canDraw = false;
  const frames = new Map();
  const {audio, emit} = await makePlayback({ports: {
    requestAnimationFrame(fn) { frames.set(++sequence, fn); return sequence; },
    cancelAnimationFrame(id) { assert.equal(frames.delete(id), true); },
    paintTransport: () => { paints++; },
    shouldDrawWaveFrame: () => canDraw,
    drawWaveFrame: () => { draws++; },
  }});
  const frame = time => {
    assert.equal(frames.size, 1);
    const [id, fn] = frames.entries().next().value;
    frames.delete(id);
    fn(time);
  };
  emit('play');
  emit('playing');
  frame(15);
  assert.equal(paints, 0);
  frame(16);
  assert.equal(paints, 1);
  assert.equal(draws, 0);
  canDraw = true;
  frame(31);
  assert.equal(paints, 1);
  frame(32);
  assert.equal(paints, 2);
  assert.equal(draws, 1);
  audio.pause();
  assert.equal(frames.size, 0);
});

test('playback lifecycle freezes on hide and wakes on visibility, focus and pageshow', async () => {
  const {mountPlaybackLifecycle} = await loadModule(vm.createContext({}), 'playback/controller.js');
  const calls = [];
  const audio = {
    paused: false,
    freeze() { calls.push('freeze'); },
    resync() { calls.push('resync'); },
  };
  const playback = {kick: () => calls.push('kick')};
  const documentTarget = new EventTarget();
  const windowTarget = new EventTarget();
  const mount = mountPlaybackLifecycle({audio, playback, documentTarget, windowTarget});
  documentTarget.hidden = true;
  documentTarget.dispatchEvent(new Event('visibilitychange'));
  documentTarget.hidden = false;
  documentTarget.dispatchEvent(new Event('visibilitychange'));
  windowTarget.dispatchEvent(new Event('focus'));
  windowTarget.dispatchEvent(new Event('pageshow'));
  audio.paused = true;
  windowTarget.dispatchEvent(new Event('focus'));
  assert.deepEqual(calls, ['freeze', 'resync', 'kick', 'resync', 'kick', 'resync', 'kick']);
  calls.length = 0;
  mount.destroy();
  documentTarget.dispatchEvent(new Event('visibilitychange'));
  windowTarget.dispatchEvent(new Event('focus'));
  windowTarget.dispatchEvent(new Event('pageshow'));
  assert.deepEqual(calls, []);
});
