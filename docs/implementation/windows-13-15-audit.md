# Windows 发布工具审计（W-13 / W-14 / W-15）

> 状态说明（2026-12-26）：本文记录当时的 release tooling 审计；`clean-dist` 现已随 1.7.0 full-only 改为 `full|all`，只清当前版本 full 产物并保留历史版本与 `VERSIONS.txt`（见 [Windows 待办](../windows-todo.md)）。

## 范围与依据

本审计把当前 Windows 实现与 macOS 参考实现做对照，但**不把 macOS 的历史记录、未实际运行的打包测试当作 Windows 的证据**。仓库不要求 mypy/pyright；Windows 实现继续保留 Media Foundation 边界。

## W-13 jobs 运行时对齐

| 契约 | Windows 依据 | 结果 |
|---|---|---|
| 共享的 `kind+key` 复用 | `core/jobs.py::start()` 对排队中/运行中的任务去重 | 已有 |
| 显式活动上限 | 在 jobs 锁内统计 `max_active` | 已有 |
| 取消 / canceling 重试边界 | `block_canceling`、取消回调、终态取消测试 | 已有 |
| 超时 / 取消检查点 | `checkpoint()` 与各 service 的截止时间 | 已有 |
| 提交门 | `begin_commit()` 让取消/截止与不可逆写入串行 | 已有 |
| 旧同步接口兼容 | `service/jobs.py` 与异步 HTTP 测试覆盖 wait/pending 行为 | 已有 |
| 关闭时的接纳处理 | `stop_accepting()` 与 shutdown 测试 | 已有 |
| 人声完成后的刷新 | 同 UID 的权威歌曲重读 + LRC 波形刷新 | 已有（W-06） |

本审计没有发现需要进一步重写 jobs 运行时的依据。剩余的不确定性在目标机器上的真实长时任务行为，不是静态可查的 parity（对齐）缺口。

## W-14 缓存 / 权威数据边界

- 权威的歌曲/曲库数据仍在 library/index 与 curated 状态中。
- 歌词、注音、波形、人声都是运行期缓存；波形/人声的发布是原子的，未完成的产物按未命中处理。
- W-12 把可写运行数据走 `STATE_DATA`，源资源仍在 `SOURCE_DATA` 下。
- W-04 把 Torch / Hugging Face 缓存走应用自有的状态缓存路径，不打包 checkpoint。
- 已检查缓存清理实现与参考文档对 Windows 状态根的用法；不迁移现有的 `data/lyrics/` 或实验用运行数据。

未验证的边界：冷缓存下的模型下载/重试、frozen 包启动、目标 Windows 版本行为，仍需真实发布环境与网络条件验证。

## W-15 发布工具

`packaging/clean-dist.ps1` 现在提供 Windows 原生的、支持 `SupportsShouldProcess` 的清理命令。它接受 `thin`、`full` 或 `all`，只删除 `dist/win64` 下生成的 app 目录、ZIP 归档和发布摘要，校验路径 containment（包含关系），并显式保护 native helper、`build/`、模型缓存与用户状态。正式清理前请先跑 `-WhatIf`。

`packaging/build.ps1` 也支持显式 `-SkipNative` 重打包：要求 `dist/native/momo-audio.exe` 与 `momo-media.exe` 已预构建存在，缺任一个就拒绝继续。这样可以避免静默重编或接受不完整的 native 产物。helper 的哈希/签名策略以及一次完整的干净打包仍需在发布机上验证。

现有构建器继续输出变体/版本/提交元数据、SHA-256 校验和与包门禁。W-15 不执行远端发布操作，也不删除 native helper 产物。

本审计对本地可观察的源码/工具层已经完成。在上面的未验证项实际跑完并记录之前，不要把 W-13/W-14/W-15 声明为 frozen 包或远端发布验收。
