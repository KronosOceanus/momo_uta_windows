# Windows 跟进 macOS 1.7.4 待办

> 对照：macOS **1.7.4**（`D:\AI\momo_uta_macos\momo_uta-1.7.4`）↔ Windows **1.6.22**（提交 `7cf8fbb`，2026-12-22）
> 本目录只记录这一轮"跟上 macOS"的 Windows 待办。以后每跟一个 macOS 版本，都新建 `docs/<macOS 版本>/`（清单文件用 `windows-todo.md`），不再往这份文件里追加。
> macOS 快照没有 `.git`；本轮差异由 **1.6.21 快照 ↔ 1.7.4 快照** 做文件级 diff，再结合 macOS CHANGELOG 的 1.6.22 / 1.6.30 / 1.7.0 / 1.7.1 / 1.7.2 / 1.7.3 / 1.7.4 段整理。1.7.4 本身只有版本号与发布验证，无功能变更。

## 0. 结论先说

macOS 这一轮（1.6.22 → 1.7.4）对 Windows 有实际影响的改动集中在四块，按工作量排序：

1. **只播伴奏**（1.6.30 引入，1.7.0 / 1.7.1 多轮修正）：后端双轨产出 + `cache_generation` 缓存 schema 2 + `/audio?source=accompaniment` + 伴奏按钮/任务联动。
2. **播放层重构**（1.6.30 起、1.7.1 / 1.7.2 / 1.7.3 收口）：`PlaybackIntent` / `EffectivePosition` / `sourceGeneration` / `transactionToken`，切源事务 latest-wins + fail-closed，loop 由 player 统一 reconcile，波形 `syncSource`、`#offchip` 走 waveform owner、`/api/song` vocals 状态带文档加载 token。
3. **媒体后端 native-only**（1.6.30）：删掉 `MOMO_MEDIA_BACKEND=auto|ffmpeg` 和 `MOMO_FFMPEG`，只接受 native。
4. **结构与发布收口**（1.6.22 拆分 + 1.7.x 发布门禁）：`importing.py` 拆分、`_run_app` 拆成 `api/quit/window/lifecycle`、`except Exception` 收窄；发布守卫、冻结包 demo 资产校验、`--momo-demucs --help` 导入门禁等。

**已实施（2026-12-26）**：Windows 删除 thin，只保留 full（对齐 macOS 1.7.0；见 W-29）。macOS 1.7.2 的“停止 ZIP”不跟：Windows 发行产物仍是 ZIP。当前工作树版本为 **1.7.0**，尚未公开发布。

## 1. 清单总览

| 编号 | 优先级 | 项 | macOS 来源 | Windows 现状 | 主要风险 |
|---|---|---|---|---|---|
| W-19 | P0 | 已完成：伴奏双轨产出 + 缓存 schema 2 | 1.6.30 / 1.7.0 / 1.7.1 | dual-stem/schema-2/legacy/LRU 覆盖；闭环审计修复 waveform generation stem resolution；全量 Python 826/28 | 保留 Windows 模型预取、MOMO_DEMUCS 与 Media Foundation/native-only 转码 |
| W-20 | P0 | 已完成：伴奏音频 URL + native bridge 共用严格 source resolver | 1.6.30 | 默认/显式 mix 与 accompaniment、400/404、Range/HEAD、native source resolution 及真实 44.1 kHz WAV helper smoke 已覆盖 | 保留现有 native helper 协议；真实 helper smoke 需显式 MOMO_TEST_AUDIO_DEVICE=1 |
| W-21 | P0 | 已完成：只播伴奏按钮 / vocals 任务联动 / K 快捷键 | 1.6.30 / 1.7.1 | 三态、cache/job、cancel retry、intent/source guards、W-06 refresh、K shortcut 与 960px 排布已实现并覆盖 | 保留 Windows modelchip 与按 UID authoritative vocals refresh |
| W-22 | P0 | 已完成：播放层意图与切源事务 + Views 收口 | 1.7.0 / 1.7.1 / 1.7.2 / 1.7.3 | macOS 1.7.4 核心播放/事务行为已对齐；补齐 seekPlayback composition 及 beforeViewChange timeline flush；全量 Node/Python、静态检查和真实 helper 播放/切源 smoke 均通过 | 保留 W-06、Windows native helper、modelchip 与 app shell 差异 |
| W-23 | P1 | 已完成：native-only、job 前置校验与 invalid backend 启动提示 | 1.6.30 | `auto`/`ffmpeg` 拒绝；frozen/source native helper 均正确发现，不再误报缺失；workflow 不再设置 MOMO_FFMPEG | 影响 `core/media.py`、`tools.py`、`waveform.py`、job 校验、测试与文档 |
| W-24 | P1 | 已完成：桌面 API / quit 状态机 / window / lifecycle 拆分，保留 Windows 专项与兼容导出 | 1.6.22 | CLR preflight 在 HTTP server/model prefetch 之前；失败路径与 run order 有运行时回归覆盖 | 拆分时必须保留全部 Windows 专有逻辑与 CLI 兼容 |
| W-25 | P1 | 已完成：`importing.py` 按收集/图/配对/选择/提交阶段拆分，保留 Windows 路径冲突与 BOM 处理 | 1.6.22 | public case-collision + malformed UTF-8 preservation 回归；focused 68/68；全量 Python 792/28（中间态） | 大函数拆分要按阶段合入，不能直接覆盖 |
| W-26 | P2 | 已完成：收窄 annotation/fingerprint/library/index/fsio/LRC/config/lyrics 读写异常；保留并注释第三方音频、日志与导入事务边界 | 1.6.22 | `routes.py` JSON decode now catches `(UnicodeError, ValueError, TypeError)`; invalid JSON/UTF-8 400 and unrelated decoder RuntimeError 500 covered; full Python 794/28（中间态） | Windows 自有宽异常保留并说明 |
| W-27 | P1 | 已完成：打包 demo_driver.js、checker 强制校验、torchaudio FFmpeg excludes、full Demucs import gate 与 model endpoint import guard | 1.7.0 / 1.7.1 | package/Demucs/model/native-media focused set 47/47；全量 Python 794/28（中间态）；静态检查通过；未运行 hosted full-validation/实际发布 tree 校验 | 保留 Windows full 与 Media Foundation 规则 |
| W-28 | P2 | 已完成：人工发布前 guard 检查远端 tag/GitHub Release、draft 与认证；untagged 草稿仅告警、不改远端 | 1.7.1 / 1.7.3 | release guard **16/16**；与 W-27 package/Demucs/native set 合计 **55/55**；所有 GitHub 请求 mocked、未触碰远端 | Windows 继续人工发布 ZIP，不照搬 macOS release workflow |
| W-29 | P1 | 已实施：builder/spec/checker/CI/clean-dist 已 full-only，版本元数据为 1.7.0（2026-12-28 发布） | 1.7.0 / 1.7.4 | packaging/cleanup/version focused **41/41**；全量 Python **826/28**；sidecar SHA/version binding checked; pyflakes/check_arch/check_js 通过；hosted full-validation/GUI smoke 待运行 | 保留 1.6.22 历史资产/tag；clean-dist 只清当前版本 full 输出 |
| W-30 | P2 | 已完成：共享小修逐文件合入；补齐 W-23 invalid backend 启动提示 | 1.6.22 ~ 1.7.3 | `test_media_backend` + `test_version` **14/14**；当前 Python **826/28**、静态检查通过；保留 Windows 版本注入 | 其他清单项由 W-19～W-29 覆盖；Carbon hotkey 不适用 |
| W-31 | 持续 | 测试移植与基线 | 全部 | Python **Ran 826 tests，OK（skipped=28）**；Node **333/333 passed**（20 个测试文件，启用 `--experimental-vm-modules`，已移植 mac 1.7.4 的 player_view/vocals_frontend/playback_time/audio_engine/lrc_editor 用例）；pyflakes/check_arch/check_js 通过 | 旧复核数字保留在详述历史区，不作为当前基线 |
| W-32 | 持续 | 文档与目录惯例 | 全部 | W-28～W-31 证据及 [functional closure audit](windows-functional-closure-audit.md) 已同步到 Windows 专属目录/root index；未复制 macOS 共享文档 | 后续增量仍沿用 Windows 专属目录与历史归档惯例 |

## 2. 逐项说明

### W-19（P0）只播伴奏：后端双轨产出 + 缓存 schema 2

参考：mac `docs/implementation/只播伴奏实施方案-2026-12-23.md`、`docs/audits/只播伴奏*审计-2026-12-23/24.md`、`docs/reference/vocals-jobs.md`、`docs/reference/cache.md`。

**范围**
- `core/vocals.py`：Demucs `--two-stems=vocals` 同时产出 `vocals.wav` / `no_vocals.wav`；人声走现有 16k 单声道转换，伴奏走 44.1k 立体声（先 probe，不满足就用 Windows `momo-media`/`MEDIA.to_wav` 转，转后再次 probe，失败则整个任务失败，不发布半套）。
  - 现有 Windows 的 `MEDIA` 调用与错误码映射（`cancelled` / `timeout` / `decode_failed` 等）保留；伴奏校验超时必须保留 `timeout` 码。
  - 不做与原曲的时长容差校验。
- 新缓存 schema 2：`cache_generation` 版本化文件名 `vocals-<gen>.wav` / `accompaniment-<gen>.wav` + `meta.json` 唯一提交点；`files` 清单白名单；meta 读改写 / `last_used` / publish / cleanup 共用缓存锁并做 CAS；发布失败或取消时删本次 generation 文件、旧缓存不变。
- 旧缓存（无 `schema` / 固定名 `vocals.wav`）不读取、不迁移、不主动删除，按 legacy 留在磁盘、计入容量；启动清理只删新格式孤儿 generation（即使 uid 在曲库中），旧格式与 legacy 固定名不动；清理与 vocals 任务入队/启动互斥。
- `config/defaults.json`：`vocals.max_bytes` 2GB → 8GB（`8589934592`）；`core/vocals.py` 内 fallback 默认值同步。LRU 语义沿用（先淘汰不在库内的，再按 last_used 淘汰）。
- `VOC.status(uid)` / `ensure`：只有 schema 2 且文件完整才 `done`；`has_accompaniment` 字段；`service/song.py` 透传新字段（Windows 的 `song.py` 与 1.6.21 一致，可直接随之返回）。
- 能力状态：`VOC.model_prefetch_status()` 增加 `available` / `reason` / `modelState`（mac 实现形式）；`/api/vocals/model` 不经由 import demucs/torch。
- Windows 特殊点：`vocals.py` 在 Windows 是分叉实现（模型预取 + 环境变量 + `_model_cached` + MF 媒体），要保留这些并把伴奏逻辑与 mac 的实现对齐；`installed()` 在 Windows 已有，兼容外部 Demucs（thin 移除后保留同样能力探测）。

**验收**：`tests/test_win_vocals_media.py`、`test_vocals*.py` 扩展/新增 schema 2、原子发布、路径逃逸、损坏 meta、孤儿清理、并发锁、8GB LRU、44.1k 校验失败整单失败、legacy 不读不删；`tests/test_vocals_demucs_command.py`（mac 新增，可移植）。

**完成证据（2026-12-26）**：W-19 focused Python set 45 tests，44 passed / 1 skipped（POSIX child-process-group case；Windows Job Object/tree behavior has its own coverage）；`test_vocals_cache_schema2.py` 13/13 passed，包括新增的 8 GiB fallback 与“不在库内优先淘汰”断言。完整 Python suite 781 passed / 27 skipped，`pyflakes`、`check_arch.py`、`check_js.py` 通过；当前 Windows native `momo-media` dual-stem integration test 实际运行通过。

**闭环复核补充（2026-12-26）**：W-19 schema-2 只发布 generation 文件而 waveform job 仍指向 legacy 固定名的断点已修正；`service/jobs.py::wave_request()` 改为从 `VOC.cache_files(uid)` 取 vocals generation stem，并补齐有缓存选择与缺缓存回退测试。具体审计记录见 [functional closure audit](windows-functional-closure-audit.md)。

### W-20（P0）只播伴奏：音频地址与 native 桥

- 新增 `src/momo_player/service/audio_source.py`（mac 新文件，平台无关：`parse_source_query` / `resolve_audio` / `resolve_audio_url`）。
- `http/routes.py::_get_audio`：支持 `/audio/<uid>?source=accompaniment`；query 严格校验（空 query 或单个 `source=mix|accompaniment`；重复/额外/空值/未知值 → 400；缓存不可用/非法 meta/缺文件 → 404）；保留 Range / HEAD / Content-Type。
- `service/native_audio.py::_resolve` 调用 `audio_source.resolve_audio_url`，与 HTTP 共用同一校验。Windows 的 native bridge 保留本地 helper 协议。
- 原生 helper 协议不变（mac 也未改 native；Windows 的 `momo-audio.exe` 不需要改代码，但要实测 44.1k 立体声 WAV 的 load / seek / loop / transform）。
- `/api/vocals/model` 能力字段随 W-19 一起提供。

**验收**：`tests/test_player_http.py`、`test_native_audio.py` 扩展；真实 helper smoke 加 44.1k stereo accompaniment 文件。

**完成证据（2026-12-26）**：HTTP/native focused set 60 tests，59 passed / 1 skipped (opt-in real-device smoke); the real `momo-audio.exe` smoke then passed with `MOMO_TEST_AUDIO_DEVICE=1`, loading a generated 44.1 kHz stereo WAV and exercising seek, transform, loop, clear-loop, and quit without starting playback. The smoke stays opt-in because some Windows hosts have no usable output device. Full Python suite: 783 passed / 28 skipped; `pyflakes`, `check_arch.py`, and `check_js.py` passed.

### W-21（P0）只播伴奏：按钮 / 任务联动 / 快捷键 K

参考：mac 实施文档 §5、§9；mac 代码 `static/player.html`（+1，`.pickpair` 加 `#accompaniment`）、`playback/player.js`、`playback/transport-events.js`、`playback/player-view.js`、`vocals.js`、`app.js`、`shortcuts.js`、`player.css`。

状态与交互（按 mac 文档，不要自行发明）：
- 三态文案 `伴奏：关 / 开 / 不可用`；按钮在底部控制条原调左边；是对正在播放的歌操作，无播放曲时禁用，暂停时可操作；默认关，切歌回关，重启回关。
- 触发入口：进入 LRC 编辑（遵守 `auto_start`）或点按钮（显式触发，不受 `auto_start=false` 限制）。
- 开且无有效伴奏缓存：按钮立刻"开"，启动/复用同 uid 的 `vocals` job（不新增 job kind、不重复启 Demucs），toast `人声分离中，完成后自动开启伴奏`；音频继续放原曲。
- 完成时仅当"按钮开 + 同一首正在播放 + 当前是原曲 + 可用伴奏缓存 + jobId/intentSeq 仍有效"才切伴奏；否则只写缓存/不切。
- `canceling` 时点击"关→开"：按钮立刻"开"，toast `人声分离正在取消，完成后自动重新开始`，等 canceled 终态后自动重启一次；再次取消/失败不再自动重试；用户主动取消且按钮原为开 → 回关、不自动重试、不弹 toast。
- 纯音乐 / 无 Demucs / 失败：不可用或回关，不弹 toast；可用性只信后端 `available` / `reason`，前端不自行判断。
- 正在播伴奏且能力变为 unavailable：仍允许关闭，只禁止开启。
- 与顶部 vocals 任务状态同步，`app.js` 注入窄端口（`getState` / `refreshState` / `request` / `retryModelProbe`）；`shortcuts.js` 加应用内 `K`（修饰键/自动重复规则按 mac 1.6.30 之后版本），帮助面板文案同步。
- 960px 最小窗口下播放栏控件换到第三行（避免重叠）。

**Windows 合并点**：`vocals.js` / `app.js` 含 Windows 的 W-06（完成即按 UID 重读 `/api/song` + LRC 波形刷新），要在 mac 版本基础上保留；`player-view.js` / `player.css` / `player.html` 有 Windows 的 `modelchip` 等差异。

**验收**：mac 新增的 `tests/source_switch.test.cjs`、`player_controller_integration.test.cjs`、`transport_events.test.cjs`、`view_workflows.test.cjs`、`shortcuts.test.cjs` 全部移植；Windows `tests/vocals_ui.test.cjs`、`test_vocals_frontend.py` 扩展按钮/联动/toast 场景。

**完成证据（2026-12-26）**：W-21 Node acceptance set (source switch, player/controller integration, transport, view workflows, shortcuts, vocals UI) 37/37 passed. Added explicit regressions for `auto_start=false` (implicit start blocked, explicit accompaniment request starts), one-shot retry of a canceled-but-not-user-canceled job, stale job-ID rejection, user-cancel no retry, and allowing accompaniment to be turned off after backend capability becomes unavailable. Existing W-06 same-UID authoritative refresh remains covered.

**闭环复核补充（2026-12-26）**：`/api/vocals/model` 重叠探测现在以 probe sequence 丢弃旧响应；回归覆盖新成功后迟到旧失败不再覆盖状态。显式设置的 `MOMO_DEMUCS` 在 full frozen 包也优先于 bundled entry point；未显式设置时原 bundled/module fallback 顺序保持。审计细节及环境边界见 [functional closure audit](windows-functional-closure-audit.md)。

### W-22（P0）播放层意图与切源事务 + Views 收口

参考：mac `docs/audits/只播伴奏第六轮审计-2026-12-24.md`、`第七轮审计`、`docs/reference/player-state.md`；CHANGELOG 1.7.0 / 1.7.1 / 1.7.2 / 1.7.3。

**现状**：Windows 的 `static/playback/{controller,player,native-audio,transport-events,source-switch}.js`、`static/editor/view.js`、`static/lyrics/document.js`、`static/workflows.js` 经统一换行符后与 macOS 1.7.4 一致；`player-view.js`、`vocals.js`、`app.js`、`waveform.js`、`shortcuts.js`、`player.html/css` 保留 Windows 专项或需逐项合并的差异。W-22 复核发现并修复 composition 根缺口：shortcuts/waveform 使用未注入的 `seekSong` 而生产 app 提供 `seekPlayback`，以及 view workflow 未挂接 `beforeViewChange`；lyrics document 的 `refreshPlayingTimeline` 注入原已存在。保留 Windows W-06 同 UID refresh、picker/import/lifecycle 与 player-view 的 value-menu sizing。

要移植的行为（来自 mac 1.7.x changelog）：
- `PlaybackIntent`（revision 只由用户操作递增）+ `EffectivePosition` 绑定 `sourceGeneration`；新歌加载使旧 generation 失效。
- 切源事务：`source-switch.js`（mac 新文件）+ `transactionToken`；快速二次切源继承未完成意图、旧 token 立即失效；latest-wins + **fail-closed**（失败暂停、清空 source、撤销开启意图，**不回滚旧 URL**）；`activeSource` / `accompaniment` 在释放 pending 前同步提交；coalesced reconcile 收敛不再有轮次上限；同 URL native retry；`applyLatest` 按新引擎状态恢复 rate/key；音量走稳定 `applyVolume` 端口（保留 user intent → snapshot 顺序与 ended 兜底）。
- 所有 seek 走 `player.seekPlayback`（±10s、波形步进、拖条、上/下一句、切源中相对定位用 `playbackContext` 最新有效位置/时长）。
- 单句循环区间由当前播放位置所在句派生；开启循环时 seek 重建区间、关闭时只定位；播放 A 查看 B 时关循环不切页不跳回、开循环回 A；播放歌曲时间线按 uid 缓存，查看别的歌用播放歌的行与 offset；离开播放歌曲视图前 flush 再刷新时间线；offset/metadata/文档替换都触发 loop reconcile；未知时长保留 loop 意图，metadata 到达重建；duration 绑定 generation。
- 同歌重载/重新开始：保持伴奏、key、speed，不保持单句循环；自动恢复速度/key 失败 toast 一次并回滚 UI/引擎；音频预加载失败后"开始"不再 seek/play。
- `waveform.syncSource`：进入 LRC 与伴奏状态变化统一触发重载；`waveform.clear()` 作废在途请求（退出 LRC 后旧音源波形不回写）；移除 vocals 完成后的直接 `loadWave(true)`；`#offchip` 重置 offset 走 waveform offset owner（重绘波形/ticks/高亮/保存）。
- 文档加载 token：`/api/song` 的 vocals 状态校验文档加载 token，旧 payload 不覆盖新的任务/刷新结果；`ended` 回调校验 `sourceGeneration` 与 `audio.src`；修复 metadata/durationchange 监听器引用未定义 `player`；native `_emit` 不再同时走监听器与 `onloadedmetadata`（mac 该修复落在 `native-audio.js`，Windows 同文件直接移植）。
- 修 `native-audio.js` 的 `applyVolume` / `retry` / `key` getter 等（mac 新增 38 行，平台无关）。

**完成证据（2026-12-26）**：新增 Shift+Arrow 与 waveform click/step `seekPlayback` regressions、app production-composition assertions，及真实 native helper 44.1 kHz silent WAV play → second-source load → pause smoke；该 helper 还覆盖 seek/transform/loop/clear-loop/quit。W-22 的 10 个重点 Node 文件包含在完整串行 **260/260 passed** 中；全量 Python **784 passed / 28 skipped**，`pyflakes`、`check_arch.py`、`check_js.py` 通过。真实 helper 测试需 `MOMO_TEST_AUDIO_DEVICE=1`，未输出可听节目素材。

### W-23（P1）媒体后端收口 native-only

mac 1.6.30 已删除 `MOMO_MEDIA_BACKEND=auto|ffmpeg` 与 `MOMO_FFMPEG`；Windows 需要同样收口：
- `core/media.py`：删 `external` 分支、`to_wav_external`、`to_mono_16k_external`、`external_ffmpeg` 相关逻辑；`_run_wav` 签名去掉 `external`。
- `core/tools.py`：`selected_media_backend()` 只接受 `native`（其他值报 `MOMO_MEDIA_BACKEND only supports native; ffmpeg and auto are not supported`）；`missing_tools()` 只检查 `momo-media` 与 demucs；`find_tool('ffmpeg')` 的特殊路径一起清掉（检查是否还被引用）。
- `core/waveform.py`：删除 ffmpeg 回退/自动回退；只走 `MEDIA.start_pcm`；`ffmpeg_missing` 错误码保留语义需对照 mac 是否已删。
- `service/jobs.py`：创建 `waveform`/`vocals` job 前先校验 backend，非法值不建任务、不写半成品缓存（mac 在 `start`/任务校验处加，Windows 的 `jobs.py` 是分叉文件）。
- `config/defaults.json` 里 `MOMO_MEDIA_BACKEND` 相关说明（若有）删除。
- 文档同步已完成：`docs/windows-environment.md` 明确只支持 native；`docs/implementation/windows-01-native-media.md`、`windows-03-release-gates.md` 与 `packaging/README-Windows.txt` 均按 Windows native-only 约束说明，`MOMO_FFMPEG` 不再作为 app 配置入口。
- 测试：`tests/test_media_backend.py`、`tests/test_media.py`、`tests/test_win_media_formats.py`、`tests/test_win_vocals_media.py` 等中 auto/ffmpeg 用例改为断言拒绝；`web.py` 的工具缺失提示文案同步（mac 1.7.4 的写法）。

**完成证据（2026-12-26）**：W-23 focused set **28/28 passed**，覆盖 default/native-only、legacy auto/ffmpeg 拒绝、frozen `exe_dir/native` 与 source `dist/native` helper 发现、invalid-backend 页面 warning 不误报 `momo-media`、Windows Media Foundation 格式矩阵与 vocals 转码、CI 无 `MOMO_FFMPEG`。全量 Python **787 passed / 28 skipped**，Node **260/260 passed**，`pyflakes`、`check_arch.py`、`check_js.py` 通过。

### W-24（P1）桌面生命周期拆分

mac 1.6.22 把 `momo_uta_app/__main__.py`（-392）拆为：
- `api.py`（桌面桥 `Api`，mac 114 行）
- `quit.py`（退出握手状态机 `_wait_for_shutdown` 等，mac 132 行）
- `window.py`（窗口创建/页面缩放/关闭重开，mac 73 行）
- `lifecycle.py`（启动清理、资源持有、主循环编排，mac 205 行）
- `__main__.py` 只留 CLI + `--momo-demucs` 入口 + 错误弹窗（mac 57 行），并兼容导出旧的私有名（`__all__` 保留 `_acquire_instance_lock` / `_already_running` / `_set_windows_app_id` / `_wait_for_shutdown` / `_run_app` / `_run_demucs` / `_show_startup_error` / `main`）。

Windows 的 `__main__.py` 626 行，另有 Windows 专有内容：tray、全局热键、`Api.open_data_dir` 等 Windows 分支、MOTW `_strip_zone_identifiers`、`_check_windows_clr`、`_show_startup_error`（MessageBox）、启动 smoke 需要的 `--demo`。拆分时：
- 以 mac 1.7.4 的四个模块为骨架，Windows 专有实现放进对应模块（窗口 WinForms/托盘/热键放 `window.py`/`lifecycle.py`；`Api` 的 Windows 对话框/打开数据目录放 `api.py`）；
- 保持所有旧私有函数名可导入（测试与 `momo_uta_app` 外部代码可能引用）；
- 启动清理次序（单实例锁 → MOTW → 日志 → 同步 data/cache prep → CLR 预检 → HTTP server → 模型预取 → 窗口）不能乱；pythonnet/.NET 不可用要在打开服务或启动下载前失败，参考 `windows-16-prepush-findings.md` 的修复历史；
- 移植 mac 新增的 `tests/test_app_lifecycle.py`、`test_desktop_api.py`、`test_quit_coordinator.py`（平台分支按 Windows 写）。

**拆分初验历史（2026-12-26）**：恢复旧 `momo_uta_app.__main__._set_windows_app_id` 导出；当时的 W-24 focused desktop/lifecycle/Windows adapter set 为 **41/41 passed**，全量 Python **790/28**、Node **260/260**，静态检查通过。  
**闭环复核修复**：纠正初验后发现的回归，将 `_check_windows_clr()` 放到 `make_server()` 和 `VOC.start_model_prefetch()` 之前；CLR 注入失败测试证明两者均不会运行。`test_app_lifecycle.py`、`test_win_launch_compat.py`、workflow/build/release focused set **49/49 passed**；最终全量 Python **826/28**，Node **333/333**，静态检查通过。Tray、global hotkeys、dialogs、`--demo` / `--momo-demucs` 与既有 Windows 模块保持不变。

### W-25（P1）`importing.py` 拆分

mac 1.6.22 把 `import_paths` 拆为收集 / 候选图 / 配对 / 选择 / 提交 / 汇总 阶段 + 内部 DTO；`core/importing.py` +555/-296；新增 `tests/test_importing_contract.py`；方案见 mac `docs/implementation/大函数拆分与异常收窄实施方案-2026-12-16.md`（Round 1）。
- Windows 的 `importing.py` 与 mac 1.6.21 有 +39/-19 差异（Windows 的路径/导入适配），**不能整文件覆盖**；按 mac 的结构重构并保留 Windows 差异。
- 行为不变：部分失败语义、重复路径、导入事务、Windows 路径大小写/长路径处理要补测试；另将候选歌词解码改为 UTF-8-SIG strict，损坏字节不再被静默丢弃并导致改写后的文本被导入，宁可标记候选失败并保留原权威歌词（比 macOS 当前 `errors=ignore` 更保守，属于数据保全 hardening）。

**完成证据（2026-12-26）**：新增 public `import_paths` case-collision 失败 DTO + 原有权威歌词字节不变测试，以及含无效 UTF-8 byte 的 candidate 不覆盖现有文档测试；有效 BOM 仍通过，>260 字符路径导入与 library scan 通过。W-25 focused import/path set **68/68 passed**。结构与 Windows case-fold/identity 冲突处理保留。

### W-26（P2）`except Exception` 收窄

mac 1.6.22 将 `except Exception` 从 132 处降到 96 处，逐点分类见 mac `docs/implementation/异常收窄审计清单-2026-12-16.md`（Round 3）。Windows 侧：
- 按清单在同名/同语义位置收窄（`annotation_cache`、`diag`、`fingerprint`、`library`、`library_index`、`lrc_files`、`lyrics/*`、`momo_yomi/*`、`routes` 等，共约 10 个小改文件，见附录 port/merge 组）；
- Windows 自有宽异常（webview 启动包装、启动弹窗、托盘/热键、native helper 进程管理、MOTW 清理、状态根引导）保留并写清分类理由；
- 不追求和 mac 数字对齐；验收以 `pyflakes` + `check_arch` + 全量测试为准。

**完成证据（2026-12-26）**：发现并修正 POST JSON decoder 的过宽 catch（仅捕获 `UnicodeError` / `ValueError` / `TypeError`）；坏 JSON 与无效 UTF-8 仍返回 400，模拟无关 `RuntimeError` 则进入既有 POST 500 边界。覆盖 exception boundaries、library/LRC/import transactions 与 Windows lifecycle integrations 的 focused set **363/363 passed**；全量 Python **794 passed / 28 skipped**；`pyflakes`、`check_arch.py`、`check_js.py` 通过。Windows startup/tray/hotkey/MOTW/native-helper 的平台边界保持不变。

### W-27（P1）Windows 发布校验：demo 资产 / demucs 导入门禁 / torchaudio

mac 1.7.1 发现冻结包缺 `demo_driver.js`，1.7.0 加 `--momo-demucs --help` 导入门禁。Windows 核对结果：
- **历史缺漏已修复**：Windows 曾漏打包 `demo_driver.js`；`packaging/windows.spec` 现将 `src/momo_uta_app/demo_driver.js` 放入 `momo_uta_app`，`scripts/check_release_windows.py` 同时校验 onedir tree 与 ZIP 内 `_internal/momo_uta_app/demo_driver.js`，缺失时拒绝发布。
- full-validation 工作流增加 `momo-uta-full.exe --momo-demucs --help` 导入门禁步骤（同时可测试 pythonnet 加载前的导入路径）。
- `strip_torchaudio_ffmpeg.py`（mac x86_64 full 专用，删除 `torchaudio.lib._torchaudio_ffmpeg` / `libtorchaudio_ffmpeg` 动态扩展，保留纯 Python `ffmpeg_utils.py` 兼容模块）：Windows full 当前实测没有 FFmpeg 二进制（只有 `torchaudio/_backend/ffmpeg.py`），**暂不需要引入**；但要在 `windows.spec` 的 excludes 加上这两个模块名做防御（对应 mac spec 的 excludes 行），并在换 torch/torchaudio 版本时复查 `check_release_windows.py` 的 FFmpeg denylist 与兼容模块允许规则。
- `/api/vocals/model` 不导入 demucs/torch：Windows 现状已满足，W-19 改动时不要破坏（加测试断言）。

### W-28（P2）发布守卫（拒绝重复发布 / 草稿只告警）

mac 1.7.1~1.7.3 的 tag/release 预检已按 Windows 手动 ZIP 流程实现为 `scripts/guard_release_windows.py`：
- 创建/发布前仅接受 `v<semver>-win` tag；用只读 `git ls-remote` 检查 tag，再校验 GitHub `full_name`、`visibility`、`private`，并分页扫描 release 列表；已有同 tag draft/published release 一律拒绝。
- GitHub auth/API/404、仓库身份或可见性不明确、release payload 错误均 fail closed；`Link: rel=next` 仅允许 HTTPS `api.github.com`；无 tag 或 `untagged-*` draft 仅告警，不删除/修改远端状态。
- Git 与 GitHub API 请求仅只读（`remote get-url` / `ls-remote` / HTTP GET）；Windows 继续人工发布 ZIP，不新增 release workflow；不照搬 macOS 的“删 ZIP 构建 / clean_dist 删除所有 ZIP”。
- release guard 和 GitHub API 交互通过 mock 验证；本轮不触碰远端 tag/release。

**完成证据（2026-12-26）**：仅接受 `vN.N.N-win`；未认证、远端 tag 冲突、existing draft/published、仓库 identity/visibility 不完整、API error/404、坏 payload 均拒绝；missing/`untagged-*` draft 告警但不阻塞；分页外站 URL 在带 bearer token 的请求前被拒绝。验证 API 是 Bearer-authenticated GET，git tag check 仅 `ls-remote`。W-28 guard focused **16/16**；W-27/28 package + Demucs + native policy combined **55/55**。没有执行真实 GitHub/远端 release 操作。

### W-29（P1）已实施：移除 thin，只保留 full + 版本号 1.7.0

**决定（2026-12-26，已实施）**：Windows 跟 macOS 1.7.0 一样移除 thin 变体，只构建 full x64 ZIP。macOS/Windows 1.6.22 已发布的历史资产与 tag 保留，不重建、不移动、不删除。

**已实施范围**：
- `packaging/build.ps1`：只接受/默认 `full`；每次构建均验证 CPU Torch/Demucs 依赖，metadata 固定为 full。
- `packaging/windows.spec`：`MOMO_VARIANT` 只允许 full；删除 thin 的 exclusions 分支。
- `packaging/build.ps1` 成功构建后自动清理 `dist\win64` 中以前版本的 ZIP/checksum、`SHA256SUMS.txt` 与旧变体目录（保留本次产物、`VERSIONS.txt` 与当前变体目录）；`packaging/clean-dist.ps1` 清理全部生成包输出（所有版本/变体的 ZIP、checksum、`VERSIONS.txt`、解压目录），`-ArchivesOnly` 只清文件、`-WhatIf` 预演。
- `scripts/check_release_windows.py`：只校验 full tree/ZIP 与 Torch/Demucs metadata；功能闭环审计追加校验当前版本 checksum sidecar 的 SHA-256 + archive name，并验证 `VERSIONS.txt` version/variant/archive binding，按 1 MiB chunk 流式 hashing。
- `.github/workflows/windows.yml`：常规 full job 安装 CPU Torch/Demucs、构建/校验并上传 full artifact；full-validation 保留离线模型 smoke，artifact 名称与常规 job 区分；常规 job timeout 增至 90 分钟。
- README、Windows 环境/发布文档、测试更新为 full-only；历史 1.6.22 发布事实保留。
- `pyproject.toml`、`src/momo_player/version.py` 与 CHANGELOG 已同步为版本 1.7.0（2026-12-28 发布）。
- 外部 Demucs（`MOMO_DEMUCS`）能力仍保留；`MOMO_MEDIA_BACKEND` native-only 规则不变。

**验证边界**：当前 packaging/cleanup/version focused **41/41**，全量 Python **Ran 826 tests，OK（skipped=28）**，Node **333/333**，pyflakes、architecture 与 check_js 通过。此前隔离目录中的 full PyInstaller build 成功，打包包含 `demo_driver.js`，冻结 exe 的 `--momo-demucs --help` 与 full GUI 全新状态启动通过；但未在干净提交上重建正式 release tree/ZIP、未跑 hosted `full-validation`。发布前仍需完成模型热缓存 smoke、GUI/MOTW 与目标 Windows 环境验收。

**完成证据（2026-12-26，闭环审计后复核）**：full-only builder/spec/checker/workflow/clean-dist contract 与 version tests **41/41**；完整 Python **Ran 826 tests，OK（skipped=28）**。checker 现在覆盖 ZIP checksum 与 `VERSIONS.txt` 版本/variant/archive binding，并校验 40 位 commit 与干净工作树。`clean-dist.ps1` 从 `pyproject.toml` 取版本，仅 target 当前 full app、ZIP 与 checksum，保留旧版本 checksum/ZIP、`VERSIONS.txt`、native helpers、build、model cache 和 user state。没有执行 clean-dist 实际删除或 hosted full-validation/正式发布。

**版本号**：下一 Windows 发布版本已写为 **1.7.0**（独立于 macOS 1.7.4）。只发布 `momo_uta-1.7.0-win-x64-full.zip`、checksums 与 `VERSIONS.txt`；不得覆盖 1.6.22 历史资产。

### W-30（P2）已完成：共享小修逐文件合入

逐文件审计附录清单后，W-19～W-29 已覆盖其余可共用改动；唯一可靠遗漏是 W-23 清单要求的 invalid media backend 启动提示：
- `src/momo_player/core/tools.py::missing_tools()` 现在校验 `selected_media_backend()`，非法 `MOMO_MEDIA_BACKEND` 报告 `media_backend`。
- `src/momo_player/web.py::page()` 显示 Windows native-only 专项提示，并保留 `window.__MOMO_VERSION`（Windows `app.js` 仍消费该值）；helper 与 Demucs 提示也明确 Windows full/external-command 语义。
- 回归测试覆盖 missing-tools 状态、页面提示及版本注入；当前 `test_media_backend` + `test_version` focused **14/14**。W-30 初次合入后的历史全量为 773/27；后续 bug 审计后的最终全量为 Python **Ran 826 tests，OK（skipped=28）**，Node **333/333**，pyflakes/check_arch/check_js 通过。其他 W-30 清单中与播放/存储/异常收窄相关差异均由前序 W 项处理。macOS Carbon hotkey 实现属平台专有，不移植。

### W-31（持续）测试移植与基线

macOS 1.7.4 参考基线：753 Python（skipped=1）/ 312 Node。Windows 旧复核（2026-12-26）：709 Python（skipped=26）/ 221 Node；2026-12-22 发布快照曾为 713 Python（skipped=26），均保留作历史凭据。当前复核：Python **Ran 826 tests，OK（skipped=28）**，pyflakes、`check_arch.py`、`check_js.py` 通过；20 个 Node 测试文件通过 `node --experimental-vm-modules --test`，**333/333 passed**。完整 LRC 套件通过；此前挂起由测试 fixture 未消费启动时 `/api/vocals/model` probe、错把 probe promise 当歌曲响应造成，现已用即时 idle 模型状态 stub 修正。
- 五个 Node 测试文件均已存在并运行验证：`player_controller_integration.test.cjs`、`shortcuts.test.cjs`、`source_switch.test.cjs`、`transport_events.test.cjs`、`view_workflows.test.cjs`。本轮补强 shortcuts 重复键/修饰键/焦点规则、播放控制器 loop ownership、player accompaniment preflight 的 playing UID、W-06 同 UID authoritative song refresh，以及 waveform source-keyed cache / in-flight source supersession / clear invalidation。
- Python W-31 增补覆盖 app startup/window/server cleanup 与 frozen Demucs external/module fallback；Windows 的 release guard 断言由 `test_release_windows.py` 承担。`test_strip_torchaudio_ffmpeg.py` 属 macOS 的 FFmpeg stripping，不在 Windows native-only 后端移植；Carbon/global hotkeys 也属 macOS 平台专有。
- `shutdown_workflow.test.cjs` 已改为验证 Windows 前端负责 LRC draft flush / open-state save；native audio stop acknowledgement 由 Windows quit coordinator 与 Python lifecycle 负责，相关断言见 `test_quit_coordinator.py` / `test_app_lifecycle.py`。
- LRC 集成 fixture 的启动模型探测顺序已修复；已移植 mac 1.7.4 的 player_view / vocals_frontend / playback_time / audio_engine / lrc_editor 测试，并补 waveform applyOffset（非自身播放不高亮、无歌曲不保存）与 editor refreshPlayingTimeline 端口的回归断言。当前本地 Node 全基线通过不代表 hosted full-validation、GUI/MOTW 或目标设备验收通过。
- Windows 历史发布凭据（2026-12-22，非当前基线）：`Ran 713 tests; OK (skipped=26)`；Node 221/221；`check_arch` / `check_js` / pyflakes 通过；本机 frozen 包 GUI 基线/MOTW/缺 dll 三态 smoke 通过（当时用 1.6.22 thin 包；thin 移除后需用 full 包复测）。

### W-32（持续）文档与目录惯例

- 每轮跟上 macOS 时新建 `docs/<macOS 版本>/windows-todo.md`，历史清单保留不删；`docs/windows-todo.md` 只维护当前基线与总索引，头部指向最新一轮目录。
- macOS 共有的 `architecture` / `契约` / `reference/*` 文档不复制进 Windows 仓库（mac 仓库维护）；只把 Windows 差异落到 `docs/windows-*.md`、`docs/implementation/windows-*.md`、`docs/historical/windows-*.md`。
- 本轮 W-28～W-31 变更分别记入 Windows release gate / 1.7.4 todo / root index；版本证据、测试基线、未运行 hosted/full-validation/目标 GUI 的边界已同步，未修改或搬迁用户数据及历史发布资产。
- 本轮涉及的 macOS 文档：`docs/implementation/只播伴奏实施方案-2026-12-23.md`、`docs/audits/只播伴奏{第三~七轮}审计*.md`、`docs/implementation/大函数拆分与异常收窄实施方案-2026-12-16.md`、`docs/implementation/异常收窄审计清单-2026-12-16.md`、`docs/release/桃歌1.6.30~1.7.4发布记录*.md`、`docs/reference/{vocals-jobs,cache,http-api,media,player-state,audio,development,packaging,jobs,library}.md`、`docs/architecture.md`、`docs/契约.md`。实现时按需查阅，不改写 mac 原文。

## 3. 附录：macOS 1.6.21 → 1.7.4 源码对照（Windows 侧状态）

状态定义：**直接移植** = Windows 文件与 mac 1.6.21 在统一换行符后内容一致，可按 mac 1.7.4 的版本整体替换；**三方合并** = Windows 已有分叉改动，需保留后再合入 mac 的 1.6.21→1.7.4 diff；**新增** = Windows 还没有这个文件（mac 1.7.4 新文件）。

### 3.1 直接移植（17 个，src）

```text
src/momo_player/core/annotation_cache.py
src/momo_player/core/diag.py
src/momo_player/core/fingerprint.py
src/momo_player/core/lrc_doc.py
src/momo_player/core/lyric_rows.py
src/momo_player/core/lyrics/audio.py
src/momo_player/http/routes.py
src/momo_player/static/editor/view.js
src/momo_player/static/lyrics/document.js
src/momo_player/static/playback/controller.js
src/momo_player/static/playback/native-audio.js
src/momo_player/static/playback/player.js
src/momo_player/static/playback/transport-events.js
src/momo_player/static/shortcuts.js
src/momo_uta_app/demo.py
src/momo_uta_app/hotkeys.py
src/momo_yomi/annotate.py
```

### 3.2 三方合并（26 个，src + config）

```text
config/defaults.json
src/momo_player/core/fsio.py
src/momo_player/core/importing.py
src/momo_player/core/library.py
src/momo_player/core/library_index.py
src/momo_player/core/lrc_files.py
src/momo_player/core/lyrics/cache.py
src/momo_player/core/lyrics/text.py
src/momo_player/core/media.py
src/momo_player/core/tools.py
src/momo_player/core/vocals.py
src/momo_player/core/waveform.py
src/momo_player/service/jobs.py
src/momo_player/service/native_audio.py
src/momo_player/static/app.js
src/momo_player/static/playback/player-view.js
src/momo_player/static/player.css
src/momo_player/static/player.html
src/momo_player/static/vocals.js
src/momo_player/static/waveform.js
src/momo_player/static/workflows.js
src/momo_player/version.py
src/momo_player/web.py
src/momo_uta_app/__main__.py
src/momo_uta_app/logsetup.py
src/momo_yomi/config.py
```

### 3.3 新增（6 个，src）

```text
src/momo_player/service/audio_source.py
src/momo_player/static/playback/source-switch.js
src/momo_uta_app/api.py
src/momo_uta_app/lifecycle.py
src/momo_uta_app/quit.py
src/momo_uta_app/window.py
```

### 3.4 明确不做 / 不适用

| macOS 改动 | 原因 |
|---|---|
| `scripts/run_zoom.py`、`make app-zoom`（1.6.22） | macOS 宣传截图用的 1.25× 缩放入口，仅 macOS 开发环境 |
| 官网 `momo_uta_official` 改动（1.6.22 起） | 官网在 mac 仓库维护；Windows 不另做 |
| `MOMO_PACKAGE_FORMAT` 只接受 app/dmg；删除 `scripts/fix_zip_unicode.py` | macOS 打包格式变化；Windows 发 ZIP，不跟（thin 移除本身已决定跟进，见 W-29） |
| `clean_dist.py` 无条件删除 dist 下所有 ZIP；`check-release` 删 ZIP 分支（1.7.2/1.7.3） | Windows 产物就是 ZIP，对应逻辑不能照搬；Windows 用 `packaging/clean-dist.ps1` 与 `scripts/check_release_windows.py` |
| Demucs 4.0.1 x86_64 跳过 HF 预取、arm64 打包 demucs 元数据；Rosetta 相关 | Windows 是 demucs 4.1.0 通用 wheel + HF 预取，已有该能力 |
| `strip_torchaudio_ffmpeg.py` 脚本本身 | Windows 当前 full 无 torchaudio FFmpeg 二进制（只需 spec excludes 防御与换版本复查，见 W-27） |
| macOS AppKit 的关闭/重开行为、`NSAlert` 等 | 平台专属；拆分时保留 Windows 的托盘/窗口行为 |

## 4. 验证与发布守则（沿用 Windows 现行流程）

1. 每个 W 项合入后跑：`python scripts/check_arch.py`、`python scripts/check_js.py`、`python -m pyflakes src scripts tests`、`python -m unittest discover -s tests`、`node --experimental-vm-modules --test tests/*.test.cjs`。
2. 涉及启动/打包的改动再跑本机 frozen 包冒烟（全新解压 + 干净 PATH/空状态 + MOTW 三态），见 `docs/windows-16-prepush-findings.md` 与 `docs/windows-environment.md`。
3. 发版走 Windows 现行链路：push main → full-only CI（先构建 native helper，再全量测试、构建/校验 full 包）→ `workflow_dispatch` full_validation → 下载产物校验（SHA/无 FFmpeg/无权重/`BUILD-INFO` 版本与 commit）→ 仅发布 `momo_uta-<ver>-win-x64-full.zip` + `momo_uta-<ver>-checksums.txt` + `VERSIONS.txt`，tag 与 HEAD 一致。
4. 发布前实时核验远端 tag/release 状态，不覆盖已发布 tag（W-28 的守卫原则）。
