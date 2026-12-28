# 方案 03：发布门禁与发布遗留（W-07 / W-08 / W-11）

> 对应 TODO：W-07、W-08、W-11
> 前置：方案 01（去随包 FFmpeg）+ 方案 06（不随包权重）

## 1. 当前卡点回顾

```text
· Windows 1.7.0 起媒体后端固定为 Media Foundation native helper（momo-audio.exe / momo-media.exe），不再支持外部 FFmpeg、MOMO_FFMPEG 或 MOMO_MEDIA_BACKEND=auto|ffmpeg；checker 拒绝 package tree/ZIP 中 FFmpeg/FFprobe/FFplay、常见动态库及 torchaudio/torio FFmpeg 原生扩展
· full 包不随包 HTDemucs checkpoint；代码包通过 no-weight gate，模型运行时缓存（首次联网下载）与 THIRD_PARTY_NOTICES.md 中的许可说明独立验收
· 不把“从包中移除某二进制”表述成对所有法律义务的法律结论；发布说明只记录实际包含物与经审查的许可证事实
```



### 2.1 包内容断言（`scripts/check_release_windows.py`）

`check_release_windows.py` 已实现：

```text
拒绝出现（目录和 zip 均递归、大小写无关）：ffmpeg/ffprobe/ffplay 命名文件、
  avcodec/avformat/avutil/avdevice/avfilter/swresample/swscale/postproc 常见 DLL、
  _torchaudio_ffmpeg.pyd / libtorchaudio_ffmpeg.dll 等 torchaudio/torio FFmpeg 原生扩展
必须存在：momo-uta-<variant>.exe、native/momo-audio.exe、native/momo-media.exe、
  _internal/momo_uta_app/demo_driver.js、LICENSE、THIRD_PARTY_NOTICES.md、README-Windows.txt、
  BUILD-INFO.json、静态 web 资源
保留：PE 架构、longPathAware manifest、版本与媒体 backend metadata 一致性
构建元数据：BUILD-INFO/VERSIONS 写入 40 位 commit 与 tree 状态；checker 要求干净工作树且 commit 与当前 HEAD 一致
          （因此 `-AllowDirty` 本机试包不能通过发布校验）
构建清理：build.ps1 成功后在 dist\win64 清理旧版本 ZIP/checksum、SHA256SUMS.txt 与旧变体目录（保留本次产物、
          VERSIONS.txt 与当前变体目录）；clean-dist.ps1 清理全部生成包输出（支持 -WhatIf / -ArchivesOnly）
权重：full 包不随包 checkpoint，checker 递归拒绝 `.th`、`.safetensors` 和 `models/` payload；热缓存 smoke、冷缓存下载和正式 frozen 包仍需分别验收
```

`tests/test_release_windows.py` 覆盖根目录、嵌套路径、大小写变化、常见 DLL 和 ZIP members 的负例。

### 2.2 运行门禁（CI）

```text
· 基础门禁：check_arch / check_js / pyflakes / unittest / node tests
· 当前 Windows 常规 workflow 已 full-only：安装 CPU Torch/Demucs、先建 native helpers，再测试、构建 full、运行 tree/ZIP gate；`full-validation` 单独负责 frozen hot-cache + Demucs 离线 smoke。常规 job timeout 已增至 90 分钟；实际 hosted runner 结果仍需 CI 验证。
· no-FFmpeg runtime acceptance 必须覆盖波形（一个音频 → 产生缓存）、播放 helper load/seek/loop 与真实设备播放、标准 WAV 输入的真实 Demucs 分离（权重 cache hit 时）；fixture-generation FFmpeg 只作测试依赖，不进入应用包
· 媒体矩阵：WAV / MP3 / FLAC / M4A / AAC / OGG-Vorbis；分别记录 probe、完整 pcm 解码与 wav 转码
· 冷缓存模型获取与热缓存离线分离是两项独立验收，不可互相替代
```

> 历史本机候选证据（Windows 11 build 26300、x64、1.6.22 工作树构建；不是 1.7.0 验收）：thin release checker 与 MF codec/malformed tests 2/2 通过；full release checker 通过，full native waveform/cache 3/3、real-device WAV/player 2/2（codec fixture 子测试 1 skip）、真实热缓存 Demucs separation 1/1 通过。ZIP SHA-256：thin `f143c30a736723932548652857b428e53f118fa88cf9b4dd2e30d4a7bcecbf91`；full `b5a2d9db7866f2d4955e5d0b855b417f4e776e21c3caa6b3462364589b9789fa`。这些是历史本机候选证据，非跨系统支持结论或公开发布批准；W-04 权重再分发许可仍待闭环。

## 3. 发布遗留（W-08）

### 3.1 执行前状态核对（不得沿用历史快照）

本节不记录远端当前状态；此前文档所述远端 main、tag、草稿 Release 与资产均为 2026-12-14 时点记录，执行发布前必须通过 GitHub/远端重新核验。不得因本地存在提交或 tag 推断其已推送/发布。

```text
□ git ls-remote 核对 main 与目标 tag
□ GitHub Releases 核对草稿/正式 Release 和每个资产的 commit、版本及 SHA-256
□ 本地工作树干净，发布提交可复现；未跟踪数据、歌词、实验不纳入提交
□ pyproject / version.py / CHANGELOG / BUILD-INFO / exe 资源版本一致
□ Windows 实际包 tree/ZIP 不含 FFmpeg binary/DLL（含 torchaudio/torio FFmpeg 原生扩展）；无 external fallback / MOMO_FFMPEG 配置入口
□ full 包不含 HTDemucs 权重；运行时候选缓存与 THIRD_PARTY_NOTICES.md 的许可说明一致
```

### 3.2 版本与 Release 策略

```text
1. 旧草稿 Release 与旧 zip 只有确认内容过时后才删除/替换；保留审计记录
2. 历史 tag 原则上保留，不移动已公开 tag；确需更正时使用新 tag 并说明
3. Windows 版本号跟 mac 对齐发布（当前工作树为 1.7.0；1.6.21/1.6.22 为历史独立发布）
```

### 3.3 发布流水线（门禁全绿且合规批准后）


```text
1. 版本号写入 pyproject.toml + version.py + CHANGELOG 段；确认 Windows 版本策略
2. 提交干净 main → CI full-only 构建、测试和包内容门禁通过（checker 校验干净树与 commit）
3. Windows 只发布 full x64（1.7.0 起不再发布 thin）；确认权重不在包内、THIRD_PARTY_NOTICES.md 与实际包含物一致
4. 手动触发 full validation（workflow_dispatch, full_validation=true），以 `momo-uta-win-x64-full-validation` 为发布候选并记录 run id 与 ZIP SHA-256（该产物经过 `--momo-demucs --help` 门禁与离线 hot-cache smoke）
5. 运行 `scripts/guard_release_windows.py`；只创建新 tag `v<ver>-win`，不覆盖既有 tag/Release
6. 建正式 Release，资产与构建清单绑定：
     momo_uta-<ver>-win-x64-full.zip（来自上一步记录的 full-validation 产物）
     momo_uta-<ver>-checksums.txt / VERSIONS.txt
7. 发布后核对资产可下载、哈希一致、Release/latest 指向正确；记录发布验收与未覆盖平台
```

## 4. W-28 发布前守卫（人工发布）

Windows 当前没有 release workflow，创建目标 tag / Release 前必须在工作树运行：

```powershell
.\.venv\Scripts\python.exe scripts\guard_release_windows.py --tag v<版本>-win
```

守卫要求有效的 `GITHUB_TOKEN` / `GH_TOKEN` 或已登录的 `gh auth`（API 404 不证明 draft 不存在）。它会先用 `git ls-remote` 检查 `origin` 上是否已有目标 tag，再校验 GitHub 仓库 identity/visibility，并分页扫描 releases 列表；API 错误、404、非预期 payload、外站 pagination Link 或仓库不可见均拒绝继续。已存在目标 tag 或同 tag draft/published Release 均拒绝；无 tag 或 `untagged-*` 历史 draft 仅告警，不删除、不阻塞。守卫不创建、不删除 tag/Release；它必须在人工创建 tag 前运行。

默认 tag 为 `v<pyproject.toml version>-win`；仓库默认从 `GITHUB_REPOSITORY` 或 `origin` GitHub remote 推断。目标 tag 仅接受精确的 `v<semver>-win` 形式，避免将 shell 参数、其他平台 tag 或任意 ref 传给 Git。

### 4.1 本机无 cmake 的重打包路径（W-11）

`build.ps1 -SkipNative` 已实现：跳过 CMake 编译，校验并复用 `dist\native\momo-audio.exe` 与 `momo-media.exe`（缺一个即拒绝），其余步骤（PyInstaller、校验、zip、checksums）照常。配合 `-AllowDirty` 可用于本机试包；正式发布仍必须在干净提交上由 CI 全量构建（checker 会拒绝脏树构建产物）。

## 5. 验收

```text
☑ check_release_windows.py 拒绝含 `.th`/`.safetensors`/`models/` 模型 payload，以及 ffmpeg/ffprobe/ffplay、常见 FFmpeg DLL 的目录与 ZIP；负例测试覆盖大小写、嵌套路径和压缩包成员
□ W-04 冷缓存下载/失败重试、热缓存 frozen smoke 与正式 full 包均完成验证；当前代码已移除 checkpoint
□ 无 FFmpeg app PATH 的 package subprocess 环境下波形与播放 smoke 成功；热缓存真实分离成功
□ 媒体矩阵正负例均记录 Windows build、架构、codec 和包/夹具哈希；损坏样本应映射 decode_failed，不误报 unsupported_format
□ 发布流水线在干净提交上至少完整走通一次 full；发布包含物与 THIRD_PARTY_NOTICES.md 一致、权重不随包
□ 冷缓存首次模型下载单独记录成功/失败 UX，不把热缓存 smoke 当作首次下载验收
□ -SkipNative 可用：校验并复用两个 helper（存在、PE 架构正确）；正式发布仍由 CI 全量构建
□ 发布资产与 SHA-256 清单、tag、提交 SHA 一致；未通过门槛的旧草稿/资产不被复用
```
