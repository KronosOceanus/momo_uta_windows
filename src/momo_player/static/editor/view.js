import {desktopApi, desktopPathBasename} from "../platform/desktop.js";
import * as rows from "./rows.js";

/* V2 草稿表格及交互。每个页面装配一次。
 * currentSong() 在同一查看文档内返回同一个对象，异步操作用它识别过期响应。
 */
export function createEditorView({
  draft = {}, currentSong, viewMode, currentReaderLine, viewOffset, viewMatching, session,
  undoSteps, autosaveMs, api, done, flash, busy, clearToast, uiConfirm,
  clearMenus, cancelRematch, rematchLocked, isLoadTransitioning = () => false,
  refreshPlayingTimeline = () => {},
  applyOffset = null,
  setMode, setOffset, lineT, idxAt, highlight, currentSongTime, isSelfPlaying, seekIdx, playLine,
  waveform, paintTicks, measureCanvas, syncWaveLabels, syncFollow, syncWaveSource = () => {}, drawWave, startVocals,
  load, doEdit, saveLrc, flushLrc, resolveLrcConflict,
}) {
const {lrcFmt, lrcParse, retokenizeRow, newLid, newRowId, rowKind, splitRow, mergeRows, editorRowIndex} = rows;
const enqueueMicrotask = typeof queueMicrotask === 'function'
  ? queueMicrotask : fn => Promise.resolve().then(fn);
const timeFitsRow = (i, time) => rows.timeFitsRow(draft.rows, i, time);
const timeFitsInsert = (i, inserted) => rows.timeFitsInsert(draft.rows, i, inserted);
const lrcText = () => rows.lrcText(draft.rows);
const lrcPayload = () => rows.lrcPayload(draft.rows);
const mergeSavedIds = ids => rows.mergeSavedIds(draft.rows, ids);
function rowHtml(r,i){
  return `<div class="lerow${i===draft.selected?' sel':''}${draft.selection.has(i)?' picked':''}" data-i="${i}">
    <span class="no">${String(i+1).padStart(2,'0')}</span>
    <input class="ts${r.t===null?' none':''}" data-i="${i}" value="${r.t===null?'':lrcFmt(r.t)}" placeholder="mm:ss.xx">
    <span class="bind" data-i="${i}" title="把标记时间写进这一行">↤</span>
    <input class="tx" data-i="${i}" value="${(r.text||'').replace(/&/g,'&amp;').replace(/"/g,'&quot;')}">
    ${draft.translation?`<input class="tx trans" data-i="${i}" value="${(r.trans||'').replace(/&/g,'&amp;').replace(/"/g,'&quot;')}">`:''}
    <span class="del" data-i="${i}" title="删除这一行">✕</span>
  </div>`;
}

// 播放器 · LRC 编辑表格

// ── LRC 编辑表格 ────────────────────────────────
function initEditorState(){
  draft.ownerUid = null;
  draft.generation = 0;
  draft.baseVersion = null;
  draft.rows = []; draft.selected = -1; draft.selection = new Set(); draft.dirty = false; draft.undo = []; draft.redo = [];
  draft.textEditRow = null;
  draft.translation = true;
  draft.locked = false; draft.replacing = false; draft.flushing = false; draft.conflict = false;
  draft.saveTimer = null; draft.pendingSave = null; draft.revision = 0;
}
function setDirty(v){ draft.dirty = !!v; }
function setConflict(v){ draft.conflict = !!v; }
function beginReplace(){ draft.replacing = true; draft.flushing = true; }
function endReplace(){ draft.flushing = false; draft.replacing = false; }
// Playback can read the timeline every frame. Rebuild its read-only rows only on edits.
let timelineSource, timelineRevision, timelineRows;
function rowsForTimeline(){
  if(timelineSource!==draft.rows || timelineRevision!==draft.revision){
    timelineSource=draft.rows;
    timelineRevision=draft.revision;
    timelineRows=Object.freeze(draft.rows.map(({t, text, kind, meta}) => Object.freeze({t, text, kind, meta})));
  }
  return timelineRows;
}
const selectedRow = () => rowsForTimeline()[draft.selected];
const selectedLid = () => draft.rows[draft.selected]?.lid;
const hasSelection = () => !!draft.selection.size;
const isLocked = () => draft.locked;
const isDirty = () => draft.dirty;
const hasConflict = () => draft.conflict;
const isReplacing = () => draft.replacing;
const saveDraft = {
  isDirty, hasConflict, isReplacing, setDirty, setConflict, lrcPayload, mergeSavedIds,
  isFlushing: () => draft.flushing,
  pendingSave: () => draft.pendingSave,
  beginSave: promise => { draft.pendingSave = promise; },
  endSave: () => { draft.pendingSave = null; },
  clearSaveTimer: () => clearTimeout(draft.saveTimer),
  revision: () => draft.revision,
  generation: () => draft.generation,
  baseVersion: () => draft.baseVersion,
  setBaseVersion: version => { draft.baseVersion = version; },
};
async function beforeLeave(){
  setLrcLocked(true);
  return flushLrc();
}
const finishLeave = () => setLrcLocked(false);
function selectRow(index, {clearSelection = false} = {}){
  draft.selected = index;
  if(clearSelection) draft.selection.clear();
  paintSelection();
}

function setLrcLocked(locked){
  if(locked===draft.locked) return;
  // 先让有焦点的时间输入框触发 change，再锁定表格。
  if(locked){
    const active=document.activeElement;
    if(active?.closest('#lyr')) active.blur();
    clearTimeout(draft.saveTimer);
  }
  draft.locked=locked;
  document.getElementById('lyr').inert=locked;
  document.getElementById('lrcrow2').inert=locked;
}

function snapshot(){
  draft.undo.push(JSON.stringify(draft.rows)); if(draft.undo.length>(undoSteps()||50)) draft.undo.shift();
  draft.redo=[]; markDirty();
}

function showSaveStatus(text, status){
  const hint=document.getElementById('savehint');
  if(hint){
    hint.textContent=text;
    hint.className='savehint '+status;
  }
}

function markDirty(){
  draft.revision++;
  setDirty(true);
  showSaveStatus('未保存…', 'dirty');
  clearTimeout(draft.saveTimer);
  if(!draft.conflict)
    draft.saveTimer=setTimeout(()=>saveLrc?.(true), autosaveMs()||5000); // 冲突时暂停自动保存
  paintTicks?.();
  const uid=draft.ownerUid;
  if(uid!=null) enqueueMicrotask(()=>{
    if(String(draft.ownerUid)===String(uid) && String(currentSong()?.uid)===String(uid) && viewMode()==='lrc')
      refreshPlayingTimeline({uid});
  });
}
function beginTextEdit(i){
  if(draft.textEditRow!==i){
    snapshot();
    draft.textEditRow=i;
  }
}
function timeRejected(){
  done('时间顺序不正确，请先调整前后行的时间');
}

function syncTransBtn(){
  const b=document.getElementById('lrctrans'); if(!b) return;
  b.textContent='翻译：'+(draft.translation?'开':'关');
  b.classList.toggle('on', draft.translation);
}
function undo(){
  if(!draft.undo.length) return;
  draft.redo.push(JSON.stringify(draft.rows));
  draft.textEditRow=null;
  draft.rows=JSON.parse(draft.undo.pop()); draft.selected=Math.min(draft.selected, draft.rows.length-1);
  draft.selection.clear(); markDirty(); renderLrcTable();
}
function redo(){
  if(!draft.redo.length) return;
  draft.undo.push(JSON.stringify(draft.rows));
  draft.rows=JSON.parse(draft.redo.pop()); draft.textEditRow=null;
  draft.selected=Math.min(draft.selected, draft.rows.length-1);
  draft.selection.clear(); markDirty(); renderLrcTable();
}

async function openLrcEditor(entering=false, opts={}){
  const song=currentSong();
  if(!song) return false;
  if(viewMatching()){ done('歌词匹配中，稍后再编辑'); return; }
  if(entering) cancelRematch();
  const request=session.current('load'), opening=session.begin('lrcOpen');
  const current=()=>currentSong()===song && session.isCurrent('load',request)
    && session.isCurrent('lrcOpen',opening) && (entering || viewMode()==='lrc');
  // 重新读取服务端文档前，先把当前草稿保存；失败则不能清掉 dirty。
  if(!opts.discardDraft && (draft.dirty || draft.pendingSave)){
    if(!await flushLrc() || !current()) return false;
  }
  const revision=draft.revision;
  const d=await api('/api/lrc',{action:'load', uid:song.uid});
  if(!current()) return false;
  if(!d.ok) throw new Error(d.error||'无法读取歌词');
  if(draft.revision!==revision){
    done('加载期间有编辑，已保留当前草稿');
    return false;
  }
  if(entering){
    clearToast();
    setMode('lrc');
    syncModes();
  }
  // 编辑器保留文件顺序及未打点的行，播放视图只展示有时间戳的行。
  draft.generation++;
  draft.ownerUid=song.uid;
  draft.baseVersion=d.version||null;
  draft.rows=(d.rows||[]).map(x=>{
    const row={id:x.id||newRowId(), kind:x.kind||rowKind(x.text), t:x.t,
               text:x.text||'', trans:x.trans||''};
    if(x.lid) row.lid=x.lid;
    if(Array.isArray(x.tokens) && x.tokens.length) row.tokens=x.tokens;
    return row;
  });
  draft.translation=true; syncTransBtn();
  if(!draft.rows.length) draft.rows=[{id:newRowId(),kind:'blank',t:null,text:'',trans:''}];
  const targetLine = entering ? currentReaderLine() : null;
  draft.selected=entering ? editorRowIndex(targetLine, draft.rows) : 0;
  draft.selection.clear(); setDirty(false); setConflict(false); waveform.clearMark();
  draft.textEditRow=null;
  draft.undo=[]; draft.redo=[];
  document.getElementById('savehint').textContent='';
  renderLrcTable();
  if(entering){
    const row=document.querySelector(`.lerow[data-i="${draft.selected}"]`);
    row?.scrollIntoView({block:'center'});
  }
  paintTicks?.();
  refreshPlayingTimeline({uid:song.uid});
  if(entering){ measureCanvas(); syncWaveLabels(); syncFollow(); syncWaveSource(); }
  if(entering) startVocals?.(song.uid);
  return true;
}

function updateTextRow(el){
  const i=+el.dataset.i;
  const row=draft.rows[i];
  if(!row) return;
  beginTextEdit(i);
  retokenizeRow(row, el.value);
  markDirty();
}

function updateTransRow(el){
  const i=+el.dataset.i;
  const row=draft.rows[i];
  if(!row) return;
  beginTextEdit(i);          // 翻译修改也要进入撤销栈
  row.trans=el.value;
  markDirty();
}

function renderLrcTable(){
  // Structural edits capture undo and paint ticks before changing the rows in place.
  timelineSource=undefined;
  draft.textEditRow=null;
  const box=document.getElementById('lyr');
  box.innerHTML=`<div class="letable${draft.translation?' transon':''}">`+draft.rows.map(rowHtml).join('')+'</div>';
  const rows=box.querySelectorAll('.lerow');

  rows.forEach(el=>{
    el.onclick=e=>{
      if(e.target.tagName==='INPUT') return;      // 输入框内点击：不抢焦点
      if(e.detail>1) return;
      const i=+el.dataset.i;
      const mod = e.metaKey || e.ctrlKey || e.shiftKey;
      if(mod) e.preventDefault();
      if(e.metaKey||e.ctrlKey){ draft.selection.has(i)?draft.selection.delete(i):draft.selection.add(i); }
      else if(e.shiftKey && draft.selected>=0){ draft.selection.clear();
        for(let k=Math.min(draft.selected,i);k<=Math.max(draft.selected,i);k++) draft.selection.add(k); }
      else { draft.selection.clear(); }
      const r=draft.rows[i];
      if(!isSelfPlaying() && r && r.t!==null) waveform.setPosition(currentSong().uid, lineT(r));
      draft.selected=i; paintSelection();
      if(!mod && isSelfPlaying() && r && r.t!==null) seekIdx(i);
    };
    el.ondblclick=ev=>{
      if(ev.target.tagName==='INPUT') return;
      ev.preventDefault();
      playLine(+el.dataset.i);
    };
  });
  box.querySelectorAll('input.ts').forEach(el=>{
    el.onclick=e=>e.stopPropagation();
    el.onfocus=()=>{ draft.selected=+el.dataset.i; paintSelection(); };
    el.onchange=()=>{
      if(draft.locked) return;
      const i=+el.dataset.i, v=el.value.trim();
      if(!v){ snapshot(); draft.rows[i].t=null; renderLrcTable(); return; }
      const t=lrcParse(v);
      if(t===null){ done('时间戳格式应为 mm:ss.xx'); el.value=lrcFmt(draft.rows[i].t); return; }
      if(!timeFitsRow(i,t)){ timeRejected(); el.value=lrcFmt(draft.rows[i].t); return; }
      snapshot(); draft.rows[i].t=t; renderLrcTable();
    };
    el.onkeydown=ev=>{ if(ev.isComposing||ev.keyCode===229) return;
      if(ev.key==='Enter'){ ev.preventDefault(); el.blur(); } };
  });
  box.querySelectorAll('input.tx:not(.trans)').forEach(el=>{
    el.onclick=e=>e.stopPropagation();
    el.onfocus=()=>{ draft.selected=+el.dataset.i; paintSelection(); };
    el.onblur=()=>{
      if(el._composing){ el._composing=false; if(!draft.locked) updateTextRow(el); }
      draft.textEditRow=null;
    };
    el.oncompositionstart=()=>{
      if(draft.locked) return;
      el._composing=true;
      beginTextEdit(+el.dataset.i);
    };
    el.oncompositionend=()=>{
      el._composing=false;
      if(!draft.locked) updateTextRow(el);
    };
    el.oninput=ev=>{
      if(draft.locked || el._composing || (ev && ev.isComposing)) return;
      updateTextRow(el);
    };
    el.onkeydown=ev=>{
      if(draft.locked || ev.isComposing||ev.keyCode===229) return;
      // 光标在行首按 Delete/⌫：把这一行接到上一行末尾
      if((ev.key==='Backspace'||ev.key==='Delete') &&
         el.selectionStart===0 && el.selectionEnd===0){
        const i=+el.dataset.i;
        if(i<=0) return;                       // 第一行没有上一行
        ev.preventDefault();
        const prev=draft.rows[i-1], cur=draft.rows[i];
        const joinAt=(prev.text||'').length;
        snapshot();
        mergeRows(prev, cur);
        prev.trans=[prev.trans||'', cur.trans||''].filter(x=>x).join(' ');
        draft.rows.splice(i,1);
        draft.textEditRow=null;
        draft.selected=i-1; draft.selection.clear();
        renderLrcTable();
        const pv=document.querySelector(`.lerow[data-i="${i-1}"] input.tx`);
        if(pv){ pv.focus(); pv.setSelectionRange(joinAt, joinAt); }
        document.querySelector(`.lerow[data-i="${i-1}"]`)?.scrollIntoView({block:'center'});
        return;
      }
      if(ev.key==='Enter'){
        ev.preventDefault();
        const i=+el.dataset.i, pos=el.selectionStart;
        snapshot();
        const right=splitRow(draft.rows[i], pos);
        draft.rows.splice(i+1, 0, right);
        draft.textEditRow=null;
        draft.selected=i+1; draft.selection.clear(); setDirty(true);
        renderLrcTable();
        const nx=document.querySelector(`.lerow[data-i="${i+1}"] input.tx`);
        if(nx){ nx.focus(); nx.setSelectionRange(0,0); }
        document.querySelector(`.lerow[data-i="${i+1}"]`)?.scrollIntoView({block:'center'});
      }
    };
    el.onpaste=ev=>{
      if(draft.locked) return;
      const text=(ev.clipboardData||window.clipboardData).getData('text');
      if(!text || !text.includes('\n')) return;      // 单行正常粘贴
      ev.preventDefault();
      const lines=text.split(/\r?\n/).map(x=>x.trim()).filter(x=>x!=='');
      if(!lines.length) return;
      const at=Math.max(0,+el.dataset.i+1);
      const fresh=lines.map(x=>{
        const m=/^\[(\d+):(\d+(?:\.\d+)?)\]\s*(.*)$/.exec(x);
        return m ? {id:newRowId(), kind:rowKind(m[3]), t:Math.round((+m[1]*60 + +m[2])*100)/100,
                    text:m[3], trans:'', lid:newLid()}
                 : {id:newRowId(), kind:rowKind(x), t:null, text:x, trans:'', lid:newLid()};
      });
      if(!timeFitsInsert(at,fresh)){ timeRejected(); return; }
      snapshot();
      draft.rows.splice(at,0,...fresh);
      draft.selected=at+fresh.length-1; draft.selection.clear(); renderLrcTable();
      flash(`粘贴了 ${fresh.length} 行`);
    };
  });
  box.querySelectorAll('input.tx.trans').forEach(el=>{
    el.onclick=e=>e.stopPropagation();
    el.onfocus=()=>{ draft.selected=+el.dataset.i; paintSelection(); };
    el.onblur=()=>{
      if(el._composing){ el._composing=false; if(!draft.locked) updateTransRow(el); }
      draft.textEditRow=null;
    };
    el.oncompositionstart=()=>{ if(!draft.locked) el._composing=true; };
    el.oncompositionend=()=>{
      el._composing=false;
      if(!draft.locked) updateTransRow(el);
    };
    el.oninput=ev=>{
      if(draft.locked || el._composing || (ev && ev.isComposing)) return;
      updateTransRow(el);
    };
    el.onkeydown=ev=>{
      if(draft.locked || ev.isComposing||ev.keyCode===229) return;
      if(ev.key==='Enter'){ ev.preventDefault(); el.blur(); }
    };
  });

  box.querySelectorAll('.bind').forEach(el=>{
    el.onclick=e=>{ e.stopPropagation(); if(!draft.locked) bindMark(+el.dataset.i); };
  });
  box.querySelectorAll('.del').forEach(el=>{
    el.onclick=e=>{ e.stopPropagation(); if(draft.locked) return;
      snapshot(); draft.rows.splice(+el.dataset.i,1);
      if(!draft.rows.length) draft.rows=[{id:newRowId(),kind:'blank',t:null,text:'',trans:''}];
      draft.selected=Math.min(draft.selected,draft.rows.length-1); draft.selection.clear(); renderLrcTable(); };
  });
}

draft.marquee = null;
document.getElementById('lyr').addEventListener('mousedown', e=>{
  if(viewMode()!=='lrc' || !e.shiftKey) return;
  if(e.target.tagName==='INPUT') return;
  e.preventDefault();
  draft.marquee={x0:e.clientX, y0:e.clientY};
  const d=document.createElement('div'); d.className='marquee'; d.id='marquee';
  document.body.appendChild(d);
});
document.addEventListener('mousemove', e=>{
  if(!draft.marquee) return;
  const el=document.getElementById('marquee'); if(!el) return;
  const x=Math.min(draft.marquee.x0,e.clientX), y=Math.min(draft.marquee.y0,e.clientY);
  const w=Math.abs(e.clientX-draft.marquee.x0), h=Math.abs(e.clientY-draft.marquee.y0);
  Object.assign(el.style,{left:x+'px',top:y+'px',width:w+'px',height:h+'px'});
});
document.addEventListener('mouseup', e=>{
  if(!draft.marquee) return;
  const el=document.getElementById('marquee'); if(el) el.remove();
  const x1=Math.min(draft.marquee.x0,e.clientX), x2=Math.max(draft.marquee.x0,e.clientX);
  const y1=Math.min(draft.marquee.y0,e.clientY), y2=Math.max(draft.marquee.y0,e.clientY);
  draft.marquee=null;
  const rows=[...document.querySelectorAll('.lerow')];
  const picked=rows.filter(r=>{
    const b=r.getBoundingClientRect();
    return b.bottom>=y1 && b.top<=y2 && b.right>=x1 && b.left<=x2;
  }).map(r=>+r.dataset.i);
  if(!picked.length) return;
  draft.selection=new Set(picked); draft.selected=Math.max(...picked);
  paintSelection();
});
function paintSelection(){
  document.querySelectorAll('.lerow').forEach(el=>{
    const i=+el.dataset.i;
    el.classList.toggle('sel', i===draft.selected);
    el.classList.toggle('picked', draft.selection.has(i));
  });
  if(waveform.hasData()) drawWave();
}
function insertPos(){
  if(draft.selection.size) return Math.max(...draft.selection)+1;
  if(draft.selected>=0 && draft.selected<draft.rows.length) return draft.selected+1;
  return draft.rows.length;
}
function insertLines(text){
  const lines=(text||'').split(/\r?\n/).map(x=>x.trim()).filter(x=>x!=='');
  if(!lines.length) return 0;
  const at=insertPos();
  const fresh=lines.map(x=>{
    const m=/^\[(\d+):(\d+(?:\.\d+)?)\]\s*(.*)$/.exec(x);
    return m ? {id:newRowId(), kind:rowKind(m[3]), t:Math.round((+m[1]*60 + +m[2])*100)/100,
                text:m[3], trans:'', lid:newLid()}
             : {id:newRowId(), kind:rowKind(x), t:null, text:x, trans:'', lid:newLid()};
  });
  if(!timeFitsInsert(at,fresh)){ timeRejected(); return 0; }
  snapshot();
  draft.rows.splice(at,0,...fresh);
  draft.selected=at+fresh.length-1; draft.selection.clear(); renderLrcTable();
  document.querySelector(`.lerow[data-i="${draft.selected}"]`)?.scrollIntoView({block:'center'});
  return fresh.length;
}
function addRow(at){
  snapshot();
  const pos = (at===undefined) ? insertPos() : at;
  draft.rows.splice(pos,0,{id:newRowId(),kind:'blank',t:null,text:'',trans:'',lid:newLid()});
  draft.selected=pos; draft.selection.clear(); renderLrcTable();
  document.querySelector(`.lerow[data-i="${pos}"]`)?.scrollIntoView({block:'center'});
}
function delRows(){
  const idx = draft.selection.size ? [...draft.selection] : (draft.selected>=0?[draft.selected]:[]);
  if(!idx.length) return;
  snapshot();
  idx.sort((a,b)=>b-a).forEach(i=>draft.rows.splice(i,1));
  if(!draft.rows.length) draft.rows=[{id:newRowId(),kind:'blank',t:null,text:'',trans:''}];
  draft.selected=Math.min(idx[idx.length-1],draft.rows.length-1); draft.selection.clear(); renderLrcTable();
}
function selectAll(){
  draft.selection.clear(); for(let i=0;i<draft.rows.length;i++) draft.selection.add(i);
  renderLrcTable();
}
function bindMark(i){
  const mark = waveform.mark();
  if(mark===null){ done('先在波形上点一个位置'); return; }
  if(!timeFitsRow(i,mark)){ timeRejected(); return; }
  snapshot(); draft.rows[i].t=mark;
  draft.selected=Math.min(draft.rows.length-1, i+1); draft.selection.clear();
  renderLrcTable();
  document.querySelector(`.lerow[data-i="${draft.selected}"]`)?.scrollIntoView({block:'center'});
}

document.addEventListener('paste', e=>{
  if(viewMode()!=='lrc' || draft.locked) return;
  if(e.target && e.target.tagName==='INPUT') return;   // 输入框里走原生粘贴
  const text=(e.clipboardData||window.clipboardData||{}).getData
    ? (e.clipboardData||window.clipboardData).getData('text') : '';
  if(!text) return;
  e.preventDefault();
  const n=insertLines(text);
  if(n) flash(`粘贴了 ${n} 行`);
});
document.getElementById('lrcadd').onclick=()=>{ if(viewMode()==='lrc' && !draft.locked) addRow(); };
document.getElementById('lrcdel').onclick=()=>{ if(viewMode()==='lrc' && !draft.locked) delRows(); };
document.getElementById('lrcselall').onclick=()=>{ if(viewMode()==='lrc') selectAll(); };
document.getElementById('lrctrans').onclick=()=>{ draft.translation=!draft.translation; syncTransBtn(); renderLrcTable(); };
document.getElementById('lrcsaveas').onclick=async()=>{
  if(viewMode()!=='lrc') return;
  const name=(currentSong()?.title||'lyrics')+'.nhlrc';
  const host = desktopApi();
  if(host?.save_text){
    let ex={ok:false};
    const body={action:'export', uid:currentSong().uid, rows:lrcPayload()};
    try{ ex=await api('/api/lrc',body); }catch(e){}
    if(!ex.ok){ done('导出失败：'+(ex.error||'未知错误')); return; }
    const p=await host.save_text(name, ex.nhlrc, ex.lrc);
    flash(p ? '已导出 '+desktopPathBasename(p) : '已取消');
  }else done('当前环境不支持导出');
};
async function saveBeforeReplace(){
  const pending=draft.pendingSave;
  if(pending){
    if(!await pending) return false;
    if(!draft.dirty) return true;
  }
  if(draft.dirty) return await flushLrc();
  return true;
}

async function replaceLrc(req, pending, success){
  const song=currentSong();
  if(!song || String(song.uid)!==String(req.uid) || draft.locked) return;
  beginReplace();          // 允许本次覆盖前的 flush，同时阻止切歌
  setLrcLocked(true);
  busy(pending);
  try{
    // 覆盖前先把当前草稿落盘；保存失败时不能继续丢弃草稿。
    if(!await saveBeforeReplace()) return;
    if(currentSong()!==song || viewMode()!=='lrc') return;
    const res=await api('/api/lrc',{...req, version:draft.baseVersion});
    if(!res.ok) throw new Error(res.error||'操作失败');
    if(currentSong()!==song || viewMode()!=='lrc') return;
    await openLrcEditor();
    if(currentSong()!==song) return;
    flash(success(res));
  }catch(err){
    done('歌词替换失败：'+err.message);
  }finally{
    endReplace();
    setLrcLocked(false);
  }
}
document.getElementById('lrcimport').onclick=async()=>{
  if(viewMode()!=='lrc' || draft.locked || !currentSong()) return;
  const song=currentSong();
  const picker=desktopApi();
  if(!picker?.pick_lrc_text){ done('当前环境不支持选文件'); return; }
  try{
    const r=await picker.pick_lrc_text();
    if(!r?.text || currentSong()!==song || viewMode()!=='lrc' || draft.locked) return;
    if(!await uiConfirm('覆盖当前歌词？', `用「${r.name}」覆盖当前歌词，当前内容会被替换`, true)) return;
    await replaceLrc({action:'import_lrc', uid:song.uid, text:r.text}, '导入中…',
      res=>`已导入 ${res.lines} 行${res.backed_up?'（已备份原文件）':''}`);
  }catch(err){ done('导入失败：'+err.message); }
};
document.getElementById('lrcfiledel').onclick=async()=>{
  if(viewMode()!=='lrc' || draft.locked || !currentSong()) return;
  const song=currentSong();
  if(!await uiConfirm('删除这首歌的歌词文件？',
      '歌词将被禁用，备份会保留。\n这首歌仍可播放，但不会自动匹配歌词。\n以后可以通过重新匹配或保存新歌词重新启用。', true)) return;
  if(currentSong()!==song || viewMode()!=='lrc' || draft.locked) return;
  beginReplace();                           // 允许删除前的 flush，同时阻止切歌
  setLrcLocked(true);                             // 和导入/恢复共用切歌锁
  try{
    if(!await saveBeforeReplace()) return;
    if(currentSong()!==song || viewMode()!=='lrc') return;
    const r=await api('/api/lrc',{action:'delete', uid:song.uid, version:draft.baseVersion});
    if(!r.ok) throw new Error(r.error||'删除失败');
    if(currentSong()!==song || viewMode()!=='lrc') return;  // 迟到响应不碰新会话
    setDirty(false);
    endReplace();
    setLrcLocked(false);
    await load(song.uid,false,'normal');     // 退出 LRC，回到普通页
    flash('已禁用这首歌的歌词');
  }catch(err){
    if(currentSong()===song && draft.dirty) markDirty();    // 删除失败：草稿仍算未保存
    done('删除失败：'+err.message);
  }finally{
    endReplace();
    setLrcLocked(false);
  }
};
document.getElementById('lrcreset').onclick=async()=>{
  if(viewMode()!=='lrc' || draft.locked || !currentSong()) return;
  const song=currentSong();
  try{
    const st=await api('/api/lrc',{action:'backup', uid:song.uid});
    if(currentSong()!==song || viewMode()!=='lrc' || draft.locked) return;
    if(!st.exists){ done('没有快照（导入/删除/恢复/覆盖前才会生成）'); return; }
    const when=new Date(st.mtime*1000).toLocaleString();
    if(!await uiConfirm('恢复到这个快照？', `${when} · ${st.lines} 行\n当前编辑内容会丢失`, true)) return;
    await replaceLrc({action:'restore', uid:song.uid}, '恢复中…',
      res=>`已恢复快照（${res.lines} 行）`);
  }catch(err){ done('恢复失败：'+err.message); }
};
document.getElementById('lrcsave').onclick=async()=>{
  if(viewMode()!=='lrc' || draft.locked) return;
  if(!draft.rows.length){ done('没有歌词行'); return; }
  const ok=await saveLrc(false, true);   // 主动保存：总是写一次
  if(!ok && draft.conflict) await resolveLrcConflict(true);
};

function syncModes(){
  const e=document.getElementById('edit'), l=document.getElementById('lrcedit');
  const rem=document.getElementById('rem');
  const start=document.getElementById('start');
  const enabled=!!currentSong() && !viewMatching();
  if(start) start.disabled=!currentSong();
  const body=document.body;
  body.classList.toggle('fak', viewMode()==='kana');
  body.classList.toggle('lrcedit', viewMode()==='lrc');

  e.textContent='振假名编辑模式：'+(viewMode()==='kana'?'开':'关');
  l.textContent='LRC 编辑模式：'+(viewMode()==='lrc'?'开':'关');
  l.disabled = !enabled;
  e.disabled = !enabled;
  if(rem){
    rem.disabled = !enabled || rematchLocked() || isLoadTransitioning();
    rem.title = viewMatching() ? '歌词匹配中' : '重新匹配当前歌曲的歌词';
  }
  l.title = viewMatching() ? '歌词匹配中，稍后再编辑' : '编辑歌词时间轴';
  e.classList.toggle('on', viewMode()==='kana');
  l.classList.toggle('on', viewMode()==='lrc');

  e.title='编辑读音';

  const chip=document.getElementById('offchip');
  const offset=viewOffset();
  if(Math.abs(offset)>0.001){
    chip.hidden=false; chip.textContent='偏移 '+(offset>0?'+':'')+offset.toFixed(2)+'s';
  }else chip.hidden=true;
}

document.getElementById('lrcedit').onclick=async e=>{
  if(!currentSong()) return;
  if(viewMatching()){ done('歌词匹配中，稍后再编辑'); return; }
  if(viewMode()==='lrc') return load(currentSong().uid, false, 'normal');
  const button=e.currentTarget;
  button.disabled=true;
  try{ await openLrcEditor(true); }
  catch(err){ done('打开歌词编辑失败：'+err.message); }
  finally{ button.disabled=false; }
};

document.getElementById('offchip').onclick=async()=>{
  if(typeof applyOffset==='function'){
    await applyOffset(0);
    return;
  }
  setOffset(0);
  document.getElementById('offval').textContent='0.00s';
  syncModes();
  { const i=idxAt(currentSongTime()); if(i>=0) highlight(i); }
  const r=await api('/api/pl',{action:'ui_offset', uid:currentSong()?.uid, offset:0});
  if(r && r.ok===false) done(r.error||'歌曲已不可用');
};

document.getElementById('edit').onclick=()=>{
  if(viewMode()==='lrc') return load(currentSong().uid, false, 'kana');
  session.begin('lrcOpen');   // 如果正在读取 LRC，保留用户最后选择的模式
  setMode(viewMode()==='kana' ? 'normal' : 'kana');
  syncModes();
};
document.addEventListener('click', async e=>{
  const ew = e.target.closest('.ew');
  if(viewMode()==='kana' && ew){
    e.stopPropagation();
    const song = currentSong();
    openPicker(ew, [], value => { if (currentSong() === song) doEdit(ew, value); });
    return;
  }
  clearMenus();
  const bc = e.target.closest('.bc');
  if(!bc) return;
  e.stopPropagation();
  const cands = (bc.dataset.cands||'').split('|').filter(Boolean);
  if(viewMode()==='kana'){ openPicker(bc, [], (v)=>{ doEdit(bc, v); }); return; }
  if(cands.length >= 2) openPicker(bc, cands, (v)=>{ doEdit(bc, v); }, false);
});

// 一个弹层：有候选列候选；allowInput 时额外给输入框
function openPicker(el, cands, onPick, allowInput=true){
  clearMenus();
  const m = document.createElement('div'); m.className='menu';
  const cur = el.querySelector('rt')?.textContent || '';
  for(const c of cands){
    const b=document.createElement('button'); b.textContent=c;
    if(c===cur) b.classList.add('on');
    b.onclick=ev=>{ev.stopPropagation(); m.remove(); onPick(c);};
    m.appendChild(b);
  }
  let inp=null;
  if(allowInput){
    if(cands.length){ const sep=document.createElement('div'); sep.className='sep'; m.appendChild(sep); }
    inp=document.createElement('input'); inp.placeholder='手动输入'; inp.value=cur; inp.className='kin';
    const submit=()=>{ const v=inp.value.trim();
      if(!/^[ぁ-んー]+$/.test(v)){ inp.style.borderColor='var(--danger)'; return; }
      m.remove(); onPick(v); };
    inp.onkeydown=ev=>{
      if(ev.isComposing || ev.keyCode===229) return;   // 输入法组词中，别抢 Enter
      if(ev.key==='Enter') submit();
      if(ev.key==='Escape') m.remove();
    };
    m.appendChild(inp);
  }
  if(!cands.length && !allowInput) return;
  document.body.appendChild(m);
  const r=el.getBoundingClientRect();
  const bh=m.offsetHeight||200, bw=m.offsetWidth||220;
  let top=r.bottom+4;
  if(top+bh>innerHeight-12) top=Math.max(12, r.top-bh-4);
  m.style.left=Math.max(8, Math.min(r.left, innerWidth-bw-12))+'px';
  m.style.top=top+'px';
  if(inp){ inp.focus(); inp.select(); }
}

function init(){
  initEditorState();
  syncTransBtn();
  syncModes();
}

return {
  init, beforeLeave, finishLeave, rowsForTimeline, selectedRow, selectedLid, hasSelection, isLocked, isDirty,
  hasConflict, isReplacing, selectRow, saveDraft, showSaveStatus,
  updateTextRow, updateTransRow, saveBeforeReplace, setLrcLocked, snapshot, markDirty, beginTextEdit,
  undo, redo, openLrcEditor, renderLrcTable, paintSelection, insertPos, insertLines, addRow, delRows,
  selectAll, bindMark, replaceLrc, syncModes, openPicker, timeFitsRow, timeFitsInsert, rowHtml,
  lrcText, lrcPayload, mergeSavedIds,
};
}
