# CI 门禁增强落地记录（2026-12-21，方案 C2）

## 已落地（`.github/workflows/main.yml`）

| 变更 | 说明 |
|---|---|
| `schedule: '0 18 * * *'` + `workflow_dispatch` | UTC 18:00 = 北京 02:00 nightly；支持手动触发 |
| `integration` job | 仅 schedule/手动触发；`mvn -B -ntp -Pintegration verify`（Testcontainers，runner 自带 Docker），不拖慢 push/PR |
| `security-scan` job | Trivy fs 扫依赖 CVE（HIGH/CRITICAL，exit-code 1）+ admin/h5 `npm ci` 后 `npm audit --audit-level=high` |

原有四 job（backend/frontend/agent/secrets-scan）不变；YAML 已通过语法解析校验。

## 本地验证（nightly 同款命令）

`mvn -B -ntp -Pintegration verify` 于开发机全模块执行：**BUILD SUCCESS，1:03 min**。

| 模块 | 单元 | 集成 |
|---|---|---|
| leomall-db | 5 | 2（DbTest/DbConfigTest，Testcontainers 下通过） |
| leomall-core | 38 | — |
| leomall-wx-api | 4 | 7（T4 资损回归） |
| leomall-admin-api | 9 | — |
| 合计 | **56 全绿** | **9 全绿** |

## security-scan 口径与现状（2026-12-21 当日更新）

**端点问题与对策**：npm 10 的 audit quick 端点已退役（间歇 400「Invalid package tree」/ECONNRESET）。
CI security-scan job 已升 **node 22 + npm 11**（bulk 端点）；本机复核改在服务器 node:22 容器内执行（网络稳定）。

**门禁口径（最终）**：
- 阻断：`npm audit --omit=dev --audit-level=high`（**生产依赖面**——真正随产物分发的代码）+ Trivy HIGH/CRITICAL；
- 报告不阻断：全量 `npm audit`（含 devDependencies，`continue-on-error`），dev 链漏洞进整改 backlog 而非拦发布。
- 理由：vite/esbuild/postcss/braces 等均为**构建期 dev-server/工具链**漏洞，生产产物是 nginx 托管的静态文件，
  dev-server 不上公网，风险面与运行期依赖不同，企业惯例分开治理。

**漏洞清单（服务器端 npm 11 可靠审计）**：

| 端 | 全量 | 生产面（--omit=dev） | 明细 |
|---|---|---|---|
| admin | 15（8 mod / 6 high / 1 critical） | 3（2 mod / 1 high） | 生产面：vue-i18n 9.14.2（high，原型污染+XSS）、echarts 5.5.1（mod，XSS）、@intlify/core-base（mod）；dev 面：vite 5.4.x（critical，dev-server 漏洞链）、esbuild、postcss、braces/micromatch（svg-baker 链）、decode-uri-component |
| h5 | 2（1 mod / 1 critical） | **0** | critical 同为 vite dev-server 链 |

**已执行修复**：
1. ✅ **xlsx 0.18.5 → SheetJS 官方 CDN 0.20.3 tarball**（用户拍板）：`admin/package.json` 已指向
   `https://cdn.sheetjs.com/xlsx-0.20.3/xlsx-0.20.3.tgz`，`npm run build` 通过（Export2Excel 正常打包），
   xlsx 相关 high/critical 消除（全量 16→15）。
2. `npm audit fix`（semver 内安全修复）+ 重建验证——结果见下方补记。

**整改 backlog（待决策/排期）**：
- vue-i18n：若 `npm audit fix` 未清掉 high，需升 >11.4.13（major，Vue3 兼容但需回归 i18n 功能）；
- echarts 6.1.0（major，图表 API 有变更）——moderate，可排期；
- vite/dev 链：升 vite 补丁版或 major（5→6/7），仅影响开发体验与 CI 构建环境，生产无暴露面；
  内测期可书面豁免（风险登记），对外前完成。
- Trivy 首跑会报上述同批 CVE（含 dev），阻断至整改或豁免清单（.trivyignore）建立。

### 补记：npm audit fix 尝试与回滚（2026-12-21）

在服务器 node:22 + npm 11 容器内执行 `npm audit fix --package-lock-only`：
- 变更：vue-i18n/@intlify 9.14.4→9.14.5、source-map-resolve 0.5.3→0.5.0；
- 结果**恶化**：生产面 3（2mod/1high）→ 5（1mod/4high）——9.14.5 仍在公告区间
  （7.0.0–11.4.13）内且命中更多公告，source-map-resolve 被降级。
- **决策：回滚该 fix**，本地 lockfile 保持 xlsx 0.20.3 + vue-i18n 9.14.4 原状（构建已验证）。
- 教训：`npm audit fix` 的 semver 内升级不保证净收益，必须复核前后计数；
  vue-i18n 的 high 只有 **major 升级（>11.4.13）** 一条路，列为待决策项。

**当前门禁预期**：~~h5 生产面 0 漏洞（绿）；admin 生产面 vue-i18n high 未清（红，待 major 升级决策）~~
→ **已被下文「都升级」取代：两端全量与生产面均 0 漏洞，门禁全绿。**

## 「都升级」执行记录（2026-12-21，用户拍板全部剩余依赖升级）

### 升级清单与选型依据（均先读码核实破坏性面）

| 依赖 | 旧 → 新 | 依据 |
|---|---|---|
| vue-i18n（admin 运行期） | 9.14.4 → **11.5.2** | 稳定线最新（v12 仍 alpha）；代码全部 `$t()`/`$i18n.locale`/`$i18n.messages`，无 `$tc`，v11 legacy 模式兼容（node 实测 `createI18n({legacy:true})` 的 messages/locale 正常）；仅输出 legacy 弃用提示，Composition API 迁移列为后续项 |
| echarts（admin 运行期） | 5.5.1 → **6.1.0** | 5 个图表视图仅用 init/setOption/resize，无废弃选项 |
| vite（admin+h5 dev） | 5.4.x → **7.3.8** | 不追 8.x（太新）；7.x 要求 node ≥20.19，CI frontend job 同步 node 18→22，admin engines 改 >=20.19 |
| @vitejs/plugin-vue | 5.2.1 → **6.1.2** | peer 支持 vite 5–8 |
| postcss（admin 直接） | ^8.4.49 → **^8.5.35** | 修复 <=8.5.22 公告 |
| **vite-plugin-svg-icons → 本地插件** | 2.0.1（2022 停更）→ `admin/plugins/svg-sprite.js` | svg-baker 深耦合 svgo2(CJS)/css-select 旧链，强制 overrides 必坏；本地插件直连 svgo 4，**契约不变**（virtual:svg-icons-register、icon-[name]、去 fill/fill-rule），SvgIcon 组件零改动，保留 dev watch |
| svgo（admin 直接） | — → **4.1.0** | 本地插件使用 |
| css-select / css-what（overrides） | 6.0.0/7.0.0 → **7.0.0/8.1.0** | svgo 4 仍经 css-select 6 拉 css-what 7（<8.1.0 漏洞区间）；overrides 后 **sprite 产物 39 symbol 逐字节一致**（SHA256 比对），零渲染影响 |

### 构建期修复

- vite 7 sass modern API 不再从项目根解析 `@import "src/..."`：`Layout.vue:51` 改 `@import "@/styles/mixin.scss"`（全仓仅此一处）。

### 最终审计（服务器 node:22 + npm@11，官方 registry，--package-lock-only）

| 维度 | 升级前 | 升级后 |
|---|---|---|
| admin 全量 | 15（8mod/6high/1crit） | **0** |
| admin 生产面 | 3（1high/2mod） | **0** |
| h5 全量 | 2（1crit/1mod） | **0** |
| h5 生产面 | 0 | **0** |

构建验证：admin `vite build` ✓（39 svg symbol 完整）；h5 `vite build` ✓（5.8s）。本机 node v22.23.2 与 CI node 22 一致。

### 待人工目检（API 契约已验证，部署前建议过一遍）

- admin 语言切换（LocaleChanger 读 `$i18n.messages`，node 层已验证 API 存在）；
- dashboard/统计页 echarts 6 图表渲染与主题色；
- 侧栏/面包屑 svg 图标显示（产物已逐字节比对，风险极低）。

### 遗留（无安全阻断）

- vue-i18n legacy 模式弃用提示：后续迭代迁移 Composition API（`legacy:false` + `useI18n`）。
- sass `@import` 弃用警告（Dart Sass 3.0 将移除）：后续迁移 `@use`，h5 已是 modern-compiler + @use 模式可参照。