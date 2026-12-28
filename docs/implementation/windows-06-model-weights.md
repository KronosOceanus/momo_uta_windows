# 方案 06：人声权重不再随包（W-04）

> 状态说明（2026-12-26）：本文是 W-04 在 1.6.x 阶段的设计与验收记录；文中 `thin` / `full` 双变体在当前 1.7.0 工作树已收口为仅 full，当前状态见 [Windows 待办](../windows-todo.md)。

> 对应 TODO：W-04
> 参考：macOS 1.6.19「不随包权重、运行时候选缓存」；“1.6.14 切回 Demucs” 的现状见 CHANGELOG

## 1. 现状（Windows 1.6.14 / W-04 vertical slice）

- `packaging/build.ps1`：已移除 full 变体下载、校验和复制 `955717e8-8726e21a.th` 的逻辑。
- `windows.spec`：full 保留 Torch/Demucs 代码和依赖，但不再加入 `models/htdemucs`。
- `scripts/check_release_windows.py`：不再要求包内 checkpoint，改为拒绝 `.th`、`.safetensors` 和 `models/` payload；`BUILD-INFO.json` 不再接受 `htdemucs_sha256`。
- `vocals.py`：已移除 `--repo` bundled model 参数；启动后台预取、首次 vocals 共享等待、模型状态和 `/api/vocals/model` 已实现。`TORCH_HOME`、`HF_HOME`、`HF_HUB_CACHE` 均固定到当前 `CACHE` 下。
- `packaging/README-Windows.txt` / `THIRD_PARTY_NOTICES.md` 已改为说明模型运行时下载，不宣称权重随包或许可已完成。
- 当前仍需：冷缓存实际下载成功/失败/重试、热缓存 frozen package smoke、Windows frozen package 构建和真实目标环境验收。

## 2. macOS 1.6.19–1.6.21 的实际做法与证据边界

```text
· 1.6.19：full 包内有 demucs/torch 代码，不含 htdemucs checkpoint；使用运行时缓存
· 1.6.21：full 启动后后台检查/预取模型文件，不阻塞窗口、不导入 torch 或构造推理模型
· 启动预取和首次 vocals 分离共享下载工作；分离等待受 vocals.run_timeout_s 约束
· 模型状态提供给界面有限轮询；预取失败不阻塞启动，后续成功推理可更正为 ready
· release workflow 的真实 Demucs smoke 仅在权重 cache-hit 时执行；本机验收使用已有缓存模型离线分离
· 冷缓存首次联网下载、断网提示、下载恢复/重试等行为没有被 macOS 发布证据验证
```

因此 Windows 可借鉴“不随包权重、后台预取、首次分离共享下载、状态提示”的结构；不能宣称 macOS 已验证冷缓存首次下载，也不能把该证据当成 Windows 验收。Windows 仍须单独验证 cold-cache success/failure/retry 与目标用户网络环境。

## 3. 建议方案：跟 mac 一样不随包权重

### 3.1 构建侧

```text
packaging/build.ps1
  删掉 $ModelUrl / $ModelSha256 下载、校验、拷 build\models\htdemucs 的整段
  BUILD-INFO 去掉 htdemucs_sha256（或改为 null）
packaging/windows.spec
  full 只加 torch/torchaudio/demucs 代码；不打包任何 models/ 数据
  去掉 _internal/models/htdemucs
scripts/check_release_windows.py
  去掉包内 checkpoint 存在性与哈希断言；
  改断言：包内不得出现 .th 权重文件（与方案 01 的「禁 ffmpeg」并列）
```

### 3.2 运行侧（vertical slice 已实现）

```text
· 把 TORCH_HOME 固定为 `<STATE_DATA>/cache/torch`
· 把 HF_HOME / HF_HUB_CACHE 固定为 `<STATE_DATA>/cache/huggingface` 与其 `hub/`
· Windows 打包默认 STATE_ROOT 为 `%LOCALAPPDATA%\\momo uta`；开发默认 `momo uta dev`；状态覆盖沿用 W-12 优先级
· 移除 `_bundled_model_repo_args()` 对 `BUNDLE/models/htdemucs` 的覆盖，使 Demucs 使用状态侧缓存
· 启动后后台检查/预取，首次分离等待同一事件；失败状态不阻塞启动，成功运行可修正为 ready
· `/api/vocals/model` 提供状态读取
· 任务子进程继承明确的 Torch/Hugging Face cache 环境变量
· 冷缓存下载是否可用取决于上游端点/网络，仍须单独验收
```

不额外自建模型下载器或更换下载端点，除非上游默认下载在 Windows 实测失败并另行评审；优先保持 Demucs 官方缓存与校验语义。若项目自行下载 checkpoint，必须另立设计，明确 URL、SHA-256、部分下载恢复、并发锁、原子发布与来源许可审查，不把它隐含塞进本方案。

### 3.3 文档与门禁

```text
packaging/README-Windows.txt：说明本发行版不含 checkpoint；首次使用需由 Demucs 获取/使用缓存模型，冷缓存可能需网络；不承诺首次离线可用
THIRD_PARTY_NOTICES.md：分别记录 Demucs 代码许可与模型 checkpoint 的来源/许可审查状态；不得把模型许可写成已获批准，也不得据此推断训练数据权利已解决
CI：MOMO_TEST_REAL_DEMUCS 风格 opt-in；热缓存命中时跑无 FFmpeg 的真实分离；冷缓存首次下载是独立验收，不作为每次 PR 的网络依赖
```


## 4. 备选（不优先）

```text
A 继续随包 HTDemucs → 需要权利方明确再分发授权（当前没有，不能发）
B 评估改用有明确模型权重再分发授权的模型（UMX-HQ 是曾评估过的候选，1.6.14 已切回 Demucs）——
   若仍要求首次离线分离，需针对权重文件来源、授权条款、依赖与人声质量另行验收；不预设它是唯一候选
```

## 5. 依赖与顺序

- 依赖方案 01 的 `MEDIA.to_wav`：不先去掉 ffmpeg，就无法验证「无 FFmpeg 的真实分离」。
- 与方案 01 完成后，包中不再含 FFmpeg 或 checkpoint，可移除这两类**随包二进制/权重**对应的分发风险；仍须按实际发行内容复核许可证、模型来源/下载说明与其他依赖，不能把风险降低写成法律批准。

## 6. 验收

```text
□ full 包内无 .th 文件；thin/full 发行包都无 FFmpeg（方案 01）
□ 存在可验证缓存时：无 FFmpeg app PATH 下，真实分离标准 WAV 成功
□ 真实输出的 checkpoint 路径位于预期 TORCH_HOME/cache 目录；没有使用 bundle 或意外用户目录
□ 冷缓存隔离测试：明确观察首次下载请求、完成/失败结果、job 状态和 UI 提示；首次网络下载须单独记录，不以热缓存离线成功替代
□ 冷缓存下载失败/中断后，不写 vocals 成功缓存；下次重试行为可预期，不留下损坏 checkpoint
□ 权重来源/模型许可与训练数据限制在 THIRD_PARTY_NOTICES 中准确、保守地陈述
□ check_release_windows.py 拒绝含权重或 FFmpeg 的包
```

