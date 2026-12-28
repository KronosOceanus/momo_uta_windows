# Windows 1.7.4 功能闭环审计（W-19～W-32）

日期：2026-12-26  
范围：`docs/1.7.4/windows-todo.md` W-19 至 W-32 的实现调用链、持久化/请求边界、失败/取消、Windows 专项、发布/打包和文档闭环。该审计以源码走查和自动化回归为证，不等价于当前正式发布包、GUI/MOTW、真实设备或 hosted CI 验收。

## 结论摘要

原审计发现并修复 4 项实际闭环缺口；后续复核又确认并修复以下 2 项 Windows 启动/CI 闭环问题，均有回归覆盖：

1. schema-2 vocals waveform 请求过去读取旧固定名 `vocals.wav`，成功分离后会静默退回 mix；现改为读取 manifest 指定的 `vocals-<generation>.wav`。
2. full frozen 包中显式 `MOMO_DEMUCS` 过去可能被内置 Demucs 优先级吞掉；现在有效外部命令优先，未设置时才走 bundled/module fallback。
3. 重叠的 `/api/vocals/model` capability probe 可由旧响应覆盖新重试状态；现在使用单调 probe sequence，过期成功/失败均不再提交。
4. release checker 过去不校验 checksum / `VERSIONS.txt` 是否绑定通过检查的 ZIP；现在要求 sidecar 存在并逐字节校验 SHA-256、版本、variant 与文件名。
5. Windows CLR 预检过去晚于 HTTP server 启动与模型预取；现在先 `_check_windows_clr()`，失败时不创建 server、不启动 prefetch。
6. workflow 的 GUI 子系统 Demucs help 命令过去使用 `&` + `$LASTEXITCODE`；现在 `Start-Process -Wait -PassThru` 并检查实际 `.ExitCode`。

除此以外，抽查的主要路径未发现新的阻断性缺陷。上述修复后的本地回归结果见“验证”。

## 逐域闭环审计

| 域 | 检查的完整路径 | 结论 / 边界 |
|---|---|---|
| W-19 双轨、cache schema 2 | 输入 probe → native Media Foundation 转 WAV → Demucs two-stems → vocals/accompaniment 格式校验 → generation 文件 → `meta.json` 原子提交 → cache status/cleanup | 闭环。缓存只接受 schema 2 且 manifest 两个文件齐全、contained regular files 与伴奏格式匹配；提交失败/取消不会切换 authority；legacy 文件保留，LRU 与任务锁序列化。新增修复：waveform service 现在也通过 schema-2 manifest 找 vocals generation。 |
| W-20 audio URL / native bridge | 严格解析 `/audio/<uid>?source=...` → library UID 解析 → mix/accompaniment manifest → native helper resolve → Range/HEAD/错误响应 | 闭环。只接受一个 `source=mix|accompaniment` 参数；非法 query 400、资源/cache 缺失 404；native 和 HTTP 共享 resolver。设备播放烟测是 opt-in，不代表每种目标设备都验收。 |
| W-21 accompaniment UI 与 vocals job | UI/K 输入 → playing UID preflight → capability/cache/job state → task request/cancel/retry → authoritative same-UID refresh → source switch | 自动化闭环。存在 intent/job-ID guard、user-cancel 不重试、可重试取消只重试一次、同 UID refresh 不由旧 payload 回滚。新增修复：model probe 同样 latest-wins。 |
| W-22 播放与切源事务 | source intent → load/seek/transform/loop reconcile → supersession/failure → timeline/view refresh | 自动化闭环。source transaction latest-wins；失败 target fail-closed，不回滚旧 URL；transport/waveform/view 通过 player-owned seek port，切换 viewed UID 前刷新 playing timeline。未做本轮 packaged GUI 实机操作。 |
| W-23 native-only 媒体 | 环境 backend 校验 → jobs 创建前阻止无效 backend → native helper 发现 → media probe/decode/transcode | 代码及 focused tests 闭环。Windows 继续 Media Foundation native helper；`auto`/`ffmpeg` 不兼容配置拒绝，包不携带 FFmpeg。当前目标机器完整 codec/device 矩阵不是 hosted/设备验收。 |
| W-24 app lifecycle / quit | 单实例锁 → MOTW → logging/data prep → CLR preflight → server → model prefetch → window → quit handshake → 幂等 teardown | CLR 失败在 `make_server()` 和模型预取之前抛出；回归验证失败时两者均不调用。运行时顺序与资源清理有 mocked/runtime 单测，Windows 私有入口与 CLI 兼容导出保留。目标 Windows 冷启动的 frozen WebView/CLR/MOTW 环境仍未复跑。 |
| W-25 importing | 路径收集/collision → UTF-8-SIG 严格候选读取 → 文件配对/选择 → 分阶段提交 → authority 保留 | 现有公开 API regression 证明 BOM、case-fold 路径冲突及 malformed UTF-8 不覆盖 authority；逐项处理允许 batch partial failure。进一步有价值的补测是单批次中注入一次写失败后，证明后续音频继续成功提交。 |
| W-26 exception boundaries | JSON/UTF-8 decode → 400；非 decode RuntimeError → HTTP 500 boundary；其余平台/第三方边界保留 | 已有 400/500 边界测试；没有发现需要扩大收窄范围的依据。 |
| W-27 package payload | spec 收集 → full frozen Demucs/native helpers/demo asset → tree/ZIP checker | 包规则和 checker tests 覆盖 full、native helpers、demo driver、no-FFmpeg/no-model payload 与 metadata。真实 release tree/ZIP 本轮未构建验收。 |
| W-28 manual release guard | exact Windows tag → remote tag check → auth/repository visibility → paginated releases → warning/refusal | 只读路径，HTTP GET + `git ls-remote`；fail-closed on API 404/errors/payload ambiguity；分页 HTTPS host 限制。测试全部 mock；没有查询或更改真实远端状态。 |
| W-29 full-only / cleanup | version source → full build → ZIP/checksum/VERSIONS → checker → cleanup | full-only builder/spec/checker/CI contracts一致；clean-dist只选择当前版本 full app/ZIP/checksum，保留历史版本与 `VERSIONS.txt`。checker现新增 sidecar/hash/version 绑定校验。 |
| W-30 shared behavior | missing-tools → native backend 提示 → 页面显示与版本注入 | focused backend/version tests通过；Windows native-only提示与 `window.__MOMO_VERSION` 注入并存。 |
| W-31 tests | Python + Node harness | 当前本地全量结果见下。Node 测试需 `--experimental-vm-modules` 才能让 `vm.SourceTextModule` harness 正常加载。 |
| W-32 docs | Windows TODO / release gate / root index / README | 修正了 root index 的旧计数与“W-31/W-32 仍在推进”旧文案；README版本标为当前未发布 1.7.0；本审计文档置于 `docs/1.7.4/`，未复制 macOS shared docs。 |

## 本次修复与覆盖

### 1. schema-2 waveform 不再误读 legacy path

`service/jobs.py::wave_request()` 现在对 `source="vocals"` 调 `VOC.cache_files(uid)`，只在有效 manifest 返回实际 generation stem 且仍是文件时准备 vocals waveform；没有可用 vocals stem 时保留原有 fallback 到 mix。`tests/test_jobs_service.py` 新增 manifest generation file 选择及无 cache / 无 vocals fallback 测试。

### 2. 外部 Demucs 命令优先级

`core/vocals.py::_demucs_cmd()` 现在先查经 `TOOLS.find_tool(..., "MOMO_DEMUCS")` 验证的显式命令，再选 frozen app 内置子命令，最后用 Python module fallback。避免 full spec 有内置 Demucs 时覆盖用户明确配置。`tests/test_vocals_demucs_command.py` 增加 frozen + module import success + external command 同时存在的优先级回归。

### 3. model capability probe 防旧响应覆盖

`static/vocals.js` 为每个 probe 记录 sequence；then/catch 只有当前序号可修改状态、poll retry 与 UI。`tests/vocals_ui.test.cjs` 用 deferred Promise 验证新 probe 成功后旧 probe 失败不会覆盖 capability。

### 4. release sidecar 闭环

`check_release_windows.py` 现在以 1 MiB 增量 SHA-256 校验当前 ZIP，要求 checksum sidecar 恰好绑定该 digest + archive filename，并要求 `VERSIONS.txt` 包含当前 `version`、`variant` 及相同 archive digest/name。避免对 full ZIP 使用一次性整包读入内存。`tests/test_release_windows.py` 覆盖匹配 sidecars、缺文件、错 hash、错版本/variant。

### 5. 文档状态清理

`docs/windows-todo.md` 原索引有新旧 W-31/W-32 状态和 783/28、256/256 历史数字与当前结论并存的问题，已统一当前首屏与验证边界；README顶栏更新为 `v1.7.0（未发布）`。旧历史段落若被明确标注为历史仍保留，不把旧运行记录伪装成当前结果。

### 6. CLR 预检恢复 fail-fast

`momo_uta_app/lifecycle.py::start_runtime()` 现在在同步数据/缓存准备之后、`make_server(0)` / `VOC.start_model_prefetch()` 之前调用 `_check_windows_clr()`。生命周期测试断言 CLR 先于 server/prefetch，并注入 CLR 失败以证明既不构建 server 也不启动模型预取；`test_win_launch_compat.py` 编码同样的顺序。

### 7. workflow 检查 Demucs help 进程实际退出码

`full-validation` 通过 `packaging/invoke-process.ps1`（内部 `Start-Process -Wait -PassThru -ErrorAction Stop`）启动 GUI 子系统可执行文件并检查实际退出码，不再依赖可能滞后的 `$LASTEXITCODE`；`test_workflow_windows.py` 与 `test_build_windows.py` 断言等待/退出码契约。随后的离线模型 smoke 仍是完整集成检查，使用 `subprocess.run(..., timeout=300)` 并校验 `vocals.wav` 与 `no_vocals.wav`（44.1 kHz 立体声）输出。

## 验证

- 本次补丁后的最终 focused set（jobs waveform / Demucs command resolution / release sidecars / build / cleanup）：**56 passed**；`pyflakes` 对涉及脚本/模块/测试通过。
- 最终 startup/workflow/package focused set（lifecycle、Windows launch compatibility、workflow、build、release）：**49/49 passed**；`pyflakes` 涉及文件及 `scripts/check_arch.py` 通过。
- 后续 bug 审计修复后的最终完整 Python suite：**Ran 826 tests，OK（skipped=28）**；`pyflakes src scripts tests`、`scripts/check_arch.py`、`scripts/check_js.py` 均通过。
- 后续 bug 审计修复后的完整 Node 20 文件 suite：**333/333 passed**（`node --experimental-vm-modules --test ...`），包含移植自 mac 1.7.4 的 player_view / vocals_frontend / playback_time / audio_engine / lrc_editor 测试与 waveform applyOffset 回归。
- 本机在加入干净树/commit 校验前完成过一次隔离 full 构建 + `check_release_windows.py` + 冻结 Demucs help + full GUI 全新状态启动冒烟；未在干净提交上重建正式 release tree/ZIP、未运行 GitHub hosted CI/full-validation、未连接真实发布远端、未执行 clean-dist 实际删除；无 target GUI/MOTW 或真实声卡验收声明。

## 剩余验收与建议

这些是明确的环境边界，不等价于已知代码 bug：

1. 发布前在 hosted Windows runner 运行完整 workflow/full-validation，并检查当前版本真实生成 ZIP/checksum/VERSIONS 通过新 checker。
2. 在目标 Windows 版本 frozen full 包做 MOTW/冷启动、模型 cache hit/cold network fetch、GUI 960px、模型 unavailable/retry、task/toast、真实声卡 playback/seek/source switch 验收。
3. 以真实 frozen full 包验证有效 `MOMO_DEMUCS` 外部 executable 的启动与双轨产出；本轮 precedence 由 mock 命令解析测试证明，尚非冻结包实机证明。
4. 可以继续补 batch import 单条失败后的后续条目成功集成故障注入、HTTP accompaniment 404 在 native source transaction 的 UI 呈现等边界用例；当前审计没有据此确认新的数据损坏或错误播放缺陷。

用户数据边界：本轮没有访问、编辑或清理 `data/lyrics/` 与 `experiments/vocal-model-ab/`；工作树此前已有这些路径的未跟踪/修改状态，本报告不把它们列入本次变更。
