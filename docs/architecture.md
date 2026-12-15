# 架构与边界

> 当前代码快照。读者：要加功能、改数据流、判断“这段代码该放哪”的维护者。
> 本文只写边界和流程；字段格式、翻译规则、播放器状态机放专题文档。

## 0. 三十秒版本

```text
桌面应用 = pywebview 窗口 + 本机 HTTP 服务

依赖向下：
  app → http → service → core → yomi

请求：
  app.js / feature owners → HTTP → service → core / yomi → data/

三条硬约束：
  1. 数据有唯一归属
  2. 异步结果必须能判断归属
  3. 权威文件和可重建缓存不能混写
```

## 1. 分层与依赖规则

### 1.1 依赖图

```text
momo_uta_app        桌面壳：起服务、开窗口、文件对话框、全局热键
        │
        ▼
momo_player.http       路由、静态文件、Range、页面装配
        │
        ▼
momo_player.service    单曲、歌词、歌单、任务、主题的编排
        │
        ▼
momo_player.core       数据、文件、缓存、网络、进程
        │
        ▼
momo_yomi              注音计算与运行时资源
```

```text
允许向下跨层，不允许反向。
```

`scripts/check_arch.py` 实际检查的禁止前缀：

```text
momo_yomi       × momo_player* / momo_uta_app
core               × service / http / app
service            × http / app
http               × app
```

歌词实现还有模块级的静态导入检查。匹配器、缓存、来源和自动匹配按各自的依赖范围引用实现子模块。曲库、导入和服务层也直接依赖所需的子模块，歌词包入口不再转发函数。`lyrics.http` 允许直接依赖 `core.platform_win.console`，仅用于 Windows 子进程/Job Object 生命周期与匿名管道兼容；不扩展其他歌词模块的 core 依赖。

检查器分析 Python 静态导入：

```text
· 不检查运行时动态 import
· 不检查行为
· 不检查前端
```

团队约定比检查器更细：

```text
HTTP 直接 import core 是允许的；
routes 中确实有 library / diag 这类只读辅助引用。
默认仍优先 service，直接引用 core 只用于协议层辅助。
```

### 1.2 请求链

```text
app.js / feature owners
  → /api/*
  → http.routes
  → service.*
  → core.*
  → momo_yomi 或 data/
```

`momo_uta_app` 不参与请求链。它只负责启动 HTTP 服务、创建窗口、提供本地文件对话框和系统级热键。

### 1.3 yomi 的定位

准确说法：

```text
注音引擎与运行时资源
```

不是严格的无 IO 纯函数包：

```text
config.py     读 config/defaults.json + data/config.json
paths.py      路径常量
annotate.py   延迟加载 Sudachi 词典
llm.py        可选的 LLM 网络调用
```

计算核心仍然是：

```text
annotate / romaji / render / kana / counters / invariants / thresholds
```

## 2. 数据归属

### 2.1 数据根目录

```text
Windows 当前数据根（已实施）：

```text
资源根 SOURCE_ROOT：开发 checkout；frozen bundle 的 PyInstaller _MEIPASS
资源 SOURCE_DATA：SOURCE_ROOT\\data；TABLES / CORPUS / CONFIG / EVAL 均固定在资源根
状态根 STATE_ROOT：开发 %LOCALAPPDATA%\\momo uta dev；frozen %LOCALAPPDATA%\\momo uta
状态数据 STATE_DATA：STATE_ROOT\\data；歌词、配置、歌单、导入、缓存、人声、日志和临时文件写入此处
覆盖优先级：MOMO_STATE_HOME → MOMO_HOME → NIHONCO_HOME → 模式默认值
ROOT / DATA 兼容别名指向 STATE_ROOT / STATE_DATA
```

新开发状态首次启动不会迁移、回读、扫描、覆盖或删除 checkout 中已有的运行数据。显式 `MOMO_STATE_HOME` 也覆盖状态路径，但不改变资源根。开发入口调用 `bootstrap()` 创建状态目录并复制缺失的默认 curated 字典；工具/eval 路径固定使用资源根，不跟随用户状态覆盖。
```

```text
本文表格里的 data/... 都相对于这个根目录。
只读表/静态文件在 checkout 或 Windows frozen bundle 内的资源目录，不在用户数据根。
```

### 2.2 权威数据

| 数据 | 身份键 | 写入者 | 删除后的行为 |
|---|---|---|---|
| `data/lyrics/*.nhlrc` | uid | `lrc_files`（经 service） | 写 disabled 文档，仍是用户选择 |
| `data/curated/playlists.json` | list id | `playlists` | 默认歌单仍存在 |
| `data/curated/song_meta.json` | uid | `song_meta` | offset 回到 0 |
| `data/curated/imports.json` | 音频路径 | `library` | 导入历史丢失 |
| `data/config.json` | 配置路径 | `user_config` | 回到 `config/defaults.json`；损坏时先备份 `config.json.bad-*` |

### 2.3 可重建缓存

| 数据 | 身份键 | 写入者 | 删除后的行为 |
|---|---|---|---|
| `data/cache/lyrics/*.json` | 标题 + 歌手 | `lyrics.cache`（由 `lyrics.automatic` 调用） | 重新联网匹配 |
| `data/cache/annotations/*.json` | 版本 + 行文本 + stored | `annotation_cache` | 重新注音 |
| `data/cache/wave/*.json` | 音频 + source + 参数 | `waveform` | 重新算峰值 |
| `data/cache/library_index.json` | 文件路径 | `library_index` | 重新扫库 |
| `data/cache/fingerprints.json` | 文件路径 | `fingerprint` | 重新算指纹 |
| `data/vocals/<uid>/` | uid | `vocals` | 重新分离（很贵） |

```text
data/cache 可随时删。
data/vocals 可重建，但成本高。
data/tables、data/sources、data/corpus、eval/ 是仓库/评测数据，不是播放器运行数据。
```

### 2.4 `.nhlrc` 内部

```text
正文       rows 顺序，权威
rows       lyric / blank / metadata
lines      读音，i(body) + lid + h + seg + tid
trans      翻译，i(body) + lid + h + text
trans_lang 翻译语言，缺省 zh
disabled   持久化的“用户删除了这首歌的歌词”
```

```text
i 是 body 行号，只负责锚定
lid 是行身份
tid 是 token 身份
blank / metadata 不进入 lines / trans
```

```text
正文、读音、翻译都属于权威歌词文档。
disabled 也是持久化用户选择，不是缓存。
```

### 2.5 身份

```text
uid   歌曲身份，也是 offset 的键
row.id 编辑器行身份
lid   歌词行身份，跨插入/删除/移动保持
tid   歌词 token 身份
idx   曲库展示位置，不是身份
key   历史字段，不再作为 offset / 身份
h     行正文变更检测，不是身份
i     正文锚点，不是身份
```

```text
lid/tid 只解决歌词编辑内部的身份；
它们不参与歌曲查找，也不进入 url。
```

### 2.6 歌词缓存与翻译

```text
data/cache/lyrics 里的 tlyric 只是抓取结果。
没有 .nhlrc 时，tlyric 可用于显示。
pick / 保存后，翻译才进入权威文档的 trans。
有 .nhlrc 但没有 trans 时，不自动回填缓存翻译。
```

### 2.7 歌词解析与保存链

```text
core.lyric_rows.parse_rows()
  → rows:
      lyric / blank / metadata
  → playable()
      lyric && t != null
      按时间排序，同时间按文档顺序

service.lyric_document
  → load_rows / save_rows
  → rows 直接读写

service.lyric_document.save_rows()
  → LRC.save_rows() 写 nhlrc
```

```text
新代码只有一套行模型：rows。
不再维护 body_rows / compact 两套权威行号。
```

## 3. 模块地图

### momo_yomi

```text
annotate       分词 → 片段 → 档位 → 整行注音
romaji         罗马音 / IME 键位
render         片段 → HTML
               [Yomi 注音原理](reference/yomi.md)
kana           假名判定
counters       数词读音
invariants     不变式
thresholds     设计阈值
config         运行参数
paths          路径常量
llm            可选 LLM 消歧
```

### core

```text
曲库     library / library_index / fingerprint
歌词     lyrics/ · 类型、规范化、匹配、文档、缓存、传输和来源适配器
格式     lyric_rows（nhlrc rows）/ lrc_doc（旧解析）/ lrc_files（权威写入）
注音     annotation / annotation_cache
歌单     playlists
属性     song_meta
导入     importing
任务     jobs / vocals
其它     waveform / fsio / diag / user_config
```

曲库的 `resolve()` / `snapshot()` 返回条目副本；调用方不修改已发布条目，匹配状态走 `set_match_status()`。全量扫描在曲库锁外收集文件，提交时在锁内合并扫描期间的增量导入和定向刷新，再裁剪索引并发布。歌曲 GET 从歌词文档派生载荷，不回写曲库标记。

### service

```text
song       单曲载荷、歌词持久化、读音编辑
lyrics     手动搜索、候选选用、懒匹配
lyric_document  nhlrc rows 读写、播放派生、按 lid 改读音
lrc        编辑、导入导出、备份、nhlrc/旧 API
playlist   歌单动作、导入、ui_offset
jobs       任务编排
settings   主题 / 播放模式校验与持久化编排
```

### http

```text
routes     路由、参数校验、JSON 结果
server     ThreadingHTTPServer
static     静态文件与 Range
web        页面装配 + 白名单 __CFG + fragment token + 配置警告 + data-theme
```

### app

```text
__main__   起服务、单实例锁、开窗口、文件对话框、退出前 flush
logsetup   日志轮转与异常钩子
hotkeys    macOS 全局快捷键
```

### 应用生命周期

```text
启动：
  抢 data/app.lock（单实例）
  → 日志初始化
  → bootstrap
  → 曲库 / vocals 清理
  → HTTP server
  → webview

退出：
  Cmd+Q
  → 前端 prepareShutdown()
  → LRC flush
  → 保存成功后退出 webview
  → 停止 HTTP 服务并关闭任务接纳
  → 请求取消尚未提交的任务，给清理留出 5 秒等待预算
  → 等待已进入不可逆提交的任务完成
  → flush 曲库索引，释放单实例锁

窗口关闭按钮：
  隐藏窗口，继续播放
```

### static

当前是原生 ES module，`player.html` 只有 `app.js` 一个入口：

```text
app.js                 组合根：owner / ports / workflows / boot
workflows.js           切歌、标注重置、退出/后台保存
shell.js               页面外壳、主题、全局错误提示
shortcuts.js           应用内快捷键；返回 destroy()
ui.js                  toast / dialog / lock / 格式化
library.js             曲库状态 owner（无 DOM）
library-view.js        曲库列表视图；mount 幂等
waveform.js            波形、视口、绘制、标记
vocals.js              人声任务与状态
lyrics/
  view-state.js        查看阶段 reducer + session token
  document.js          查看文档 owner
  reader-view.js       阅读视图 DOM / 读音编辑
  timeline.js          时间线纯函数
editor/
  rows.js              V2 行模型与纯变换
  view.js              编辑器状态 / 表格 / 交互
  session.js           保存、冲突、覆盖、flush
playback/
  native-audio.js      Swift helper 协议适配
  controller.js        音频时间 / seek / loop / 帧
  player.js            播放状态与命令，不直接访问 DOM
  player-view.js       播放条 / 刻度 / 控件 / 歌词高亮 / 交互几何
  player-values.js     播放视图与 owner 共用的纯格式化与取值规则
  transport-events.js  传输栏与音频事件
platform/
  http.js              fetch / 认证 / 诊断
  desktop.js           pywebview API
  momo-app.js          window.MomoApp bridge
  demo-api.js          __MOMO_DEMO_API__
```

禁止 `window.NH`、`installX(NH)` 和模块间 `NH.*` 查找。

## 4. 请求与数据流

### 4.1 GET `/api/song/<uid>`

```text
switchViewedSong / 查看文档 loadDocument
  → GET /api/song/<uid>
  → service.song.song_payload
  → service.lyric_document.load_rows
      nhlrc：rows
      其他文件（含 V1）：读正文，忽略旧尾部
      无 nhlrc：歌词缓存/旧路径
  → core.lyric_rows.playable
      按时间排序，同时间按文档顺序
  → core.annotation_cache.line_fields（逐行）
      命中：直接返回
      未命中：调用 yomi 引擎，再写缓存
  → payload lines：ruby / rm / ky / rmH / kyH / trans
```

```text
disabled 分支：直接返回空歌词，不注音、不联网。
```

### 4.2 手动搜索 `rematch`

```text
POST /api/jobs {kind:rematch, uid, duration}
  → service.jobs → service.lyrics.search_manual_candidates
  → 搜索并筛选候选元数据
  → GET /api/jobs/<id> 读取候选
```

候选正文和时间轴在 `pick` 阶段校验。正式手动重搜默认只查网易云音乐；QQ 适配器保留为备用来源，页面不提供入口。同步 `/api/rematch` 和 `/api/pick` 仅支持网易云音乐。同步 `pick` 进入不可逆提交后可返回 `pending:true` 和 job ID。

### 4.3 应用候选 `pick`

```text
POST /api/jobs {kind:pick, uid, source, id, version}
  → 抓取 lrc 与 tlyric，校验歌词并对齐译文
  → 单曲写入锁内重查展示候选时捕获的 version
  → 提交边界 → 备份并替换 nhlrc → 刷新曲库条目
```

新正文与新译文替换原文档。任务冲突结果含当前版本。同步兼容入口保留 HTTP `409`；提交中的同步等待返回 pending，调用方必须查询 job 终态。 [本机 HTTP API](reference/http-api.md)

### 4.4 LRC 保存

```text
POST /api/lrc {action:save_rows, rows, version}
  → service.lyric_document.save_rows
  → lrc_files.save_rows（版本校验 + 备份 + 原子替换）

旧 lines 入口：
  → LRC.save_rows
  → lrc_files.save_rows 写 nhlrc
```

```text
lines 里每行可带 trans。
trans 不进入正文，只进入 nhlrc 尾部。
```

### 4.5 offset / 本机配置

```text
ui_offset
  → service.playlist
  → song_meta.put(uid, offset)

song_payload
  → song_meta.get(uid, offset)

POST /api/theme
  → service.settings
  → core.user_config
  → data/config.json

POST /api/play_mode
  → service.settings
  → core.user_config
  → data/config.json 的 player.ui.play_mode
```

### 4.6 共享任务与波形缓存

`core.jobs` 管理生命周期与活动名额，`service.jobs` 接入 VOC 队列、歌词自动匹配、曲库重建和波形执行器。人声 job 已 `running` 时，VOC 仍可能 `queued`。共享任务的多个调用方可持有同一个 ID。同步 `/api/pl` 的 `match`/`library_rebuild` 在进入提交后等待到期会返回 `pending:true`、`job_id` 和 `stage`。 [任务 runtime](reference/jobs.md)

波形 GET 只探测缓存。未命中时页面创建 `waveform` job，等待完成后按结果中的音源和键重读缓存。 [波形接口](reference/http-api.md#15-apiwaveuid)

### 4.7 原生变速 / 变调 / 循环

播放只使用 Swift helper：

```text
AVAudioPlayerNode
→ AVAudioUnitTimePitch
→ mainMixer
```

前端通过 `/api/native_audio` 发送：

```text
load / play / pause / seek / status / volume
transform(rate, key)
loop(start, end) / clear_loop
```

约束：

```text
TimePitch 不改变源文件帧位置
进度、波形、歌词、seek 仍使用 songTime
单句循环由 scheduleBuffer(.loops) 完成
```

SoundTouch 后端、缓存接口和打包依赖已删除。

## 5. 写入、并发与版本

| 保护 | 解决的问题 |
|---|---|
| `fsio.atomic_write` | 单文件替换不出现半写 |
| `fsio.locked` + `LRC.LOCK` | 歌词读改写线程/进程串行 |
| `expected_version` | 拒绝过期草稿 |
| `draft.pendingSave` | 当前会话的保存串行 |
| `draft.replacing` | 替换/删除期间禁止切歌 |
| `draft.flushing` | 允许覆盖前保存，同时保持排他锁 |
| `draft.conflict` | 版本冲突后暂停 autosave，等待用户选择 |
| `session token` | 旧异步响应不能改当前状态（load/wave/lrcOpen/seek） |
| 单实例锁 | 第二个 app 不写日志、不清 vocals |
| `NativeAudioEngine._srcSeq` | 旧 load/play 响应不能写当前音频 |
| `stToken` | 旧 transform / loop 操作不能覆盖新状态 |

必须区分：

```text
token        请求归属（load / wave / lrcOpen / seek）
draft.pendingSave 保存队列
draft.replacing 排他锁
```

```text
NativeAudioEngine._srcSeq 保留实例内序号，不提升为全局。
```

## 6. 前端状态

### 6.1 四层状态

```text
查看文档：song / lines / credits / current / mode / offset / phase
播放：source uid / item / mode / shuffle / loop / rate / key
编辑草稿：rows / selection / dirty / conflict / baseVersion / generation
页面：主题、快捷键、toast、波形视口
```

查看 B、播放 A 是合法组合：

```text
view.song() = B       当前查看
playing.uid() = A     当前播放
```

```text
切换播放源不等于切换查看页面。
A = B：上一首/下一首跟随新 A。
A ≠ B：只切音频，页面保持 B。
句级操作会先回到 A。
```

### 6.2 关闭翻译列

```text
editor 的 draft.translation = false
草稿行仍然保留 trans
lrcPayload() 仍然携带 trans
保存不会清空翻译
```

翻译列开关只影响显示，不是数据。

### 6.3 Owner 与状态

| Owner | 状态 | 公开方式 |
|---|---|---|
| `lyrics/view-state.js` | phase / request / domain token | `session`、`snapshot`、`dispatch`、`isMatching` |
| `lyrics/document.js` | song / lines / credits / current / mode / offset / noMatch | selector + `loadDocument` / 查找与编辑命令 |
| `editor/view.js` | rows / selection / undo / dirty / conflict / baseVersion / generation | 编辑命令、`rowsForTimeline`、`isDirty` / `isLocked` |
| `editor/session.js` | 保存队列 / 冲突 / 保存代次 | `saveLrc` / `flushLrc` / `resolveLrcConflict` |
| `playback/player.js` | source uid / item / mode / shuffle / loop / rate / key | `loadSource` / 播放命令 / selector |
| `playback/controller.js` | 当前音频时间 / seek / loop / 帧 | `currentSongTime` / `seekSong` / `play` / `pause` |
| `library.js` | lists / items / selection / open / drag | `findSong` / `songOrderUids` / 列表命令 / summaries |
| `waveform.js` | 波形数据 / 视口 / 缩放 / 标记 | `load` / `draw` / 定位 |
| `vocals.js` | 人声任务 / 状态 | `showSong` / `start` / `hasAudio` |

规则：

```text
只有 owner 写自己的状态。
外部不拿 live 数组、Set、Map 或行对象。
播放 tick 只读 primitive 或缓存 DTO。
跨域写操作走 workflows / 组合根。
```

### 6.4 快捷键

```text
应用内：shortcuts.js（mountShortcuts）
全局：momo_uta_app 的 Carbon 热键
```

```text
输入框、按钮、对话框、IME 组词中不抢键。
```

## 7. 检查与测试

```text
改分层 / import
  → make arch

改 nhlrc / 翻译 / offset / 数据归属
  → Python 领域测试

改切歌 / 保存 / 音频时序
  → 前端 VM 测试 + native audio bridge 测试

跨层交付
  → make test
```

检查器能力：

```text
check_arch.py
  Python 静态 import 前缀
  不查动态 import / 行为 / 前端

check_js.py
  player.html 唯一 ESM 入口
  import 路径 / 循环 / 跨域白名单
  禁止 NH / 测试 runtime 导出
  禁止越权创建 window.MomoApp / demo API
  不查运行时行为
```

## 8. 专题文档

本文只保留边界。字段、流程和实现细节看各专题：

```text
reference/lyrics-data-model.md     单一行模型设计
reference/nhlrc.md            歌词文件格式
reference/nhlrc-token-ids.md  行/token 身份升级
reference/cache.md            缓存/持久化
reference/fingerprint.md      音频指纹与 uid
reference/lyrics-matching.md  歌词搜索/过滤/配对
reference/player-state.md     查看/播放/编辑状态
reference/lrc-editor.md       LRC 编辑与保存
reference/snapshot.md         歌词快照与备份
reference/audio.md            Swift native 播放
reference/vocals-jobs.md      人声任务与 job
reference/library.md          曲库/歌单/导入
reference/http-api.md         本机 HTTP API
reference/development.md      开发/测试/检查器
reference/packaging.md        打包
```

> 旧架构文档在 `docs/historical/history/`，不作为当前基线。
