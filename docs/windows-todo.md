# Windows 待办（追平 macOS）

> 更新：2026-12-26
> 对照基线：macOS v1.7.4（`D:\AI\momo_uta_macos\momo_uta-1.7.4`，2026-12-25）；Windows 最新已发布版本 = **1.7.0**（2026-12-28）
> 本轮待办：[docs/1.7.4/windows-todo.md](1.7.4/windows-todo.md)。以后每跟一个 macOS 版本，新建 `docs/<macOS 版本>/windows-todo.md`，本文件保留总索引、发布顺序与基线说明。
> 已实施（2026-12-26）：Windows 后续仅构建/发布 full x64 包（见 [1.7.4 W-29](1.7.4/windows-todo.md)）；1.6.22 已发布资产与 tag 保持不变。
> 证据限制：macOS 快照（`D:\AI\momo_uta_macos\momo_uta-1.6.21` / `momo_uta-1.7.4`）都没有 `.git`，无法列逐提交 diff；本轮以两份快照的文件 diff + macOS CHANGELOG 1.6.22~1.7.4 整理，不把 Windows 仓库历史冒充 macOS 历史。
> 1.6.21 轮的历史方案：[12：对照 macOS 1.6.21](implementation/windows-12-macos-1.6.21-sync.md)
> 对照材料：macOS `docs/reference/media.md`、`docs/reference/vocals-jobs.md`、`docs/implementation/原生媒体解码方案A/B`、`docs/implementation/异步任务刷新机制盘点与人声状态更新-2026-12-11.md`、library/typed-contracts 两份 2026-12-13 实施方案及 v1.6.19 发布审计。
> 移植原则：借已落地的契约与有记录的行为，不搬 macOS 专属实现；macOS 未验收项（如冷缓存首次模型下载）在 Windows 上仍视为未验证。
> 本文只记录 **Windows 独有** 或 **Windows 尚未跟上 macOS** 的事项。
> macOS 共有的架构、nhlrc、HTTP API 等说明在 macOS 仓库的 `docs/`（本仓库不再保留这些文档）；Windows 环境、路径与构建见 [windows-environment.md](windows-environment.md)。
> 已完成的 Windows 历史方案见 `docs/historical/windows-*.md`。

## 0. 当前结论

macOS 1.7.4 本身是无功能变更的维护版；本轮对照范围为 macOS 1.6.21 → 1.7.4。本轮待办见 [docs/1.7.4/windows-todo.md](1.7.4/windows-todo.md)：W-19～W-30 实施完成；W-31 全量 Python/Node 基线已复核，W-32 Windows 文档与目录惯例已同步。Python 826/28、Node 333/333（20 个文件）；hosted full-validation 与目标 GUI/MOTW 验收仍待目标环境执行。

Windows 最新已发布基线为 1.7.0（2026-12-28）。当前 Python 全量验证为 **Ran 826 tests，OK（skipped=28）**；pyflakes、check_arch 与 check_js 通过。20 个 Node 测试文件 **333/333 passed**（`--experimental-vm-modules`）。功能闭环审计报告见 [1.7.4/windows-functional-closure-audit.md](1.7.4/windows-functional-closure-audit.md)。隔离目录中的 full PyInstaller build 与 frozen `--momo-demucs --help` 通过。GitHub full-only workflow 尚未在 hosted runner 实际执行；冷缓存模型下载和真实声卡/GUI 验收仍待目标环境验证。

## 1. 本轮待办索引（macOS 1.7.4）

| 编号 | 优先级 | 当前待办 | 详细方案 |
|---|---|---|---|
| W-19～W-21 | P0 | 伴奏双轨缓存、音频地址/桥接、界面与任务联动 | [只播伴奏与播放层方案](1.7.4/windows-todo.md#1-清单总览) |
| W-22 | P0 | PlaybackIntent、切源事务、loop/timeline 与 Views 收口 | [播放层意图与切源事务](1.7.4/windows-todo.md#1-清单总览) |
| W-23 | P1 | 已完成：移除 auto/ffmpeg 媒体后端，只保留 native | [W-23](1.7.4/windows-todo.md) |
| W-24～W-26 | P1/P2 | 生命周期拆分、importing 拆分、异常收窄 | [W-24～W-26](1.7.4/windows-todo.md) |
| W-27～W-28 | P1/P2 | demo/Demucs 发布校验、发布守卫 | [W-27～W-28](1.7.4/windows-todo.md) |
| W-29 | P1 | 已实施：full-only 构建/发布，Windows 版本元数据为 1.7.0（2026-12-28 发布） | [W-29](1.7.4/windows-todo.md) |
| W-30～W-32 | P2/持续 | 逐文件合入共享小修、测试移植、文档同步 | [W-30～W-32](1.7.4/windows-todo.md) |

旧 W-01～W-18 属于 macOS 1.6.21 对照轮次的历史记录，不再作为本轮差距表；相关 Windows 实现证据仍见 `docs/implementation/windows-*.md` 与完成边界文档。

## 2. 后续实施与发布顺序

```text
1. 按 docs/1.7.4/windows-todo.md 依序完成 W-19～W-32；实现与文档已同步，后续 bug 审计（P1/P2）的修复与测试已合入。
2. full-only Windows workflow 已配置：先构建 native helpers，再跑测试、构建 full 包与 package gate；推送 main 后确认 hosted CI。
3. 手动运行 workflow_dispatch full-validation，确认模型缓存准备与 frozen 离线分离 smoke 实际通过（尚未在本轮运行）。
4. 全部门禁与发布前守卫通过后，在干净提交上发布版本 1.7.0（2026-12-28 已完成；权重不随包、运行时候选缓存）；保留 1.6.22 已发布资产，不移动或覆盖历史 tag。
   仅发布 momo_uta-1.7.0-win-x64-full.zip、checksums 与 VERSIONS；发布前按 W-28 核验目标 tag/release，拒绝覆盖已有正式发布。
5. 目标环境验收：冷缓存模型下载/失败重试、真实声卡播放/seek、目标 Windows 版本 frozen 启动；记录构建与包 SHA-256。
6. 应用内 `update.py` 已指向 `KronosOceanus/momo_uta_windows` 并只接受 `v<ver>-win` tag；`api.py` 的 `open_url` 白名单同源。
```

## 3. 明确不做 / 不照搬

```text
· mac 打包细节：.app-only 本地输出、DMG、notarize、Rosetta —— Windows 继续用 zip
· AVFoundation 实现 —— 只借 media 接口契约，不搬 Swift 代码
· 官网 —— mac 的 momo_uta_official 已经覆盖（1.6.20 已把 Windows 链接指向 momo_uta_windows），Windows 不再另做
```

## 4. 当前验证状态与边界

当前本地验证：Python **Ran 826 tests，OK（skipped=28）**；pyflakes、check_arch、check_js 通过；20 个 Node 测试文件 **333/333 passed**（`--experimental-vm-modules`）。W-19～W-32 的本地实现与文档闭环已记录；本次功能闭环审计见 [1.7.4/windows-functional-closure-audit.md](1.7.4/windows-functional-closure-audit.md)。但真实声卡/目标 GUI/MOTW、hosted GitHub Actions full-validation、当前正式 release tree/ZIP 与冷缓存模型网络获取尚未在目标环境验收，详见 [本轮清单](1.7.4/windows-todo.md)。历史 native-helper 构建/播放 smoke 证据按各 W 项记载，不替代当前正式包和目标设备验收。

## 5. 相关历史与完成证据

- 旧 Windows 开发方案：[docs/historical/windows-开发方案.md](historical/windows-开发方案.md)（记录到 1.6.13：UMX-HQ 尝试、自建 FFmpeg 尝试与回滚）
- 历史：Windows 1.6.14 切回 Demucs 见 `CHANGELOG.md` 的 1.6.14 段
- macOS 更新审计：macOS 仓库 `docs/audits/从1.6.12开始的更新审计-2026-12-11.md`
- macOS 媒体契约：macOS 仓库 `docs/reference/media.md`（Windows 方案 01 对齐其接口/回退语义）
- 发布远端 main、tag、草稿 Release、版本与资产均是时变信息；方案 03 明确要求发布前实时核验，不以本地提交/tag 推断远端状态。
- 每项完成需记录：实现 commit、测试命令与结果、目标 Windows 版本/build、架构、构建/包 SHA-256；候选验证与公开发布是不同阶段。未测格式/系统/冷缓存下载明确标为未验证，不外推支持结论。
