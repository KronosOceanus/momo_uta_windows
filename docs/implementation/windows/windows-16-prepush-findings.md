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

## 修复次序与边界

按 W-16（Node、CI smoke/cache、helper 测试次序）、W-17（FLAC duration）、W-18（编码、skip、spec、文档）逐项处理。每项先复现/核验，再改代码、测试和文档；每阶段提交。native helper 若不能在当前机重新编译/运行，将实现标记为待目标机验证，不宣称修复完成。严禁将 `data/lyrics/` 或 `experiments/vocal-model-ab/` 的运行时数据纳入提交。

## 当前初始证据

- CI 等价 Node：221 项，217 passed，4 failed（4 项皆为 `classList.remove is not a function`）。
- Python：702 total，25 skipped；非 skipped 为 677。
- `run-source.ps1` 当前 UTF-8 无 BOM。
- `windows.spec` 的 Analysis 明确传入空 `binaries=[]`。
