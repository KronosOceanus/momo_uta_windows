# Windows 推送前核查与修复计划（W-16/W-17/W-18）

## 已确认的问题

1. **Node 测试阻断**：CI 命令 `node --experimental-vm-modules --test tests/*.test.cjs` 在当前树实测 221 项中 217 通过、4 失败；失败来自人声 UI 测试替身缺少 `classList.remove()`。
2. **full-validation 参数过期**：工作流仍向 `check_full_smoke_windows.py` 传 `--repo`，脚本现要求 `--cache`；同时工作流没有准备热缓存。
3. **原生测试次序**：Windows 工作流先跑测试、后构建 native helper；依赖 `media.media_path()` 的 probe/waveform/vocals 测试会在干净 CI 上跳过。
4. **FLAC 时长兜底缺失**：`momo-media-win` 与 `momo-audio-win` 都依赖 `MF_PD_DURATION`；前者拒绝非正 duration，后者把 duration 换算成总帧数。已确认缺少按解码帧数兜底；具体样本的误差须以重新构建后的 helper 实测为准。
5. **PowerShell 5.1 编码风险**：源码启动器含中文但 UTF-8 无 BOM，批处理通过 Windows PowerShell 5.1 调用。
6. **过期 skip 原因**：native audio HTTP bridge 的 M2 skip 文案、Windows process-tree coverage 的 M6 文案需重新核验。
7. **full PyInstaller DLL 收集风险**：`windows.spec` 先累积 Torch DLL 到 `binaries`，但 `Analysis` 参数却是 `binaries=[]`；须修正并通过干净 full 构建检查。
8. **文档数字过期**：最新 Python 全量输出为 `Ran 702 tests`、`OK (skipped=25)`，即 677 项未跳过；文档不得写成 701 passed。

## 修复进度与验证

- **已修复 Node fixture**：两个 `classList` 替身均实现 `remove()`；针对性 4 项测试通过，全量 Node 测试为 221 passed、0 failed。
- **已修复 full-validation workflow**：准备 Hugging Face 模型 hot-cache，下载 smoke 所需两个文件，改用 `--cache build/full-model-cache`；新增静态回归测试。
- **已调整 CI 原生测试顺序**：thin job 在测试前用 CMake 构建 `dist/native` 下的两个 helper；新增顺序回归检查。
- **已改 FLAC 实现和测试**：probe 对 `.flac` 文件通过解码帧数计算时长；播放 helper 在载入 FLAC 时统计输出 PCM 帧并回到目标位置；格式矩阵现在不再放行任意 probe 错误，并要求 0.25 秒 FLAC 时长误差不超过 0.02 秒。
- **已修复工具/审计项**：`run-source.ps1` 已加 UTF-8 BOM；过期 skip 文案已改成当前平台原因；`windows.spec` 将已收集的 Torch DLL 传入 `Analysis`；文档 Python 数字已更正。
- **未完成的验证**：当前机器找不到 `cmake` 与 MSVC 编译器，不能重建 native helper。现有旧 helper 的 FLAC 矩阵仍按预期失败；新的 C++ 改动必须在带 CMake/MSVC 的 Windows CI/发版机编译后运行验证，不能据源码修改宣称已修复。

## 初始复现证据

- Python 回归：设置 `MOMO_MEDIA` 指向不存在的 helper 以避免旧二进制误导 FLAC 结论，完整套件为 Ran 704 tests / OK（skipped=32）；本轮新增的 workflow/spec 测试包含在其中。因该环境变量，native helper 集成项会被跳过，不能作为媒体端到端验收。
- CI 等价 Node：修复前 221 项中 217 通过、4 失败（均为 `classList.remove is not a function`）；修复后 221 项全部通过。
- 本机 CMake/MSVC 不在 PATH 中，C++ 改动目前只有源码审查，没有编译或 helper 实测。
