# 最小 FFmpeg 构建

Windows 包里的 `bin/ffmpeg.exe` 由本目录的脚本从 FFmpeg 上游源码自行构建，
不再使用第三方发行构建。

## 为什么不用现成的发行构建

之前的做法是直接使用 Gyan 的 `ffmpeg-9.1-essentials_build.zip`。那个构建是
`--enable-gpl --enable-static` 并且链接了 x264、x265、xvid、gnutls、zimg 等
几十个外部库。

GPLv3 §6 要求分发二进制时提供**完整的对应源码**。对静态构建来说，"对应源码"
不只是 FFmpeg 本体，还包括每一个被静态链接的库，以及把它们编译进来的构建脚本。
只附一份 `ffmpeg-9.1.tar.xz` 并不满足这一条——这正是发布被卡住的原因。

## 现在的做法

`build-minimal.sh` 用 `--disable-everything` 起手，只打开桃歌真正调用的那几项：

```text
协议    file, pipe
解复用  aac flac mov(m4a) mp3 ogg wav
解码    aac alac flac mp3 mp3float opus vorbis pcm_*
滤镜    aresample aformat anull
编码    pcm_f32le pcm_s16le
复用    f32le s16le wav null
比特流  aac_adtstoasc
```

**不链接任何第三方库。** 因此完整的对应源码就是两件东西：

```text
https://ffmpeg.org/releases/ffmpeg-9.1.tar.xz
  sha256 1a4d394ae63d190a526cd052eb4415c156b5c5e2df37efab41a7de0b8fde2433

packaging/ffmpeg/build-minimal.sh
  （configure 参数与构建步骤，随仓库公开）
```

这两个文件足以让任何人重建出完全相同的 `ffmpeg.exe`，义务闭环。

## 怎么构建

需要 MSYS2（MINGW64）环境：

```bash
pacman -S --needed mingw-w64-x86_64-gcc mingw-w64-x86_64-nasm make tar xz diffutils curl
./packaging/ffmpeg/build-minimal.sh
```

产物：

```text
build/ffmpeg-minimal/ffmpeg.exe
build/ffmpeg-minimal/ffmpeg-buildconf.txt
```

CI 里由 `.github/workflows/windows.yml` 自动构建并缓存，`packaging/build.ps1`
直接读取 `build/ffmpeg-minimal/ffmpeg.exe`（或用 `MOMO_FFMPEG` 指定路径）。

## 校验

```powershell
python scripts/check_ffmpeg_minimal.py --exe build/ffmpeg-minimal/ffmpeg.exe
```

检查项：版本、必备的解复用器/解码器/复用器是否都在、wav→f32le 管道是否通，
以及配置里**不得出现**任何外部库开关。

## 升级 FFmpeg

改三处，并同步 `THIRD_PARTY_NOTICES.md` 里的版本与 sha256：

```text
build-minimal.sh   的 FFMPEG_VERSION / FFMPEG_SHA256
build.ps1          的 $FfmpegVersion / $FfmpegSourceUrl / $FfmpegSourceSha256
check_release_windows.py 的 FFMPEG_VERSION / FFMPEG_SOURCE_SHA256
```

## 体积

最小构建约 2–4 MB，比原来 120 MB 的发行构建小一个数量级，两个安装包都会明显变小。
