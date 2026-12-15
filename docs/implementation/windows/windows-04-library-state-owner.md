# 方案 04：library 模块级状态 owner 化（W-09）

> 对应 TODO：W-09
> 参考：macOS 2026-12-13 的 `library模块级状态收口实施方案`

## 1. 现状（Windows 1.6.14）

`src/momo_player/core/library.py` 把可变内存状态放在模块全局：

```text
CACHE: dict
BY_UID: dict
LAST_MISSING: list[str]
_SCAN_LOCK
_SCAN_CHANGES
_SCAN_MATCH_STATUS
```

- 生产代码有直接读 `LAST_MISSING` 的调用方；
- 测试直接 seed / 断言 / 清空这些全局 dict，或用 fixture 临时替换模块全局。

## 2. 目标

```text
1. 所有可变状态与保护它的锁收进一个 owner（LibraryState dataclass），
   模块级 `_STATE` 单例拥有它
2. 现有模块函数签名与外部返回形状**不变**
3. 新增 `reset_library_state(...)` 作为测试 setup/cleanup 唯一入口
4. 新增 `missing_snapshot()` 替换 service 直接读 LAST_MISSING
5. 不重写扫描算法，不改持久化格式，不改变并发语义
```

## 3. 实施

### 3.1 LibraryState

```python
@dataclass
class LibraryState:
    cache: dict = field(default_factory=dict)
    by_uid: dict = field(default_factory=dict)
    last_missing: list[str] = field(default_factory=list)
    lock: threading.RLock = field(default_factory=threading.RLock)
    scan_lock: threading.Lock = field(default_factory=threading.Lock)
    scan_changes: dict | None = None
    scan_match_status: dict[str, str] = field(default_factory=dict)
```

- 内部所有读写改走 `_STATE`；
- 锁顺序固定：**扫描串行锁在外，状态锁在内**（沿用现有扫描 journal 顺序）；
- 慢操作（磁盘遍历、网络）不得被状态锁包住。

### 3.2 测试入口与 reset 契约

```python
reset_library_state(cache=..., by_uid=..., last_missing=...)
```

- 无参：清空全部 owner 状态。
- 仅传 `last_missing`：只替换缺失 UID，保留 cache 与 UID 索引。
- 仅传 `cache`：按 cache 插入顺序重建索引；重复 UID 默认最后一个条目胜出。
- 显式传 `by_uid` 必须同时传 `cache`；索引完整覆盖 cache 中 UID，value 必须是 seed 中对应 UID 的原对象（`is`），非等值副本；只传 `by_uid`、遗漏 UID 或不匹配对象在修改 owner 前抛 `ValueError`。
- 显式 `by_uid` 可选择重复 UID 中任意一个 cache seed 对象；不要把“所有运行时分支下 cache/by_uid 都共享对象 identity”写成不变量。
- `reset_library_state()` 是测试 setup/cleanup 入口，不作为生产业务清空曲库的 API；测试通过 `snapshot()` / `resolve()` / `idx_for()` / `missing_snapshot()` 断言可观察行为。
- 迁移可分阶段保留兼容别名，但 alias 必须指向 owner 同一容器，且在测试迁移完成后删除，不能形成双份状态。

### 3.3 service 与可观察快照

`missing_snapshot()` 替代 production service 对 `LAST_MISSING` 的直接读取，并在锁内复制 UID 列表。业务函数签名与外部返回结构保持不变；生产调用方不取得 owner 容器的可变引用。

### 3.4 并发锁边界

固定获取顺序为**扫描串行锁在外，状态锁在内**（沿用现有扫描 journal 顺序）。全量文件遍历、磁盘 I/O、网络/歌词查询不包在状态锁内。扫描期间的单条 refresh/add/delete 必须进入 journal，在扫描结果发布时按原语义合并，不能被旧扫描结果覆盖。

## 4. 涉及文件

| 文件 | 动作 |
|---|---|
| `src/momo_player/core/library.py` | `LibraryState` + `_STATE` + `reset_library_state` + `missing_snapshot` |
| `src/momo_player/service/*.py` | 读 `LAST_MISSING` 的调用点改 `missing_snapshot()` |
| `tests/test_library*.py`、`tests/_rows.py` 等 | 迁移到 reset 入口；不再 patch 全局 |

## 5. 验收

```text
□ 全部现有测试通过，业务函数 API、曲库 JSON/持久化格式及顺序不变
□ CACHE/BY_UID/LAST_MISSING/_SCAN_* 不再作为可变模块级出口；生产 service 用 missing_snapshot()
□ reset 的无参、仅 last_missing、cache 自动索引、重复 UID 最后胜出及显式 by_uid 校验均有测试
□ reset 和 `_publish()` 的索引 identity 有针对性测试；refresh live-copy 分支按真实语义覆盖，不假设全局 identity
□ 全量扫描期间读请求可继续；并发 refresh/add/delete 会合并而不被旧扫描覆盖
□ 锁顺序扫描锁 → 状态锁，无反向获取；慢磁盘/网络操作在状态锁外
□ 并发/扫描回归用例（test_library_rebuild_race / refresh / selective）全绿
□ 完整测试集通过；测试不再直接 seed/清空/patch 模块全局
```
