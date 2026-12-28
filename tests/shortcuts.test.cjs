const assert = require('node:assert/strict');
const test = require('node:test');
const vm = require('node:vm');
const {loadModule} = require('./helpers/frontend.cjs');

async function fixture(){
  const listeners={};
  const elements=new Map();
  const clicks={};
  const document={
    body:{appendChild(el){elements.set(el.id,el);}},
    addEventListener(name,fn){listeners[name]=fn;},
    removeEventListener(){},
    getElementById:id=>{
      if(id==='shortcuthelp') return elements.get(id)||null;
      if(!elements.has(id)) elements.set(id,{id,click(){clicks[id]=(clicks[id]||0)+1;}});
      return elements.get(id);
    },
    querySelector:()=>null,
    querySelectorAll:()=>[],
    createElement:()=>({addEventListener(){},remove(){},innerHTML:'',hidden:false}),
  };
  const context=vm.createContext({document,Event:class {constructor(type,opts){this.type=type;this.opts=opts;}}});
  const {mountShortcuts}=await loadModule(context,'shortcuts.js');
  let uid='u1', mode='normal', toggles=0, played=0, muted=0;
  const seeks=[];
  mountShortcuts({playingUid:()=>uid,speedValues:[1.25,1,.75],seekBy:delta=>seeks.push(delta),
viewMode:()=>mode,editorLocked:()=>false,saveDraft(){},persistLyrics(){},
    selectAll(){},redo(){},undo(){},stepSong(){},togglePlayPause(){played++;},toggleMuted(){muted++;},
    toggleAccompaniment(){toggles++;},paintTransport(){},key:()=>0,applyKey(){},addRow(){},deleteRows(){}});
  return {keydown:(event={})=>listeners.keydown({key:'k',target:{},preventDefault(){this.prevented=true;},...event}),
    get toggles(){return toggles;}, get played(){return played;}, get muted(){return muted;}, seeks, clicks,
    help:()=>elements.get('shortcuthelp'), set uid(value){uid=value;}, set mode(value){mode=value;}};
}

test('plain K toggles accompaniment once and ignores modifiers, repeat, typing, buttons, and no song',async()=>{
  const f=await fixture();
  f.keydown();
  f.keydown({repeat:true});
  f.keydown({ctrlKey:true});
  f.keydown({altKey:true});
  f.keydown({shiftKey:true});
  f.keydown({target:{tagName:'INPUT'}});
  f.keydown({target:{tagName:'BUTTON'}});
  f.uid=null; f.keydown();
  assert.equal(f.toggles,1);
});

test('bare B returns to the playing song once and ignores repeat, modifiers, typing, and buttons',async()=>{
  const f=await fixture();
  f.keydown({key:'b'});
  f.keydown({key:'b',repeat:true});
  f.keydown({key:'B',shiftKey:true});
  f.keydown({key:'b',ctrlKey:true});
  f.keydown({key:'b',target:{tagName:'INPUT'}});
  f.keydown({key:'b',target:{tagName:'BUTTON'}});
  assert.equal(f.clicks.backplaying,1);
});

test('space and mute shortcuts ignore repeat and modifier keydowns',async()=>{
  const f=await fixture();
  f.keydown({key:' '});
  f.keydown({key:' ',repeat:true});
  f.keydown({key:' ',shiftKey:true});
  f.keydown({key:'m'});
  f.keydown({key:'m',repeat:true});
  f.keydown({key:'M',shiftKey:true});
  assert.equal(f.played,1);
  assert.equal(f.muted,1);
});

test('L loop modes and LRC T translation are one-shot bare-key shortcuts',async()=>{
  const f=await fixture();
  f.keydown({key:'l'});
  f.keydown({key:'l',repeat:true});
  f.keydown({key:'L',shiftKey:true});
  f.keydown({key:'L',shiftKey:true,repeat:true});
  f.mode='lrc';
  f.keydown({key:'t'});
  f.keydown({key:'t',repeat:true});
  f.keydown({key:'t',ctrlKey:true});
  f.keydown({key:'T',shiftKey:true});
  assert.equal(f.clicks.loop,1);
  assert.equal(f.clicks.songloop,1);
  assert.equal(f.clicks.lrctrans,1);
});

test('shortcut help documents app-only K accompaniment behavior',async()=>{
  const f=await fixture();
  f.keydown({key:'?'});
  assert.ok(f.help().innerHTML.includes('<kbd>K</kbd>'));
  assert.match(f.help().innerHTML,/伴奏开关/);
});

test('Shift plus arrows route ten-second relative deltas through seekBy',async()=>{
  const f=await fixture();
  f.keydown({key:'ArrowLeft',shiftKey:true});
  f.keydown({key:'ArrowRight',shiftKey:true});
  assert.deepEqual(f.seeks,[-10,10]);
});
