# 桃歌 Windows 便携版

运行包根目录的 `momo-uta-thin.exe` 或 `momo-uta-full.exe`（以实际包变体为准）。需要 Windows 10/11 x64 与 Microsoft Edge WebView2 Runtime。

full 包包含 CPU Torch、Open-Unmix UMX-HQ 和预置本地权重，支持离线人声分离；thin 包不包含这部分模型依赖。

关闭窗口只会隐藏到通知区域；可从托盘菜单显示窗口或退出。首次运行会在 `%LOCALAPPDATA%\\momo uta\\data` 创建用户数据目录。

此包包含自建的最小 FFmpeg（GPLv3）：对应源码 = 上游 FFmpeg 9.1 源码包 + 构建脚本 packaging/ffmpeg/build-minimal.sh，详见 `THIRD_PARTY_NOTICES.md` 与 `licenses/ffmpeg-buildconf.txt`。UMX-HQ 权重的来源与许可证记录同样见 `THIRD_PARTY_NOTICES.md`。本构建没有代码签名，Windows SmartScreen 可能提示确认发布者。
