# 代码评审：管理员密码策略统一（工作区未提交改动）

> 评审日期：2026-12-08
> 评审模式：**delegation**（open-code-review `ocr delegate` 选文件 + 解析规则，评审由宿主 agent 执行）
> 评审范围：workspace 模式，`HEAD` → 工作区（含未跟踪文件）
> 工具链：ocr v1.14.9 / skill `open-code-review-delegate`
> 约定：本报告只给问题定位、原理分析与修改方案，**未改动任何代码**。行号以当前工作区新文件为准。

---

## 一、概览

| 指标 | 值 |
|---|---|
| total_files | 10 |
| reviewable_files | 7 |
| reviewed | 7 |
| skipped | 0 |
| excluded | 3（`docs/*.md`，`unsupported_ext`） |
| coverage_rate | 7/7 = 100%（可评审范围内） |

**一句话结论**：这轮改动的方向是对的——把「密码长度」从登录端撤掉、统一到写入端，修的是「改成一个登录端不接受的密码把自己锁在门外」的真实死锁；`AdminPasswordPolicy` 收口也干净。但有两个 High：**改密不撤销该账号的其他会话**，以及**初始口令被硬编码进了前端生产包**。

---

## 二、问题清单（按严重度）

| ID | 严重度 | 类别 | 文件 | 行 | 问题 |
|---|---|---|---|---|---|
| H-1 | high | security | `server/.../admin/web/AdminProfileController.java` | 81–96 | 改密只更新当前会话，同账号的其他会话仍有效 |
| H-2 | high | security | `admin/src/utils/password-policy.js` | 10 | 初始口令 `admin123` 被打进前端 bundle |
| M-1 | medium | security | `admin/src/utils/password-policy.js` | 29 | 纯空白口令可通过前端策略 |
| M-2 | medium | security | `server/.../admin/web/AdminAdminController.java` | 86–93 | 建号禁止初始口令后，新账号不再被强制改密 |
| M-3 | medium | bug | `server/.../admin/web/AdminProfileController.java` | 62–71 | 策略校验排在旧密码校验之前，错误文案会误导 |
| M-4 | medium | maintainability | `server/.../admin/web/AdminProfileController.java` | 87–89 | 注释称「Redis 会话」，实际是本地 HttpSession |
| M-5 | medium | bug | `admin/src/views/sys/admin.vue` | 151–160 | 建号表单对「空密码」给出两套互相冲突的文案 |
| M-6 | medium | test | `server/.../admin/security/AdminPasswordPolicy.java` | 62–76 | 新增策略方法零单测覆盖 |
| L-1 | low | documentation | `server/.../admin/security/AdminPasswordPolicy.java` | 29–30 | 「新密码」文案用于建号场景，语境不符 |
| L-2 | low | maintainability | `admin/src/views/sys/admin.vue` | 43 / 151–160 | 编辑态隐藏密码，但 `rules` 仍保留 required |
| L-3 | low | maintainability | `server/.../admin/security/AdminPasswordPolicy.java` | 62–64 | 用 UTF-16 长度代表「位」，中文 1 字算 1 位 |
| L-4 | low | other | `server/.../admin/web/AdminProfileController.java` | 62–71 | 允许「新密码 = 旧密码」的空操作改密 |

---

## 三、High 详细分析

### H-1 改密不撤销该账号的其他会话

- **位置**：`AdminProfileController.java:81-96`
- **现象**：改密成功后只做了两件事——更新库存哈希、把当前会话的 `mustChangePassword` 置 `false` 并把新 `SecurityContext` 写回当前会话。同一 admin 在另一台设备/另一个浏览器上的会话完全不受影响，继续可访问全部业务接口。
- **原理**：Spring Security 的认证态保存在 `HttpSession` 里（`SPRING_SECURITY_CONTEXT`），密码只是**建立会话时**的一次性凭据。会话建立后，服务端不再回查密码，因此「改密」天然不会使既有会话失效。项目当前也没有 `SessionRegistry` / `sessionManagement().maximumSessions()`，会话是 Tomcat 本地内存态（`application-core.yml` 第 6 行还显式排除了 `SessionAutoConfiguration`）。
- **影响**：改密失去「止血」语义。会话被盗（Cookie 泄露、共享电脑未退出）后，受害者改密并不能踢掉攻击者，这在管理员账号上是实打实的高危场景。AUDIT 里 P0-3 的目标是「初始弱口令必须改」，但改完仍留着一个可用后门会话。
- **修改方案**（三选一，按成本从低到高）：
  1. **会话内凭据版本戳（最小改动）**：`LeomallAdmin` 增加 `passwordChangedAt`（或复用 `updateTime`），登录时写入会话 `credentialStamp`；拦截器每次比对「会话戳 == 库里的值」，不等即 `session.invalidate()`。对多实例不生效，单实例够用。
  2. **SessionRegistry 主动过期**：配置 `HttpSessionEventPublisher` + `SessionRegistry`，登录时把 `sessionId` 与 `adminId` 关联；改密后遍历该 `adminId` 的 `SessionInformation.expireNow()`。需要把注册表放到共享存储才能跨实例。
  3. **集中式会话 + 全局失效**：启用 Spring Session Redis（当前被排除），改密时按 `adminId` 前缀删除会话键。这条同时解决「多实例会话不共享」，但属于阶段 2E 的活。
- **验收**：A 浏览器登录 → B 浏览器登录同一账号 → A 中改密 → B 下一次请求返回 501/未认证。

### H-2 前端 bundle 硬编码初始口令 `admin123`

- **位置**：`admin/src/utils/password-policy.js:10`
- **现象**：注释写明「与后端 `AdminPasswordPolicy.INITIAL_PASSWORD` 保持一一对应」，值直接是明文字符串，被 `admin.vue` 与 `password.vue` 引用，经 webpack 打进 `app.*.js`。
- **原理**：前端构建只做打包压缩，不做字符串加密；任何能加载管理端静态资源的人（含未登录访客、CDN 缓存、爬虫）都能从 bundle 里 grep 出 `admin123`。它等于把「系统默认口令」写在门牌上。
- **影响**：把「新建账号默认口令」公开，把定向爆破从「猜」降级为「已知」。虽然登录有验证码 + `loginGuard` 失败计数削弱了自动化爆破，但默认凭据泄露本身仍是 High；而正确做法里前端根本不需要知道这个值。
- **修改方案**：
  1. 前端只保留「最小长度 + 文案」，**删掉 `INITIAL_PASSWORD` 与「等于初始口令」的前端判断**，把这一条完全交给后端 errmsg 回传（`AdminProfileController` / `AdminAdminController` 已经会返回 `新密码不能与初始密码相同`，前端 `errmsg` 展示链路已通）。
  2. 若确实要前端预校验，改为服务端下发策略：新增 `GET /leomall/admin/profile/password-policy`，返回 `{minLength, message}`，**不回传初始口令本身**。
- **顺带**：`admin123` 出现在 `sql/` 种子脚本或 README 里属于既有事实，不在本次 diff 范围，但建议在部署文档中强制首次登录改密。

---

## 四、Medium 详细分析

### M-1 纯空白口令可绕过策略（前端 + 后端同源缺陷）

- **位置**：`admin/src/utils/password-policy.js:29`（前端）、`AdminPasswordPolicy.java:62-64`（后端）
- **现象**：`"      "`（6 个空格）同时通过 `checkNewPassword` 与 `isLengthValid`：前者只判 `raw.length`，后者只判 `rawPassword.length()`；`StringUtils.isEmpty` 也不 trim。建号、改密都能成功，登录同样能过（认证比对的是同一个带空格的明文）。
- **原理**：长度策略被当成强度策略用，而「全空白」在视觉上等于空密码，用户自己都会以为没设密码。
- **影响**：策略被 trivial 绕过，属于可利用的弱口令入口，而非纯体验问题。
- **修改方案**：两端口径一致地在**校验阶段**做 `raw.trim().isEmpty()` 拒绝（注意：**不要** trim 后再存库，否则会和用户输入的明文不一致、进而登录失败；只在校验时判空白）。文案建议「密码不能为空或全为空格」。

### M-2 建号禁止初始口令后，新账号不再被强制改密

- **位置**：`AdminAdminController.java:86-93`
- **现象**：`create` 现在拒绝 `admin123` 且要求 ≥6；而「是否必须改密」的唯一判定是 `AdminPasswordPolicy.isInitialPassword(库里的哈希)`，即「明文是否等于 admin123」。于是超管用 `123456`、`111111` 建出来的账号，首登**不会**被判定为初始密码，也不触发强制改密。
- **原理**：强制改密机制的事实来源是「密码等于某个已知默认值」，一旦建号不再使用该默认值，该机制对**新账号**整体失效，只剩历史账号兜底。
- **影响**：安全水位实际下降——原来是「默认弱口令 + 首登强制改密」双重保险，现在变成「超管随手设的 ≥6 口令，且永不强制改」。这类口令往往是 `123456`。
- **修改方案**：
  1. 建号时显式写入「待改密」标记（DB 加 `must_change_password` 位，或在 `LeomallAdmin` 上复用现有会话机制做不到——跨会话不成立，必须落库）。
  2. 过渡做法：建号仍统一使用初始口令（放开 M-2 的拦截、保留 H-2 修复），让既有「首登强制改密」链路继续覆盖新账号；等 `must_change_password` 字段落地后再允许自定义初始口令。
  3. 若两者都不做，至少在 `create` 处把最小长度提到 8 并禁止常见弱口令字典，减少「建号即弱口令」的面。

### M-3 策略校验排在旧密码校验之前

- **位置**：`AdminProfileController.java:62-71` vs `77-79`
- **现象**：先判新密码长度/是否等于初始口令，再判 `oldPassword` 是否匹配。用户旧密码输错、新密码又太短时，收到的是「密码长度不能小于6位」——真正的原因是旧密码错，用户会去反复改新密码。
- **原理**：校验顺序决定了「先报哪个错」。凭据校验应当是前置门禁，策略校验属于参数合法性，不是身份问题。
- **修改方案**：把 `encoder.matches(oldPassword, ...)` 提到策略校验之前；顺带也避免未通过身份校验的请求探测策略细节。

### M-4 注释称「Redis 会话」，与实现不符

- **位置**：`AdminProfileController.java:87-89`
- **现象**：注释写「Redis 会话存的是序列化副本，只改内存里的 principal 不会持久化」。但 `application-core.yml:6` 排除了 `SessionAutoConfiguration`，当前是 Tomcat 本地 `HttpSession`，并无 Redis 会话。
- **原理**：结论（必须显式写回 `SecurityContext`）是对的——`SecurityContextHolderFilter` 每个请求从 repository 恢复，不写回就丢；但**理由**写错了介质，会误导后续「多实例会话共享」的判断（以为已经是集中式会话）。
- **修改方案**：注释改为「会话以 `HttpSession` 为存储，只改内存 principal 不会持久化，需显式写回 `SPRING_SECURITY_CONTEXT`」。若真要走 Redis 会话，属于阶段 2E，单独评估。

### M-5 建号表单对「空密码」给出两套文案

- **位置**：`admin/src/views/sys/admin.vue:151-160`
- **现象**：`password` 同时挂了 `required`（「密码不能为空」）与自定义 validator；validator 内部调 `checkNewPassword('')` 拿到的是「请输入密码」。同一状态两条规则、两套文案，实际展示谁取决于规则顺序，不利于排查。
- **原理**：`password.vue` 已经采用了正确写法——空值直接 `callback()`，把空值判定权交给 `required`。`admin.vue` 没跟上。
- **修改方案**：`admin.vue` 的 validator 首行加 `if (!value) { callback(); return }`，与 `password.vue:43-47` 保持一致；或把 `checkNewPassword` 的空值分支删掉，让它只负责「长度/初始口令」。

### M-6 新增策略方法无单测

- **位置**：`AdminPasswordPolicy.java:62-76`
- **现象**：`isLengthValid` / `isSameAsInitialPassword` 是纯函数，但没有任何用例；三个接口的新分支也没有。
- **原理**：这两个方法是所有写密码入口的公共闸门，回归成本极低但收益高；项目 22 个集成测试仍被 surefire 排除在 CI 外，纯函数单测是当前最容易补的一档。
- **修改方案**：在 `leomall-admin-api` 的 `src/test/java` 下加 `AdminPasswordPolicyTest`，覆盖 `null` / `""` / 5 位 / 6 位 / 全空格 / `admin123` 六个边界；无需 Spring 上下文。

---

## 五、Low

| ID | 位置 | 说明 |
|---|---|---|
| L-1 | `AdminPasswordPolicy.java:29-30` | `INITIAL_PASSWORD_MESSAGE` 文案是「新密码不能与初始密码相同」，在建号场景（`AdminAdminController.create`）语境不对，建议改成「密码不能与初始密码相同」 |
| L-2 | `admin.vue:43,151-160` | 编辑态 `el-form-item` 被 `v-if` 卸载，Element Plus 只校验已挂载字段，所以「编辑必填密码」不会触发；但这是**隐式依赖组件行为**，一旦改 `destroy-on-close` 或换校验方式就会立刻变成「编辑必填密码」。建议按 `dialogStatus` 动态生成 rules |
| L-3 | `AdminPasswordPolicy.java:62-64` | `length()` 是 UTF-16 计数，一个汉字算 1，与「位」的直觉有偏差；前端 `raw.length` 同口径，至少前后端一致，不构成缺陷 |
| L-4 | `AdminProfileController.java:62-71` | 未拦截「新密码 = 旧密码」，改密成功但等价于空操作，建议补一条提示 |

---

## 六、行为变更（非缺陷，但会被人感知）

1. **登录页不再校验密码长度**（`admin/src/views/login/index.vue:53-67`）
   之前：密码 < 6 位在 `blur` 就被拦下，历史短口令账号永远进不了登录页，也就永远改不了密码。
   之后：只校验非空。这是本轮修复的核心目的，历史短口令账号恢复可登录、可在改密页自愈。
   影响面：所有管理员登录流程；服务端登录逻辑未变。

2. **编辑管理员不再要求、也不再能设置密码**（`admin/src/views/sys/admin.vue:43`、`AdminAdminController.java:141,165`）
   之前：`validate(admin)` 对 update 也强制要求密码 ≥6，但紧接着 `admin.setPassword(null)` 把密码丢弃——「填了也被丢」的死规则，任何编辑都必须先瞎填一个密码。
   之后：`validate(admin, false)` 跳过密码校验，前端整个密码框在编辑态隐藏。
   影响面：管理端「编辑管理员」流程；**管理端至今不存在「重置他人密码」的入口**（改密接口必须提供本人旧密码），遗忘口令只能改库——这是既有缺口，本轮改动把它显性化了，建议列入后续（如超管重置 → 强制首登改密）。

3. **建号新增两条拦截**（`AdminAdminController.java:86-93`）
   密码 < 6 位 → 拒绝（文案与后端统一为「密码长度不能小于6位」）；密码 = `admin123` → 拒绝。
   影响面：任何调用 `POST /leomall/admin/admin/create` 的脚本/自动化，若原来用 `admin123` 建号会开始失败。见 M-2 的副作用。

---

## 七、覆盖清单

| 文件 | 状态 | 结果 |
|---|---|---|
| `admin/src/views/login/index.vue` | modified | reviewed（无问题，见行为变更 1） |
| `admin/src/views/profile/password.vue` | modified | reviewed（空值处理正确，另见 M-5 对照） |
| `admin/src/views/sys/admin.vue` | modified | reviewed（M-5、L-2） |
| `admin/src/utils/password-policy.js` | added | reviewed（H-2、M-1） |
| `server/.../security/AdminPasswordPolicy.java` | modified | reviewed（M-1、M-6、L-1、L-3） |
| `server/.../web/AdminAdminController.java` | modified | reviewed（M-2） |
| `server/.../web/AdminProfileController.java` | modified | reviewed（H-1、M-3、M-4、L-4） |

未覆盖（评审工具排除，非跳过）：`docs/CODE-NOTES-AGENT-CHAT-BREAKPOINTS.md`、`docs/CODE-NOTES-AGENT-PRODUCT-CARD.md`、`docs/LOCAL-START-NO-DOCKER.md` —— 均为文档，`unsupported_ext`。

---

## 八、建议的后续动作（按性价比排序）

1. **H-2**：删掉前端的 `INITIAL_PASSWORD` 判断，交给后端 errmsg —— 改动最小、收益最直接。
2. **M-1**：前后端同时拒绝全空白口令 —— 两行代码。
3. **H-1**：单实例先上「会话凭据版本戳」，多实例阶段再换集中式会话。
4. **M-3 / M-5**：校验顺序与文案一致性，纯 UX + 排查友好。
5. **M-6**：补 `AdminPasswordPolicyTest`，把这两个公共闸门纳入 CI。
6. **M-2**：`must_change_password` 落库，恢复「新账号首登强制改密」。

---

## 九、修复记录（2026-12-08，已实施）

> 实施范围：仅上文 H-2 / M-1 / M-3 / M-4 / M-5 / M-6 / L-1 与 L-2 的注释说明。**未提交**，工作区改动叠加在原有未提交改动之上。

| ID | 状态 | 变更 |
|---|---|---|
| H-2 | 已修 | `password-policy.js` 删除 `INITIAL_PASSWORD` 字面量与等值判断，前端不再持有初始口令；该判断交由后端 `checkNewPassword` 判定并通过 `errmsg` 回传（两条链路的 catch 都已展示 errmsg） |
| M-1 | 已修 | 前端 `checkNewPassword` 新增全空白拦截；后端新增 `EMPTY_MESSAGE` / `BLANK_MESSAGE` / `checkNewPassword` 三个出口，`isLengthValid` 同步拒绝全空白（**只在判定时 trim，不 trim 后存库**，避免与用户输入不一致导致登录失败） |
| M-3 | 已修 | `AdminProfileController` 改为「先验旧密码 → 再验策略」，旧密码错误不再返回长度文案 |
| M-4 | 已修 | 会话相关注释改为事实描述（`HttpSession`、未启用 Spring Session） |
| M-5 | 已修 | `checkNewPassword` 对空值返回 `''`，空值判定统一交还 `required`；`admin.vue` 与 `password.vue` 的 validator 收敛为同一写法 |
| M-6 | 已修 | 新增 `AdminPasswordPolicyTest`（9 个用例，覆盖 null/空/全空白/5位/6位/初始口令/坏哈希） |
| L-1 | 已修 | `INITIAL_PASSWORD_MESSAGE` 改为「密码不能与初始密码相同」，建号与改密共用 |
| L-2 | 仅加注释 | 在 `admin.vue` rules 处注明「依赖 `v-if` 卸载后的字段不参与校验」，未改行为 |

**刻意未处理**：

- **H-1**（会话失效）：三条方案（凭据版本戳 / `SessionRegistry` / Spring Session Redis）涉及会话架构取舍，需单独决策后再动。
- **M-2**（新账号强制改密）：需要 DB 增加 `must_change_password` 字段与迁移脚本，属于结构性改动。
- **L-3**（UTF-16 计数语义）、**L-4**（允许新旧密码相同）：不影响正确性，暂留。

**验证**：

| 项 | 命令 | 结果 |
|---|---|---|
| 后端编译 | `mvn -pl leomall-admin-api -am -DskipTests compile` | 通过 |
| 单测 | `mvn -pl leomall-admin-api -am "-Dtest=AdminPasswordPolicyTest" test` | `Tests run: 9, Failures: 0, Errors: 0`，BUILD SUCCESS |
| 前端构建 | `npm run build`（admin，Vite） | `✓ built in 38.24s` |
| 口令泄露复核 | 在 `admin/dist` 中检索 `admin123` | **0 命中**（修复前会出现在 `app.*.js`） |

**回归建议**（未执行，需真实环境）：管理员 A 用初始密码登录 → 被强制跳到改密页 → 改成 6 位空格应被拒（`密码不能全为空格`）→ 改成 `admin123` 应被拒（后端文案）→ 改成正常密码成功且可继续访问业务接口。

