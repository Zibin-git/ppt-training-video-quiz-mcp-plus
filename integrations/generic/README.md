# 通用 stdio MCP 配置

适用于 Claude Desktop / Claude Code / Cursor / VS Code / Windsurf / Cline / Zed / Replit 等支持本地 stdio 自定义 server 的客户端。

## 使用

1. 构建镜像：`docker build -t pptquiz-mcp:latest .`。
2. 把本目录 `mcp.json` 中的 `mcpServers.pptquiz` 条目合并到客户端配置；不同客户端的顶层键可能不同（如 `mcpServers` 或 `windsurf.mcp.servers`），但条目字段一致。
3. 相对路径 `./.pptquiz` 以客户端启动 server 时的工作目录为基准。若客户端不支持相对路径，改成绝对路径。
4. 在客户端配置里填 `ZHIPU_API_KEY`；不要写进仓库。
5. 完全重启客户端后，让 agent 先调用 `usage_guide` 获取勾选表；若客户端支持 MCP prompts/resources，也可读取 `ppt_quiz_workflow` 或 `pptquiz://usage`。

## 云端客户端

服务端已内置 streamable-http，不需要额外网关。把服务部署到 K8s（见 `deploy/k8s/README.md`）后，在客户端配置：

```json
"pptquiz": {
  "type": "streamable-http",
  "url": "https://mcp.example.com/mcp"
}
```

服务端用 `--transport streamable-http` 启动，并配置 `PPTVS_PUBLIC_URL` 与 `PPTVS_HTTP_ALLOWED_HOSTS`。本地 stdio 配置保持不变。
