# LeoMall 云服务器部署方案（Docker Compose 单机版）

适用配置：**4核8G / 60G SSD / Ubuntu 22.04**（2C4G 可跑，见文末降级项）。
架构：Nginx(80) → 两个 Vue 前端静态文件 + 反代 Spring Boot(8080) → MySQL 8 / Python Agent(8000)。
LLM 走外部 API，无需 GPU。


>  `server/leomall-all/pom.xml` 拷贝前端的路径指向不存在的 `../leomall-admin/dist`，
> jar 内不含前端页面 —— 本方案由 Nginx 直接托管前端产物，不依赖 jar 内嵌。

## 0. 架构与端口

```
公网 :80 (Nginx)
 ├─ /            → www/h5      H5 用户端（演示账号 user123/user123）
 ├─ /admin/      → www/admin   管理后台（账号 admin，口令由 .env 的 LEOMALL_ADMIN_INIT_PASSWORD 首次启动覆盖，不再是 admin123）
 └─ /leomall/**  → backend:8080（含商品图片 /leomall/wx/storage/fetch/）
                     └─ 智能导购 BFF → agent:8000（仅容器内网，X-Internal-Token 鉴权）
backend → mysql:3306（仅容器内网）
```

安全组放行：**22（强烈建议限源 IP）、80、443**；3306/8080/8000/6379 一律不对公网开放。
注意：申请/续期公网 IP 证书时 ZeroSSL 的验证服务器需要从公网访问 80 端口的 `/.well-known/acme-challenge/`，
验证期间 80 不能只放行本机 IP；证书就绪后可再把 80 收紧（仍建议保留给 301 跳转与下次续期）。

## 1. 服务器初始化（一次性）

```bash
# Ubuntu 22.04，安装 Docker 与 compose 插件
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER   # 重新登录生效
docker compose version          # 确认 v2 可用

sudo mkdir -p /opt/leomall && sudo chown $USER /opt/leomall
```

2C4G 机器建议加 2G swap：
```bash
sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile
sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
```

## 2. 开发机打包（Windows / pwsh 7）

依赖：Node 18+、JDK 17 + Maven；`-ExportCatalog` 时另需 uv、mysql 客户端和本机 MySQL（leomall 库已导入）。

```powershell
cd C:\Users\LIU\Desktop\LYCHome\LeoMall
pwsh -File deploy\cloud\util\package.ps1 -ExportCatalog
```

脚本做四件事：
1. admin/h5 以 **cloud 模式**构建（`.env.cloud`，API 用同源相对路径 `/leomall/admin`、`/leomall/wx`，
   由 Nginx 反代，不写死 IP、无 CORS 问题）；
2. `mvn clean package -DskipTests` 出后端 exec jar；
3. 从 MySQL 导出商品快照（或复用 `agent/data/leomall_catalog.json`）；
4. 组装 `deploy\cloud\package\`：compose、Nginx 配置、jar、前端 dist、Agent 源码最小子集、
   合并后的建库 SQL、商品快照；
5. **密钥与本地数据清理（F-07）**：默认模式发现 `package\.env`、`db\data`、`leomall\logs` 或 `*.bak*` 会**直接报错拒停**，避免把本地密钥/数据一起上传。生成正式部署包请加 `-PurgeLocalArtifacts` 自动清理；`dev.ps1` 本地开发会自动带 `-KeepLocalEnv` 保留本地 `.env`。

上传（请确认 package 目录下没有 `.env`、没有 `db\data`）：
```powershell
scp -r deploy\cloud\package ubuntu@<服务器IP>:/opt/leomall
# 注意：让 package 的内容直接落在 /opt/leomall 下（docker-compose.yml 在其根部）
```

## 3. 服务器配置与启动

```bash
cd /opt/leomall
cp .env.example .env
vim .env
```

`.env` 必改六项：

| 变量 | 说明 |
|---|---|
| `PUBLIC_BASE_URL` | `http://<服务器IP或域名>`，商品图片 URL 前缀，**末尾不带 /**；缺失时 compose 插值阶段直接报错 |
| `MYSQL_ROOT_PASSWORD` | root 强随机口令（仅容器内用） |
| `INTERNAL_API_TOKEN` | Java↔Agent 服务间令牌，长随机串；**两侧共用同一个值**，缺失时 backend 不发 `X-Internal-Token`，agent 一律 401 |
| `LEOMALL_JWT_SECRET` | 用户端 JWT 签名密钥，**≥32 字符强随机串，必填**；缺失或过短 backend 拒绝启动。更换后所有已登录用户需重新登录 |
| `LEOMALL_ADMIN_INIT_PASSWORD` | 管理员初始口令覆盖（**≥8 位强随机串，不得为 `admin123`**，可用 `openssl rand -hex 12` 生成）。首次启动由 `AdminInitialPasswordBootstrap` 用它覆盖初始化 SQL 里的 `admin123`；未设置且库中仍是初始口令时 **backend 拒绝启动**（F-01） |
| `LEOMALL_PAY_MOCK` | **当前业务口径：内测演示不收款 → `true`**。`true` 时下单即支付成功、退款仅本地状态流转，无真实资金流；不得对外承诺真实交易 |
| `MYSQL_APP_PASSWORD` | 应用账号口令，**必须与 db/init-sql/leomall.sql 中 `create user 'leomall'@'%' identified by '...'` 完全一致**（当前 SQL 是 `123456`，即模板默认值）；生产在首次启动前把 SQL 与 `.env` 一起改成强口令——数据卷初始化后再改 SQL 不生效，需 `ALTER USER` |

启动：
```bash
docker compose up -d --build
docker compose ps        # 等 mysql/backend/agent 变 healthy
docker compose logs -f backend   # 看到 Started ... 即就绪
```

首次启动 MySQL 自动执行 `db/init-sql/leomall.sql`（建库+建表+初始数据，仅数据卷为空时执行一次）。

### 3.1 环境变量落到哪个容器、怎么生效

`.env` 只是 compose 的变量源，进程真正读到的是 compose 注入的容器环境，两处变量名并不相同：

| `.env` 里的变量 | 注入容器 | 容器内变量名 | 缺失后果 |
|---|---|---|---|
| `INTERNAL_API_TOKEN` | backend / agent / agent-worker | backend 侧叫 `LEOMALL_AGENT_INTERNAL_TOKEN`；agent 侧仍叫 `INTERNAL_API_TOKEN` | 未设置：compose 插值阶段直接报错（backend 用了 `${INTERNAL_API_TOKEN:?}`）。值不一致或只有一侧有值：agent 有令牌就校验、backend 空值不发头 → **401**（agent 日志 `内部 token 无效`）。agent 容器里 `HOST=0.0.0.0`，令牌为空会被启动自检拒绝启动 |
| `LEOMALL_JWT_SECRET` | backend | `LEOMALL_JWT_SECRET` | 未设置：compose 插值阶段直接报错；直接 `java -jar` 运行时 `JwtSecretInitializer` 拒绝启动（<32 字符同样拒绝） |
| `LEOMALL_ADMIN_INIT_PASSWORD` | backend | `LEOMALL_ADMIN_INIT_PASSWORD` | 未设置/不合法且库中管理员仍是 `admin123`：`AdminInitialPasswordBootstrap` 拒绝启动（fail-fast，杜绝默认口令公网暴露） |
| `LEOMALL_PAY_MOCK` | backend | `LEOMALL_PAY_MOCK` | 缺省按 `true`（内测演示不收款）；启动日志会打印 `【内测演示不收款】` 提醒 |
| `PUBLIC_BASE_URL` | backend（命令行参数） | — | `docker compose` 插值阶段报错，容器根本不创建 |

**改 `.env` 后必须重建容器**：

```bash
docker compose up -d backend agent   # compose 检测到环境变化会 recreate
```

`docker compose restart` 只重启进程、复用旧环境变量，**改了等于没改**——这是换令牌后仍然 401 的最常见原因。

**改 `nginx/leomall.conf` 后必须重新加载**：

```bash
docker compose restart nginx
# 或不动容器：docker compose exec nginx nginx -s reload
```

`proxy_buffering off` 不加载不生效，导购流式会退化成"憋一大块再一次性显示"。

两侧令牌一致性自检（只输出结论，不回显明文）：

```bash
diff <(docker exec leomall-backend printenv LEOMALL_AGENT_INTERNAL_TOKEN) \
     <(docker exec leomall-agent  printenv INTERNAL_API_TOKEN) && echo "token ok"
```

常见症状对照：

| 现象 | 原因 |
|---|---|
| 导购 401，agent 日志 `POST /commerce/intents 401` | 两侧令牌不一致，或只配了一侧（未配的一侧不发头，另一侧却在校验） |
| `docker compose up` 直接报 `请在 .env 设置 ...` | 必填变量缺失（`${VAR:?}` 在插值阶段就中断，容器不会创建） |
| backend 起不来 | `LEOMALL_JWT_SECRET` 缺失或短于 32 字符 |
| agent 起不来，日志 `INTERNAL_API_TOKEN 未配置且 HOST 非回环地址` | 令牌为空；容器内 `HOST=0.0.0.0` 触发启动自检（防止裸奔） |
| 导购一次性整段返回，无逐字效果 | nginx 未 reload，`proxy_buffering` 仍为默认 on |
| 换了 `.env` 但行为没变 | 用了 `restart` 而非 `up -d`，容器环境还是旧的 |

### 3.2 开发机本地跑同一套编排（Windows + Docker Desktop）

本地与服务器用同一份 compose，区别只有 `.env` 里的地址与密钥。日常用 `deploy/cloud/util/dev.ps1`：

```powershell
pwsh -File deploy\cloud\util\dev.ps1            # 起；首次自动生成 package\.env（随机令牌与 JWT 密钥）
pwsh -File deploy\cloud\util\dev.ps1 status     # 容器状态 + H5 / Admin / API / Agent 四项探活
pwsh -File deploy\cloud\util\dev.ps1 rebuild    # 重跑 cloud 前端 + 组装 + 重建镜像（-Full 连 jar 一起打包）
pwsh -File deploy\cloud\util\dev.ps1 logs -Service backend
pwsh -File deploy\cloud\util\dev.ps1 down       # 停，数据保留
```

手动等价流程：`package.ps1 -SkipBackend` → 进 `package/` → `copy .env.example .env` → `docker compose up -d --build`。

> 没装 PowerShell 7（`pwsh` 不在 PATH）时，把上面命令里的 `pwsh` 换成 `powershell` 即可。两个脚本都是 UTF-8 BOM、已兼容 Windows PowerShell 5.1；`rebuild` 会自动回退到当前宿主执行 `package.ps1`。

- 访问：`http://localhost/`（H5）、`http://localhost/admin/`（后台）。
- 端口不冲突：容器 MySQL 不映射到宿主机；nginx 独占 80，起之前确认 `Get-NetTCPConnection -LocalPort 80` 为空。
- **数据是初始化 SQL 的演示数据**，与开发机本机 MySQL 的库互不影响；要连本机库，把 backend 的 `SPRING_DATASOURCE_DRUID_URL` 改成 `host.docker.internal:3306` 并去掉 mysql 服务。
- 默认 `LOCAL_FALLBACK=1`（零 LLM 密钥也能出确定性推荐）；接真实模型需同时配 `LLM_API_KEY`、`LLM_MODEL`、`LOCAL_FALLBACK=0`，见第 5 节。
- 停止：`docker compose down`（数据留在 `./db/data` 与命名卷）。

## 4. 验证清单

```bash
curl -s http://127.0.0.1/leomall/wx/index/index | head -c 200   # H5 首页数据接口
curl -s http://127.0.0.1/leomall/admin/index/index | head -c 200 # 后台接口（未登录返回权限提示属正常）
docker exec leomall-agent python -c "import urllib.request;print(urllib.request.urlopen('http://127.0.0.1:8000/health').read().decode())"
# health 里 catalog_count 应 >0；local_fallback=true 表示确定性推荐模式
```

浏览器：
- `http://<服务器IP>/` → H5，登录 user123/user123，首页悬浮导购框发一句"300元内的四件套"应返回商品卡；
- `http://<服务器IP>/admin/` → 管理后台，账号 `admin`，口令为服务器 `.env` 里的 `LEOMALL_ADMIN_INIT_PASSWORD`（首次启动已覆盖 `admin123`）；`admin123` 登录必须失败；
- 后台上传一张商品图，确认图片 URL 是 `PUBLIC_BASE_URL` 前缀且能打开。

**默认口令收口（F-01，2026-12-17）**：管理员侧已由启动引导强制覆盖 `admin123`，未配置 `LEOMALL_ADMIN_INIT_PASSWORD` 时后端拒绝启动；H5 演示账号 `user123/user123` 为普通用户（无后台权限），仅用于内测演示，正式对外前请禁用或改密。

## 4.1 HTTPS（公网 IP 证书，2026-12-17）

没有域名时，用 **ZeroSSL 免费 90 天 IP 证书**（证书 SAN 为你的 ECS 公网 IP，浏览器直接信任）。
不需要域名，也不需要 ICP 备案；到期需重新签发（每 90 天一次）。

### 首次签发步骤

1. **保持 HTTP 模式启动站点**（证书还没拿到，不能切 TLS）：
   `.env` 里确保没有设置 `NGINX_CONF`（或设为 `leomall.conf`），`docker compose up -d`，
   确认 `curl -I http://<公网IP>/` 返回 200。安全组 80 对公网放行（ZeroSSL 验证节点要访问）。
2. 打开 https://app.zerossl.com → 注册/登录 → **New Certificate** → 选 **90-Day Free** →
   在 Domains 里填你的 **公网 IP**（如 `47.98.x.x`）→ Next → Free。
3. 验证方式选 **HTTP File (Upload)**：
   下载页面给的验证文件（文件名是随机 token，无后缀），上传到服务器
   `/opt/leomall/www/h5/.well-known/acme-challenge/<token>`（容器内路径
   `/usr/share/nginx/www/h5/.well-known/acme-challenge/<token>`；目录不存在就 `mkdir -p`）。
   浏览器访问 `http://<公网IP>/.well-known/acme-challenge/<token>` 能看到文件内容即可点验证。
4. 验证通过后下载证书 zip，解压得到 `certificate.crt`（叶子）、`ca_bundle.crt`（中间证书）、`private.key`。
   在开发机或服务器拼出 fullchain 并上传到**服务器** `/opt/leomall/nginx/certs/`：

   ```bash
   mkdir -p /opt/leomall/nginx/certs
   cat certificate.crt ca_bundle.crt > /opt/leomall/nginx/certs/fullchain.pem
   cp private.key /opt/leomall/nginx/certs/privkey.pem
   chmod 600 /opt/leomall/nginx/certs/privkey.pem
   ```

5. 修改服务器 `.env`：
   ```ini
   NGINX_CONF=leomall-tls.conf
   PUBLIC_BASE_URL=https://<公网IP>
   ```
   然后 `docker compose up -d nginx`（重建容器生效；`restart` 不会重新读挂载变量），
   安全组放行 **443**。
6. 验证：
   ```bash
   curl -I http://<公网IP>/        # 应 301 到 https://
   curl -I https://<公网IP>/       # 应 200，且带 strict-transport-security 头
   docker exec leomall-nginx nginx -t
   ```

### 续期（90 天）

ZeroSSL 控制台重新签发同一 IP → 覆盖服务器 `nginx/certs/fullchain.pem` 与 `privkey.pem` →
`docker exec leomall-nginx nginx -s reload`。也可在服务器用 acme.sh 自动续期（非必需）。
证书与私钥不入库、不打包（`nginx/certs/.gitignore` 已忽略，`package.ps1` 会清空）。

### 切换 TLS 后的注意点

- Nginx 入口由 `leomall.conf` 换成 `leomall-tls.conf`（两者共享 `leomall-shared.conf` 的路由/限流/SSE 规则）；
  本地 `dev.ps1` 不设 `NGINX_CONF`，继续走 HTTP，不受影响。
- 上传到服务器的旧 `.env` 授权码文件、证书私钥权限保持 `600`。
- 若浏览器仍显示 HTTP 或证书告警：确认访问地址是 `https://<公网IP>`、证书 SAN 含该 IP、安全组已放 443。

## 5. 启用真实大模型导购（可选）

默认 `LOCAL_FALLBACK=1`（零密钥确定性推荐）。接真实模型**四项缺一不可**：

| 变量 | 说明 | 不填的后果 |
|---|---|---|
| `LLM_API_KEY` | 网关密钥；为空时 `settings.py` 会自动把 `local_fallback` 置 true | 永远走确定性推荐 |
| `LLM_MODEL` | 网关**实际支持**的模型 ID | compose 用 `${LLM_MODEL:-}` 注入空串，调用因 `model=""` 失败（`dev.ps1 status` 里 `model=` 为空即是此因） |
| `LOCAL_FALLBACK=0` | 显式关闭本地兜底 | 编排默认 `1`，key 有效也永远 `degraded=true` |
| `LLM_BASE_URL` | OpenAI 兼容地址，**必须带 `/v1`** | 默认 `https://dashscope.aliyuncs.com/compatible-mode/v1` |

两种注入位置，二选一：

```bash
# A. 写进服务器 .env（持久；chmod 600）
vim /opt/leomall/.env
LLM_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
LLM_API_KEY=sk-xxx
LLM_MODEL=<网关实际支持的模型ID>
LOCAL_FALLBACK=0
```

```powershell
# B. 开发机只在当前会话注入（不落盘；shell 环境变量优先级高于 .env）
$env:LLM_API_KEY = [System.Net.NetworkCredential]::new('', (Read-Host 'LLM Key' -AsSecureString)).Password
$env:LLM_MODEL   = '<模型ID>'
$env:LOCAL_FALLBACK = '0'
pwsh -File deploy\cloud\util\dev.ps1 up
```

改完**必须重建容器**，环境变量不会热加载：

```bash
docker compose up -d agent      # 不要用 restart：restart 复用旧环境，等于没改
```

先确认模型 ID 真实存在（避免 `model_not_found`）：

```bash
curl -s -H "Authorization: Bearer $LLM_API_KEY" \
  https://dashscope.aliyuncs.com/compatible-mode/v1/models | head -c 400
```

验证配置是否生效：

```bash
docker exec leomall-agent python -c "import os,urllib.request,json;r=urllib.request.Request('http://127.0.0.1:8000/health/detail',headers={'X-Internal-Token':os.environ['INTERNAL_API_TOKEN']});d=json.load(urllib.request.urlopen(r));print(d['model'], d['local_fallback'])"
# 期望：<你的模型ID> False；本机等效命令：pwsh -File deploy\cloud\util\dev.ps1 status
```

H5 提问后，BFF 返回里应为 `degraded=false`、`model=<模型ID>`；若仍是 `local-fallback`，按下表排查：

| 现象 | 原因 |
|---|---|
| `local_fallback=True` | `LOCAL_FALLBACK` 没设 0，或 `LLM_API_KEY` 为空 |
| `model=` 为空 / 报模型不存在 | `LLM_MODEL` 未设（编排注入了空串）或模型 ID 写错 |
| 401 / invalid api key | key 错误，或 `LLM_BASE_URL` 少了 `/v1` |
| 日志出现 embedding 失败 | 网关不提供 embeddings；显式配 `EMBEDDING_BASE_URL` / `EMBEDDING_MODEL` / `EMBEDDING_API_KEY`（默认复用 LLM 网关与 key，模型 `text-embedding-v4`、维度 1024） |
| 频繁 429 | 调 `LLM_MAX_CONCURRENCY`（默认 2）、`LLM_MIN_INTERVAL_SECONDS`（默认 1.0）、`LLM_MAX_RETRIES`（默认 2） |

密钥只存在于服务器 `.env`（chmod 600）或进程环境变量，不进镜像、不进 Git；**绝不能写进 `h5/.env.*` / `admin/.env.*`**，`VITE_*` 会被打进浏览器 bundle 等于公开。

再开 Redis 语义缓存（可选，省 LLM 调用）：`.env` 设 `REDIS_URL=redis://redis:6379/0`，然后
`docker compose --profile cache up -d --build`。

## 6. 日常运维

| 操作 | 命令 |
|---|---|
| 商品改价/上下架后刷新推荐 | 开发机重跑 `-ExportCatalog`，scp 覆盖 `/opt/leomall/agent-data/leomall_catalog.json`，`docker compose restart agent` |
| 更新后端 | 开发机 `package.ps1 -SkipFrontend`，覆盖 jar 后 `docker compose up -d --build backend` |
| 更新前端 | `package.ps1 -SkipBackend`，覆盖 `www/` 后 `docker compose restart nginx` |
| 看日志 | `docker compose logs -f backend agent nginx` |
| 数据库备份（B6：定时） | `chmod +x backup.sh` 后 crontab：`30 2 * * * /opt/leomall/backup.sh >> /opt/leomall/backups/backup.log 2>&1`；脚本含一致性导出/gzip 校验/保留期轮转/失败直推 Alertmanager；异地副本配 `BACKUP_REMOTE`（rclone） |
| 数据库备份（手工应急） | `docker exec leomall-mysql sh -c 'mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" --single-transaction leomall' > backup_$(date +%F).sql` |
| 告警送达（B6） | 已改为 **163 邮件告警**（收件 `13327940927@163.com`，`observability/alertmanager.yml`）。上线前在服务器写入 SMTP 授权码：`observability/secrets/smtp_auth_password`（见同目录 README），然后 `docker compose --profile observability up -d alertmanager`，`docker logs leomall-alertmanager` 应无报错 |
| 全停 | `docker compose down`（数据在 db/data、leomall/storage、agent-data 卷，不丢） |

## 7. 2C4G 降级项

- `.env`：`JAVA_OPTS=-Xms256m -Xmx768m`
- `db/conf.d/my.cnf`：`innodb_buffer_pool_size = 256M`
- compose 中 `mem_limit`：mysql 1g / backend 1g / agent 768m
- 不开 Redis profile；构建全部在开发机完成（本方案默认如此）

## 8. 已知边界

- 支付（B1，2026-12-17 决策：**内测演示不收款**）：默认 `LEOMALL_PAY_MOCK=true` 演示支付——下单即支付成功、
  退款只做本地状态流转（payId/refundContent 带 MOCK- 前缀便于对账区分），启动日志会打印 `【内测演示不收款】` 提醒。
  **该模式没有真实资金流，不得对外承诺真实交易**；接真实支付改 `LEOMALL_PAY_MOCK=false`
  并配齐 `LEOMALL_WX_APP_SECRET` / `LEOMALL_WX_MCH_ID` / `LEOMALL_WX_MCH_KEY` / `LEOMALL_WX_KEY_PATH`，
  `LEOMALL_WX_PAY_NOTIFY_URL` 需为公网 HTTPS 地址（届时还需先完成域名与 HTTPS）。
- 短信/物流仍为演示配置（`application-core.yml`）。
- 应用账号口令（B3）：`MYSQL_APP_PASSWORD` 必填强口令；首次初始化由 `db/init-app-user.sh`
  自动覆盖 SQL 里的开发默认值；已初始化的库执行 `sql/migration/20261208_app_user_password.sql`。
- Redis（H5）：强制 requirepass，`LEOMALL_REDIS_PASSWORD` 必填；`REDIS_URL` 须带口令。
- HTTPS（2026-12-17）：已改为**公网 IP 证书**方案（无域名）：用 ZeroSSL 给 ECS 公网 IP 签 90 天免费证书，
  Nginx 切 `NGINX_CONF=leomall-tls.conf`（443 + 80→301 + HSTS）。步骤见下方「HTTPS（公网 IP 证书）」小节。
- Agent 队列削峰（worker 多进程）默认关闭，单机直跑足够；需要时参考 `agent/docker/docker-compose.yaml`。
- compose 配置已通过本机 `docker compose config` 语法校验，打包脚本已通过 pwsh 语法解析；
  但未在真实云主机上跑过端到端，首次部署按第 4 节清单逐项核对。

## 文件清单

```
deploy/cloud/
├── docker-compose.yml      编排：mysql8 + backend + agent + nginx（+可选 redis）
├── .env.example            环境变量模板（复制为 .env 填写）
├── nginx/leomall.conf      本地 HTTP 入口（listen 80 + 共享片段）
├── nginx/leomall-tls.conf  生产 HTTPS 入口（443 + 80→301 + ACME 路径），由 NGINX_CONF 选择
├── nginx/leomall-shared.conf 两种入口共享的路由/限流/SSE/安全头
├── nginx/certs/            服务器证书目录（fullchain.pem / privkey.pem，不入库不打包）
├── observability/          Prometheus 规则 + Grafana + alertmanager.yml（163 邮件告警）
├── observability/secrets/  服务器放 smtp_auth_password（163 授权码），不入库不打包
├── leomall/Dockerfile      后端镜像（temurin 8-jre，jar 由打包脚本放入）
├── db/conf.d/my.cnf        MySQL 内存调优
├── util/package.ps1        开发机一键打包组装
├── util/dev.ps1            本地 Docker 编排快捷入口（起/停/状态/日志/重建）
└── package/                打包产物（git 忽略），整目录上传服务器；上传前用 package.ps1 -PurgeLocalArtifacts 清除本地 .env 与运行数据
```