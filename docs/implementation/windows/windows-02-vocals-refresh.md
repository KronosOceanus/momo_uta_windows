# 方案 02：人声任务完成后的状态刷新（W-06）

> 对应 TODO：W-06
> 参考：macOS 1.6.19 的「人声任务完成后重读服务端状态」（`service/jobs.py` + `static/vocals.js`）

## 1. 现状（Windows 1.6.14）

- `service/jobs.py::run_vocals()` 持有本次 VOC ticket，并轮询 `VOC.status(uid, ticket=ticket)`；VOC 只有在转码、分析、meta/cache 提交完成后才把 ticket 置为 `done`。因此这里不应描述成“返回提交前的旧快照”。
- job 终态 `result` 含 VOC ticket 完成结果；前端按 job id 轮询，任务完成时更新状态 chip，并在 LRC 模式重载波形。
- Windows 1.6.14 已将 vocals 的等待预算改为覆盖后端排队与执行超时；这修复了此前通用 60 秒等待早于长任务结束的问题，但**不等同**于 macOS 1.6.19 增加的 done 后权威歌曲 payload 重读。
- macOS 的排查结论是：直接发起且正常完成的 job 理论上已能更新 chip；用户问题未能仅凭静态审查定位，但因无全局任务完成通知，已增加定向 `refreshSong(uid)`，防止 job result 与持久化歌曲视图不一致。Windows 采用同一防陈旧设计，不宣称这是已证实的唯一根因。

参考：macOS `docs/implementation/异步任务刷新机制盘点与人声状态更新-2026-12-11.md`，以及 `docs/reference/vocals-jobs.md` 中任务结果与生命周期约定。

## 2. 要做的

### 2.1 服务端：保留现有生命周期语义

Windows 当前已在正确提交之后完成 VOC ticket，service 返回该 ticket 的终态结果。除非实现时的回归测试证明 ticket 与持久化 cache 有竞态，否则**不额外把 `run_vocals()` 改成重新 `VOC.status(uid)`**；如果需要显式确认缓存权威值，应在 job 完成且提交结束后读取，不得读取另一轮重试的 ticket 或改变取消归属。

```text
VOC done = 分离 / 后处理 / 分析 / 缓存提交全部完成
job done  = 外层 job 发布相同执行结果
```

取消、失败、`block_canceling`、`max_active` 和提交锁语义保持不变。

### 2.2 前端：成功后重读当前歌曲的权威 payload

1. `createVocals()` 增加注入参数 `refreshSong(uid)`；由 `app.js` 组装，通过 `GET /api/song/<uid>` / `loadDocument` 那条只读歌曲资料路径获取服务端最新 payload。
2. job `done` 时先用 job result 更新 `state.status` 并 `paintVStatus()`；再尝试重读歌曲：

```js
state.status = result.result || {state:'done'};
paintVStatus();
if (refreshSong) {
  try {
    const song = await refreshSong(uid);
    if (isViewedSong(uid) && song && String(song.uid) === String(uid)) showSong(song);
  } catch (_) { /* 权威重读失败，保留成功 job 结果 */ }
}
if (isViewedSong(uid) && viewMode() === 'lrc') loadWave(true);
```

3. **只刷新仍在查看的同一 UID**；任务期间切歌、重开其他资料时，旧 job 不得覆盖当前歌曲。
4. `refreshSong` 是 view-only：不得调用 `loadSource`、重新绑定 audio source、重置进度或中断播放。
5. `paintVStatus()` 在每次绘制时先统一清除 `#vchip` 旧状态 class，再设置当前 class，避免 `vdone` / `vinst` 残留。
6. 权威 GET 失败不把 job 成功改成失败；保留 job result，允许之后重新打开歌曲时正常读取。

### 2.3 刷新机制边界

不新增全局 SSE/WebSocket/事件总线，不刷新整页或整份曲库。该改动只解决当前发起模块和当前歌曲视图的同步；其他页面/进程完成的 vocals job 仍由后续打开歌曲时的 `/api/song/<uid>` 获取，不承诺常驻视图自动订阅后台变化。

## 3. 涉及文件

| 文件 | 动作 |
|---|---|
| `src/momo_player/service/jobs.py` | 除非并发回归证明必要，不改现有 ticket 终态/提交语义；补充服务结果测试 |
| `src/momo_player/static/vocals.js` | 注入 `refreshSong`；完成后刷新、UID 防护、LRC 波形刷新、chip class 清理 |
| `src/momo_player/static/app.js` | 组装只读 `refreshSong`，确保不走 `loadSource` |
| `tests/test_jobs*.py` | 验证 VOC cache 提交早于 job done，取消/失败语义不变 |
| `tests/vocals_ui.test.cjs` | 成功后重读、纯音乐状态、刷新失败保留结果、切歌不覆盖、LRC 刷波、不重载播放源、chip class 无残留 |

## 5. 当前实现与验证

已完成：

- `createVocals()` 注入 `refreshSong(uid)`，成功 job 先显示 job result，再读取 `/api/song/<uid>`。
- 只有当前仍查看同一 UID 时才应用权威 payload；GET 失败保留成功 job 结果。
- 不调用 `loadSource`；LRC 模式仅刷新人声波形。
- `#vchip` 每次绘制先清理旧 class，避免完成/纯音乐状态颜色残留。
- `tests/test_vocals_frontend.py` 覆盖刷新接线、UID 防护和不重载音源；完整 Python suite：`692 passed, 25 skipped`。
- `node --check src/momo_player/static/app.js` 与 `vocals.js` 通过。

仍需：真实浏览器交互下验证任务期间切歌、播放中完成和前端缓存刷新；这些不由静态源码测试替代。
