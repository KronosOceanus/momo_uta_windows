# Windows 环境、路径与构建

> 本文只记录 Windows 版独有的环境、路径与构建事实。
> macOS 共有的架构、nhlrc、HTTP API 等说明在 macOS 仓库的 `docs/`，本仓库不再保留。

## 1. 资源根与状态根

```text
资源根 SOURCE_ROOT：开发 checkout；frozen = PyInstaller _MEIPASS（只读）
资源 SOURCE_DATA ：SOURCE_ROOT\data；config/defaults.json、data/tables、data/corpus、eval、static 固定从资源根读取
状态根 STATE_ROOT：开发 %LOCALAPPDATA%\momo uta dev；frozen %LOCALAPPDATA%\momo uta
状态数据 STATE_DATA：STATE_ROOT\data；歌词、配置、歌单、导入、缓存、人声、日志与临时文件写在这里
覆盖优先级：MOMO_STATE_HOME → MOMO_HOME → NIHONCO_HOME → 模式默认值
ROOT / DATA 是 STATE_ROOT / STATE_DATA 的兼容别名
```

开发时资源根与状态根始终分离：导入模块不会创建开发状态目录，应用入口显式调用 `paths.bootstrap()` 后才创建。旧 checkout 里的运行数据不迁移、不回读、不清理。测试涉及默认运行路径时，设置临时 `MOMO_STATE_HOME` 或 patch 路径。

只读资源（SOURCE_ROOT）：

```text
config/defaults.json
data/tables
data/corpus
data/curated/glossary_lyrics.json
data/curated/counters.json
data/curated/lyrics_exclude.json
eval/gold
static
```

可写用户数据（STATE_DATA）：

```text
data/curated      应用运行时使用的 curated 副本（缺失时由 bootstrap 从资源根补齐，绝不写回 SOURCE_ROOT）
data/lyrics       nhlrc 权威歌词
data/cache        可重建缓存（含 huggingface / torch 模型缓存）
data/vocals       人声分离结果
data/config.json  用户配置
```

## 2. 开发环境与常用命令

```powershell
# 环境（Python 3.12）
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[windows,dev]"
pip install torch==2.7.1+cpu torchaudio==2.7.1+cpu --index-url https://download.pytorch.org/whl/cpu
pip install demucs==4.1.0

# 启动源码版（run-source.bat 同样可用）
.\run-source.ps1

# 检查
python scripts/check_arch.py
python scripts/check_js.py
python -m pyflakes src scripts tests
python -m unittest discover -s tests
node --experimental-vm-modules --test tests/*.test.cjs

# 原生 helper（CMake + MSVC x64；同时产出 dist\native\momo-audio.exe 与 momo-media.exe）
# -DCMAKE_POLICY_VERSION_MINIMUM=3.5 供 CMake 4 兼容 SoundTouch 的旧 cmake_minimum_required
# 必须加引号：PowerShell 会把未加引号的 =3.5 拆成 3 和 .5 两个参数
cmake -S native/momo-audio-win -B build/momo-audio-win-ci -A x64 "-DCMAKE_POLICY_VERSION_MINIMUM=3.5"
cmake --build build/momo-audio-win-ci --config Release --parallel

# 打包（ZIP，thin 或 full）
.\packaging\build.ps1 -Variant thin
.\packaging\build.ps1 -Variant full
# -Clean 清理构建中间物；-SkipNative 复用已有 dist\native 下两个 helper（缺一个即拒绝）

# 清理旧产物（只清 dist\win64 生成物，保护 native/build/cache/state）
.\packaging\clean-dist.ps1 -Variant thin|full|all [-WhatIf]

# 包校验
$env:MOMO_VARIANT = 'thin'; python scripts\check_release_windows.py
```

运行依赖：Python 3.12、pywebview 6.2.1、pythonnet、Microsoft Edge WebView2 Runtime。前端是原生 ES modules，没有构建步骤。

用户机器运行前提：Windows 10/11 x64、Microsoft Edge WebView2 Runtime、.NET Framework 4.7.2 或更高版本（推荐 4.8；Win10 1803+ / Win11 自带）。pywebview 在 Windows 上经 pythonnet 走 .NET Framework；下载的 ZIP 解压后文件带 `Zone.Identifier` 时 .NET 会拒绝加载 `Python.Runtime.dll`，所以冻结包启动时会自动清理解压目录中的该标记（只对 frozen 生效），并在此之前通过 `import clr` 做预检，失败时提示 .NET/文件完整性而不是误报 WebView2 缺失。

测试里的 opt-in 集成项（真实声卡播放、MF 协议矩阵、真实 Demucs 推理）需要各自的环境变量，默认跳过，详见 `tests/` 顶部的 skip 条件。

## 3. 媒体与模型

```text
播放             native\momo-audio.exe（进程内 Media Foundation SourceReader + SoundTouch + WASAPI）
波形/probe/转码   native\momo-media.exe（pcm / wav / probe 三个子命令）
MOMO_MEDIA_BACKEND=native（默认）/ auto / ffmpeg
   auto 只在原生明确返回 unsupported_format 时回退，且必须显式设置 MOMO_FFMPEG（bundle 外绝对 .exe 路径）
thin / full       都不随包 FFmpeg；包校验脚本会拒绝包内出现 ffmpeg/ffprobe/avcodec 等文件
full              含 CPU Torch + Demucs 代码，不随包 HTDemucs 权重
  权重首次启动后后台预取到 STATE_DATA\cache\huggingface（开发为 momo uta dev）
  TORCH_HOME / HF_HOME / HF_HUB_CACHE 固定到 STATE_DATA\cache；冷缓存首次下载需要联网
```

## 4. Windows 界面约定

- 不显示 pywebview 的原生菜单栏（WinForms MenuStrip 不跟随深色主题）；「关于/检查更新/显示窗口/退出」放在托盘菜单。
- 关闭窗口只隐藏到托盘；托盘图标常驻通知区域（Win11 可能折叠在 `^` 里）。
- 字体栈：`system-ui, -apple-system, "Hiragino Sans", sans-serif`；根节点按主题设置 `color-scheme`，滚动条和滑块随主题变量。
