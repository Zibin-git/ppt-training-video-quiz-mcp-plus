# ppt-training-video-quiz-mcp-plus

MCP 版 PPT 培训视频 + 考核题生成器 **Plus 分支**（仓库 `Zibin-git/ppt-training-video-quiz-mcp-plus`）。从 `ppt-training-video-quiz-mcp` 复制而来，新增四项能力：

1. **CogVideoX 图生视频混合模式**：勾选表的「AI 视频比例」拖动条（0–100%）决定每篇里有多少句子从静态图推近升级为智谱 CogVideoX-3 生成的短视频。默认 15% ≈ 每个故事 1 段，失败自动回退静态图推近。首帧直接取已生成的 CogView 图片，编码成 Base64 data URI 传给 API（不需要公网 URL）。
2. **每次运行后的用量报告**：任务结束（成功/失败）时把 LLM token、出图张数、AI 视频段数写入 `meta.usage` 与 `meta.usage_report`，并输出在 `get_task_status` 与任务日志尾部。
3. **S3 兼容产物推送（artifact sink）**：配置 `PPTVS_S3_*` 四件套后，任务收尾自动把 HTML / zip / mp4 推到 S3 兼容对象存储（R2 / COS / OSS / MinIO 均可），`get_status` 返回预签名 URL。缺配置时静默降级为本地模式，不影响本机使用。适合容器无持久盘的托管场景。
4. **免费档跨进程锁**：调度门锁改用 OS 级文件锁（Linux `flock` / Windows `msvcrt`），进程崩溃由内核自动释放，配 60s 心跳 + 900s 自愈兜底，根治"锁残留卡死 300s"。

## 新增参数

| 参数 | 位置 | 默认 | 说明 |
|---|---|---|---|
| `video_ratio` | `start_generation` / 勾选表拖动条 | `0.15` | 0=全静态；15%≈每故事1段；100%=全部 AI 视频（最贵最慢） |

环境变量：`PPTVS_VIDEO_MODEL`（默认 `cogvideox-3`）、`PPTVS_VIDEO_QUALITY`（`speed`/`quality`）、`PPTVS_VIDEO_FPS`、`PPTVS_VIDEO_API_KEY`（不设则用 `ZHIPU_API_KEY`）。

> 基础仓库说明见下文；本分支的部署/传输/隔离/测试方式与基础版一致。

---

# ppt-training-video-quiz-mcp（基础版说明）

MCP 版 PPT 培训视频 + 考核题生成器。这是**独立新仓库**，不修改原来的 `ppt-training-video-quiz` 仓库。

## 架构（B 方案）

```text
MCP client (WorkBuddy)
        │  stdio
        ▼
pptquiz/mcp_server.py     ← FastMCP 工具层
        │ 直接函数调用
        ▼
pptquiz/service.py        ← 任务队列 / 状态 / 产物
        │
        ├── ppt_parser.py      解析 PPTX
        ├── story_engine.py    要点与故事链、口播脚本
        ├── quiz_engine.py     考核题（含本地兜底）
        ├── scene_engine.py    逐句 TTS + 出图 + FFmpeg 合成
        ├── presentation.py    HTML 翻页与答题页
        └── llm.py             可插拔 LLM/图像 provider
```

所有能力通过 MCP tools 暴露。**同一个镜像支持两种传输方式**，按需选择，工具/参数/隔离逻辑完全一致：

| 模式 | 传输 | 插件地址 | 适用 |
|---|---|---|---|
| 本地 Docker / 桌面（默认） | stdio | `type: stdio` + `docker run -i` 命令 | 个人本机、离线、产物直接落本地 |
| 云端 K8s | streamable-http | `type: streamable-http` + `url: https://<域名>/mcp` | 团队共享、网页/云端 Agent |

默认仍是 stdio，现有配置零改动；只有云端模式需要 Ingress / 稳定域名 / TLS，详见 [docs/ingress-stable-address.md](docs/ingress-stable-address.md) 和 `deploy/k8s/README.md`。

## 交付链与统一 Web 入口

制品库用 **GHCR + 腾讯云 TCR 双分发**：`push main` 触发 GitHub Actions 构建 `linux/amd64 + linux/arm64` 镜像，同时推送到：

| 仓库 | 地址 | 用途 |
|---|---|---|
| GHCR（主） | `ghcr.io/zibin-git/ppt-training-video-quiz-mcp-plus` | 多架构、海外/通用 |
| TCR（国内镜像） | `ccr.ccs.tencentyun.com/zibin_mcp/pptquiz-plus` | 公有仓库，国内拉取快、免 imagePullSecret |

- 镜像用 BtbN 静态 ffmpeg（含 libass/drawtext），体积 ~466MB（原 apt 版 ~736MB）。
- TCR 个人版配额保护由控制台「全局镜像生命周期管理」负责（保留最新 50 个 tag）；CI 只需 `TCR_USERNAME` / `TCR_PASSWORD` 两个 Secrets。
- CI 会把完整 commit SHA 写回 K8s manifest 并提交，Argo CD 监听本仓库 `deploy/k8s` 的 Git 变化做 GitOps 滚动更新；K8s 用 streamable-http 对外服务。新建分支 / PR 本身不触发部署。
- 本地 k3d 验证：`k3d image import` 或直接拉公有 TCR 镜像，`kubectl set image deployment/pptquiz -n pptquiz pptquiz=ccr.ccs.tencentyun.com/zibin_mcp/pptquiz-plus:latest`。

所有 Web 入口共用同一域名，用路径区分：

| 路径 | 用途 |
|---|---|
| `/` | 统一导航页 |
| `/healthz` | 服务状态 |
| `/mcp` | MCP 端点（插件地址） |
| `/files` | 任务产物 |
| `/argocd` | GitOps 界面（需安装 Argo CD） |
| `/dashboard` | 集群视图（需安装 Dashboard） |

完整准备步骤、PowerShell 命令与常见坑见 [docs/deployment-web.md](docs/deployment-web.md)。本地 Docker/stdio 用户不需要这些 Web 入口。

## 隔离模型（scope + tier）

MCP stdio 协议本身不带用户身份，所以**调用方必须显式传 `scope`**（用户 ID 或会话 ID）。同一个任务链路上所有工具传同一个 scope；不传时用 `PPTVS_DEFAULT_SCOPE`（默认 `default`），和历史任务完全兼容。

- 每个 scope 有独立的 `tasks/`、`storage/`、`uploads/` 子目录（default scope 仍用根目录，历史产物无需迁移）。
- `list_tasks`、`list_artifacts` 只返回当前 scope；`get_task_status`、`get_quiz`、`get_artifact` 跨 scope 一律返回 `TASK_NOT_FOUND`，不泄露任务是否存在。
- `upload_id` 也带 scope，A 用户的上传记录不能被 B 用户拿去分析。
- `idempotency_key` 只在同 scope 内去重，不同用户用相同 key 不会互相命中。
- 文件读取白名单可按 scope 收窄：`PPTVS_SCOPE_PATHS=alice=D:/ppt/alice;bob=D:/ppt/bob`。

时间隔离由档位控制（环境变量，进程启动时生效）：

| 配置 | 免费档 `free`（默认） | 付费档 `paid` |
|---|---|---|
| 全局并发任务 | 1 | `PPTVS_MAX_PARALLEL`，默认 4 |
| 单次 scope 并发 | 1 | `PPTVS_TENANT_MAX_PARALLEL`，默认 2 |
| LLM 调用最小间隔 | `PPTVS_MIN_CALL_INTERVAL`，默认 1.5 秒 | 0 |
| 跨进程互斥 | 任务级文件锁 | 无（允许并行） |
| 429 退避 | 保留（2/5/8 秒） | 保留 |

免费档用全局单 worker + 文件锁保证即使启动了多个 server 进程也不会重叠调用；付费档取消强制间隔并开多 worker，但单个 scope 仍有配额，避免一个用户占满所有槽位。`health` 会返回 `tier`、`global_parallel`、`tenant_parallel`、`min_call_interval` 和 `scheduler.active_by_scope`，可用来核对当前策略。

如果多个进程共用同一组宿主挂载目录，重启恢复默认会扫描全部 scope；可设 `PPTVS_RECOVER_SCOPE=alice` 让每个进程只恢复自己负责的 scope。此外只有 `updated_at` 超过 `PPTVS_STALE_TASK_SECONDS`（默认 900 秒）的 queued/running 任务才会被标为中断，刚启动的另一个进程不会把正在跑的任务误杀。

## 本地安装（PowerShell）

```powershell
cd D:\Users\Hezb\WorkBuddy\ppt-training-video-quiz-mcp
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -U pip
.\.venv\Scripts\python.exe -m pip install -e .
```

配置智谱 key（新开终端后生效）：

```powershell
setx ZHIPU_API_KEY "你的智谱key"
```

或复制 `.env.example` 为 `.env` 并填入 key（`.env` 已 gitignore）。不配 key 也能启动和分析/出题（使用本地兜底），但不能真实生成视频和出图。

### 本地文件读取白名单

`parse_ppt_from_path` 只能读取白名单目录，默认是仓库根目录和用户主目录。需要读其它位置时（例如 Docker 挂载卷）：

```powershell
setx PPTVS_ALLOWED_PATHS "D:/ppt;D:/shared"
```

多个目录用分号分隔。越界路径返回 `PATH_NOT_ALLOWED`，不会读取文件。

## 离线自检

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

## Docker 方式（推荐，WorkBuddy 当前使用）

镜像已按 stdio 模式构建，MCP 协议走 stdin/stdout，不监听端口：

```powershell
docker build -t pptquiz-mcp:latest .
```

`C:\Users\hezb\.workbuddy\mcp.json` 的配置：

```json
"pptquiz": {
  "type": "stdio",
  "command": "docker",
  "args": [
    "run", "-i", "--rm",
    "--env-file", "C:/Users/hezb/.workbuddy/secrets/pptvs.env",
    "-v", "D:/Users/Hezb/WorkBuddy/ppt-mcp-share:/ppt:ro",
    "-v", "D:/Users/Hezb/WorkBuddy/ppt-mcp-share/storage:/app/storage",
    "pptquiz-mcp:latest"
  ]
}
```

要点：
- **必须 `-i`**，否则 stdio 会话会立刻断开。
- **密钥用 `--env-file`**，文件在仓库外（含 `ZHIPU_API_KEY=...`），不进镜像、不进 Git。`-e ZHIPU_API_KEY` 在 MCP 客户端拉起子进程时不会继承宿主环境变量，因此不可用。
- **路径映射**：宿主 `D:\Users\Hezb\WorkBuddy\ppt-mcp-share` 挂到容器 `/ppt`（只读）。调用 `parse_ppt_from_path` 既可传容器路径 `/ppt/xxx.pptx`，也可直接传**宿主绝对路径**（如 `D:/Users/Hezb/WorkBuddy/ppt-mcp-share/xxx.pptx`），服务端通过 `PPTVS_HOST_SHARE` 自动映射。容器的 `/app/storage` 挂到宿主 `ppt-mcp-share/storage`，任务与产物落在宿主目录，容器 `--rm` 后不丢失。
- **产物演示/下载**：`get_artifact` 返回里同时给出 `path`（容器路径）和 `host_path`（Windows 可打开路径）。用 `host_path` 在 WorkBuddy 中预览或下载 HTML / zip / mp4。
- **历史产物持久化与检索**：容器 `--rm` 不丢数据，靠三个宿主挂载卷——`ppt-mcp-share`（输入 PPT，挂 `/ppt`）、`ppt-mcp-share/storage`（产物，挂 `/app/storage`）、`ppt-mcp-share/tasks`（任务元数据与日志，挂 `/app/tasks`）。三者缺一都会导致"文件存了但找不到"。`list_artifacts` 扫描真实文件并返回每个产物的 `host_path`，可在会话任意时刻按 state 过滤找回历史生成物；已验证新容器启动后仍可检索。`get_artifact` 的 meta/log 走 `/app/tasks` 映射，产物走 `/app/storage` 映射。
- 先调用 `describe_paths` 可让 agent 自己拿到当前是 docker 还是 native 模式、三个共享目录和映射规则。
- 修改 `mcp.json` 后需要在 WorkBuddy 连接器界面重新 Trust，或重启 WorkBuddy 才会加载新配置。注意：不重启时当前会话仍是旧进程。

### 云端模式（streamable-http，K8s 用）

同一镜像通过参数切到 HTTP，不需要改代码或重建镜像：

```powershell
docker run --rm -p 8000:8000 `
  --env-file C:/Users/hezb/.workbuddy/secrets/pptvs.env `
  -e PPTVS_TRANSPORT=streamable-http `
  -e PPTVS_PUBLIC_URL=https://mcp.example.com `
  -e "PPTVS_HTTP_ALLOWED_HOSTS=mcp.example.com:*" `
  -v D:/Users/Hezb/WorkBuddy/ppt-mcp-share/storage:/app/storage `
  -v D:/Users/Hezb/WorkBuddy/ppt-mcp-share/tasks:/app/tasks `
  pptquiz-mcp:latest
```

关键环境变量：

| 变量 | 默认 | 作用 |
|---|---|---|
| `PPTVS_TRANSPORT` | `stdio` | `streamable-http` 时监听 HTTP；CLI `--transport` 优先级更高 |
| `PPTVS_HTTP_HOST` / `PPTVS_HTTP_PORT` | `0.0.0.0` / `8000` | HTTP 监听地址与端口 |
| `PPTVS_HTTP_PATH` | `/mcp` | MCP 端点路径 |
| `PPTVS_PUBLIC_URL` | 空 | 稳定域名根地址；设置后产物/进度页返回可打开的 `url` |
| `PPTVS_HTTP_ALLOWED_HOSTS` | 空 | 公网域名白名单，如 `mcp.example.com:*`；不设则关闭 DNS rebinding 防护，依赖网关控制 |

`--transport streamable-http --host 0.0.0.0 --port 8000 --path /mcp` 与上述环境变量等价。
HTTP 模式额外提供 `GET /healthz`（探针）和 `GET /files/{task_id}/{kind}?scope=...`（只读产物/进度页，kind 同 `get_artifact`，另加 `progress`）。
云端客户端拿不到容器路径：PPT 用 `parse_ppt_base64` 上传，产物用返回的 `url` 打开。

容器化自检（真实 MCP stdio 客户端经 `docker run -i`）：

```powershell
.\.venv\Scripts\python.exe tests\mcp_client_docker.py
```

## 一键安装（WorkBuddy 插件）

不想手动配 `mcp.json` 和技能的用户，直接安装 `integrations/workbuddy/pptquiz-training-video` 插件即可：连接器 `pptquiz` 和“提到 MCP 就出勾选栏”的技能会一起装上，只需在首次连接时填写智谱 API Key。插件数据放在 `${PLUGIN_DATA}/share`、`tasks`、`storage`，更新不会丢。

## 其它 Agent / 豆包适配

服务端是标准 MCP stdio，工具在 Claude Desktop、Claude Code、Cursor、VS Code、Windsurf、Cline、豆包 Work 等支持本地自定义连接器的客户端里都能调用。

| 客户端类型 | 代表软件 | 本 MCP 可用性 |
|---|---|---|
| 桌面/IDE 本地 stdio | Claude Desktop、Claude Code、Cursor、VS Code + Copilot、Windsurf、Cline、Zed、Replit | 直接可用，合并 `mcpServers.pptquiz` 配置后重启 |
| 国产 Agent 本地客户端 | 豆包 Work（自定义连接器 STDIO） | 直接可用，仅限本地电脑客户端，网页版不可用 |
| 部分支持 MCP 的助手 | ChatGPT / Codex | 工具可接，但实际能力取决于该功能开放范围 |
| 云端/网页版 Agent | 各类 SaaS Agent | 用 `--transport streamable-http` 直接暴露 HTTPS 端点，无需额外网关 |

自动勾选栏依赖宿主：

- WorkBuddy：同包 Skill 自动触发；
- 豆包：可用 `integrations/doubao/` 里的 `mcp.json` + `skills/`，豆包自定义连接器支持 STDIO，但仅限本地电脑客户端；
- 其它客户端：服务端还提供 `ppt_quiz_workflow` prompt 和 `pptquiz://usage` resource；若宿主不展示它们，让 agent 先调用 `usage_guide` 就能拿到同样的勾选表。

服务端默认 stdio；要接云端客户端，用 `--transport streamable-http` 启动（或 `PPTVS_TRANSPORT=streamable-http`）并部署到 Ingress，无需额外网关。清单见 `deploy/k8s/`，原理见 `docs/ingress-stable-address.md`。豆包本地客户端配置见 `integrations/doubao/README.md`。

## 原生 Python 方式（备用）

编辑 `C:\Users\hezb\.workbuddy\mcp.json`：

```json
"pptquiz": {
  "type": "stdio",
  "command": "D:/Users/Hezb/WorkBuddy/ppt-training-video-quiz-mcp/.venv/Scripts/python.exe",
  "args": ["-m", "pptquiz.mcp_server"]
}
```

保存后需要在 WorkBuddy 的连接器管理界面点一次 **Trust / 信任**，新 MCP 才会加载。密钥用 `setx` 设到 Windows 用户环境变量即可，不要写进 `mcp.json`。

## MCP 工具

| 工具 | 作用 |
|---|---|
| `usage_guide` | **第一步调用**：返回可调要求与 MCP 固定能力的勾选表、默认值和推荐流程 |
| `progress_html` | 生成/刷新实时进度页，返回宿主路径供结果区预览 |
| `health` | 检查 provider、密钥、FFmpeg 状态 |
| `describe_paths` | 返回宿主/容器路径映射规则，agent 据此决定怎么传文件、去哪打开产物 |
| `parse_ppt_from_path` | 解析本地 `.pptx`（stdio 模式推荐），可传容器路径或宿主绝对路径 |
| `parse_ppt_base64` | 解析 base64 上传的 `.pptx` |
| `analyze_slides` | 用默认 LLM 生成 key_points 和故事链（旧路径） |
| `validate_analysis` | 提交前自检 agent 产出的 analysis/stories/quiz，返回 valid/errors/fingerprint |
| `start_generation` | 提交异步生成任务，返回 `task_id`；`analysis_source="agent"` 走严格契约 |
| `get_task_status` | 查询进度、日志、视频列表、考核题 |
| `list_tasks` | 列出任务（仅元数据） |
| `list_artifacts` | 列出所有任务实际存在的生成物及宿主路径，可按 state 过滤 |
| `wait_for_task` | 等待任务进入终态 |
| `get_quiz` | 返回考核题 |
| `get_artifact` | 定位 zip / html / quiz / mp4 等产物 |

**所有 15 个工具都接受可选参数 `scope`**，同一个会话内保持一致即可跨工具看到自己的任务与产物。

### 默认 Prompt 与勾选表（第一步读这里）

不用每次手写长 prompt。**首选**调用 `checklist_widget_html(scope)`，把返回的 `data.html` 原样传给 `show_widget` —— 服务端已生成含中英双语、语言即时切换、每行小方框、radio 选项、固定项禁用框和确认按钮的完整片段，agent 不要自己写 widget JS（这是"勾 English 不切换"的根因）。需要结构化数据时再调 `usage_guide(scope, language='both')`，它一次返回中英两份完整清单（`data.locales.zh` / `data.locales.en`）。

**v2 勾选表：多项可勾 + 前端即时切语言**

- 第一项 `language`：默认中文（推荐）。勾选表 widget 顶部有 **中文 / English** 两个切换按钮，点 **English** 时由前端 JS 立即重绘整张表（含 fixed 与流程），**不再调用工具**；英文 prompt 用 `ppt_quiz_workflow(language='en')` / `pptquiz://usage/en`，后续说明也改英文。只有宿主不支持 widget 时才退回 `usage_guide(scope, language='en')` 重取。
- **语言贯穿整个交付物**：选 English 后，agent 提交 `start_generation(..., language='en')`，并自行用英文写 analysis/stories/quiz；MCP 用英文写口播稿、en-US TTS 语音、英文考题与英文 HTML 页面。默认中文不受影响。
- **两层勾选控件**：每个可调项先勾行首小方框（`item.checked`，多项可同时勾）启用该项；启用后从 `choices` 里用单选勾一项：`default`（推荐，预勾选）、系统 `option`、`others`（勾上后填具体值）。把选中 `choice.value` 按该项 `param` 映射到工具参数。
- `fixed` 表显示为预勾选且 `disabled` 的小方框，不可改，只说明 MCP 固定提供什么。

```text
可调要求（每项勾一个选项）
- [x] 输出语言              language      → 中文（默认，推荐）/ English
- [x] 会话隔离 ID（必填）    scope         → default（推荐）/ 自定义（我来填）
- [ ] 演讲标题              title         → 默认（推荐）/ 自定义
- [ ] 分析重点              focus         → 留空（推荐）/ 自定义
- [ ] 故事数量              stories       → 自动（推荐）/ 4 / 6 / 12 / 自定义
- [x] 生成考核题            quiz_enabled  → 生成（推荐）/ 不生成 / 自定义
- [x] 题目数量              quiz_count    → 6（推荐）/ 3 / 10 / 自定义
- [x] 题型                  quiz_type     → mixed（推荐）/ single / multiple / 自定义
- [ ] 画面比例              aspect        → 16:9（推荐）/ 9:16 / 1:1 / 自定义
- [ ] 校验失败回退          on_invalid    → reject（推荐）/ fallback（收费）/ 自定义
- [x] 重试幂等键            idempotency_key → 留空（推荐）/ 自定义
- [ ] 记录分析模型名        analysis_model → 不记录（推荐）/ 自定义

MCP 固定提供（已勾选，不可改）：PPT 解析、契约校验、出图/TTS/视频、HTML/zip、任务状态、
scope 隔离、幂等指纹、串行/并行调度、产物持久化与历史找回（共 9 项）。
```

同一份清单通过四种方式暴露，宿主支持哪种就用哪种：

| 入口 | 形态 | 适用 |
|---|---|---|
| `checklist_widget_html(scope)` 工具 | 完整 widget HTML | 首选；原样交给 `show_widget`，语言即时切换、checkbox 齐全 |
| `usage_guide(scope, language)` 工具 | 结构化 JSON | 所有宿主，包括 WorkBuddy；`'both'` 取中英两份，`'en'`/`'zh'` 取单语 |
| `ppt_quiz_workflow(language)` prompt | 标准 MCP prompt | 宿主支持 prompts 时可直接取用；有 `language` 参数 |
| `pptquiz://usage` resource | 机器可读 JSON | 中文清单 |
| `pptquiz://usage/en` resource | 机器可读 JSON | 英文清单 |

清单由 `pptquiz/usage.py` 单一维护，默认值和数量上限直接读 `config` / `contract`，不会与真实工具签名脱节。agent 把用户勾选的 `choice.value` 按该项 `param` 字段映射到工具参数即可。

### 实时进度页与结果区预览

MCP 是 stdio 子进程，协议里没有"命令宿主打开边栏"的原语，所以自动打开拆成两步：

1. **MCP 侧**：`start_generation` 返回 `data.progress_html_path`；worker 在每次状态或日志变化时重写这个 HTML。页面每 3 秒自动刷新，显示 11 步时间线、当前阶段、故事进度和日志尾部。
2. **Agent 侧**：拿到 `task_id` 和路径后立刻用宿主的产物预览能力打开该 HTML——在 WorkBuddy 中会出现在右侧结果区的「网页」页签。server 的 `instructions` 已写明这一步，agent 会自动执行；任务结束后再展示 `get_artifact` 的最终产物。

运行中也可随时调用 `progress_html(task_id, scope)` 刷新并重新拿到路径。进度页写在 `storage/<scope>/<task_id>/progress.html`，随任务一起持久化。

典型调用顺序（旧路径，MCP 自己做分析）：

```text
parse_ppt_from_path(scope="user-A") → analyze_slides(scope="user-A")
→ start_generation(scope="user-A", idempotency_key="ppt-v1")
→ get_task_status / wait_for_task(scope="user-A") → get_artifact(scope="user-A")
```

### Agent 主模型做结构化分析（推荐）

LLM 推理交给 agent 自己的主模型，MCP 只保留确定性工作：严格校验、出图、TTS、视频合成、HTML/zip、任务状态与产物找回。这样要点/故事链/题目由更强的模型产出，同时不丢幂等、隔离和历史产物能力。

```text
parse_ppt_from_path(scope="user-A")
→ agent 自己读逐页文本，产出 analysis / stories / quiz
→ validate_analysis(..., scope="user-A")             # 先看 valid / errors
→ start_generation(..., analysis_source="agent",
                   analysis_model="当前主模型",
                   quiz=quiz, scope="user-A")         # 校验通过后入队
→ get_task_status / wait_for_task → get_artifact
```

契约要点（`pptquiz/contract.py`，版本 1）：

- `analysis.key_points` 非空，每项 `id` 正整数且唯一、`text` 非空、`slides` 可选。
- 每个 `stories[].point_ids` 必须引用已存在的要点 id；**悬空 id 直接报错，不再静默丢弃**。
- `quiz.questions` 每题至少 2 个选项，`answer` 必须落在选项 key 内，单选 1 个、多选 ≥2 个；`point_id` 若非 0 必须存在。
- 校验失败默认返回 `INVALID_ARGUMENT` 且**不入队**；传 `on_invalid="fallback"` 时，用默认 LLM 在入队前重做分析与出题（需同时传 `slides` 或 `upload_id`），不会留下半成品视频。
- agent 提供的 quiz 在入队前已校验，worker 跳过 LLM 出题，任务 meta 里 `quiz_source="agent"`。

### 统一返回结构

所有工具都返回同一个结构，成功与失败可从 `ok` 判断：

```json
{"ok": true, "data": {"task_id": "..."}, "error": null}
{"ok": false, "data": null, "error": {"code": "PATH_NOT_ALLOWED", "message": "...", "retryable": false}}
```

`error.retryable=false` 表示必须改参数或先配置密钥才能重试；`true` 表示原样重试可能成功。常见 code：`INVALID_ARGUMENT`、`FILE_NOT_FOUND`、`PATH_NOT_ALLOWED`、`INVALID_FILE_FORMAT`、`FILE_TOO_LARGE`、`UPLOAD_NOT_FOUND`、`TASK_NOT_FOUND`、`ARTIFACT_NOT_FOUND`、`ARTIFACT_TOO_LARGE`、`PARSE_FAILED`、`IO_ERROR`、`INTERNAL_ERROR`。

### 幂等重试

`start_generation` 支持 `idempotency_key`：相同 key 始终映射到同一个 task_id，重复提交不会重新排队、不会重复计费。智能体在网络抖动后重试时，应对同一批内容复用同一个 key。返回的 `data.idempotent` 为 `true` 表示命中已有任务。

```text
start_generation(..., idempotency_key="ppt-v1-2026") → {"task_id": "...", "idempotent": false}
再次相同调用                                        → {"task_id": 同上, "idempotent": true}
```

旧路径（legacy）的键派生规则保持不变。agent 路径会把 `scope + key + 内容指纹` 一起 hash：**同一个 key 但 analysis/stories/quiz 内容不同，会得到不同 task_id**，不会误命中旧任务。返回值新增 `analysis_source` 与 `input_fingerprint`，任务 meta 新增 `analysis_model`、`input_fingerprint`、`quiz_source`。

## 任务与产物目录

- 任务元数据：`tasks/<task_id>.json`（非 default scope 为 `tasks/s-<scope哈希>/<task_id>.json`）
- 任务日志：`tasks/<task_id>.log`
- 产物：`storage/<task_id>/`（视频、`presentation.html`、`presentation_bundle.zip`）
- 上传解析结果：`uploads/<upload_id>.json`（同样按 scope 分目录）

这些目录都已在 `.gitignore` 中。Docker 模式下它们分别位于宿主 `ppt-mcp-share/tasks` 和 `ppt-mcp-share/storage`，跨容器重启保留；在 chat 中用 `list_artifacts(scope=...)` 即可找回当前 scope 的历史产物。

## 状态

仓库地址 `https://github.com/Zibin-git/ppt-training-video-quiz-mcp-plus`（public，MIT）。GHCR + TCR 双分发、K8s / Argo CD / Web 入口物料、WorkBuddy 专用插件（`integrations/workbuddy/pptquiz-plus/`）均已推送，Actions 自动构建。MIT License 见 `LICENSE`（Copyright © 2026 Zibin-git）。

验证记录：OS 级锁 112 项测试全过；artifact sink 120 项测试 + moto 真上传通过；plus 插件端到端试跑（75% 动图比例）成功；k3d 部署从公有 TCR 仓库匿名拉取，`/healthz` 200、原生 aarch64、真实 LLM 调用通过。已知取舍：GitHub 境外 runner → 腾讯云 registry 上传约 2 小时/轮（瘦身只减体积，治本需境内 self-hosted runner）。
