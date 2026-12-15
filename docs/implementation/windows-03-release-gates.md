# 方案 03：发布门禁与发布遗留（W-07 / W-08 / W-11）

> 对应 TODO：W-07、W-08、W-11
> 前置：方案 01（去随包 FFmpeg）+ 方案 06（不随包权重）

## 1. 当前卡点回顾

```text
· Windows 包原先携带的 Gyan ffmpeg.exe 已从 builder 移除，checker 拒绝 package tree/ZIP 中 FFmpeg/FFprobe/FFplay 与常见动态库；用户显式提供的外部工具不属于本包内容
· full 当前已移除 HTDemucs checkpoint；代码包仍需通过 no-weight gate，模型运行时缓存和许可说明独立验收
· 不把“从包中移除某二进制”表述成对所有法律义务的法律结论；发布说明只记录实际包含物与经审查的许可证事实
```



### 2.1 包内容断言（`scripts/check_release_windows.py`）

`check_release_windows.py` 已实现：

```text
拒绝出现（目录和 zip 均递归、大小写无关）：ffmpeg/ffprobe/ffplay 命名文件、
  avcodec/avformat/avutil/avdevice/avfilter/swresample/swscale/postproc 常见 DLL
必须存在：momo-uta-<variant>.exe、native/momo-audio.exe、native/momo-media.exe、
  LICENSE、THIRD_PARTY_NOTICES.md、README-Windows.txt、BUILD-INFO.json、静态 web 资源
保留：PE 架构、longPathAware manifest、版本与媒体 backend metadata 一致性
权重：W-04 vertical slice 已移除 full 包内 checkpoint，checker 递归拒绝 `.th`、`.safetensors` 和 `models/` payload；热缓存 smoke、冷缓存下载和正式 frozen 包仍需分别验收
```

`tests/test_release_windows.py` 覆盖根目录、嵌套路径、大小写变化、常见 DLL 和 ZIP members 的负例。

### 2.2 运行门禁（CI）

```text
· 基础门禁：check_arch / check_js / pyflakes / unittest / node tests
· 当前 Windows workflow thin/full jobs 固定 `MOMO_MEDIA_BACKEND=native`、`MOMO_FFMPEG=''`；本机 thin/full clean build/tree/ZIP release checker 已通过；full package helper 的 waveform/cache（3 tests）、WAV 实际设备播放/seek/loop（2 tests）和热缓存真实 Demucs separation（1 test）在无 FFmpeg app PATH 下通过。播放 AAC/M4A/OGG 用例因本次隔离 PATH 无 FFmpeg fixture encoder 而 skip，之前的 x64 native matrix 已另行通过；其他 OS build/机器仍需 CI/实机证据。
· no-FFmpeg runtime acceptance 必须覆盖波形（一个音频 → 产生缓存）、播放 helper load/seek/loop 与真实设备播放、标准 WAV 输入的真实 Demucs 分离（权重 cache hit 时）；fixture-generation FFmpeg 只作测试依赖，不进入应用包
· 媒体矩阵：WAV / MP3 / FLAC / M4A / AAC / OGG-Vorbis；分别记录 probe、完整 pcm 解码与 wav 转码
· 冷缓存模型获取与热缓存离线分离是两项独立验收，不可互相替代
```

> 本机候选证据（Windows 11 build 26300、x64、工作树构建）：thin release checker 与 MF codec/malformed tests 2/2 通过；full release checker 通过，full native waveform/cache 3/3、real-device WAV/player 2/2（codec fixture 子测试 1 skip）、真实热缓存 Demucs separation 1/1 通过。ZIP SHA-256：thin `f143c30a736723932548652857b428e53f118fa88cf9b4dd2e30d4a7bcecbf91`；full `b5a2d9db7866f2d4955e5d0b855b417f4e776e21c3caa6b3462364589b9789fa`。这些是本机候选包证据，非跨系统支持结论或公开发布批准；W-04 权重再分发许可仍待闭环。

## 3. 发布遗留（W-08）

### 3.1 执行前状态核对（不得沿用历史快照）

本节不记录远端当前状态；此前文档所述远端 main、tag、草稿 Release 与资产均为 2026-12-14 时点记录，执行发布前必须通过 GitHub/远端重新核验。不得因本地存在提交或 tag 推断其已推送/发布。

```text
□ git ls-remote 核对 main 与目标 tag
□ GitHub Releases 核对草稿/正式 Release 和每个资产的 commit、版本及 SHA-256
□ 本地工作树干净，发布提交可复现；未跟踪数据、歌词、实验不纳入提交
□ pyproject / version.py / CHANGELOG / BUILD-INFO / exe 资源版本一致
□ Windows 实际包 tree/ZIP 不含 FFmpeg binary/DLL；用户 external fallback 与应用分发边界清楚
□ full 包不含 HTDemucs 权重；权重许可状态与用户告知经确认
```

### 3.2 版本与 Release 策略

```text
1. 旧草稿 Release 与旧 zip 只有确认内容过时后才删除/替换；保留审计记录
2. 历史 tag 原则上保留，不移动已公开 tag；确需更正时使用新 tag 并说明
3. Windows 版本号是否跟 mac 对齐，发布前明确决策；不预设一定到 1.6.20
```

### 3.3 发布流水线（门禁全绿且合规批准后）


```text
1. 版本号写入 pyproject.toml + version.py + CHANGELOG 段；确认 Windows 版本策略
2. 提交干净 main → CI thin 构建、测试和包内容门禁通过
3. full 仅在 no-weight 构建、冷/热缓存 UX 与权重许可审查均完成后进入发布候选；否则只发布已获准的 thin，或暂停发布
4. 手动触发 full validation（workflow_dispatch, full_validation=true），结果与提交 SHA 绑定
5. 创建新 tag v<ver>-win 并推送；不覆盖既有发布 tag
6. 建正式 Release，资产与构建清单绑定：
     momo_uta-<ver>-win-x64-thin.zip
     momo_uta-<ver>-win-x64-full.zip（仅在 full 放行时）
     momo_uta-<ver>-checksums.txt / VERSIONS.txt
7. 发布后核对资产可下载、哈希一致、Release/latest 指向正确；记录发布验收与未覆盖平台
```

## 4. 本机无 cmake 的重打包路径（W-11）

之前为「本机没有 CMake / MSVC 时复用已构建 helper」加过 `build.ps1 -SkipNative`，
随 FFmpeg 回滚一起消失了。原生媒体落地后，helper 数量变成两个
（`momo-audio.exe`、`momo-media.exe`），更需要这条路径。

建议：

```text
build.ps1 增加 -SkipNative：
  跳过 CMake 编译，仅校验并复用 dist\native\momo-audio.exe 与 momo-media.exe
  其他步骤（PyInstaller、校验、zip、checksums）照常
README / 方案里注明：仅用于「UI 小改」重打包，正式发布必须在 CI 全量构建
```

## 5. 验收

```text
☑ check_release_windows.py 拒绝含 `.th`/`.safetensors`/`models/` 模型 payload，以及 ffmpeg/ffprobe/ffplay、常见 FFmpeg DLL 的目录与 ZIP；负例测试覆盖大小写、嵌套路径和压缩包成员
□ W-04 冷缓存下载/失败重试、热缓存 frozen smoke 与正式 full 包均完成验证；当前代码已移除 checkpoint
□ 无 FFmpeg/无 MOMO_FFMPEG 的 package subprocess 环境下波形与播放 smoke 成功；热缓存真实分离成功
□ 媒体矩阵的正负例均记录 Windows build、架构、codec 和包/夹具哈希；损坏样本不得误触发 fallback
□ 发布流水线在干净提交上至少完整走通一次 thin；full 仅在 no-weight 构建与权重使用/许可审查完成后放行
□ 冷缓存首次模型下载单独记录成功/失败 UX，不把热缓存 smoke 当作首次下载验收
□ -SkipNative 可用：验证两个 helper 存在、PE 架构正确、版本/哈希与记录一致；正式发布仍由 CI 全量构建
□ 发布资产与 SHA-256 清单、tag、提交 SHA 一致；未通过门槛的旧草稿/资产不被复用
```
