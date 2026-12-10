# Third-Party Notices

momo uta 本身使用 MIT License。  
打包版包含以下第三方程序或库。

## FFmpeg（Windows thin/full 与 macOS full）

Windows 发行构建目前固定使用 Gyan.dev FFmpeg 9.1 essentials：

```text
版本：9.1-essentials_build-www.gyan.dev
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

## full 变体：Torch、torchaudio 与 NumPy

```text
PyTorch：2.7.1+cpu，BSD-style License
来源：https://pytorch.org/
torchaudio：2.7.1+cpu，BSD-style License
来源：https://github.com/pytorch/audio
NumPy：1.26.4，BSD License
来源：https://numpy.org/
用途：CPU 张量运算、人声模型推理及音频预处理
```

full 包将这些 distributions 随附的 LICENSE/COPYING/NOTICE 文件保存在 `_internal/licenses/third-party/`。

## Demucs（Windows full）

```text
代码：Demucs 4.1.0，MIT License
源码：https://github.com/adefossez/demucs/tree/v4.1.0
预训练模型：HTDemucs (955717e8-8726e21a.th)
来源：https://dl.fbaipublicfiles.com/demucs/hybrid_transformer/955717e8-8726e21a.th
SHA-256：8726e21a993978c7ba086d3872e7608d7d5bfca646ca4aca459ffda844faa8b4
用途：full 包离线人声分离
```

代码仓库的 MIT License 不自动覆盖预训练权重。该 checkpoint 的再分发授权尚未完成独立审查，因此 full 构建仅用于内部验证；未确认权重许可、训练数据限制和适用条款前，不得公开发布或转发含权重的 full 包。

## 说明

这些组件以独立可执行文件或独立动态库形式随包分发。  
发布或再分发时应保留上述许可证和版权声明，并满足 FFmpeg 对应构建源码义务。
