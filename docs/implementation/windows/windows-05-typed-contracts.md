# 方案 05：JobSnapshot / ProbeResult 静态契约（W-10）

> 对应 TODO：W-10
> 参考：macOS 2026-12-13 的 `动态载荷静态契约最小实施方案`

## 1. 现状（Windows 1.6.14）

- `src/momo_player/core/jobs.py` 的对外快照是普通 `dict`，状态字段靠字符串约定；
- `core/media.py` 落地方案 01 后，`probe()` 成功值也是普通 `dict`；
- 仓库 dev 依赖只有 pyflakes，无 mypy/pyright，也没有结构化契约测试。

## 2. 目标与边界

```text
只给两个高频跨层边界加静态契约：
  1. 统一后台任务快照（core/jobs.py）
  2. 原生媒体 probe 结果（core/media.py，随方案 01 引入）
不引入 mypy/pyright；不改 HTTP JSON 字段；
不迁移歌词行或 library item；不重写任务状态机。
```

## 3. 实施

### 3.1 Job 快照

`core/jobs.py`：

```python
from typing import Literal, TypedDict

JobState = Literal["queued", "running", "canceling", "done", "failed", "canceled"]

class JobSnapshot(TypedDict):
    # core/jobs._copy() 稳定公开快照：这些 key 存在，nullable 表示值可为 None。
    id: str
    kind: str
    key: str
    state: JobState
    stage: str           # 执行器阶段名保持 str，可扩展
    error: str | None
    error_code: str | None
    result: object | None
    since: float
    updated: float
    committing: bool
```

若某公开 API（如 `get()` / `wait()`）可返回 `None`，在**函数返回类型**标为 `JobSnapshot | None`，不要通过让快照字段可选来表达“任务不存在”。若实现核查发现个别字段在合法快照中确实会省略，只将该字段显式标记为 `NotRequired[...]`，并先用实际输出测试固定此契约。不同 job kind 的 `result` 若未来需精确化，另立按 kind 区分的契约，不在此改 JSON 或状态机。内部 `_cancel`、`_cancel_requested` 等私有控制键不属于公开快照。

- 为快照复制函数与公开读取/写入 API 标注类型；
- 保留 dict/JSON 形状与运行时行为，不换成 dataclass；
- 必需与 nullable 区分：`error` 是必需 key 但初始可为 `None`，不是可省略字段。

### 3.2 ProbeResult

`core/media.py`：

```python
class ProbeResult(TypedDict):
    duration: float
    sampleRate: float
    channels: int
```

`probe()` 返回该类型；保留既有 JSON 解码与数值校验，校验后集中构造结果，
不让未经校验的 helper JSON 直接进入业务逻辑。

### 3.3 轻量契约测试

```text
tests/test_job_contract.py
  - JobSnapshot 必需字段及 nullable 值与合法运行时快照一致
  - 公开快照不含 `_` 开头的内部控制键
  - state 仅取已定义的 Literal 值；按实际 API 检查返回 `None` 的情况
  - 检查公开 API 返回注解，不将此测试等同于类型检查器

tests/test_media_contract.py（随方案 01）
  - ProbeResult 字段与 probe() 实际成功返回一致
  - 缺字段、非数值、NaN/Inf、负 duration、非正 sampleRate/channels 等非法值被拒绝
```

不新增 CI 步骤或 mypy/pyright 依赖，测试随现有 `make test` 等价命令运行。契约测试能捕捉字段/字面值变更，但不检查调用点的静态类型正确性。

## 5. 当前实现与验证

已完成：

- `core/jobs.py` 增加 `JobState`、`JobSnapshot`，并为 `_copy()`、`get()`、`wait()` 标注公开快照类型。
- `core/media.py` 已保留 `ProbeResult(TypedDict)`，其字段与原生 helper JSON 契约不变。
- `tests/test_job_contract.py` 验证状态字面值、快照必需字段、私有控制键过滤和 ProbeResult 字段。
- jobs/media/contract 定向测试：`25 passed`。

边界：本项目不引入 mypy/pyright；轻量测试只能验证运行时形状和注解存在，不能替代完整静态类型检查。
