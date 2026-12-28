# Changelog

## [1.7.0] - 2026-12-28

### 与 macOS 1.7.4 对齐

- **只播伴奏**：人声分离同时产出 16k 单声道人声与 44.1k 立体声伴奏；缓存升级为 `cache_generation` 版本化文件（schema 2，`meta.json` 唯一提交点、原子发布、锁内 CAS），容量上限 2GB → 8GB（LRU + 启动孤儿清理），旧格式缓存不读取、不迁移。
- 新增 `/audio/<uid>?source=accompaniment` 音频地址与严格 source 校验，HTTP 与 native 音频桥共用同一解析器；`/api/vocals/model` 增加 `available` / `reason` 能力状态。
- 播放栏新增伴奏按钮（关 / 开 / 不可用三态）与 `K` 快捷键；无缓存时复用或启动 vocals 任务，完成后按 UID / jobId / 意图校验自动切源；取消中再次开启有一次自动重试与两种 toast。
- **播放层重构**：`PlaybackIntent` / `EffectivePosition` / `sourceGeneration` / `transactionToken`；切源事务 latest-wins + fail-closed（失败暂停并清空 source，不回滚旧 URL）；loop 由播放器按当前有效位置与播放歌曲时间线重建；所有 seek 统一走 `seekPlayback`；波形 `syncSource`、`clear()` 作废在途请求、`#offchip` 走 waveform owner；`/api/song` 的 vocals 状态校验文档加载 token。
- **媒体后端 native-only**：`MOMO_MEDIA_BACKEND=auto|ffmpeg` 与 `MOMO_FFMPEG` 不再支持，非法值在创建 waveform / vocals 任务前返回错误；README、THIRD_PARTY_NOTICES 与文档同步。
- 桌面入口拆分为 `api` / `quit` / `window` / `lifecycle`（保留 Windows 托盘、全局热键、MOTW 清理、pythonnet 预检与 CLI 兼容导出）；`importing.py` 按阶段拆分并增加导入契约测试；`except Exception` 收窄。
- **打包与发布**：Windows 只构建 / 校验 / 发布 full x64（移除 thin；1.6.22 已发布的 thin/full 资产与 tag 不变）；冻结包随附 `demo_driver.js` 并校验 demo 资产；`--momo-demucs --help` 作为冻结包 Demucs 导入门禁；新增 `scripts/guard_release_windows.py` 发布前检查（已有同名 tag / Release 拒绝，untagged 历史草稿仅告警）；`check_release_windows.py` 校验 checksum 与 `VERSIONS.txt` 绑定当前 ZIP；`clean-dist` 只清当前版本 full 输出并保留历史版本与 `VERSIONS.txt`。
- 构建/发布门禁补充：`build.ps1` 拒绝脏工作树（`-AllowDirty` 仅本机试包）并把完整 commit 与 `tree` 状态写入元数据，checker 校验干净树且 commit 与当前 HEAD 一致；checker 额外拒绝 `torchaudio`/`torio` FFmpeg 原生扩展；workflow 用 `Start-Process -Wait -PassThru`（经 `packaging/invoke-process.ps1`）读取 `--momo-demucs --help` 的真实退出码；离线 smoke 同时校验 `no_vocals.wav`（44.1 kHz 立体声）；应用内检查更新与 `open_url` 白名单指向 `KronosOceanus/momo_uta_windows`。
- 文档：新增本轮对照清单 `docs/1.7.4/windows-todo.md` 与闭环审计 `docs/1.7.4/windows-functional-closure-audit.md`。

### 验证

- Windows Python suite：**Ran 826 tests，OK（skipped=28）**；Node **333/333**（20 个文件，`--experimental-vm-modules`）；`check_arch` / `check_js` / pyflakes 通过。
- 在本机隔离 full 构建（`build.ps1 -Variant full -SkipNative`，当时尚未加入干净树/commit 校验）后，`check_release_windows.py`、冻结 `--momo-demucs --help` 与 frozen full GUI 全新状态启动（窗口 `桃歌 v1.7.0`）均通过；当前规则要求在干净提交上由 CI 重跑。
- GitHub hosted CI / `full-validation`、冷缓存模型下载、真实声卡与目标 Windows 版本验收尚未执行。

## [1.6.22] - 2026-12-22

### 启动兼容

- 修复从网络下载的 ZIP 解压后（文件带 Zone.Identifier / Mark of the Web）启动报 `Failed to resolve Python.Runtime.Loader.Initialize` 的问题：冻结包启动时自动清理解压目录里的该标记，用户不必再手动“解除封锁”。
- 启动前预检 pythonnet 加载的 .NET Framework 运行时：失败时提示检查 .NET Framework 4.7.2+ 与文件完整性，不再误报为“未安装 WebView2 Runtime”。
- 发布包 README 补充 .NET Framework 4.7.2+ 运行前提和解除封锁说明。

### 验证

- 从发布 ZIP 全新解压、干净 PATH + 空状态启动 GUI：窗口正常显示；给解压后的全部文件写入 `Zone.Identifier`（MOTW）后同样可以启动；删除 `Python.Runtime.dll` 时提示新的 .NET 运行时报错而不是 WebView2 报错。
- Python / Node 全量测试与静态检查见 CI。

## [1.6.21] - 2026-12-15

### 与 macOS 1.6.21 对齐

- 媒体解码切换到 Windows 原生 Media Foundation helper（`momo-audio` / `momo-media`）；thin / full 均不再随包 FFmpeg，波形、probe、人声预处理与播放解码都走原生路径。
- full 不再随包 HTDemucs 权重：首次启动后台预取到应用状态缓存（`%LOCALAPPDATA%\momo uta\data\cache`），首次人声分离共享同一份准备任务；新增 `/api/vocals/model` 模型状态接口与界面提示。
- 资源根与用户状态根分离：开发状态目录为 `%LOCALAPPDATA%\momo uta dev`；覆盖优先级 `MOMO_STATE_HOME` → `MOMO_HOME` → `NIHONCO_HOME`。
- 人声任务完成后按同一 UID 重读权威歌曲状态，LRC 模式下刷新波形，不重载播放源。
- library 内存状态收口到 `LibraryState`；jobs 快照与 media probe 增加类型契约。
- Windows 原生菜单栏移除（WinForms MenuStrip 不跟随深色主题），「关于」并入托盘菜单。
- FLAC 时长优先读取 STREAMINFO；修正短时长/非整秒时长与长文件 load/seek 的时间预算。

### 验证

- 本地：Python `Ran 709 tests; OK (skipped=26)`；Node 221 passed；`check_arch` / `check_js` / pyflakes 通过；Windows Media Foundation 格式矩阵（MP3/AAC/M4A/OGG/FLAC/WAV 与 5.1）probe+pcm+wav 全通过。
- 打包与发布验证见 GitHub Actions（thin / full-validation）。

## [1.6.14] - 2026-12-10

### 人声分离

- Windows full 变体切回 Demucs 4.1.0 与内置 HTDemucs，移除 UMX-HQ 专属运行路径。
- 修复长时间人声分离超过通用 60 秒等待期限后，状态标签不再更新的问题；等待预算现在与人声队列和推理时限一致。

### 验证

- Demucs 切换代码路径的 Windows thin/full 本机构建与包检查通过；full 冻结应用离线 HTDemucs smoke 通过。1.6.14 thin 包由推送后的 CI 构建。
- 人声 UI 回归测试、前端结构检查和 221 项 Node 测试通过。
- full 仅验证，不公开发布；HTDemucs checkpoint 再分发授权仍待审查。

## [1.6.12] - 2026-12-07

### 应用内更新

- 应用菜单 About 下方新增“检查更新…”。
- 读取 GitHub latest Release，比较当前版本并展示更新说明。
- 发现新版本时可打开 GitHub 下载页；不自动下载、不替换应用。

### 发版

- GitHub Release 正文改为从 `CHANGELOG.md` 提取当前版本段，不再使用自动 commit 摘要。
- DMG 生成增加唯一卷名和最多 3 次重试，修复 arm64 full 的 `Resource busy` 瞬时失败。

### 验证

- 605 项 Python、211 项 Node。
- 架构检查、前端检查、pyflakes 和 `git diff --check` 通过。

## [1.6.11] - 2026-12-07

### 应用内更新

- 应用菜单 About 下方新增“检查更新…”。
- 读取 GitHub latest Release，比较当前版本并展示更新说明。
- 发现新版本时可打开 GitHub 下载页；不自动下载、不替换应用。
- 修复 `MomoApp` 桥缺少 `checkUpdate` 导致菜单点击无响应。

### 验证

- 605 项 Python、211 项 Node。
- 架构检查、前端检查、pyflakes 和 `git diff --check` 通过。

## [1.6.10] - 2026-12-06

### 打包

- GitHub Release 只生成和上传 DMG，不再生成 ZIP。
- 本地构建默认只生成 `.app` 和 ZIP，不再生成 DMG；可用 `MOMO_PACKAGE_FORMAT` 显式选择格式。
- `check-release` 按 `MOMO_PACKAGE_FORMAT` 校验对应产物。

### 验证

- 599 项 Python、208 项 Node。
- 架构检查、前端检查、pyflakes 和 `git diff --check` 通过。

## [1.6.9] - 2026-12-06

### 界面

- 窗口标题和页面标题显示应用版本号。

### 验证

- 599 项 Python、208 项 Node。
- 架构检查、前端检查、pyflakes 和 `git diff --check` 通过。

## [1.6.8] - 2026-12-06

### 歌词

- 歌词核心按职责拆分到 `core/lyrics/`，自动与手动匹配共用类型化候选、匹配、来源和缓存模块。
- 手动重新匹配默认只查网易云；QQ 适配器保留为备用路径，页面不提供入口。
- 本地 LRC 改为本批音频与合格 pool 音频统一构图，按 1:1 配对，1:N / N:1 / N:M 判歧义。
- 引入目标版本 baseline 校验、歌词正文快照复用和明确的 pending 语义。
- 修复导入后列表 `has_lyric` 未刷新、来源部分失败被误报为搜索失败的问题。
- 窗口和页面标题显示应用版本号。

### 导入

- 单次导入路径上限从 200 提高到 5000；实际扫描条目上限保持 5000。

### 验证

- 597 项 Python、208 项 Node。
- 架构检查、前端检查、pyflakes 和 `git diff --check` 通过。

## [1.6.7] - 2026-12-02

### 打包

- 增加 GitHub Actions tag 自动发布流程。
- 自动构建 arm64 / x86_64 的 thin / full DMG 和 ZIP。
- GitHub Release 自动上传 4 个 DMG、4 个 ZIP 和 checksums。

### 验证

- 通过 `v1.6.7` tag 实际触发一次自动发布。

## [1.6.6] - 2026-12-02

### 打包

- 新增 DMG，按架构和 thin/full 分别生成：
  `桃歌-<version>-<variant>-<arch>.dmg`。
- DMG 内包含 `桃歌.app` 和 `Applications` 快捷方式。
- 打包完成后自动校验 DMG，zip 与 DMG 都进入 `dist/<arch>/`。
- 增加 Intel x86_64 thin/full 构建链和发布矩阵。

### 验证

- 550 项 Python、204 项 Node。
- 架构检查、前端检查通过。

## [1.6.5] - 2026-12-02

### 歌词缓存

- 统一缓存 key、曲库展示和搜索候选的歌手分隔规则：逗号两侧不带空格，姓名内部空格保留。
- 修复有歌词缓存但没有 nhlrc 的歌，在歌单收起再展开后变成“无词”的问题。
- 前端更新歌词可用状态时同步修改曲库数据，避免重绘后丢失。
- 兼容现有缓存 key，无需重新匹配。

### 验证

- 550 项 Python、204 项 Node。
- 架构检查、前端检查通过。

## [1.6.4] - 2026-12-02

### 播放

- 修复暂停后点击下一句再播放时，高亮先闪到上一句再回到目标句的问题。
- helper 将刚开始播放时可能为负的 render sampleTime 钳制到 0，避免显示时间落到 seek 目标之前。
- 原生音频显示时钟改为平滑 offset 校正，current 事件延迟时不再冻结或回跳。
- 保留循环 wrap 的正常时间回绕。

### 验证

- 547 项 Python、203 项 Node。
- 架构检查、前端检查通过。

## [1.6.3] - 2026-12-02

### 播放

- 修复切换不同采样率/声道数的歌曲后，单句循环可能带回上一首调性和速度的问题。
- helper 在音频格式变化时重新连接播放节点与 TimePitch，并重置原生 transform。
- 切歌时作废旧的前端变调/变速请求和排队操作，避免迟到结果写回新歌。
- 单句循环仍按既有设计切回正在播放的歌曲页面。

### 打包

- 对外显示名和安装包改为「桃歌」，内部可执行文件、Bundle ID 和数据目录保持不变。
- zip 标记 UTF-8 文件名，避免桃歌.app 被部分解压工具显示为乱码。

### 验证

- 546 项 Python、201 项 Node。
- 架构检查、前端检查通过。

## [1.6.2] - 2026-12-02

### 查看与滚动

- 切换查看目标到 B 时，B 的歌词和罗马音/键位两栏回到顶部，不再继承 A 的滚动位置。
- 覆盖普通歌词页和 LRC 编辑页切到 B 的路径；左右两栏同时归零。
- 普通查看页再次点击当前非播放 B 保留位置；返回正在播放的 A、退出 LRC 编辑时按播放行或选中句定位。
- 播放进入第一句之前时清除播放高亮；普通歌词页归零一次，LRC 编辑页保留表格位置和选区。
- 同曲匹配、重匹配、保存刷新不主动归零。

### 验证

- 545 项 Python、198 项 Node。
- 架构检查、前端检查通过。

## [1.6.1] - 2026-12-02

### 注音

- 统一罗马音整行与高亮 HTML 的显示分组，修复促音、助動詞和接頭辞被空格切开。
- 保留歌词原文标点；连续句末标点不再产生双空格。
- 长音统一为 `-`；未知假名单元计入 `romaji_oov`。

### 验证

- 545 项 Python、178 项 Node。
- 架构检查、前端检查通过。

## [1.6.0] - 2026-12-02

### 手动匹配

- 手动重新匹配同时查询网易云音乐与 QQ 音乐，按来源分组展示候选。
- 自动匹配保持网易云单来源，不改变现有行为。
- 候选以 `(source, id)` 为身份；`pick` 携带来源，按所选来源抓取正文和时间轴。
- QQ 适配器新增独立传输、响应校验、别名扩展、LRC offset/多时间戳规范化和 `retcode -1901` 映射。
- 单来源超时、网络失败或响应异常不丢弃其他来源；成功来源的候选照常显示。
- 手动匹配按钮、菜单滚动、来源失败提示和未知来源分组完成适配。

### 验证

- 537 项 Python、176 项 Node。
- 架构检查、前端检查通过。

## [1.5.14] - 2026-12-02

### 退出

- 修复 Cmd+Q 退出握手死锁：等待 `prepareShutdown` 的 JS Promise 回执送达后再销毁窗口。
- `shutdown_ready` 不再提前释放等待方；超时或失败保留窗口并允许重试。
- 增加退出 Promise、超时和 UI 冒烟回归测试。

### 验证

- 521 项 Python、172 项 Node。
- 架构检查、前端检查、UI smoke 通过。

## [1.5.13] - 2026-12-02

### 架构与边界

- 曲库全量重建与导入、刷新并发合并，避免重建覆盖新导入条目。
- 变速播放时间插值、seek、loop 由确认速率和状态快照校正。
- 事件环 reset 后快照失败保留游标并退避重试，避免丢失 ended 等终态。
- 播放状态与 DOM 渲染分离为 `player` / `player-view`。
- 曲库读取返回快照，匹配状态由曲库持锁更新；歌曲 GET 不再回写曲库。
- `/api/pick` 参数校验、`/api/rematch` 独立并发名额、共享匹配观察者取消隔离。
- vocals 取消收尾期间拒绝旧票据重试；应用退出关闭任务接纳并等待不可逆提交。
- helper 恢复播放前重新应用音量和静音。
- API、任务、音频事件和架构文档同步更新；新增架构边界审计。

### 验证

- 519 项 Python、172 项 Node。
- 架构检查、前端检查、UI smoke 通过。

## [1.5.12] - 2026-12-01

### 原生音频

- 事件通道失败增加 2 秒查询超时、请求中止、指数退避和恢复提示。
- 连续失败触发一次 status 快照校正；播放状态警告改为独立状态栏，不占用结果 toast。
- 保留缓存歌词首次保存读音修复。

### 验证

- 507 项 Python、162 项 Node。
- 架构与前端检查、UI smoke 通过。

## [1.5.10] - 2026-11-30

### 任务 runtime

- 完成统一异步任务 runtime 的自动化集成验收。
- 修复 `JOBS.wait(committing_ok=True)` 在进入不可逆提交后不能及时返回 pending 的问题。
- `/api/pick` 提交期间返回 `pending:true`、`job_id` 和 `stage`，后台任务继续完成。
- `/api/pl` 的同步 `match` 保留提交中的 pending、阶段和 job ID。
- 回环 HTTP 覆盖 `/api/rematch`、`/api/pick` 和 `/api/pl match` 的同步结果、网络失败、版本冲突与 pending。
- 同步兼容接口保留原响应语义；正式页面继续走 job 接口。

### 验证

- 504 项 Python、158 项 Node。
- 架构与前端检查、桌面 UI 冒烟、`git diff --check` 通过。

## [1.5.2] - 2026-11-30

### 原生音频

- v1 事件协议成为唯一原生音频协议。
- 移除旧协议、回退开关和每 100ms 查询 `status` 的轮询。
- helper 只使用 `--events-v1` 管道；前端只接收 v1 回执和事件。

### 验证

- 499 项 Python、158 项 Node。

## [1.5.1] - 2026-11-30

### 原生音频

- 事件协议默认启用；`MOMO_AUDIO_EVENTS=0` 可回退到旧 status 轮询。
- v1 事件、命令回执和显式 `status` 快照统一按 `epoch` / `load_id` / `seq` 收敛。
- 保留旧协议兼容路径和回滚开关。

## [1.5.0] - 2026-11-30

### 前端架构

- 播放器改为单一原生 ESM 入口 `app.js`，由组合根构造状态 owner、端口和 workflows。
- 移除 `window.NH` 兼容层、`installX(NH)` 共享运行时注入和模块间 `NH.*` 命令查找。
- 查看文档、草稿、播放、曲库、波形、人声各自持有状态；跨域切歌、标注重置、保存与退出集中在 `workflows.js`。
- `platform/momo-app.js` 成为独立桌面桥；Python 通过白名单 `MomoApp` 命令调用，退出结果由 `shutdown_ready` 关联。
- demo 改为按需发布的 `window.__MOMO_DEMO_API__`，只提供标量查询和受限控制。
- `library` 拆出状态与视图挂载；快捷键和播放唤醒在非 bfcache 的 `pagehide` 清理。
- 前端检查改为验证唯一 ESM 入口、模块依赖、循环、跨域 import、应用全局和演示脚本边界。

### 验证

- `make test`：438 项 Python、141 项 Node。
- WKWebView 冒烟：页面加载、歌单、歌词渲染、`shutdown_ready` 退出确认。

## [1.4.0] - 2026-11-30

### V2 收口

- 读取路径统一为 rows：V2、plain LRC、缓存歌词都先投影成 rows。
- LRC 编辑器改为 rows 模式加载和保存；缓存歌词翻译按时间对齐到 rows。
- 缓存落盘、导入、pick、改读音、重置读音改走 V2 写入。
- 删除 `/api/lrc` 的旧 save action；编辑器只走 save_rows。
- 读取入口统一为 `load_rows`；plain LRC 的 metadata/blank 顺序保持。
- 删除 `save_lyrics` / `LRC.save` / `LRC.load` / `body_rows` 兼容层；编辑器和 API 只走 rows。
- 删除 `/api/lrc save` 与前端 ROWS_MODE/旧 lines 分支。

## [1.3.5] - 2026-11-29

### 修复

- LRC 编辑器加载旧/缓存歌词时，带时间戳的作词/作曲 metadata 不再占用 compact 歌词下标，翻译与读音不再错位。

## [1.3.4] - 2026-11-29

### 歌词快照

- “恢复最初”改为“恢复快照”，只恢复最近时间戳快照，不回退 canonical 最初备份。
- 导入 / pick / 恢复 / 删除 / 冲突覆盖 / 重置读音都会在操作前生成快照。
- 快照按文件名时间戳排序，不再依赖被 `copy2` 保留的 mtime。
- 快照 mtime 改为创建时间；补 5 个上限、冲突覆盖、重置读音测试。

### 文档

- 修正 topics 的 MATCH_DONE、SoundTouch、AudioContext、V1、打包体积等过时内容。
- 修复歌词数据模型断链，新增 snapshot 专题。

## [1.3.3] - 2026-11-29

### 音频

- 原生音频 status 增加 engine 状态；播放中 engine 停止时不再假装播放，提示重新播放。
- 输出设备切换的自动 engine 重建暂缓并记入 TODO。
- NativeAudioEngine 请求增加 5 秒超时和 AbortController；切换源会取消旧请求。

### 播放 / 歌词

- 回退 rematch 候选正文预抓：候选列表只按元数据过滤，无时间轴候选重新进入列表，pick 时再校验。
- 增加普通 LRC 与 V2 的播放投影等价测试（行、时间、翻译、body、metadata）。

### 任务

- vocals job 取消失败时不再永久 canceling：runner 每轮检查取消标志，超过宽限期强制结束 job。

### 检查与文档

- check_js 补 04-native-audio / 07-playback，并校验 player.html 脚本顺序。
- 架构文档增加 NH 写入所有权表和隐式 import 审计；修正 ST_SPEED/ST_KEY 旧名称。
- 新增 `make check-release`，检查 dist 版本、helper、签名和 zip。
- 记录 CSP 必须保留 `unsafe-eval`（pywebview evaluate_js 依赖）。
- 删除已被新架构取代的 SoundTouch 原调闭环文档，修正旧路径引用。
- 删除工作区 `-pitch=2` 实验残留。

## [1.3.2] - 2026-11-29

### 修复

- nhlrc 只分 V2 / 其他文件：V1 和坏尾部按普通 LRC 读取正文；rows/restore 仍只接受 V2。
- 修复 V1 文件“曲库有歌词但打开报错”的不一致。
- 删除只写不读的 `LRC_CUR` / `NAV` / `DRAWN` / `VIEW_PHASES`。
- 删除不可达的 `MATCH_DONE` 状态转换。
- 清理 Makefile 的 SoundTouch 缓存命令，更新 README 版本和展示图。
- 文档补充“其他文件”细分；坏 V2 继续回退歌词缓存。

## [1.3.1] - 2026-11-29

### 修复

- 重新匹配时预抓候选正文，没有时间轴或不足 3 行的候选不再进入候选列表。

## [1.3.0] - 2026-11-29

### 音频

- 音频输出切换为 Swift native helper，WebAudio 不再是播放路径。
- 删除 SoundTouch 前端/后端、HTTP 接口、缓存清理、打包依赖和测试。
- Swift helper 使用 AVAudioEngine / AVAudioPlayerNode / AVAudioUnitTimePitch，
  支持播放、暂停、seek、音量、变速、变调和单句循环。
- 原生音频使用 sampleTime 计算当前位置，窗口隐藏/唤醒时 freeze + resync。
- helper 缺失、崩溃、超时、非法响应会分类上报，并只做一次恢复。
- 原生音频只接受 `/audio/<uid>`，不接受任意本地路径。
- 单句循环支持 lead-in：从当前位置继续播到句尾，再从循环起点循环。
- 循环中 seek 时循环窗口跟随目标平移；恢复播放时保留 rate/key/loop。
- seek 记录期望播放状态，连续拖动不会停在暂停；seek 超时/helper 错误会提示。

### 播放层

- 新增 `07-playback.js`：snapshot、currentSongTime、seekSong、play/pause/toggle、
  volume/muted、loop、transform、单 rAF 统一入口。
- 进度条、波形、快捷键和歌词行定位改走 Playback API。
- 删除旧 `seekPrecise` / `seekPlayback` 和旧 SoundTouch 播放分支。
- 修复 waitEvent 监听泄漏、seek 目标越界、无 rAF 环境报错。
- 补并发 seek、lead-in、监听清理、seek clamp、recover 状态回归测试。

### 打包与文档

- 打包时把 `momo-audio` 放入 `Contents/Helpers` 并单独签名。
- 收口 Swift 音频迁移文档，删除 SoundTouch 旧方案文档。
- 新增 Swift 播放收口审计、死代码审计和合盖唤醒 TODO。

## [1.2.12] - 2026-11-28

### 修复

- 打包脚本在 Developer ID 签名时启用
  `com.apple.runningboard.assertions.webkit` entitlement；
  ad-hoc 签名不携带 restricted entitlement，避免 AMFI 拒绝启动。
- 扩展 LRC API 的版本保护：`import_lrc`、`restore`、`delete`
  在已有 nhlrc 时同样必须携带 version。
- 音频上下文在 `suspended` / `interrupted` 时统一尝试恢复；
  窗口重新可见或获得焦点时，正在播放的音频会主动唤醒。
- 音频恢复成功/失败写入 `resume_attempt` / `resume_done` / `resume_failed` 日志。
- metadata 去重改为按“文本 + body 位置”，不同位置的同名标签不再互相吞掉。
- 减少音频生命周期日志：正常 focus/blur 不记录，
  `audio_not_running` 不再重复写入，visibility 仅在 AudioContext 非 running 时记录。

## [1.2.11] - 2026-11-27

### 修复

- 旧 `LRC.save` 路径的 body 映射排除 metadata 行，避免 metadata 位置错位。
- 移除 `LRC.save` 的隐式 `annotation_index` 参数；metadata 位置统一由内部 body 映射计算。
- `metadata` 列表已提供位置时，不再从 body 行重复写入同一 metadata。

## [1.2.10] - 2026-11-27

### 新增

- 歌单支持选中歌曲（可多选）后右键移动到其他歌单，
  移动到目标歌单末尾，不要求长距离拖拽。
- 右键移动支持悬停 100ms 展开二级菜单，以及 Shift+F10 / 方向键 / Enter 键盘操作。
- 移动或移除后聚焦源歌单的下一条，源歌单为空时聚焦标题。
- 歌曲列表增加“正在查看”小书标记；正在播放和正在查看是同一首时只保留播放标记。

### 修复

- 菜单关闭后不再把焦点强制拉回原歌曲。
- Tab 离开菜单时自动关闭菜单。
- 深色主题菜单悬停色更明显。

### 诊断

- 增加耗时日志：`api_slow`、`loop_lag`、`input_lag`、`http_slow`，
  记录慢请求、事件循环延迟、点击到下一帧延迟和服务端处理耗时。

## [1.2.9] - 2026-11-27

### 修复

- 统一 `api()` 的错误解析：HTTP 非 2xx 的 JSON 错误显示 `error` 文本，
  不再把整段 JSON 当 toast；409 仍作为冲突对象返回。

### 诊断

- 增加 AudioContext 创建、statechange、非 running、muted、
  window focus/blur、document visibilitychange 日志，便于定位后台播放静音。
- 音频生命周期日志包含 state / playing / muted / volume。

## [1.2.8] - 2026-11-27

### 新增

- 播放模式按钮增加当前模式小图标：列表循环 / 单曲循环 / 随机播放。

### 修复

- 已有 nhlrc 时，`/api/lrc` 的 `save` / `save_rows` 必须携带 version；
  缺失时返回 409，避免外部调用静默覆盖。
- README 的签名说明改为 ad-hoc 签名、未公证。


## [1.2.7] - 2026-11-27

### 新增

- 人声分离改为只在进入 LRC 编辑模式时自动触发；
  普通歌词页只同步 `vocals` 状态，不创建任务。
- `/api/song` payload 增加 `vocals` 状态，普通页可显示已有人声结果。

### 测试

- 覆盖普通页不启动人声分离、LRC 编辑页进入触发，
  以及 `none / queued / running / done / failed` 状态载荷。

## [1.2.6] - 2026-11-27

### 新增

- 普通歌词页支持 `Cmd+S` 将当前查看歌曲的缓存歌词保存为 nhlrc；
  不跟随正在播放歌曲，已在 nhlrc 时只提示不重写。
- 保存冲突时重新加载当前查看歌曲，不静默覆盖。
- 缓存歌词保存为 nhlrc 后重新加载当前查看歌曲，刷新 ruby/credits/LINES。

### 修复

- `Cmd+S` 现在可穿透按钮焦点，播放按钮获得焦点后仍能保存。
- 修复保存缓存歌词时 metadata 行被计入歌词下标，导致翻译整体错位。
- persist 遇到损坏/不可读的歌词文档时返回具体错误，不误报“没有可保存的歌词”。
- 补真实 cache → nhlrc 的集成测试。

## [1.2.5] - 2026-11-27

### 修复

- 歌词页重新显示 metadata 制作信息，但只作为顶部静态 credits；
  不进入上一句/下一句，也不参与高亮。
- LRC 编辑模式仍可编辑 metadata 行。
- 单曲 payload 增加 `credits`，歌词页按静态块渲染，不改变 `LINES` 索引。

## [1.2.4] - 2026-11-27

### 修复

- 统一 meta 行判定：标签行与 `作詞/作曲/編曲/Lyrics by` 等制作信息
  统一写入 `kind=metadata`。
- metadata 不进入播放、导航和高亮，但保留时间戳。
- 旧 doc 投影保留 metadata 的 `t`，避免旧导出丢失 `[mm:ss.xx]`。
- 补齐 `Lyrics by` / `Produced by` / `Composed by`。
- 前后端增加同一组 meta 规则一致性测试。

## [1.2.3] - 2026-11-26

### 新增

- 升降 key 快捷键：`-` 降半音，`=` / `+` 升半音。
- 快捷键帮助和 README 快捷键表同步。

### 修复

- 按钮获得焦点时，`-` / `=` / `[` / `]` 仍能生效。
- 升降 key 到 ±6 边界后不再重复发起生成。
- 无播放歌曲时升降 key 快捷键 no-op。

### 测试

- 覆盖 `=`、`+`、按钮焦点、边界和帮助面板内容。

## [1.2.2] - 2026-11-26

### 修复

- 无播放歌曲时禁用速度 / 升降 key 按钮，速度快捷键也 no-op。
- 隐藏的 rate range 改为 `step="any"`，修复 1.25× 被吸附成 1.2×、
  列表高亮与按钮不一致的问题。
- 速度档位统一为 10%：1.25 / 1.2 / 1.1 / ... / 0.5。

### 测试

- 覆盖无播放禁用、1.25 不吸附、速度快捷键边界。

## [1.2.1] - 2026-11-26

### 文档

- README 产品描述统一为视频封面版本：日语歌练习神器、本地日语歌曲播放器、
  振假名/罗马音、逐句跟练、速度调节/升降 key、LRC 编辑/对轴、波形图、人声分离。
- 更新视频封面：合并标题、调整字号与间距、恢复底部 macOS 说明。
- 替换 README 旧截图为当前播放界面与 LRC 编辑界面。

### 说明

- 本次仅文档与封面变更，未重新打包。

## [1.2.0] - 2026-11-26

### 新增

- 播放栏支持升降 key：`-6..+6` 半音，与速度合并生成同一份 SoundTouch 音频。
- key 与速度统一为按钮 + 向上滚动列表；当前项居中并高亮。
- 速度统一为 10% 档，`1.2×` 后直接 `1.25×`；快捷键同步。

### 文档

- README 更新升降 key 截图与播放栏说明。

## [1.1.2] - 2026-11-26

### 修复

- 长训读改为 trusted 来源显式 allow_long，I7 恢复 4× 限制。
- 批量导入先读取当前歌词版本，并传给导入校验。
- SoundTouch 生成失败返回 error_code，前端区分参数/歌曲/生成器问题。
- pyflakes 纳入基础依赖，`pip install -e .` 后可直接 `make test`。
- 补充音频 open 失败、热键部分注册/注销的回归测试。

## [1.1.1] - 2026-11-26

### 修复

- 歌词保存改为延迟索引落盘，自动保存间隔 5 秒。
- 刷新时移除已删除音频；人声缓存保留有效项并按 2GB LRU 淘汰。
- 损坏的索引/歌曲属性文件不再阻止启动。
- 破坏性覆盖保留时间戳快照；换歌词校验版本。
- 长训读、ヶ/ヵ、ヴ 行罗马音、非 BMP UTF-16 偏移修正。
- 匹配任务超时/异常不再误写 NO_MATCH；波形点击与框选修复。
- 页面 token 改 URL fragment 传递，配置只注入白名单；HTTP 并发上限 8。
- 音频流先 open 再发头；退出保存失败可重试/强制退出。
- 日志去注入、文件 0600；错误细节只进日志。
- 批量导入先读取当前歌词版本并传给导入校验。
- 长训读只对 trusted 来源显式 allow_long，I7 仍保留 4×。
- SoundTouch 错误返回 error_code，前端可区分参数/歌曲/生成器问题。

### 工程

- 全局热键支持部分注册、失败日志、注销和单 worker 回调。
- 打包版本从 pyproject 注入，加入 LICENSE/THIRD_PARTY_NOTICES，支持
  `MOMO_CODESIGN_IDENTITY` / `MOMO_NOTARY_PROFILE`。
- JS 检查增加重复导出检查；Python 检查加入 pyflakes（dev 依赖）。

## [1.1.0] - 2026-11-25

### 新增

- SoundTouch 原调变速：
  - 0.50–1.25× 自动生成并播放保持原调的音频。
  - 回到 1.0× 自动切回原曲。
  - 真正切换播放歌曲时速度回到 1.00×。
  - 歌词、波形、循环、seek 按处理后的时间轴映射。
  - 生成失败回到上一个有效速度。
  - 切歌/回 1.0× 会取消后台生成。
- thin / full 都内置 `soundstretch` 和 `libSoundTouch`，full 内置 ffmpeg。
- 第三方许可证与 `THIRD_PARTY_NOTICES.md`。

### 修复

- 退出应用时取消 SoundTouch 子进程。
- 损坏的 SoundTouch 缓存会删除并重建，前端失败时回退原曲。
- `/audio?st=` 只读取缓存，不再隐式触发生成。
- SoundTouch 生成、取消、缓存、启动清理和失败增加诊断日志。

### 测试

- 时间映射、切歌竞态、失败回滚、取消、缓存校验、启动清理、
  非 1.0× 单句循环、连续 seek、音频 Range 覆盖。

## [1.0.1] - 2026-11-24

### 新增

- 快捷键 `B`：回到正在播放歌曲，只切换查看页面，不改变播放状态。

### 文档

- 快捷键帮助和 README 同步补充 `B`。

## [1.0.0] - 2026-11-24

首个正式版本。

### 播放

- 本地音频播放，支持播放 / 暂停、拖动、倍速和逐句高亮。
- 播放模式：列表循环、单曲循环、随机播放。
- 随机播放一轮内不重复。
- 查看歌曲与正在播放歌曲分离：
  - 正在查看播放歌曲时，上一首/下一首跟随页面。
  - 查看另一首时，只切换播放源，页面保持不动。
- 单句循环。
- 关闭窗口后继续播放。
- 全局快捷键：上一首、下一首、播放/暂停。

### 歌词与注音

- 振假名、罗马音、翻译。
- 逐句读音编辑。
- 网易云歌词自动匹配、手动重新匹配。
- 外部普通 LRC 导入时清理无意义的倒序空行，保留有序空行、无时间空行和 metadata。
- nhlrc 单一行模型：
  - `lyric` / `blank` / `metadata` 统一为 rows。
  - 使用稳定的行身份 `lid` 和 token 身份 `tid`。
  - 播放视图按时间从 rows 派生，同时间按文档顺序。

### LRC 编辑

- 时间轴编辑，写入前检查前后行时间顺序：
  - 允许相同时间。
  - 拒绝倒序，并恢复旧值。
- 拆行、合并行、多选删除。
- 撤销 / 重做。
- 翻译列默认开启，翻译修改可撤销。
- IME 组合输入结束后再写模型，避免日语输入中间态破坏 token。
- 自动保存、保存队列、版本冲突处理。
- 冲突时可选重新加载、本地覆盖或取消。
- 导入 / 导出、备份、恢复最初、禁用歌词。

### 曲库

- 歌单管理。
- 导入音乐。
- 导入音乐 + 本地 LRC。
- 已有 nhlrc 优先。
- 整体偏移。

### 人声

- 人声分离与纯音乐判定。
- 人声轨波形。
- 任务取消。

### 稳定性

- 单实例锁，避免第二个实例写日志或清理人声缓存。
- 配置校验；损坏配置先备份为 `config.json.bad-*`。
- 日志轮转与运行时大小轮转。
- 退出前保存 LRC 草稿。
- 修复播放时波形完全静止的问题。
- 修复大小写不敏感的 HTTP Range 请求。
- 清理生产代码和测试中的死代码、未使用导入。

### 打包

- macOS PyInstaller onedir。
- 只构建两个版本：
  - `thin`：外部 demucs / ffmpeg。
  - `full`：内置 demucs + torch + ffmpeg。
- full 构建时检查 ffmpeg：
  - `MOMO_FFMPEG`
  - `PATH`
  - `/opt/homebrew/bin`
  - `/usr/local/bin`
- 构建脚本生成 zip、sha256 和 `dist/VERSIONS.txt`。
- 源码仓库直接提供运行时词典表：
  - `data/tables/jmdict_*.json`
  - `data/corpus/ndl_reading_stats.json`
- 下载源码后不需要再下载 JMdict 或重建表。

### 文档与许可证

- 增加架构、打包、歌词格式、LRC 编辑、播放状态、音频、曲库、HTTP API、人声任务等专题文档。
- 使用 MIT License。
- 统一 nhlrc 术语：不再区分 V1 / V2，`"v": 2` 只是内部格式标记。
- README 更新源码运行、构建、验证和文档入口。

### 已知限制

- 只提供 Apple Silicon（arm64）构建。
- 暂不支持 Intel / universal2。
- 未签名 / 未公证，换机器可能被 Gatekeeper 拦截。
- 没有自动更新。
- 歌词来源目前只有网易云。
- full 首次人声分离需要下载模型。
- thin 需要外部安装 demucs / ffmpeg。
