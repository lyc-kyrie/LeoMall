# H5 前端登录态与页面准入清单

> 范围：`h5/` 端全部路由 + 对应后端接口的登录校验
> 依据：`h5/src/router/*.js`、`h5/src/router/index.js`、`h5/src/utils/request.js`、`server/leomall-wx-api/.../web/*.java`、`server/leomall-wx-api/.../annotation/support/LoginUserHandlerMethodArgumentResolver.java`
> 生成时间：2026-12-04

---

## 0. 判定机制（三层，缺一层就会漏）

| 层 | 位置 | 规则 | 特点 |
|---|---|---|---|
| ① 路由守卫 | `router/index.js:16-25` | 读 `localStorage.Authorization`，为空且 `to.meta.login` 为真 → `next({name:'login', query:{redirect: to.name}})` | **只判断 token 是否存在**，不校验有效性 |
| ② axios 拦截器 | `utils/request.js:77-83` | 业务码 `errno === 501` → `showFailToast('请登录')`，1.5s 后 `window.location = '#/login/'` | 按接口结果兜底，**不看页面** |
| ③ 后端 | `LoginUserHandlerMethodArgumentResolver.java:45-47` | 请求头 `X-Leomall-Token` 缺失/验签失败 → 返回 `userId = null`，控制器 `ResponseUtil.unlogin()`（`= fail(501,"请登录")`，`ResponseUtil.java:128-130`） | 真正的安全边界 |

**关键事实**：部分接口虽然带 `@LoginUser`，但 `userId == null` 时**不返回 501**（可选登录），例如首页 `/home/index`、`/goods/detail`、`/goods/list`、`/topic/detail`、`/search/index`。这类接口支撑了「游客可浏览」。

> 前端三层结构只承担**体验拦截**：localStorage 里的 `Authorization` 是用户可手写的，绕过它只会在接口处吃 501。安全边界始终在服务端 `@LoginUser`。

---

## 1. 页面准入总表

图例：**A = 路由硬拦截**（未登录进不去）；**B = 路由放行但接口 501 弹回登录**（等效需登录，属漏标）；**C = 完全免登录**；**D = 页面免登录、动作需登录**

### 1.1 A 类：路由层强制登录（`meta.login: true`）

| 路由 | 页面 | 标记位置 |
|---|---|---|
| `/order` | 购物车（tabbar 页） | `router/order.js:8` |
| `/user` | 我的（tabbar 页） | `router/user.js:26` |
| `/user/collect` | 我的收藏 | `router/user.js:36` |
| `/user/address` | 收货地址列表 | `router/user.js:43` |
| `/user/address/edit` | 地址新增/编辑 | `router/user.js:52` |
| `/user/information` | 个人信息设置 | `router/user.js:76` |

### 1.2 B 类：路由没标 `login`，但接口需要登录（进页面后被打回）

| 路由 | 首个/关键 501 接口 | 证据 |
|---|---|---|
| `/order/checkout` | `GET /cart/checkout` | `checkout.vue:85` |
| `/order/order-detail` | `order/detail`、`order/delete`、`confirm`、`cancel`、`refund` | `order-detail/index.vue:89-95` |
| `/order/payment` | `order/detail`、`order/prepay`、`order/h5pay` | `payment/index.vue:42` |
| `/user/order/list/:active` | `GET /order/list` | `order-list/index.vue:73` |
| `/user/coupon/list/:active` | `GET /coupon/mylist` | `coupon-list/index.vue:48` |
| `/user/refund/list` | `GET /aftersale/list` | `refund-list/index.vue:47` |
| `/user/feedback` | `POST /feedback/submit`（**填完点提交才 501**） | `module-feedback/index.vue:33` |
| `/user/information/setMobile` | `POST /auth/captcha`（该接口要求登录，`WxAuthController.java:346-349`） | `set-mobile/index.vue:45` |
| `/user/information/setNickname` | `POST /auth/profile` | `set-nickname/index.vue:14` |
| `/user/information/setPassword` | `POST /auth/captcha` + `POST /auth/reset` | `set-password/index.vue:54` |

### 1.3 C 类：完全免登录

| 路由 | 依据 |
|---|---|
| `/` | `home/index` 无 501 分支，游客可拿完整首页数据 |
| `/items`（分类首页） | `catalog/*` 全部无 `@LoginUser` |
| `/items/search` | `search/index` 可选登录（只影响搜索历史）；`clearhistory` 需登录但页面未调用 |
| `/items/category`、`/items/hot`、`/items/new` | `goods/list` 可选登录 |
| `/items/groupon` | `groupon/list` 无 `@LoginUser` |
| `/items/brand/:brandId`、`/items/brand-list` | `brand/*` 无 `@LoginUser` |
| `/items/topic/:topicId`、`/items/topic-list` | `topic/detail` 可选登录 |
| `/items/detail/:itemId` | `goods/detail` 可选登录；游客**主动跳过**购物车角标请求（`detail/index.vue:198-203`） |
| `/items/seckill` | `seckill/list`、`seckill/info/{id}` 公开 |
| `/login` 及 `registerGetCode`、`registerSubmit/:phone`、`registerStatus/:status`、`forget`、`forget/reset`、`forget/reset/:status` | 认证流程本身 |
| `/user/help` | `issue/list` 无 `@LoginUser` |
| `/user/server` | 纯静态组件，无接口调用 |
| `/order/payment/:status` | 纯静态结果页，无接口调用 |

### 1.4 D 类：页面能进，动作触发登录

| 场景 | 行为 | 证据 |
|---|---|---|
| 首页「领取优惠券」 | 游客点击 → `coupon/receive` 返 501 → toast + 1.5s 强跳登录 | `tabbar-home.vue:205` |
| 详情页「收藏 / 加入购物车 / 立即购买」 | 无前置判断 → 501 → 强跳登录（已选 SKU/数量丢失） | `detail/index.vue:210、286、316` |
| 秒杀页「立即抢」 | `silentError: true`，501 只 toast「请登录」，**不跳转** | `seckill/index.vue:103` |
| 智能导购悬浮球（`App.vue` 全局常驻） | 未登录发送只推系统气泡、不发请求 | `AgentChat/index.vue:317-322` |

---

## 2. 问题清单

优先级：**P0** = 逻辑/安全风险，**P1** = 体验明显受损，**P2** = 代码卫生与可维护性。

### P0-01 前端拦截不等于安全边界，任何人都能"绕过"进 A 类页面

- **位置**：`router/index.js:17-19`
- **现象**：守卫只做 `!Authorization` 判断，只要在控制台手写 `localStorage.setItem('Authorization','x')`，`/user`、`/order`、`/user/address` 全部放行。
- **影响**：页面照常渲染（数据为空或接口 501），用户会看到空白「我的」页、空地址簿，产生"数据丢了"的误判；A 类页面实际上只是 UI 层门禁。
- **结论/建议**：这不是漏洞（后端 `@LoginUser` 兜住了），但需要在文档中明确"前端守卫仅优化体验"；若要更严谨，可让 `/auth/info` 在进入 A 类页面后校验一次，失败即清 token 并回登录。

### P1-01 `redirect` 参数是死的，被踢回登录后回不到原页面

- **位置**：守卫 `router/index.js:21-23` 写入 `query: { redirect: to.name }` → 登录成功 `login.vue:135-137` 固定 `window.location = '#/user/'`
- **现象**：从购物车被踢出 → 登录 → 落在「我的」页，需手动再点一次购物车。`query.redirect` 从未被读取。
- **影响**：主流程断裂（详情页"立即购买"→ 登录 → 落到「我的」→ 用户放弃）。
- **建议**：`routerRedirect()` 改为优先消费 `this.$route.query.redirect`，按 name 回跳，无值再回首页。

### P1-02 10 个二级路由漏标 `meta.login`（第 1.2 节全部）

- **位置**：`router/order.js:17-37`、`router/user.js:57-111`
- **现象**：`/order/checkout`、`/order/order-detail`、`/order/payment`、`/user/order/list/:active`、`/user/coupon/list/:active`、`/user/refund/list`、`/user/feedback`、`/user/information/set*` 均可被游客直接打开，靠接口 501 才弹走。
- **影响**：
  - `/user/feedback` 最典型：游客能完整填写表单，点「提交」才被弹去登录，**已输入内容全部丢失**。
  - 订单/优惠券/退款列表：页面先渲染骨架屏再被踢走，体验闪断。
- **建议**：以上路由统一补 `meta.login: true`，让拦截发生在进入前。

### P1-03 动作级鉴权无前置判断，靠后端 501 兜底

- **位置**：`detail/index.vue:210（收藏）、286（加入购物车）、316（立即购买）`；`tabbar-home.vue:205（领券）`
- **现象**：这四处都不检查登录态，直接发请求。
- **影响**：详情页游客点了「立即购买」→ 已选 SKU、数量、弹窗状态随跳转全部丢失；返回后需重新选规格。
- **建议**：动作前统一走一个 `ensureLogin()`（存在 `Authorization` 则放行，否则 `this.$router.push({name:'login', query:{redirect:...}})` 并保留当前选择）。

### P1-04 秒杀页的 501 处理与全站不一致

- **位置**：`seckill/index.vue:103、114` 传 `silentError: true`
- **现象**：其余页面 501 → toast + 强跳登录；秒杀只 toast「请登录」并停留在原页。
- **影响**：游客可反复点「立即抢」，每次只弹一句提示，既无引导也无跳转，形成"点了没反应"的死循环观感。
- **建议**：`silentError` 保留（避免限流 429 被误报），但业务码为 501 时应单独走登录引导（toast + 跳转或弹确认框）。

### P1-05 多个 501 并发时重复 toast + 重复跳转

- **位置**：`request.js:77-83`，每个 501 响应独立执行 `showFailToast` 与 `setTimeout`
- **现象**：一个页面并发 3 个需登录接口（如 `/user` 页同时拉 `user/index` 与订单角标），会连弹 3 次「请登录」、排 3 个跳转定时器。
- **影响**：toast 叠加、跳转被重复触发，观感混乱；跳转时机不可控。
- **建议**：加模块级 `let redirecting = false` 去重，首次 501 才 toast + 跳转，其余静默 reject。

### P2-01 路由 `meta` 的 header 逻辑会吞掉 `title`

- **位置**：`router/index.js:26-33`
- **现象**：条件要求 `meta` 非空 **且** `meta.showHeader` 已定义才提交 meta；只写了 `title` 没写 `showHeader` 的路由（如 `/items/seckill` 的 `meta:{title:'限时秒杀'}`、`/user/collect` 的 `meta:{login:true}`）会落到 `else` 分支，被重置成 `{showHeader:true, title:""}`。
- **影响**：这些页面配置了标题却永远显示空标题栏，配置形同虚设。
- **建议**：拆成"是否显示 header"与"标题取值"两个独立判断，`title` 缺省才置空。

### P2-02 `/user` 的 header 标题写成「购物车」

- **位置**：`router/user.js:28`，`title: "购物车"`
- **原因**：从 `router/order.js:10` 复制粘贴未改。
- **影响**：若该页显示 header（当前 `showHeader:false` 掩盖了问题），标题会错；同时说明这套 meta 配置缺校对。
- **建议**：改为「我的」。

### P2-03 登录态只判"有无"，不判"有效"，且失效清理不统一

- **位置**：守卫 `router/index.js:20`；清理仅出现在 `request.js:107-109`（**HTTP 401**）与 `user-information-set/index.vue:87`（主动退出）
- **现象**：token 过期后 `localStorage` 仍在，守卫继续放行；接口返回**业务码 501**时并不清 token（只有 HTTP 401 才清），于是过期 token 长期残留、反复 501。
- **影响**：用户持续被弹「请登录」→ 跳登录，但本地脏 token 一直在，登录页之外的页面反复闪断。
- **建议**：业务码 501 与 HTTP 401 都统一清 `Authorization`（可保留 `avatar/nickName` 以免"我的"页头像丢失），并集中到一个 `clearAuth()`。

### P2-04 死代码：`/user` 页的未登录分支永远走不到

- **位置**：`tabbar-user.vue:29-32` 的 `getLoginStatus()` / `isLogin`
- **原因**：`/user` 已 `login: true`，匿名根本进不来。
- **建议**：删除或改为"token 失效时"的降级显示，避免误导后续维护者以为该页支持游客。

### P2-05 两处"防 501"的写法不统一，容易漏

- **位置**：`detail/index.vue:198`（`if (this.isLogin)`）、`tabbar-user-order.vue:70-71`（`if (!localStorage.getItem('Authorization')) return`）
- **现象**：同一件事（避免游客触发 501 全局跳转）用两套判断，且判定时机不同（`data()` 初始化 vs `init()`）。
- **建议**：抽 `utils/auth.js` 暴露 `isLoggedIn()` / `ensureLogin(router)`，全站统一。

### P2-06 兜底路由静默重定向，掩盖错误链接

- **位置**：`router/home.js:16-21`，`/:pathMatch(.*)*` → `home`
- **现象**：任何拼错路径都被静默送回首页，无提示、无日志。
- **影响**：调试期难以发现路由错误（比如上文那些漏标页面被手输错路径时）。
- **建议**：保留兜底，但加一条 `console.warn` 或在 dev 环境提示。

---

## 3. 复现步骤（逐条验证）

1. 浏览器控制台执行 `localStorage.clear()`，刷新。
2. **A 类**：访问 `#/order`、`#/user`、`#/user/collect`、`#/user/address`、`#/user/address/edit`、`#/user/information` → 应立刻跳到 `#/login?redirect=xxx`。
3. **B 类**：访问 `#/order/checkout`、`#/user/order/list/0`、`#/user/coupon/list/0`、`#/user/refund/list`、`#/user/information/setPassword` → 页面能打开，随即 1.5s 内被弹到登录页（P1-02）。
4. **P1-01**：从 `#/order` 被踢 → 登录 → 观察落点是 `#/user` 而非购物车。
5. **P1-03**：匿名打开 `#/items/detail/1` → 选规格 → 点「立即购买」→ 被弹登录，返回后规格需重选。
6. **P1-04**：匿名打开 `#/items/seckill` → 点「立即抢」→ 仅 toast「请登录」，页面不跳。
7. **P1-05**：匿名访问 `#/user`（手写假 token 绕过守卫）→ 观察多条「请登录」toast。
8. **P2-03**：登录后手动把 `Authorization` 改成随机串 → 打开 A 类页面 → 接口 501 反复弹登录，`localStorage` 中脏 token 仍在。

---

## 4. 建议改动（参考，未落盘）

```js
// router/index.js —— 守卫（P1-01 / P1-05 / P2-03 一并处理）
let redirecting = false
RouterModel.beforeEach((to, from, next) => {
  const { Authorization } = getLocalStorage('Authorization')
  if (!Authorization && to.meta.login) {
    next({ name: 'login', query: { redirect: to.name } })
    return
  }
  next()
})
```

```js
// views/login/login.vue —— 消费 redirect（P1-01）
routerRedirect() {
  const name = this.$route.query.redirect
  if (name && name !== 'login') {
    this.$router.replace({ name })
    return
  }
  this.$router.replace({ name: 'user' })
}
```

```js
// router/order.js & router/user.js —— 补齐漏标（P1-02）
// /order/checkout、/order/order-detail、/order/payment
// /user/order/list/:active、/user/coupon/list/:active、/user/refund/list
// /user/feedback、/user/information/setMobile、setNickname、setPassword
// 统一加：meta: { login: true }
```

```js
// utils/request.js —— 501 去重 + 清脏 token（P1-05 / P2-03）
if (res.errno === 501) {
  clearAuth()                       // 统一清理 Authorization
  if (!redirecting) {
    redirecting = true
    showFailToast('请登录')
    setTimeout(() => { window.location = '#/login/'; redirecting = false }, 1500)
  }
  return Promise.reject('error')
}
```

---

## 5. 附：后端接口登录要求速查

| 控制器 | 游客可用（nullable `@LoginUser`） | 需登录（`userId==null` → 501） |
|---|---|---|
| `WxHomeController` | `index`、`cache`、`about` | — |
| `WxGoodsController` | `detail`、`list`、`category`、`related`、`count` | — |
| `WxSearchController` | `index`、`helper` | `clearhistory` |
| `WxTopicController` | `list`、`detail`、`related` | — |
| `WxGrouponController` | `list`、`join` | `detail`、`my` |
| `WxSeckillController` | `list`、`info` | `claim`、`result` |
| `WxCouponController` | `list` | `mylist`、`selectlist`、`receive`、`exchange` |
| `WxCartController` | — | `index`、`add`、`fastadd`、`update`、`checked`、`delete`、`goodscount`、`checkout` |
| `WxOrderController` | — | 除 `pay-notify`（支付回调）外全部 |
| `WxAddressController` | — | `list`、`detail`、`save`、`delete` |
| `WxUserController` | — | `index` |
| `WxAuthController` | `login`、`login_by_weixin`、`regCaptcha`、`register`、`reset` | `captcha`、`resetPhone`、`profile`、`bindPhone`、`logout`、`info` |
| `WxCollectController` | — | `list`、`addordelete` |
| `WxFeedbackController` | — | `submit` |
| `WxAftersaleController` | — | `list`、`detail`、`submit`、`cancel` |
| `WxAgentController` | — | `chat`、`chat/stream`、`sessions`、`history`、`clear`、`click` |
| `WxStorageController` | `fetch`、`download` | `upload` |
| `WxCatalogController` / `WxBrandController` / `WxIssueController` / `WxIndexController` | 全部 | — |

---

## 6. 修复记录（2026-12-04）

### 6.1 策略变更：全站默认需登录（deny by default）

`h5/src/router/index.js` 的守卫从"按 `meta.login` 按需拦截"改为**白名单默认拒绝**：

- 只放行认证页：`/login` 及其子路径（`/login/registerGetCode`、`registerSubmit/:phone`、`registerStatus/:status`、`forget`、`forget/reset`…），否则登录页会被自己拦成死循环；
- 其余 30+ 路由（含原先 C 类的首页、分类、搜索、商品详情、秒杀、帮助、客服、支付结果页）**一律要求登录**；
- 新增路由天然受保护，不再依赖人工打 `meta.login`——这正是改造前漏标 10 条的根因。

`meta.login` 标记保留在各路由上作为声明，但守卫已不再读取它（唯一准入依据是 `isAuthPath`）。删除这 10 条漏标已不再必要。

### 6.2 问题逐条状态

| 编号 | 状态 | 修复方式 | 文件 |
|---|---|---|---|
| P0-01 守卫可被控制台伪造 token 绕过 | 已缓解 | 守卫仍只判存在性，但服务端 501 现在会**清 token + 带回跳地址送回登录页**，假 token 只能在首个接口返回前"闪一下" | `utils/request.js`、`utils/login-state.js` |
| P1-01 `redirect` 参数失效 | 已修 | 守卫改传 `to.fullPath`（含 query 与动态参数）；登录成功 `routerRedirect()` 读取并校验后 `$router.replace()` 原路返回，非法目标回 `/user/` | `router/index.js`、`views/login/login.vue` |
| P1-02 10 条路由漏标 `meta.login` | 已修 | 默认拒绝后不再需要逐条标记，全部自动要求登录 | `router/index.js` |
| P1-03 动作级鉴权无前置判断 | 已缓解 | 匿名用户已进不了任何商品页，问题面消失；登录失效场景由 501/401 统一收口 | 同上 |
| P1-04 秒杀页 501 只 toast 不跳转 | 已修 | `onClaim` 的 catch 里判 `errno === 501` 时调用 `redirectToLogin()` | `views/items/seckill/index.vue` |
| P1-05 并发 501 重复 toast / 重复跳转 | 已修 | 跳转去重收敛到 `redirectToLogin()` 的模块级 `redirecting` 标志 | `utils/login-state.js` |
| P2-01 header 逻辑吞掉 `title` | 已修 | `applyHeader()` 拆成"`showHeader` 缺省为 true"与"`title` 缺省为空串"两个独立判断，`/items/seckill` 的「限时秒杀」能正常显示 | `router/index.js` |
| P2-02 `/user` 标题写成「购物车」 | 已修 | 改为「我的」 | `router/user.js` |
| P2-03 只判 token 有无、501 不清脏 token | 已修 | `clearAuth()` 在 501 与 HTTP 401 两条链路都执行；401 从"弹对话框"改为"回登录页" | `utils/login-state.js`、`utils/request.js` |
| P2-04 `/user` 匿名分支是死代码 | 已修 | 删除 `isLogin` 数据与 `getLoginStatus()`；同步删除 `user-header` 里从未使用的 `isLogin` prop | `views/user/tabbar-user.vue`、`tabbar-user-header.vue` |
| P2-05 三处"防 501"写法不统一 | 已修 | 新增 `utils/login-state.js` 作为唯一入口（`isLoggedIn` / `clearAuth` / `isAuthPath` / `currentHashPath` / `redirectToLogin`），detail、tabbar-user-order、AgentChat 全部改为调用它 | `utils/login-state.js` + 4 个调用点 |
| P2-06 兜底路由静默重定向 | 已修 | 兜底改为函数式 `redirect`，dev 环境 `console.warn` 打出未匹配路径 | `router/home.js` |

### 6.3 新增文件

`h5/src/utils/login-state.js`（原有 `utils/auth.js` 是 admin 遗留的 Cookie 工具、无人引用，未改动）。

### 6.4 验证

- `npx vite build` 通过（输出到临时目录，未触碰 `dist/`）。
- 手工验证路径：清空 `localStorage` → 访问 `#/order` → `#/login?redirect=/order` → 登录 → 回到购物车；访问 `#/items/detail/3` → 登录 → 回到该商品页。

### 6.5 关键：改 `src` 不会自动生效，必须重建 + 同步到 `www/h5`

`http://localhost/` 由 Docker 容器 `leomall-nginx` 提供（`0.0.0.0:80->80`），它的站点根目录是**宿主机挂载**：

```
bind C:\...\LeoMall\deploy\cloud\package\www  ->  /usr/share/nginx/www   (RW=false)
```

配合 `nginx/leomall.conf:66-70` 的 `root /usr/share/nginx/www/h5`，结论是：

- **真正被浏览器加载的是 `deploy/cloud/package/www/h5`，不是 `h5/src`，也不是 `h5/dist`**；
- 只改 `src` → 页面毫无变化（本次"改动未生效"就是这个原因，`www/h5/index.html` 停留在 2026-12-03 09:44 的旧构建）；
- `h5/dist` 只是构建中间产物，需要额外同步过去。

生效三步（改完代码后必做）：

```powershell
cd h5
npm run build                     # 产出 h5/dist
# 确认产物完整再同步，避免"构建失败 → 空目录覆盖线上"
robocopy .\dist ..\deploy\cloud\package\www\h5 /MIR /NFL /NDL /NJH /NJS
```

`/MIR` 会删除目标里多出来的旧 hash 文件，属于预期清理；但它也会把"没构建出来的空目录"照搬过去，
所以**执行前必须确认 `dist/index.html` 存在**（曾因一次构建中断导致线上短暂 403）。

浏览器侧：`index.html` 无 Cache-Control，可能被启发式缓存，改版后需 `Ctrl+Shift+R` 强刷；
静态资源带 hash，文件名变化即强制拉新。

### 6.6 智能导购悬浮球的展示条件

`App.vue` 的 `<agent-chat>` 改为 `v-if="showAgentChat"`，**只在认证页（`/login` 及其子路径）隐藏**，
其余页面一律展示，与登录态无关：

```js
showAgentChat() {
  return !/^\/login(\/|$)/.test(this.$route.path);
}
```

用 `v-if` 而非 `v-show`：离开登录页时组件重建，`created()` 会按 `localStorage` 的
`agentSessionId` + `isLoggedIn()` 重新 `restoreHistory()`，会话不丢。

验证（无头 Edge，`--dump-dom`）：

| 场景 | 结果 |
|---|---|
| 清空存储访问 `#/login` | 登录页，**无** `class="agent-chat"` |
| 清空存储访问 `#/` | 被守卫送到登录页，**无** 悬浮球 |
| 清空存储访问 `#/items` / `#/order` | 同上（登录页，无悬浮球） |
| 清空存储访问 `#/login/registerGetCode` | 正常渲染注册页（白名单生效，未自锁） |
| 注入 token 后访问 `#/items` | 分类页正常渲染，**有** `class="agent-chat"` |

已知代价：首次未登录访问任意业务路径时，根组件会先按 `START_LOCATION`（`/`）渲染一帧，
悬浮球有极短残影随即被登录页替换。若要彻底消除，可改为 `router.isReady()` 之后再 `app.mount('#app')`。



