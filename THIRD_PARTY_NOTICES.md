# Third-Party Notices

momo uta 本身使用 MIT License。  
打包版包含以下第三方程序或库。

## FFmpeg（Windows thin/full）

Windows 包里的 `bin/ffmpeg.exe` 由本项目从上游源码自行构建，不使用第三方发行构建：

```text
版本：FFmpeg 9.1
源码包：https://ffmpeg.org/releases/ffmpeg-9.1.tar.xz
源码包 SHA-256：1a4d394ae63d190a526cd052eb4415c156b5c5e2df37efab41a7de0b8fde2433
构建脚本：packaging/ffmpeg/build-minimal.sh
许可证：GNU General Public License v3
用途：m4a/aac 等格式解码、波形生成与格式转换
```

构建使用 `--disable-everything`，只启用桃歌实际调用的解复用器、解码器与复用器，
**不链接任何第三方库**（不含 x264/x265/xvid/gnutls/zimg 等）。

完整对应源码 = 上述未经修改的上游源码包 + `packaging/ffmpeg/build-minimal.sh`，
二者足以重建出相同的二进制。包内 `licenses/ffmpeg-buildconf.txt` 记录了同一份来源声明
与 configure 结果，`BUILD-INFO.json` 的 `ffmpeg_source_sha256` 与之一致。

（已停用 Gyan essentials 发行构建：它静态链接数十个外部库，会把那些库一并纳入
GPLv3 §6 的对应源码义务。）

macOS full 包同样随带 FFmpeg；mac 侧若继续使用第三方发行构建，需按其自身的源码义务处理。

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
