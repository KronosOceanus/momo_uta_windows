# 方案 01：Windows 原生媒体后端（W-01 / W-02 / W-03 / W-05）

> 对应 TODO：W-01、W-02、W-03、W-05
> 参考：`momo_uta/docs/implementation/原生媒体解码方案A-2026-12-09.md`、`原生媒体解码方案B-2026-12-09.md`，以及 macOS v1.6.19 的 `native/momo-media/main.swift`、`core/media.py`、`docs/reference/media.md`
> 只移植**一次性 helper 接口、进程/错误语义与验收方法**；Windows 实现改用 Media Foundation，miniaudio 当前只承担 PCM 重采样/声道转换（解码 fallback 尚未实现）。

## 1. 为什么做

Windows 旧版 `thin` / `full` 曾携带 Gyan FFmpeg 9.1 essentials，实际构建材料未完成复核，因此作为本次移除随包 FFmpeg 的动因。当前构建已改用 Media Foundation 原生 helper，Windows 变体不再下载或携带 FFmpeg。显式外部 FFmpeg 仅在用户设置 `MOMO_FFMPEG` 且 backend 为 `auto` / `ffmpeg` 时可用；这不替代法律审查，也不意味着应用或其他依赖的所有许可问题自动消失。

macOS 1.6.19 的工程解法是不再随包 FFmpeg，媒体处理改由系统原生 helper 承担。Windows Media Foundation 承担解码主路径，miniaudio 用于 PCM 重采样/声道转换；将来若接入 miniaudio decoder，也须作为独立经过格式夹具验证的能力。Windows Media Foundation 的格式覆盖仍受 OS build、媒体组件与 codec/profile 影响；下文格式为验证目标，不是对所有系统/文件的无条件支持承诺。

| 位置 | 当前状态 |
|---|---|
| `src/momo_player/core/waveform.py` | 通过 `MEDIA.start_pcm` 调用 native helper；auto 预检只对明确 `unsupported_format` 使用显式外部 FFmpeg |
| `src/momo_player/core/vocals.py` | 通过 `MEDIA.probe` / `MEDIA.to_wav` 处理输入输出；Demucs 命令保持独立 |
| `native/momo-audio-win/main.cpp` | 播放解码与时长探测由 Media Foundation `IMFSourceReader` 进程内完成 |
| `packaging/build.ps1` | 构建并复制 native helpers；不下载/复制 FFmpeg |
| `packaging/windows.spec` | 不打包 FFmpeg license/binary；full Torch/Demucs logic 保持单独管理 |
| `scripts/check_release_windows.py` | 递归拒绝 FFmpeg/FFprobe/FFplay/常见 FFmpeg DLL，并验证目录和 ZIP |

## 3. 目标

```text
· 波形 / Demucs 输入输出 / 播放解码 / 时长 probe 全部走 Windows 原生解码
· thin、full 都不随包任何 FFmpeg 二进制（ffmpeg.exe / ffprobe.exe / 相关 DLL）
· 原生不支持的格式：明确报错；只有用户显式配置 MOMO_FFMPEG 且后端为 auto 才回退
· 既有 v1 音频事件协议、播放时间基准、缓存/取消/超时语义一律不变
```

## 4. 设计

### 4.1 新增 `momo-media.exe`（一次性 CLI helper）

与 macOS 的 `momo-media` 同一套命令面（便于两边对照，也便于以后共享 `core/media.py`）：

```text
momo-media-pcm  --input <path> --rate <int> --channels 1 --format s16le   → stdout PCM
momo-media-wav  --input <path> --output <path> --rate <int> --channels <int> --bits 16
momo-media-probe --input <path>                                           → stdout 一行 JSON
```

（实际可执行文件名按子命令拆成 `momo-media.exe pcm|wav|probe`，与 mac 一致。）

方案 01 helper/bridge 已实现；波形和 vocals 媒体转换调用方现已改用 facade。`momo-audio-win` 也已将播放解码迁移到进程内 Media Foundation `IMFSourceReader`，不再由播放器 spawn FFmpeg。Windows thin/full 构建已移除 bundled FFmpeg 下载和 copy；release checker 拒绝包内 FFmpeg 二进制、常见 DLL 和 ZIP 成员。真实 Windows helper 集成覆盖 PCM WAV probe/PCM/WAV、中文/长路径、waveform cache、vocals 转换、播放器格式 load/seek/loop 与真实设备播放回归。Demucs 仅完成 warm-cache synthetic smoke；真实用户样本、cold-cache 和其他 Windows 版本仍待验收。

当前范围说明：**W-01 波形/vocals 与 W-02 播放器使用系统媒体 API；W-03 已从 Windows thin/full 包移除 FFmpeg；工具/测试仍可使用用户显式配置的外部 FFmpeg 或 fixture-generation FFmpeg。**

约定（参照 mac helper 的进程/JSON 语义，Windows 使用相同命令与结果形状）：

```text
成功 exit 0
失败 exit 非0，stderr 一行 JSON {"error": "<code>"}
pcm 模式 stdout 只输出 PCM，日志一律走 stderr
wav 先写临时文件，成功后原子替换到目标路径
probe：{"duration": 秒, "sampleRate": float, "channels": int}
错误码：input_missing / unsupported_format / no_audio_track / decode_failed /
        permission_denied / disk_full / audio_changed / timeout / cancelled /
        media_missing / output_failed
```

### 4.2 解码实现

```text
主解码器  Media Foundation：IMFSourceReader（同步 ReadSample）
          本机 MP3 / AAC / M4A / OGG/Vorbis / OGG/Opus / PCM stereo / PCM 5.1 夹具已过 probe + PCM/WAV；FLAC STREAMINFO 时长读取、未知样本数回退及 1 小时 probe/播放器 load+seek 均已验证；MP4/MOV、ALAC 和更广 OS/codec 组合待验证
格式兜底  miniaudio decoder 未在本阶段接入；不将其列为已支持格式
采样/声道转换  miniaudio `ma_data_converter` 流式转换；需继续用多声道、重采样及回归样本验证质量
尚未承诺  WMA / APE / DSD / 部分 MKV 音轨，以及不同 Windows build/profile 的普遍兼容性
          上述已测矩阵仅记录本机夹具结果，不构成所有系统/编码参数支持承诺
          只有能确认 codec 缺失时返回 unsupported_format；损坏/不确定错误返回 decode_failed
```

要点：

- `MFStartup(MF_VERSION)` / `MFShutdown`，宽字符路径交给 `MFCreateSourceReaderFromURL`；程序带 `longPathAware` manifest，长路径行为仍需在目标系统实测。
- Media Foundation 输出源采样率/声道数的交错 16-bit PCM；普通格式的 `probe` 调用 `request_pcm()` 验证 MF 能否协商该 PCM 输出，随后不读取/验证全量 sample。FLAC probe 时长优先读取 STREAMINFO 的总采样数与采样率，不全量解码；仅 STREAMINFO 缺失/未知时才解码计帧兜底。`miniaudio ma_data_converter` 按请求的 `--rate/--channels` 分块转换并写 `s16le` / PCM WAV。成功 probe 不替代全量解码。
- 取消由 Python 侧 Windows Job Object 终止整个子进程树；PCM 消费者关闭时 helper 返回 `consumer_closed`。Python 为每次 WAV 转码分配唯一 staging 名称，helper 在同目录临时写入并原子发布到 staging，Python 再以不覆盖方式发布最终目标，并清理由该 staging 独占的 helper 临时件。
- 资源：按样本块读取，不把整首源音频放进内存。

### 4.3 `core/media.py`（与 mac 对齐的接口）

当前 `core/media.py` facade:

```text
MediaError(code, message, diagnostic)
media_path() -> str | None
backend() -> native | auto | ffmpeg（默认 native）
ffmpeg_path() -> 仅显式 MOMO_FFMPEG 的 bundle 外绝对可执行文件
start_pcm(path, rate) -> Popen
probe(src, timeout=10, cancel_requested=...) -> ProbeResult
to_wav(src, dst, rate=44100, channels=2, ...)
to_mono_16k(src, dst, ...)
```

`auto` 的 streaming path 先跑轻量 native probe，以便在输出 PCM 前识别 `unsupported_format`；此后若 native PCM 解码阶段出现其他错误，不会偷偷切换后端。路径解析不查询 PATH，不接受相对路径、包内路径或无效 backend 值。

查找顺序（Windows）：

```text
打包：<exe 目录>/native/momo-media.exe
开发：dist/native/momo-media.exe（或 build/ 下 CMake 产物）
未找到 → MediaError("media_missing")
```

### 4.4 后端选择（W-05）

```text
MOMO_MEDIA_BACKEND=native  严格原生，发行默认
MOMO_MEDIA_BACKEND=auto    原生 unsupported_format 时，允许回退到显式 MOMO_FFMPEG
MOMO_MEDIA_BACKEND=ffmpeg  本地对照/回滚用
```

MOMO_MEDIA_BACKEND 作用于 `core/media.py` 的 `probe`、PCM streaming（waveform）和 WAV 转换（vocals 等）；独立 `momo-audio.exe` 播放器仍固定使用 Media Foundation，不由该环境变量切换。

`auto` 的边界（与 macOS media contract 对齐，Windows 实现独立）：

```text
· 只在原生明确返回 unsupported_format 时回退
· 只使用显式 MOMO_FFMPEG 指向的 bundle 外绝对路径
· 不接受 PATH 自动搜索、相对路径、包内路径
· 取消、超时、无音轨、权限/磁盘错误、输入变化、helper 缺失均不回退
· 损坏/截断文件与不确定的 Media Foundation 错误统一 `decode_failed`；不得把任意 MF HRESULT 都映射成 `unsupported_format`
· 仅在有证据确认容器/codec 不受支持时，才可发出 `unsupported_format` 并允许 `auto` 一次性尝试用户配置的外部工具
· probe 是预检/诊断，不等价于实际完整解码；input WAV 与输出 WAV 仅在成功后原子发布
· wav 流式读取 PCM，stderr 与 stdout 不得相互阻塞；关闭/取消/超时时完整回收 helper
```


### 4.5 `waveform.py` 接入（已完成）

`waveform._decode()` 已使用 `MEDIA.start_pcm(request.path, request.rate)` 代替 FFmpeg 命令。沿用原有 `_open_audio` 前置版本/路径校验、峰值流处理、临时 cache 发布、同 key 锁、全局并发名额、deadline/取消、helper Job Object 回收与 `WaveformError` 处理；cache hit 仍不等待或启动 helper。helper 缺失现返回 `media_missing`（前端只显示文本，不解析 code）。

验证：`tests/test_waveform_cache.py` 覆盖 facade 假子进程下的 PCM、空输出/非零退出/错位样本、并发、取消/超时、回收与输入变化；Windows `tests/test_win_waveform.py` 对真实 helper 通过 reader 清理、长路径 WAV 和 cache 发布/复用。


### 4.6 `vocals.py` 接入（helper smoke 与真实模型 smoke 已完成）

```text
probe     MEDIA.probe(audio) 做音轨/时长预检
输入      MEDIA.to_wav(src, staged_input, 44100, 2) → 标准 PCM WAV，Demucs 不再读取任意源格式
推理      现有 Demucs 命令与 worker/任务队列不变，只把输入路径替换为 staged_input
输出      MEDIA.to_wav(vocals.wav, staged_wav, SAMPLE_RATE, 1) → 单声道 PCM WAV
```

每个 helper 调用复用 vocals `run_timeout_s` 预算上限并传入 ticket cancellation predicate；媒体 timeout 映射既有 `SeparationTimeout(code=timeout)`，取消映射 `Cancelled`，异常时沿用 `_separate` finally 删除该 job 临时目录。原有 analyze、VOCALS cache 原子提交、begin_commit 锁与 meta 行为不变。Windows 上已用预置应用模型 cache 和 synthetic smoke WAV 跑过完整 `_separate`；PATH 保留 Windows 与 venv Python 运行依赖但不含 FFmpeg 目录，`MOMO_FFMPEG` 未设置，HF endpoint 指向本机不可达地址以防下载。实际结果为 1.0 秒 16 kHz mono PCM WAV、metadata 发布成功且 job 临时目录清空。此为当前机器的 warm-cache 合成输入 smoke，不代表真实歌曲/正式 full package 验收；冷缓存下载、不同 Windows 环境仍未验证。


### 4.7 播放 helper（W-02，已实现）

`native/momo-audio-win/main.cpp` 现由 `MfPcmStream` 在 decoder worker 内创建 `IMFSourceReader`，读取 presentation duration，并要求 MF 输出 48 kHz / stereo / float32 PCM，直接送入现有 ring buffer 与 SoundTouch/WASAPI 链路。扩展名不再决定 codec 分支；load、seek、transform、loop 区间预读/位置恢复、close/shutdown 都由同一 MF stream 管理。原有异步 task queue、v1 JSON 请求/回执/事件/seq 契约与 public `load failed` 错误字符串保持不变。播放器解码源码不再含 FFmpeg 子进程/`ma_decoder` 路径，v1 协议与错误字符串不变；W-03 已另行移除 Windows 包内 FFmpeg，并不改变模型缓存策略。

验证：MSVC x64 构建 `momo-audio` 成功；在 FFmpeg 不在 helper 子进程 PATH、`MOMO_FFMPEG` 未设置时，protocol smoke 的 WAV/MP3/M4A(AAC)/OGG(Vorbis) 均完成 load、seek、loop PCM 预读和 clear-loop；空文件仍返回 `load failed`。真实设备回归通过 WAV play/pause/resume/seek/end、SoundTouch transform/loop、中文长路径，以及 M4A/AAC/OGG 加载和长 AAC seek/loop。该夹具结果不是对所有 Windows 版本或 codec/profile 的普遍支持承诺。

### 4.8 打包与声明（W-03）

W-03 已接入构建与 release gate：`packaging/build.ps1` 不再下载/校验/复制 Gyan archive、FFmpeg binary 或 GPL notice；`windows.spec` 不再将过期 FFmpeg license 放入包；`BUILD-INFO.json` 明示 `bundled_ffmpeg: false` 与 Media Foundation backend。`check_release_windows.py` 递归拒绝 package tree 和 ZIP 内的 FFmpeg/FFprobe/FFplay 及常见 FFmpeg DLL，并有大小写、嵌套、ZIP 负例单测。发布前仍须在 CI/干净环境完成 thin/full 实际打包验证并记录完整 smoke 证据。

### 4.9 CI

Windows workflow 已移除 FFmpeg archive cache，并在 thin/full jobs 中固定 `MOMO_MEDIA_BACKEND=native`、清空 `MOMO_FFMPEG`。仍需实际干净 runner 构建结果与包内/ZIP gate 通过记录；格式 fixtures 如需压缩编码，FFmpeg 只作为测试机生成工具而不进入 app。

## 5. 涉及文件

| 文件 | 当前状态 | 动作/后续工作 |
|---|---|---|
| `native/momo-media-win/`（新） | 已新增 | C++17 / CMake；实现 `pcm`、`wav`、`probe`；本机常见格式矩阵已测；FLAC 时长以 STREAMINFO 快速计算、未知样本数回退及 1 小时性能回归均通过 |
| `src/momo_player/core/media.py`（新） | native/auto/ffmpeg backend 选择与安全 external fallback 已实现 |
| `src/momo_player/core/waveform.py` | 已改接 | 通过 `MEDIA.start_pcm` 解码；cache/并发/取消/超时/输入版本校验保持 |
| `src/momo_player/core/vocals.py` | 已改接媒体段 | probe、标准 WAV 输入和单声道输出用 MEDIA；Demucs 命令/任务队列保留 |
| `native/momo-audio-win/main.cpp` | 已改 | `MfPcmStream` 进程内 MF 解码；移除 FFmpeg 子进程及 miniaudio decoder 分支，v1 协议与错误字符串不变 |
| `src/momo_player/core/tools.py` | 已改 | Demucs 工具解析保留；FFmpeg 仅经严格显式 MOMO_FFMPEG bundle 外路径解析 |
| `native/momo-audio-win/CMakeLists.txt` | 已改 | 增加 helper target、Media Foundation link libraries、manifest 与可覆盖隔离构建输出目录 |
| `packaging/build.ps1` | 已改 | 构建并复制 `momo-media.exe`；不下载/打包 FFmpeg |
| `scripts/check_release_windows.py` | 已改 | 校验 helper PE/manifest、静态资源/元数据，并拒绝 package tree/ZIP 内 FFmpeg payload |
| `THIRD_PARTY_NOTICES.md` / `packaging/README-Windows.txt` | 已改 | Windows no-bundled-FFmpeg 与可选 external fallback 说明 |
| `.github/workflows/windows.yml` | 已改 | 无 FFmpeg archive cache；thin/full jobs 以 native backend、空 MOMO_FFMPEG 运行 |
| `tests/test_media.py`（新） | 已新增 | facade 单测与 PCM WAV native integration 已通过 |
| `tests/test_media_backend.py` / `tests/test_release_windows.py` | 已新增 | 覆盖显式 external backend 边界、unsupported-only fallback、大小写/嵌套/ZIP FFmpeg denylist |
| `tests/test_waveform_cache.py` / `tests/test_win_waveform.py` | 已更新 | facade subprocess 生命周期与真实 Windows waveform 集成已通过 |
| `tests/test_vocals.py` | 已更新 | 覆盖 helper cancel/timeout 映射及 job 临时清理；任务队列、提交锁用例继续通过 |
| `tests/test_win_vocals_longpath.py` | 已更新 | 验证转用标准 WAV 的 Demucs 路径仍可处理长用户路径 |
| `tests/test_win_vocals_media.py`（新） | 已新增 | 真实 helper probe/输入 WAV/输出 mono WAV；Demucs 进程由 stub 替代 |
| `tests/test_win_media_formats.py`（新） | 已新增 | FFmpeg 仅生成短 fixtures；验证当前 build 的常见格式、PCM/downmix 和异常分类 |
| `tests/test_win_vocals_offline.py`（新） | 已新增 | opt-in 真实 Demucs warm-cache smoke；移除 FFmpeg PATH，HF 下载强制离线 |
| `tests/test_win_audio_mf_protocol.py`（新） | 已新增 | opt-in 无音频设备协议 smoke；MF helper 在无 FFmpeg PATH 下验证 WAV/MP3/M4A/OGG load/seek/loop 与 load failed 契约 |
| `tests/test_win_audio_integration.py` | 已更新 | 真实设备播放 pause/resume/seek/loop、中文长路径、压缩格式和长 AAC seek/loop 回归；支持 `MOMO_AUDIO_HELPER` 指向隔离构建产物 |

## 6. 验证

```text
单元
  ☑ media backend 基础错误映射、waveform facade 接入与 vocals queue/cancel/timeout/commit 用例
  ☑ media backend 选择（native/auto/ffmpeg）、bundle 外显式绝对路径和 unsupported-only fallback 单测
  □ 真实 Demucs 用户样本/模型验收（现有仅 warm-cache synthetic smoke）
  ☑ waveform cache/并发/取消/超时/输入变化/子进程回收用例
  ☑ vocals probe/标准 WAV 输入/单声道输出 helper 集成（Demucs 本体 mock）
集成（本机 Windows x64 build；其他目标版本仍需 CI/实机验证）
  ☑ W-02：MSVC x64 编译 `momo-audio`；无 FFmpeg PATH/无 `MOMO_FFMPEG` 下 WAV、MP3、M4A/AAC、OGG/Vorbis load/seek/loop PCM 预读；空文件仍返回 `load failed`
  ☑ W-02：真实设备播放 WAV pause/resume/seek/end、SoundTouch transform/loop、中文长路径、M4A/AAC/OGG load 与长 AAC seek/loop
  ☑ PCM WAV fixture：probe、完整 PCM/WAV 解码、Unicode 路径、长路径 waveform/cache smoke 与 vocals 转换管线
  ☑ 本机 Windows build 夹具矩阵：MP3、raw AAC/ADTS、M4A/AAC、OGG/Vorbis、OGG/Opus、48 kHz PCM stereo、48 kHz PCM 5.1 均完成 probe + PCM + WAV 转换
  ☑ FLAC STREAMINFO 时长读取、未知总采样数回退通过；1 小时 FLAC probe 与 no-device player load/近尾 seek 均低于 2 秒命令预算
  ☑ 空文件/极短截断 MP3 返回 `decode_failed`；只有视频流的 MP4 返回 `no_audio_track`
  ☑ 本机 thin clean package + release tree/ZIP gate 通过（无随包 FFmpeg binary/DLL）
  ☑ 本机 Media Foundation matrix：MP3、AAC/M4A、raw AAC、OGG/Vorbis、OGG/Opus、WAV stereo/5.1 均 probe + PCM + WAV 转换通过
  ☑ FLAC STREAMINFO 快速时长路径及未知总采样数回退已在本机重建后验证；真实声卡播放、用户样本与其他 Windows build 仍待验收
  ☑ malformed matrix：空/截断 MP3 `decode_failed`，video-only MP4 `no_audio_track`，未误报 `unsupported_format`
  □ clean full package tree/ZIP gate、真实用户音源与其他 Windows build 仍待验证
  ☑ thin/full clean package tree/ZIP checker 通过（x64, Windows 11 build 26300）
  ☑ full 包 helper 在无 FFmpeg PATH/MOMO_FFMPEG 空值下 waveform/cache、WAV 设备播放/seek/loop、热缓存真实 Demucs separation smoke 通过
  ⚠ 全包 player AAC/M4A/OGG fixture 子测试因无 FFmpeg fixture encoder skip；相同 codecs 的 native MF matrix 已单独通过
  □ 真实用户样本、不同 Windows 版本/缺省 MF 扩展组件与更广 codec/损坏矩阵仍待验证
  ☑ 真实 htdemucs warm-cache smoke：精简 PATH（无 FFmpeg），MOMO_FFMPEG unset，HF 下载离线；实分离后发布 16k mono WAV/meta 并清理临时目录
  □ 真实用户歌曲/正式 full package、多 Windows 版本验证；cold-cache 获取独立验收（见 06）
  □ 全链路 error 后下一正常输入成功、取消/超时/磁盘不足回归
  □ 中文/长路径、5.1 downmix、输入变化与临时文件原子发布回归
发布
  ☑ checker 拒绝 Windows package tree/ZIP 内 FFmpeg executable/DLL，负例覆盖大小写/嵌套/ZIP
  ☑ thin package clean build/tree/ZIP checker 通过；□ full checkpoint package gate 与正式用户 smoke 待完成
  □ full 热缓存下用正式 full package 重验无 FFmpeg 分离；冷缓存获取独立验收（见 06）
```

## 7. 风险与边界

| 风险 | 应对 |
|---|---|
| MF 格式覆盖与解码器因系统组件/版本而异 | Win10 1809+ / Win11 是目标，不代表所有编码组合均保证支持；格式表只作测试目标，按 OS build、容器、codec、位深/声道记录实测。运行时以实际 decode 为准，不仅依赖扩展名或 probe；Server Core 不在范围内 |
| 5.1 / 多声道下混 | 使用 MF channel layout 明确下混到目标声道；覆盖 5.1 与单声道复制/双声道直通，禁止无依据地简单平均 |
| probe 与 decode 之间输入被替换 | 在调用侧保留文件版本/身份校验；解码过程中再次校验，变化返回 `audio_changed`，不发布缓存 |
| PCM stdout 与诊断 stderr 管道死锁 | Python 并行消费 stdout/stderr 或等效非阻塞排空；stderr 有界缓冲，stdout 流式消费；测试 stderr 高输出与慢消费者 |
| 长路径/Unicode/权限 | helper 用宽字符 API 与长路径策略；覆盖中文、空格、UNC/长路径、只读/拒绝访问及临时目录不可写 |
| 取消/僵尸进程 | Python 侧 Job Object 管理整个进程树；取消/超时先终止，再 wait/reap，确保任务名额与管道不提前释放 |
| 半截 WAV 覆盖有效缓存 | 输出写同目录唯一临时文件，flush/close 成功后原子替换；失败/取消清理临时件且保留旧目标 |
| 临时盘空间与长音频 | WAV 预检按 `rate × channels × 2 × duration` 保守估算，加入余量；未知时长或空间不足 fail-closed 为 `disk_full`；运行中写盘失败也不得发布半成品 |
| MF 设备/组件或媒体拓扑异常 | 区分 `media_missing`（运行时组件/helper 缺失）、`unsupported_format`（证据明确）与 `decode_failed`（损坏/不确定）；不能把所有 MF 错误都归成格式不支持 |
| Demucs 隐式依赖 FFmpeg | 先将输入转为标准 WAV，Demucs 只收 WAV；no-FFmpeg full 包真实分离验证，不能只测 helper 转码 |
| 播放时间基准 | 解码改动不碰 `consumed_source_frames / sample_rate` 基准；回归 seek、循环、暂停恢复和时钟漂移 |

### 7.1 格式与异常样本证据

目标格式不是无条件支持承诺。验收记录需含 Windows 版本/build、架构、容器、实际 codec/profile、helper 版本、probe 与真实转换结果；`probe` 仅用于诊断/预检，成功不替代 PCM/WAV 全量解码。

```text
自动化正向：WAV 44.1k stereo、WAV 48k mono、MP3、AAC/M4A、FLAC（本机已验证，其他目标 OS/profile 单独确认）、OGG/Vorbis
条件/手动：AAC/M4A 多音轨、MP4/MOV 音轨、96k、5.1、超长音频
负向：空文件、截断 MP3、损坏 M4A、无音轨、未知 codec、只读输入、输出不可写、磁盘不足
路径/生命周期：中文与空格路径、长路径/UNC、输入处理中被替换、取消、超时、重复重试与临时文件清理
```

OGG/Vorbis 需按具体 MF/系统能力验证；miniaudio 可用于明确支持的 Vorbis 输入，但不暗示支持 OGG/Opus。
不确定或损坏的输入归 `decode_failed`，不得仅凭扩展名归为 `unsupported_format` 并自动回退。

## 8. 实施顺序（建议）

```text
1. media.py + momo-media-win（pcm/wav/probe）+ 单元测试（先不接调用方）
2. waveform.py 接入 → 波形功能回归
3. vocals.py 接入 → 人声分离回归
4. ☑ `momo-audio-win` 进程内 MF 解码 → 播放/seek/循环与真实设备回归
5. backend policy、打包去掉 FFmpeg + check_release 改断言 + notices/README（W-03/W-05）
6. CI 与发布门禁（方案 03）
```
