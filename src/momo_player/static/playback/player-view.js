import {fmtTime, keyLabel, speedLabel} from './player-values.js';

const PLAY_MODE_LABEL = {list: '列表循环', one: '单曲循环', shuffle: '随机播放'};
function playModeIcon(mode){
  const a='fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"';
  if(mode === 'shuffle'){
    return `<svg class="pm-icon" viewBox="0 0 24 24" aria-hidden="true"><g ${a}><path d="M2 18h1.4c1.3 0 2.5-.6 3.3-1.7l6.1-8.6c.8-1.1 2-1.7 3.3-1.7H22"/><path d="m18 2 4 4-4 4"/><path d="M2 6h1.9c1.5 0 2.9.9 3.6 2.2"/><path d="M22 18h-5.9c-1.3 0-2.6-.7-3.3-1.8l-.5-.8"/><path d="m18 14 4 4-4 4"/></g></svg>`;
  }
  if(mode === 'one'){
    return `<svg class="pm-icon" viewBox="0 0 24 24" aria-hidden="true"><g ${a}><path d="m17 2 4 4-4 4"/><path d="M3 11v-1a4 4 0 0 1 4-4h14"/><path d="m7 22-4-4 4-4"/><path d="M21 13v1a4 4 0 0 1-4 4H3"/><path d="M11 10h1v4"/></g></svg>`;
  }
  return `<svg class="pm-icon" viewBox="0 0 24 24" aria-hidden="true"><g ${a}><path d="m17 2 4 4-4 4"/><path d="M3 11v-1a4 4 0 0 1 4-4h14"/><path d="m7 22-4-4 4-4"/><path d="M21 13v1a4 4 0 0 1-4 4H3"/></g></svg>`;
}

// A DOM adapter: the player supplies state snapshots and command callbacks.
export function createPlayerView({document, viewport, editorHasSelection, paintReaderLine}){
  const get = id => document.getElementById(id);
  const text = (id, content) => { const el=get(id); if(el) el.textContent=content; };

  function bindPlayMode(cycle){
    const button=get('songloop');
    if(button) button.onclick=()=>cycle();
  }
  function bindAccompaniment(toggle){
    const button=get('accompaniment');
    if(button) button.onclick=()=>toggle();
  }
  function syncAccompaniment({hasSong, intent=false, active=false, available, cache}){
    const button=get('accompaniment'); if(!button) return;
    const unavailable=!available && !active;
    button.textContent=!hasSong?'伴奏：关':(unavailable?'伴奏：不可用':`伴奏：${intent?'开':'关'}`);
    button.disabled=!hasSong || unavailable;
    button.classList.toggle('on',!!intent && !unavailable);
    button.title=cache==='pure'?'纯音乐没有可分离伴奏':'只播放伴奏';
    button.setAttribute?.('aria-pressed',String(!!intent && !unavailable));
  }
  function syncPlayMode(mode){
    const button=get('songloop');
    if(!button) return;
    const label=PLAY_MODE_LABEL[mode] || PLAY_MODE_LABEL.list;
    button.innerHTML=`<span class="pm-label">${label}</span>${playModeIcon(mode)}`;
    button.classList.add('on');
  }
  function syncPlayControls(active){
    ['prev','next','loop','play2','back10','fwd10'].forEach(id=>{
      const el=get(id); if(el) el.disabled=!active;
    });
    get('seek')?.classList.toggle('off', !active);
  }
  function syncLoopBtn(loop){
    const button=get('loop'); if(!button) return;
    button.textContent='单句循环：'+(loop ? '开' : '关');
    button.classList.toggle('on', loop);
  }
  function syncBackPlaying(show){
    const button=get('backplaying'); if(button) button.hidden=!show;
  }
  function paintTitle(title, artist){ text('ttl', '▶ '+title+(artist ? ' · '+artist : '')); }
  function syncPlayBtn(paused){ text('play2ico', paused ? '▶' : '⏸'); }

  function highlight(i, {editing, paused, metadata}){
    if(editing){
      document.querySelectorAll('.lerow').forEach(el=>el.classList.toggle('cur', +el.dataset.i===i));
      // 播放中不自动滚动表格，避免换行时画面卡顿。
      if(i>=0 && !editorHasSelection() && paused)
        document.querySelector(`.lerow[data-i="${i}"]`)?.scrollIntoView({block:'nearest'});
      return;
    }
    const elements=document.querySelectorAll('.ln');
    elements.forEach((el,k)=>el.classList.toggle('on', k===i && !metadata));
    if(!metadata) elements[i]?.scrollIntoView({block:'center'});
    paintReaderLine(i);
  }

  function paintTransport({songTime, duration}, paused, muted){
    text('tcur', fmtTime(songTime));
    text('tdur', fmtTime(duration));
    const pct=duration ? Math.min(100, songTime/duration*100) : 0;
    const fill=get('fill'), thumb=get('thumb');
    if(fill) fill.style.width=pct+'%';
    if(thumb) thumb.style.left=pct+'%';
    syncPlayBtn(paused);
    text('mute', muted ? '🔇' : '🔊');
  }
  function paintTicks(items, duration){
    const box=get('ticks'); if(!box) return;
    box.innerHTML='';
    if(!duration) return;
    const frag=document.createDocumentFragment();
    for(const {t} of items){
      const tick=document.createElement('i');
      tick.style.left=Math.max(0, Math.min(100, t/duration*100))+'%';
      frag.appendChild(tick);
    }
    box.appendChild(frag);
  }
  function seekRatioAt(x){
    const rect=get('seek')?.getBoundingClientRect();
    if(!rect?.width) return null;
    return Math.max(0, Math.min(1, (x-rect.left)/rect.width));
  }

  function readRateInput(){ return get('rate')?.value; }
  function resetRateInput(){ const input=get('rate'); if(input) input.value='1'; }
  function setRateDisabled(disabled){ const input=get('rate'); if(input) input.disabled=disabled; }
  function paintSpeed(speed, disabled){
    const input=get('rate'); if(input) input.value=speed.toFixed(2);
    text('rv', speedLabel(speed));
    paintSpeedPicker(speed, disabled);
  }
  function paintSpeedPicker(speed, disabled){
    const button=get('speedpick'); if(!button) return;
    button.textContent=speedLabel(speed);
    button.disabled=disabled;
  }
  function paintKey(key, disabled){
    const button=get('keypick'); if(!button) return;
    button.textContent=keyLabel(key);
    button.disabled=disabled;
  }

  let valueMenu=null;
  function closeValueMenu(){
    if(valueMenu){ valueMenu.remove(); valueMenu=null; }
  }
  function openValueMenu(anchor, values, current, pick, label){
    closeValueMenu();
    if(!anchor || anchor.disabled) return;
    const menu=document.createElement('div');
    menu.className='valmenu';
    let selected=null;
    values.forEach(v=>{
      const button=document.createElement('button');
      button.type='button';
      button.textContent=label(v);
      if(String(v)===String(current)){ button.classList.add('on'); selected=button; }
      button.onclick=ev=>{
        ev.stopPropagation();
        closeValueMenu();
        pick(v);
      };
      menu.appendChild(button);
    });
    document.body.appendChild(menu);
    valueMenu=menu;
    const rect=anchor.getBoundingClientRect();
    const {width, height}=viewport();
    const maxWidth=Math.max(1,width-16);
    menu.style.width='max-content';
    menu.style.minWidth=Math.min(rect.width,maxWidth)+'px';
    menu.style.maxWidth=maxWidth+'px';
    const measuredWidth=menu.getBoundingClientRect?.().width || menu.offsetWidth || rect.width;
    const w=Math.min(Math.max(rect.width,measuredWidth),maxWidth);
    menu.style.width=Math.round(w)+'px';
    let h=menu.getBoundingClientRect?.().height || menu.offsetHeight || 220;
    const above=Math.max(0,rect.top-14);
    const below=Math.max(0,height-rect.bottom-14);
    if(h>above && h>below){
      menu.style.maxHeight=Math.max(40,Math.max(above,below)-6)+'px';
      h=menu.getBoundingClientRect?.().height || menu.clientHeight || h;
    }
    let top;
    if(h<=above) top=rect.top-h-6;
    else if(h<=below) top=rect.bottom+6;
    else if(above>=below) top=Math.max(8,rect.top-h-6);
    else top=Math.min(height-h-8,rect.bottom+6);
    const left=Math.max(8,Math.min(rect.left,width-w-8));
    menu.style.left=left+'px';
    menu.style.top=Math.max(8,top)+'px';
    // 当前项垂直居中；列表顶部/底部自然贴边。
    if(selected){
      const offset=selected.offsetTop - (menu.clientHeight - selected.offsetHeight)/2;
      menu.scrollTop=Math.max(0, Math.min(menu.scrollHeight-menu.clientHeight, offset));
    }
  }
  function openKeyPicker(values, current, pick){ openValueMenu(get('keypick'), values, current, pick, keyLabel); }
  function openSpeedPicker(values, current, pick){ openValueMenu(get('speedpick'), values, current, pick, speedLabel); }

  return {
    bindPlayMode, syncPlayMode, syncPlayControls, syncLoopBtn, syncBackPlaying, paintTitle, syncPlayBtn,
    bindAccompaniment, syncAccompaniment,
    highlight, paintTransport, paintTicks, seekRatioAt, readRateInput, resetRateInput, setRateDisabled,
    paintSpeed, paintSpeedPicker, paintKey, openKeyPicker, openSpeedPicker, closeValueMenu,
  };
}
