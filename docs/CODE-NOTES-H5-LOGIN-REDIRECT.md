# H5 未登录访问 `#/order` → `#/login?redirect=cart` 全链路

> 复现现象：浏览器输入 `http://localhost/#/order`，地址栏变为 `http://localhost/#/login?redirect=cart`，购物车页面未渲染。
> 本文档逐段给出触发点、代码路径与行号，结论均可对照源码验证；未验证的 VR4 内部行为已单独标注。

---

## 1. 先提取事实（现象能反推出什么）

| 观察到的现象 | 能确定的事实 | 证据 |
|---|---|---|
| `#/order` 没有渲染购物车 | 导航在**组件创建前**就被中止，没发出任何购物车接口请求 | `router/index.js:16-25` 守卫在导航确认前执行 |
| 跳转后 query 是 `redirect=cart`，不是 `redirect=order` | 守卫传的是 **route name**，不是 path | `router/index.js:22` `query:{redirect: to.name}` + `router/order.js:6-7` `path:'/order', name:'cart'` |
| URL 形态是 `#/login?redirect=cart`（query 在 `#` 之内） | 项目用 **hash 模式**，query 属于 hash 片段的一部分，不发给服务端 | `router/index.js:12` `createWebHashHistory()` |
| 访问的是 80 端口且能拿到页面 | 不是 vite dev（默认 6255），而是 nginx 托管的 h5 静态产物 | `vite.config.mjs:39` port 6255；`deploy/cloud/nginx/leomall.conf:43` listen 80，`:66-70` root h5 + `try_files ... /index.html` |
| 登录页没有顶部返回栏、没有底部 tabbar | 第二次导航（到 login）命中 header 逻辑，且 login 路由不带 `tabbar` 命名视图 | `router/login.js:4-7` `showHeader:false`；`App.vue:27` 命名视图出口 |

---

## 2. 链路总览（S0 → S6）

```
S0 浏览器输入 http://localhost/#/order
   └─ 服务端只收到 GET /（# 之后不发给服务端）→ nginx 返回 index.html
      deploy/cloud/nginx/leomall.conf:66-70

S1 index.html 加载入口
   └─ <script type="module" src="/src/main.js">   h5/index.html:22

S2 main.js 创建应用并安装路由
   └─ app.use(store) main.js:34 → app.use(router) main.js:35 → app.mount('#app') main.js:46

S3 路由实例化（hash 模式），安装完成即开始"首次导航"
   └─ createRouter({ history: createWebHashHistory(), routes: [...] })  router/index.js:11-14
      /order 命中 order.js:5-16，name=cart，meta.login=true

S4 全局前置守卫拦截
   └─ RouterModel.beforeEach  router/index.js:16
      读 localStorage.Authorization（null）→ to.meta.login 为 true
      → next({ name:'login', query:{ redirect: to.name } })  router/index.js:22
      → 本次导航被中止，购物车组件不创建

S5 重定向解析：name=login → path=/login，query 序列化进 hash
   └─ login.js:2-10 → 地址栏变为 #/login?redirect=cart

S6 第二次导航（login）再次过守卫
   └─ meta.login 未定义 → 放行；meta 有 showHeader:false → commit CHANGE_HEADER
      router/index.js:27-33 → store/mutations.js:4-7 → Header/index.vue:19-23 隐藏顶栏
      → 渲染 views/login/login.vue
```

---

## 3. 逐段拆解

### 3.1 请求层：`#` 之后的内容不会到达服务端

`http://localhost/#/order` 中的 `#/order` 是 URI fragment，浏览器不会把它放进 HTTP 请求行。服务端实际只收到 `GET /`。

nginx 的 h5 站点配置：

```nginx
root /usr/share/nginx/www/h5;      # deploy/cloud/nginx/leomall.conf:66
index index.html;                  # :67
location / {
    try_files $uri $uri/ /index.html;   # :68-70
}
```

所以无论访问 `/` 还是 `/anything`，返回的都是 `index.html`。这也是 hash 模式的最大好处：**不需要服务端 history fallback 规则**（history 模式才需要 `try_files` 兜底，且要保证兜底不抢走静态资源）。

### 3.2 启动层：`main.js` 把 router 装进 app

```js
// h5/src/main.js:21-46（节选）
const app = createApp(App);        // :21
app.use(store);                    // :34
app.use(router);                   // :35
app.use(Vant);                     // :36
app.mount('#app');                 // :46
```

`main.js:3` 的 `import router from './router'` 会执行 `router/index.js` 整个模块：创建 router 实例、注册 `beforeEach`。也就是说 **守卫在 `app.use(router)` 之前就已注册**，首次导航一定经过它。

`App.vue` 的骨架决定了后面的渲染表现：

```html
<!-- h5/src/App.vue:11-34（节选） -->
<div id="app">
  <v-header></v-header>                                  <!-- :13 顶栏，v-show 控制 -->
  <router-view v-slot="{ Component }">                   <!-- :20 主出口 -->
    <keep-alive :include="['tabbar-home','tabbar-catalog','search-view','tabbar-user']">
      <component :is="Component" class="view-router"/>   <!-- :22 登录页不在 include 里 -->
    </keep-alive>
  </router-view>
  <router-view name="tabbar"></router-view>               <!-- :27 底部 tabbar 命名视图 -->
  <agent-chat></agent-chat>                              <!-- :34 全局单例悬浮球 -->
</div>
```

### 3.3 路由层：`/order` 到底匹配到哪条记录

```js
// h5/src/router/index.js:1-14
import { createRouter, createWebHashHistory } from 'vue-router';   // :1
...
const RouterModel = createRouter({                                  // :11
  history: createWebHashHistory(),                                  // :12
  routes: [...home, ...items, ...user, ...order, ...login]           // :13
});
```

```js
// h5/src/router/order.js:4-16
{
  path: '/order',
  name: 'cart',            // ← redirect=cart 的来源就在这一行
  meta: {
    login: true,           // ← 守卫判断的依据
    showHeader: false,
    title: "购物车"
  },
  components: {
    default: () => import('@/views/order/tabbar-cart'),   // 懒加载：被拦截时不会加载该 chunk
    tabbar: Tabbar
  }
}
```

要点：

- `name: 'cart'`（购物车）与 `path: '/order'` 名称不一致，是历史命名（litemall 时代购物车就叫 cart）。所以 URL 里出现 `redirect=cart` 属于**预期结果**，不是拼错。
- `component` 是箭头函数形式的**懒加载**。守卫在导航确认前拦截，`import('@/views/order/tabbar-cart')` 根本不会执行 → 网络面板里看不到该 chunk，也不会请求 `cart/index`。

### 3.4 守卫层：逐行读 `router/index.js:16-35`

```js
16  RouterModel.beforeEach((to, from, next) => {
17    const { Authorization } = getLocalStorage(
18      'Authorization'
19    );
20    if (!Authorization) {
21      if (to.meta.login) {
22        next({ name: 'login', query: { redirect: to.name } });
23        return;
24      }
25    }
26    //页面顶部菜单拦截
27    let emptyObj=JSON.stringify(to.meta) == "{}";
28    let undefinedObj=typeof(to.meta.showHeader)=="undefined";
29    if(!emptyObj&&!undefinedObj){
30      store.commit("CHANGE_HEADER",to.meta);
31    }else{
32      store.commit("CHANGE_HEADER",{showHeader:true,title:""});
33    }
34    next();
35  });
```

逐行：

| 行 | 逻辑 | 本例取值 |
|---|---|---|
| 16 | VR4 仍支持"第三参 next"的老式守卫写法（内部会包装成 promise 风格） | 首次导航 `from` 是 `START_LOCATION`（`undefined`） |
| 17-19 | `getLocalStorage` 不是直接返回字符串，而是返回**对象**：`{ Authorization: localStorage.getItem(...) \|\| null }`（见下） | `{ Authorization: null }` |
| 20 | 判空。空串、null 均为假 | `!null === true` |
| 21 | 第二层条件：只有路由声明了 `meta.login` 才拦 | `to.meta.login === true` |
| 22 | **核心一行**：跳到 name=`login` 并携带 query | `query = { redirect: 'cart' }` |
| 23 | `return` 中止本次导航。注意 `next(...)` 已调用，这里的 return 只是不再执行下面的 header 逻辑 | 因此 `/order` 期间 header 保持默认（`showHeader:true,title:''`） |
| 27-28 | `to.meta` 非空 **且** `showHeader` 已定义 | login 的 meta `{showHeader:false,title:"登录"}`：`emptyObj=false`，`undefinedObj=false` |
| 29-30 | 两个条件都满足才把整个 meta 交给 mutation | 本例命中，写入 `showHeader:false`、`title:"登录"` |
| 31-33 | 否则**重置**为 `{showHeader:true,title:""}` —— 这一分支会吞掉只写了 `title` 的路由标题（见问题 P2-01） | 本例未走 |
| 34 | 导航放行 | 渲染登录页 |

`getLocalStorage` 的真实实现（这也是"为什么解构不会报 TypeError"的原因）：

```js
// h5/src/utils/local-storage.js:1-7
export const getLocalStorage = (...args) => {
  const storage = {};
  args.forEach(arg => {
    storage[arg] = window.localStorage.getItem(arg) || null;   // 缺 key → null
  });
  return storage;                                              // 永远返回对象
};
```

对比一下 `detail/index.vue:113` 和 `tabbar-user-order.vue:71`：那里直接用了 `localStorage.getItem(...)`（原始字符串/null），同一件事两种写法（问题 P2-05）。

### 3.5 重定向解析：`next({name:'login', query})` 如何变成 `#/login?redirect=cart`

1. `name: 'login'` 对应：

   ```js
   // h5/src/router/login.js:2-10
   { path: '/login', name: 'login', meta: { showHeader: false, title: "登录" },
     component: () => import('@/views/login/login') }
   ```

2. VR4 把 `query` 规范化后序列化进 URL。hash 模式下整段 location 写在 `#` 后：`#/login?redirect=cart`。
3. 因为 hash 变了，浏览器**不会重新请求页面**（同文档仅 fragment 变化），只在 `window.location.hash` 层面更新 → 触发路由内部监听 → 进入第二次导航。

> 未实测项：这次重定向在 history 里是 push 还是 replace，取决于 VR4 内部对"守卫返回 location"的处理（首次导航与后续导航可能不同）。可直接按一次浏览器返回键验证：若一次返回就离开站点，说明初始那次被 replace；若退回 `#/order` 又被拦回登录，说明是 push。本文不做臆断。

### 3.6 第二次导航：login 为何能过

- `to.meta.login` 未定义（`login.js:3-7` 只有 `showHeader` 和 `title`）→ 第 21 行条件不成立 → 不被拦。
- 走 header 分支：`showHeader:false` 提交进 store：

  ```js
  // h5/src/store/mutations.js:4-7
  [types.CHANGE_HEADER] (state, payload) => {
    state.showHeader = payload.showHeader;
    state.title = payload.title;
  }
  ```

  ```js
  // h5/src/components/Header/index.vue:19-23
  computed: {
    showHeader: function () {
      let header = this.$store.getters.showHeader;   // store/getters.js:1
      this.title = this.$store.getters.titleHeader;  // store/getters.js:3
      return header
    }
  }
  ```

  模板 `Header/index.vue:3` 是 `v-show="showHeader"` → 顶栏隐藏，所以登录页看起来是整屏。

- 渲染：`App.vue:20-24` 的 router-view 输出 login 组件；`keep-alive` 的 include 里没有登录页 → 每次进入都重新创建（符合"登录表单不保留旧输入"的预期）。
- `App.vue:27` 的命名视图 `tabbar` 在 login 路由中没有对应组件 → 底部 tabbar 不出现。
- `App.vue:34` 的 `<agent-chat>` 与路由无关，**登录页上悬浮球依然存在**；但 `AgentChat/index.vue:317-322` 在未登录时不会发请求。

### 3.7 登录成功之后：`redirect=cart` 被丢弃

```js
// h5/src/views/login/login.vue:106-112
setLocalStorage({
  Authorization: res.data.data.token,   // 写入 localStorage
  avatar: this.userInfo.avatarUrl,
  nickName: this.userInfo.nickName
});
this.routerRedirect();
```

```js
// h5/src/views/login/login.vue:134-137
routerRedirect() {
  window.location = '#/user/';     // ← 固定回「我的」，从不读 query.redirect
}
```

细节：

- `window.location = '#/user/'` 是给 location 赋值一个**相对 URL**，浏览器把它解析成"同文档、只换 hash"，页面不重载，只触发 hash 变化 → 路由新导航到 `/user`。
- `/user` 有 `meta.login:true`，此时 `Authorization` 已存在 → 放行（`router/user.js:22-31`）。
- 路径带尾斜杠 `/user/` 仍能匹配 `/user`，因为 VR4 默认 `strict: false`，允许尾斜杠差异。
- **`this.$route.query.redirect` 全程无人读取** → 用户从购物车被踢出，登录后落到「我的」，需要再点一次购物车。这就是问题清单里的 **P1-01**，本现象是它的最直接证据。

### 3.8 对照：另一条也通向登录页的链路（接口 501）

如果绕过守卫（例如手写假 token）进到页面，再由接口触发，终点相同但路径不同：

```
业务请求 → utils/request.js:26-37 塞 X-Leomall-Token
        → 后端 LoginUserHandlerMethodArgumentResolver.java:45-47 取不到/验不过 → userId=null
        → 控制器 ResponseUtil.unlogin()（ResponseUtil.java:128-130）→ {errno:501, errmsg:"请登录"}
        → utils/request.js:77-83 → showFailToast('请登录') + setTimeout(1500) → window.location = '#/login/'
```

差异点：

| | 路由守卫那条 | 接口 501 那条 |
|---|---|---|
| 触发时机 | 组件创建前，页面根本不渲染 | 页面已渲染，首个请求返回后 |
| 是否带 redirect | 带（`?redirect=cart`），但登录页不读 | **完全不带**，连参数都没有 |
| 跳转方式 | 路由内部重定向 | `window.location` 硬改 hash |
| 去重 | 每次导航只触发一次 | 并发多个 501 会重复 toast + 重复定时器（问题 P1-05） |

---

## 4. 五个容易读错的地方

1. **`redirect=cart` 不是 bug**：它来自 `order.js:6 name:'cart'`，用 name 而非 path 是 `index.js:22` 的设计。
2. **query 在 `#` 后面**：hash 模式下 `?redirect=cart` 属于 fragment，服务端永远看不到，刷新页面也不会丢（仍可从 `this.$route.query` 读到）。
3. **守卫不是"跳转"，是"中止 + 重定向"**：`/order` 那次导航从未 confirm，所以购物车组件的 `created/mounted` 不执行，`tabbar-cart` 的 chunk 也不会被下载。
4. **`getLocalStorage` 返回对象**：`const { Authorization } = ...` 拿的是解构值；它不是读原始字符串，所以天然不会因为 key 不存在而抛 TypeError。
5. **登录页不受 `meta.login` 约束**：`login.js` 没写 `login:true`，否则会自己拦自己形成死循环。

---

## 5. 自己验证的方法

1. **看导航是否真的被中止**：DevTools → Network，过滤 `tabbar-cart` 或 `cart`，重新输入 `#/order`，应无该 chunk、无 `/cart/index` 请求。
2. **看守卫入参**：在 `router/index.js:16` 打断点，检查 `to.fullPath`（`/order`）、`to.name`（`cart`）、`to.meta`（`{login:true,showHeader:false,title:"购物车"}`）、`from`（`undefined`，首次导航）。
3. **看第二次导航**：在 `router/index.js:20` 再断一次，此时 `to.name === 'login'`，`to.query` 应为 `{redirect:'cart'}`。
4. **验证 redirect 被丢弃**：登录成功后停 `login.vue:135`，检查 `this.$route.query.redirect` 仍为 `'cart'`，但下一行固定跳 `/user/`。
5. **控制台快速复现**：

```js
localStorage.removeItem('Authorization');
location.hash = '#/order';        // 触发守卫 → 地址栏变 #/login?redirect=cart
```

---

## 6. 与本项目问题清单的对应

| 现象中的环节 | 对应问题 | 说明 |
|---|---|---|
| `#/login?redirect=cart` 里的 `redirect` 无人消费 | **P1-01** | `login.vue:135-137` 固定跳 `/user/` |
| 只在 `meta.login` 的路由才拦 | **P1-02** | `/order/checkout` 等 10 条未标 `login`，只能靠接口 501 兜底 |
| 只判 token 有无 | **P2-03** | 假 token 可通过守卫，随后被 501 打回 |
| header 逻辑吞 title | **P2-01** | 只写 `title` 的路由标题永远显示空 |
| 守卫与接口两条链路 `redirect` 能力不一致 | **P1-05** | 接口 501 分支连 `redirect` 都不带，且并发去重缺失 |

（完整问题清单见 `docs/CODE-NOTES-H5-AUTH-PAGES.md`）
