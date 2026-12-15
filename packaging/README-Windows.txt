# 桃歌 Windows 便携版

运行包根目录的 `momo-uta-thin.exe` 或 `momo-uta-full.exe`（以实际包变体为准）。需要 Windows 10/11 x64 与 Microsoft Edge WebView2 Runtime。

full 包包含 CPU Torch 和 Demucs 代码，但不包含 HTDemucs 权重；首次启动后会在后台把模型准备到 `%LOCALAPPDATA%\\momo uta\\data\\cache\\huggingface`（开发版为 `momo uta dev`，也可由 `MOMO_STATE_HOME` 等状态根覆盖）。首次人声分离会等待同一份模型准备任务；冷缓存需要网络，热缓存可离线使用。thin 包不包含这部分依赖。

关闭窗口只会隐藏到通知区域；可从托盘菜单显示窗口或退出。首次运行会在 `%LOCALAPPDATA%\\momo uta\\data` 创建用户数据目录。

波形、probe 与 vocals 媒体预处理默认使用包内原生 helper（Media Foundation），不随包分发 FFmpeg；播放器也由独立的 Media Foundation helper 解码。需要为 media facade 显式启用外部 fallback/对照时，用户可设置 `MOMO_MEDIA_BACKEND=auto` 或 `ffmpeg`，并将 `MOMO_FFMPEG` 指向 bundle 外的绝对 `.exe` 路径；应用不会从 PATH 或包内自动寻找 FFmpeg。外部工具由用户单独提供并自行遵守其许可条件。

full 包中的 HTDemucs 权重授权条件尚待审查，在审查完成前仅供内部验证、不得公开再分发。本构建没有代码签名，Windows SmartScreen 可能提示确认发布者。
