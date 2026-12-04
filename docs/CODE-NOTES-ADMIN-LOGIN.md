# code notes — `server/leomall-admin-api/src/main/java/com/leomall/admin/web/AdminAuthController.java` 的 `login()`

> 对象：`AdminAuthController#login`（`POST /leomall/admin/auth/login`）
> 关联：`security/SecurityConfig.java`、`security/AdminAuthenticationProvider.java`、`security/AdminLoginGuard.java`、`security/AdminSessionConfig.java`、`core/state/StateStore.java`、`core/util/ResponseUtil.java`、`core/util/JacksonUtil.java`、`core/util/IpUtil.java`、`admin/service/LogHelper.java`、`db/service/LeomallAdminService.java`、`sql/leomall_table.sql`
> 说明：本文只做讲解与问题清单，**未改动任何源码**；修改建议只给方向，不落代码。

---

## 0. 结论先行

`login()` 本身只有 70 行，但它是一条完整的「**认证流水线**」：参数解析 → 爆破锁定 → 一次性验证码 → 交给 Spring Security 认证 → 建会话（换 ID + 写 SecurityContext）→ 回写登录痕迹 → 弱口令标记 → 组装响应。

真正干活的是三个不在这个文件里的协作者：

1. `AdminAuthenticationProvider`：查库、BCrypt 比对、算权限（`authenticationManager.authenticate(...)` 背后是它）；
2. `AdminLoginGuard`：5 次失败锁 15 分钟，状态放 `StateStore`（Redis 或内存）；
3. `AdminSessionConfig` + `SecurityConfig`：6 小时滚动会话、`JSESSIONID`（HttpOnly + SameSite=Lax）、登录接口放行。

这个 Controller 的定位因此很清楚：**它不判断"你是谁"，只负责"流程编排 + 错误码语义 + 响应体形状"**，产品语义（errno 601/605/606/607、`{errno, errmsg, data}`）与前 Shiro 时代保持一致，前端拦截器零改动。

三件值得学的事：**验证码一次性消费**（验后 `removeAttribute`，失败时把新验证码塞回 `data`）、**会话固定攻击防护**（认证成功后 `changeSessionId()`）、**权限 errno 与 HTTP 状态码解耦**（永远 200 + errno）。

需要重点关注的缺陷有 3 处（详见 §5）：**明文口令被写进会话**、**弱口令账号只做前端提示不做后端拦截**、**锁定计数键大小写敏感而 DB 匹配不敏感（可绕过）**。

---

## 1. 它在系统里的位置

### 1.1 路由与过滤器链

- 类上 `@RequestMapping("/leomall/admin/auth")`（L46），方法上 `@PostMapping("/login")`（L86）→ 完整路径 `POST /leomall/admin/auth/login`。
- `SecurityConfig`（L38-43）把 `/leomall/admin/auth/login`、`/kaptcha`、`/401`、`/403`、`/leomall/admin/index/**` 设为 `permitAll()`；其余 `/leomall/admin/**` 要求 `authenticated()`。
- 未认证/越权**不返回 401/403 状态码**，而是 `sendRedirect` 到 `/leomall/admin/auth/401`、`/403`（SecurityConfig L46-50），由 L223-236 的方法输出 `errno=501 / 506`。这就是"登录失败也返回 HTTP 200"的设计来源。
- `csrf.disable()`（SecurityConfig L35）：会话 Cookie 是 `SameSite=Lax + HttpOnly`，且写接口全是 JSON body，浏览器跨站表单构造不出来。

### 1.2 依赖的 Bean

| 字段 | 来源 | 作用 |
|---|---|---|
| `adminAuthenticationManager` | `SecurityConfig#adminAuthenticationManager`（L56-59）→ `new ProviderManager(provider)` | 认证入口，只有一个 Provider |
| `loginGuard` | `AdminLoginGuard`（`@Component`） | 失败计数 / 锁定 |
| `adminService` | `LeomallAdminService` | 查人、回写 `lastLoginIp/Time` |
| `logHelper` | `LogHelper` | 写 `leomall_log` |

### 1.3 认证链路（调用顺序）

```
POST /login (body: {username, password, code})
   │
   ├─ JacksonUtil.parseString × 3            → 三个 String（缺失字段 = null）
   ├─ StringUtils.isEmpty(username/password) → 401 参数不对
   ├─ AdminLoginGuard#isLocked(username)     → 605（无需验证码）
   ├─ 校验 code（session["kaptcha"]）         → 607 / 606（607 无新图，606 附新图）
   ├─ session.removeAttribute("kaptcha")     → 一次性消费
   ├─ AuthenticationManager#authenticate
   │     └─ ProviderManager → AdminAuthenticationProvider
   │           ├─ LeomallAdminService#findAdmin(username)   ← username=且 deleted=false
   │           ├─ BCryptPasswordEncoder#matches             ← 失败 → BadCredentialsException
   │           ├─ roleIds → roles + permissions → authorities
   │           └─ 返回已认证的 UsernamePasswordAuthenticationToken(admin, password, authorities)
   ├─ loginGuard#recordSuccess(username)     → 清 fail/lock 键
   ├─ request.changeSessionId()              → 换 JSESSIONID（防会话固定）
   ├─ SecurityContextHolder 写入 + 显式存 session
   ├─ admin.lastLoginIp / lastLoginTime → adminService.updateById
   ├─ logHelper.logAuthSucceed("登录")
   ├─ BCrypt("admin123" vs 库中 hash) → mustChangePassword
   └─ ResponseUtil.ok({token, adminInfo, mustChangePassword})
```

---

## 2. 逐段讲解（对应源码行号）

### 2.1 L87-90：取参

```java
public Object login(@RequestBody String body, HttpServletRequest request) {
    String username = JacksonUtil.parseString(body, "username");
    String password = JacksonUtil.parseString(body, "password");
    String code = JacksonUtil.parseString(body, "code");
```

- `@RequestBody String body`：把请求体**原样**绑成字符串，Spring 不做任何反序列化——所以这里的 JSON 是手工解析的，没有 DTO 绑定，也就没有 Bean Validation。
- `JacksonUtil.parseString`（`JacksonUtil.java` L18-30）：`new ObjectMapper().readTree(body).get(field).asText()`；
  - 字段不存在 / body 不是合法 JSON / 字段不是标量 → 返回 `null`（`IOException` 被 catch 后 `logger.error` 再 `return null`）；
  - 也就是说**"JSON 语法错"和"少传字段"在这一层无法区分**，最终都会走到 L92 的"参数不对"。
- 返回类型是 `Object`（`ResponseUtil.ok/fail` 都返回 `Map`）：这样同一个方法能返回成功/失败两种结构，代价是编译期无类型约束。全项目沿用这个约定。

### 2.2 L92-94：非空校验

```java
if (StringUtils.isEmpty(username) || StringUtils.isEmpty(password)) {
    return ResponseUtil.badArgument();   // errno=401, errmsg="参数不对"
}
```

- 这里用的是 `org.springframework.util.StringUtils`（L30 导入），语义是 `null || length == 0`，**不 trim**：`" "` 能过关。
- 注意 `code` 不在这一批校验里，它有单独的 607 分支（见 2.4），因为"验证码为空"要返回一个区别于"参数不对"的业务码。

### 2.3 L96-99：锁定检查（在验证码之前）

```java
if (loginGuard.isLocked(username)) {
    return ResponseUtil.fail(ADMIN_INVALID_ACCOUNT, "失败次数过多，账号已临时锁定，请 15 分钟后重试");
}
```

`AdminLoginGuard`（L18-54）的事实：

- `MAX_FAILURES = 5`、`WINDOW = 15min`、`LOCK = 15min`；
- 键：`leomall:admin:login:fail:<username>`、`leomall:admin:login:lock:<username>`；
- `recordFailure`：`state.increment(failKey, WINDOW)` —— **每次失败都刷新 TTL**，所以是"滑动窗口"（从最后一次失败起算 15 分钟）；达到 5 次就 `set(lockKey, "1", 15min)` 并 `delete(failKey)`；
- `recordSuccess`：两个键都删，失败后成功登录会立刻解锁；
- `StateStore` 是接口（`core/state/StateStore.java`），`leomall.redis.enabled=true` 时用 Redis（跨实例共享），否则内存实现（单机）。

注意：**这一步在验证码校验之前**。锁定态查询不需要提交 `code`，也不需要 `session`，所以它比"验证码 + 密码"便宜得多。

### 2.4 L101-110：验证码（一次性）

```java
if (StringUtils.isEmpty(code)) {
    return ResponseUtil.fail(ADMIN_INVALID_KAPTCHA_REQUIRED, "验证码不能空");   // 607
}
HttpSession session = request.getSession();
String kaptcha = (String) session.getAttribute("kaptcha");
if (kaptcha == null || code.compareToIgnoreCase(kaptcha) != 0) {
    return ResponseUtil.fail(ADMIN_INVALID_KAPTCHA, "验证码不正确", doKaptcha(request)); // 606 + 新图
}
session.removeAttribute("kaptcha");
```

- 验证码生成在 L75-81 `doKaptcha()`：hutool `LineCaptcha`，`100×40`、4 位字符、8 条干扰线；`session.setAttribute("kaptcha", captcha.getCode())`，返回 `getImageBase64Data()`（`data:image/png;base64,...`）。
- 会话属性键沿用原版的 `"kaptcha"`（注释 L76 明说），所以前端"点图刷新"的协议没变。
- **一次性消费**的实现方式有两处：校验通过 → `removeAttribute`（L110）；校验失败 → L108 直接 return，但 `doKaptcha(request)` 内部 `setAttribute` 已把旧码覆盖成新码。两条路径都保证"一个码只能用一次"。
- 校验失败时把新验证码放在 `data` 里，用的是 `ResponseUtil.fail(int, String, String data)` 重载（`ResponseUtil.java` L112-118）——注意第三个参数类型是 `String`，正好匹配 base64 串。
- 判定用 `compareToIgnoreCase`，与 `equalsIgnoreCase` 等价（大小写不敏感），但语义不如后者直白。

### 2.5 L112-128：交给 AuthenticationManager

```java
try {
    authentication = adminAuthenticationManager.authenticate(
            new UsernamePasswordAuthenticationToken(username, password));
} catch (AdminAccountException aae) { ... }
  catch (BadCredentialsException bce) { ... }
  catch (AuthenticationException ae) { ... }
```

**语法点 1：两参构造 vs 三参构造。**
`new UsernamePasswordAuthenticationToken(username, password)` 是**未认证**态（`authenticated=false`），这正是 `ProviderManager` 接受它、并调用 Provider `authenticate()` 的前提；Provider 最终返回的是**三参构造**（`admin, password, authorities`），`authenticated=true`。

**语法点 2：异常层级。**
`AdminAccountException extends DisabledException extends AccountStatusException extends AuthenticationException`（`AdminAccountException.java` L9）。
`BadCredentialsException` 同样是 `AuthenticationException` 的子类。
所以 catch 顺序必须是**子类在前**：如果把 `AuthenticationException` 放最前面，前两个分支永远进不去（Java 编译器会直接报 unreachable）。

**三个分支的差异（行为上很关键）：**

| 分支 | 计数 | 审计日志 | 返回 | 新验证码 |
|---|---|---|---|---|
| `AdminAccountException` | **不计数** | `用户帐号不可用` | 605 | **不刷新**（前端保留原图） |
| `BadCredentialsException` | `recordFailure` | `用户帐号或密码不正确` | 605 | 刷新 |
| 其它 `AuthenticationException` | `recordFailure` | `认证失败` | 605 | 刷新 |

注意三个分支**错误码都是 605**（`ADMIN_INVALID_ACCOUNT`，`AdminResponseCode.java` L9），只是 `errmsg` 不同。

**Provider 内部事实（`AdminAuthenticationProvider.java`）：**

- L63-68：`adminService.findAdmin(username)` → `LeomallAdminExample`：`andUsernameEqualTo(username).andDeletedEqualTo(false)`（`LeomallAdminService.java` L21-25）→ **空**则 `BadCredentialsException` → 于是"用户不存在"与"密码错"对外**完全同形**，这是有意的防枚举。
- L64：`Assert.state(adminList.size() < 2, "同一个用户名存在两个账户")` —— 抛的是 `IllegalArgumentException`，**不是** `AuthenticationException`，会直接变成 500。
- L70-73：`new BCryptPasswordEncoder().matches(password, admin.getPassword())`；`BCryptPasswordEncoder` 无参构造 → `strength = -1` → `BCrypt.gensalt()` 用默认 10 轮（`BCryptPasswordEncoder.java` L38-41、L69-72），盐存在 hash 串里，所以比对时不需要额外 salt。
- L75-77：`deleted == true` 才抛 `AdminAccountException`。**但 `findAdmin` 已经过滤了 `deleted=false`**，所以这条分支在现网查询下不可达（见问题 P2-8）。
- L79-98：`roleIds` → `roleService.queryByIds` 得角色名、`permissionService.queryByRoleIds` 得权限串；权限串直接做 `SimpleGrantedAuthority`，角色加 `ROLE_` 前缀（对齐 `hasRole` 语义）；`"*"`（超管）额外展开成 `com.leomall.admin` 包内**全量权限串**（`PermissionUtil.listPermission` 扫 `@Controller` 上的 `@PreAuthorize(hasAuthority(...))` + `@RequiresPermissionsDesc`），同时保留 `"*"` 本身。
- L100：`return new UsernamePasswordAuthenticationToken(admin, password, authorities);` —— **credentials 放的是明文口令**，这个对象随后被存进了会话（问题 P0-1）。

### 2.6 L130-136：会话落地

```java
request.changeSessionId();
SecurityContextHolder.getContext().setAuthentication(authentication);
request.getSession().setAttribute(
        HttpSessionSecurityContextRepository.SPRING_SECURITY_CONTEXT_KEY,
        SecurityContextHolder.getContext());
```

- `changeSessionId()`：防**会话固定攻击**。攻击者事先让受害者用一个已知的 `JSESSIONID`，若登录后不换 ID，攻击者就能用自己的那份 ID 直接冒充。这里登录前一定已有 session（L105 `request.getSession()`，或更早 kaptcha 接口创建的），所以不会抛 `IllegalStateException`。
  - Spring Session 的 `HttpSessionWrapper` 实现了 Servlet 3.1 的 `changeSessionId()`，换 ID 后由 `CookieSerializer`（`AdminSessionConfig.java` L64-72）重写 `JSESSIONID`（`HttpOnly`、`SameSite=Lax`、`Path=/`），原有属性整体保留。
- **Spring Security 6 的显式保存**：`SecurityContextHolderFilter` 在请求结束时不会像旧版 `SecurityContextPersistenceFilter` 那样自动回写 session；在一个自己写的登录接口里，必须手动 `setAttribute(SPRING_SECURITY_CONTEXT_KEY, context)`，否则下一个请求 `SecurityContextHolder` 是空的。键常量来自 `HttpSessionSecurityContextRepository`（L14 导入）。
- 顺序上先 `setAuthentication` 再取 `SecurityContextHolder.getContext()` 存，是必须的（存的是同一个可变 `SecurityContext` 引用，但取值前必须先放进去）。
- 会话仓库：`AdminSessionConfig` 二选一——Redis（键前缀 `leomall:admin:session`，JDK 序列化）或内存 `MapSessionRepository`，`maxInactiveInterval = 6h` 且滚动过期。

### 2.7 L138-143：登录痕迹回写 + 审计

```java
LeomallAdmin admin = (LeomallAdmin) authentication.getPrincipal();
admin.setLastLoginIp(IpUtil.getIpAddr(request));
admin.setLastLoginTime(LocalDateTime.now());
adminService.updateById(admin);
logHelper.logAuthSucceed("登录");
```

- `getPrincipal()` 就是 Provider 塞进去的 `LeomallAdmin`（注释 L30 明说"principal 直接是 LeomallAdmin，业务代码 cast 不变"）。改动的是**同一个对象**，所以会话里的 principal 也同步带上了最新 IP/时间。
- `IpUtil.getIpAddr`（L21-40）：默认 `getRemoteAddr()`；**只有当直连对端是回环/内网/链路本地地址时**才信任 `X-Real-IP`、其次 `X-Forwarded-For` 的第一段（`isValidAddress` 校验）。也就是"只有反向代理在自家网段才读转发头"，比裸信 XFF 安全。
- `updateById`（`LeomallAdminService.java` L48-51）：先 `setUpdateTime(now)`，再 `updateByPrimaryKeySelective`。因为对象是从库里查出来的**全字段对象**，`password` 非空也会被"原值重写"一次。
- `logHelper.logAuthSucceed("登录")` → `logAdmin`（`LogHelper.java` L84-107）：从 `SecurityContextHolder` 拿 principal 写 `admin` 字段、从 `RequestContextHolder` 拿 IP，落 `leomall_log`（type=1 安全日志）。**这里能拿到用户名，完全依赖 2.6 已把 context 写进 holder。**

### 2.8 L145-147：弱口令标记

```java
BCryptPasswordEncoder encoder = new BCryptPasswordEncoder();
boolean mustChangePassword = encoder.matches("admin123", admin.getPassword());
```

- 逻辑：拿**出厂默认口令** `"admin123"` 去和库里 hash 做 BCrypt 比对，命中就说明"这个账号还在用初始密码"。
- 这是"**用 hash 反查明文是否等于某常量**"的标准做法——不需要存明文，也不需要额外标记字段。
- 但注意：`matches` 对任意明文都要做一次完整 BCrypt（10 轮），是登录路径上第二个哈希运算（第一个在 Provider），属于可接受的常量开销。
- 关键：它**只是往响应里塞一个布尔**，服务端没有任何接口按这个标记做拦截（问题 P0-2）。

### 2.9 L149-158：响应体

```java
Map<String, Object> adminInfo = new HashMap<>();
adminInfo.put("nickName", admin.getUsername());   // 昵称直接用用户名
adminInfo.put("avatar", admin.getAvatar());

Map<Object, Object> result = new HashMap<>();
result.put("token", request.getSession().getId());
result.put("adminInfo", adminInfo);
result.put("mustChangePassword", mustChangePassword);
return ResponseUtil.ok(result);
```

- 最终形状：`{errno:0, errmsg:"成功", data:{token, adminInfo:{nickName, avatar}, mustChangePassword}}`（`ResponseUtil.ok(Object)` L50-56）。
- `token` 就是**会话 ID 本身**。也就是说前端拿到的是一个和 Cookie 等值的凭据（问题 P2-9）。
- 两个 Map 的泛型不一致（`Map<String,Object>` vs `Map<Object,Object>`）只是历史遗留，对 JSON 输出无影响。

---

## 3. 语法注解（这一段的 Java / Spring 细节）

| 位置 | 语法 | 说明 |
|---|---|---|
| L45-47 | `@RestController` + `@RequestMapping` + `@Validated` | `@RestController` = `@Controller` + `@ResponseBody`，返回值直接序列化成 JSON；类级 `@Validated` 只有在方法参数带 `@Valid` 的 DTO 时才起作用，**本方法没有 DTO，所以它不参与校验** |
| L86 | `@PostMapping("/login")` | 等价 `@RequestMapping(method = POST)`；与类级路径拼接 |
| L87 | `@RequestBody String body` | 消息转换器 `StringHttpMessageConverter` 直接给原始串；不是 `@RequestParam`（表单）也不是 DTO 绑定 |
| L105 | `request.getSession()` | 无参 = `getSession(true)`，**没有就建**；`getSession(false)` 才是"没有返回 null" |
| L107 | `code.compareToIgnoreCase(kaptcha)` | `String` 实例方法，返回 int（0 表示忽略大小写相等）；`kaptcha == null` 必须先短路判断，否则 NPE |
| L114 | `AuthenticationManager#authenticate` | 接口方法，声明 `throws AuthenticationException`（**受检异常**，所以必须 try/catch 或向上抛） |
| L115 | `new UsernamePasswordAuthenticationToken(u, p)` | 两参构造 → `authenticated=false`，表示"待认证凭据" |
| L116/119/123 | 多 catch + 子类在前 | `DisabledException`/`BadCredentialsException` 都是 `AuthenticationException` 子类 |
| L138 | `(LeomallAdmin) authentication.getPrincipal()` | 向下转型；类型由 Provider 保证 |
| L140 | `LocalDateTime.now()` | 与实体字段 `LocalDateTime lastLoginTime` 同类型（`LeomallAdmin.java` L73），MyBatis 映射 `TIMESTAMP` |
| L147 | `encoder.matches(raw, encoded)` | `CharSequence` / `String` 入参，返回 `boolean`；编码串为空或不符合 `$2a$..` 正则时返回 false（`BCryptPasswordEncoder.java` L75-81） |
| L155 | `request.getSession().getId()` | 返回 `changeSessionId()` 之后的**新** ID |

---

## 4. 设计取舍（为什么写成这样）

1. **错误码统一 605 + 不同 errmsg，而不是 601/602**：`AdminResponseCode` 里 601/602 是"用户名不存在/密码错"，但登录接口故意都用 605，避免前端（或攻击者）从错误码区分"账号是否存在"。
2. **验证码失败也返回新图**：前端只需要"拿 `data` 覆盖 `<img>`"，不用额外调 `/kaptcha`，减少一次往返。
3. **验证码先于认证、锁定先于验证码**：顺序本质是"**成本从低到高**"——锁定查一个键 < 验证码比对 < BCrypt(10 轮) + 两条 DB 查询。代价是锁定态可被无码探测（P1-4）。
4. **认证成功后一定换 session id**：后端无法感知前端是否复用旧 Cookie，所以由服务端强制换。
5. **`token` 仍返回 session id**：保持前端旧协议（`Authorization`/自定义头或直接靠 Cookie），迁移期少改一处是一处。

---

## 5. 问题清单

> 严重度：**P0** 可直接利用且后果重（凭据泄露/弱口令直通）；**P1** 可绕过防护或造成 5xx/审计缺失；**P2** 健壮性、可维护性、体验。

### P0

| # | 问题 | 证据 | 影响 | 建议方向 |
|---|---|---|---|---|
| P0-1 | **明文口令被写入会话**：Provider 用三参构造 `UsernamePasswordAuthenticationToken(admin, password, authorities)`，`credentials` 就是用户输入的明文；随后整个 `SecurityContext` 被存进 session。`ProviderManager` 的 `eraseCredentials` 只对实现了 `CredentialsContainer` 的 token 生效，而 `UsernamePasswordAuthenticationToken` 不是 | `AdminAuthController.java` L114-115、L132-136；`AdminAuthenticationProvider.java` L100；`AdminSessionConfig.java` L40-52（Redis + JDK 序列化） | 启用 Redis 会话后，**明文口令以序列化字节躺在 Redis 里**；内存会话同理留在堆/堆转储里。任何能读 Redis、能 dump 内存、能读会话的人直接拿到口令 | 认证成功后把 `credentials` 置空（`new UsernamePasswordAuthenticationToken(admin, null, authorities)` 或对 provider 返回值做"擦除后重建"）；顺带把 principal 精简成不含 `password` 的视图对象 |
| P0-2 | **弱口令只做前端标记，后端不拦截**：`mustChangePassword` 只进响应体，`SecurityConfig` L44 对 `/leomall/admin/**` 一律 `authenticated()`，改密之外的所有接口都放行 | `AdminAuthController.java` L145-147；`SecurityConfig.java` L38-45 | 用 `admin123` 登录即可拿到**全权限有效会话**（超管 `"*"` 会展开全量 authorities）；前端跳转是"建议"不是"约束"，直接调 API 可绕过 | 服务端强制：会话里带 `mustChangePassword` 标记，用过滤器/拦截器只放行 `auth/info`、改密、logout；或干脆登录时不发正式会话，只发一个"仅可改密"的受限上下文 |

### P1

| # | 问题 | 证据 | 影响 | 建议方向 |
|---|---|---|---|---|
| P1-3 | **锁定键大小写敏感，DB 用户名匹配大小写不敏感**：`failKey/lockKey` 直接拼原始 `username`；而 `findAdmin` 走 MySQL，`leomall_admin` 表 `DEFAULT CHARSET=utf8mb4` 未指定 `COLLATE`，沿用库默认（MySQL 8 默认 `utf8mb4_0900_ai_ci`、5.7 默认 `utf8mb4_general_ci`，**均大小写不敏感**） | `AdminLoginGuard.java` L30-36；`LeomallAdminService.java` L21-25；`sql/leomall_table.sql` L77-89 | `admin` / `Admin` / `ADMIN` … 落到**同一个账号**，但计的是**不同键** → 每次换大小写就重置 5 次预算，锁定形同虚设（验证码是唯一剩余成本） | 计数键统一 `toLowerCase(Locale.ROOT)`（并与 DB 归一化策略对齐）；更稳的是先按规范化后的用户名计数，再允许 DB 那侧匹配。**需先用实际库的 `SHOW FULL COLUMNS` 确认排序规则**再定方案 |
| P1-4 | **锁定检查在验证码之前**，且锁定提示与其它失败文案不同 | `AdminAuthController.java` L96-104 | 不带 `code`、不用建会话，一个 POST 就能判定"该账号当前是否被锁"——既是账号存在性信号，也让攻击者能精准卡点等待解锁 | 把 `isLocked` 挪到验证码校验之后；或锁定与验证码失败共用同一文案 |
| P1-5 | **验证码失败不计失败次数**，且 `/kaptcha` 无频率限制 | L96-128（三处 `recordFailure` 都不覆盖 606/607 分支）；`SecurityConfig` L39 `permitAll` | 线性验证码（4 字符、8 条线）抗 OCR 能力弱，可无限刷图 + 无限试码；爆破者每轮只需过一次验证码 | 验证码错误也计入同一计数器（可给更低权重）；`/kaptcha` 按 IP/session 限流（如 1 次/2 秒、每小时 N 次） |
| P1-6 | **无 IP / 设备维度限流**：只按账号计数 | `AdminLoginGuard.java` L20-22、L30-36 | 攻击者用"用户名撞库字典"（每个账号试 4 次）可无限横向扫描，永不触发单账号锁 | 增加 IP 维度计数（如 15 分钟内同 IP 失败 20 次即慢速/封禁），或引入按 IP 的令牌桶 |
| P1-7 | **用户名无唯一约束，但代码假设唯一**：`sql` 只建了 `PRIMARY KEY(id)`，`username` 无 `UNIQUE`；Provider 用 `Assert.state(size < 2)` 兜底，抛的是 `IllegalArgumentException` | `sql/leomall_table.sql` L88；`AdminAuthenticationProvider.java` L63-68 | 一旦出现重复用户名：登录直接 **500**（不是鉴权失败）；且 `adminList.get(0)` 取哪一条不确定，等于"随机登成某个人"。新增管理员接口若不做查重，线上极易产生 | DDL 加 `UNIQUE KEY uk_username(username)`；把 `Assert` 换成明确的业务异常（账号异常 → 605），避免 500 |
| P1-8 | **失败审计无法定位被攻击账号**：`logAdmin` 从 `SecurityContextHolder` 取 principal，失败路径上 context 为空 → 记为 `"匿名用户"`，`result` 只写"用户帐号或密码不正确"，不含用户名 | `LogHelper.java` L84-93；`AdminAuthController.java` L117/121/125 | 事后排查爆破/锁定事件时，`leomall_log` 里查不到"谁被尝试登录"，只能看到一堆匿名失败 | 失败日志显式带用户名（脱敏或 hash），或把 `action` 写成 `"登录:" + username` |

### P2

| # | 问题 | 证据 | 影响 | 建议方向 |
|---|---|---|---|---|
| P2-9 | **`token` 明文回显 session id** | L155 | `HttpOnly` 保护了 Cookie，但 JS 仍能从响应体拿到等价凭据；若前端存 `localStorage`，一次 XSS 即永久（6h 滚动续期）劫持 | 只用 Cookie（响应体不回 token）；若必须给前端 token，用独立随机 token 映射会话，不暴露 session id |
| P2-10 | **每次登录全量回写**：`updateByPrimaryKeySelective` 会把查出来的全字段（含 `password` hash）重写 | L138-141；`LeomallAdminService.java` L48-51 | 多一次无用写入；若并发改密恰好落在同一窗口，存在"用旧 hash 覆盖新 hash"的极小概率（读-改-写非原子） | 单独 `updateLastLogin(id, ip, time)` 只更新两列 |
| P2-11 | **`JacksonUtil` 每次 `new ObjectMapper()`，且解析异常吞成 `null`** | `JacksonUtil.java` L18-30 | 每次登录 3 次解析 = 3 个 `ObjectMapper`（重量级对象）；非法 JSON 与缺字段都变成 401"参数不对"，排障困难 | 复用静态 `ObjectMapper`；解析失败单独返回 400/401 并明确 errmsg |
| P2-12 | `StringUtils.isEmpty` 在 Spring 6 已标记弃用，且不 `trim` | L92、L102 | `" "` 能过参数校验，进而在 L97 生成一个无意义的 `login:fail: ` 键；未来升级会报弃用告警 | 换 `StringUtils.hasText(...)`，并先 `trim()` 再判空 |
| P2-13 | **Redis 键直接拼原始 username**，无长度/字符约束 | `AdminLoginGuard.java` L30-36 | `username` 最长 63（DB 侧），但接口不校验；可含 `:`、空格、超长串 → 键空间污染、无用键堆积；极端情况下与其它 `leomall:*` 键前缀"撞名" | 计数前做长度上限 + 字符白名单，或对 username 取 hash 做键 |
| P2-14 | **手工解析 + 无 DTO 校验**：`@Validated` 形同摆设 | L87-90、L47 | 无长度/格式校验（`username` 可传 10MB 字符串），JSON 绑定层可被大 body 消耗 | 引入 `LoginForm` DTO + `@NotBlank/@Size`，`@Valid` 绑定 |
| P2-15 | **无单点登录 / 会话数量上限** | 全文件 | 同一账号可无限并发登录，旧会话不失效；被盗号后管理员"改密"也不会踢掉旧会话（因为权限已固化在 session 的 authorities 里） | 会话登记表 + 登录时踢旧会话；改密/删号时清理该账号所有会话 |
| P2-16 | **异常边界**：`updateById` / `logHelper` 在 context 写入之后执行，抛异常会返回 500 但**会话已建立** | L132-143 | 客户端看到失败却已登录（重试会再多一个会话）；`updateById` 失败还会丢登录日志 | 把"会话落地"放到最后（痕迹回写、审计成功后）；或对非关键路径 try/catch 降级 |
| P2-17 | `compareToIgnoreCase != 0` 语义不直观 | L107 | 可读性；无功能缺陷 | `equalsIgnoreCase` |
| P2-18 | `new BCryptPasswordEncoder()` 在登录路径上重复创建；`mustChangePassword` 硬编码 `"admin123"` | L146-147 | 硬编码散落各处，改默认口令要全项目搜；每次登录多一次 10 轮哈希 | 抽常量/配置项；`BCryptPasswordEncoder` 做成单例 Bean 复用 |
| P2-19 | 已删除账号分支不可达：`findAdmin` 已过滤 `deleted=false`，Provider 的 `getDeleted()` 判断永远为 false | `LeomallAdminService.java` L23；`AdminAuthenticationProvider.java` L75-77 | "账号被删"与"账号不存在"对外都成了 605"账号或密码不正确"，与注释里"映射为原前端语义（用户帐号不可用）"不一致 | 二选一：查询不过滤 `deleted` 由 Provider 判断（语义清晰），或删掉该死分支并修正注释 |

---

## 6. 手工验证清单（建议按此复现，再改代码）

1. **正常登录**：先 `GET /leomall/admin/auth/kaptcha`（记下 Cookie 与 base64），再 `POST /login` 带 `username/password/code` → 期望 `errno=0`，响应头 `Set-Cookie: JSESSIONID=新值`（与登录前不同）。
2. **验证码一次性**：同一 `code` 连登两次 → 第二次 `errno=606` 且 `data` 为新图。
3. **缺验证码**：只传账号密码 → `errno=607`。
4. **锁定**：连续 5 次错密码（每次换新验证码）→ 第 6 次 `errno=605`"已临时锁定"；等 15 分钟或登录成功一次即恢复。
5. **锁定绕过（P1-3）**：`admin` 错 4 次后改用 `Admin` / `ADMIN` 继续 → 若仍能继续试错，即证明计数键未归一化。
6. **弱口令直通（P0-2）**：用 `admin123` 登录，拿 `token`/Cookie 直接请求 `GET /leomall/admin/auth/info` 与任一业务接口 → 验证不跳改密也能调通。
7. **会话内容（P0-1）**：`leomall.redis.enabled=true` 下用 `redis-cli --scan --pattern 'leomall:admin:session*'` + `GET`/`STRLEN` 观察，或对内存实现做一次 `heap dump` 检索明文口令。
8. **重复用户名（P1-7）**：手工插一条同 `username` 记录 → 登录观察是否 500（验证完务必回滚）。

---

## 7. 一句话总结

`login()` 是"**编排层**"：它把"限流 → 验证码 → Spring Security 认证 → 会话固化 → 痕迹回写"串成一条链，errno 语义与前端协议严丝合缝；真正的认证与授权在 `AdminAuthenticationProvider`，真正的状态在 `StateStore`。当前最大的风险不在流程，而在**凭据的落点**（明文口令进会话）与**约束的落点**（弱口令、锁定、唯一性都只靠"约定"而没有硬约束）。
