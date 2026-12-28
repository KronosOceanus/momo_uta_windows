# Windows TODO 完成边界

> 状态说明（2026-12-26）：本报告是 1.6.x 轮次的停止边界；当前 1.7.0 工作树的实现与验证状态见 [Windows 待办](../windows-todo.md) 与 [1.7.4 对照清单](../1.7.4/windows-todo.md)。

本报告记录本轮本地 Windows 工作的停止边界：哪些已实现或已审计，哪些在没有不同环境或远端发布决定的情况下**不能如实标为完成**。

## 已实现且本地已验证

- **W-04**：模型 checkpoint 已从构建/spec 中移除；应用自有的 Torch/Hugging Face 缓存、后台预取、首次使用的共享等待、模型状态接口/界面状态与禁止随包权重的测试均已存在。full 冷缓存网络下载与 frozen 包 smoke 仍取决于环境。
- **W-05**：native/auto/ffmpeg 后端语义与 Windows Media Foundation 路径仍由已有的架构/媒体测试覆盖。没有拷入任何 macOS AVFoundation 代码。
- **W-06**：人声完成后的同 UID 权威歌曲重读、LRC 波形刷新、旧视图防护、不重载音源。
- **W-09**：`LibraryState`、稳定的 owner 容器、带校验的 reset/snapshot API、owner 锁/日志、生产代码的 missing snapshot 读取。兼容别名暂时保留，因为现有测试套件仍有直接重绑 fixture 的写法。
- **W-10**：`JobState`、`JobSnapshot`、带类型的 jobs 快照 API、已有的 `ProbeResult`，以及轻量契约测试。
- **W-12**：source/state 双根与 bootstrap 行为此前已实现，仍由已有的路径/配置测试覆盖。
- **W-13**：jobs 运行时对齐审计未发现需要重写的额外源码缺口。
- **W-14**：已审计缓存/权威数据边界，并记录 Windows 的状态根/模型缓存边界。
- **W-15**：安全的 `packaging/clean-dist.ps1`，支持 `-WhatIf`、变体选择、containment 校验，并保护 native/build/缓存/状态边界。

## 依据

```text
W-09/W-10/W-13/W-14/W-15 专项通过：66 passed
历史完整 Windows Python 全量：Ran 702 tests，OK（skipped=25；677 项未跳过）
本轮完整 Windows Python 全量：Ran 709 tests，OK（skipped=26；其中新增的声卡 FLAC 播放测试因未启用硬件集成而跳过）
Node 全量测试：221 passed，0 failed
CMake/MSVC：使用 VS Build Tools CMake 和本地依赖缓存编译两种 native helper 成功
FLAC 矩阵：0.25、0.5、0.8、1.0、1.5、2.7 秒均精确 probe 通过；媒体格式矩阵 3 项通过
full PyInstaller：隔离构建成功，torch/lib DLL 已确认进入 _internal/torch/lib/
尚未执行：真实设备播放/seek opt-in 测试、远端 full-validation 工作流和 frozen 离线分离 smoke
```

FLAC 时长优先走 STREAMINFO、未知总采样数回退计帧；本机新编译 helper 的短/非整秒和 1 小时 probe/player load+seek 测试均通过。真实声卡播放/seek 测试仍未启用，设备级端到端行为尚未验收。

## 本地无法完成

- **W-07/W-11**：干净的 frozen thin/full 包重建与无 CMake 重打包需要目标打包工具链与 native 产物策略。门禁保持在现有状态，不记录任何伪造的打包结果。
- **W-08**：远端 tag / release / 资产 / 校验和需要发布负责人现场确认。本地文件无法证明远端发布状态。
- **W-04 冷缓存**：成功/失败/重试行为取决于配置的 Hugging Face 镜像的稳定网络访问，以及干净的目标状态根。
- **W-01/W-03/W-12 frozen 验收**：目标 Windows 版本与干净的 frozen 启动需要单独的发布机/运行环境。

提交中不包含 `data/lyrics/` 或 `experiments/vocal-model-ab/` 下的运行期生成数据。用户恢复后续工作时，下一步安全动作是：要么把剩余测试从 W-09 兼容别名迁走，要么跑目标机器的发布验收清单；不要把上述依赖环境的条目从当前工作区声明为已完成。
