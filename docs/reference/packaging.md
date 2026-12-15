# 打包

> **平台边界**：本文后续大部分内容是 macOS `.app` / DMG 历史参考，不是 Windows 当前打包说明。Windows 当前使用 PowerShell `packaging/build.ps1 -Variant thin|full` 生成 ZIP；full 保留 CPU Torch/Demucs 代码但不随包包含 HTDemucs checkpoint，运行时模型缓存和验收边界见 [W-04 模型方案](../implementation/windows/windows-06-model-weights.md)。CI 与验收证据见 [Windows 打包 workflow](../../.github/workflows/windows.yml) 和 [W-03 发布门禁](../implementation/windows/windows-03-release-gates.md)。不要将本文中的 macOS 路径、产物或签名步骤当作 Windows 行为。

> 已配置 PyInstaller onedir，构建 arm64 / x86_64 的 thin / full `.app`。

> Intel / x86_64 适配方案见 [Intel Mac x86_64 适配方案](<../implementation/Intel Mac x86_64适配方案-2026-12-02.md>)。

## 0. 当前状态

```text
开发入口：
  make app
  .venv/bin/python -m momo_uta_app
```

```text
2026-12-07 v1.6.12：
  arm64 / x86_64 的 thin / full .app
  GitHub Release 只发布 DMG
  本地构建默认输出 .app + ZIP，不生成 DMG
  具体 commit / sha256 见 dist/VERSIONS.txt
```

```text
已配置 PyInstaller onedir，两种版本、两种架构都能构建：
  thin  薄壳版（外部 demucs / ffmpeg）
  full  完整版（内置 demucs + torch + ffmpeg）
```

```bash
# 本地构建（默认 .app + ZIP，不生成 DMG）
./packaging/build.sh thin|full

# GitHub 发布（只生成 DMG）
MOMO_PACKAGE_FORMAT=dmg ./packaging/build.sh thin|full

# 显式指定架构（x86_64 需要 x86_64 Python 环境）
MOMO_TARGET_ARCH=arm64 ./packaging/build.sh thin
MOMO_TARGET_ARCH=x86_64 \
MOMO_PYTHON=.venv-x86/bin/python \
MOMO_PYINSTALLER=.venv-x86/bin/pyinstaller \
./packaging/build.sh thin
```

```text
产物（默认本地格式，按当前构建机架构）：
  dist/<arch>/thin/桃歌.app              ~231 MB
  dist/<arch>/full/桃歌.app              ~860 MB
  dist/<arch>/桃歌-<version>-thin-<arch>.zip    ~97 MB
  dist/<arch>/桃歌-<version>-full-<arch>.zip    ~288 MB
  dist/VERSIONS.txt

MOMO_PACKAGE_FORMAT=dmg 时改为：
  dist/<arch>/桃歌-<version>-thin-<arch>.dmg
  dist/<arch>/桃歌-<version>-full-<arch>.dmg
```

`MOMO_TARGET_ARCH` 默认取 `uname -m`，`amd64` 会归一为 `x86_64`。
Apple Silicon 与 Intel 的产物互不覆盖。

本地默认校验 ZIP；检查 GitHub 产物时设置环境变量：

```bash
MOMO_PACKAGE_FORMAT=zip make check-release   # 本地默认
MOMO_PACKAGE_FORMAT=dmg make check-release   # GitHub DMG
```

发布校验默认矩阵：

```text
arm64: thin, full
x86_64: thin, full
```

```bash
make check-release

# 开发时只检查 arm64
MOMO_RELEASE_MATRIX=arm64:thin,full make check-release
```

x86_64 构建必须使用 x86_64 Python、PyInstaller 和 Swift helper；
只改 `target_arch` 不会把 arm64 扩展模块变成 x86_64。

Intel full 使用 Python 3.11 + torch 2.0.0 + torchaudio 2.0.1 + demucs 4.0.1；
x86_64 ffmpeg 通过 `MOMO_FFMPEG` 显式传入。

Apple Silicon 上交叉构建 x86_64 时，构建脚本自动把 `packaging/rosetta-bin`
加入 PATH，让 PyInstaller 通过 arm64 lipo 处理 x86_64 二进制。

Apple Silicon + Rosetta 可以运行 x86 Python，但 Swift helper 还需要 x86 Swift 运行库和 SDK。
只有 arm64 Command Line Tools 时，x86 helper 可能在链接阶段失败；此时使用真实 Intel Mac 或带 x86 SDK 的完整 Xcode。

thin / full 都随包：

```text
```

full 另外随包 ffmpeg 和 `ffmpeg-GPLv3.txt`。  
第三方说明见 `THIRD_PARTY_NOTICES.md`。

原生音频 helper：

```text
Contents/Helpers/momo-audio
```

由 `native/momo-audio/build.sh` 编译，
`packaging/build.sh` 放入 app 并单独签名。

```text
当前为 ad-hoc 签名，未公证。
正式分发需要 Developer ID + notarization。
```

```text
不支持 wheel / pip 安装入口。
交付形态只有 macOS .app；wheel 不包含 config、static、tables、corpus。
pyproject 不注册 console script，避免安装出一个不可用的 momo-uta 命令。
```

### 两个版本

| 版本 | 文件 | 内容 | 体积 |
|---|---|---|---|
| thin | `桃歌.app`（`<arch>/thin`） | 播放器 + 歌词 + LRC + 翻译 + 外部 demucs / ffmpeg | ~231 MB |
| full | `桃歌.app`（`<arch>/full`） | thin + demucs + torch + ffmpeg | ~860 MB |

```text
两者共享同一份用户数据：
  ~/Library/Application Support/momo uta/data
```

```text
full 里的 demucs 通过 app 的 --momo-demucs 子命令运行；
入口先调用 multiprocessing.freeze_support()，避免子进程重开窗口。
```

## 0.1 显示名与内部名

对外名称：

```text
App：桃歌.app
Zip：桃歌-<version>-thin.zip / 桃歌-<version>-full.zip
CFBundleName / CFBundleDisplayName：桃歌
```

保持不变的内部名：

```text
可执行文件：momo-uta-thin / momo-uta-full
Bundle ID：local.momo.uta.thin / local.momo.uta.full
数据目录：~/Library/Application Support/momo uta
helper：momo-audio
```

原因：

```text
数据目录迁移成本高
Bundle ID 影响系统身份
可执行文件和脚本路径不需要给用户看
```

thin 和 full 使用同一个 App 显示名，分别放在 `dist/<arch>/thin/`、`dist/<arch>/full/`。
zip 文件名带版本、variant 和架构，避免下载时混淆。打包后用 `scripts/fix_zip_unicode.py` 标记 UTF-8 文件名，避免其他解压工具把 `桃歌.app` 显示成乱码。

## 0.2 自动发版

`.github/workflows/release.yml` 在推送 `v*` tag 时自动构建：

```text
arm64 thin / full
x86_64 thin / full
```

矩阵：

```text
arm64  → macos-15（Apple Silicon）
x86_64 → macos-15-intel（Intel）
```

每个 job 只生成 DMG，最后 release job 统一上传 DMG 和 checksums。
GitHub 会去掉资产名中的中文，因此 release 资产名使用 `Taoge-...`；
App、窗口和文件名内部仍是「桃歌」。

Release 正文由 `scripts/release_notes.py` 从 `CHANGELOG.md` 提取当前版本段，
不再使用 GitHub 自动生成的 commit 摘要。因此发版前必须补好对应版本条目。

```text
git tag v1.6.12
git push origin v1.6.12
```

只有 tag 会触发，普通 `push main` 不会。
当前仍是 ad-hoc 签名，未做 Developer ID / 公证。

## 1. 运行结构

```text
Python 进程
  ├─ ThreadingHTTPServer（随机端口）
  ├─ pywebview 窗口
  ├─ Swift native 音频 helper
  └─ 全局热键（Carbon）
```

```text
音频、HTML、CSS、JS 都在本机。
不依赖外部服务启动。
```

## 2. 必须打包

```text
Python 运行时
src/momo_yomi
src/momo_player
src/momo_uta_app
config/defaults.json
static/player.html/.css/.js
data/tables/jmdict_*.json
data/curated/glossary_lyrics.json
data/curated/counters.json
data/curated/lyrics_exclude.json
data/curated/qq_lyrics_aliases.json
data/corpus/ndl_reading_stats.json
assets/momo-uta-logo.icns
```

```text
pywebview
pyobjc-core
pyobjc-framework-Cocoa
SudachiPy
sudachidict_core
mutagen
```

## 3. 不能打包

```text
data/lyrics/       用户歌词资产
data/curated/      用户歌单/元数据/导入历史
                   （只打包上节列出的默认表和只读别名表）
data/config.json   本机配置
data/cache/        可重建缓存
data/vocals/       人声缓存
data/sources/      原始素材
data/corpus/       语料统计（仅 ndl_reading_stats.json 随包）
eval/              评测资产
```

```text
首次启动时创建用户数据目录。
```

## 4. 可选依赖

```text
demucs
torch
ffmpeg
```

```text
demucs / torch 是包体大头。
full 会在构建时查找 ffmpeg：MOMO_FFMPEG、PATH、/opt/homebrew/bin、/usr/local/bin。
缺失时构建直接失败，不会生成缺 ffmpeg 的 full 包。
```

## 5. 体积

当前实际产物：

```text
thin.app    ~231 MB
full.app    ~860 MB
```

```text
thin.zip    ~97 MB
full.zip    ~288 MB
```

```text
zip 是 .app 的 --keepParent 压缩；
体积受文件系统块大小影响，du 会显示略大。
```

当前构建 sha256 见：

```text
dist/VERSIONS.txt
```

主要占用：

```text
Python 运行时       ~75 MB
Sudachi 词典        ~193 MB
PyObjC / pywebview  ~5–10 MB
JMDict 表           ~10 MB
应用/前端           ~1 MB
full 额外 torch/ffmpeg
```

```text
full 的体积主要来自 torch、torch 依赖和 ffmpeg。
```


## 6. 打包方式

已使用：

```text
PyInstaller onedir
  → .app
  → 本地：ZIP
  → GitHub：DMG
```

```text
不用 onefile：
  启动解压慢
  调试困难
  资源路径更容易出错
```

## 7. 路径问题（Windows）

```text
paths.SOURCE_ROOT / paths.BUNDLE
  = 开发 checkout；frozen 时为 PyInstaller _MEIPASS，只读资源

paths.STATE_ROOT
  = 开发 %LOCALAPPDATA%\\momo uta dev
  = frozen %LOCALAPPDATA%\\momo uta
  = 覆盖优先级 MOMO_STATE_HOME → MOMO_HOME → NIHONCO_HOME

paths.ROOT / paths.DATA
  = STATE_ROOT / STATE_DATA 兼容别名
```

开发时资源根与状态根始终分离；导入模块不会创建开发状态目录，应用入口显式 bootstrap 后才创建。旧 checkout runtime 不迁移、不回读、不清理。资源 `config/defaults.json`、`data/tables`、`data/corpus`、`eval` 固定从 SOURCE_ROOT 读取。

只读资源（SOURCE_ROOT）：

```text
config/defaults.json
data/tables
data/corpus
data/curated/glossary_lyrics.json
data/curated/counters.json
data/curated/lyrics_exclude.json
eval/gold
```

应用运行时使用 STATE_DATA 下的 curated 副本；缺失副本由 bootstrap 从以上资源补齐，绝不写回 SOURCE_ROOT。
data/curated/qq_lyrics_aliases.json
static
```

可写用户数据：

```text
data/curated
data/lyrics
data/cache
data/vocals
data/config.json
```

```text
首次启动由 paths.bootstrap() 建目录并复制默认表。
可写目录不能落到 .app 内部。
```

## 8. 菜单栏名称

```text
window title：桃歌
CFBundleName / CFBundleDisplayName：桃歌
```

```text
已写入 Info.plist，不在运行时改 AppKit 进程名。
```


## 9. 签名与公证

```text
默认：ad-hoc codesign
正式分发：MOMO_CODESIGN_IDENTITY + MOMO_NOTARY_PROFILE
```

```text
应用 entitlements：
  packaging/entitlements.plist

当前包含：
  com.apple.runningboard.assertions.webkit

用途：
  WebKit 后台媒体播放断言
  避免后台时 WebContent 被挂起导致无声

限制：
  这是 restricted entitlement
  ad-hoc 签名不能携带，否则 AMFI 拒绝启动
  只有 Developer ID 签名路径才会启用
```

```text
entitlements 同时写入：
  momo_uta.spec 的 BUNDLE
  build.sh 的最终 codesign
```

```bash
MOMO_CODESIGN_IDENTITY="Developer ID Application: ..." \
MOMO_NOTARY_PROFILE="momo-notary" \
./packaging/build.sh thin
```

```text
有 MOMO_CODESIGN_IDENTITY 时使用 hardened runtime + timestamp；
有 MOMO_NOTARY_PROFILE 时提交 notarytool 并 staple。
没有证书时仍是 ad-hoc 签名，只能本机/自用。
```

```text
全局热键用 Carbon 系统框架，不需要 Accessibility。
```

## 10. 前端资源

```text
static/ 直接随包
不经过 Vite/Webpack
__CFG 由服务端注入
```

```text
不能把 page.html 当静态文件直接打开：
  需要 __CFG
  需要本机 HTTP 服务
```

## 11. 打包后要验证

```text
启动
打开窗口
扫描曲库
播放音频
打开 LRC
保存 nhlrc
导入
切换主题
打开数据路径
全局热键
关闭窗口后台播放
Dock 重新显示
```

## 12. 已知未做

```text
1. 没有签名 / 公证
2. 没有自动更新
3. thin 的外部 demucs / ffmpeg 需要用户自己安装
4. thin / full 共享同一份 Application Support 数据
5. 尚未做 universal2
6. 尚未做正式首启迁移
```

## 13. 相关

```text
architecture.md
cache.md
development.md
```
