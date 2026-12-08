# LeoMall 云服务器部署方案（Docker Compose 单机版）

适用配置：**4核8G / 60G SSD / Ubuntu 22.04**（2C4G 可跑，见文末降级项）。
架构：Nginx(80) → 两个 Vue 前端静态文件 + 反代 Spring Boot(8080) → MySQL 8 / Python Agent(8000)。
LLM 走外部 API，无需 GPU。


>  `server/leomall-all/pom.xml` 拷贝前端的路径指向不存在的 `../leomall-admin/dist`，
> jar 内不含前端页面 —— 本方案由 Nginx 直接托管前端产物，不依赖 jar 内嵌。

## 0. 架构与端口

```
公网 :80 (Nginx)
 ├─ /            → www/h5      H5 用户端（user123/user123）
 ├─ /admin/      → www/admin   管理后台（admin123/admin123）
 └─ /leomall/**  → backend:8080（含商品图片 /leomall/wx/storage/fetch/）
                     └─ 智能导购 BFF → agent:8000（仅容器内网，X-Internal-Token 鉴权）
backend → mysql:3306（仅容器内网）
```

安全组只放行 **22（建议限源 IP）和 80**；3306/8080/8000/6379 一律不对公网开放。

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
   合并后的建库 SQL、商品快照。

上传：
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

`.env` 必改五项：

| 变量 | 说明 |
|---|---|
| `PUBLIC_BASE_URL` | `http://<服务器IP或域名>`，商品图片 URL 前缀，**末尾不带 /**；缺失时 compose 插值阶段直接报错 |
| `MYSQL_ROOT_PASSWORD` | root 强随机口令（仅容器内用） |
| `INTERNAL_API_TOKEN` | Java↔Agent 服务间令牌，长随机串；**两侧共用同一个值**，缺失时 backend 不发 `X-Internal-Token`，agent 一律 401 |
| `LEOMALL_JWT_SECRET` | 用户端 JWT 签名密钥，**≥32 字符强随机串，必填**；缺失或过短 backend 拒绝启动。更换后所有已登录用户需重新登录 |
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
- `http://<服务器IP>/admin/` → 管理后台，admin123/admin123；
- 后台上传一张商品图，确认图片 URL 是 `PUBLIC_BASE_URL` 前缀且能打开。

**上线后立即修改默认账号密码**（admin123/user123 是公开的演示口令）。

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
| 告警送达（B6） | `--profile observability` 含 alertmanager（127.0.0.1:9093）；**上线前必须把 `observability/alertmanager.yml` 的 webhook url 换成真实接收端**，否则告警仍无人可见 |
| 全停 | `docker compose down`（数据在 db/data、leomall/storage、agent-data 卷，不丢） |

## 7. 2C4G 降级项

- `.env`：`JAVA_OPTS=-Xms256m -Xmx768m`
- `db/conf.d/my.cnf`：`innodb_buffer_pool_size = 256M`
- compose 中 `mem_limit`：mysql 1g / backend 1g / agent 768m
- 不开 Redis profile；构建全部在开发机完成（本方案默认如此）

## 8. 已知边界

- 支付（B1，2026-12-08）：默认 `LEOMALL_PAY_MOCK=true` 演示支付——下单即支付成功、
  退款只做本地状态流转（payId/refundContent 带 MOCK- 前缀便于对账区分）。
  **该模式没有真实资金流，不得对外承诺真实交易**；接真实支付改 `LEOMALL_PAY_MOCK=false`
  并配齐 `LEOMALL_WX_MCH_ID/MCH_KEY/KEY_PATH`，`LEOMALL_WX_PAY_NOTIFY_URL` 需为公网 HTTPS 地址。
- 短信/物流仍为演示配置（`application-core.yml`）。
- 应用账号口令（B3）：`MYSQL_APP_PASSWORD` 必填强口令；首次初始化由 `db/init-app-user.sh`
  自动覆盖 SQL 里的开发默认值；已初始化的库执行 `sql/migration/20261208_app_user_password.sql`。
- Redis（H5）：强制 requirepass，`LEOMALL_REDIS_PASSWORD` 必填；`REDIS_URL` 须带口令。
- HTTPS：有域名后建议在 Nginx 前加 certbot（443 + 证书），并把 `PUBLIC_BASE_URL` 改为 https。
- Agent 队列削峰（worker 多进程）默认关闭，单机直跑足够；需要时参考 `agent/docker/docker-compose.yaml`。
- compose 配置已通过本机 `docker compose config` 语法校验，打包脚本已通过 pwsh 语法解析；
  但未在真实云主机上跑过端到端，首次部署按第 4 节清单逐项核对。

## 文件清单

```
deploy/cloud/
├── docker-compose.yml      编排：mysql8 + backend + agent + nginx（+可选 redis）
├── .env.example            环境变量模板（复制为 .env 填写）
├── nginx/leomall.conf      入口路由与反代
├── leomall/Dockerfile      后端镜像（temurin 8-jre，jar 由打包脚本放入）
├── db/conf.d/my.cnf        MySQL 内存调优
├── util/package.ps1        开发机一键打包组装
├── util/dev.ps1            本地 Docker 编排快捷入口（起/停/状态/日志/重建）
└── package/                打包产物（git 忽略），整目录上传服务器
```