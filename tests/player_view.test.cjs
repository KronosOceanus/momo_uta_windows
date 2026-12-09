const assert = require('node:assert/strict');
const vm = require('node:vm');
const test = require('node:test');
const {loadModule} = require('./helpers/frontend.cjs');

async function makePlayer(withView = false) {
  const context = vm.createContext({}); // The owner has no browser globals, even in the composed fixture.
  const {createPlayer} = await loadModule(context, 'playback/player.js');
  const song = {uid:'a', title:'Song A', artist:'Artist'};
  let viewed = song;
  let mode = 'normal';
  let line = -1;
  const rows = [{t:-1, text:'first'}, {t:2, text:'作詞：credit'}, {t:5, text:'verse'}, {t:40, text:'last'}];
  const transforms = [], seeks = [], modeSaves = [], loopCommands = [], messages = [];
  const audio = {isNative:true, paused:true, volume:0, preload:async () => {}};
  const controller = {
    duration: () => 20, snapshot: () => ({songTime:5, duration:20}), currentSongTime: () => 5,
    setTransform: async (...args) => { transforms.push(args); },
    seekSong: async time => { seeks.push(time); return true; },
    setLoop: async (...args) => { loopCommands.push([audio.src, ...args]); },
    clearLoop: async () => { loopCommands.push([audio.src]); },
  };
  const dom = withView ? await makeView(context) : {};
  const player = createPlayer({
    audio, controller, session:{begin() {}}, viewedSong:() => viewed,
    viewMode:() => mode, readerLines:() => rows, editorRows:() => rows,
    lyricOffset:() => 0, setCurrentLine:i => { line=i; }, view:dom.view,
    songOrder:() => ['a','b'], findSong:() => song, markLibraryPlaying() {},
    api:async (path, body) => { modeSaves.push([path, body.mode]); return {ok:true}; },
    flash: message => messages.push(message), done: message => messages.push(message),
  });
  player.initPlaybackState();
  return {
    ...dom, player, audio, controller, transforms, seeks, modeSaves, loopCommands, messages, current:() => line,
    browseOther() { viewed={uid:'b'}; }, enterEditor() { mode='lrc'; },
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
  const ids = ['songloop','loop','prev','next','play2','back10','fwd10','seek','backplaying','ttl',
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
  await player.applySpeed(0.8);
  await player.applyKey(-2);
  assert.deepEqual(transforms, [[0.8, 0], [0.8, -2]]);
  assert.equal(player.rate(), 0.8);
  assert.equal(player.key(), -2);
  player.highlight(2);
  assert.equal(current(), 2);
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
    assert.deepEqual(loopCommands, [['/audio/a', 5, 40, 5], ['/audio/a'], ['/audio/b', 5, 40, 5]]);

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
  assert.equal(speedMenu.style.width, '80px');
  assert.equal(speedMenu.style.minWidth, '80px');
  assert.equal(speedMenu.style.maxWidth, '284px');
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
