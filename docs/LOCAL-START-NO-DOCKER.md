# LeoMall 本地启动分析（不使用 Docker）

> 环境：Windows + PowerShell 7，项目根目录 `C:\Users\LIU\Desktop\LYCHome\LeoMall`
> 本文所有结论均在本机 **2026-12-04** 实测通过（启动 → 接口验证 → 停止）。

---

## 一、结论：需要几个进程

| 进程 | 端口 | 是否必需 | 说明 |
|---|---|---|---|
| MySQL 8 | 3306 | **必需** | 后端唯一强依赖；Redis / Kafka 默认关闭 |
| 后端 Spring Boot（`leomall-all`） | 8080 | **必需** | 同时提供 `/leomall/admin/**` 与 `/leomall/wx/**` |
| 管理后台 `admin`（Vite） | 9527 | 按需 | 通过 devServer 代理 `/leomall/admin` → 8080 |
| 用户端 `h5`（Vite） | 6255 | 按需 | 通过 devServer 代理 `/leomall/wx` → 8080 |
| 智能导购 Agent（FastAPI） | 8000 | 可选 | 不启动则导购聊天不可用，其余功能不受影响 |

最小可用组合：**MySQL + 后端 + 其中一个前端**。四个进程互相独立，没有 Docker 网络、容器名、compose 依赖。

---

## 二、事实提取：本机现状实测

| 检查项 | 实测结果 | 结论 |
|---|---|---|
| JDK | 17.0.12（`java -version`） | 满足 Boot 3.4.5 要求 |
| Maven | 3.9.4（`D:\maven\apache-maven-3.9.4`） | 可用 |
| Node / npm | v22.23.2 / 10.9.8 | 满足 Vite 5 要求（**不再需要** `NODE_OPTIONS=--openssl-legacy-provider`） |
| Python | 3.13.18；`uv 0.11.21`；`agent/.python-version` = 3.11 | Agent 由 uv 自动使用 3.11，无需手工装 3.11 |
| MySQL | 服务 `MySQL` 运行中（Automatic），8.0.34，3306 可连 | 无需再启动 |
| 数据库 `leomall` | 存在，39 张表（与 `sql/leomall_table.sql` 的 39 个 CREATE TABLE 一致） | 已初始化 |
| 种子数据 | 商品 239 条（在售 238）、订单 1 条 | 与 Agent 目录 238 件在售一致 |
| 数据库账号 | `leomall` / `123456` 可登录（`leomall@%`） | 与 `application-db.yml` 默认值一致 |
| 后端环境变量 | `LEOMALL_JWT_SECRET`（48 字符）、`LEOMALL_AGENT_INTERNAL_TOKEN`（64 字符）已在 **用户级** 环境变量设置 | 新开终端也生效 |
| Agent 令牌一致性 | `agent/.env` 的 `INTERNAL_API_TOKEN` 与后端变量**完全一致** | 导购链路可通 |
| `SERVER__PORT` | 未设置 | 不会覆盖 8080 |
| 后端产物 | `server/leomall-all/target/leomall-all-0.1.0-exec.jar`（约 96 MB，已构建） | 可直接 `java -jar` |
| 前端依赖 | `admin/`、`h5/` 的 `node_modules` 已安装，vite 5.4.21 | 可跳过 `npm install` |
| 端口占用 | 8080 / 9527 / 6255 / 8000 启动前均空闲；6379 有 Redis 但**不需要** | — |

---

## 三、启动链路的原理（为什么这样配）

1. **后端是一个聚合 jar**：`leomall-all` 把 `core / db / wx-api / admin-api` 四个模块打成一个可执行 jar，`spring.profiles.active = db, core, admin, wx` 一次拉起全部能力，不存在“分别启动 admin 服务和 wx 服务”的步骤。
2. **JWT 密钥是硬性启动条件**：`JwtSecretInitializer` 读取 `leomall.jwt-secret`，回退 `LEOMALL_JWT_SECRET`，长度 < 32 直接抛 `IllegalStateException` 拒绝启动。所以环境变量必须在**启动该进程的终端**里可见。
3. **数据库连接全部可被环境变量覆盖**：默认 `jdbc:mysql://localhost:3306/leomall` + `leomall/123456`，本机正好命中默认值，因此不设 `LEOMALL_MYSQL_*` 也能起。
4. **CORS 默认关闭**（`leomall.cors.allowed-origins` 为空）。前端开发之所以不 403，是因为两个 `vite.config` 都把 `/leomall/**` 反向代理到 `localhost:8080`，并在 `proxyReq` 里主动删除浏览器 `Origin` 头——请求在后端看来是同源。**绕过 Vite 代理直连 8080 会失败**，这是最常见的“本地跑不起来”的误判。
5. **Redis / Kafka 默认不参与**：`LEOMALL_REDIS_ENABLED=false`、`LEOMALL_SECKILL_ENABLED=false`，验证码、登录锁定、下单去重等都是单实例内存实现。本机 6379 虽有 Redis，但不是启动前置。
6. **工作目录决定运行目录**：日志走 `logback-spring.xml` 的相对路径 `logs/`，本地上传走 `storage.active=local` 的相对路径 `storage/`。因此**必须在项目根目录启动 jar**，否则会在 `server/` 下生成第二套 `logs/`、`storage/`。
7. **前端是 Vue3 + Vite5**（`package.json` 已写明），`vite.config` 固定端口 9527 / 6255，`base: './'`、路由 hash 模式，所以 `http://localhost:9527/` 直接可用，不需要额外路径。

---

## 四、启动步骤（可直接复制）

### 0. 打开一个 PowerShell，切到项目根目录

```powershell
Set-Location 'C:\Users\LIU\Desktop\LYCHome\LeoMall'
```

### 1. 数据库（本机已就绪，可跳过）

确认服务与库：

```powershell
Get-Service MySQL
& 'D:\datasql\mysql-8.0.34-winx64\bin\mysql.exe' --host=127.0.0.1 --user=leomall --password=123456 --database=leomall -e "select count(*) from leomall_goods;"
```

只有**全新机器**才需要初始化，且必须用 `root` 执行（`leomall` 账号只有 DML 权限，没有 CREATE/DROP）：

```powershell
$mysql = 'D:\datasql\mysql-8.0.34-winx64\bin\mysql.exe'
& $mysql --user=root --password=<root口令> --default-character-set=utf8mb4 -e "source C:/Users/LIU/Desktop/LYCHome/LeoMall/sql/leomall_schema.sql"
& $mysql --user=root --password=<root口令> --default-character-set=utf8mb4 --database=leomall -e "source C:/Users/LIU/Desktop/LYCHome/LeoMall/sql/leomall_table.sql"
& $mysql --user=root --password=<root口令> --default-character-set=utf8mb4 --database=leomall -e "source C:/Users/LIU/Desktop/LYCHome/LeoMall/sql/leomall_data.sql"
```

> ⚠️ `leomall_schema.sql` 第一行是 `drop database if exists leomall;`，**重跑等于清库**。已有数据时不要执行它，只按需执行 `sql/migration/*.sql`。

### 2. 环境变量（本机用户级已设置，可跳过）

当前值已存在，无需重复设置。换机器或换终端需按下面设置（只在当前窗口生效）：

```powershell
$env:LEOMALL_JWT_SECRET = '<至少32字符的强随机串>'
$env:LEOMALL_AGENT_INTERNAL_TOKEN = '<与 agent/.env 的 INTERNAL_API_TOKEN 完全一致>'
```

写入用户级（新终端长期生效）：

```powershell
[Environment]::SetEnvironmentVariable('LEOMALL_JWT_SECRET', '<值>', 'User')
[Environment]::SetEnvironmentVariable('LEOMALL_AGENT_INTERNAL_TOKEN', '<值>', 'User')
```

### 3. 后端（二选一）

**A. 直接用已构建的 jar（最快，本文实测方式）**

```powershell
Set-Location 'C:\Users\LIU\Desktop\LYCHome\LeoMall'   # 必须在根目录
java -jar server\leomall-all\target\leomall-all-0.1.0-exec.jar --server.port=8080
```

**B. 改完代码后重新构建**

```powershell
Set-Location 'C:\Users\LIU\Desktop\LYCHome\LeoMall'
mvn -f server/pom.xml clean package -DskipTests
java -jar server\leomall-all\target\leomall-all-0.1.0-exec.jar --server.port=8080
```

需要热重启时加 profile：`mvn -f server/pom.xml -Pdevtools clean package -DskipTests`。

IDE 方式：把 `server/pom.xml` 作为 Maven 工程导入，运行 `com.leomall.Application`（`server/leomall-all` 模块），工作目录同样设为项目根目录。

**启动成功的标志**：日志出现
`The following 4 profiles are active: "db", "core", "admin", "wx"` 与 `Started Application in x seconds`，约 9 秒。

### 4. 管理后台 admin（端口 9527）

新开一个 PowerShell：

```powershell
Set-Location 'C:\Users\LIU\Desktop\LYCHome\LeoMall\admin'
npm run dev
```

首次/依赖变动时才需要 `npm install`。启动后访问 **http://localhost:9527/**。
登录账号 `admin123` / `admin123`（种子口令），**首次登录会被强制要求改密**；登录页带图形验证码。

### 5. 用户端 h5（端口 6255）

再开一个 PowerShell：

```powershell
Set-Location 'C:\Users\LIU\Desktop\LYCHome\LeoMall\h5'
npm run dev
```

访问 **http://localhost:6255/**。演示账号 `user123` / `123456`（已用 BCrypt 校验过库中哈希）。

### 6. 智能导购 Agent（可选，端口 8000）

```powershell
Set-Location 'C:\Users\LIU\Desktop\LYCHome\LeoMall\agent'
uv run uvicorn app.presentation.server:app --host 127.0.0.1 --port 8000
```

- 冷启动约 **30 秒**（导入 AgentScope + 加载 238 件商品目录），期间 8000 端口未监听属正常。
- 默认 `LOCAL_FALLBACK=1`，走本地确定性推荐；要接真实大模型需同时注入 `LLM_API_KEY` 并设 `LOCAL_FALLBACK=0`。
- 健康检查：`http://127.0.0.1:8000/health` → `{"status":"ok","database":"sqlite","redis":"disabled"}`。

---

## 五、验证清单（本文实测结果）

| 验证项 | 地址 | 预期 |
|---|---|---|
| 后端存活 | `http://localhost:8080/leomall/wx/index/index` | `{"errno":0,"data":"hello world, this is wx service","errmsg":"成功"}`（实测 200） |
| 管理端页面 | `http://localhost:9527/` | 200，页面 465 字节入口 HTML |
| 管理端代理 | `http://localhost:9527/leomall/admin/auth/captcha` | 200，返回 base64 验证码（说明 Vite→8080 代理通） |
| H5 页面 | `http://localhost:6255/` | 200 |
| H5 代理 | `http://localhost:6255/leomall/wx/index/index` | 200，同上 JSON |
| Agent | `http://127.0.0.1:8000/health` | `status: ok` |
| Swagger（可选） | `http://localhost:8080/swagger-ui.html` | 默认 `SWAGGER_ENABLED=true` 时可用 |

> 注意：Vite 只监听 `localhost`（IPv6 `::1`）。用 `127.0.0.1:9527` / `127.0.0.1:6255` 访问会被拒绝，**请统一用 `localhost`**。

---

## 六、与 README 不一致的地方（以代码为准）

| README 写法 | 实际代码 | 影响 |
|---|---|---|
| 前端 “Vue2 + vue-cli 3（webpack4），Vant2 / Element UI 2.x” | `admin`、`h5` 均为 **Vue3 + Vite5 + Element Plus / Vant4** | README 技术栈段已过时 |
| “Node 18+ 运行 webpack4 需 `NODE_OPTIONS=--openssl-legacy-provider`” | 已是 Vite5，**不需要**该变量 | 设了也无害，但没必要 |
| Agent 启动写 `uv run uvicorn app.presentation.server:app ...` | 代码里两种都支持（另含 `uv run python -m app.presentation.server`） | 均可 |

---

## 七、常见问题清单（按出现频率）

1. **后端启动报 “JWT 密钥未配置或长度不足 32 字符”**
   原因：启动终端看不到 `LEOMALL_JWT_SECRET`。解决：在当前窗口重新 `$env:LEOMALL_JWT_SECRET='...'`，或用用户级设置后**新开终端**（`[Environment]::GetEnvironmentVariable('LEOMALL_JWT_SECRET','User')` 可自查）。

2. **导购聊天报 502/401，日志 `Agent 返回 HTTP 401 {"detail":"内部 token 无效"}`**
   原因：Java 的 `LEOMALL_AGENT_INTERNAL_TOKEN` 与 `agent/.env` 的 `INTERNAL_API_TOKEN` 不一致（`logs/error.log` 里 2026-12-02 就是这个问题）。本机现已一致。解决：两侧改成同一 64 位串，重启两个进程。

3. **前端请求 403 / 跨域被拒**
   原因：没走 Vite 代理，直接请求 `localhost:8080`，或浏览器 `Origin` 未被剥离；后端 `leomall.cors.allowed-origins` 默认空 = 不开放任何跨域。解决：从 `localhost:9527` / `localhost:6255` 访问；确需直连再设 `LEOMALL_CORS_ALLOWED_ORIGINS`（逗号分隔，需精确含协议+端口）。

4. **`localhost` 能开、`127.0.0.1` 打不开**
   原因：Vite 5 默认绑定 `localhost`（解析到 `::1`）。解决：用 `localhost`；要让手机/局域网访问，`npm run dev -- --host 0.0.0.0`（代理仍会剥离 Origin，不会触发 CORS）。

5. **在 `server/` 目录启动后端，出现两套运行目录**
   原因：`logs/`、`storage` 是相对工作目录的。解决：始终在项目根目录执行 `java -jar ...`，并清理 `server/logs`、`server/storage` 里误生成的目录。

6. **8080 起不来但日志无报错**
   先查 `$env:SERVER__PORT` 是否被外部环境覆盖（Boot 会把 `SERVER__PORT` 映射到 `server.port`）。解决：`Remove-Item Env:SERVER__PORT` 或用 `--server.port=8080` 显式覆盖。

7. **管理端登录一直提示验证码错误 / 账号被锁**
   原因：验证码存在会话里，未带 Cookie 或换了实例；同一账号 15 分钟内连续失败 5 次会锁 15 分钟。解决：保持浏览器 Cookie，等锁定期结束或换账号；单实例内存态重启后端即清零。

8. **管理端登录成功，但所有业务接口都返回“当前账号仍在使用初始密码，请先修改密码后再使用管理端”**
   原因：`AdminPasswordChangeRequiredInterceptor` 检测到库中密码仍是初始口令 `admin123`（返回体是业务错误码，不是 403）。解决：先调改密接口/按前端引导改密（≥6 位），改完清掉会话标记才放行。

9. **用 `leomall` 账号执行 `leomall_table.sql` 报 `CREATE TABLE ... denied`**
   原因：应用账号只有 DML + 有限权限（P2-12 最小权限）。解决：建表/迁移用 `root` 执行，应用仍用 `leomall` 连接。

10. **`npm run dev` 报 `vite: command not found` / 模块缺失**
    原因：`node_modules` 不完整（换机器、`package.json` 变更）。解决：在 `admin` / `h5` 各自执行 `npm install`（无需 `--legacy-peer-deps`，两包均无 Vue2 遗留冲突）。

11. **Agent 8000 端口迟迟不通**
    正常现象：冷启动约 30 秒。用 `logs` 里 `Application startup complete` / `Uvicorn running on ...` 判断，而不是 20 秒内探活失败就重启。

12. **改了后端代码但行为没变**
    你启动的是 `target/*-exec.jar`（旧产物）。解决：重新 `mvn -f server/pom.xml clean package -DskipTests`，或用 IDE 跑 `Application` 主类。

---

## 八、停止与清理

各窗口 `Ctrl+C` 即可。若在后台/隐藏窗口启动，按端口反查进程：

```powershell
foreach ($port in 8080,9527,6255,8000) {
  $conn = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
  if ($conn) { Stop-Process -Id $conn.OwningProcess -Force }
}
```

前端 `npm` 会派生子进程，必要时按 PID 树结束：`taskkill /PID <npm的PID> /T /F`。

---

## 九、一句话版（最短路径）

```powershell
Set-Location 'C:\Users\LIU\Desktop\LYCHome\LeoMall'
java -jar server\leomall-all\target\leomall-all-0.1.0-exec.jar --server.port=8080
# 另开窗口
Set-Location 'C:\Users\LIU\Desktop\LYCHome\LeoMall\admin'; npm run dev
# 再开窗口
Set-Location 'C:\Users\LIU\Desktop\LYCHome\LeoMall\h5';    npm run dev
# 需要导购聊天再开窗口（可选）
Set-Location 'C:\Users\LIU\Desktop\LYCHome\LeoMall\agent'; uv run uvicorn app.presentation.server:app --host 127.0.0.1 --port 8000
```

前端：`http://localhost:9527`（admin，`admin123/admin123`，首次登录改密）、`http://localhost:6255`（h5，`user123/123456`）。
