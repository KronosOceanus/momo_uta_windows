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

## full 变体：Open-Unmix UMX-HQ、Torch、torchaudio 与 NumPy

```text
Open-Unmix：1.3.0，MIT License
源码与项目：https://github.com/sigsep/open-unmix-pytorch
PyPI：https://pypi.org/project/openunmix/1.3.0/
预训练模型：UMX-HQ vocals（vocals-b62c91ce.pth）
权重来源：https://zenodo.org/records/3370489
权重记录所列许可证：MIT License
固定下载 URL：https://zenodo.org/records/3370489/files/vocals-b62c91ce.pth
SHA-256：b62c91cedbc7a066f1778ead5b5cecb377aa3a46a31af1cce7c5c8769339d083
用途：full 包离线人声分离

PyTorch：2.7.1+cpu，BSD-style License；来源：https://pytorch.org/
torchaudio：2.7.1+cpu，BSD-style License；来源：https://github.com/pytorch/audio
NumPy：1.26.4，BSD License；来源：https://numpy.org/
```

full 包将 Python distributions 随附的 LICENSE/COPYING/NOTICE 文件保存在 `_internal/licenses/third-party/`。UMX-HQ 权重按 Zenodo 记录明确列示的 MIT 条款随包提供；该来源核查限于官方记录和固定文件哈希，不构成对训练数据或所有依赖的完整法律意见。

## 说明

这些组件以独立可执行文件或独立动态库形式随包分发。  
发布或再分发时应保留上述许可证和版权声明，并满足 FFmpeg 对应构建源码义务。
