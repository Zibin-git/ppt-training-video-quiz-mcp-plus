# 豆包 / 其它 MCP 客户端适配

## 能适配到什么程度

- **工具调用**：可以。服务端是标准 MCP over stdio，任何支持 stdio 自定义连接器的客户端都能调用 `usage_guide`、`parse_ppt_*`、`start_generation` 等全部工具。
- **勾选栏体验**：取决于宿主。服务端已提供三种降级入口，宿主支持哪种就用哪种：
  1. `usage_guide` 工具：所有 MCP 客户端都能调用，返回结构化勾选表；
  2. `ppt_quiz_workflow` prompt：支持 MCP prompts 的客户端可直接取用；
  3. `pptquiz://usage` resource：机器可读的 JSON 能力清单。
- **自动触发**：WorkBuddy 用同包 Skill 实现；豆包开放平台也有 `skills/<名称>/SKILL.md` + `mcp.json` 的插件结构，本目录按该结构提供了 `skills/pptquiz-custom-mcp/SKILL.md`，可直接上传到豆包。其它客户端如果没有 Skill 机制，需要用户在对话里说一句“先调用 usage_guide 显示勾选栏”。
- **传输限制**：当前服务端只实现了 stdio。豆包自定义连接器仅支持本地电脑客户端，网页版不可用；云端客户端需要先用 stdio→Streamable HTTP 网关（如 `mcp-stdio serve`）暴露 HTTP 端点。

## 豆包接入步骤

1. 构建镜像：`docker build -t pptquiz-mcp:latest .`（仓库根目录）。
2. 把本目录 `mcp.json` 里的 `D:/ppt-training-video-quiz-mcp/.doubao-data` 改成你本机的实际路径，并确保 `share/`、`storage/`、`tasks/` 三个目录存在。
3. 在豆包客户端「技能・连接器・伙伴」→ 新建自定义连接器 → 传输类型选 **STDIO**，粘贴修改后的 `mcp.json`。
4. 在连接器配置里填 `ZHIPU_API_KEY`；密钥只保存在本机，不要写进仓库。
5. 把 `skills/pptquiz-custom-mcp` 作为本地 Skill 上传，或在豆包里按同样说明新建技能。
6. 新会话里说“用 pptquiz”即可看到勾选栏；给 PPT 文件后自动跑完整流程。

## 其它客户端配置示例

Claude Desktop / Cursor / VS Code / Windsurf / Cline 都支持 stdio 自定义 server，把 `mcp.json` 的 `mcpServers.pptquiz` 条目合并到各自配置即可；字段统一为 `command` / `args` / `env`。配置后需完全重启客户端。

## 已知限制

- 自定义连接器依赖本机 Docker 和本机进程，不能跨云电脑使用。
- 免费档为串行生成，默认 6 道混合题；在勾选栏调整。
- 若客户端不展示 prompt/resource，直接让 agent 调 `usage_guide` 即可拿到同样的勾选表。
