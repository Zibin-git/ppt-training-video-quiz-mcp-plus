# PPT 培训视频与考核

一个 WorkBuddy 插件，把 `pptquiz` MCP 连接器和“提到 MCP 就出勾选栏”的技能打包在一起。安装一次，两者同时生效。

## 包含组件

- 连接器：`pptquiz`，本地 Docker 进程，使用智谱 API Key 授权
- 技能：`pptquiz-custom-mcp`，触发后自动展示可调参数勾选栏，并在收到 PPT 后跑完整生成流程

## 安装前准备

1. 本机已安装 Docker。
2. 已构建镜像：`docker build -t pptquiz-mcp:latest .`（在本仓库根目录执行）。
3. 有一个智谱 API Key。

## 安装与使用

1. 在 WorkBuddy 中安装本插件。
2. 首次连接 `pptquiz` 时，在授权表单填写智谱 API Key；密钥只保存在本机。
3. 新开会话，说“用 pptquiz”或“用这个 MCP”——勾选栏会自动出现。
4. 调整勾选，把 PPT 文件/路径发给助手——自动完成解析、分析、校验、生成和交付。

## 两种部署模式（插件地址都能连上）

同一个 `pptquiz` 服务、同一套工具，只是连接方式不同。按你的部署环境**二选一**：

### 模式 A：本地 Docker（默认，`mcp.json`）

- 插件用 `type: stdio`，`docker run -i` 拉起本地镜像；MCP 走 stdin/stdout，不监听端口。
- 适合个人电脑、离线/内网、希望产物直接落在本地目录的场景。
- 配置就是本目录下的 `mcp.json`，无需改动即可用。

### 模式 B：云端 K8s（`mcp.cloud.json` → 部署后填写你的域名）

- 插件用 `type: streamable-http`，`url` 指向 `https://<你的域名>/mcp`。
- 适合团队共享、网页版/云端 Agent、不想在本机装 Docker 的场景。
- 部署见仓库 `deploy/k8s/README.md`；部署成功后把 `mcp.cloud.json` 里的
  `https://mcp.example.com/mcp` 换成你的稳定域名，用它替换 `mcp.json`（或复制到插件连接器配置）。
- 云端模式下客户端拿不到容器路径：PPT 用 `parse_ppt_base64` 上传，产物/进度页用
  `get_artifact` / `progress_html` 返回的 `url` 打开（需在服务端配置 `PPTVS_PUBLIC_URL`）。

两种模式只是地址不同，工具名、参数、`scope` 隔离、幂等和勾选栏完全一致；同一份 prompt 可直接复用。

## 数据目录

本地模式下，连接器把上传目录、任务状态和产物放在插件的持久化数据目录 `${PLUGIN_DATA}` 下，分为 `share/`、`tasks/`、`storage/`。插件更新不会清除这些目录。云端模式用 K8s PVC 持久化到 `/app/storage`、`/app/tasks`。

## 常见问题

- 工具提示需要授权：在连接器管理里重新连接 `pptquiz`，不要在聊天里发 API Key。
- 提示找不到镜像：回到仓库根目录执行 `docker build -t pptquiz-mcp:latest .`。
- 免费档为串行生成，默认 6 道混合题；可在勾选栏里改。
