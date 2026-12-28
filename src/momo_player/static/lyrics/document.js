/* 查看歌曲、歌词及匹配。DOM 和切歌工作流由组合根接入。 */
import {sourceFailures, sourceLabel} from './sources.js';

function readonlyCopy(value){
  if(value === null || typeof value !== 'object') return value;
  if(Array.isArray(value)) return Object.freeze(value.map(readonlyCopy));
  return Object.freeze(Object.fromEntries(Object.entries(value).map(([key, item]) => [key, readonlyCopy(item)])));
}

export function createLyricsDocument({
  api, jobs = {}, dispatch, loadRequest, isLoadCurrent, invalidateWaveRequest,
  switchViewedSong, isLoadTransitioning = () => false, syncLyricMark, syncModes, clearWaveform, markViewing, showVocals,
  vocalsStatusToken = () => undefined,
  syncBackPlaying, paintTicks, renderLrcTable, render, showPendingSong, clearLyrics, showOffset,
  clearMenus, lockRematch, showRematchCandidates, busy, done, flash, viewedDuration,
  refreshLibrary, refreshPlayingTimeline = () => {},
}, view = {}){
  // A fixture can supply the backing state directly. Production callers use the selectors and commands.
  Object.assign(view, {song:null, lines:[], credits:[], current:-1, mode:'normal', offset:0, noMatch:new Set()});
  // Cache read-only DTOs by revision so playback tick selectors do not copy lyrics.
  let songSource, songDto, linesSource, linesDto, creditsSource, creditsDto;
  function lines(){
    if(linesSource !== view.lines) linesDto = readonlyCopy(linesSource = view.lines);
    return linesDto;
  }
  function credits(){
    if(creditsSource !== view.credits) creditsDto = readonlyCopy(creditsSource = view.credits);
    return creditsDto;
  }
  function song(){
    if(songSource !== view.song){
      songSource = view.song;
      const source = songSource;
      if(!source){ songDto = source; return songDto; }
      const {lines: sourceLines, credits: sourceCredits, ...metadata} = source;
      const dto = {...readonlyCopy(metadata),
        get version(){ return source.version; },
        get offset(){ return source.offset; },
      };
      for(const [key, initial, read] of [['lines', sourceLines, lines], ['credits', sourceCredits, credits]]){
        if(initial !== undefined){
          Object.defineProperty(dto, key, {enumerable:true,
            get:() => view.song === source ? read() : readonlyCopy(source[key]),
          });
        }
      }
      songDto = Object.freeze(dto);
    }
    return songDto;
  }
  const mode = () => view.mode;
  const current = () => view.current;
  const offset = () => view.offset;
  function setMode(mode){
    if(mode==='lrc') cancelRematch();
    view.mode = mode;
  }
  function setCurrent(index){ view.current = index; }
  function setOffset(offset){
    view.offset = offset;
    if(view.song) view.song.offset = offset;
    if(view.song) refreshPlayingTimeline({uid:view.song.uid});
  }
  function setVersion(version){ if(view.song && version) view.song.version = version; }

  const jobPath = id => '/api/jobs/'+encodeURIComponent(id);
  const jobFinished = state => state==='done' || state==='failed' || state==='canceled';
  function pollDelay(ms, signal){
    return new Promise((resolve, reject) => {
      if(signal?.aborted){ reject(new Error('aborted')); return; }
      const abort = () => {
        clearTimeout(timer);
        reject(new Error('aborted'));
      };
      const timer = setTimeout(() => {
        signal?.removeEventListener('abort', abort);
        resolve();
      }, ms);
      signal?.addEventListener('abort', abort, {once:true});
    });
  }
  async function waitJob(id, onState, opts = {}){
    const timeoutMs = opts.timeoutMs == null ? (jobs.match_timeout_ms || 60000) : opts.timeoutMs;
    const deadline = Date.now() + Math.max(0, timeoutMs);
    const checkCurrent = () => {
      if(opts.signal?.aborted || (opts.isCurrent && !opts.isCurrent())) throw new Error('aborted');
    };
    for(;;){
      checkCurrent();
      if(Date.now() >= deadline) throw new Error('timeout');
      const st = await api(jobPath(id), undefined, {signal:opts.signal});
      checkCurrent();
      if(onState) onState(st);
      if(jobFinished(st.state)) return st;
      if(Date.now() >= deadline) throw new Error('timeout');
      await pollDelay(Math.min(jobs.poll_ms || 1000, Math.max(0, deadline-Date.now())), opts.signal);
    }
  }

  function commitDocument(data, pending){
    // The API payload is JSON. Keep our own rows and never pass a mutable row to a port.
    view.lines = readonlyCopy(pending ? [] : data.lines || []);
    view.credits = readonlyCopy(pending ? [] : data.credits || []);
    view.song = {...data};
    if(data.lines) view.song.lines = view.lines;
    if(data.credits) view.song.credits = view.credits;
    linesSource = linesDto = view.lines;
    creditsSource = creditsDto = view.credits;
    view.current = -1;
  }

  async function loadDocument(ref, nextMode, request, onCommit){
    const vocalsToken = typeof vocalsStatusToken === 'function' ? vocalsStatusToken(String(ref)) : undefined;
    dispatch({type:'LOAD_START', idx:ref, request});
    syncModes();
    let data;
    try{
      data = await api('/api/song/'+encodeURIComponent(ref));
      if(!isLoadCurrent(request)) return false;
      syncLyricMark(data.uid, !!(data.lines && data.lines.length) && !data.disabled);
    }catch(e){
      if(isLoadCurrent(request)){
        dispatch({type:'LOAD_FAILED', idx:ref, request, error:e.message});
        syncModes();
        done('加载歌曲失败：'+e.message);
      }
      return false;
    }
    const changedSong = !view.song || String(view.song.uid) !== String(data.uid);
    if(changedSong) invalidateWaveRequest();
    if(changedSong || nextMode !== undefined){
      setMode(nextMode || 'normal');
      syncModes();
    }
    if(data.pending){                              // 没有歌词 → 先能播，再后台匹配
      const knownNoMatch = view.noMatch.has(String(data.uid));
      dispatch({type:'LOAD_PENDING', idx:data.uid, request});
      if(knownNoMatch){
        dispatch({type:'LOAD_FAILED', idx:data.uid, request, error:'no lyrics'});
      }else{
        dispatch({type:'MATCH_START', idx:data.uid, request});
      }
      syncModes();
      commitDocument(data, true);
      view.offset = data.offset || 0;
      showOffset(view.offset);
      clearWaveform();
      markViewing();
      showVocals(song(), vocalsToken);
      syncBackPlaying();
      paintTicks();
      syncModes();
      showPendingSong(song());
      clearLyrics();
      onCommit(song(), changedSong);
      refreshPlayingTimeline({uid:data.uid});
      if(knownNoMatch){                             // 已确认没歌词：不再重跑匹配
        syncModes();
        return true;
      }
      busy('匹配歌词中…');
      let refreshed;
      try{
        const job = await api('/api/jobs', {kind:'match', uid:data.uid});
        const st = await waitJob(job.id, null, {isCurrent: () => isLoadCurrent(request)});
        if(!isLoadCurrent(request)) return false;
        if(st.state==='failed' || st.state==='canceled')
          throw new Error(st.error || (st.state==='canceled' ? '匹配已取消' : '匹配失败'));
        refreshed = await api('/api/song/'+encodeURIComponent(data.uid));
        if(!isLoadCurrent(request)) return false;
        if(!refreshed.pending) return switchViewedSong(data.uid, false, nextMode); // 只刷新歌词，不重绑音频
      }catch(e){
        if(!isLoadCurrent(request)) return false;
        // A match job is shared by UID; this view can stop waiting without canceling it.
        const status = e.message==='timeout' ? 'timeout' : 'error';
        dispatch({type:'MATCH_FAILED', idx:data.uid, request, error:status});
        syncModes();
        clearLyrics();
        done(status==='timeout' ? '匹配超时，请重试' : '匹配失败，请重试');
        return true;
      }
      const status = refreshed?.match_status || data.match_status || 'no_match';
      if(status !== 'network_error') view.noMatch.add(String(data.uid));
      dispatch({type:'MATCH_FAILED', idx:data.uid, request, error:status});
      syncModes();
      clearLyrics();
      done(status==='network_error' ? '网络请求失败，暂未匹配到歌词'
        : status==='no_lyrics' ? '找到了候选，但没有可用歌词'
        : '这首歌没匹配到歌词，仍可播放');
      return true;
    }
    dispatch({type:'LOAD_READY', idx:data.uid, request});
    view.noMatch.delete(String(data.uid));
    commitDocument(data, false);
    markViewing();
    syncBackPlaying();
    paintTicks();
    render({song:song(), lines:lines(), credits:credits()});
    view.offset = data.offset || 0;
    showOffset(view.offset);
    syncModes();
    paintTicks();
    if(view.mode==='lrc') renderLrcTable();
    onCommit(song(), changedSong);
    refreshPlayingTimeline({uid:data.uid});
    showVocals(song(), vocalsToken);
    if(view.mode!=='lrc') clearWaveform();
    return true;
  }

  let rematch = null;
  const isRematchCurrent = instance => rematch===instance && view.song===instance.song &&
    view.mode!=='lrc' && isLoadCurrent(instance.request);

  function clearRematchDeadline(instance){
    clearTimeout(instance.timer);
    instance.timer = null;
  }
  function setRematchLock(instance, locked){
    if(rematch!==instance || instance.locked===locked) return;
    instance.locked = locked;
    lockRematch(locked);
  }
  function finishRematch(instance){
    if(rematch!==instance) return false;
    clearRematchDeadline(instance);
    setRematchLock(instance, false);
    rematch = null;
    instance.closeMenu?.();
    instance.clearBusy?.();
    return true;
  }
  function cancelRematchJob(instance){
    const id = instance.activeJobId;
    if(id==null || instance.activeJobFinished || instance.cancelSent===id) return;
    instance.cancelSent = id;
    // Do not reuse the aborted polling signal. Each backend job remains independently cancelable.
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 10000);
    void api(jobPath(id)+'/cancel', {}, {signal:controller.signal})
      .catch(() => {}).finally(() => clearTimeout(timer));
  }
  function abandonRematch(instance, message){
    const owned = rematch===instance;
    finishRematch(instance);
    if(owned && message) done(message);
    instance.poll.abort();
    cancelRematchJob(instance);
  }
  function cancelRematch(who){
    if(rematch && rematch!==who) abandonRematch(rematch);
  }
  function rematchStage(state){
    if(state.stage==='searching') return '正在搜索歌词候选…';
    if(state.stage==='filtering') return '正在筛选歌词候选…';
    if(state.state==='queued') return '等待搜索歌词候选…';
    return '匹配中…';
  }
  function rematchError(code, detail){
    if(code==='job_busy') return '匹配任务繁忙，请稍后重试';
    if(code==='timeout') return '匹配超时，请重试';
    if(code==='network_error') return '网络请求失败，请稍后重试';
    return detail ? '匹配失败：'+detail : '匹配失败，请重试';
  }
  function pickError(state, candidate){
    const provider = sourceLabel(candidate.source);
    const code = state.error_code;
    if(code==='timeout') return `${provider}歌词获取超时，请重试`;
    if(code==='network_error') return `${provider}网络请求失败，请重试`;
    if(code==='bad_response') return `${provider}返回异常，请重试`;
    if(code==='invalid_lyrics') return `${provider}没有带时间轴的可用歌词`;
    return state.result?.error || state.error || `${provider}换歌词失败`;
  }

  async function openRematchMenu(){
    if(!view.song || rematch?.locked || isLoadTransitioning()) return;
    cancelRematch();
    clearMenus();
    const instance = rematch = {song:view.song, request:loadRequest(), poll:new AbortController()};
    setRematchLock(instance, true); // Reserve the entry before switching out of LRC mode.
    try{
      if(view.mode==='lrc'){
        const uid = instance.song.uid;
        const switching = switchViewedSong(uid, false, 'normal', {rematchOwner:instance});
        instance.request = loadRequest();
        if(!await switching || rematch!==instance || !isLoadCurrent(instance.request) ||
            String(view.song?.uid)!==String(uid)) return;
        instance.song = view.song;
      }
      if(!isRematchCurrent(instance)) return;
      instance.clearBusy = busy('匹配中…');
      const configured = jobs.rematch_timeout_s;
      const timeoutMs = ((Number.isFinite(configured) && configured > 0 ? configured : 30) + 10) * 1000;
      const deadline = Date.now() + timeoutMs;
      const checkDeadline = () => {
        if(Date.now() < deadline) return false;
        abandonRematch(instance, isRematchCurrent(instance) ? '等待匹配结果超时' : null);
        return true;
      };
      instance.timer = setTimeout(() => {
        abandonRematch(instance, isRematchCurrent(instance) ? '等待匹配结果超时' : null);
      }, timeoutMs);
      const onState = state => {
        if(jobFinished(state.state)) return;
        const message = rematchStage(state);
        if(instance.stageMessage===message) return;
        instance.stageMessage = message;
        instance.clearBusy = busy(message);
      };
      // Keep the creation request alive so an abandoned instance can still cancel its late ID.
      const uid = instance.song.uid;
      const job = await api('/api/jobs', {kind:'rematch', uid,
        duration:instance.song.duration || viewedDuration(uid)});
      instance.id = job.id;
      instance.activeJobId = job.id;
      instance.activeJobFinished = jobFinished(job.state);
      if(checkDeadline() || !isRematchCurrent(instance)){
        cancelRematchJob(instance);
        return;
      }
      onState(job);
      const state = instance.activeJobFinished ? job : await waitJob(instance.id, onState, {
        signal:instance.poll.signal, timeoutMs:Math.max(0, deadline-Date.now()),
        isCurrent:() => isRematchCurrent(instance) && !checkDeadline(),
      });
      instance.activeJobFinished = true;
      if(!isRematchCurrent(instance)) return;
      clearRematchDeadline(instance);
      if(state.state==='canceled' || state.error_code==='canceled') return;
      const result = state.result;
      const sources = result?.sources ?? [];
      const failures = sourceFailures(sources);
      if(state.state==='failed'){
        done(failures.length ? failures.join('、') : rematchError(state.error_code, state.error));
        return;
      }
      if(!result?.candidates?.length){
        done(result?.status==='partial'
          ? `搜索未完整，${failures.join('、') || '部分来源失败'}；没找到候选`
          : '没找到候选，可以试试手动导入 lrc');
        return;
      }
      const version = instance.song.version;
      flash(`找到 ${result.candidates.length} 个候选${result.status==='partial' ? '（结果可能不完整）' : ''}`);
      instance.closeMenu = showRematchCandidates(result.candidates, async candidate => {
        if(!isRematchCurrent(instance) || instance.locked) return;
        if(!candidate.id){ flash('当前用的就是这条'); return; }
        setRematchLock(instance, true);
        instance.clearBusy = busy('换歌词中…');
        let pickJobId = null;
        try{
          const job = await api('/api/jobs', {kind:'pick', uid, source:candidate.source, id:candidate.id, version});
          pickJobId = job.id;
          instance.activeJobId = pickJobId;
          instance.activeJobFinished = jobFinished(job.state);
          instance.cancelSent = null;
          if(!isRematchCurrent(instance)){
            try{ await api(`/api/jobs/${encodeURIComponent(pickJobId)}/cancel`, {}); }catch(_){}
            return;
          }
          const pickTimeout = Number.isFinite(jobs.pick_timeout_s) && jobs.pick_timeout_s > 0
            ? jobs.pick_timeout_s : 20;
          let state = job;
          try{
            if(!instance.activeJobFinished){
              state = await waitJob(pickJobId, null, {
                signal:instance.poll.signal, timeoutMs:(pickTimeout + 5) * 1000,
                isCurrent:() => isRematchCurrent(instance),
              });
            }
            instance.activeJobFinished = true;
          }catch(error){
            if(error.message==='timeout'){
              cancelRematchJob(instance);
              if(isRematchCurrent(instance)) done('换歌词等待超时，请重试');
              finishRematch(instance);
              return;
            }
            throw error;
          }
          if(!isRematchCurrent(instance)){
            try{ await api(`/api/jobs/${encodeURIComponent(pickJobId)}/cancel`, {}); }catch(_){}
            return;
          }
          if(state.state==='failed'){
            if(state.error_code==='version_conflict' || state.result?.conflict || state.result?.ok===false){
              done(state.result?.error || state.error || '歌词已被修改，请重新匹配');
              return;
            }
            done(pickError(state, candidate));
            return;
          }
          if(state.state==='canceled') return;
          const picked = state.result;
          if(!picked?.ok){ done(picked?.error || pickError(state, candidate)); return; }
          view.noMatch.delete(String(picked.uid || uid));
          finishRematch(instance);
          const refreshing = switchViewedSong(picked.uid || uid);
          const request = loadRequest();
          if(!await refreshing || !isLoadCurrent(request) || rematch) return;
          refreshLibrary();
          flash(`已换成 ${candidate.name}（${picked.lines} 行歌词）`);
        }catch(err){
          if(!isRematchCurrent(instance)) cancelRematchJob(instance);
          else done('换歌词失败：'+err.message);
        }finally{ finishRematch(instance); }
      }, () => { if(rematch===instance) abandonRematch(instance); }, sources);
      setRematchLock(instance, false);
    }catch(err){
      if(isRematchCurrent(instance)){
        const message = err.message==='timeout' ? '等待匹配结果超时' : rematchError(err.code, err.message);
        abandonRematch(instance, message);
      }else{
        instance.poll.abort();
        cancelRematchJob(instance);
      }
    }finally{
      if(!instance.closeMenu) finishRematch(instance);
    }
  }

  let persistPending = null;
  async function persistCurrentLyrics(){
    const selected = view.song, activeMode = view.mode;
    // 只处理歌词页（普通/振假名），不跟随当前播放歌曲。
    if(!selected || (activeMode!=='normal' && activeMode!=='kana')) return false;
    if(persistPending) return persistPending;
    const request = loadRequest();
    const isCurrent = () => view.song === selected && view.mode === activeMode && isLoadCurrent(request);
    const sameSong = () => view.song && String(view.song.uid) === String(selected.uid);
    persistPending = (async () => {
      try{
        const result = await api('/api/lrc', {action:'persist', uid:selected.uid, version:selected.version});
        if(!isCurrent()) return false;
        if(result.conflict){
          const ok = await switchViewedSong(selected.uid, false, activeMode);
          if(ok !== false && sameSong()) done('歌词已在别处保存，已重新加载');
          else if(ok === false) done('歌词已在别处保存，但重新加载失败');
          return false;
        }
        if(!result.ok) throw new Error(result.error || '保存失败');
        setVersion(result.version);
        if(result.already){
          done('歌词已是 nhlrc');
          return true;
        }
        const ok = await switchViewedSong(selected.uid, false, activeMode);
        if(sameSong()) done(ok === false ? '歌词已保存，但页面刷新失败' : '歌词已保存');
        return true;
      }catch(e){
        if(isCurrent()) done('保存失败：'+e.message);
        return false;
      }
    })();
    try{ return await persistPending; }finally{ persistPending = null; }
  }

  function applyReadingEdit(data){
    if(!view.song || (data.uid && String(data.uid) !== String(view.song.uid))) return null;
    let index = data.line;
    if(data.lid){
      index = view.lines.findIndex(row => row.lid === data.lid);
      if(index < 0){ done('歌词行已变化，请重新加载'); return null; }
    }
    setVersion(data.version);
    const row = view.lines[index];
    if(!row) return null;
    const edited = {...row, rm:data.rm, ky:data.ky, ruby:data.ruby};
    if(typeof data.rmH === 'string') edited.rmH = data.rmH;
    if(typeof data.kyH === 'string') edited.kyH = data.kyH;
    const updated = lines().slice();
    updated[index] = readonlyCopy(edited);
    view.lines = linesSource = linesDto = Object.freeze(updated);
    if(view.song.lines) view.song.lines = view.lines;
    return {index, row:updated[index]};
  }

  async function editReading({line, lid, start, reading}, onApplied){
    const selected = view.song;
    const request = loadRequest();
    if(!selected || view.mode==='lrc') return null;
    const isCurrent = () => view.song === selected && view.mode!=='lrc' && isLoadCurrent(request);
    try{
      const data = await api('/api/line', {uid:selected.uid, line, lid, start, reading, version:selected.version});
      if(!isCurrent()) return null;
      if(data.ok===false) throw new Error(data.error || '歌词行已变化');
      const applied = applyReadingEdit(data);
      if(applied) onApplied?.(applied);
      return applied;
    }catch(err){
      if(isCurrent()) done('改读音失败：'+err.message);
      return null;
    }
  }

  return Object.freeze({
    loadDocument, waitJob, setMode, setCurrent, setOffset, setVersion, openRematchMenu, cancelRematch,
    persistCurrentLyrics, editReading, applyReadingEdit, song, lines, credits, mode, current, offset,
    snapshot: () => Object.freeze({song:view.song && Object.freeze({...song()}), lines:lines(), view:mode()}),
  });
}
