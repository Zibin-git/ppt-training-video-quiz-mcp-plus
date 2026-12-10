# 交付链与统一 Web 入口（GHCR + 免费 K8s + Argo CD）

本文把之前讨论的「GitHub → 制品库 → Argo CD → K8s」整条链落成**可直接使用的文件和入口**。

制品库选用 **GHCR（GitHub Container Registry）**：免费、和仓库同一套登录态，不需要额外注册 JFrog Artifactory。  
K8s 部分先按「不依赖云账号」准备：**所有清单和 Web 入口都写好**，等你确定集群（免费层 OKE / 本地 k3d / 其它）再填域名和 kubeconfig。

## 一、链路总览

```text
本地 commit
   │  git push（PAT 走 REST API）
   ▼
GitHub 仓库 Zibin-git/ppt-training-video-quiz-mcp
   │  push main → GitHub Actions
   ▼
GHCR 镜像  ghcr.io/zibin-git/ppt-training-video-quiz-mcp:latest
   │  Argo CD 监听仓库 deploy/k8s 目录
   ▼
K8s 集群（namespace pptquiz）
   ├── pptquiz        MCP streamable-http + /files + /healthz
   ├── pptquiz-web    统一导航页 /
   ├── argocd-server  Argo CD UI（/argocd，需另装）
   └── dashboard      K8s Dashboard（/dashboard，需另装）
```

所有 Web 入口共用同一域名，用路径区分；TLS 由 cert-manager 签发。

## 二、Web 入口一览表

| 路径 | 内容 | 前置条件 |
|---|---|---|
| `/` | 统一导航页（服务状态、MCP、产物、Argo CD、Dashboard、GHCR 包） | 基础清单已应用 |
| `/healthz` | 存活探针 / 队列状态 | 基础清单已应用 |
| `/mcp` | MCP `streamable-http` 端点，插件配置用这个地址 | 基础清单已应用 |
| `/files/{task_id}/{kind}` | 视频、HTML、zip、quiz、meta、log 等产物 | 基础清单已应用 |
| `/argocd` | Argo CD GitOps 界面 | 安装 Argo CD + 应用 `60-argocd-ingress.yaml` |
| `/dashboard` | Kubernetes Dashboard | 安装 Dashboard + 应用 `70-dashboard-ingress.yaml` |
| GHCR 网页 | 镜像版本与摘要：`https://github.com/Zibin-git?tab=packages` | Actions 首次推送成功 |

## 三、PR 合并到 main 后自动发生什么

只承诺 **main 合并**这一条链路：

1. `push main` 触发 `.github/workflows/docker-ghcr.yml`；
2. 构建 `linux/amd64 + linux/arm64` 镜像，同时打上 `latest` 和**完整 commit SHA** 两个 tag，推到 GHCR；
3. CI 把 `deploy/k8s/20-deployment-service.yaml` 里的镜像 tag 改成这次的完整 SHA，并以 `github-actions[bot]` 身份提交回 main；
4. Argo CD 看到 Git 里 manifest 变了，自动同步并滚动更新 Pod。

关键点：Argo CD 盯的是 **Git 变化**，不是镜像仓库变化。所以必须把 SHA 写回 manifest——只推一个内容不同但 tag 同为 `latest` 的镜像，Argo CD 不会触发滚动更新。

`GITHUB_TOKEN` 触发的提交不会再触发一次 workflow，所以不会形成死循环。仓库设置里需把 Actions 的 Workflow permissions 设为 **Read and write**，否则第 3 步 push 会被拒。

新建分支 / PR 本身**不会**构建镜像，也不会部署预览环境；只有合并到 main 才会。

## 四、一次性准备步骤（Windows PowerShell）

### 1. 生成 PAT 并推送代码

Fine-grained PAT 需要勾：

- `Contents: Read and write`
- **`Workflows: Read and write`** ← 本次新增了 `.github/workflows/docker-ghcr.yml`，必须开，否则推送被拒
- `Repository access` = `Only select repositories` → `ppt-training-video-quiz-mcp`

如果你用 classic PAT，勾 `repo` 和 `workflow` 两个 scope。

### 2. Actions 自动构建镜像

`main` 一有推送，`.github/workflows/docker-ghcr.yml` 会构建 `linux/amd64 + linux/arm64` 多架构镜像并推到 GHCR，标签含 `latest`、分支名、短 SHA。可在 Actions 页看进度。

若 GHCR 包默认私有导致 K8s 拉不下来：打开包页面 → Package settings → Change visibility → Public；或创建 `imagePullSecrets`。

### 3. 准备集群前置组件

集群需要有 nginx Ingress Controller 和 cert-manager。若还没有：

```powershell
kubectl apply -f https://raw.githubusercontent.com/kubernetes/ingress-nginx/controller-v1.11.1/deploy/static/provider/cloud/deploy.yaml
kubectl apply -f https://github.com/cert-manager/cert-manager/releases/download/v1.14.5/cert-manager.yaml
```

### 4. 填密钥与域名

密钥不要进 Git：

```powershell
kubectl create namespace pptquiz
kubectl create secret generic pptquiz-secret -n pptquiz `
  --from-literal=ZHIPU_API_KEY='你的智谱key' --dry-run=client -o yaml | kubectl apply -f -
```

把所有 YAML 里的 `mcp.example.com` 换成你的真实域名，`you@example.com` 换成你的邮箱：

```powershell
Get-ChildItem deploy/k8s/*.yaml | ForEach-Object {
  (Get-Content $_.FullName) -replace 'mcp\.example\.com','mcp.yourdomain.com' |
    Set-Content $_.FullName
}
```

DNS 的 A 记录要指向 Ingress 的外部 IP。

### 5. 应用基础清单

```powershell
kubectl apply -k deploy/k8s
kubectl get ingress -n pptquiz -w
curl -i https://mcp.yourdomain.com/healthz
```

`kustomization.yaml` 故意排除了 `10-secret.yaml`；密钥用上面的命令单独维护。

### 6.（可选）Argo CD

```powershell
kubectl create namespace argocd
kubectl apply -n argocd -f https://raw.githubusercontent.com/argoproj/argo-cd/stable/manifests/install.yaml
kubectl patch deploy argocd-server -n argocd --type=json -p='[{"op":"add","path":"/spec/template/spec/containers/0/args/-","value":"--basehref=/argocd"},{"op":"add","path":"/spec/template/spec/containers/0/args/-","value":"--rootpath=/argocd"}]'
kubectl apply -f deploy/argocd/pptquiz-app.yaml
kubectl apply -f deploy/k8s/60-argocd-ingress.yaml
```

管理员密码：

```powershell
kubectl -n argocd get secret argocd-initial-admin-secret -o jsonpath="{.data.password}" |
  ForEach-Object { [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($_)) }
```

### 7.（可选）Kubernetes Dashboard

```powershell
kubectl apply -f https://raw.githubusercontent.com/kubernetes/dashboard/v2.7.0/aio/deploy/recommended.yaml
kubectl create serviceaccount dashboard-view -n kubernetes-dashboard
kubectl create clusterrolebinding dashboard-view -n kubernetes-dashboard `
  --clusterrole=view --serviceaccount=kubernetes-dashboard:dashboard-view
kubectl apply -f deploy/k8s/70-dashboard-ingress.yaml
kubectl -n kubernetes-dashboard create token dashboard-view
```

若你的 Dashboard 版本不支持子路径，去掉 `--base-href` 相关设置，改用独立域名；不影响 MCP 主链路。

## 五、插件地址

两种模式共用同一套工具，区别只在传输：

```json
// 本地 Docker（stdio，默认）
"pptquiz": { "type": "stdio", "command": "docker", "args": ["run", "-i", "--rm", "pptquiz-mcp:latest"] }

// 云端 K8s（streamable-http）
"pptquiz": { "type": "streamable-http", "url": "https://mcp.yourdomain.com/mcp" }
```

DNS rebinding 白名单已由 `PPTVS_HTTP_ALLOWED_HOSTS` 处理；漏配会返回 HTTP 421。

## 六、常见坑

| 现象 | 原因 / 处理 |
|---|---|
| PAT 推送 workflow 文件被拒 403 | fine-grained 要加 `Workflows: Read and write`；classic 要加 `workflow` |
| MCP 握手 421 | `PPTVS_HTTP_ALLOWED_HOSTS` 没写新域名 |
| 镜像拉取 401 | GHCR 包私有，改 Public 或配 `imagePullSecrets` |
| `/argocd` 或 `/dashboard` 503 | 对应组件没装，或 ExternalName 指向的 service 名不对 |
| 任务状态重启后丢失 | 多副本 / 没挂 PVC；免费档必须单副本 |
| 产物 URL 打不开 | `PPTVS_PUBLIC_URL` 没设成不带 `/mcp` 的域名根 |
