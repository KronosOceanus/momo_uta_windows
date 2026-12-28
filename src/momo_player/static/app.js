import {createMomoAppBridge} from './platform/momo-app.js';
import {createDemoApi, installDemoApi} from './platform/demo-api.js';
import {desktopApi} from './platform/desktop.js';
import {createApi} from './platform/http.js';
import {createViewState} from './lyrics/view-state.js';
import {createLyricsDocument} from './lyrics/document.js';
import {createReader} from './lyrics/reader-view.js';
import {createEditorView} from './editor/view.js';
import {createEditorSession} from './editor/session.js';
import {createNativeAudio} from './playback/native-audio.js';
import {createPlaybackController, mountPlaybackLifecycle} from './playback/controller.js';
import {createPlayer, SPEED_VALUES} from './playback/player.js';
import {createPlayerView} from './playback/player-view.js';
import {createTransportEvents} from './playback/transport-events.js';
import {createUi} from './ui.js';
import {createWaveform} from './waveform.js';
import {createVocals} from './vocals.js';
import {createLibrary} from './library.js';
import {createLibraryView} from './library-view.js';
import {mountShell} from './shell.js';
import {mountUpdate} from './update.js';
import {mountShortcuts} from './shortcuts.js';
import {createViewWorkflows, createSaveWorkflows} from './workflows.js';

const host = createMomoAppBridge();
const config = window.__CFG || {};
const playerConfig = config.player || {};
const settings = playerConfig.ui || {};
const token = window.__MOMO_TOKEN || '';
const viewport = () => ({width: window.innerWidth, height: window.innerHeight});
const DEFAULT_VOCALS_WAIT_TIMEOUT_MS = (600 + 600 + 5) * 1000;
const MAX_TIMER_MS = 0x7fffffff;
function positiveConfigSeconds(value, fallback){
  const n = Number(value);
  return Number.isFinite(n) && n > 0 ? n : fallback;
}
function vocalsWaitTimeoutMs(vocalsConfig = {}){
  const queue = positiveConfigSeconds(vocalsConfig.queue_timeout_s, 600);
  const run = positiveConfigSeconds(vocalsConfig.run_timeout_s, 600);
  const seconds = queue + run + 5;
  if(!Number.isFinite(seconds) || seconds <= 0) return DEFAULT_VOCALS_WAIT_TIMEOUT_MS;
  return Math.min(seconds, MAX_TIMER_MS / 1000) * 1000;
}
const {session, dispatch, snapshot, isMatching} = createViewState();
const ui = createUi({getToken: () => token, toastMs: settings.toast_ms});
const audio = createNativeAudio({authHeaders: ui.authHeaders});
const {api, reportClientError} = createApi({
  authHeaders: ui.authHeaders,
  viewPhase: () => snapshot().phase,
  viewMode: () => lyrics.mode(),
  viewedIndex: () => lyrics.song()?.idx,
  audioKind: () => audio.isNative ? 'native' : 'none',
});

const library = createLibrary({
  api, waitJob: (...args) => lyrics.waitJob(...args), reportClientError,
  busy: ui.busy, done: ui.done, flash: ui.flash, toast: ui.toast,
  isRebuildBlocked: () => lyrics.mode() === 'lrc' || ui.isBusy() || ui.isToastBusy()
    || (player.playingUid() !== null && !audio.paused),
});
const libraryView = createLibraryView({
  playlists: library.playlists, subscribeLists: library.subscribeLists,
  setSongHasLyric: library.setSongHasLyric,
  isOpen: library.isOpen, toggleOpen: library.toggleOpen,
  isSelected: library.isSelected, setAnchor: library.setAnchor, ensureSelected: library.ensureSelected,
  toggleSelected: library.toggleSelected, selectRange: library.selectRange,
  clearSelection: library.clearSelection, removeSelected: library.removeSelected,
  updatePlaylist: library.updatePlaylist, applyLists: library.applyLists, refresh: library.refresh,
  esc: ui.esc, prompt: ui.uiPrompt, confirm: ui.uiConfirm, busy: ui.busy,
  done: ui.done, flash: ui.flash,
  playingUid: () => player.playingUid(), viewedUid: () => lyrics.song()?.uid,
  loadSong: (ref, autoplay) => viewWorkflows.switchViewedSong(ref, autoplay, undefined, {explicitView:true}),
  pickImportPaths: kind => {
    const desktop = desktopApi();
    if (kind === 'folder' && desktop?.pick_folder) return Promise.resolve(desktop.pick_folder());
    if (kind === 'files' && desktop?.pick_files) return Promise.resolve(desktop.pick_files());
    return desktop?.pick_any ? Promise.resolve(desktop.pick_any()) : undefined;
  },
  separateImportPickers: () => !!desktopApi()?.pick_folder,
});
const vocals = createVocals({
  autoStart: config.vocals?.auto_start,
  modelPrefetch: config.vocals?.model_prefetch,
  waitTimeoutMs: vocalsWaitTimeoutMs(config.vocals),
  viewedSong: () => lyrics.song(),
  librarySongTitle(uid) {
    const song = library.findSong(uid);
    return song?.title || song?.orig;
  },
  api, waitJob: (...args) => lyrics.waitJob(...args),
  refreshSong: uid => api('/api/song/'+encodeURIComponent(uid)), done: ui.done, reportClientError,
});
const lyrics = createLyricsDocument({
  api, jobs: config.jobs, dispatch,
  loadRequest: () => session.current('load'), isLoadCurrent: seq => session.isCurrent('load', seq),
  isLoadTransitioning: () => viewWorkflows.isLoadTransitioning(),
  invalidateWaveRequest: () => session.begin('wave'),
  switchViewedSong: (...args) => viewWorkflows.switchViewedSong(...args),
  syncLyricMark: libraryView.syncLyricMark, syncModes: () => editor.syncModes(),
  clearWaveform: () => waveform.clear(), markViewing: libraryView.markViewing,
  showVocals: vocals.vocals.showSong, syncBackPlaying: () => player.syncBackPlaying(),
  paintTicks: () => player.paintTicks(), renderLrcTable: () => editor.renderLrcTable(),
  render: (...args) => reader.render(...args), showPendingSong: (...args) => reader.showPendingSong(...args),
  clearLyrics: () => reader.clearLyrics(), showOffset: value => reader.showOffset(value),
  clearMenus: () => reader.clearMenus(), lockRematch: (...args) => reader.lockRematch(...args),
  showRematchCandidates: (...args) => reader.showRematchCandidates(...args),
  busy: ui.busy, done: ui.done, flash: ui.flash,
  viewedDuration: uid => String(player.playingUid()) === String(uid) ? controller.duration() : 0,
  refreshPlayingTimeline: (...args) => player.refreshPlayingTimeline(...args),
  vocalsStatusToken: uid => vocals.vocals.statusToken(uid),
  refreshLibrary: library.refresh,
});
const reader = createReader({
  document, viewport, playingUid: () => player.playingUid(),
  lines: lyrics.lines, currentLine: lyrics.current,
  selectLine: (...args) => player.selectLine(...args), playLine: (...args) => player.playLine(...args),
  creditHtml: ui.creditHtml, escapeHtml: ui.esc, lock: ui.lock, syncModes: () => editor.syncModes(),
  openRematchMenu: lyrics.openRematchMenu, cancelRematch: lyrics.cancelRematch,
  editReading: lyrics.editReading, applyReadingEdit: lyrics.applyReadingEdit,
});
const controller = createPlaybackController({
  audio, getKey: () => player.key(), isLineLoopActive: () => player.loopEnabled(),
  closeLineLoop: () => player.closeLineLoop(), reportClientError, showError: ui.done,
  paintTransport: () => player.paintTransport(),
  shouldDrawWaveFrame: () => waveform.hasData() && lyrics.mode() === 'lrc' && player.isSelfPlaying(),
  drawWaveFrame: () => waveform.drawFrame(),
});
const waveform = createWaveform({
  settings: {height: settings.wave_height, initialSpan: settings.wave_span,
    minSpan: settings.wave_span_min, maxSpan: settings.wave_span_max,
    timeout_s: config.waveform?.timeout_s, poll_ms: config.jobs?.poll_ms},
  dom: {getElementById: id => document.getElementById(id),
    querySelectorAll: selector => document.querySelectorAll(selector),
    createCanvas: () => document.createElement('canvas'), onResize: fn => window.addEventListener('resize', fn)},
  view: {
    songUid: () => lyrics.song()?.uid, songDuration: () => lyrics.song()?.duration,
    waveSource: uid => vocals.vocals.hasAudio(uid) ? 'vocals' : 'mix',
    offset: lyrics.offset,
    activeRowTime: () => (lyrics.mode() === 'lrc' ? editor.selectedRow() : lyrics.lines()[lyrics.current()])?.t,
    navItems: () => player.navItems(),
    selectRow: i => lyrics.mode() === 'lrc' ? editor.selectRow(i) : player.highlight(i),
  },
  playback: {isSelfPlaying: () => player.isSelfPlaying(), currentSongTime: controller.currentSongTime,
    duration: controller.duration, seekPlayback: time => player.seekPlayback(time)},
  offset: {
    canEdit: () => lyrics.mode() === 'lrc' && !editor.isLocked(),
    set: lyrics.setOffset, syncModes: () => editor.syncModes(),
    highlightAt: time => { const i = player.idxAt(time); if (i >= 0) player.highlight(i); },
    save: (uid, offset) => api('/api/pl', {action:'ui_offset', uid, offset}),
  },
  requests: {begin: () => session.begin('wave'), isCurrent: seq => session.isCurrent('wave', seq)},
  fetchWave: (uid, source='mix', key) => {
    const query = new URLSearchParams({src:source});
    if(key) query.set('key', key);
    return api('/api/wave/'+encodeURIComponent(uid)+'?'+query.toString());
  },
  createWaveJob: (uid, source) => api('/api/jobs', {kind:'waveform', uid, source}),
  getWaveJob: id => api('/api/jobs/'+encodeURIComponent(id)),

  ui: {fmt: ui.fmt, themeColor: ui.themeColor, inlineEdit: ui.inlineEdit,
    paintTicks: () => player.paintTicks(), done: ui.done},
});
const editor = createEditorView({
  currentSong: lyrics.song, viewMode: lyrics.mode, currentReaderLine: () => lyrics.lines()[lyrics.current()],
  viewOffset: lyrics.offset, viewMatching: isMatching, session,
  undoSteps: () => settings.undo_steps, autosaveMs: () => settings.autosave_ms,
  api, done: ui.done, flash: ui.flash, busy: ui.busy, clearToast: ui.clearToast, uiConfirm: ui.uiConfirm,
  refreshPlayingTimeline: (...args) => player.refreshPlayingTimeline(...args),
  clearMenus: reader.clearMenus, cancelRematch: lyrics.cancelRematch, rematchLocked: ui.isBusy,
  isLoadTransitioning: () => viewWorkflows.isLoadTransitioning(),
  applyOffset: (...args) => waveform.applyOffset(...args),
  setMode: lyrics.setMode, setOffset: lyrics.setOffset,
  lineT: row => player.lineT(row), idxAt: time => player.idxAt(time), highlight: i => player.highlight(i),
  currentSongTime: controller.currentSongTime, isSelfPlaying: () => player.isSelfPlaying(),
  seekIdx: i => player.seekIdx(i), playLine: (...args) => player.playLine(...args),
  waveform: {clearMark: waveform.clearMark, hasData: waveform.hasData, setPosition: waveform.setPosition, mark: waveform.mark},
  paintTicks: () => player.paintTicks(), measureCanvas: waveform.measureCanvas,
  syncWaveLabels: waveform.syncWaveLabels, syncFollow: waveform.syncFollow,
  syncWaveSource: waveform.syncSource, drawWave: waveform.draw, startVocals: vocals.startVocals,
  load: (...args) => viewWorkflows.switchViewedSong(...args), doEdit: reader.doEdit,
  saveLrc: (...args) => editorSession.saveLrc(...args), flushLrc: () => editorSession.flushLrc(),
  resolveLrcConflict: () => editorSession.resolveLrcConflict(),
});
const editorSession = createEditorSession({
  draft: editor.saveDraft, currentSong: lyrics.song, viewMode: lyrics.mode,
  api, done: ui.done, uiLrcConflict: ui.uiLrcConflict,
  openLrcEditor: editor.openLrcEditor, showSaveStatus: editor.showSaveStatus,
});
const playerView = createPlayerView({
  document, viewport, editorHasSelection: editor.hasSelection, paintReaderLine: reader.paint2,
});
const player = createPlayer({
  audio, controller, session, viewedSong: lyrics.song, readerLines: lyrics.lines,
  viewMode: lyrics.mode, lyricOffset: lyrics.offset, setCurrentLine: lyrics.setCurrent,
  editorRows: editor.rowsForTimeline, selectEditorRow: editor.selectRow,
  setWavePosition: waveform.setPosition, view: playerView,
  songOrder: library.songOrderUids, findSong: library.findSong, markLibraryPlaying: libraryView.markPlaying,
  loadSong: (...args) => viewWorkflows.switchViewedSong(...args),
  api, done: ui.done, flash: ui.flash, reportClientError, playerConfig,
});
player.setAccompanimentPort({
  getState: vocals.accompanimentState,
  refreshState: vocals.refreshAccompanimentState,
  request: vocals.requestAccompaniment,
  retryModelProbe: vocals.retryModelProbe,
});
vocals.setPlaybackHooks({
  stateChanged: uid => {
    player.onAccompanimentStateChanged(uid);
    if(lyrics.mode()==='lrc') waveform.syncSource?.();
  },
  playingUid: player.playingUid,
});
const transport = createTransportEvents({
  audio, controller, player, viewedSong: lyrics.song, readerLines: lyrics.lines,
  viewMode: lyrics.mode, currentLine: lyrics.current, resetReaderScroll: reader.resetScroll,
  waveformHasData: waveform.hasData, drawWave: waveform.draw, done: ui.done,
  audioSyncStatus: ui.audioSyncStatus, reportClientError, playerConfig,
});
const viewWorkflows = createViewWorkflows({
  session, viewMode: lyrics.mode, viewedSong: lyrics.song, isReplacing: editor.isReplacing,
  beforeLeave: editor.beforeLeave, finishLeave: editor.finishLeave, selectedEditorLid: editor.selectedLid,
   beforeViewChange: () => player.refreshPlayingTimeline({reconcile:false}),
  clearToast: ui.clearToast, loadDocument: lyrics.loadDocument, playingUid: player.playingUid,
  loadSource: player.loadSource, playFromStart: player.playFromStart, resetReaderScroll: reader.resetScroll,
  syncReaderToPlayback: () => {
    const index = player.idxAt(controller.currentSongTime());
    if (index >= 0) player.highlight(index);
    else reader.resetScroll();
  },
  syncReaderToSelection: lid => {
    const index = lid ? lyrics.lines().findIndex(line => line.lid === lid) : -1;
    if (index >= 0) player.highlight(index);
    else reader.resetScroll();
  },
  confirm: ui.uiConfirm,
  api, done: ui.done, flash: ui.flash, refreshLibrary: library.refresh,
  setVersion: lyrics.setVersion, cancelRematch: lyrics.cancelRematch,
  syncModes: () => editor.syncModes(),
});
const saveWorkflows = createSaveWorkflows({
  viewMode: lyrics.mode, flushDraft: editorSession.flushLrc, isDirty: editor.isDirty,
  hasConflict: editor.hasConflict, saveOpen: library.saveOpen,
  stopPlayback: () => audio.pause(),
});

let booted = false;
const lifecycleCleanups = [];

function disposePage(event) {
  if (event.persisted) return; // A cached page can resume with the same mounts.
  window.removeEventListener('pagehide', disposePage);
  for (const cleanup of lifecycleCleanups.splice(0).reverse()) {
    try { cleanup(); }
    catch (error) { console.error('[app cleanup]', error); }
  }
}

function boot() {
  if (booted) return;
  booted = true;
  window.addEventListener('pagehide', disposePage);
  const update = mountUpdate({
    api, done: ui.done, version: window.__MOMO_VERSION || '',
    async openUrl(url){
      const desktop = desktopApi();
      if(desktop?.open_url) return desktop.open_url(url);
      window.open(url, '_blank', 'noopener');
      return {ok:true};
    },
  });
  const start = (name, mount) => {
    try {
      const mounted = mount();
      if (typeof mounted?.destroy === 'function') lifecycleCleanups.push(() => mounted.destroy());
    } catch (error) {
      reportClientError('app_boot', `${name}: ${error.message}`, error.stack);
      console.error('[app boot]', name, error);
    }
  };
  start('playback.state', player.initPlaybackState);
  start('waveform', waveform.init);
  start('reader', reader.mount);
  start('editor', editor.init);
  start('transport.controls', transport.bindTransport);
  start('transport.rate', transport.initRate);
  start('playback.mode', player.bindPlayMode);
  start('playback.accompaniment', player.bindAccompaniment);
  start('transport.events', transport.bindEvents);
  start('playback.lifecycle', () => mountPlaybackLifecycle({audio, playback: controller, documentTarget: document, windowTarget: window}));
  start('library.view', libraryView.mount);
  start('library.data', library.init);
  start('vocals', vocals.mount);
  start('update', () => update);
  start('shell', () => mountShell({
    initialTheme: settings.theme, configWarning: window.__MOMO_CONFIG_WARNING, toolWarning: window.__MOMO_TOOL_WARNING,
    api, reportClientError, toast: ui.toast, done: ui.done, flash: ui.flash,
    resetReading: viewWorkflows.resetReading, returnToPlaying: viewWorkflows.returnToPlaying,
    invalidateWaveTheme: waveform.invalidateTheme, waveformHasData: waveform.hasData,
    drawWave: waveform.draw, paintTicks: player.paintTicks, paintTransport: player.paintTransport,
  }));
  start('shortcuts', () => mountShortcuts({
    playingUid: player.playingUid, speedValues: SPEED_VALUES, seekBy: player.seekBy,
    viewMode: lyrics.mode, editorLocked: editor.isLocked,
    saveDraft: editorSession.saveLrc, persistLyrics: lyrics.persistCurrentLyrics, selectAll: editor.selectAll,
    redo: editor.redo, undo: editor.undo, stepSong: player.stepSong, togglePlayPause: player.togglePlayPause,
    toggleMuted: controller.toggleMuted, toggleAccompaniment: player.toggleAccompaniment,
    paintTransport: player.paintTransport, key: player.key,
    applyKey: player.applyKey, addRow: editor.addRow, deleteRows: editor.delRows,
  }));
  host.bind({
    ...saveWorkflows, done: ui.done, mediaPrev: () => player.stepSong(-1), mediaNext: () => player.stepSong(1),
    mediaToggle: player.togglePlayPause, checkUpdate: update.check,
    showAbout: update.about,
  });
  installDemoApi(() => createDemoApi({
    libraryItems: library.listSongs, viewedSongUid: () => lyrics.song()?.uid, viewMatching: isMatching,
    viewLines: player.viewLines, isMetaLine: player.isMetaLine, lineT: player.lineT, idxAt: player.idxAt,
    readerLineTime: i => lyrics.lines()[i]?.t, loopRow: () => player.loopEnabled() ? player.loopRow() : -1,
    load: uid => viewWorkflows.switchViewedSong(uid), currentSongTime: controller.currentSongTime,
    seek: time => player.seekPlayback(time), play: controller.play, pause: controller.pause,
  }));
}
boot();
