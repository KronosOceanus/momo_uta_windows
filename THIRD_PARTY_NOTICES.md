# Third-Party Notices

momo uta 本身使用 MIT License。  
Windows 发行包使用 Media Foundation 原生媒体 helper，不包含 FFmpeg executable、FFmpeg 动态库或 FFmpeg license file。`MOMO_FFMPEG` 只用于用户自行配置的 bundle 外部 fallback，不随本项目分发。

## FFmpeg（macOS full）

macOS full 包仍包含 FFmpeg；对应构建版本、哈希、许可证和源码获取材料须以 macOS 构建实际内容另行核验并记录。

FFmpeg 项目：https://ffmpeg.org/ 。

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
预训练模型：HTDemucs（运行时按需下载，不随 Windows 包分发）
模型仓库：https://huggingface.co/adefossez/HTDemucs
用途：full 包运行时人声分离
```

Windows full 包只随附 Demucs/Torch 代码及其许可证文件；模型文件由用户在运行时下载到自己的状态缓存。代码仓库的 MIT License 不自动覆盖预训练权重；在确认权重、训练数据和适用条款前，项目不把模型文件打进公开 Windows 包，也不把冷缓存下载写成已完成的发布验收。

## 说明

这些组件以独立可执行文件或独立动态库形式随包分发。  
macOS full 包中的 FFmpeg 仍须按其实际构建保留对应许可证、版权声明及源码/配置获取材料。
