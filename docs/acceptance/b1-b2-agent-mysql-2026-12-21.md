# B1/B2 验收记录：Agent 数据面切 MySQL + 商品快照导出自动化（2026-12-21）

> 对应实施方案 B1（D1，缺口 N4）与 B2（D2 剩余 half）。用户拍板「开始」后执行。
> 原则：先读码核实再改动；所有结论附验证证据。

## 1. 读码核实的现状（改动前）

| 事实 | 证据 |
|---|---|
| 引擎代码已就绪，缺驱动与接线 | `repositories.py:create_engine` 非 sqlite 分支已带 pool_pre_ping/recycle/size；`pyproject.toml` 只有 aiosqlite |
| compose agent/agent-worker 无 DATABASE_URL | `deploy/cloud/docker-compose.yml` 两服务 environment 段（改前） |
| 建表走 create_all，无迁移 | `bootstrap_schema` 直接 `Base.metadata.create_all`；tables.py 注释自认教学工程 |
| 导出脚本**已含原子写与空结果保护** | `export_leomall_catalog.py:227-244`（tmp+replace；空目录不覆盖）——方案中「补 6 行原子写」一项读码后确认无需改 |
| 服务器存量会话 8 行 | agent-data/leomall.db：2 sessions / 4 messages / 2 events / 2 states |

## 2. 代码改动清单

| 文件 | 改动 |
|---|---|
| `agent/pyproject.toml` + `uv.lock` | 新增 `asyncmy>=0.2.9`（实锁 0.3.0）、`alembic>=1.13`（实锁 1.20.1） |
| `agent/alembic.ini` + `agent/migrations/` | Alembic 基线：env.py 异步引擎、URL 与运行时同源（DATABASE_URL）；首版迁移 `0001_initial` 与 tables.py 逐列对齐（7 表） |
| `agent/app/infrastructure/settings.py` | 新增 `db_bootstrap`（DB_BOOTSTRAP，默认 1=dev create_all；0=生产只校验） |
| `agent/app/infrastructure/persistence/sql/repositories.py` | `bootstrap_schema(engine, *, bootstrap=True)`：False 时只校验表齐全，缺表抛错提示 alembic upgrade head，**不做任何 DDL** |
| `agent/app/composition.py` | startup 透传 `settings.db_bootstrap` |
| `agent/Dockerfile` | 运行阶段 COPY alembic.ini / migrations / scripts（容器内可执行迁移与运维脚本） |
| `agent/scripts/migrate_sqlite_to_mysql.py` | 一次性迁移：外键序逐表、显式保留自增 id、INSERT IGNORE 幂等、逐表行数比对 |
| `agent/tests/test_b1_mysql_bootstrap.py` | 5 个新测试：只校验模式缺表报错/不顺手建表/齐全通过 + DB_BOOTSTRAP 解析 |
| `deploy/cloud/docker-compose.yml` | mysql 增 `MYSQL_AGENT_PASSWORD:?`；agent/worker 增 `DATABASE_URL`（mysql+asyncmy，独立 schema）+ `DB_BOOTSTRAP=0` + depends_on mysql healthy；**新增 qdrant 服务（queue profile，v1.19.0 与 client 对齐）+ qdrant-data 卷**；agent/worker 增 QDRANT_URL |
| `deploy/cloud/db/init-agent-db.sh` | 首次初始化模板（部署名 zz-init-agent-db.sh）：建 leomall_agent schema + 最小权限账号（DML + Alembic DDL，无跨库/GRANT） |
| `sql/migration/20261221_agent_db.sql` | 已初始化数据卷的手工建库脚本（服务器实际走此路径） |
| `deploy/cloud/.env.example` / `agent/.env.example` | MYSQL_AGENT_PASSWORD / DATABASE_URL / DB_BOOTSTRAP / QDRANT_URL 文档化 |
| `deploy/cloud/util/export-catalog.sh` + `mysql-cli.sh` | B2：宿主机 cron 包装（宿主机无 mysql CLI，经 docker exec 借容器客户端）；脚本本身零改动 |

### 关键决策：Qdrant 服务端（读码后新增的必要改动）

queue 双进程首拉时 agent 重启循环，根因：**API 与 worker 共享同一本地嵌入式 Qdrant 目录，
存储锁互斥**（`async_qdrant_local.py:159`）。Dockerfile 注释本就写明「向量库走 QDRANT_URL 指向
qdrant 服务」——按设计补 qdrant 服务（queue profile 随附，不暴露端口）。
兜底：未配 QDRANT_URL 时 API 用本地嵌入式、worker 默认走 qdrant 服务，互不冲突。

## 3. 本地验证（Windows + Docker Desktop 一次性 mysql:8.0）

| 项 | 结果 |
|---|---|
| agent 全量测试 | **348 passed, 2 skipped**（含 5 个新 B1 测试） |
| alembic upgrade head（SQLite） | ✓；`alembic check` → No new upgrade operations detected |
| alembic upgrade head（MySQL 8） | ✓；`alembic check` 零差异（迁移与 metadata 逐列对齐） |
| SQLite→MySQL 迁移 | 7 表各 1 行全部 OK；**重跑 0 新插入**（幂等） |
| 双进程并发写 45s | api 275 成功/148 冲突，worker 257 成功/164 冲突，844 轮独立会话写入，**异常 0**；共享会话最终 version=532 == 两进程成功 save 之和（乐观锁无丢失更新） |

## 4. 服务器部署（SSH leomall-ecs，/opt/leomall）

1. 备份 compose/.env/agent/app → `/root/pre-b1-20261221/`。
2. 部署包解包；.env 注入自动生成的 `MYSQL_AGENT_PASSWORD`（openssl rand -hex 24）+ `QUEUE_ENABLED=1` + `REDIS_URL` + `QDRANT_URL=http://qdrant:6333`。
3. 建库建账号（迁移脚本路径）：`SHOW GRANTS` 确认仅 `leomall_agent.*` 的 SELECT/INSERT/UPDATE/DELETE/CREATE/DROP/REFERENCES/INDEX/ALTER。
4. `docker compose build agent`（asyncmy/alembic 经 aliyun 镜像入镜像）。
5. 容器内 `alembic upgrade head`：alembic_version=0001_initial，7 表齐全。
6. 容器内迁移 SQLite 存量：**2/4/2/2 行与源库完全一致**。
7. `--profile queue up -d qdrant agent agent-worker`：agent **healthy**；
   日志「持久化形态：mysql」「数据库表结构校验通过（mysql，DB_BOOTSTRAP=0 只读校验）」——**生产启动无 create_all** ✓；worker 同样校验通过。
8. **重启后会话恢复**：2 个迁移会话 state（2761 字符）+ turns + meta 全部可读 ✓。

### 双进程 30min soak（方案 D1 验收口径）——通过

11:53–12:23 在 agent 容器内 `SMOKE_SECONDS=1800` 双进程并发写（独立会话 touch+append_turn、
共享会话乐观锁 save、偏好 append），结果：

| 进程 | 乐观锁成功 | 版本冲突（预期） | 独立会话写入 | 异常 |
|---|---|---|---|---|
| api | 20183 | 16206 | 36389 轮 | **0** |
| worker | 20627 | 15754 | 36381 轮 | **0** |

- **72770 轮写入零异常、零 `database is locked`**（SQLite 单写者瓶颈已消除）。
- 乐观锁不变量复核：soak 期间清理脚本误在收尾窗口删过共享行导致计数重置，
  随后**干净复验 60s**：api 717 + worker 683 = 1400 次成功，共享会话 version 增量
  1978 − 578（残留初值）= 1400，**精确一致，无丢失更新**；本地 45s 测试亦曾 532==532。
- 冒烟数据已全部清理，库恢复迁移原貌（2 sessions / 4 messages / 2 states）；
  服务器与容器内临时脚本已删除。

## 5. B2：快照导出 cron

- 宿主机无 mysql CLI → `util/mysql-cli.sh` 桥接 `docker exec -i leomall-mysql mysql`；
  导出用应用账号 leomall（只读 SELECT），输出指向共享卷 `agent-data/leomall_catalog.json`。
- 手工试跑：**[OK] 238 个在售商品（16 类目，25 热卖）**，原子写生效（脚本既有能力）。
- crontab：`*/5 * * * * /opt/leomall/util/export-catalog.sh >> /opt/leomall/agent-data/export.log 2>&1`（幂等安装）。
- 收敛口径：改价 ≤5min（导出周期）+ ≤300s（agent 热加载周期）；空结果保留旧快照（既有保护）。
- **闭环证据**：cron 11:55 自动导出（export.log [OK] 238 件）→ agent 11:57:47
  「商品快照定时热加载完成：238 件」——导出→热加载全链路无需重启、无需人工。
- 索引同步：版本指纹变化触发同步；13:13 用户更新 key 后已实测「向量索引同步完成：238 个商品（dim=1024）」，全链路无降级。

## 6. 发现的既有问题（非 B1 引入）——已闭环

**服务器 dashscope LLM_API_KEY 曾无效**：直接 curl `/v1/embeddings` 返回 401
`invalid_api_key`。影响曾为：向量索引同步失败降级关键词召回；`LOCAL_FALLBACK=0` 下
真实 LLM 导购调用同样会 401。与 B1 无关（此前本地嵌入式索引为 12-17 建好，
指纹未变不触发重建，故问题一直潜伏）。

**处置（2026-12-21 13:13，用户自行更新 key 并重建容器）**：
- embedding 直测 **200**；
- agent 日志「**向量索引同步完成：238 个商品（变更 238，删除 0，dim=1024）**」——
  向量召回恢复，不再降级；worker 无错误。
- .env 安全口径核实：`/opt/leomall/.env` 权限 600 root-only；根与 agent 双 .gitignore
  忽略、从未被 git 跟踪；nginx 不服务该路径。

## 7. 遗留与后续

- CI agent job `uv sync --frozen` 自动覆盖新锁文件；**已新增 Alembic 一致性门禁**
  （SQLite 上 upgrade head 后 `alembic check` 必须零差异）。后续表结构变更流程：
  改 tables.py → `alembic revision --autogenerate` → 评审 → 容器内 `alembic upgrade head`。
- 服务器 /tmp 部署脚本与冒烟数据已清理；`/root/b1-soak.log` 与 `/root/pre-b1-20261221/`
  备份保留备查。