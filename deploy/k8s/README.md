# K8s 部署（云端 streamable-http 模式）

这套清单把同一个 pptquiz 镜像部署到 K8s，用 **streamable-http** 对外提供 MCP。
本地 Docker 用户请忽略本目录，继续用仓库根目录的 stdio 配置——两种模式共用同一镜像和同一套工具。

## 前置条件

- 集群已有 Ingress Controller（nginx）和 cert-manager。
- 有一个可控域名，例如 `mcp.example.com`，并把 A 记录指向 Ingress 的外部 IP。
- 镜像由 GitHub Actions 推送到 GHCR：`ghcr.io/zibin-git/ppt-training-video-quiz-mcp-plus:latest`（多架构）。国内可选公有镜像 `ccr.ccs.tencentyun.com/zibin_mcp/pptquiz-plus:latest`（双架构，匿名拉取免 imagePullSecret）。
- 合并 main 后 CI 会把镜像 tag 改成完整 commit SHA 并提交；Argo CD 据此滚动更新，不要手动改回 `latest`。
- 完整交付链、Argo CD、统一 Web 导航与 Dashboard 入口见 [`docs/deployment-web.md`](../../docs/deployment-web.md)。

## 部署步骤（PowerShell）

```powershell
# 1. 填密钥：把 10-secret.yaml 里的 REPLACE_ME 换掉，或者用命令行创建：
kubectl create secret generic pptquiz-secret -n pptquiz `
  --from-literal=ZHIPU_API_KEY='你的智谱key' --dry-run=client -o yaml | kubectl apply -f -

# 2. 统一替换域名与邮箱（把所有 mcp.example.com / you@example.com 改成你的值）

# 3. 按顺序应用（10-secret.yaml 若已用命令行创建可跳过）
kubectl apply -f deploy/k8s/00-namespace-pvc.yaml
kubectl apply -f deploy/k8s/10-secret.yaml
kubectl apply -k deploy/k8s

# 可选：装好 Argo CD / Dashboard 后再加 Web 入口
kubectl apply -f deploy/k8s/60-argocd-ingress.yaml
kubectl apply -f deploy/k8s/70-dashboard-ingress.yaml

# 4. 验证
kubectl get ingress -n pptquiz -w
curl -i https://mcp.example.com/healthz
```

`10-secret.yaml` 里 intentionally 是占位符；如果用命令行创建了 secret，可以跳过 apply 该文件。

## 关键配置说明

| 项 | 值 | 作用 |
|---|---|---|
| `--transport streamable-http` | CLI 参数 | 覆盖默认 stdio，让同一镜像监听 HTTP |
| `PPTVS_PUBLIC_URL` | `https://mcp.example.com` | 生成 `/files/...` 产物与进度页 URL，插件据此打开 |
| `PPTVS_HTTP_ALLOWED_HOSTS` | `mcp.example.com:*` | 加入 DNS rebinding 白名单，否则 MCP 握手返回 421 |
| `/healthz` | 只读探针 | K8s liveness/readiness，`curl` 可验证 |
| `/files/{task_id}/{kind}` | 只读产物 | kind 支持 `progress/zip/html/quiz/meta/log/mp4/mp4:1`；可加 `?scope=` |
| PVC `pptquiz-data` | 20Gi RWO | 挂到 `/app/storage` 和 `/app/tasks`（subPath），跨 Pod 重启保留产物 |

**不要多副本**：免费档全局串行 + 进程内文件锁，多副本会锁失效、任务状态丢失。
需要扩容时先换 Redis 锁 + 对象存储，并把 `PPTVS_LLM_TIER` 设为 `paid`。

## 插件指向这个地址

WorkBuddy / 豆包等客户端把 `mcp.json` 配成：

```json
{
  "mcpServers": {
    "pptquiz": {
      "type": "streamable-http",
      "url": "https://mcp.example.com/mcp"
    }
  }
}
```

详见 `integrations/workbuddy/pptquiz-training-video/README.md` 的「云端模式」一节。
