const assert = require('node:assert/strict');
const test = require('node:test');
const vm = require('node:vm');
const {loadModule} = require('./helpers/frontend.cjs');

function makeNode(tag){
  const node = {
    tag, style:{}, children:[], className:'', textContent:'', removed:false, focused:false,
    appendChild(child){ this.children.push(child); child.parent = this; return child; },
    setAttribute(){}, remove(){
      this.removed = true;
      if(this.parent) this.parent.children = this.parent.children.filter(child => child !== this);
    },
    addEventListener(){},
    querySelector(selector){
      const walk = item => {
        for(const child of item.children || []){
          if(selector === 'button' && child.tag === 'button') return child;
          const found = walk(child);
          if(found) return found;
        }
        return null;
      };
      return walk(this);
    },
    focus(){ this.focused = true; },
  };
  return node;
}

function fixture(){
  const body = makeNode('body');
  const document = {
    body, createElement: makeNode,
    addEventListener(){}, removeEventListener(){},
  };
  return {body, document};
}

async function mount(apiResult){
  const {body, document} = fixture();
  const context = vm.createContext({document, window: {}, console});
  const mod = await loadModule(context, 'update.js');
  const opened = [];
  const ui = mod.mountUpdate({
    api: async () => apiResult,
    done: message => opened.push(message),
    openUrl: async url => { opened.push(url); return {ok:true}; },
    version: '1.6.12',
  });
  return {ui, body, opened};
}

const findButton = (node, label) => {
  for(const child of node.children || []){
    if(child.tag === 'button' && child.textContent === label) return child;
    const found = findButton(child, label);
    if(found) return found;
  }
  return null;
};

test('about dialog uses the in-app modal and displays the version', async () => {
  const {ui, body} = await mount({ok:true});
  assert.equal(ui.about(), true);
  const dialog = body.children[0].children[0];
  assert.equal(dialog.className, 'dialog update-dialog');
  assert.match(dialog.children[0].textContent, /关于 桃歌/);
  assert.equal(dialog.children[1].textContent, '桃歌 v1.6.12');
  assert.equal(dialog.children[2].children[0].textContent, '好');
});

test('update dialog shows current version when no update exists', async () => {
  const {ui, body} = await mount({ok:true, current:'1.6.10', latest:'1.6.10', has_update:false});
  await ui.check();
  assert.match(body.children[0].children[0].children[0].textContent, /检查更新/);
  assert.match(body.children[0].children[0].children[1].textContent, /已是最新版本/);
});

test('update dialog shows notes and opens the download page', async () => {
  const {ui, body, opened} = await mount({
    ok:true, current:'1.6.10', latest:'1.6.11', has_update:true,
    url:'https://github.com/KronosOceanus/momo_uta/releases/tag/v1.6.11',
    notes:'修复内容\n第二行', published_at:'2026-12-07T00:00:00Z',
  });
  await ui.check();
  const dialog = body.children[0].children[0];
  assert.match(dialog.children[0].textContent, /发现新版本 v1.6.11/);
  assert.match(dialog.children[2].textContent, /第二行/);
  await findButton(dialog, '打开下载页').onclick({stopPropagation(){}});
  assert.deepEqual(opened, ['https://github.com/KronosOceanus/momo_uta/releases/tag/v1.6.11']);
});

test('update dialog exposes retry after a network error', async () => {
  const {ui, body} = await mount({ok:false, current:'1.6.10', error:'网络连接失败'});
  await ui.check();
  const dialog = body.children[0].children[0];
  assert.match(dialog.children[1].textContent, /网络连接失败/);
  assert.ok(findButton(dialog, '重试'));
});
