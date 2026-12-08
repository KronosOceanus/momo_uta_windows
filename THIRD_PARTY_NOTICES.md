# Third-Party Notices

momo uta 本身使用 MIT License。  
打包版包含以下第三方程序或库。

## FFmpeg（Windows thin/full 与 macOS full）

Windows 发行构建目前固定使用 Gyan.dev FFmpeg 9.1 essentials：

```text
版本：n9.1
来源：https://www.gyan.dev/ffmpeg/builds/packages/ffmpeg-9.1-essentials_build.zip
许可证：GNU General Public License v3
用途：m4a/aac 音频解码
SHA-256（压缩包）：`b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd`
```

Windows 包随带：

```text
bin/ffmpeg.exe
licenses/ffmpeg-GPLv3.txt
```

macOS full 包也随带 FFmpeg；当前需在发布前补齐对应构建版本与哈希。

FFmpeg 源代码：https://ffmpeg.org/ 。Windows 构建来源及精确 SHA-256 由构建脚本校验；发布时须同时提供该构建的源码获取方式和配置选项。

## 说明

这些组件以独立可执行文件或独立动态库形式随包分发。  
发布或再分发时应保留上述许可证和版权声明。
