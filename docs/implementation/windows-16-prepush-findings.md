# Windows 推送前核查与修复计划（W-16/W-17/W-18）

> 状态说明（2026-12-26）：本文记录 1.6.22 推送前的检查与修复；CI 的 thin job 现为 full job（1.7.0 起仅构建 full），当前状态见 [1.7.4 对照清单](../1.7.4/windows-todo.md)。

## 已确认的问题

1. **Node 测试阻断**：CI 命令 `node --experimental-vm-modules --test tests/*.test.cjs` 在当前树实测 221 项中 217 通过、4 失败；失败来自人声 UI 测试替身缺少 `classList.remove()`。
2. **full-validation 参数过期**：工作流仍向 `check_full_smoke_windows.py` 传 `--repo`，脚本现要求 `--cache`；同时工作流没有准备热缓存。
3. **原生测试次序**：Windows 工作流先跑测试、后构建 native helper；依赖 `media.media_path()` 的 probe/waveform/vocals 测试会在干净 CI 上跳过。
4. **FLAC 时长兜底缺失**：原实现依赖 `MF_PD_DURATION`，FLAC 的值存在不精确/缺失风险；此前通过全量解码计帧补精确长度，但长 FLAC 每次 seek 都会重扫。现改为优先读取 STREAMINFO 总采样数与采样率，仅未知时回退解码计帧。
5. **PowerShell 5.1 编码风险**：源码启动器含中文但 UTF-8 无 BOM，批处理通过 Windows PowerShell 5.1 调用。
6. **过期 skip 原因**：native audio HTTP bridge 的 M2 skip 文案、Windows process-tree coverage 的 M6 文案需重新核验。
7. **full PyInstaller DLL 收集风险**：`windows.spec` 先累积 Torch DLL 到 `binaries`，但 `Analysis` 参数却是 `binaries=[]`；须修正并通过干净 full 构建检查。
8. **文档数字过期**：最新 Python 全量输出为 `Ran 702 tests`、`OK (skipped=25)`，即 677 项未跳过；文档不得写成 701 passed。

- **已修复 Node fixture**：两个 `classList` 替身均实现 `remove()`；针对性 4 项测试通过，全量 Node 测试为 221 passed、0 failed。
- **已修复 full-validation workflow**：准备 Hugging Face 模型 hot-cache，下载 smoke 所需两个文件，改用 `--cache build/full-model-cache`；新增静态回归测试。尚未在 GitHub Actions 真正运行该作业。
- **已调整 CI 原生测试顺序**：thin job 在测试前用 CMake 构建 `dist/native` 下的两个 helper；新增顺序回归检查。
- **已优化并本机验证 FLAC 时长/性能**：`momo-media` 与 `momo-audio` 读取 STREAMINFO 总采样数，不再为常规 FLAC 全文件解码计时；只有总采样数未知时 probe/播放器回退解码帧计数。短时长和未知总采样数回退测试通过；1 小时 FLAC probe、no-device player load/近尾 seek 均低于 2 秒命令预算。
- **已修复其他工具项**：`run-source.ps1` 已加 UTF-8 BOM；过期 skip 原因已更正；`windows.spec` 已把收集到的 Torch DLL 传入 `Analysis`。
- **full 包门禁发现并已修复误报**：首次对隔离 full 包运行模型权重 denylist 时，因粗略匹配任意 `/models/` 而误拒 `torchaudio/models/*.py`。现仅拒绝应用级 `models/`、`_internal/models/`、归档根下的 `momo-uta-*/models/` 及权重扩展名；单测与实际包树均通过，实际 11 个 Torch DLL 位于 `_internal/torch/lib/`。
- **仍需真实目标环境验收**：opt-in 声卡播放/seek 测试未启用；GitHub Actions full-validation 的模型下载和 frozen 离线分离 smoke 尚未实际运行，目前只有 workflow 静态回归检查。

## 最新验证结果

- CI 等价 Node：221 passed，0 failed。
- 完整 Python suite（native helpers 可用）：Ran 709 tests，OK（skipped=26；其中一个声卡播放 FLAC 测试因未启用硬件集成而跳过）。
- Windows Media Foundation 矩阵：probe/PCM/WAV 全部通过；FLAC 6 个时长点误差不超过 2 帧。
- CMake/MSVC：使用 VS Build Tools 随附 CMake 与本地已缓存的固定依赖构建成功。全新 FetchContent 配置曾因 GitHub 连接重置失败，故本轮编译依赖本机缓存。
- 隔离 full PyInstaller 构建成功，Torch DLL 实际出现在 `_internal/torch/lib/`。
