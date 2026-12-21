# gitleaks 全历史密钥审计报告（2026-12-21）

> 企业级实施方案 A3-1 执行记录。扫描方式：`gitleaks detect --source <repo> --log-opts="--all"`
> （Docker 镜像 `zricethezav/gitleaks:latest`，只读挂载仓库）。
> 本报告**脱敏归档**：只保留凭据类型、位置与处置要求，不保留任何完整密钥值；
> 原始 JSON 报告含密钥明文，不入库、不随包分发。

## 扫描范围与结果

| 项 | 值 |
|---|---|
| 扫描提交数 | 111（全历史，`--all`） |
| 扫描数据量 | ~26.94 MB |
| 耗时 | 21.6s |
| 命中数 | **4 条**（3 个独立凭据，其中 1 个在两个提交中重复出现） |
| 当前 HEAD | **干净**——命中值均已在后续提交中替换为 env 占位（`3f7264a` 云存储凭据收口、wx 凭据 env 化） |

## 命中明细（脱敏）

| # | 规则 | 文件 | 提交 | 日期 | 行 | 凭据类型 | 特征（仅前缀+长度） |
|---|---|---|---|---|---|---|---|
| 1 | generic-api-key | `server/leomall-core/src/main/resources/application-core.yml` | `d44d5a79` | 2026-11-23 | 5 | **微信小程序 app-secret**（`leomall.wx.app-secret`） | `e040…`，32 位 |
| 2 | generic-api-key | 同上 | `c1c6470d` | 2026-11-23 | 5 | 同 #1（同一值重复入库） | 同上 |
| 3 | generic-api-key | 同上 | `d44d5a79` | 2026-11-23 | 104 | **腾讯云 COS secretId**（`storage.tencent.secretId`） | `AKID…`，36 位 |
| 4 | generic-api-key | 同上 | `d44d5a79` | 2026-11-23 | 105 | **腾讯云 COS secretKey**（`storage.tencent.secretKey`） | `Xqtg…`，32 位 |

## 处置结论（2026-12-21 复核更新：均为上游开源演示值，无需轮换）

经溯源与用途核实，**三个命中值都不是本项目/用户自有凭据**：

1. **来源**：`git log -S` 追溯确认，三个值全部在**仓库初始化提交**（`d44d5a7`/`c1c6470`
   「初始化 LeoMall 独立仓库」）随 litemall 上游代码一次性带入，并在安全审计提交
   （`de37acb`/`3823cbb`）中移除——不是用户后续写入的真实凭据。
2. **微信 app-id/app-secret**：`wxa5b486c6b918ecfb` + `e040…` 与 litemall 官方文档
   「微信登录配置」示例值**逐字一致**（https://linlinjava.gitbook.io/litemall/project ），
   是上游公开演示值。用途仅为微信小程序登录 `jscode2session`
   （`WxConfig` → `WxAuthController.getSessionInfo`）；当前内测走账号密码登录 + pay-mock，
   `app-secret` 默认空（env 注入），**不需要该密钥**。将来接真实微信登录时用自有小程序凭据。
3. **腾讯云 COS secretId/secretKey**：同为初始化带入的上游演示配置。用途是
   `storage.tencent` 对象存储提供商；当前 `storage.active=local`（默认），
   且云存储演进路线是阿里云 OSS（方案 S2），**tencent 提供商不在路径上，不需要该密钥**。

**因此无平台侧轮换动作**。残留风险仅限「上游演示值恰好是他人真实凭据」的极小概率情形，
属上游问题而非本项目泄露；风险登记备注即可。CI 的 gitleaks 增量门禁继续防止**新的真实凭据**入库。

补充说明：
- **是否重写 git 历史（filter-repo）为可选加固项**，会改变全部提交哈希、需所有协作者重新克隆；
  命中值既为公开演示值，内测单人仓库建议不做，风险登记备注即可。
- CI 已有 gitleaks **增量**门禁（`.github/workflows/main.yml` secrets-scan job），防新增凭据入库；
  本审计为一次性全历史动作，建议每次大版本发布前复扫一次。
- 复扫命令（开发机，Docker）：
  ```powershell
  docker run --rm -v "<仓库绝对路径>:/repo:ro" zricethezav/gitleaks:latest `
    detect --source /repo --log-opts="--all" --no-banner
  ```

## 结论

代码侧无待修项（HEAD 已收口）；命中值均为上游公开演示值，**无平台侧轮换动作**。
本审计闭环；后续每次大版本发布前复扫一次，CI 增量门禁常态化。