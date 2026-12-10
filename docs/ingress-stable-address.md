# 把稳定域名绑定到 Ingress：完整配置要点

> 本文是自包含说明，可直接粘贴到任意 AI chat 作为上下文使用。
> 场景：本仓库是一个 MCP 服务（pptquiz），同一个镜像支持两种模式：
> **本地 Docker（stdio，默认）** 和 **云端 K8s（streamable-http）**。
> 本文只适用于**后者**——只有部署到云端时才需要 Ingress、稳定域名和 TLS。
> 本地 Docker 用户请用仓库根目录的 stdio 配置，不需要本文任何步骤。

先明确一点：**插件地址在两种模式下都能连到同一个 MCP**，工具名、参数、`scope` 隔离和勾选栏完全一致：

| 模式 | 插件 `mcp.json` | 服务端 |
|---|---|---|
| 本地 Docker | `type: stdio` + `docker run -i ...` | 默认 stdio，不监听端口 |
| 云端 K8s | `type: streamable-http` + `"url": "https://<域名>/mcp"` | `--transport streamable-http`，监听 `0.0.0.0:8000` |

云端配置模板见 `integrations/workbuddy/pptquiz-training-video/mcp.cloud.json`；部署清单见 `deploy/k8s/`。

## 一、先厘清概念（决定怎么配）

- **MCP 服务**是真正干活的协议程序，暴露 Tools / Prompts / Resources。
- **Ingress** 是集群入口层，负责把域名 + 路径的流量转发到后端 Service。
- **稳定地址绑定在基础设施层（DNS + Ingress + TLS），不写进 MCP 程序代码**。程序只监听一个端口，不需要知道自己的公网域名。
- 域名只出现在三个地方：**DNS 记录、Ingress 的 `host`、插件的 `mcp.json`**。换域名不用重建 MCP 镜像。

绑定链路：

```
客户端 → DNS(mcp.example.com → IP) → Ingress Controller
       → Ingress 规则(host+path 匹配) → Service → MCP Pod(streamable-http)
       TLS 证书在 Ingress 层终结 HTTPS
```

## 二、前提条件

1. 集群已装 **Ingress Controller**（下面以 nginx 为例，traefik 需换注解）。
2. 集群已装 **cert-manager**（自动签发 Let's Encrypt 证书）。
3. 有一个可控域名，例如 `mcp.example.com`。
4. **MCP 服务切到 streamable-http**：本仓库已内置双传输，无需改代码。启动时加 `--transport streamable-http --host 0.0.0.0 --port 8000 --path /mcp`（或环境变量 `PPTVS_TRANSPORT=streamable-http`），否则 Ingress 无东西可转发。

另外两个云端必需的环境变量：

- `PPTVS_PUBLIC_URL=https://mcp.example.com`：稳定域名根地址（不带 `/mcp`）。设置后 `get_artifact` / `progress_html` 才返回可打开的 `url`，否则只有容器路径。
- `PPTVS_HTTP_ALLOWED_HOSTS=mcp.example.com:*`：把公网域名加入 MCP SDK 的 DNS rebinding 白名单；**不设会导致每次 MCP 握手返回 HTTP 421**。

## 三、配置步骤

### 步骤 1：DNS（在域名服务商控制台配，不在 K8s 里）

先拿 Ingress Controller 外部地址：

```bash
kubectl get svc -n ingress-nginx ingress-nginx-controller -o wide
```

加一条 A 记录（或 CNAME 到 LB hostname）：

```
mcp.example.com  →  <EXTERNAL-IP>
```

### 步骤 2：Deployment + Service

```yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: pptquiz
  namespace: pptquiz
spec:
  replicas: 1        # 免费档全局串行 + 本地文件锁，先单副本
  selector:
    matchLabels: {app: pptquiz}
  template:
    metadata:
      labels: {app: pptquiz}
    spec:
      containers:
      - name: pptquiz
        image: registry.example.com/pptquiz:1.0.0
        args: ["--transport", "streamable-http", "--host", "0.0.0.0", "--port", "8000", "--path", "/mcp"]
        env:
        - name: ZHIPU_API_KEY
          valueFrom:
            secretKeyRef: {name: pptquiz-secret, key: ZHIPU_API_KEY}
        - name: PPTVS_PUBLIC_URL
          value: "https://mcp.example.com"     # 不带 /mcp
        - name: PPTVS_HTTP_ALLOWED_HOSTS
          value: "mcp.example.com:*"            # 防止握手 421
        ports:
        - containerPort: 8000
        livenessProbe:
          httpGet: {path: /healthz, port: 8000}
        readinessProbe:
          httpGet: {path: /healthz, port: 8000}
        volumeMounts:
        - {name: data, mountPath: /app/storage, subPath: storage}
        - {name: data, mountPath: /app/tasks, subPath: tasks}
      volumes:
      - name: data
        persistentVolumeClaim: {claimName: pptquiz-data}
---
apiVersion: v1
kind: Service
metadata:
  name: pptquiz
  namespace: pptquiz
spec:
  selector: {app: pptquiz}
  ports:
  - {port: 8000, targetPort: 8000}
```

### 步骤 3：TLS 证书（cert-manager 自动签发）

```yaml
apiVersion: cert-manager.io/v1
kind: ClusterIssuer
metadata:
  name: letsencrypt-prod
spec:
  acme:
    server: https://acme-v02.api.letsencrypt.org/directory
    email: you@example.com
    privateKeySecretRef: {name: letsencrypt-prod}
    solvers:
    - http01:
        ingress: {class: nginx}
---
apiVersion: cert-manager.io/v1
kind: Certificate
metadata:
  name: mcp-tls
  namespace: pptquiz
spec:
  secretName: mcp-tls
  dnsNames: [mcp.example.com]
  issuerRef: {name: letsencrypt-prod, kind: ClusterIssuer}
```

### 步骤 4：Ingress（把域名绑到 Service）

```yaml
apiVersion: networking.k8s.io/v1
kind: Ingress
metadata:
  name: pptquiz
  namespace: pptquiz
  annotations:
    cert-manager.io/cluster-issuer: letsencrypt-prod
    nginx.ingress.kubernetes.io/proxy-buffering: "off"       # SSE 流式响应必需
    nginx.ingress.kubernetes.io/proxy-read-timeout: "3600"   # 长任务不超时
    nginx.ingress.kubernetes.io/proxy-send-timeout: "3600"
spec:
  ingressClassName: nginx
  tls:
  - hosts: [mcp.example.com]
    secretName: mcp-tls
  rules:
  - host: mcp.example.com
    http:
      paths:
      - path: /mcp          # MCP 协议端点
        pathType: Prefix
        backend:
          service: {name: pptquiz, port: {number: 8000}}
      - path: /files        # 云端产物与进度页 URL（由 PPTVS_PUBLIC_URL 生成）
        pathType: Prefix
        backend:
          service: {name: pptquiz, port: {number: 8000}}
      - path: /healthz      # 探针 / curl 验证
        pathType: Exact
        backend:
          service: {name: pptquiz, port: {number: 8000}}
```

### 步骤 5：验证

```bash
kubectl get ingress -n pptquiz -w          # ADDRESS 出现、证书 READY
curl -i https://mcp.example.com/healthz    # {"ok":true,"transport":"streamable-http",...}
# MCP 握手：POST initialize，Accept 需含 application/json, text/event-stream
curl -i -X POST https://mcp.example.com/mcp \
  -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"curl","version":"1"}}}'
```

## 四、三个容易踩的坑

1. **`proxy-buffering: "off"` 不能省**：MCP 的 streamable-http 用 SSE 推流，nginx 默认缓存会把流式响应憋住。
2. **单副本起步**：`tasks/`、`storage/` 在 PVC 上，文件锁是进程内的；多副本会锁失效、任务丢状态。要扩容得先换 Redis 锁 + 对象存储。
3. **密钥走 Secret**：`ZHIPU_API_KEY` 用 K8s Secret 注入，不进镜像和 Git。
4. **必配 `PPTVS_HTTP_ALLOWED_HOSTS`**：MCP SDK 默认只允许 localhost，公网域名不加白名单会被 421 拒绝握手。
5. **必配 `PPTVS_PUBLIC_URL`**：否则 `get_artifact` / `progress_html` 只返回容器路径，云端客户端打不开。

补充：`/files/{task_id}/{kind}` 是只读路由，只服务 `storage/` 和 `tasks/` 下的已知产物类型，kind 非法或路径越界返回 404；可加 `?scope=` 指定隔离域。

## 五、与 CI / 插件打包的衔接

- K8s 只部署 **MCP server**，插件包不进集群、不作为 Pod 运行。
- 稳定地址推荐在 workflow 里写死为固定域名（做法 A），不需要部署后回传：

```yaml
env:
  MCP_PUBLIC_URL: https://mcp.example.com/mcp
```

- CI 打包插件时把 `mcp.json` 模板里的占位符渲染成该地址：

```json
{ "type": "streamable-http", "url": "${MCP_PUBLIC_URL}" }
```

```bash
envsubst < integrations/workbuddy/pptquiz-training-video/mcp.json.template \
  > integrations/workbuddy/pptquiz-training-video/mcp.json
```

- 只要域名稳定，服务端发版时插件不用改；换域名只改 DNS / Ingress / Certificate / `PPTVS_PUBLIC_URL` / `PPTVS_HTTP_ALLOWED_HOSTS` / 插件 `mcp.json`，不动程序。
- 本地 Docker 模式完全不经过这里：插件 `mcp.json` 用 `type: stdio`，不需要域名也不需要证书。两种模式用同一镜像、同一套工具，见 `integrations/workbuddy/pptquiz-training-video/README.md`。

## 六、一句话总结

**稳定地址绑定给入口层（DNS + Ingress + TLS），插件指向入口，入口把流量转给 streamable-http 的 MCP 服务；本地 Docker 仍走 stdio，不需要本方案。MCP 服务自身与域名解耦。**
