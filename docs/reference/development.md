# 开发与测试

> 面向维护者：常用命令、检查器边界、日志、缓存清理和开发入口。  
> 当前前端是原生 ES modules；边界总览见 [项目契约](../契约.md)。

## 0. 常用命令

```bash
make test          # 架构 + Python + Node
make test-python   # Python 架构 + unittest
make arch          # check_arch + check_js
make app           # 启动桌面应用
make api           # 命令行验证注音引擎
./packaging/build.sh thin|full
```

```bash
make clean-cache
make clean-index
make clean-vocals
make clean-tmp
make check-release
```

## 1. 安装

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[dev]'
```

人声分离可选：

```bash
.venv/bin/python -m pip install -e '.[vocals]'
```

```text
Python 3.11+
macOS 桌面依赖：pywebview + pyobjc
Node.js：ESM 前端测试和 check_js 需要
```

## 2. 测试入口

```text
make test
  → make arch
  → make test-python
  → node --experimental-vm-modules --test tests/*.test.cjs
```

当前基线：

```text
605 Python
211 Node
WKWebView smoke：页面、歌单、歌词、shutdown_ready
```

前端测试覆盖：

```text
lrc_editor.test.cjs
state_machine.test.cjs
audio_engine.test.cjs
playback_time.test.cjs
library_frontend.test.cjs
momo_app_bridge.test.cjs
demo_api.test.cjs
```

## 3. 检查器能力边界

### `check_arch.py`

```text
只检查 Python 静态 import 前缀
不查运行时动态 import
不查行为
不查前端
```

允许向下跨层；HTTP 直接 import core 仅用于协议层辅助。

### `check_js.py`

```text
player.html 唯一 ESM 入口 app.js
所有 import 必须是显式相对 .js 路径
不允许越出 /static/
不允许循环依赖
不允许生产代码出现 NH / featureStateForTests / draftForTests
window.MomoApp 只能由 platform/momo-app.js 定义
window.__MOMO_DEMO_API__ 只能由 platform/demo-api.js 定义
除 app.js 外不允许直接改写应用全局
跨域 import 必须列入白名单
```

```text
不查运行时行为，不保证 DOM 事件正确。
```

## 4. 前端入口

```text
player.html
  → /static/app.js（type=module）
  → feature owners / workflows / platform ports
```

新增模块必须：

```text
在 app.js 中显式组装
不接收整份运行时
不直接改写 window 全局
不跨域 import 其他 owner（除白名单）
```

不允许恢复：

```text
window.NH
installX(NH)
模块间 NH.* 查找
```

## 5. 测试改动域

| 改动 | 回归 |
|---|---|
| Python 分层 / import | `make arch` |
| nhlrc / 翻译 / offset | Python 领域测试 |
| rows / 行身份 / 导出 | `test_lyric_rows.py` + `test_v2_integration.py` |
| 切歌 / 保存 / 音频 | 前端 Node 测试 |
| 桌面桥 / demo | `test_desktop_bridge.py` / `momo_app_bridge.test.cjs` / `demo_api.test.cjs` |
| API / 跨层 | `make test` |
| 前端装配 | `check_js.py` + 相关 Node 测试 |

## 6. 日志

```text
data/cache/app.log
```

```text
diag.log       普通记录
diag.exception 完整 traceback
```

记录范围：

```text
HTTP 未捕获异常
job 失败
人声失败
前端上报异常
```

性能/音频诊断：

```text
api_slow      请求 ≥ 300ms
loop_lag      事件循环延迟 ≥ 300ms
input_lag     pointerdown → 下一帧 ≥ 300ms
http_slow     HTTP handler ≥ 300ms
native_* / playback_*  原生音频与播放层错误
```

## 7. 调试入口

```bash
make api
.venv/bin/python -m momo_yomi.annotate --stdio
.venv/bin/python -m momo_uta_app
```

```text
app 使用随机端口。
页面唯一宿主接口：window.MomoApp。
demo 模式按需发布 window.__MOMO_DEMO_API__。
```

## 8. macOS 构建参考（非 Windows 指令）

以下为共享文档中的 macOS 专用样例；Windows 请使用下方 PowerShell/ZIP 指令，不要运行这些命令：

```text
macOS venv / Makefile、packaging/build.sh、.app/DMG/ZIP、~/Library/Application Support 均为平台专属。
```

## Windows 当前环境

```text
Python 3.12；venv：.venv\\Scripts\\python.exe
桌面依赖：pywebview + pythonnet / WebView2
测试：python -m pyflakes src scripts tests；python -m unittest discover -s tests
前端测试：node --experimental-vm-modules --test tests/*.test.cjs
构建：PowerShell ./packaging/build.ps1 -Variant thin|full
包校验：$env:MOMO_VARIANT='thin|full'; .venv\\Scripts\\python.exe scripts\\check_release_windows.py
```

当前 workflow 执行 architecture、JS、pyflakes、Python unittest 和 Node tests；opt-in Windows 实机媒体/音频/热缓存 Demucs tests 需单独按对应环境变量运行。

```text
Windows 状态路径（已实施）：

```text
开发 SOURCE_ROOT：<repo>；STATE_ROOT：%LOCALAPPDATA%\\momo uta dev
打包 SOURCE_ROOT：PyInstaller _MEIPASS；STATE_ROOT：%LOCALAPPDATA%\\momo uta
STATE_DATA = STATE_ROOT\\data
覆盖优先级：MOMO_STATE_HOME → MOMO_HOME → NIHONCO_HOME
ROOT / DATA 兼容别名指向可写状态根
```

开发启动会创建独立状态目录并补齐缺失的默认 curated 字典；不会迁移、读取或清理 checkout 中已有的用户运行数据。`config/defaults.json`、tables、corpus 和 eval 仍从资源根读取。测试涉及默认运行路径时必须设置临时 `MOMO_STATE_HOME` 或 patch 路径。
```

macOS-only 开发安装/构建命令和 Application Support 目录不能作为 Windows 操作指引；Windows 包产物为 ZIP，helper 为 `momo-audio.exe` 与 `momo-media.exe`。

## 9. 数据安全

```text
不要用测试写真实 data/curated、data/lyrics。
测试使用 tempfile / patch 指向临时目录。
```

```text
make clean-cache / clean-index / clean-vocals 只删可重建数据。
权威 nhlrc / playlists / song_meta / imports 不在清理命令里。
```

## 10. 已知边界

```text
1. 原生 ESM，无 bundler；新增模块要改 app.js 装配。
2. check_js 只做静态检查。
3. 测试共享 CACHE，需要 setUp/tearDown 维护。
4. 人声真实分离依赖外部 demucs/ffmpeg，通常不跑。
5. 打包尚未纳入 Makefile 默认测试链。
6. 整页热重载和重复应用挂载不支持。
```

## 11. 相关

```text
../契约.md
../architecture.md
http-api.md
packaging.md
```
