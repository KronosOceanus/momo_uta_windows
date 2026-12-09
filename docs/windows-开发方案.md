# 桃歌 Windows 版开发方案

> 状态：定稿 v2（2026-12-08，关键决策已收口）
> 基线：`momo_uta` v1.6.12（macOS 版，`D:\AI\momo_uta`）
> 目标仓库：`D:\AI\momo_uta_windows` → https://github.com/KronosOceanus/momo_uta_windows
> 读者：要落地 Windows 版的开发者。本文只定边界、顺序和验收；实现细节随代码走。

---

## 0. 结论先行

```text
能不能做：能。约 90% 代码平台无关，可直接复用。
最大工作量：原生音频 helper，Swift → C++ 重写（本文第 4 章）。
最大隐性风险：Windows 的文件/进程/管道语义（第 6 章），不是 UI。
建议顺序：先做「能开窗 + 能出声 + 能拖进度」的垂直切片，再铺系统集成与打包。
```

### 已定决策（2026-12-08 收口）

| 项 | 决策 | 依据 / 理由 |
|---|---|---|
| 仓库 | 独立仓库 `momo_uta_windows`，以 v1.6.12 为基线快照 | 与 mac 上游解耦；白名单机制保证可机械合并 |
| Python | **3.12.x** | SudachiPy 是 `cp310-abi3`（不构成约束）；torch CPU 的 cp312 轮子最齐全，PyInstaller hook 最成熟。详见 8.7 |
| 变体 | **thin + full 都出** | 见 8.3；full 预置人声分离权重，做到开箱离线 |
| 音频 helper | **C++17 + miniaudio（WASAPI）+ SoundTouch**，m4a/aac 走 ffmpeg 解码兜底 | SoundTouch 音质已确认可接受（4.5） |
| 协议 | **完全保留** v1 JSON 帧协议，Python 桥与前端零改动 | 改协议等于重做前端播放层 |
| 分层 | 沿用 `app → http → service → core → yomi`，不改分层，不改 checker 规则 | 保住 mac 的可对拍性 |
| 数据根 | **`%LOCALAPPDATA%\momo uta\data`** | Roaming 有配额、绝对路径不可漫游。详见 6.1 |
| 分发 | **便携 zip**（thin / full 各一个），不做安装器、不签名 | 见第 8 章；签名留待后续 |
| 导入入口 | 「导入文件」「导入文件夹」拆成两个入口 | Windows 单对话框无法同时选文件和文件夹。详见 5.3 |
| 音频质量口径 | SoundTouch 在 0.5× 的轻微金属声**算通过**；不预留换引擎预算 | 保留 `IStretcher` 接口抽象当保险，成本≈0 |

---

## 1. 目标与非目标

### 1.1 目标

```text
OS          Windows 10 1809+ / Windows 11，x64
Python      3.12.x（理由见 8.7）
功能        与 macOS v1.6.12 功能等价（见 README 功能清单）
变体        thin + full 都出；full 预置 UMX-HQ vocals 权重，可离线分离人声
形态        pywebview + 本机 HTTP，和 macOS 同一套前端与后端
分发        便携 zip（thin / full 各一个）；安装器与签名后续再做
数据        全部本地，%LOCALAPPDATA%\momo uta\data，MOMO_HOME 可覆盖
```

**功能等价**的判定口径：README 里「播放 / 歌词与注音 / 歌词匹配与保存 / LRC 编辑 / 曲库与歌单 / 人声分离」六组功能在 Windows 上全部可用，且逐项通过第 9 章验收清单。

### 1.2 非目标（本期不做）

```text
· 自动更新下载安装（保留「打开 Release 页面」即可）
· ARM64 原生构建（先 x64，后续加矩阵）
· Store/MSIX 分发
· 与 macOS 端共享同一份发布产物
· 重写前端、引入构建工具（继续原生 ESM）
· 改动 momo_yomi 的注音算法
```

---

## 2. 基线、仓库与同步策略

### 2.1 取基线

把 macOS 仓库快照拷进 `momo_uta_windows`，排除 `.git`、`.venv`、`dist`、`build`、`data/cache`、`data/vocals`。

```text
需要保留的目录/文件（体积很小，全带）：
  src/  config/  data/  docs/  tests/  tools/  scripts/  eval/
  native/  packaging/  assets/  Makefile  pyproject.toml  requirements.txt
  CHANGELOG.md  LICENSE  THIRD_PARTY_NOTICES.md  README.md  .env.example

可以丢的：
  .git/（新仓库重新 init）
  data/cache/  data/vocals/  data/tmp/  dist/  build/  .venv/
  .github/workflows/release.yml（macOS 专用，改为 windows.yml）
  native/momo-audio/（Swift 版保留作参考，不参与 Windows 构建）
```

参考实测体积：`data/` 10.6 MB（其中 `data/tables/jmdict_readings.json` 8.7 MB）、`eval/` 2.0 MB、`tests/` 0.6 MB、`src/` 0.7 MB。全部带上是可行的。

### 2.2 分支与 remote

```text
main                   Windows 主线
upstream-mac           macOS 基线快照，只读，用于 diff 和 cherry-pick
tag  v1.6.12-win-base  基线标记（便于以后对比「哪些是我们改的」）
```

```bash
git init
git remote add origin https://github.com/KronosOceanus/momo_uta_windows
git add -A && git commit -m "chore: 以 momo_uta v1.6.12 为 Windows 基线"
git branch upstream-mac && git tag v1.6.12-win-base
```

### 2.3 与上游同步的硬规则（很重要）

macOS 端还在更新，所以 Windows 仓库必须能被"机械地"合并。

```text
规则 1  改动白名单：只允许改第 3 章列出的文件；白名单外的文件保持上游原样。
规则 2  平台差异收敛：能在平台层抽象的，不写 if sys.platform 散落各处。
规则 3  新增优先于修改：Windows 专属实现放新文件（platform_win/），
        原文件只加一行"选择实现"的 import 或工厂调用。
规则 4  领域逻辑不动：momo_yomi/、core 的曲库/歌词/LRC/歌单/指纹逻辑永不改。
规则 5  每次同步上游后跑一遍 make test 等价命令（第 9.2 节），红了先修再继续。
```

---

## 3. 目标架构与改动白名单

### 3.1 运行时进程模型

```text
momo-uta.exe                     Python + PyInstaller onedir
  ├─ pywebview (WebView2/EdgeChromium)  → 窗口
  ├─ ThreadingHTTPServer (127.0.0.1:随机端口, token 鉴权)
  ├─ 托盘线程 (pystray)            ← Windows 新增
  ├─ 全局热键线程 (RegisterHotKey)  ← 替换 Carbon
  ├─ 子进程 native\momo-audio.exe  ← 新增（替换 Swift helper）
  ├─ 子进程 ffmpeg.exe             ← 波形 / m4a 解码 / 人声前处理
  └─ 子进程 demucs（full 变体，经 --momo-demucs 重入）
```

数据流、请求链、状态归属**全部不变**（见 `docs/architecture.md`）。

### 3.2 平台隔离层（新增）

mac 版的平台代码散在 `__main__.py`（AppKit 弹窗、Cocoa 关窗、Dock、`open` 命令）和 `hotkeys.py`（Carbon）。Windows 版不再往 `__main__.py` 里堆 `if sys.platform`，而是抽出：

```text
src/momo_uta_app/platform_win/
  __init__.py
  dialogs.py      pick_any / pick_files / pick_lrc_text / save_text
  shell.py        open_data_dir / open_url（白名单仍留在调用方）
  tray.py         pystray 图标 + 菜单 + 回调 marshal 到 evaluate_js
  hotkeys.py      RegisterHotKey + 消息循环线程
  instance.py     命名互斥体单实例
  console.py      AppUserModelID、CREATE_NO_WINDOW 常量、进程树结束
  engine.py       音频 helper 路径解析与生命周期（可选，见 4.3）
```

`__main__.py` 里只保留一个选择点：

```python
if sys.platform == "win32":
    from momo_uta_app import platform_win as PLATFORM
else:
    from momo_uta_app import platform_mac as PLATFORM
```

> 先把 mac 现有逻辑原样抽成 `platform_mac/` 再包一层，保证 mac 行为逐字不变（可跑 mac 测试对拍）。

### 3.3 改动白名单（受影响的文件全表）

| 文件 | 改动性质 | 章节 |
|---|---|---|
| `src/momo_uta_app/__main__.py` | 平台分支、托盘、退出握手适配 | 5 |
| `src/momo_uta_app/hotkeys.py` | 改为平台选择；mac 实现移入 `platform_mac/` | 5.7 |
| `src/momo_uta_app/platform_win/*` | 新增 | 5 |
| `src/momo_uta_app/platform_mac/*` | 从 `__main__.py` / `hotkeys.py` 原样抽取 mac 实现 | 5 |
| `src/momo_player/service/native_audio.py` | 管道写入模型、helper 路径 | 4.3 |
| `native/momo-audio-win/*` | 新增（C++ helper） | 4.2 |
| `src/momo_player/core/fsio.py` | 跨进程锁 Win32 实现、原子写重试 | 6.2 |
| `src/momo_player/core/waveform.py` | ffmpeg 输入输出与进程树 | 6.3 |
| `src/momo_player/core/lyrics/http.py` | 去掉 selectors、curl 定位 | 6.4 |
| `src/momo_player/core/vocals.py` | 进程组 / kill 树 / demucs 入口 | 6.5 |
| `src/momo_player/core/tools.py` | Windows 工具搜索路径 | 6.6 |
| `src/momo_yomi/paths.py` | 用户数据根目录 | 6.1 |
| `packaging/momo_uta.spec` → `packaging/windows.spec` | onedir、ico、版本资源、模型 datas | 8 |
| `packaging/build.ps1` | 新增（替代 build.sh） | 8 |
| `packaging/models/htdemucs/*` | 新增（full 预置权重） | 8.3 |
| `pyproject.toml` | 加 `pythonnet` 条件依赖 | 8.7 |
| `.github/workflows/windows.yml` | 新增 | 8.5 |
| `src/momo_player/static/player.css` | 字体栈（1 行） | 7 |
| `src/momo_player/static/shortcuts.js` | 帮助文案 Cmd→Ctrl（条件化） | 7 |
| `src/momo_player/static/player.html` | 快捷键提示文案 | 7 |
| `src/momo_player/static/library-view.js` | 拆分导入文件 / 导入文件夹入口 | 5.3 |
| `src/momo_player/web.py` | 注入 platform 配置字段 | 7 |
| `scripts/check_arch.py` | 白名单加 `platform_win` | 9 |
| `tests/*` | Windows 分支、skip 及新增 Windows / 协议测试 | 9 |
| `README.md` | Windows 使用、依赖、便携版与 SmartScreen 说明 | 1 / 8 |

**第 3.3 节列出的文件及目录构成完整改动白名单。** 允许在表中列出的目录下新增文件；表外文件保持上游原样。若实施中发现必须修改表外文件，先更新本表并记录理由，再改代码。

---

## 4. 音频引擎（核心章节）

这是全项目唯一"重资产"，也是唯一有质量风险的部分。其余章节都是机械替换。

### 4.1 必须逐字保留的契约

`service/native_audio.py` 是协议守门员，它对 helper 的校验非常严格，**错一帧就整条通道判死**。C++ helper 必须精确满足：

```text
传输     stdin 一行一个 JSON 请求；stdout 一行一个 JSON 帧；stderr 只写诊断
帧上限   _MAX_FRAME = 64 KiB（请求超限 Python 直接拒绝；响应超限判 helper_bad_response）
超时     命令 2.0s（_TIMEOUT）；超时即杀 helper 并触发前端恢复路径
序号     seq 必须严格 = high_water + 1，且每条命令必须恰好一条 reply
load_id  event 的 load_id 必须属于 {当前 load_id}；
         load 命令自己的 state 事件可以是 (本次 id, 旧 load_id, null)
tick     每 250ms 发生一条 type=event, event=current（仅 playing 时）
容量     事件环形缓冲 128 条（Python 端 deque）
```

帧格式：

```json
// 请求
{"id": 7, "cmd": "transform", "rate": 0.75, "key": -2}

// 命令回执（reply）：必须带 id / ok；ok=false 时 error 必须在白名单里
{"v":1,"seq":12,"load_id":3,"state":"paused","current":12.34,"duration":240.1,
 "volume":1.0,"rate":0.75,"pitch":-200.0,"loop":false,"loop_start":0,"loop_end":0,
 "ended":false,"engine":true,"id":7,"ok":true}

// 状态事件（event）
{"v":1,"seq":13,"load_id":3,"state":"playing","current":12.6,"duration":240.1,
 "volume":1.0,"rate":0.75,"pitch":-200.0,"loop":true,"loop_start":10.0,"loop_end":20.0,
 "ended":false,"engine":true,"type":"event","event":"state","cause_id":7}
```

约束清单（照抄 Swift 版语义）：

```text
state           只能是 "playing" | "paused" | "ended"
字段类型        volume/rate/pitch/current/duration/loop_start/loop_end 必须是有限数字
                loop/ended/engine 必须是 bool
error 白名单     not loaded / loop too short / loop buffer failed / loop lead-in failed /
                load failed / missing path / audio engine stopped /
                native audio operation failed
                （其他错误一律由 Python 折叠成 "原生音频操作失败"，但 helper 自己必须写白名单值）
transform       rate 夹到 [0.5, 1.25]；pitch = key*100 音分，夹到 ±1200
loop            end = max(start + 0.05, min(duration, end))；end <= start 报 loop too short
                from < end 时先播 from→end 的 lead-in，再接 [start,end] 循环
seek            切到目标位置重新调度；保持原 playing/paused 状态
load            重置 rate=1 / pitch=0 / loop=off / current=0
ended           播到末尾播放头停下后置 ended=true, playing=false, current=duration，
                并发一条 event=ended
engine          引擎意外停止（设备拔出）时发 event=engine (running=false)，
                若当时在播放，额外发 event=error (code=native_engine_stopped)
quit            回执后退出码 0
坏请求报文      写 stderr 并退出码 1（Python 会判 helper_dead 并恢复）
```

前端只通过 `/api/native_audio` 的 `events / load / play / pause / seek / volume / transform / loop / clear_loop / status / stop` 访问，`src` 只接受 `/audio/<uid>`。**这层不要动。**

### 4.2 C++ helper 设计

#### 依赖与产物

```text
miniaudio   单头文件，WASAPI 后端，内置 wav/flac/mp3/vorbis 解码（无 vorbis 就用 stb_vorbis）
SoundTouch  实时 tempo + pitch，等价于 mac 的 AVAudioUnitTimePitch
nlohmann/json  单头文件解析（或自己写最小 JSON，注意 robustness）
产物        momo-audio.exe（静态链接 CRT，无运行时依赖，约 1.5–3 MB）
```

#### 信号链

```text
文件 → [解码源]
          ├─ miniaudio（wav/flac/mp3/ogg）
          └─ ffmpeg.exe 子进程（m4a/aac，输出 s16le 立体声到 stdout）
      → 采样率/声道归一（双声道 float32）
      → SoundTouch（setTempo = rate, setPitch = 2^(key/12)）
      → WASAPI 共享模式回调（设备原生采样率）
      → 扬声器
```

#### 必须想清楚的设计点

**① 时间基准：以已呈现音频对应的源时间为准，不用设备绝对时钟或解码预读位置**

mac 版用 `player.lastRenderTime` + `playerTime(forNodeTime:)` 得到已渲染的源采样数。Windows 上不能在解码线程每向 SoundTouch 喂帧时就增加播放头：解码器、SoundTouch 和输出 FIFO 都会预读，喂入位置会领先实际播放位置。

实现要求：

```text
· 解码位置、SoundTouch 输入位置、输出 FIFO 位置、已呈现位置分开记录；不得共用一个 current。
· 音频回调累计实际消费的输出帧数，并与变速区间 / loop / seek 的时间线标记关联，换算为对应源时间。
· SoundTouch 的内部延迟及 FIFO 缓冲必须计入映射；rate / seek / loop 切换时重建或更新映射标记。
· 250ms 状态事件只发布已呈现位置的快照；无有效映射时不能把解码预读位置冒充 current。
· 可在固定 tempo 下用输入/输出帧数作初始映射，但必须以实测校准 SoundTouch latency，并通过 seek 精度和长时间循环验收。
```

`GetPosition`（WASAPI 设备时钟）不是源时间；不能直接除以 rate 作为 current。设备时钟可用于诊断输出进度，但播放头的唯一真值是与实际呈现输出相对应的源时间。

**② 单句循环：把区间预读成内存 buffer**

对齐 mac 的 `scheduleBuffer(.loops)`：

```text
loop(start,end):  预读 [start,end) 的 PCM 到内存（整段），可选再预读 [from,end) 作为 lead-in
                  循环期间：lead-in 播完后反复播主 buffer，时间在 [start,end) 内取模
                  区间长度上限建议 60s（超出则降级为 seek-loop 兜底，防内存爆）
clear_loop:       清 buffer，从当前 songTime 重新解码续播
seek:             重新定位解码器（miniaudio 用 ma_decoder_seek_to_pcm_frame；
                  ffmpeg 源用新进程 + -ss）
```

**③ 命令串行 + 音频回调分离**

照 mac 的 `DispatchQueue(label: "local.momo.audio.state")` 语义：

```text
主线程      `std::getline(stdin)` → 解析 → 提交到命令队列（单线程消费）
命令线程     处理 cmd，改状态并生成待发送帧；不在持状态锁期间阻塞写 stdout
音频回调     只读原子快照/环形缓冲，绝不加锁做重活，绝不写 stdout
tick 线程    250ms 生成 current 快照（仅 playing 时），提交待发送帧
输出线程     唯一负责分配 seq、校验 load_id、按队列顺序写整行 JSON 并 flush
stdout 写    仅输出线程写 stdout，避免命令线程 / tick 线程竞争导致 seq 与状态顺序不一致
```

（mac 版是“命令/tick 同队列”；Windows 版命令线程和 tick 线程只生成待发送帧并投递到唯一输出队列。输出线程按队列顺序分配 seq 并写出；必须定义命令回执与同期事件的入队顺序，保证每条命令恰好一条 reply，且 seq 严格递增。）

**④ Windows 特有的坑**

```text
· 换行：桥层使用二进制 stdin 显式写入 UTF-8 JSON 后追加单个 LF 字节（0x0A）；helper 读行后 trim 尾部 `\r` 容错。
        响应侧按 LF 帧读取；每行写完立即 flush。
· stdio 缓冲：强制 stdout 行缓冲/无缓冲，或每次写完 fflush。
· 控制台：打包后是 windowed app，子进程必须 CREATE_NO_WINDOW，
        否则每开一首歌闪一个黑框。
· 设备采样率：共享模式按设备 mix format 输出，别假设 44.1k。
· 热插拔：WASAPI 设备失效回调 → 发 engine/error 事件（对应 mac 的 observeEngineV1）。
· 防睡眠：SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)（对应 ProcessInfo activity）。
· 多实例：helper 不假设自己是唯一进程。应用启动的 helper / ffmpeg / curl / demucs 统一纳入 KILL_ON_JOB_CLOSE Job Object；进程须在恢复执行前加入 Job Object，避免子进程在入 Job 前继续派生。关闭时关闭 Job handle 回收整棵进程树，正常关闭仍先发送 quit / terminate 并等待退出；若创建或分配 Job Object 失败，记录错误并用 `taskkill /F /T /PID` 作兜底。helper 同时监听 stdin EOF，作为父进程管道关闭时的快速退出路径。
```

### 4.3 Python 桥改造（`service/native_audio.py`）

协议层一行不改，只改三处平台相关实现：

| 现状 | Windows 改法 |
|---|---|
| `_helper_path()`：打包找 `Contents/Helpers/momo-audio`，开发找 `dist/native/momo-audio` | 打包找 `native\momo-audio.exe`（相对 exe 目录），开发找 `dist\native\momo-audio.exe` |
| `os.set_blocking(p.stdin.fileno(), False)` + `select.select` 写就绪 | Windows 匿名管道上不可用。改**写线程 + 队列**：命令线程 put，写线程阻塞 `write` 后 set 事件；超时语义不变（仍是 2s 总预算） |
| `readline(_MAX_FRAME + 1)` 文本模式 | 保留读取端；`subprocess.Popen` 不支持 `newline=` 参数。桥接层使用二进制 stdin，写入 UTF-8 JSON 后追加单个 LF 字节（0x0A）；响应端可用文本模式读取并按行解析。设置 `creationflags=CREATE_NO_WINDOW` |

**不要动**：`_accept_frame` 的全部校验、`_EVENT_CAPACITY=128`、错误分类 `helper_missing/helper_dead/helper_timeout/helper_bad_response/invalid_cursor/native_error`、`_poll_events` 的游标语义。前端（`playback/native-audio.js`）的 reducer、退避、freeze/resync 全部复用。

### 4.4 音频验收标准

```text
功能  6 种格式（mp3/flac/wav/m4a/aac/ogg）都能加载、播放、暂停、seek、播完
变速  0.5× / 0.75× / 1.0× / 1.25× 音高不变；允许轻微金属声（SoundTouch，已确认可接受）
变调  ±1 / ±3 / ±6 半音速率不变，±6 时允许轻微瑕疵
循环  单句循环连续 10 分钟不累积漂移；wrap 时高亮不跳；循环 + 变速同时生效
精度  seek 后显示时间与实际听感一致（误差 < 100ms）
稳定  连播 30 首、切歌 200 次不崩、不泄漏（句柄数平稳）
恢复  手动杀 momo-audio.exe → 前端提示一次并恢复，不需要重启应用
```

### 4.5 风险与备选

**音质口径（已定）**：SoundTouch 在 0.5× 下的轻微金属声**算通过**——此前项目里用过 SoundTouch，未出现问题。因此**不预留**换引擎的预算。

> 补一句历史：mac 版当年删掉的 SoundTouch 是「预生成音频 + 缓存 + soundstretch 子进程」那套方案，解决的是"每个参数组合渲染一个文件"的架构问题，不是对 SoundTouch 库本身的否定。所以选它作为实时引擎不矛盾。

| 风险 | 缓解 |
|---|---|
| SoundTouch 在极端参数下的音质 | 已接受，不设预算；仅保留 `IStretcher` 接口抽象（约 10 行）当保险，将来换库不动其余代码 |
| ffmpeg 解码 m4a 需要可 seek 输入 | 直接传文件路径（不是 pipe）；依赖现有 `_Version` 前后校验防竞态 |
| 变速时 seek 精度 | 以"源帧计数"为唯一真值，seek 时停流、重定位解码器、重置计数器 |
| 播放中设备切换（蓝牙/耳机） | 监听 `AUDCLNT_E_DEVICE_INVALIDATED`，重新初始化并从上一次 songTime 续播 |

---

## 5. 桌面壳改造

### 5.1 pywebview on Windows

```text
依赖      pythonnet（pywebview 6.x 在 Windows 的必需项）+ WebView2 Runtime
后端      gui="edgechromium"（默认）
检测      优先直接尝试启动 `webview.start()` 并捕获缺失 / 初始化异常，给出可执行的安装提示后退出；不依赖脆弱的注册表路径探测
菜单      `Menu("__app__", ...)` 是 macOS 专属，Windows 上会被忽略
          → 把「检查更新…」「显示窗口」放进窗口 menu= 参数或托盘菜单
```

### 5.2 单实例

```text
CreateMutexW("Local\\momo-uta-single-instance") + GetLastError == ERROR_ALREADY_EXISTS
已存在时：FindWindow(按窗口标题) → ShowWindow(SW_RESTORE) + SetForegroundWindow
         找不到就 MessageBox「桃歌已经在运行」。
保留 data/app.lock 作为兜底（但主判定用互斥体，因为 Windows 上 fcntl 不存在）。
```

### 5.3 文件对话框（**需要前端配合**）

mac 版 `pick_any()` 用 NSOpenPanel 一个对话框同时选文件和文件夹。Windows 的 IFileOpenDialog **不能同时**选文件和文件夹（`FOS_PICKFOLDERS` 与多选文件互斥）。

**已定：拆成两个入口（原方案 C）。** 三个方案留档：

```text
A 先选文件夹再选文件                    体验差，两次弹窗
B 只做一个 IFileOpenDialog 选文件       会丢掉「导入文件夹」能力，属于功能回归
C 前端拆成两个入口：「导入文件」「导入文件夹」   ← 采纳
```

落地要点：

```text
后端  __main__.py / platform_win/dialogs.py
      pick_files()   pywebview OPEN + allow_multiple=True
      pick_folder()  pywebview FOLDER
      mac 保持原 pick_any() 不变；Windows 不注册 pick_any
前端  static/library-view.js 把「导入」拆成两个入口
      两个并列按钮：「导入文件」「导入文件夹」，避免把常用的文件夹导入藏入下拉菜单
      所有调用 pick_any 的地方都要跟着改
兼容  后端保留 pick_any 入口名，Windows 实现内部退化为 pick_files()，
      避免前端漏改时直接 500
```

其余对话框直接可移植：

```text
save_text        pywebview SAVE + 手工写盘（保持 .lrc → alt_text 分支）
pick_lrc_text    pywebview OPEN，file_types=("歌词 (*.lrc;*.nhlrc)", "全部文件 (*.*)")
pick_files       pywebview OPEN 多选
```

### 5.4 打开外部目标

```text
open_data_dir    explorer.exe "<DATA 路径>"  （DATA.mkdir 之后）
open_url         os.startfile(url)；白名单校验逻辑原样保留
                 （scheme=https + netloc=github.com + path 前缀）
```

### 5.5 关窗隐藏 + 托盘（Windows 必需）

mac 版靠 Cocoa 的 `HideOnClose` + `applicationShouldHandleReopen_hasVisibleWindows_`（点 Dock 图标召回）。Windows 没有这个；如果只隐藏窗口，用户就找不回来了。

```text
关窗        window.events.closing 回 False，然后 window.hide()
            （同时触发一次 prepareBackgroundFlush，照抄 mac 的做法）
托盘        pystray.Icon，图标复用 assets 的 png
菜单        显示窗口 / 播放暂停 / 上一首 / 下一首 / 检查更新… / 退出
回调        必须 marshal 到 JS：沿用现有 hotkey_worker 的队列 + evaluate_js 模式
双击托盘    显示窗口
退出        prepareShutdown 握手（下一节），成功才真正退出
```

托盘图标目前复用 `assets/momo-uta-logo.png`；若 32×32 下视觉过密，再单独制作小尺寸图标。

> 托盘线程与 pywebview 主循环的交互规则：**永远不要**在托盘回调里直接碰 window；统一走队列（mac 版 `hotkey_q` 已经证明了这条路可靠）。

### 5.6 退出握手（原样复用）

`desktop_bridge.py` 已经与平台无关，`prepareShutdown` + `Api.shutdown_ready(ok, attempt)` + 5s 超时 + 连续失败 3 次强制退出的逻辑全部保留。Windows 差异只有两处：

```text
触发源  改为托盘「退出」和窗口菜单「退出」（没有 ⌘Q）
收尾    force_quit() → window.destroy() 后，主线程继续执行 finally 里的
        srv.shutdown / JOBS.shutdown / LIB.flush_indexes / mutex 释放
```

### 5.7 全局热键

```text
实现      ctypes + user32.RegisterHotKey(HWND=0, id, MOD_ALT|MOD_CONTROL, VK_*)
          + 独立线程 GetMessageW() 消息循环（WM_HOTKEY）
默认      Ctrl+Alt+Left / Ctrl+Alt+Right / Ctrl+Alt+P   （对齐 mac 的 ⌃⌥←/→/P）
冲突      某个键被别的程序占了 → RegisterHotKey 返回 0，记入 STATUS["failed"]，
          保留其余绑定，并在启动日志里写清楚
上报      返回 {"ok","registered","failed","installed"} 与 mac 版结构一致
```

### 5.8 其他打磨项

```text
AppUserModelID   SetCurrentProcessExplicitAppUserModelID("local.momo.uta")，
                 让任务栏图标/分组/跳转列表正常
图标             exe 内嵌 .ico；窗口图标 Windows 取 exe 图标
高 DPI           125%/150%/175% 缩放下截图检查布局（前端是 flex + 固定侧栏，需实测）
窗口             1280×820，min 960×600（config/defaults.json 已有，不改）
```

---

## 6. 平台相关核心代码改造

### 6.1 用户数据根目录（`momo_yomi/paths.py`）

先看清两个候选的区别：

| | `%APPDATA%`（Roaming） | `%LOCALAPPDATA%`（Local） |
|---|---|---|
| 路径 | `C:\Users\X\AppData\Roaming` | `C:\Users\X\AppData\Local` |
| 随域漫游 | 是（同步到其他机器） | 否 |
| 容量 | 有配额，超了拖慢登录/同步失败 | 不限制 |
| 适合 | 小体积设置 | 大体积、可重建、机器相关 |
| mac 的对等物 | 无 | **`~/Library/Application Support` 就是它** |

**已定：`%LOCALAPPDATA%\momo uta\data`。** 三条理由：

1. `~/Library/Application Support` 本身就是"非漫游、机器本地"的语义，Local 才是对等物，Roaming 不是。
2. `library.json` 存的是 `D:\...` 绝对音频路径，换台机器全部失效，漫游没有价值。
3. `data/vocals` 默认上限 2 GB（`config/defaults.json` 的 `max_bytes`），塞进 Roaming 会撑坏用户的漫游配置档。

```text
win     %LOCALAPPDATA%\momo uta\data
mac     ~/Library/Application Support/momo uta/data（不变，用 if 分支保留）

保留：MOMO_HOME / NIHONCO_HOME 覆盖（优先级最高；调试、便携模式都靠它）
删除：旧品牌迁移逻辑（_OLD_HOME）在 Windows 上没有意义，走 mac 分支
注意：%LOCALAPPDATA% 打包后取 os.environ["LOCALAPPDATA"]；
      开发态仍是仓库根（现状逻辑不改，不按平台分叉）
```

### 6.2 文件锁与原子写（`core/fsio.py`）——**隐蔽的高危项**

现状：`fcntl` 导入失败时**静默降级为纯线程锁**。Windows 上就是这种情况，意味着 **LRC 读改写的跨进程互斥消失了**——单实例下影响小，但"第二个实例 + 人声 job 子进程"场景会出现脏写。

改法：

```python
# 抽象成两个函数，平台各一份
def _lock_file(fh):    # posix: fcntl.flock(LOCK_EX)
                       # win:   msvcrt.locking(fh.fileno(), LK_LOCK, 1)
def _unlock_file(fh):  # posix: LOCK_UN
                       # win:   msvcrt.locking(fh.fileno(), LK_UNLCK, 1)
```

坑：`msvcrt.locking` 锁的是**从当前位置开始的 N 字节**，所以必须先 `fh.seek(0)` 再锁，且锁文件至少要 1 字节内容（`a+` 打开后写一个 `\0`）。`LK_LOCK` 自带重试（10 次 × 1s）后抛 OSError，比 flock 的阻塞语义短，需要在封装里加重试循环。

`atomic_write_text` 也要加**重试**：

```text
POSIX  os.replace 是原子的，覆盖已打开的文件也没问题
Win    MoveFileEx(REPLACE_EXISTING) 在目标被占用（杀软/索引器/另一进程读）时抛
       PermissionError [WinError 5/32]  → 加 3 次 × 50ms 退避重试，仍失败抛原错误
```

`logsetup.py` 的日志轮转（`Path.replace`）同样受益，不必单独改。

### 6.3 波形（`core/waveform.py`）——**三个 API 在 Windows 上不存在**

当前实现：

```python
subprocess.Popen([ffmpeg, ..., "-i", f"/dev/fd/{fd}", ..., "-"],
                 ..., pass_fds=(fd,), start_new_session=True)
...
os.killpg(proc.pid, signal.SIGKILL)
```

`/dev/fd/N`、`pass_fds`、`killpg` 在 Windows 上全部不可用。改法：

```text
输入   直接 `-i "<音频路径>"`（保留现有的 _Version 前后校验，接受极小的 TOCTOU 窗口）
       备选：`-i pipe:0` + 读线程喂文件字节（更严格，但 m4a 在管道上可能探测失败）
       决策：先直接传路径，跨格式最稳
输出   保持 stdout 管道，读取循环改为「读线程 + 队列 + deadline 检查」
       （现有的 selectors 用法在 Windows 上只支持 socket）
结束   统一按 6.8 使用 Job Object：恢复主线程前完成 AssignProcessToJobObject 并设置 `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`；取消时先正常终止并等待，超时关闭对应 Job；创建/赋值失败时用 `taskkill /F /T /PID` 兜底。



```

ffmpeg 命令其余部分（`-ac 1 -ar 8000 -f s16le -`、`-xerror`、`-nostdin`）与平台无关。缓存键、缓存目录、并发名额逻辑全部不动。

### 6.4 歌词网络（`core/lyrics/http.py`）

```text
现状   selectors.DefaultSelector() 监听 curl 的 stdout 管道 + stderr 管道
问题   Windows 的 SelectSelector 只支持 socket，注册管道会 NotImplementedError/OSError
改法   两个读线程（stdout/stderr）→ 队列；主线程按 deadline 等队列；
       curl 自身已有 --max-time，取消时直接 terminate 进程
curl   Windows 10 1803+ 自带 C:\Windows\System32\curl.exe → shutil.which("curl") 能命中
       macOS 分支的 SystemConfiguration 代理探测逻辑在 Windows 上不需要（_curl_env 已按
       sys.platform != "darwin" 提前 return，不用改）
```

### 6.5 人声分离（`core/vocals.py`）

```text
进程组   start_new_session=(os.name == "posix") → Windows 用 CREATE_NEW_PROCESS_GROUP
杀树     按 6.8 统一纳入 Job Object；取消先正常终止，超时关闭对应 Job 回收进程树；Job Object 不可用时 `taskkill /F /T /PID <pid>` 兜底

tmp 目录  demucs 中间产物路径长度要留意（见 6.7 长路径）
demucs   Windows 有 win_amd64 轮子；torch 用 CPU 版（--index-url .../whl/cpu）
版本     torch / torchaudio / demucs 三个一起钉死，见 8.7
并发     demucs 的 -j 默认 0，无 GPU 时等于 1，CPU 上不走多进程
         → 不会 spawn 子进程重复执行 --momo-demucs；但要在 Windows 上实测确认
导入时机 torch / demucs 是 job 线程里延迟 import 的，首次 5–15s，不阻塞主界面
ffmpeg   已经是它的前置依赖（先把源转 wav 再喂 demucs），Windows 上同样可用
```

#### 模型权重：必须收进应用数据目录（新增改动）

现状 `_separate()` 只设了 `HF_ENDPOINT`，没设 `TORCH_HOME`：htdemucs 权重要去 `%USERPROFILE%\.cache\torch\hub\checkpoints` 找，首次分离需要联网下载约 80 MB。两个后果：断网时"完全本地运行"的承诺不成立；卸载后权重残留在这个应用管不到的目录。

**已定：**

```text
1  设 TORCH_HOME = <DATA>/cache/torch，权重落进应用自己的数据目录
   用户删掉 %LOCALAPPDATA%\momo uta 就等于干净卸载
2  full 变体预置 htdemucs 权重（约 80 MB）；缺失 / 校验失败时复制到 TORCH_HOME，并在临时文件校验 SHA-256 后原子替换（有效权重不重复复制）
   → 装了就能离线分离，符合 README「完全本地运行」的口径
3  thin 不预置：首次分离仍会联网下载，缺失时页面顶部照现有逻辑给工具警告
```

预置方式的取舍：

```text
A 打进 PyInstaller datas → 包内即取，无额外解压步骤，构建脚本简单   ← 采纳
B 打包后单独拷到 dist 目录 → 更直观，但容易被 --clean 冲掉，CI 也容易漏
```

### 6.6 工具搜索（`core/tools.py`）

```text
现状候选   BUNDLE/bin、/opt/homebrew/bin、/usr/local/bin、~/.local/bin、~/.pyenv/shims、PATH
Windows   BUNDLE/bin、%LOCALAPPDATA%\Microsoft\WinGet\Links、
          %USERPROFILE%\scoop\shims、C:\ProgramData\chocolatey\bin、
          C:\ffmpeg\bin、PATH（shutil.which 自动补 .exe）
必改     判断可执行时 Windows 不能用 os.access(X_OK) 语义 → 用 p.is_file() + 后缀匹配
```

### 6.7 Windows 文件系统差异（逐条检查，容易漏）

| 差异 | 影响点 | 处理 |
|---|---|---|
| MAX_PATH 260 | 曲库扫描、导入、缓存、demucs 临时目录及外部工具 | 主方案：应用 manifest 声明 `longPathAware`，并在支持的 Windows 版本启用 LongPathsEnabled；不要全局盲目给路径加 `\\?\`（相对路径、部分库与外部工具不兼容）。对无法遵循系统长路径策略的调用点单独封装并测试。验收覆盖导入、扫描、波形、音频 helper 和 demucs 临时目录的长路径 |
| 路径大小写不敏感 | `library_index` 以路径为键、指纹去重、`imports.json` 历史 | 不直接对领域数据或 nhlrc 做小写转换。Windows 仅对本机缓存/索引键使用 `os.path.normcase`；若索引会持久化，须明确其为可重建缓存并保留原始显示路径。导入 mac 数据时按规范化路径做去重，遇到仅大小写不同的冲突要提示/记录，不静默覆盖 |
| 盘符/UNC | 导入路径、`/audio/<uid>` 的 uid 生成（指纹 uid 与路径无关，安全） | 只影响缓存键，无领域影响 |
| 非法文件名字符 `<>:"/\|?*` | 导出 LRC/nhlrc 时的默认文件名（歌名可能带 `/`、`?`） | `save_text` 的 `default_name` 做 sanitize |
| 文件被占用无法改名 | `os.replace`、日志轮转 | 见 6.2 重试 |
| 行尾 CRLF | LRC 导入导出、nhlrc 写入 | 写文件时固定 `\n`（`open(..., newline="\n")`），读时 `universal newlines` 已兼容 |
| BOM | 用户手工用记事本存的 LRC 可能带 BOM | 导入时 `encoding="utf-8-sig"` 兜底 |
| 保留名 CON/PRN/AUX | 歌名恰好是这些 | sanitize 时加后缀 |

### 6.8 子进程统一规范（新增 `platform_win/console.py`）

```python
CREATE_NO_WINDOW = 0x08000000
def spawn_kwargs():
    return {"creationflags": CREATE_NO_WINDOW,
            "startupinfo": STARTUPINFO(dwFlags=STARTF_USESHOWWINDOW, wShowWindow=SW_HIDE)}
```

所有 `Popen`（ffmpeg / curl / demucs / momo-audio）统一走这个封装，避免打包后黑框闪烁。开发态可以关掉方便看日志。此封装还须提供 Job Object 生命周期管理：进程以 suspended 状态创建、加入启用 `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` 的 Job 后再恢复；进程句柄与 Job handle 由任务对象持有并在正常退出 / 取消 / 超时路径释放。若使用标准 `Popen` 无法满足“加入 Job 后再运行”，应由 Win32 `CreateProcess` 封装创建，不能把“事后再 Assign”当作等价保证。系统拒绝 Job 时记录并执行 `taskkill /F /T /PID` 兜底。

---

## 7. 前端改动

原则：**只改呈现，不改业务逻辑**。前端 30 个模块里的 owner / reducer / token 机制全部复用。

```text
player.css      font-family: -apple-system,"Hiragino Sans",sans-serif
                → "Yu Gothic UI","Meiryo UI","Microsoft YaHei",-apple-system,sans-serif
                再检查 font-weight 在 100/300 上的渲染差异（mac 常用细体，Windows 会糊）
shortcuts.js    帮助面板里的 "Cmd" / "⌘" → 按平台显示 "Ctrl"
                按键逻辑本身已经 e.metaKey||e.ctrlKey，无需改
player.html     标题提示里的「⌘A」文案
新增            托盘/退出相关文案（若有）
不做            不引入 CSS 变量重构、不引入构建步骤、不新增前端依赖
```

平台标识注入：`web.py` 已经在 `<head>` 注入了 `window.__CFG`，顺手加一个 `platform` 字段（"win32"/"darwin"），前端据此切换文案，比读 `navigator.platform` 可靠。

---

## 8. 打包与分发

### 8.1 PyInstaller（onedir）

```text
console=False        窗口应用（注意：此时 sys.stdout/stderr 为 None，logsetup 已有 try/except 兜底）
icon                 assets/momo-uta-logo.ico（需要从 .icns 转一张 256×256 + 多尺寸 ico）
version resource     file_version_info（产品名「桃歌」、版本号、公司信息）
onedir               不做 onefile（onefile 每次启动解压 200MB+，首启会很慢）
```

目录布局：

```text
dist\win64\thin\momo-uta-thin\
  momo-uta-thin.exe
  _internal\...                    PyInstaller 运行时
  _internal\config\defaults.json
  _internal\data\tables\...
  _internal\momo_player\static\...
  native\momo-audio.exe            ← 音频 helper
  bin\ffmpeg.exe                   ← 两个变体都带
  licenses\
  LICENSE  THIRD_PARTY_NOTICES.md
```

full 在 thin 的基础上再加两样：

```text
dist\win64\full\momo-uta-full\
  _internal\models\umxhq\vocals-b62c91ce.pth ← 固定 SHA-256 的 UMX-HQ vocals 权重
  _internal\torch\...              ← torch / torchaudio 运行时（实测体积）
```

> helper 位置要和 `_helper_path()` 约定一致（建议 `Path(sys.executable).parent / "native" / "momo-audio.exe"`）。

原生 helper 在 CMake 构建时嵌入 `packaging/windows.manifest`。M6a 的 Windows PyInstaller spec 应将同一个文件的绝对路径传给 `EXE(manifest=...)`，并从构建产物的 `RT_MANIFEST` 资源确认 `longPathAware`。

### 8.2 构建脚本（`packaging/build.ps1`）

替代 `build.sh`，职责一一对应：

```powershell
param([ValidateSet('thin','full')] $Variant = 'thin')
# 1 基础依赖：pip install -e ".[windows,dev]" pyinstaller
# 2 full 额外安装 pinned CPU 运行时和 Open-Unmix：
#   pip install torch==2.7.1+cpu torchaudio==2.7.1+cpu --index-url https://download.pytorch.org/whl/cpu
#   pip install -e ".[vocals]"  # openunmix==1.3.0
# 3 编译 helper、下载并 SHA-256 校验 FFmpeg；full 再下载并校验 UMX-HQ vocals 权重
# 4 PyInstaller：python -m PyInstaller packaging/windows.spec
#   full 通过 hook + 显式 torch/lib/*.dll，带模型权重到 _internal/models/umxhq
# 5 tar.exe -a -c -f：Taoge-<ver>-win-x64-<variant>.zip（Zip64）
# 6 写 VERSIONS.txt / SHA256SUMS.txt；check_release_windows.py 验证 PE、资源、依赖和 ZIP
```

M6a 已验收的 thin 包为 `dist/win64/Taoge-1.6.12-win-x64-thin.zip`；验收器检查 x64 PE、主程序与 helper 的 `longPathAware` RT_MANIFEST、FFmpeg 版本/哈希、web 静态资源和 ZIP 内容。M6b 已完成 CPU Torch PyInstaller 探针；full 变体有独立手动 CI 验证，但在权重授权审查完成前不上传 artifact。

必须去掉的 mac 部分：`lipo` 架构校验、`codesign`、`ditto`、`dmg.sh`、`rosetta-bin`、`fix_zip_unicode.py`（Windows 文件名全 ASCII，不需要 Unicode 补丁）。

> `Compress-Archive` / `Expand-Archive` 都有已知的 2 GB 限制。thin 远低于此，full 当前实测约 360 MB；**打包一律走 tar/7z**，避免后续内容增长踩坑。解压说明里也提示用户用 7-Zip 或资源管理器（Win10 1803+ 内置解压支持 Zip64）。

### 8.3 变体：thin + full 都出（已定）

| | thin | full |
|---|---|---|
| 定位 | 轻量播放器 | 开箱即用，人声分离无需另装 |
| 内容 | 播放器 + 歌词 + LRC 编辑 + 波形 + ffmpeg + 音频 helper | thin + torch/torchaudio + Open-Unmix + **预置 UMX-HQ vocals 权重** |
| 人声分离 | 需外部 demucs（缺失时顶部工具警告，现状行为） | 内置，**断网也能跑** |
| 解包体积 | 约 200–250 MB | 约 1.5–1.8 GB |
| zip 体积 | 约 70–100 MB | 实测约 360 MB（以最终审查包为准） |
| 构建耗时 | 5–10 分钟 | 30–60 分钟（PyInstaller 收 torch 很慢） |

**交付顺序：先 thin，验证通过后再发 full。** 理由：`PyInstaller + torch` 是独立风险（DLL 收集、hook 兼容、体积），和"应用能不能跑"绑在一起会拖死首发节奏。

full 的打包要点：

```text
torch DLL      torch\lib\*.dll 必须显式进 binaries；不要指望 collect_all 自动搞定
排除           torch\include / torch\test / torchgen / *.lib / *.pdb（省 200–300 MB）
hook           确认 pyinstaller-hooks-contrib 版本含 hook-torch，否则手写 hook
构建探针：`packaging/torch_probe.py` + `torch_probe.spec`，用 PyInstaller onedir 冻结后直接运行；校验 `torch==2.7.1+cpu`、`torchaudio==2.7.1+cpu` 的导入与 CPU 张量运算。full 安装固定 `openunmix==1.3.0`，模型 checkpoint 单独校验 SHA-256。
失败兜底        若 PyInstaller+torch 打不出来：full 退回"thin + 内嵌安装脚本"，
               或只发 thin——此时应该改口径，不要硬扛
```

> full 的 zip 如果逼近 1 GB，会明显伤害国内用户体验（下载/解压/杀软扫描）。**预置模型 + CPU torch 就是上限，不再加任何东西。**

### 8.4 ffmpeg 必须内置，但改用自建最小构建

因为 m4a/aac 解码走 ffmpeg 兜底，**thin 包不内置 ffmpeg 就等于不能播 m4a**（网易云下载的主流格式）。决策：两个变体都内置 `bin\ffmpeg.exe`。

关键变化：**不再使用第三方发行构建（Gyan essentials），改由 [`packaging/ffmpeg/build-minimal.sh`](../packaging/ffmpeg/README.md) 从上游源码自行构建。**

```text
版本          FFmpeg 9.1
源码          https://ffmpeg.org/releases/ffmpeg-9.1.tar.xz
源码 SHA-256  1a4d394ae63d190a526cd052eb4415c156b5c5e2df37efab41a7de0b8fde2433
configure     --disable-everything + 只启用实际调用的 demuxer/decoder/muxer
外部库        无（不含 x264/x265/xvid/gnutls/zimg …）
```

> 为什么必须换：Gyan essentials 是 `--enable-gpl --enable-static`，静态链接了数十个外部库。GPLv3 §6 要求的"对应源码"因此要覆盖**每一个**被链接的库及其构建脚本——只附一份 `ffmpeg-9.1.tar.xz` 并不满足，这正是之前发布被卡住的根因。
>
> 换成不链接外部库的最小构建后，完整对应源码收敛为两件东西：上述未经修改的上游 tarball + 构建脚本本身。义务闭环，且任何人可复现同一二进制。
>
> 正向副作用：`ffmpeg.exe` 从约 120 MB 降到 2–4 MB，两个包都会显著变小。
>
> 校验链：`scripts/check_ffmpeg_minimal.py` 断言版本、必备 demuxer/decoder/muxer、wav→f32le 管道，并**拒绝**任何含外部库开关的构建；`check_release_windows.py` 再校验 `BUILD-INFO.json` 的 `ffmpeg_source_sha256`，以及包内 `licenses/ffmpeg-buildconf.txt` 是否记录了同一份来源声明。

> 人声模型：改用 Open-Unmix UMX-HQ `vocals-b62c91ce.pth`。[官方代码](https://github.com/sigsep/open-unmix-pytorch) 为 MIT，[Zenodo 3370489](https://zenodo.org/records/3370489) 对该权重明确标注 MIT；构建固定 URL + SHA-256，并随包保留 notice。训练数据为 MUSDB18（非商用数据集），已在 `THIRD_PARTY_NOTICES.md` 注明。

> 备选（不进本期）：实现 Windows Media Foundation 的 AAC/MP4 解码路径，可彻底摆脱 ffmpeg。

### 8.5 CI（`.github/workflows/windows.yml`）

```text
push / pull_request:
  windows-latest + Python 3.12
  cache 未命中时：MSYS2 构建最小 FFmpeg → check_ffmpeg_minimal.py 校验
  安装 .[windows,dev] + PyInstaller 6
  运行 architecture / lint / Python / Node 检查
  构建 thin → check_release_windows.py → 上传 ZIP 与 SHA / VERSIONS 清单

workflow_dispatch(full_validation=true):
  同样的最小 FFmpeg 步骤
  安装 torch==2.7.1+cpu / torchaudio==2.7.1+cpu / openunmix==1.3.0 / numpy==1.26.4
  PyInstaller 冻结并运行 torch_probe
  构建 full → PE、UMX-HQ 模型 SHA 和 ZIP 验收 → Python 合成测试音 → UMX-HQ smoke
  full artifact 暂不上传（人工决定）
```

thin 的上传归档资产名保持 ASCII（`Taoge-<version>-win-x64-thin.zip`）；full validation 只验证、不上传。Windows CI 用 `actions/cache` 缓存 `build/ffmpeg-minimal`，cache key 取构建脚本的哈希，改了 configure 会自动重建。

> 状态：M6a thin 已通过 hosted run；M6b full 换成 UMX-HQ 后需重新跑一遍本地与 CI 验证。FFmpeg 改成自建最小构建后，原先"对应源码交付路径未落实"的阻断项已消除——发布前剩下的只是常规动作：跑通测试、定版本号、重建并校验两个包。

### 8.6 代码签名

```text
本期：不签名。首启 SmartScreen 会拦一次（"更多信息 → 仍要运行"），README 里写清楚。
后续：OV/EV Authenticode 证书 → signtool sign /fd sha256 /tr <timestamp> momo-uta-thin.exe
      注意：签名要在打 zip 之前，且 helper exe 也要签。
```

### 8.7 依赖版本与钉法

**Python 3.12。** 依据：SudachiPy 0.7.0 在 PyPI 上提供的是 `sudachipy-0.7.0-cp310-abi3-win_amd64.whl`（已核对），abi3 前向兼容，3.10–3.14 通用，**不构成版本约束**。真正的约束来自 torch 与 PyInstaller，3.12 是这两个的甜点区。

| 依赖 | 版本 | 说明 |
|---|---|---|
| Python | 3.12.x | 与 mac 的 3.13/3.11 分叉无关，本仓库自成一套 |
| SudachiPy | 0.7.0 | `cp310-abi3-win_amd64`，现成轮子 |
| sudachidict_core | 20261015 | 纯数据包；0.7 需要 V1 词典格式，此版本起提供 |
| pywebview | 6.2.1 | 与 mac 同版本 |
| pythonnet | 3.0.x | **Windows 必需**，pyproject 里按平台条件加 |
| PyInstaller | 6.x | full 需要含 hook-torch 的 hooks-contrib |
| torch / torchaudio | 2.7.1+cpu | 只有 full 装；两个库版本必须一致 |
| demucs | 4.1.0 | 与 mac arm64 一致；full 使用本地 htdemucs repo |
| NumPy | 1.26.4 | Demucs audio.py 实际导入，显式固定 |
| ffmpeg | 9.1 essentials 静态构建 | 固定来源、校验 sha256，两个变体都带 |
| miniaudio | 0.11.x | C++ 单头文件 |
| SoundTouch | 2.3.3 | 静态链接 |
| nlohmann/json | 3.11.x | C++ 单头文件 |

```text
pyproject.toml 需要新增的条件依赖：
  "pythonnet>=3.0; sys_platform == 'win32'"
  （pyobjc-* 保持 sys_platform == 'darwin'）

torch / torchaudio / demucs 继续放 optional-dependencies(vocals)，
  但 Windows 必须从 CPU 源安装：
  pip install torch torchaudio --index-url https://download.pytorch.org/whl/cpu
```

> 版本号在 M0 用 `pip index versions` / 实际安装确认一次，然后**全部钉死**（含 ffmpeg 的 sha256）。不做版本浮动区间：这个项目的可复现性比"自动拿最新"重要。

---

## 9. 测试与验收

### 9.1 现有测试的可移植性盘点

| 结论 | 测试文件 |
|---|---|
| 直接可跑 | 绝大多数：annotate / annotation / lyrics / nhlrc / lrc_* / library* / playlists / importing / jobs / fingerprint / http / ui_smoke / v2_*；waveform 纯数据逻辑待拆出独立测试 |
| 需要 win 分支或跳过 | `test_single_instance.py`（fcntl）、`test_hotkeys.py`（Carbon）、`test_native_audio_swift.py`（Swift 源码静态检查）、`test_fsio.py`（锁语义）、`test_tools.py`（mac 路径）；`test_http_static.py` 的 symlink 用例若报 WinError 1314 则按权限跳过 |
| 按里程碑临时跳过 | `test_native_audio.py` 的 helper 子进程用例 / `test_native_audio_events_http.py`（M2 后以 Windows fake helper 替换）；`test_waveform_cache.py` 和 waveform HTTP 集成（M4 后恢复）；`test_vocals.py` 的 POSIX process-group 用例（M6 后恢复） |
| 前端（node） | `audio_engine.test.cjs` 等 11 个 `.cjs` 全部可跑（纯 VM 测试，与 OS 无关） |

策略：**不改测试语义，加 skip/parametrize**。

```python
@unittest.skipUnless(sys.platform == "darwin", "Carbon 热键")
```

新增：

```text
test_native_audio_protocol.py   用 Python 写一个 fake helper（回放预置帧）对拍桥层校验，
                                验证 seq/load_id/错误分类，不需要真音频
test_win_paths.py               数据根目录、长路径、非法字符 sanitize
test_win_fsio.py                msvcrt 锁的互斥性（可起两个子进程对拍）
test_vocals_home.py             TORCH_HOME 指向数据目录；预置权重存在时不联网
```

### 9.2 回归门槛（对应 mac 的 `make test`）

```powershell
# 建议写成 Taskfile.ps1 或 Makefile.win
python scripts/check_arch.py
python scripts/check_js.py
python -m pyflakes src scripts tests
python -m unittest discover -s tests
node --experimental-vm-modules --test tests/*.test.cjs
```

前四项在 M0 就要全绿（除了 9.1 里标注 skip 的）。

### 9.3 手工验收清单（发布前必过）

```text
启动
  □ 首次启动自动建 %LOCALAPPDATA%\momo uta\data 与默认排除词
  □ 第二个实例提示「已经在运行」并把已有窗口拉到前台
  □ 无 WebView2 时给出可执行的引导提示
  □ 关闭按钮 → 隐藏 + 继续播放；托盘图标存在；双击托盘召回
播放
  □ 6 种格式各一首：播放/暂停/拖动/上一首/下一首
  □ 0.5×/0.75×/1.25× 变速，音高不变
  □ -6/+6 半音变调，速率不变
  □ 单句循环连续 10 分钟无漂移；与变速叠加正常
  □ 列表/单曲/随机三种模式；关闭窗口后仍在放
  □ 播放 A 时查看 B，不打断 A；句级操作跳回 A
歌词
  □ 自动匹配网易云成功；手动重搜 → 候选 → 选用
  □ 振假名/罗马音/键位/翻译四列正确
  □ 逐句读音编辑后保存、重开仍在
LRC 编辑
  □ 波形显示、逐句定位、波形对轴
  □ 时间戳编辑、拆行合并、多选删除、撤销重做
  □ 自动保存、冲突提示、快照恢复、导入导出
  □ 编辑模式内单句循环试听
曲库
  □ 导入音乐、导入音乐+本地 LRC、导入文件夹
  □ 新建/重命名/删除歌单、多选移动、从歌单移除
  □ 扫库、缺失文件重建、指纹识别
人声分离
  □ thin：无 demucs 时给出工具警告而不崩
  □ 有 demucs 时任务排队、进度、缓存、取消
  □ full：**断网**状态下首次分离成功（预置权重生效）
  □ 权重落在 %LOCALAPPDATA%\momo uta\data\cache\torch，不在 %USERPROFILE%\.cache
  □ 删掉 %LOCALAPPDATA%\momo uta 后重启，能重新初始化
系统集成
  □ Ctrl+Alt+←/→/P 在任意前台程序下生效
  □ Ctrl+S 保存、Ctrl+A 全选、Ctrl+Z 撤销
  □ 「打开数据目录」打开资源管理器
  □ 托盘「退出」→ 保存成功才退出；保存失败窗口拉回
  □ 中文路径、超长路径、含空格路径各一首
进程
  □ 退出后无残留 momo-audio.exe / ffmpeg.exe / demucs 进程
  □ 主进程崩溃后 helper 与 ffmpeg 也不残留（Job Object 生效）
```

#### 9.4 干净 Windows 实机验收记录

先在独立 Windows 11 x64 VM/干净机器中解压候选 ZIP；记录 Windows build、WebView2 Runtime 版本、包变体与 SHA-256。首次启动前断网状态按 9.3 检查默认数据目录、WebView2 引导、窗口/托盘/单实例；网络可用时完成播放/歌词/LRC/曲库操作；full 首次分离前再次断网并确认 torch 缓存位于 `%LOCALAPPDATA%\momo uta\data\cache\torch`。逐项填通过/失败/不适用和证据，失败项不可只依据开发机或 hosted runner 冒充通过。

| 项目 | 结果（通过/失败/未测） | 复现步骤/证据 |
|---|---|---|
| Windows build / WebView2 Runtime / ZIP SHA-256 |  |  |
| 首启数据初始化、第二实例、托盘、关闭后继续播放 |  |  |
| 六种格式、变速变调、循环、播放列表与切换 |  |  |
| 歌词匹配/编辑、LRC 波形/保存/恢复、曲库导入导出 |  |  |
| thin 无 Demucs 提示、有 Demucs 任务队列 |  |  |
| full 断网首次分离、torch 缓存落点 |  |  |
| 中文/超长/空格路径、热键、退出握手与崩溃回收 |  |  |
| 播放偶发爆音（音源/格式/设备/复现频率） |  |  |
| 退出后残余声音时长（同时记录主进程/helper 退出时间） |  |  |

---

## 10. 里程碑

依赖顺序是硬性的：**没有 M2 就没法验证 M3，没有 M2 也没法验证 M5 的托盘菜单**。

| 里程碑 | 内容 | 验收 | 相对量 |
|---|---|---|---|
| **M0 环境与基线** | 装 Python **3.12** + venv、源码入新仓库、`pyproject.toml` 加 `pythonnet`、验证 SudachiPy/torch 轮子可装、跑通 check_arch/check_js/pyflakes/unittest（带 skip） | 四条命令全绿 + `python -c "import sudachipy"` 通过 | S |
| **M1 能开窗** | pywebview + WebView2 打开页面；HTTP 服务正常；`/api/song` 返回数据 | 页面能显示曲库、歌词注音正确 | S |
| **M2 音频 MVP** | C++ helper：miniaudio 解码 + WASAPI + load/play/pause/seek/status + v1 协议；Python 桥管道改造 | 三个格式能播、能拖进度、时间准 | **L** |
| **M3 变速/变调/循环/事件化** | SoundTouch 接入、loop buffer、250ms current、engine/ended/error 事件、ffmpeg m4a 源 | 4.4 音频验收全过 | **L** |
| **M4 平台工具层** | paths / fsio 锁 / waveform ffmpeg / lyrics curl / tools / 长路径 / 原子写重试 | 波形能出、歌词能搜、导入导出正常 | M |
| **M5 系统集成** | 托盘、热键、文件对话框、单实例、关窗隐藏、退出握手、CREATE_NO_WINDOW | 9.3 的「启动/系统集成/进程」全过 | M |
| **M6a thin 打包 + CI** | vocals 进程树与 TORCH_HOME、windows.spec（thin）、build.ps1、windows.yml（thin）、薄包验收 | Win11 本机产物通过 PE/manifest/资源/ZIP 检查并 HTTP 200；GitHub hosted run [48054731382](https://github.com/KronosOceanus/momo_uta_windows/actions/runs/48054731382)（commit `e5dbb0b`）的测试门禁、thin 构建、包校验及 artifact 上传均成功 | M |
| **M6b full 打包** | PyInstaller+torch 探针 → spec 的 full 分支、固定 NumPy、预置 UMX-HQ 权重、手动 full CI 与离线 smoke | 旧 HTDemucs 构建 hosted run [48054731382](https://github.com/KronosOceanus/momo_uta_windows/actions/runs/48054731382) 已验收；当前 UMX-HQ 实现须重新通过本机与 hosted 离线 smoke。full artifact 不上传；公开再分发仍受 FFmpeg GPL 对应源码义务审查阻挡 | M |

优先级建议：M2 一有能出声的最小版本就并进来，不要等 M3 做完——**尽早验证"协议对得上"这件事**，它是整个移植的地基。M6b 的 `PyInstaller + torch` 探针可以在 M2 之后的任意空档先做，不必等到最后。

---

## 11. 决策记录与剩余事项

### 11.1 已定（2026-12-08）

| # | 事项 | 结论 |
|---|---|---|
| 1 | Python 版本 | **3.12**（SudachiPy 是 abi3，不构成约束；详见 8.7） |
| 2 | 变体 | **thin + full 都出**；full 预置 htdemucs 权重（详见 8.3） |
| 3 | 数据根目录 | **`%LOCALAPPDATA%\momo uta\data`**（详见 6.1） |
| 4 | 分发形式 | **便携 zip**，不做安装器；本期不签名 |
| 5 | 导入入口 | **拆成「导入文件」「导入文件夹」两个入口**（详见 5.3） |
| 6 | 音频质量口径 | **SoundTouch 可接受**，0.5× 的轻微金属声算通过；不预留换引擎预算（详见 4.5） |
| 7 | 播放头时间基准 | 以实际呈现音频对应的源时间为准；不得用解码预读帧数冒充播放头（详见 4.2） |
| 8 | helper 帧输出 | 命令与 tick 线程统一投递到单一输出队列，由输出线程分配 seq 并写 stdout（详见 4.2） |
| 9 | 子进程回收 | 统一纳入 KILL_ON_JOB_CLOSE Job Object，优先正常退出，必要时 taskkill 兜底（详见 6.8） |
| 10 | 长路径 | 以 `longPathAware` manifest + 系统 LongPathsEnabled 为主；不全局添加 `\\?\` 前缀（详见 6.7） |
| 11 | 第三方再分发 | FFmpeg 改为**自建最小构建**（不链接外部库），对应源码 = 上游 tarball + `packaging/ffmpeg/build-minimal.sh`；UMX-HQ 权重按 Zenodo MIT 记录随包（详见 8.4） |

### 11.2 剩余事项（不阻塞开工，实施中逐个定）

```text
· hosted 验收已执行：run 48054731382 的 thin + full-validation 均成功；最新 docs 提交 run 48057175365 的 thin 也成功。
· 2026-12-09 在当前 Windows 11 Home 主机重新运行 scripts/check_release_windows.py：thin/full ZIP、PE manifest、FFmpeg、模型哈希和包元数据检查均通过。此机未检测到 Hyper-V/Windows Sandbox/VMware/VirtualBox，不能作为干净 VM 验收环境。
· 9.3 桌面交互验收尚未完成。2026-12-09 在本机使用全新 `MOMO_HOME` 启动 thin 包：窗口标题为「桃歌 v1.6.12」、HTTP 返回 200、首次启动创建默认词表/配置与 cache/lyrics/vocals/tmp 目录，关闭后未见本次新建的 app/helper/ffmpeg 进程残留。此为开发机隔离数据目录 smoke，不等同干净 VM；第二实例、缺失 WebView2 提示、完整播放/歌词/LRC/系统集成/断网 full 首次分离等仍待独立 Windows 11 VM/机器逐项验收。
· 已关闭：FFmpeg 对应源码义务。改为自建最小构建后，源码 = 上游 ffmpeg-9.1.tar.xz
  （sha256 1a4d394a…）+ packaging/ffmpeg/build-minimal.sh，二者均已入库；
  check_ffmpeg_minimal.py 与 check_release_windows.py 会拒绝任何链接外部库的构建。
· 已关闭：UMX-HQ 权重许可。Zenodo record 3370489 标注 MIT，权重按固定 URL+SHA-256 随包，
  训练数据（MUSDB18）来源已在 THIRD_PARTY_NOTICES.md 注明。
· 待做：换 UMX-HQ + 最小 FFmpeg 后，thin / full 需要重新跑一次完整构建与验收。
```

---

## 12. 附录

### 12.1 开发命令速查（Windows）

```powershell
# 环境（Python 3.12）
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"

# full 变体额外装（CPU 源，别装成 CUDA 版）
pip install torch==2.7.1+cpu torchaudio==2.7.1+cpu --index-url https://download.pytorch.org/whl/cpu
pip install demucs==4.1.0

# 跑应用（开发态，带控制台方便看日志）
python -m momo_uta_app

# 检查
python scripts/check_arch.py
python scripts/check_js.py
python -m pyflakes src scripts tests
python -m unittest discover -s tests
node --experimental-vm-modules --test tests/*.test.cjs

# 编译音频 helper
cmake -B build\native -S native\momo-audio-win -DCMAKE_BUILD_TYPE=Release
cmake --build build\native --config Release

# 打包
.\packaging\build.ps1 thin
```

### 12.2 关键文件索引（迁移时对照）

```text
docs/architecture.md                        分层、数据归属、模块地图（本文的母文档）
docs/reference/audio.md                      音频引擎现状与失败处理
docs/reference/packaging.md                  打包与发布现状
docs/reference/library.md                    曲库/歌单/导入
docs/reference/nhlrc.md                      歌词文件格式
src/momo_uta_app/__main__.py                 桌面壳全部平台相关代码都在这里
src/momo_player/service/native_audio.py      v1 协议守门员（改之前先读完）
native/momo-audio/main.swift                 C++ helper 的行为参考（逐函数对照）
packaging/models/htdemucs/                   预置权重（full），构建时进包
packaging/momo_uta.spec                      PyInstaller 基线
.github/workflows/release.yml                CI 基线
```

### 12.3 一句话备忘

```text
把 Swift 的语义翻成 C++，把 Unix 的 API 换成 Win32，
把「点 Dock 图标回来」换成托盘，别的地方尽量一个字都别动。
```
