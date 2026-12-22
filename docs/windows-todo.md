# Windows 待办（追平 macOS）

> 更新：2026-12-15
> 对照基线：macOS v1.6.21（2026-12-14）；Windows 项目版本标识 = **1.6.22**（本地工作树含未发布改动；W-03/W-05 的状态按当前快照记录，不表示已发布）
> 证据限制：`D:\AI\momo_uta` 当前快照没有 `.git`，无法可靠列出其最近提交或逐提交 diff；本表按 macOS 当前源码、CHANGELOG 1.6.21、审计和实施文档对照，不把相邻 Windows 仓库历史冒充 macOS 历史。
> 详细梳理与分阶段方案：[12：对照 macOS 1.6.21](implementation/windows-12-macos-1.6.21-sync.md)
> 对照材料：macOS `docs/reference/media.md`、`docs/reference/vocals-jobs.md`、`docs/implementation/原生媒体解码方案A/B`、`docs/implementation/异步任务刷新机制盘点与人声状态更新-2026-12-11.md`、library/typed-contracts 两份 2026-12-13 实施方案及 v1.6.19 发布审计。
> 移植原则：借已落地的契约与有记录的行为，不搬 macOS 专属实现；macOS 未验收项（如冷缓存首次模型下载）在 Windows 上仍视为未验证。
> 本文只记录 **Windows 独有** 或 **Windows 尚未跟上 macOS** 的事项。
> macOS 共有的架构、nhlrc、HTTP API 等说明在 macOS 仓库的 `docs/`（本仓库不再保留这些文档）；Windows 环境、路径与构建见 [windows-environment.md](windows-environment.md)。
> 已完成的 Windows 历史方案见 `docs/historical/windows-*.md`。

## 0. 一句话

macOS 1.6.21 在原生媒体/去随包 FFmpeg之后，又完成了：**full 启动后后台预取 Demucs 模型、启动预取与首次分离共享下载任务、资源根与状态根分离、LibraryState owner、JobSnapshot/ProbeResult 基础契约，以及 release workflow 测试门禁和 clean-dist 收口。**冷缓存首次联网下载仍需单独验收。
Windows 当前快照已落地 W-01..W-18 的全部本地实现/审计：原生媒体（MF helper、去随包 FFmpeg）、人声权重移出包 + 后台预取、资源/状态双根、人声完成后权威刷新、LibraryState owner、类型契约、FLAC STREAMINFO 时长、CI 回归修复。本地复核：Python `Ran 709 tests; OK (skipped=26)`、Node 221/221。仍未完成的只有依赖真实环境的验收：GitHub Actions full-validation 首次实跑、冷缓存首次模型下载、真实声卡播放/seek、frozen 包在目标 Windows 版本上的启动，以及发布动作（推 main、打 tag、替换草稿 release）。
## 1. 差距表（macOS 1.6.21 vs Windows 1.6.14）

| 优先级 | 项 | macOS 1.6.21 | Windows 当前 | 方案 |
|---|---|---|---|---|
| **P0** | W-01 原生媒体 helper（pcm / wav / probe） | `momo-media`（AVFoundation） | Windows helper/bridge、waveform/vocals 已接入；本机重建的 helper 通过 MP3/AAC/OGG/PCM/FLAC probe+PCM+WAV 矩阵；FLAC 6 个时长点通过；真实用户样本/冷缓存/其他 Windows 版本未验收 | [01](implementation/windows-01-native-media.md) |
| **P0** | W-02 播放 helper 不再 spawn FFmpeg | AVAudioFile 原生解码 | `momo-audio-win` 已迁移到进程内 MF SourceReader；本机 x64 build、无 FFmpeg PATH 的格式协议 smoke 与真实设备播放/seek/loop 回归通过；Windows package builder 已去除 FFmpeg | [01](implementation/windows-01-native-media.md) |
| **P0** | W-03 thin / full 不随包 FFmpeg | `check_release` 拒绝 ffmpeg | builder/spec 已不复制；checker 递归拒绝 tree/ZIP 中 FFmpeg/常见 DLL；本机 thin/full clean 包 gate 通过，真实 full helper warm-cache no-FFmpeg smoke 通过；其他系统与正式发布验收待补 | [01](implementation/windows-01-native-media.md) + [03](implementation/windows-03-release-gates.md) |
| **P0** | W-04 人声权重不随包 + 模型首次使用 UX | macOS full 不含 checkpoint；启动后台预取、首次分离共享下载、状态查询/有限 UI 轮询 | 已移除 build/spec 中的 checkpoint 复制；运行时固定 `TORCH_HOME` 与 `HF_HOME/HF_HUB_CACHE` 到状态 cache，启动后台预取、首次 vocals 共享等待、`/api/vocals/model` 状态端点和失败状态已实现；热缓存/冷缓存网络下载、失败重试及 frozen package 尚未验收 | [06](implementation/windows-06-model-weights.md) + [12](implementation/windows-12-macos-1.6.21-sync.md) |
| **P1** | W-05 `MOMO_MEDIA_BACKEND` 三档语义 | native / auto / ffmpeg | native 默认；auto 仅在明确 `unsupported_format` 时走显式外部 `MOMO_FFMPEG`；ffmpeg 模式要求显式路径 | [01](implementation/windows-01-native-media.md) |
| **P1** | W-06 人声任务完成后的权威状态刷新 | macOS 1.6.19 done 后 `refreshSong(uid)` 重读 `/api/song/{uid}`；限定 UID，不重载音源，并按需刷新 LRC 波形 | 已实现：成功 job 先显示结果，再按 UID 重读 `/api/song/{uid}`；只在仍查看同一歌曲时应用，失败保留 job 结果，不重载音源，LRC 模式刷新波形；修正测试替身后 Node 全量测试 221 项通过 | [02](implementation/windows-02-vocals-refresh.md) |
| **P1** | W-07 发布门禁：包内禁 FFmpeg /（W-04 后）禁权重、无 FFmpeg 分离 smoke | macOS release workflow 有测试、cache-hit Demucs smoke、包内容门禁 | Windows 已有 FFmpeg tree/ZIP denylist、thin/full 本机 gate 和 no-FFmpeg helper smoke；W-04 移出权重后再启用 `.th` 禁止规则；跨版本/冷缓存未验收 | [03](implementation/windows-03-release-gates.md) |
| **P1** | W-08 发布遗留清理（草稿 release / 旧 tag / 版本号） | 发布前实时核验远端状态、资产与 checksums | 本地 release metadata/checksum tooling 已保留；远端 tag、草稿 Release、旧资产和公开版本必须在发布窗口实时核验，当前不宣称完成 | [03](implementation/windows-03-release-gates.md) + [13-15](implementation/windows-13-15-audit.md) |
| **P1** | W-12 资源根 / 用户状态根分离 | `SOURCE_ROOT` + `STATE_ROOT`；开发状态不写 checkout，显式 `MOMO_STATE_HOME` 优先 | 已实现双根、`ROOT/DATA` 兼容别名、开发/frozen 默认状态目录、状态覆盖优先级、资源路径固定和默认 curated seed；不迁移旧 repo 数据。隔离 path/bootstrap/config 测试、完整 Python suite（681 passed，26 skipped）和受影响模块 compileall 已通过；frozen package/真实应用启动仍待单独验收 | [12](implementation/windows-12-macos-1.6.21-sync.md) |
| **P1** | W-13 统一 jobs runtime parity audit | rematch/pick/vocals/match/rebuild/waveform 统一 runtime，含共享复用、commit gate、pending | 已完成源码审计：共享复用、活动上限、取消/超时、commit gate、旧同步 pending、shutdown 和 W-06 刷新均有实现/测试；未发现需重写的 parity gap，真实长任务仍需目标机验证 | [13-15](implementation/windows-13-15-audit.md) |
| **P2** | W-09 library 模块级状态 owner 化 | `LibraryState` + `reset_library_state()`，保留扫描 journal/锁边界 | 已实现 `LibraryState`、稳定 owner 容器、validated reset、`missing_snapshot()`，扫描锁→状态锁顺序保留；旧 fixture 重绑定仅作过渡同步；owner/refresh/selective/rebuild-race/HTTP 测试通过。测试迁移到 reset API仍可继续收口 | [04](implementation/windows-04-library-state-owner.md) |
| **P2** | W-10 JobSnapshot / ProbeResult 静态契约 | `JobState Literal` + `JobSnapshot TypedDict` + `ProbeResult`；不引入 mypy/pyright | 已新增 `JobState`/`JobSnapshot` 类型及 jobs `get/wait/_copy` 注解，保留 JSON 形状；ProbeResult 已存在并补充契约测试；25 项 jobs/media/contract 测试通过 | [05](implementation/windows-05-typed-contracts.md) |
| **P2** | W-14 cache/reference 边界对齐 | 权威 / 普通 cache / 昂贵 vocals / tmp 分层，启动 TTL/版本清理，失败 cache miss | 已完成 Windows 路径/状态根/缓存层边界审计并记录；不迁移运行时数据；W-04 app-owned model cache 与原子 cache 行为已核对。冷缓存、frozen 包和目标系统仍未验收 | [13-15](implementation/windows-13-15-audit.md) |
| **P2** | W-15 Windows release tooling 收口 | macOS workflow 增加完整 test gate、`clean-dist` 和统一资产命名 | 已新增 `packaging/clean-dist.ps1`：支持 thin/full/all、WhatIf、路径 containment，仅清理 dist/win64 生成物和 release summaries，保护 native/build/cache/state；已有 builder metadata/SHA-256 保留。远端发布和正式 frozen 验收不在本地完成 | [13-15](implementation/windows-13-15-audit.md) |
| **P2** | W-11 本机无 cmake / 编译链时的重打包路径 | macOS 本地输出与 CI 分工明确 | 已恢复显式 `packaging/build.ps1 -SkipNative`：仅接受 `dist/native/momo-audio.exe` 与 `momo-media.exe` 预构建 helper，缺任一文件即拒绝；实际 clean package run 与 helper hash policy 仍需 release machine 验证 | [13-15](implementation/windows-13-15-audit.md) |

| **P0** | W-16 推送前回归阻断项 | CI Node 测试、full-validation hot-cache、原生媒体测试执行顺序 | Node 221/221 通过；full-validation 已准备 hot-cache 并改用 `--cache`；thin job 已在测试前构建 native helpers。helper 本机重编成功，媒体/FLAC 矩阵通过；GitHub Actions full-validation 尚未实际运行 | [16](implementation/windows-16-prepush-findings.md) |
| **P1** | W-17 Media Foundation FLAC 时长精度/长文件性能 | probe 与播放器时长优先从 FLAC STREAMINFO 读取总采样数；未知时回退解码计帧 | 已实现并通过 MSVC 重编；短/非整秒、未知总采样数回退、1 小时 probe 与 no-device player load/近尾 seek 均通过，长文件命令耗时低于 2 秒预算。真实声卡播放/seek opt-in 测试尚未执行 | [16](implementation/windows-16-prepush-findings.md) |
| **P2** | W-18 Windows 工具与文档一致性 | launcher 编码、过期 skip、包内 Torch DLL、验证数字 | `run-source.ps1` 已加 UTF-8 BOM；skip 原因已更正；Torch DLL 已传入 PyInstaller Analysis；隔离 full 构建成功并确认 11 个 DLL 入包；模型权重门禁已修正对 `torchaudio/models/*.py` 的误拒；Python/Node 记录已校正。正式 frozen smoke 仍待验证 | [16](implementation/windows-16-prepush-findings.md) |

## 2. 剩余工作顺序

```text
1. 推 main → 等 CI thin job（先构建 native helper → 全部测试 → 构建 → check_release_windows）
2. 手动 workflow_dispatch（full_validation=true）→ 等 full 构建 + gate + 模型 hot-cache + 离线分离 smoke
3. 两包都绿后：定版本号（当前 1.6.14 含未发布改动）+ 写 CHANGELOG → 打 tag v<ver>-win
   → 删/替换旧草稿 release（挂的仍是 1.6.12 zip）→ 上传 momo_uta-<ver>-win-x64-{thin,full}.zip + momo_uta-<ver>-checksums.txt + VERSIONS
4. 实机验收：冷缓存首次模型下载/重试、真实声卡播放/seek、目标 Windows 版本 frozen 启动
5. （可选，非阻塞）update.py 的检查更新仍指向 mac 仓库，Windows release 不会被应用内发现
```

## 3. 明确不做 / 不照搬

```text
· mac 打包细节：.app-only 本地输出、DMG、notarize、Rosetta —— Windows 继续用 zip
· AVFoundation 实现 —— 只借 media 接口契约，不搬 Swift 代码
· 官网 —— mac 的 momo_uta_official 已经覆盖（1.6.20 已把 Windows 链接指向 momo_uta_windows），Windows 不再另做
```

## 5. 本轮 Windows TODO 停止边界

本轮完成 W-16/W-17/W-18 修复后，完整 Python suite：`Ran 709 tests; OK (skipped=26)`；Node 测试 221/221 通过。Windows native helper 已通过 VS Build Tools 随附 CMake/MSVC 重建；FLAC 时长优先读取 STREAMINFO，总采样数未知时才回退解码计帧。短时长/未知样本数回退，以及 1 小时 probe 与 no-device player load/近尾 seek 回归均通过，低于 2 秒命令预算。真实声卡测试、GitHub Actions full-validation 仍未执行。W-01/W-03/W-04/W-05/W-07/W-08/W-11/W-12 的冷缓存、frozen 包、目标系统、远端发布和无 CMake 重打包事项仍按 [completion boundary](implementation/windows-todo-completion-boundary.md) 中的限制处理，不把它们误报为正式发布验收。

## 6. 相关历史与完成证据

- 旧 Windows 开发方案：[docs/historical/windows-开发方案.md](historical/windows-开发方案.md)（记录到 1.6.13：UMX-HQ 尝试、自建 FFmpeg 尝试与回滚）
- Windows 1.6.14 切回 Demucs 见 `CHANGELOG.md` 的 1.6.14 段
- macOS 更新审计：macOS 仓库 `docs/audits/从1.6.12开始的更新审计-2026-12-11.md`
- macOS 媒体契约：macOS 仓库 `docs/reference/media.md`（Windows 方案 01 对齐其接口/回退语义）
- 发布远端 main、tag、草稿 Release、版本与资产均是时变信息；方案 03 明确要求发布前实时核验，不以本地提交/tag 推断远端状态。
- 每项完成需记录：实现 commit、测试命令与结果、目标 Windows 版本/build、架构、构建/包 SHA-256；候选验证与公开发布是不同阶段。未测格式/系统/冷缓存下载明确标为未验证，不外推支持结论。
