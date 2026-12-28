# Windows：对照 macOS 1.6.21 的改动梳理、评估与后续方案

> 状态说明（2026-12-26）：本文是 1.6.21 对照轮的历史记录；文中 `thin` 与 `MOMO_MEDIA_BACKEND=auto|ffmpeg` 的描述在当前 1.7.0 工作树已移除，后续对照见 [1.7.4 对照清单](../1.7.4/windows-todo.md)。

> 更新：2026-12-14
> 目标：把 macOS 当前树中已经落地的工程改动分层梳理，核对 Windows 当前快照是否已有等价能力，再把真正的差距列入 `docs/windows-todo.md`。
>
> **证据边界**：`D:\AI\momo_uta` 当前目录没有 `.git` 元数据，因此无法可靠取得其最近提交、提交到文件的逐项 diff，也不能把相邻的 `momo_uta_windows` Git 历史冒充 macOS 历史。本文件使用 macOS 当前可读源码、`CHANGELOG.md` 1.6.21、`docs/audits/从1.6.12开始的更新审计-2026-12-11.md` 及各实施方案作为设计证据；“最近”只表示当前快照相对 Windows 对照时可观察到的新增能力，不表示逐提交历史。

## 1. macOS 当前快照梳理

### 1.1 媒体与人声发布边界

macOS 1.6.19 已把 `momo-media` 作为 native `probe / pcm / wav` helper，默认 `MOMO_MEDIA_BACKEND=native`，`auto` 只在 native 明确 `unsupported_format` 且存在包外显式 FFmpeg 时回退。thin/full 不再随包 FFmpeg；full 仍带 Demucs/PyTorch 代码，但 checkpoint 改为运行时缓存。波形和 vocals 都通过 native media facade，Demucs 输入先变成标准 WAV，避免 Demucs 隐式寻找 FFmpeg。

Windows 的 W-01/W-02/W-03/W-05 已有等价实现，并且使用 Media Foundation 而非 AVFoundation；本机 Windows 11 x64 的 clean thin/full package gate、native 矩阵、无 FFmpeg waveform/player/Demucs smoke 已通过。FLAC 时长已改为优先读取 STREAMINFO，未知采样数时回退解码计帧；短时长矩阵已通过，长文件性能回归待补，不能外推到其他系统/codec profile。

### 1.2 人声模型由“随包权重”改为启动后预取

macOS 1.6.21 新增：full 启动后后台检查并预取模型文件，不在 UI 启动路径导入 torch 或构造推理模型；启动预取和首次 vocals 分离共享同一下载任务，分离等待受 `vocals.run_timeout_s` 限制。模型状态向 HTTP/UI 暴露，有限轮询；预取失败不阻塞启动，后续成功推理可把状态修正为 ready。

Windows W-04 已移除构建时 checkpoint 复制，full 只保留 Torch/Demucs 代码；运行时状态缓存、后台预取、首次分离共享等待和模型状态端点已落地。冷缓存联网成功/失败/重试、热缓存 frozen smoke 与正式包仍需单独验收。

### 1.3 运行资源根与用户状态根分离

macOS 当前 `paths.py` 将不可变资源和可写状态拆成两根：

- `SOURCE_ROOT`：开发时 checkout，打包时 frozen bundle；词表、语料、默认配置和评测资源从这里读取。
- `STATE_ROOT`：开发默认 `~/Library/Application Support/momo uta dev`，打包默认 `~/Library/Application Support/momo uta`。
- 覆盖优先级：`MOMO_STATE_HOME` → `MOMO_HOME` → `NIHONCO_HOME` → 当前模式默认值。
- 仓库内旧歌词、歌单、配置和缓存不迁移、不回读、不清理；测试使用临时状态根。

Windows 当前已实现独立 `SOURCE_ROOT / SOURCE_DATA` 与 `STATE_ROOT / STATE_DATA`：开发状态默认 `%LOCALAPPDATA%\\momo uta dev`，frozen 默认 `%LOCALAPPDATA%\\momo uta`；`MOMO_STATE_HOME` → `MOMO_HOME` → `NIHONCO_HOME` → 模式默认值；`ROOT/DATA` 兼容别名指向状态根。tables、corpus、config defaults、eval 固定资源根，运行状态写入 `STATE_DATA`。启动只 seed 缺失的默认 curated 字典；checkout 旧状态不迁移、不回读、不扫描、不覆盖、不删除。

隔离 path/override/frozen-selection/bootstrap-no-migration/config 测试和受影响模块 `compileall` 已通过。项目虚拟环境补齐后，完整 Python suite 已通过：`681 passed, 26 skipped`；`pyflakes src scripts tests` 也已通过。Windows frozen package、真实应用运行及目标系统启动仍需单独验收；W-12 证据不替代媒体长文件性能或声卡播放验证。

### 1.4 状态 owner 与静态契约

macOS 1.6.21 已将 library 的可变字典、锁、扫描 journal 和匹配状态收口到 `LibraryState` singleton，测试通过 `reset_library_state()` 构造/清理，不再直接 patch 模块全局。`core/jobs.py` 的公开快照使用 `JobState Literal + JobSnapshot TypedDict`，`core/media.py::probe()` 使用 `ProbeResult TypedDict`；没有引入 mypy/pyright，也没有声称全仓已静态类型化。

Windows 当前仍是 `CACHE / BY_UID / LAST_MISSING / _SCAN_*` 模块全局；grep 只发现 `ProbeResult`，没有 `JobSnapshot`。这对应既有 W-09/W-10，建议按 macOS 的“小步、保持 Python/HTTP 形状不变”方式实施，不把状态 owner、HTTP TypedDict、歌词行类型和异常大审计混成一个任务。

### 1.5 统一异步任务与人声完成刷新

macOS 当前统一 `rematch / pick / vocals / match / rebuild / waveform` 的 job runtime：共享任务复用、取消/超时、活动名额、提交边界和旧同步 HTTP 兼容入口都有明确契约。人声完成后只针对仍在查看的同一 UID 重读 song payload，LRC 模式再刷新 waveform，不重载播放源。

Windows `core/jobs.py`、`service/jobs.py` 和 `tests/test_async_jobs_http.py` 已经具备统一 job runtime 的主要骨架，不能把它重复列成“从零移植”。需要做的是：核对 Windows 当前实现与 macOS reference 的预算/提交边界/兼容 pending 行为，并完成仍缺的 W-06 定向权威 song refresh。

### 1.6 缓存边界、启动清理与发布工具

macOS reference 明确区分权威数据、普通可重建 cache、昂贵 vocals cache 和 tmp；wave cache 带实际音源、文件版本和参数，临时写入后原子发布，失败按 miss 处理；启动清理按 wave/annotation/lyrics 的版本和 TTL 分开处理。Windows 已有相同方向的 cache cleanup 和 waveform 原子缓存，但路径 reference 仍写着 macOS 的 `~/Library`，需要改为 Windows 当前/目标路径并标出 W-12 实施前后的差异。

macOS 1.6.21 还把 release workflow 的完整测试门禁、`clean-dist` 和 release asset 命名收口。Windows workflow 已显式运行 architecture、JS、pyflakes、Python 和 Node 测试，但尚未有等价的安全 `clean-dist` 维护命令；Windows 资产命名、旧 dist 清理和远端发布仍由 W-08/W-11 负责，不能直接复制 `.app/DMG` 逻辑。

## 2. Windows 对照结论

| macOS 当前改动 | Windows 当前状态 | 评估 | Windows 动作 |
|---|---|---|---|
| 后台模型预取、共享下载、模型状态 UI | no-weight vertical slice 已实现：状态 cache、后台预取、首次等待、`/api/vocals/model`；冷缓存与正式包未验收 | **实现部分完成，验证未收口** | 完成热缓存 frozen smoke、冷缓存 success/failure/retry 和 UI 状态接入 |
| SOURCE_ROOT / STATE_ROOT 分离 | 双根已实现，隔离路径/seed/config 测试、完整 Python suite 和 lint 已通过；frozen package/真实启动未验收 | **实现完成，常规验证完成** | 补 Windows frozen package 与目标环境启动验收 |
| LibraryState + reset owner | 模块级可变全局 | **既有缺口** | W-09 |
| JobSnapshot / ProbeResult | 仅 ProbeResult | **部分缺口** | W-10，保留 ProbeResult |
| 统一 jobs runtime | 主要 runtime 已存在，需 parity audit | **不重做** | 在 W-13 记录核对项 |
| vocals done 后定向 song refresh | 尚未完成 | **既有缺口** | W-06 |
| cache 分层/启动清理 | 实现大体已有，Windows reference 路径过时 | **文档与边界缺口** | W-14 |
| release 全量 test gate / clean-dist | workflow 有等价测试；clean-dist/资产策略未收口 | **工具缺口** | W-15/W-08/W-11 |

## 3. 分阶段实施方案

### 阶段 A：先完成文档与事实边界（本轮）

1. 将 `docs/windows-todo.md` 对照基线更新到 macOS 1.6.21。
2. 增加 W-12（资源/状态双根）、W-13（统一 runtime parity audit）、W-14（cache/reference 对齐）、W-15（Windows clean-dist/test gate/资产策略）。W-04、W-06、W-09、W-10 保留为已有事项并补充 macOS 1.6.21 的新证据。
3. 更新 Windows `architecture.md`、`reference/cache.md`、`reference/development.md` 和相关实施方案；所有“已通过”只写本机实际证据，未测项继续标未验证。

### 阶段 B：W-04 模型运行时（依赖 native media）

1. 先从 `build.ps1`、spec 和 release checker 移除 full checkpoint；full 仍保留 Demucs/Torch 代码。
2. 设计 Windows cache root：默认 `%LOCALAPPDATA%\\momo uta\\data\\cache\\torch`，允许显式 `MOMO_STATE_HOME`；任务子进程继承明确 `TORCH_HOME`。
3. 增加只检查缓存文件的后台 prefetch，不导入 torch、不构造模型；用一个共享事件/任务让启动预取和首次 vocals 等待同一下载工作。
4. 增加 `model_prefetch_status` HTTP/UI 状态和有限轮询；失败不阻塞启动，真实推理成功后标记 ready；所有下载失败/取消/超时不能发布 vocals cache。
5. 分开验收 hot-cache offline、cold-cache success、cold-cache failure/retry；不把 macOS 的 hot-cache 证据扩展成 Windows 首次下载支持结论。

### 阶段 C：W-12 资源/状态双根（实现已落地，验收未收口）

1. `src/momo_yomi/paths.py` 定义 `SOURCE_ROOT`、`SOURCE_DATA`、`STATE_ROOT`、`STATE_DATA`，保留 `ROOT/DATA` 状态根兼容别名；开发默认 `%LOCALAPPDATA%\\momo uta dev`，frozen 默认 `%LOCALAPPDATA%\\momo uta`。
2. 状态覆盖优先级为 `MOMO_STATE_HOME` → `MOMO_HOME` → `NIHONCO_HOME` → 模式默认；资源根固定到 checkout / PyInstaller `_MEIPASS`，不受状态覆盖影响。
3. config defaults、tables、corpus、eval 和工具数据固定资源根；日志、cache、lyrics、vocals、tmp、应用用户配置、curated 用户文件及其写锁均在状态根。LLM `.env` 仅开发从 SOURCE_ROOT 读取，frozen 仅认进程环境变量。
4. 开发入口 bootstrap 创建可写状态目录，复制缺失的默认 curated dictionaries；不会迁移、回读、扫描、覆盖或删除旧 repo runtime 数据。不存在的 state config 不会因初始化被创建。
5. 已通过隔离 path selection / override precedence / frozen default / bootstrap-no-migration / config 测试（16 个新增/聚焦测试）及受影响模块 `compileall`。项目虚拟环境补齐后，完整 Python suite 通过 `681 passed, 26 skipped`，`pyflakes src scripts tests` 通过；Windows frozen package 与目标环境启动仍需单独验收。

### 阶段 D：W-09/W-10/W-06 与 parity audit

1. 先做 `LibraryState` owner 和 `reset_library_state()`，保持现有模块函数签名、JSON 形状和扫描 journal 锁顺序。
2. 增加 `JobState`/`JobSnapshot`，补公开快照 API 注解和轻量契约测试；不在本阶段引入 mypy/pyright，也不批量改 HTTP/歌词行类型。
3. 对照 macOS reference 逐项验证 Windows jobs 的共享复用、pending、commit gate、cancel/timeout 和 shutdown；修复差异后再更新 docs/reference/jobs。
4. 实现 W-06：vocals done 后仅对仍查看的同 UID 重读 `/api/song/{uid}`，LRC 模式刷新 waveform，不重载播放源；补切歌/并发完成/纯音乐回归。

### 阶段 E：发布工具与验收

1. 增加 Windows 安全 `clean-dist`：只清理当前版本/变体生成物、旧 archive 和测试残留，保留 build/cache、当前 native helper 和明确受保护路径；先做 dry-run/路径 containment 校验。
2. workflow 保持 Windows 原生命令，但把完整测试、package gate、full smoke、SHA-256 和 artifact naming 固化到同一候选记录。
3. W-04 完成前 full 不公开放行；W-08 仍需实时核对远端 tag/release/assets，不能由本地文件推断。

## 4. 不照搬 macOS 的内容

- 不复制 AVFoundation/Swift helper；Windows 继续用 Media Foundation。
- 不复制 `.app`、DMG、Rosetta、Developer ID/notarization 或 macOS 路径。
- 不把 macOS 当前快照的 `make test` 数字、冷缓存结论或发布状态当作 Windows 证据。
- 不因为 macOS 已完成 LibraryState/TypedDict 就宣称 Windows 已完成；每项必须有 Windows 代码、测试命令和目标系统证据。

## 5. 建议验收证据模板

每项记录：Windows build、架构、变体、commit/工作树快照、命令、通过/跳过/失败、包 SHA-256、未覆盖格式和网络条件。候选包验证与公开发布分开记录；测试输出中的 `skip` 必须写明原因，不能记为通过。
