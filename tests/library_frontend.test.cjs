const assert = require('node:assert/strict');
const test = require('node:test');
const vm = require('node:vm');
const {loadModule} = require('./helpers/frontend.cjs');

function events() {
  const listeners = new Map();
  return {
    addEventListener(type, listener) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(listener);
    },
    listenerCount(type) { return listeners.get(type)?.length || 0; },
    emit(type, target, options) {
      for (const listener of listeners.get(type) || []) {
        listener({target, clientX: 0, clientY: 0, preventDefault() {}, ...options});
      }
    },
  };
}

function fakeLibraryDom() {
  const menus = new Map();
  const playlists = new Map();
  const search = {...events(), value: ''};
  const list = {...events()};
  const document = {
    ...events(),
    activeElement: null,
    body: {appendChild(menu) { menus.set(menu.id, menu); }},
    getElementById(id) { return elements.get(id) || menus.get(id) || null; },
    createElement: element,
    querySelector() { return null; },
    querySelectorAll(selector) {
      if (selector === '.pl') return [...playlists.values()];
      if (selector === '.it') return [...playlists.values()].flatMap(playlist => playlist.querySelectorAll('.it'));
      return [];
    },
  };
  const elements = new Map([['q', search], ['list', list], ['newlist', {}]]);

  function element() {
    const attributes = new Map();
    return {
      ...events(), style: {}, dataset: {}, children: [], classList: {toggle() {}},
      appendChild(child) { this.children.push(child); child.parent = this; },
      remove() { menus.delete(this.id); },
      setAttribute(name, value) { attributes.set(name, value); },
      getAttribute(name) { return attributes.get(name); },
      hasAttribute(name) { return attributes.has(name); },
      querySelector(selector) {
        if (selector === 'button:not(:disabled)') return this.children.find(child => !child.disabled);
        return this.children.find(child => `.${child.className}` === selector);
      },
      querySelectorAll(selector) { return this.children.filter(child => `.${child.className}` === selector); },
      closest(selector) {
        if (selector.split(', ').some(part => part === `.${this.className}` || part === `#${this.id}`)) return this;
        return this.parent?.closest(selector) || null;
      },
      getBoundingClientRect() { return {width: 0, height: 0, top: 0, left: 0, right: 0}; },
      focus() {
        document.activeElement = this;
        document.emit('focusin', this);
      },
      scrollIntoView() {},
    };
  }

  // Expose rendered playlist headers and song rows to the focus code.
  let html = '';
  Object.defineProperty(list, 'innerHTML', {
    get: () => html,
    set(value) {
      html = value;
      playlists.clear();
      for (const section of html.split('<div class="pl" data-id="').slice(1)) {
        const id = section.slice(0, section.indexOf('"'));
        const playlist = Object.assign(element(), {className: 'pl', dataset: {id}});
        playlist.appendChild(Object.assign(element(), {className: 'plh', dataset: {id}}));
        const rowStarts = [...section.matchAll(/<div class="it(?: picked)?"[^>]*>/g)].map(match => match.index);
        for (const [index, start] of rowStarts.entries()) {
          const rowHtml = section.slice(start, rowStarts[index + 1] ?? section.length);
          const u = rowHtml.match(/data-u="([^"]*)"/)?.[1];
          const hl = rowHtml.match(/data-hl="([^"]*)"/)?.[1];
          const row = Object.assign(element(), {className: 'it', dataset: {u, hl}, badge: rowHtml.includes('class="noly"')});
          row.querySelector = selector => selector === '.noly' && row.badge
            ? {remove: () => { row.badge = false; }} : null;
          playlist.appendChild(row);
        }
        playlists.set(id, playlist);
      }
    },
  });
  const row = (id, uid) => playlists.get(id).querySelectorAll('.it').find(el => el.dataset.u === uid);
  const header = id => playlists.get(id).querySelector('.plh');
  return {document, list, search, row, header};
}

function song(uid, title = uid) { return {uid, title, orig: title}; }
function playlists(sourceItems, targetItems = []) {
  return [{id: 'a', name: 'A', items: sourceItems}, {id: 'b', name: 'B', items: targetItems}];
}

async function setup(lists, {viewed = null, playing = null, query = '', separateImportPickers = false} = {}) {
  const dom = fakeLibraryDom();
  const context = vm.createContext({
    document: dom.document, window: {...events(), innerWidth: 1024, innerHeight: 768},
    setTimeout: fn => { fn(); return 1; }, clearTimeout() {},
  });
  const [{createLibrary}, {createLibraryView}, {createUi}] = await Promise.all([
    loadModule(context, 'library.js'), loadModule(context, 'library-view.js'), loadModule(context, 'ui.js'),
  ]);
  const state = {};
  const calls = [];
  const messages = [];
  let respond;
  const library = createLibrary({
    async api(path, body) {
      if (!body) {
        assert.equal(path, '/api/pl');
        return {lists, open: ['a']};
      }
      calls.push({path, body: JSON.parse(JSON.stringify(body))});
      return new Promise(resolve => { respond = resolve; });
    },
  }, state);
  const view = createLibraryView({
    ...library,
    esc: createUi({}).esc,
    done: message => messages.push(message),
    viewedUid: () => viewed,
    playingUid: () => playing,
    separateImportPickers: () => separateImportPickers,
    pickImportPaths: async () => [],
  });
  const clicksBeforeMount = dom.list.listenerCount('click');
  view.mount();
  view.mount();
  dom.search.value = query;
  await library.refresh();
  return {
    ...dom, state, calls, messages, clicksBeforeMount,
    move: uids => view.moveSongs('a', uids, lists[1]),
    syncLyricMark: (uid, has) => view.syncLyricMark(uid, has),
    redraw: () => dom.search.emit('input', dom.search),
    respond: result => respond(result),
  };
}

function selectSongs(p, ...uids) {
  for (const uid of uids) p.list.emit('click', p.row('a', uid), {ctrlKey: true});
}

test('the library owner loads without a DOM and keeps its playlist data read-only', async () => {
  const {createLibrary} = await loadModule(vm.createContext({}), 'library.js');
  const lists = playlists([song('u1'), song('u2')]);
  const library = createLibrary({api: async () => ({lists, open: ['a']})});
  await library.init();
  assert.equal(library.isOpen('a'), true);
  assert.equal(library.findSong('u2').title, 'u2');
  const groups = library.playlists();
  assert.ok([groups, groups[0], groups[0].items, groups[0].items[0]].every(Object.isFrozen));
});

test('lyric availability survives playlist redraws in every playlist copy', async () => {
  const shared = {...song('u1'), has_lyric: false};
  const p = await setup(playlists([shared], [{...shared}]));
  assert.equal(p.row('a', 'u1').badge, true);
  assert.equal(p.row('b', 'u1').badge, true);

  p.syncLyricMark('u1', true);
  assert.equal(p.row('a', 'u1').badge, false);
  assert.equal(p.row('b', 'u1').badge, false);
  p.redraw();
  assert.equal(p.row('a', 'u1').badge, false);
  assert.equal(p.row('b', 'u1').badge, false);
});

test('the library view only registers listeners when mounted, at most once', async () => {
  const p = await setup(playlists([song('u1')]));
  assert.equal(p.clicksBeforeMount, 0);
  assert.equal(p.list.listenerCount('click'), 1);
  assert.equal(p.search.listenerCount('input'), 1);
});

test('Windows playlist menu separates file and folder imports', async () => {
  const p = await setup(playlists([song('u1')]), {separateImportPickers: true});
  p.list.emit('contextmenu', p.header('a'));
  const menu = p.document.getElementById('ctxmenu');
  assert.deepEqual(menu.children.slice(0, 4).map(child => child.textContent), [
    '导入文件…', '导入文件夹…', '导入文件+LRC…', '导入文件夹+LRC…',
  ]);
});

test('the move submenu offers other playlists', async () => {
  const p = await setup(playlists([song('u1')]));
  p.list.emit('contextmenu', p.row('a', 'u1'));
  const menu = p.document.getElementById('songctx');
  const move = menu.children.find(child => child.getAttribute('aria-controls') === 'songctx-sub');
  move.onclick({stopPropagation() {}});
  const submenu = p.document.getElementById('songctx-sub');
  assert.deepEqual(submenu.children.map(child => child.textContent), ['B (0)']);
});

test('moveSongs sends entries_move, uses moved count and clears selection', async () => {
  const p = await setup(playlists([song('u1'), song('u2')]));
  selectSongs(p, 'u1', 'u2');
  const pending = p.move(['u1', 'u2']);
  assert.deepEqual(p.calls, [{path: '/api/pl', body: {action: 'entries_move', from: 'a', to: 'b', uids: ['u1', 'u2']}}]);
  p.respond({ok: true, moved: 1, lists: playlists([song('u2')], [song('u1')])});
  await pending;
  assert.equal(p.state.selected.size, 0);
  assert.equal(p.state.selectedList, null);
  assert.equal(p.state.anchor, null);
  assert.equal(p.messages.at(-1), '已移动 1 首到「B」');
});

test('moveSongs keeps selection when the API reports failure', async () => {
  const p = await setup(playlists([song('u1')]));
  selectSongs(p, 'u1');
  const pending = p.move(['u1']);
  p.respond({ok: false, error: '服务器拒绝移动'});
  await pending;
  assert.deepEqual([...p.state.selected], ['u1']);
  assert.equal(p.messages.at(-1), '服务器拒绝移动');
});

test('moveSongs keeps selection when the backend moved nothing', async () => {
  const lists = playlists([song('u1')]);
  const p = await setup(lists);
  selectSongs(p, 'u1');
  const pending = p.move(['u1']);
  p.respond({ok: true, moved: 0, lists});
  await pending;
  assert.deepEqual([...p.state.selected], ['u1']);
  assert.equal(p.messages.at(-1), '没有可移动的歌曲');
});

test('viewed song gets a viewing marker and playing marker stays exclusive', async () => {
  const p = await setup(playlists([song('u1'), song('u2')]), {viewed: 'u1', playing: 'u2'});
  const html = p.list.innerHTML;
  assert.match(html, /data-u="u1"[^>]*data-playing=""[^>]*data-viewing="1"/);
  assert.match(html, /data-u="u2"[^>]*data-playing="1"[^>]*data-viewing=""/);
});

test('moving selected rows focuses the following row, then the previous row', async () => {
  const songs = ['u1', 'u2', 'u3', 'u4'].map(uid => song(uid));
  const p = await setup(playlists(songs));
  const middle = p.move(['u2', 'u3']);
  p.respond({ok: true, moved: 2, lists: playlists([songs[0], songs[3]], [songs[1], songs[2]])});
  await middle;
  assert.equal(p.document.activeElement, p.row('a', 'u4'));

  const last = p.move(['u4']);
  p.respond({ok: true, moved: 1, lists: playlists([songs[0]], songs.slice(1))});
  await last;
  assert.equal(p.document.activeElement, p.row('a', 'u1'));
});

test('move focus only considers rows that match the current filter', async () => {
  const first = song('u1', 'Match one');
  const hidden = song('u2', 'Other');
  const next = song('u3', 'Match three');
  const p = await setup(playlists([first, hidden, next]), {query: 'match'});
  const pending = p.move(['u1']);
  p.respond({ok: true, moved: 1, lists: playlists([hidden, next], [first])});
  await pending;
  assert.equal(p.document.activeElement, p.row('a', 'u3'));
});

test('move focus uses the re-rendered next row', async () => {
  const first = song('u1');
  const next = song('u2');
  const p = await setup(playlists([first, next]));
  const oldRow = p.row('a', 'u2');
  const pending = p.move(['u1']);
  p.respond({ok: true, moved: 1, lists: playlists([next], [first])});
  await pending;
  assert.notEqual(p.document.activeElement, oldRow);
  assert.equal(p.document.activeElement, p.row('a', 'u2'));
});

test('move focus falls back to the source playlist header', async () => {
  const first = song('u1');
  const p = await setup(playlists([first]));
  const pending = p.move(['u1']);
  p.respond({ok: true, moved: 1, lists: playlists([], [first])});
  await pending;
  assert.equal(p.document.activeElement, p.header('a'));
  assert.equal(p.header('a').getAttribute('tabindex'), '-1');
});

test('late move response does not steal focus after a user focus change', async () => {
  const first = song('u1');
  const next = song('u2');
  const p = await setup(playlists([first, next]));
  const pending = p.move(['u1']);
  p.document.activeElement = p.search;
  p.document.emit('focusin', p.search);
  p.respond({ok: true, moved: 1, lists: playlists([next], [first])});
  await pending;
  assert.equal(p.document.activeElement, p.search);
  assert.equal(p.row('a', 'u1'), undefined);
});

test('playlist rendering escapes remote and user text', async () => {
  const p = await setup([{id: '<img>', name: '<b>list</b>', items: [
    {idx: 0, uid: '<u>', orig: '<img src=x>', title: '<b>title</b>', artist: '&', has_lyric: false},
  ]}]);
  const html = p.list.innerHTML;
  assert.equal(html.includes('<img'), false);
  assert.match(html, /data-id="&lt;img&gt;"/);
  assert.match(html, /data-u="&lt;u&gt;"/);
  assert.match(html, /&lt;b&gt;list&lt;\/b&gt;/);
  assert.match(html, /&lt;img src=x&gt;/);
  assert.match(html, /&lt;b&gt;title&lt;\/b&gt;/);
  assert.match(html, /&amp;/);
});
