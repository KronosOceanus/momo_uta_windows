export function createViewWorkflows({
  session, viewMode, viewedSong, isReplacing, beforeLeave, finishLeave, selectedEditorLid, clearToast,
  beforeViewChange,
  loadDocument, playingUid, loadSource, playFromStart, resetReaderScroll, syncReaderToPlayback,
  syncReaderToSelection,
  confirm, api, done, flash,
  refreshLibrary, setVersion, cancelRematch, syncModes,
}) {
  let loading = null;
  const isLoadTransitioning = () => loading !== null;
  async function switchViewedSong(ref, autoplay = false, nextMode, {rematchOwner, explicitView = false} = {}) {
    if (isReplacing()) return false;
    const editing = viewMode() === 'lrc';
    const current = viewedSong();
    // A click on the current song can still supersede a switch to a different song.
    if (explicitView && !autoplay && !editing && nextMode === undefined && current &&
        String(ref) === String(current.uid) && String(playingUid()) !== String(current.uid) &&
        (!loading || String(loading.ref) === String(ref))) return true;

    const request = session.begin('load');
    const transition = loading = {ref};
    cancelRematch(rematchOwner);
    clearToast();
    syncModes();
    const finish = () => {
      if (editing && session.isCurrent('load', request)) finishLeave();
    };
    try {
      if (editing && !await beforeLeave()) return false;
      if (!session.isCurrent('load', request)) return false;
      if(current && String(current.uid)!==String(ref)) beforeViewChange?.(current, ref);
      const targetMode = explicitView && editing && nextMode === undefined ? 'normal' : nextMode;
      const returningFromEditor = editing && targetMode === 'normal' && !autoplay;
      const selectedLid = returningFromEditor ? selectedEditorLid() : undefined;
      return await loadDocument(ref, targetMode, request, (song, changedSong) => {
        finish();
        const sourceUid = playingUid();
        if (autoplay || sourceUid === null) loadSource(song);
        if (autoplay) playFromStart(song);
        if (String(playingUid()) !== String(song.uid)) {
          if (changedSong) resetReaderScroll();
          else if (returningFromEditor) syncReaderToSelection(selectedLid);
        } else if ((changedSong || editing) && viewMode() !== 'lrc' && !autoplay &&
            sourceUid != null && String(sourceUid) === String(song.uid)) {
          syncReaderToPlayback();
        }
      });
    } finally {
      if (loading === transition) {
        loading = null;
        syncModes();
      }
      finish();
    }
  }

  async function resetReading() {
    const song = viewedSong();
    if (!song) return;
    const {uid, version} = song;
    const request = session.current('load');
    const isCurrent = () => session.isCurrent('load', request) && viewedSong() === song;
    if (!await confirm('恢复默认标注？', '当前读音和标注会丢失，且无法撤销。', true)) return;
    if (!isCurrent() || viewMode() === 'lrc') return;
    const result = await api('/api/pl', {action:'edit_clear', uid, version});
    if (!isCurrent()) return;
    if (result?.ok === false) {
      done(result.error || '歌曲已不可用');
      await refreshLibrary();
      return;
    }
    setVersion(result?.version);
    flash('已恢复默认标注');
    await switchViewedSong(uid);
  }

  function returnToPlaying() {
    const uid = playingUid();
    if (uid != null) return switchViewedSong(uid);
  }

  return {switchViewedSong, resetReading, returnToPlaying, isLoadTransitioning};
}

export function createSaveWorkflows({viewMode, flushDraft, isDirty, hasConflict, saveOpen}) {
  async function prepareShutdown() {
    try {
      if (viewMode() === 'lrc' && !await flushDraft()) return false;
      if (isDirty()) return false;
      await saveOpen();
      return true;
    } catch (_) {
      return false;
    }
  }

  async function prepareBackgroundFlush() {
    try {
      if (hasConflict()) return false;
      return viewMode() !== 'lrc' || await flushDraft();
    } catch (_) {
      return false;
    }
  }

  return {prepareShutdown, prepareBackgroundFlush};
}
