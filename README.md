<p align="center">
  <img src="assets/momo-uta-logo.png" width="112" alt="momo uta">
</p>

<h1 align="center">桃歌 · momo uta</h1>

<p align="center">
  <strong>v1.7.0</strong>
  <br>

  日语歌练习神器
  <br>
  本地日语歌曲播放器
  <br>
  振假名 / 罗马音标注 · 逐句跟练
  <br>
  速度调节 / 升降 key · LRC 歌词编辑 / 对轴
  <br>
  波形图 · 人声分离
  <br>
  Windows 10/11 x64（便携版，需 WebView2 Runtime 和 .NET Framework 4.7.2 或更高版本）
</p>

<p align="center">
  <img src="assets/momo-uta-screenshot-key.webp" width="100%" alt="桃歌 播放界面与逐句歌词">
  <br><br>
  <img src="assets/momo-uta-screenshot-lrc.webp" width="100%" alt="桃歌 LRC 编辑与波形对轴">
</p>

## 它是什么

桃歌（momo uta）是日语歌练习工具，也是本地日语歌曲播放器。
听歌、看注音、改读音、调速度、对 LRC 时间轴，都在同一个窗口里完成。

## 功能

### 播放

- 本地音频播放：播放、暂停、拖动、上一首、下一首
- 速度调节：0.5× ～ 1.25×
- 升降 key：-6 ～ +6 半音
- 原调 / 变速实时处理，切歌自动恢复原调
- 单句循环，适合反复练一句
- 列表循环 / 单曲循环 / 随机播放
- 关闭窗口后继续播放
- 播放和查看分离：播放 A 时查看 B，不打断 A
- 切换查看歌曲时从顶部开始，返回播放歌曲时跟随当前行
- 逐句高亮、波形图、快捷键

### 歌词与注音

- 振假名、罗马音、键盘键位、翻译
- 逐句读音编辑
- 制作信息 / credits 显示

### 歌词匹配与保存

- 自动匹配网易云音乐
- 手动重新匹配：默认网易云音乐，候选按来源分组；QQ 适配器保留为备用
- 歌词缓存，可保存为 nhlrc
- 歌词快照和保存冲突保护
- 从「关于」菜单检查更新并打开下载页

### LRC 编辑

- 时间戳、原文、翻译表格编辑
- 时间顺序校验，拒绝倒序
- 绑定当前播放时间
- 拆行、合并行、多选删除
- 撤销 / 重做
- 自动保存和冲突处理
- 导入 / 导出 LRC
- 恢复最近快照
- 禁用歌词
- 波形显示、逐句定位、波形对轴
- 编辑模式内单句循环试听

### 曲库与歌单

- 新建、重命名、删除歌单
- 导入音乐
- 导入音乐 + 本地 LRC
- 多选歌曲并移动到其他歌单
- 从歌单移除
- 曲库扫描、缺失文件重建
- 基于音频指纹识别歌曲

### 人声分离

- 进入 LRC 编辑模式时按需启动
- 播放栏的「伴奏」按钮或 `K` 键可对当前歌曲开启只播伴奏；缓存未命中时先继续播放原曲，分离完成后再切换。
- 人声分离任务串行执行，同时生成人声和伴奏两条轨道，缓存默认上限为 8 GiB。
- Windows 只发布 full x64 包，内置 Demucs + Torch；可用 `MOMO_DEMUCS` 显式指定外部 Demucs。媒体处理只使用 Media Foundation native helper，不随包分发 FFmpeg。

## 安装包

提供 macOS 12+ 的安装包：GitHub Release 为 DMG；本地构建为 .app + ZIP：

```text
Apple Silicon：arm64
Intel：x86_64

macOS 变体：
thin：播放器 + 歌词 + LRC 编辑
full：thin + 内置人声分离

Windows 仅提供上文所述 full x64 包。
```

当前包为 ad-hoc 签名，未公证。
首次打开如遇 Gatekeeper，可以右键 → 打开。

## 数据与隐私

歌词、歌单、读音、翻译、offset 和人声分离结果都保存在本机，不上传。

## 文档

```text
docs/architecture.md             分层、数据归属、模块边界
docs/reference/nhlrc.md          歌词文件格式
docs/reference/cache.md          缓存与持久化
docs/reference/lyrics-matching.md 歌词匹配
docs/reference/lrc-editor.md     LRC 编辑器
docs/reference/audio.md          音频引擎
docs/reference/vocals-jobs.md    人声与 job
docs/reference/library.md        曲库、歌单、导入
docs/reference/packaging.md      打包与自动发布
CHANGELOG.md                    版本记录
THIRD_PARTY_NOTICES.md          第三方许可证
docs/TODO.md                    长期优化方向
```
