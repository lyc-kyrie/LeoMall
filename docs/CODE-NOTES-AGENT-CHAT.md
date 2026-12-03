# code notes — `h5/src/components/AgentChat/index.vue`

> 对象：`AgentChat`（全局「智能导购」：悬浮球 → 全屏抽屉 → 历史侧栏 → SSE 流式对话）
> 关联：`src/api/agent.js`、`src/utils/request.js`、`src/components/goods-card/index.vue`、`src/App.vue`、`src/router/items.js`、`h5/vite.config.mjs`
> 说明：本文只做讲解与问题清单，**未改动任何源码**；所有修改建议仅列出方向，不落到代码。

---

## 0. 结论先行

这个文件是「一个组件扛起一条完整业务链路」的典型：UI（三态：悬浮球 / 聊天面板 / 历史侧栏）+ 会话状态机（新建 / 续聊 / 切换 / 失效重建）+ 网络层（SSE 流式 + 同步兜底）+ 错误语义归一化（errno → 人话），全在一个 Vue SFC 里。

它值得学的三件事：

1. **竞态令牌 `turnSeq`**：用一个自增数字让「上一轮还在跑的流式回调」自动失效，是流式 UI 最省事、最不容易出 memory leak 的做法。
2. **错误形态归一化 `errorBody()`**：同一个 `catch(e)` 里会收到三种完全不同形状的 `e`（axios response / axios error / 手写 Error），先归一化再判 errno，代码才不脏。
3. **双层 `try` 的分工**：内层 `catch` 负责「降级策略」，外层 `finally` 负责「状态复位」，两者职责严格分开。

需要留意的两处真实缺陷：`switchSession` 不复位 `sending`（会把发送按钮永久锁死），以及全屏面板把 `.agent-mask` 完全盖住（遮罩成了死代码）。详见 §7。

---

## 1. 它在系统里的位置

### 1.1 挂载点：全局常驻，跨路由存活

`src/App.vue`：

```
<div id="app">
  <v-header></v-header>
  <router-view v-slot="{ Component }">
    <keep-alive :include="[...]">
      <component :is="Component" class="view-router" />
    </keep-alive>
  </router-view>
  <router-view name="tabbar"></router-view>
  <agent-chat></agent-chat>   ← 挂在 router-view 之外
</div>
```

这决定了它的两条行为：

- 它是**单实例**：`created()` 只跑一次，`messages`/`sessionId` 在页面切换（首页 → 商品详情 → 我的）时不会丢；
- 它的面板是 `position: fixed; inset: 0` 的**全屏层**，路由跳转**不会**自动把它关掉 —— 这正是 `goDetail()` 里必须先 `closePanel()` 的原因（源码 L356-359 的注释说的就是这件事）。

另一个唤起入口在 `src/views/user/tabbar-user-module.vue`：

```
window.dispatchEvent(new CustomEvent('leomall:agent-open'))
```

用原生 `CustomEvent` 而不是 store/emit，因为发起方（「我的」页）和接收方（`App.vue` 下的常驻组件）之间没有父子关系，**跨组件树通信的最短路径就是 window**。

### 1.2 三态 UI 与 z-index 分层

| 层 | 类名 | z-index | 定位 |
|---|---|---|---|
| 悬浮球 | `.agent-fab` | 2100 | fixed，右下 14px / 底 70px（避开 Tabbar） |
| 面板遮罩 | `.agent-mask` | 2190 | fixed，inset 0 |
| 聊天面板 | `.agent-panel` | 2200 | fixed，inset 0（全屏抽屉） |
| 历史遮罩 | `.agent-hist-mask` | 2290 | fixed，inset 0 |
| 历史侧栏 | `.agent-hist` | 2300 | fixed，右侧 78% 宽 |

分层逻辑：历史侧栏要盖在聊天面板之上，所以它的 2290/2300 必须大于 2200；悬浮球最低，任何浮层都能盖住它。

### 1.3 数据流全链路

```
用户输入 → send()
   │ ① 本地 LRU：push user 消息 + push 空 assistant 占位气泡
   │ ② agentChatStream(query, onDelta)  ← fetch POST + ReadableStream
   │      ├ event:delta → onDelta(token) → live.content += token → 逐字上屏
   │      ├ event:done  → resolve 完整 payload
   │      └ event:error → throw（errno 挂在 Error 上）
   │ ③ 用 data.reply 全量覆盖（防上游重试导致 delta 重复）
   │ ④ 写回 sessionId（新会话由后端生成）
   ▼
this.messages（响应式数组）→ 模板 v-for 重渲染
   │
   └ 点了推荐卡 → goDetail() → agentClick 上报 → 关面板 → router.push(detail)
```

降级链：`agentChatStream` 抛错且**一个 token 都没收到**（`streamed === false`）→ 回退 `agentChat`（旧同步接口）→ 同步接口仍失败 → `pushSystem(errorMessage(e))`。

### 1.4 依赖表

| 依赖 | 作用 | 关键约定 |
|---|---|---|
| `@/api/agent` | 6 个接口封装 | 全部 `silentError: true`，错误由本组件自己翻译 |
| `@/utils/request` | axios 实例 | 拦截器统一注入 `X-Leomall-Token`，值取 `localStorage.Authorization` |
| `goods-card` | 复用商品卡 | props 只有一个 `goods: Object`，必需字段 `id/name/picUrl/retailPrice/counterPrice` |
| `@` 别名 | `vite.config.mjs` 的 `resolve.alias` | `@ → h5/src` |
| `--brand` / `--card` … | `design/tokens.css` 单源设计变量 | 通过 `_var.scss` 别名间接引用 |

---

## 2. 对外契约（先看清「接口长什么样」，再读逻辑）

### 2.1 六个接口的返回结构（`src/api/agent.js`）

| 函数 | 方法/路径 | 成功时 `then` 拿到什么 | 本组件怎么读 |
|---|---|---|---|
| `agentChat(data)` | POST `/agent/chat`，timeout 60000 | **axios response**（`{data:{errno,data}}`） | `res.data.data` |
| `agentChatStream(data, onDelta)` | POST `/agent/chat/stream`，fetch | **SSE `done` 事件的 payload 原样**（`{errno,data}`） | `res.data` |
| `agentSessions()` | GET `/agent/sessions` | axios response，`data` 为数组 | `res.data.data` |
| `agentHistory({sessionId})` | GET `/agent/history` | axios response，`data.messages` | `res.data.data.messages` |
| `agentClear({sessionId})` | POST `/agent/clear` | axios response | 不读，纯尽力而为 |
| `agentClick({recommendationId})` | POST `/agent/click` | axios response | 不读 |

> **这里有一个必须记住的「不对称」**：`agentChatStream` 返回的是 `payload`（`{errno, data}`），而其它 5 个返回的是 axios `response`（`{data: {errno, data}}`）。所以流式分支写 `res.data`，同步分支写 `res.data.data` —— 差一层 `.data`。这是本文件最容易抄错的地方（见问题 P2-7）。

### 2.2 SSE 协议（服务端 → 客户端）

三帧，空行 `\n\n` 分隔：

```
event: delta
data: {"token":"这款"}

event: delta
data: {"token":"很适合你"}

event: done
data: {"errno":0,"data":{"sessionId":"...","reply":"完整文本","recommendations":[...]}}

event: error
data: {"errno":502,"errmsg":"上游模型超时"}
```

客户端约定：`delta` 只取 `payload.token` 逐字追加；`done` 以 `payload.data.reply` 为准做**全量覆盖**；`error` 直接抛异常。

### 2.3 为什么是手写 SSE 而不是 `EventSource`

`agentChatStream` 的注释写得很清楚，两条硬原因：

1. 认证要走自定义头 `X-Leomall-Token`，而 **`EventSource` 不支持自定义请求头**；
2. `EventSource` **只支持 GET**，而这个接口是 POST（要把 query 放 body）。

所以只能用 `fetch` + `res.body.getReader()` 自己切帧 —— 这是 Web Streams API 的用法，不是 SSE 规范的一部分。

---

## 3. 模板逐段讲解（附带 Vue 语法点）

### 3.1 悬浮球 L4-12

```html
<div class="agent-fab" v-show="!visible" @click="openPanel">
  <svg class="agent-fab-icon" viewBox="0 0 24 24" xmlns="...">
    <path d="M12 3C6.6 3 ..." fill="#ffffff"/>
    <circle cx="7.8" cy="11.2" r="1.25"/>
    ...
  </svg>
  <span class="agent-fab-text">AI</span>
</div>
```

语法点：

- **`v-show` 而不是 `v-if`**：这里刻意用 `v-show`（切换 `display:none`），DOM 一直保留。悬浮球是常驻元素，反复 `v-if` 会导致每次开合面板都重建 SVG；`v-show` 一次编译、永久复用。判据：**频繁切换用 `v-show`，条件很少变为真用 `v-if`**（后者能省初始渲染开销，但会触发组件完整销毁/重建）。
- **`!visible` 取反**：一个 `visible` 同时驱动悬浮球（隐藏）和面板（显示），两者天然互斥，不需要第二个布尔量。
- **内联 SVG 而不是 iconfont/图片**：矢量、可随 CSS 变色、无额外请求。
- **配色的巧妙处**在样式里（L397-403）：`path` 是 `fill="#ffffff"`（白色气泡），三个 `circle` 被 CSS 改写成 `fill: var(--brand)` —— 于是「白气泡 + 品牌色三点」直接由「白底 + 品牌色圆点」叠出来，不用画两套图形。
- **`@click="openPanel"`** 直接绑方法名，Vue 会传入 `$event`。这里方法不接参数，多余实参无害。

### 3.2 遮罩 + 面板（`<transition>`）L15-33

```html
<transition name="agent-fade">
  <div class="agent-mask" v-if="visible" @click="closePanel"></div>
</transition>

<transition name="agent-up">
  <div class="agent-panel" v-if="visible">
```

语法点：

- **`<transition>` 是内置组件，不用 import**（Vue 3 里 `Transition` 属于 runtime 内置）。它要求**只有一个根元素**，且切换必须由它内部的 `v-if`/`v-show`/动态组件触发，否则不产生过渡。
- **`name` 决定类名前缀**，Vue 3 的一套类名是：

  | 阶段 | 类名 |
  |---|---|
  | 进入第 1 帧 | `agent-up-enter-from` |
  | 进入全过程 | `agent-up-enter-active` |
  | 进入结束帧 | `agent-up-enter-to` |
  | 离开第 1 帧 | `agent-up-leave-from` |
  | 离开全过程 | `agent-up-leave-active` |
  | 离开结束帧 | `agent-up-leave-to` |

  ⚠️ **这是 Vue 2 与 Vue 3 的分界线**：Vue 2 是 `-enter` / `-leave`，Vue 3 改成了 `-enter-from` / `-leave-from`。本项目 `package.json` 是 `vue ^3.5.13`，所以 L422-424 写 `-enter-from` / `-leave-to` 是**正确**的；如果哪天有人把它「改回」`-enter`，动画会静默失效（类名还在，但没人加）。
- **`v-if` 在这里是必须的**：`transition` 靠元素的插入/移除触发；`v-show` 只改 `display`，配 `transition` 会失效（除非自己处理过渡）。
- **遮罩点击关闭**：`@click="closePanel"` 绑在遮罩上，冒泡到面板外才触发。**但本项目里这层实际点不到**（面板 `inset: 0` 全屏覆盖，见 P1-2）。

### 3.3 消息列表 L35-64（本文件信息密度最高的一段）

```html
<div class="agent-messages" ref="msgList">
  <div
    class="agent-msg-row"
    :class="'is-' + msg.role"
    v-for="(msg, index) in messages"
    :key="index"
  >
    <div v-if="msg.role === 'system'" class="agent-system">{{ msg.content }}</div>
    <template v-else>
      <div class="agent-bubble"
           :class="msg.role === 'user' ? 'agent-bubble-user' : 'agent-bubble-assistant'">
        {{ msg.content }}<span v-if="msg.role === 'assistant' && sending && !msg.content"
                            class="agent-typing">思考中…</span>
      </div>
      <div class="agent-recs" v-if="msg.role === 'assistant' && msg.recommendations && msg.recommendations.length">
        <goods-card v-for="(goods, gi) in msg.recommendations" :key="gi"
                    :goods="recItem(goods)" @click="goDetail(goods)" />
      </div>
    </template>
  </div>
</div>
```

逐条语法点：

1. **`ref="msgList"`**：Options API 的字符串 ref，Vue 3 里 `this.$refs.msgList` 对**普通元素**返回真实 DOM 节点（对**组件**返回组件暴露的实例）。所以 `scrollToBottom()` 能直接 `box.scrollTop = ...`。
2. **两次 `:class` 不能写在同一元素上**：一个元素只能有一个 `class` 绑定。这里 L38 给行容器绑 `'is-' + msg.role`，L46 给气泡绑气泡色，是**两个不同元素**。`'is-' + msg.role` 生成 `is-user` / `is-assistant` / `is-system`，配合 L499-511 的 `.is-user{justify-content:flex-end}` 实现「用户右、AI 左、系统居中」——**布局靠 role 类名切换，而不是靠 `v-if` 分三份模板**，省了一大堆重复节点。
3. **`v-for` + `:key` 同元素**：Vue 3 允许，且 `key` 必须放在 `v-for` 所在元素上（不能放到内部子元素）。
4. **`v-if` / `<template v-else>`**：`v-else` 必须**紧邻** `v-if` 兄弟节点，中间不能插注释以外的元素。用 `<template>` 包住 `v-else` 的好处是：**渲染时 `<template>` 本身不产生 DOM 节点**，相当于「多根片段的 v-else 分支」。
5. **三元表达式做 class 切换**：`msg.role === 'user' ? 'agent-bubble-user' : 'agent-bubble-assistant'` —— 非 user 一律当 assistant。这是个**兜底约定**：后端若新增 `role: 'tool'` 之类，会退化成 AI 白卡而不是样式丢失（可接受，见 P2-9）。
6. **插值 + 相邻 span 的细节**：`>{{ msg.content }}<span ...>思考中…</span></div>` 之间**没有换行**。这不是排版洁癖 —— `{{ }}` 和 `<span>` 之间只要有空白，模板编译器就会保留一个文本节点，而气泡是 `white-space: pre-wrap`（L531），那个空格会被真实渲染出来，"思考中…" 前面就会多一个空格。
7. **"思考中…" 的显示条件 `sending && !msg.content`**：占位气泡刚 push 时 `content === ''`，所以显示；第一个 token 到达后 `content` 非空，条件自动 false，loading 消失转正文。**一个条件同时表达了「加载中」和「已开始输出」两个状态**，比额外维护 `loading` 布尔量干净。
8. **`@click="goDetail(goods)"` 与 `goods-card` 的 `emit('click', goods.id)`**：`goods-card` 内部 L2 是 `@click="$emit('click', goods.id)"`（只抛 id），但父组件这里**传的是 `goods` 整个对象**，父模板里那个 `goods` 来自 `v-for` 的作用域，**并不接收子组件 emit 的值**。这是刻意的：`recommendationId` 只存在于 `msg.recommendations` 的原始项上，如果按常规写 `@click="goDetail(goods.id)"` 就会把上报需要的 id 弄丢。→ **副作用**是读代码的人容易以为 payload 被用上了（见 P2-10）。
9. **`recItem(goods)` 的作用是「字段投影 / 适配」**：后端推荐项字段叫 `goodsId`，`goods-card` 的 props 约定叫 `id`；`recItem` 做了一次 `goodsId → id` 的改名，同时只透传卡片真正需要的 5 个字段。这是典型的 **Adapter 模式**：子组件不需要知道后端字段命名，父组件负责翻译。**每次渲染都会新建对象**（属性能被正确 diff，因为 `:key` 是 `gi`，不会因为新对象而重渲染整卡）。

### 3.4 输入区 L66-77

```html
<input class="agent-input" v-model="inputText" type="text"
       placeholder="说说你想买点什么…" @keyup.enter="send" />
<button class="agent-send" type="button" :disabled="sending" @click="send">
  {{ sending ? '思考中…' : '发送' }}
</button>
```

语法点：

- **`v-model` 在原生 input 上**编译为 `:value` + `@input`（Vue 3 对原生元素不再用 `value` 属性直写，而是走 patchProp）。`inputText` 因此是**双向**的：`send()` 里 `this.inputText = ''` 能清空输入框。
- **`@keyup.enter`**：`withKeys` 守卫，只有 `event.key === 'Enter'`（或 keyCode 13）才触发。⚠️ 它**不判断输入法组合态**（`event.isComposing`），中文输入法按回车选词会误发消息（见 P1-1）。
- **`type="button"`**：必须写。原生 `<button>` 默认 `type="submit"`，若哪天被包进 `<form>`，点发送会触发整页提交。
- **`:disabled="sending"` + 文案三元**：按钮既做「防重复提交」又做「状态反馈」。但只靠 `disabled` 不够，`send()` 内部还有 `if (!text || this.sending) return` 二次护栏 —— **UI 层和逻辑层各拦一次**，是对的。

### 3.5 历史侧栏 L82-109

```html
<transition name="agent-fade">
  <div class="agent-hist-mask" v-if="showHist" @click="showHist = false"></div>
</transition>
<transition name="agent-slide-right">
  <div class="agent-hist" v-if="showHist"> ... </div>
</transition>
```

语法点：

- **`@click="showHist = false"`**：模板里直接写赋值表达式是合法的（编译成内联 `$event => (showHist = false)`）。简单的状态翻转不值得为它单独写一个方法。
- **`transition name="agent-slide-right"`**：从右侧 `translateX(100%)` 滑入（L614-621），与面板的 `agent-up`（`translateY(100%)`，底部升起）**方向不同、动画名不同**，所以能复用同一套 `transition` 机制而不互相干扰。
- **`v-for="s in sessions" :key="s.sessionId"`**：这里用了**业务 id** 作 key（对比消息列表用 index，见 P2-1）。会话列表会整体刷新、项会重排，用 index 会导致 DOM 复用错位（选中态 `is-active` 串行）。
- **`:class="{ 'is-active': s.sessionId === sessionId }"`**：对象语法，条件为真才加类。这是「当前选中项」的标准写法，样式在 L681-683（`background: var(--brand-soft)`）。
- **`{{ s.title || s.lastQuery || '未命名会话' }}`**：三级兜底链。模板里 `||` 直接可用（Vue 模板表达式是单表达式 JS 语境），不需要写在 computed 里。
- **`{{ s.addTime }} · {{ s.turnCount || 0 }} 轮`**：`0` 是有效值但 `||` 会把它变成 `0`（这里恰好等价）；若字段可能是 `0` 且语义不同，应改用 `??`。

---

## 4. 脚本逐段讲解

### 4.1 模块级常量 L116-121

```js
import { agentChat, agentChatStream, agentSessions, agentHistory, agentClear, agentClick } from '@/api/agent'
import GoodsCard from '@/components/goods-card'

const STORAGE_KEY = 'agentSessionId'
const MAX_RECOMMENDATIONS = 4
```

- **`import` 放在 `<script>` 顶层**：SFC 被 `@vitejs/plugin-vue` 编译后 `import` 是 ESM，**会被提升**，所以 `data()` 里能安全引用 `MAX_RECOMMENDATIONS`（不存在「变量未初始化」的 TDZ 问题，因为 `data()` 是 `created` 时才调用的）。
- **模块级常量 vs data**：`STORAGE_KEY`、`MAX_RECOMMENDATIONS` 是**不参与响应式**的配置，放模块作用域，不进 `data()`。进了 `data()` 会被 `reactive()` 代理，白白多一层开销，且 Vue devtools 里会多出噪声字段。判据：**会变的放 data，不变的放模块顶部（或 `Object.freeze`）**。
- **`MAX_RECOMMENDATIONS` 的三处使用**（L214、L284、L316）确保「历史回放 / 流式结果 / 同步兜底」三条路径的推荐上限一致 —— 注释也写了后端已钳制，前端只是兜底。

### 4.2 `data()` L125-137

```js
data() {
  return { visible:false, messages:[], inputText:'', sending:false,
           sessionId:'', showHist:false, sessions:[], turnSeq:0 }
}
```

- **必须是函数**：返回新对象，保证多实例不共享状态。写成对象字面量在 Vue 3 会直接报错（Vue 2 只是警告）。
- **每个字段的角色**：

  | 字段 | 语义 | 注意事项 |
  |---|---|---|
  | `visible` | 面板开合 | 与悬浮球互为反相 |
  | `messages` | 消息数组（含流式占位） | 唯一数据源，模板纯投影 |
  | `inputText` | 输入框值 | `v-model` 双向 |
  | `sending` | 单轮进行中 | 同时用于按钮 disabled 与 "思考中" 文案 |
  | `sessionId` | 当前会话 | 空串 = 下轮由后端新建 |
  | `showHist` | 历史侧栏 | 独立于面板，可叠加 |
  | `sessions` | 历史列表 | 打开侧栏时才拉 |
  | `turnSeq` | **竞态令牌** | 见 §5.1 |

- **为什么 `messages` 里不带 `id`**：模板 `:key` 用 index。真实 id 只在 `restoreHistory` 里从后端带回（L211），但流式新增的消息没有 id，所以统一用 index 保持形状一致。

### 4.3 生命周期 L138-152

```js
created() {
  const sid = window.localStorage.getItem(STORAGE_KEY)
  if (sid && window.localStorage.getItem('Authorization')) {
    this.sessionId = sid
    this.restoreHistory(sid)
  }
},
mounted() {
  window.addEventListener('leomall:agent-open', this.openPanel)
},
beforeUnmount() {
  window.removeEventListener('leomall:agent-open', this.openPanel)
}
```

- **`created` 里不能碰 `$refs`**：`created` 早于首次渲染，`msgList` 还不存在。这里只在 `created` 里做「读本地 + 发请求」，真正的滚动在 `restoreHistory().then` 里，且被 `$nextTick` 包住（那时早已 mount）。
- **`beforeUnmount` 是 Vue 3 命名**：Vue 2 叫 `beforeDestroy`。本项目 Vue 3.5，用 `beforeUnmount` 正确；写成 `beforeDestroy` 会静默不执行（Vue 3 只保留兼容别名，不保证触发时机）。
- **`addEventListener/removeEventListener` 传同一个 `this.openPanel` 能正确解绑**：Vue 3 在初始化 Options API 时会把每个 method `bind(publicThis)` **一次**并缓存到实例上，所以两次取到的 `this.openPanel` 是**同一个函数引用**。⚠️ 如果写成 `window.addEventListener('x', () => this.openPanel())`，因为箭头函数每次新建，`removeEventListener` 必然失效 → 组件销毁后仍响应事件 → 内存泄漏。**这就是为什么这里必须传方法名、不能传内联箭头函数**。
- **登录判断 `localStorage.Authorization` 前置**：避免未登录时打一个注定 501 的请求（注释 L139）。这个判断和 `send()` L253 的判断是同一套逻辑，形成「还原历史 / 发送消息」两条入口的统一前置校验。

### 4.4 面板开合与小工具 L154-187

```js
openPanel() {
  this.visible = true
  if (this.messages.length === 0) this.pushWelcome()
  this.scrollToBottom()
}
```

- **「空才打招呼」用 `messages.length === 0` 作为幂等条件**，不需要额外 `welcomed` 标记：只要有历史/有对话，就不会重复打招呼。
- **`scrollToBottom()` L171-178**：

  ```js
  this.$nextTick(() => {
    const box = this.$refs.msgList
    if (box) box.scrollTop = box.scrollHeight
  })
  ```

  - **必须 `$nextTick`**：Vue 的 DOM 更新是**异步批处理**的，`this.messages.push(...)` 之后立刻读 `scrollHeight` 拿到的是**旧高度**，会滚不到底。
  - **`if (box)` 防御**：`v-if="visible"` 为 false 时 `msgList` 是 `undefined`（Vue 3 里未挂载的 ref 是 `undefined` 而不是 `null`）。
  - **`scrollTop = scrollHeight` 是最朴素的滚底**，没有 `scrollTo({behavior:'smooth'})`。流式逐字追加时若用平滑滚动会互相打断、抖成一片，**瞬间置底反而更稳**。

- **`pushWelcome()` L164-170**：欢迎语是 `role: 'assistant'` 而不是 `'system'`，因为它要显示成 AI 白卡（系统消息是居中的灰胶囊 `agent-system`）。**"系统提示"和"AI 说的话"在 UI 上是两种视觉，在数据上用 role 区分** —— 这也解释了后面「未登录」为什么用 `pushSystem` 而不是 AI 消息：那不是 AI 说的话，是平台提示。

### 4.5 历史相关 L188-226

```js
openHist() {
  this.showHist = true
  agentSessions().then(res => { this.sessions = (res.data && res.data.data) || [] })
                  .catch(() => { this.sessions = [] })
}
```

- **失败也赋 `[]`**：`sessions` 从 `undefined` 变数组，模板 `v-if="!sessions.length"` 才能稳定显示"暂无历史会话"。**初始化兜底比错误提示更重要**，因为这里失败不该打断用户。
- **`(res.data && res.data.data) || []`**：双层防御（响应结构异常 + 业务 data 为空）一次写完。

```js
switchSession(s) {
  this.turnSeq++                    // ① 让旧流式回调失效
  this.sessionId = s.sessionId      // ② 切会话
  window.localStorage.setItem(STORAGE_KEY, s.sessionId)
  this.showHist = false
  this.restoreHistory(s.sessionId)  // ③ 拉历史
}
```

- **顺序很关键**：先 `turnSeq++` 再切 `sessionId`。如果反过来，在两次赋值之间的微任务窗口里，旧流的 `onDelta` 仍可能把 token 写进 `live`（虽然 `live` 指向的对象马上会被 `restoreHistory` 整体替换，但 `sending` 会卡住 —— 见 P0-1）。
- **缺一步**：没有 `this.sending = false`。对比 `newSession()` L336 是有的 —— **这是本文件最明确的一处不对称**。

```js
restoreHistory(sid) {
  agentHistory({ sessionId: sid }).then(res => {
    const data = res.data.data
    const list = data && data.messages ? data.messages : []
    this.messages = list.map(m => ({ id, role, content: m.content||'', recommendations: (...).slice(0, MAX), addTime }))
    this.scrollToBottom()
  }).catch(e => {
    if (this.isStaleSession(e)) { localStorage.removeItem(STORAGE_KEY); this.sessionId = '' }
  })
}
```

- **`map` 做「后端模型 → UI 模型」的显式转换**：`content: m.content || ''` 保证模板里 `{{ }}` 和 `!msg.content` 判断不会碰到 `null`（`null` 参与 `+=` 会变成字符串 `"null"`）。
- **`slice(0, MAX)` 在回放时也做**：老会话可能存了 10 个推荐（上限改之前生成的），回放时同样钳到 4，保证视觉一致。
- **`this.messages = list.map(...)` 整体替换**（不是 `push`）：触发数组引用的 setter，最省心的全量刷新；代价是 `v-for` key 用 index 时会出现 DOM 复用（见 P2-1）。
- **catch 只处理 506**：其它错误**静默吞掉**（未登录/网络故障时用户看到的是一个空白聊天窗，没有任何提示，见 P1-5）。

### 4.6 错误归一化 L227-247（建议重点读）

```js
pushSystem(content) { this.messages.push({ role:'system', content, recommendations: [] }) }

errorBody(e) {
  if (!e) return {}
  return e.data || (e.response && e.response.data) || (e.errno !== undefined ? e : {})
}
```

**为什么要这一层**：同一个 `catch (e)` 会收到三种形状的 `e`，来自三条不同的路：

| 来源 | `e` 是什么 | errno 在哪 | 命中哪个分支 |
|---|---|---|---|
| axios 业务错误（`silentError`） | **axios response 对象**（`request.js` L54 `Promise.reject(response)`） | `e.data.errno` | 第 1 分支 `e.data` |
| axios 传输错误（超时/断网/5xx） | **axios error** | `e.response.data.errno`（无响应时无） | 第 2 分支 |
| 流式错误（`agent.js` L62/L70 `throw err`） | 手写 `Error`，`err.errno = payload.errno` | `e.errno` | 第 3 分支 |

- 第 3 分支的 `e.errno !== undefined ? e : {}` 是关键：手写 Error 没有 `.data`/`.response`，只能把**自身**当 body 返回。
- 用 `||` 串联而不是 `if-else`：**第一个真值即命中**，顺序即优先级（业务错误优先，因为 `e.data` 存在时它一定是业务错误）。
- **`e.data` 对 axios error 也可能存在**（axios error 上有 `.data`？没有 —— axios error 只有 `response.data`）。所以第 1 分支不会误命中传输错误。

```js
isStaleSession(e) { return this.errorBody(e).errno === 506 }

errorMessage(e) {
  const body = this.errorBody(e)
  if (body.errno === 501) return '登录状态已失效，请重新登录后再咨询～'
  if (body.errno === 506) return '上一轮会话已失效，请点「新会话」后重新提问～'
  if (body.errno === 502) return body.errmsg || '导购服务暂时不可用，请稍后再试～'
  const timedOut = e && (e.code === 'ECONNABORTED' || /timeout/i.test(e.message || ''))
  if (timedOut) return '导购服务响应有点慢，请稍后再试一次～'
  if (body.errmsg) return body.errmsg
  return '网络连接异常，请检查网络后重试～'
}
```

- **errno 语义表**（与 `request.js` 的全局语义对齐）：`501` = 未登录、`506` = 会话失效、`502` = 服务端内部错误。
- **为什么这三条要自己写**：因为 `agent.js` 给所有接口打了 `silentError: true`，`request.js` L53/L80 见到这个标记就**不弹全局 Toast、不跳登录页**、把原始 response 原样 reject 给调用方。**全局拦截器让位，错误翻译的责任转移到本组件** —— 这就是为什么错误文案全是从用户视角写的短句，而不是 `errno`。
- **超时判断兼容两种形态**：axios 自己的 `e.code === 'ECONNABORTED'`，以及任何 message 里含 `timeout` 的（`fetch` 抛的 Error 没有 code）。`e &&` 前置是因为此时 `e` 可能是 `undefined`。
- **兜底文案是"网络连接异常"**：粒度粗 —— HTTP 500/404 若返回非 JSON body，会落到这里（见 P2-3）。

### 4.7 `send()` L248-302（核心，拆成 8 步）

```js
async send() {
  const text = this.inputText.trim()
  if (!text || this.sending) return                      // ① 双保险

  if (!window.localStorage.getItem('Authorization')) {   // ② 未登录前置拦截
    this.pushSystem('你还没有登录，请先登录后就能和导购对话啦～（点底部「我的」进入登录，输入内容已保留）')
    this.scrollToBottom(); return                        //← 注意：不清 inputText
  }

  this.inputText = ''                                     // ③ 提交后清空
  this.messages.push({ role:'user', content:text, recommendations:[] })
  this.messages.push({ role:'assistant', content:'', recommendations:[] })  // ④ 占位气泡
  const live = this.messages[this.messages.length - 1]    // ⑤ 取响应式代理！
  const turn = ++this.turnSeq                             // ⑥ 前置自增，拿新值
  this.scrollToBottom()
  this.sending = true
  let streamed = false                                    // ⑦ 闭包旗标

  try {                                                   // 外层：只负责 finally
    try {                                                 // 内层：负责降级
      const res = await agentChatStream({ sessionId: this.sessionId, query: text }, token => {
        if (turn !== this.turnSeq) return                 // ⑧ 每帧都校验令牌
        streamed = true
        live.content += token
        this.scrollToBottom()
      })
      if (turn !== this.turnSeq) return
      const data = (res && res.data) || {}
      if (data.sessionId) { this.sessionId = data.sessionId; localStorage.setItem(STORAGE_KEY, data.sessionId) }
      live.content = data.reply || live.content || '抱歉，我暂时没能组织好语言，请再问我一次～'
      live.recommendations = (data.recommendations || []).slice(0, MAX_RECOMMENDATIONS)
    } catch (e) {
      if (turn !== this.turnSeq) return
      if (streamed) this.pushSystem(this.errorMessage(e))  // 保留半截文本 + 追加系统提示
      else { this.messages.pop(); await this.sendLegacy(text) }  // 整个占位气泡回滚，降级
    }
  } finally {
    if (turn === this.turnSeq) this.sending = false
    this.scrollToBottom()
  }
}
```

**逐条讲解**：

① `trim()` 后判空：`"   "` 不算输入。同时 `this.sending` 拦「连点」。两层护栏与按钮 `:disabled` 构成 UI/逻辑双保险。

② **未登录不发请求**。这里的细节值得学：`return` 之前**没有清 `inputText`**，所以用户登录回来后输入还在（文案里也明说了"输入内容已保留"）。如果是"清空 + 报错"，用户要重打一遍 —— **这是「用户体验优先于代码简洁」的具体体现**。

③~④ 顺序：先 user 后 assistant 占位。占位气泡一开始 `content: ''`，配合模板条件显示 `思考中…`。

⑤ **`const live = this.messages[this.messages.length - 1]` 这一行的注释（L261）就是全文件最关键的知识点**：

> 「取数组里的响应式代理而非 push 前的原始对象」

- `this.messages` 被 `reactive()` 代理过，**`push` 进去的原始对象会被存进 raw 数组，但你从代理上 `[index]` 读出来的是一个 `reactive` 包装后的 proxy**。
- 如果你写 `const live = { role:'assistant', content:'' }; this.messages.push(live)`，那 `live` 是**原始对象**；改 `live.content += token` **不会触发视图更新**（Vue 3 靠 Proxy 拦截，绕过代理改原始对象是检测不到的）。
- **Vue 2 的 `Object.defineProperty` 方案下这一行根本行不通**（数组索引赋值不被拦截，得用 `Vue.set`）；Vue 3 换 Proxy 后，索引访问也可拦截，所以「先 push 再取回」是成立且优雅的写法。
- 代价：这依赖「push 之后一定在末尾」这一隐含前提。

⑥ **`++this.turnSeq` 前置自增**：表达式值是**自增后**的新值，这样 `turn` 一定等于当前最新序号，`turn !== this.turnSeq` 的失效判定才成立。如果写 `this.turnSeq++`，`turn` 拿到旧值，自己就把自己判失效了。

⑦ **`streamed` 是闭包变量**，被 `onDelta` 写、被 `catch` 读。它承担「这一轮到底有没有产出可见内容」这一个语义 —— 决定降级时是"追加提示"还是"整泡回滚"。

⑧ **`onDelta` 里每一帧都校验 `turn`**：不是在发起时校验一次。因为流是**异步持续**的，用户可能在 200 个 token 中的第 50 个切了会话，后面的 150 个必须逐个丢弃。

**内层 catch 的两种降级**：

| 条件 | 处理 | 为什么 |
|---|---|---|
| `streamed === true` | `pushSystem(errorMessage)`，保留已输出文本 | 用户已经看到半句话，整段抹掉更困惑；追加一条系统提示说明「没说完」 |
| `streamed === false` | `messages.pop()` 移除占位气泡 → `await sendLegacy(text)` | 一个 token 都没拿到，说明流式通道根本没建立（后端未升级 / 代理不支持 chunked / 中间层缓冲），此时占位气泡是纯污染，必须回滚，然后退回同步接口 |

**外层 `try` 为什么没有 `catch`**：外层只写 `finally`，是刻意的 —— 降级策略全在内层，外层只保证「`sending` 一定复位、一定要滚底」。

⚠️ 但 `finally` 里加了 `if (turn === this.turnSeq)` 守卫：**令牌失效时故意不复位 `sending`**。设计意图是「旧流不配改新会话的状态」；副作用就是 P0-1 —— 谁切会话谁被锁死。

### 4.8 `sendLegacy()` L304-328

```js
async sendLegacy(text) {
  for (let attempt = 0; attempt < 2; attempt++) {
    try {
      const res = await agentChat({ sessionId: this.sessionId, query: text })
      const data = (res && res.data && res.data.data) || {}
      if (data.sessionId) { this.sessionId = data.sessionId; localStorage.setItem(STORAGE_KEY, data.sessionId) }
      this.messages.push({ role:'assistant', content: data.reply || '...', recommendations: (...).slice(0, MAX) })
      break
    } catch (e) {
      if (attempt === 0 && this.isStaleSession(e)) {
        localStorage.removeItem(STORAGE_KEY); this.sessionId = ''; continue
      }
      this.pushSystem(this.errorMessage(e))
    }
  }
}
```

- **`for` 两轮 = 手写 retry**，没有指数退避（因为这里只针对「会话失效」这种确定性错误，不是网络抖动）。
- **`attempt === 0 && isStaleSession(e)`**：只允许第 0 轮做「换新会话重试」，第 1 轮再 506 就直接报错 —— 防止「清 token → 再 506 → 再清」的死循环。
- **失败时 `pushSystem` 后没有 `break`**：这是 bug 的根源（见 P1-3）—— 第 0 轮 502 报了错，循环仍会走第 1 轮，同样的 query 再发一次、再报一次同样的错。
- **和 `send()` 的结构对称**：流式分支负责「占位气泡」的增删，降级分支用 `push` 直接落终态（因为占位气泡已被 `pop` 掉）。**两条路径对 `messages` 的写入责任必须清晰，否则会出现空气泡或双气泡。**

### 4.9 `newSession()` L329-346 与 `goDetail()` L347-361

```js
async newSession() {
  const oldSid = this.sessionId
  this.turnSeq++                 // 让旧流回调全部失效
  localStorage.removeItem(STORAGE_KEY)
  this.sessionId = ''
  this.messages = []
  this.inputText = ''
  this.sending = false           // ← switchSession 缺的正是这一行
  this.pushWelcome()
  this.scrollToBottom()
  if (oldSid) { try { await agentClear({ sessionId: oldSid }) } catch (e) {} }
}
```

- **先存 `oldSid` 再清空**：清理动作要用到旧 id，而 UI 必须先切到「新会话」状态（否则用户在等待网络请求时看到的还是旧会话）。
- **UI 先行、网络后置**：`agentClear` 放在最后且 `await`，失败静默 —— 「用户点了新会话」这件事**不能因为后端慢而卡住**。这是典型的「乐观 UI」。
- **`this.sending = false` 在这里是对的**：令牌已递增，旧流的 `finally` 会跳过复位，所以必须由这里补上。对比 `switchSession` 缺这一步 —— 两处逻辑本该一致。

```js
async goDetail(goods) {
  if (goods.recommendationId !== undefined && goods.recommendationId !== null) {
    try { await agentClick({ recommendationId: goods.recommendationId }) } catch (e) {}
  }
  this.showHist = false
  this.closePanel()
  this.$router.push({ name: 'detail', params: { itemId: String(goods.goodsId) } })
}
```

- **判断用 `!== undefined && !== null` 而不是 `if (goods.recommendationId)`**：`recommendationId` 可能是 `0`，用真值判断会把 0 当成"没有"。**主键/ID 类字段永远用显式空值判断**。
- **`await agentClick` 在外层包 `try`**：埋点失败绝不能阻断跳转。埋点是"尽力而为"的旁路。
- **必须先 `closePanel()` 再 `router.push`**：面板是 `fixed; inset:0; z-index:2200` 的全屏层，组件又挂在 `App.vue`（路由之外），**路由切换不会卸载它**，不手动关就会盖住详情页。同理 `showHist = false` 要一起清（历史侧栏 z-index 更高，2300）。
- **`params: { itemId: String(goods.goodsId) }`**：路由定义为 `path: '/items/detail/:itemId'`（`router/items.js` L27-29，且 `props: true`），**路径参数天然是字符串**，显式 `String()` 避免 `number` 被拼进 URL 时出现意外（也避免下游 `detail` 组件通过 props 拿到 number 与 string 两种类型）。
- **命名路由 + `params` 而非拼字符串 URL**：改动路由路径时只需改 router 配置，调用方不用动。

### 4.10 `components` L363-365

```js
components: { GoodsCard }
```

- **PascalCase 注册，模板用 kebab-case `<goods-card>`**：Vue 3 的模板编译器会把 kebab-case 归一化为 PascalCase 去查注册表，两种写法等价。**混用是允许的**，但同一团队应统一（本项目历史代码是 kebab，这里保持了一致）。
- **局部注册而非全局**：只有这个组件用得到 `goods-card`（搜索结果页另行 import），局部注册避免打进全局包、也避免命名冲突。

---

## 5. 四个关键机制专讲

### 5.1 `turnSeq`：用自增数字做竞态令牌

**问题**：流式请求是长连接，用户随时可能「切会话 / 新建会话 / 连点发送」。一个仍在跑的旧流如果继续往 `messages` 里写 token，会把上一个会话的内容"漏"进当前会话。

**朴素解法的问题**：`abort` 需要 `AbortController` + 每处都记得取消；`this.active = true/false` 布尔量在「快速连切两次」时会互相覆盖（A 置 true、B 置 true、A 结束置 false → B 还在跑却被当成失效）。

**本文件的解法**：

```
发起时：turn = ++turnSeq        // 拿到唯一序号 T1
回写时：if (turn !== turnSeq) return   // 序号不再是当前值 → 我是历史，闭嘴
```

- 单调递增 → 天然唯一，**不需要保存「谁是我」的引用**，比较数字即可；
- 每帧都校验（不只是发起/结束时校验），因为流的生命周期跨越用户操作；
- 复位状态时也用同一守卫（`finally` 里），保证「旧流不改新状态」。

**代价**：旧流的网络请求并没有真正取消（见 P1-4），只是结果被丢弃。

### 5.2 占位气泡必须从数组里取回来

见 §4.7 ⑤。一句话总结：

> **在 Vue 3 里，往响应式数组 push 之后，要通过代理再读一次才能拿到可响应的引用；直接持有 push 前的原始对象去改，视图不会更新。**

这是 `reactive()` 基于 Proxy 的必然结果 —— 拦截发生在**代理**上，绕过代理的写入是"看不见"的。

### 5.3 手写 SSE 解析（`agent.js` L22-75）

```js
const reader = res.body.getReader()
const decoder = new TextDecoder('utf-8')
let buf = ''
for (;;) {
  const { done, value } = await reader.read()
  if (done) break
  buf += decoder.decode(value, { stream: true })
  let sep
  while ((sep = buf.indexOf('\n\n')) >= 0) {
    const block = buf.slice(0, sep); buf = buf.slice(sep + 2)
    let event = 'message', dataStr = ''
    for (const line of block.split('\n')) {
      if (line.startsWith('event:')) event = line.slice(6).trim()
      else if (line.startsWith('data:')) dataStr += line.slice(5).trim()
    }
    if (!dataStr) continue
    const payload = JSON.parse(dataStr)
    if (event === 'delta') { if (payload.token) onDelta(payload.token) }
    else if (event === 'done') final = payload
    else if (event === 'error') { const err = new Error(...); err.errno = payload.errno; throw err }
  }
}
if (!final) throw new Error('stream ended without result')
if (final.errno !== 0) { ...throw... }
return final
```

四个必讲语法点：

1. **`decoder.decode(value, { stream: true })`**：`stream: true` 表示「这不是最后一块」，解码器会把**块边界处的半个多字节字符**留在内部缓冲，下一块拼上再吐。中文是 3 字节 UTF-8，**去掉 `stream: true` 必然出现乱码/`�`** —— 这是最常被漏掉的一个参数。
2. **`buf` 累加 + `\n\n` 切帧**：网络 chunk 的边界和 SSE 帧边界**毫无关系**，可能一帧被劈成两块，也可能一块里有三帧。所以必须「先攒进缓冲区，再按分隔符循环切」，且切完要把剩余部分留回 `buf`（`buf = buf.slice(sep + 2)`）。
3. **`for(;;)` + `await reader.read()`**：`read()` 返回 `{done, value}`，`done` 为 true 表示流结束。这是 Web Streams 的标准消费方式（不能 `for...of`，除非用 `ReadableStream[Symbol.asyncIterator]`，浏览器支持不一）。
4. **`done` 帧不立即 resolve**：`final = payload` 只是记录，**循环继续读到 `done`/EOF**，最后统一校验 `final.errno !== 0` 再抛。这样即使服务端在 `done` 之后还残留几帧，也不会提前断开读循环。

对照「为什么不用 EventSource」：见 §2.3（自定义头 + POST）。

### 5.4 `silentError`：全局拦截器让位，组件自己翻译

`request.js` 的两条分支（L53、L80）都判断 `config.silentError`：

- 业务错误 → `Promise.reject(response)`（**把整个 response 抛出去，保留 errno/errmsg**），不弹 Toast、不跳登录；
- 传输错误 → `Promise.reject(error)`，同样不弹。

于是「`501` 请登录 / `502` 网站内部错误 / `401` 参数不对」这些**全局统一文案不会作用在导购接口上**，改由 `errorMessage()` 输出带上下文的短句（"上一轮会话已失效，请点「新会话」后重新提问～"）。

**这是一次正确的职责划分**：全局拦截器只适合"通用错误"，而导购的 506（会话失效）需要引导用户做**特定动作**（点新会话），只有本组件知道该说什么。

---

## 6. 样式与语法（`<style lang="scss" scoped>`）

### 6.1 scoped + SCSS 自动注入

```html
<style lang="scss" scoped>
```

- **`lang="scss"`** 由 `sass`（devDependencies `^1.80.0`）编译；
- **`scoped`** 编译期为每个选择器加 `[data-v-xxxxxxx]` 属性选择器，作用域**只到本组件模板内的元素**（子组件根节点会同时带上父的 `data-v` 和子的 `data-v`，所以父样式能命中子组件根，但命中不了子组件内部）；
  - → `.agent-recs` 能对 `goods-card` 的**根元素**生效（grid 布局设在这里是对的）；若要改卡片内部，必须 `:deep()`。
- **SCSS 变量不用 import**：`vite.config.mjs` L52-56 的 `additionalData` 会给每个 SCSS 块自动前置：

  ```scss
  @use "@/assets/scss/_var.scss" as *;
  @use "@/assets/scss/_mixin.scss" as *;
  ```

  所以 `_var.scss` 里的 `$red: var(--brand)` 等可直接用。**注意 `@use ... as *` 的命名空间是"全局扁平"**，组件里定义的 `$agent-color` 若与 `_var.scss` 重名会遮蔽（目前不重名）。

- **本文件顶部三个 `$` 变量（L371-373）** 是**组件局部**变量，只在编译期做字符串替换：

  ```scss
  $agent-color: var(--brand);        // SCSS 变量装 CSS 变量 → 编译后仍是 var(--brand)，支持主题切换
  $agent-color-light: #E4574F;       // 硬编码（见 P2-4）
  $agent-color-deep: var(--brand-deep);
  ```

  「SCSS 变量 + CSS 变量混用」的意图：`$` 负责**语义命名**（改一处即可全改），`var()` 负责**运行时换肤**（dark mode / 品牌色切换）。`$agent-color-light` 直接写死色值，就绕过了这套机制。

### 6.2 布局与定位的关键写法

- **`inset: 0`**（L414、L429、L610）= `top:0; right:0; bottom:0; left:0` 的简写，比四条属性短且不会漏。
- **`position: fixed` + `inset: 0`** 做全屏层：不受父容器 `overflow`/`transform` 影响（除非祖先有 `transform` 会改变 fixed 的包含块 —— 本项目没有）。
- **`display: flex; flex-direction: column` + `flex: 0 0 auto / 1 1 auto`**（L428-434、L446、L490、L565）：这是「头部固定、消息区撑满可滚、输入栏贴底」的经典三段式。`flex: 0 0 auto` = 不伸不缩，`flex: 1 1 auto` = 可伸可缩且基准 auto。**比 `position: absolute` 定位三段更抗内容变化。**
- **`box-sizing: border-box`** 反复出现：配合 `height: 50px` + `padding: 0 12px` 保证头部总高恒为 50px（否则 padding 会把高度撑成 74px）。
- **`min-width: 0`**（L577）：flex item 的默认 `min-width: auto` 会让长内容把容器撑破，输入框就再也压不到 `flex:1` 的预期宽度。这是 flex 布局最常见的"为什么 input 撑出去了"的解法。
- **`white-space: pre-wrap`**（L531）：保留换行与连续空格，让 AI 回复里的 `\n` 真实换行（内容是 `{{ }}` 插值，不解析 HTML → **没有 XSS 风险**，这是纯文本渲染的隐性优点）。
- **`word-break: break-word`**：长英文/URL 强制断行，避免溢出气泡。
- **`-webkit-overflow-scrolling: touch`**（L492）：老 iOS 的惯性滚动；现代浏览器已默认，属兼容残留。
- **`-webkit-tap-highlight-color: transparent`**（L392）：去掉移动端点击高亮灰块。
- **`user-select: none`**（L391）：悬浮球不可选中，避免长按选中文字。

### 6.3 过渡与动画

```scss
.agent-fade-enter-active, .agent-fade-leave-active { transition: opacity .22s ease-out }
.agent-fade-enter-from,  .agent-fade-leave-to     { opacity: 0 }

.agent-up-enter-active, .agent-up-leave-active { transition: transform .24s cubic-bezier(.22,.61,.36,1) }
.agent-up-enter-from,  .agent-up-leave-to     { transform: translateY(100%) }

.agent-slide-right-enter-active, .agent-slide-right-leave-active { transition: transform .24s ease-out }
.agent-slide-right-enter-from,  .agent-slide-right-leave-to     { transform: translateX(100%) }
```

- **`translateY(100%)` / `translateX(100%)` 用的是百分比**：相对**元素自身尺寸**，所以面板全屏时是"从屏幕下方整屏升起"，侧栏 78% 宽时是"从右侧整宽滑入"，一套写法两处复用。
- **`cubic-bezier(.22,.61,.36,1)`** 是常见的 "easeOutCubic" 近似，比 `ease-out` 收尾更干脆。
- **`agent-fade` 时长 0.22s vs `agent-up` 0.24s**：故意错开 20ms，让遮罩先"起"、面板稍后"落"，视觉上不那么齐刷刷（细节，但也意味着两者不是严格同步的）。
- **`@keyframes agent-typing-blink`**（L549-552）：在 `scoped` 样式里定义 keyframes，`vue-loader/vite-plugin-vue` 会**重命名 keyframes 并同步改写 `animation` 引用**，避免多组件同名冲突 —— 所以这里的 `animation: agent-typing-blink` 能匹配到同文件内的 `@keyframes`。
- **`0%,100% { opacity:1 } 50% { opacity:.35 }`**：呼吸闪烁而非硬切，视觉更柔和。

### 6.4 安全区与层叠顺序

```scss
padding-bottom: calc(8px + constant(safe-area-inset-bottom));
padding-bottom: calc(8px + env(safe-area-inset-bottom));
```

- **两条重复声明是故意的**：`constant()` 是 iOS 11.0–11.2 的旧语法，`env()` 是新标准。浏览器不认识 `constant()` 会**整条丢弃**，于是回落到下一条 `env()`；认识 `env()` 的则覆盖上一条。**顺序不能反**（旧语法在前、新语法在后）。
- **`env(safe-area-inset-bottom)`** 需要页面有 `viewport-fit=cover` 才非 0，否则只是 0（不影响布局）。
- **`font-variant-numeric: tabular-nums`**（L697）：等宽数字，让"10 轮 / 100 轮"对齐不跳动。

---

## 7. 问题清单（只列问题与建议方向，**不改代码**）

> 2026-12-02 更新：P0-1、P1-4 与 `agentChatStream` 相关的若干条已落地修复，代码现状见 §10「修复记录」；下表保留原始分析以便对照。

> 分级：**P0** = 会卡死主流程；**P1** = 有明确错误行为或资源浪费；**P2** = 一致性/健壮性/可读性。

### P0

| # | 位置 | 现象 | 根因 | 建议方向 |
|---|---|---|---|---|
| P0-1 | L198-204 `switchSession` | **流式进行中点「历史」切会话，输入框将永久卡在「思考中…」，再也发不出消息** | `turnSeq++` 后旧流的 `finally` 因 `turn !== this.turnSeq` **故意跳过** `sending = false`；而 `switchSession` 本身没有复位 `sending` | 在 `switchSession` 里补 `this.sending = false`（当晚 `newSession` L336 已有这一句，两处应一致）；更彻底的做法是把令牌与 `sending` 的复位职责收敛到一个 `invalidateTurn()` 方法，避免"每加一个切会话入口就漏一次"。**2026-12-02 已修复**：`switchSession` 改为调用新增的 `abortStream()`，该方法在中止流的同时复位 `sending` |

### P1

| # | 位置 | 现象 | 建议方向 |
|---|---|---|---|
| P1-1 | L72 `@keyup.enter="send"` | **中文输入法**按回车选词时会误把半句话发出去（`.enter` 修饰符不看 `event.isComposing`） | 改为 `@keydown.enter` 并在处理器里判断 `e.isComposing \|\| e.keyCode === 229` 才 return；或 `@keyup.enter.exact` 仍不够（它只约束修饰键，不约束组合态） |
| P1-2 | L15-17 + L427-435 | `.agent-mask`（z 2190）被 `.agent-panel`（z 2200、`inset:0`、不透明背景）**完全覆盖**，点击遮罩关面板这条路径**永远走不到** → 死代码 | 要么删掉遮罩层，要么把面板改成非全屏（如 `top: 10vh`）让遮罩露出；若保留全屏抽屉，关闭只留头部按钮 + 手势，注释里"点遮罩关闭"的描述应删掉 |
| P1-3 | L319-326 `sendLegacy` | 非 506 的失败（如 502）`pushSystem` 后**没有 break**，循环继续第 1 轮 → **同一个 query 再发一次、再报一次相同错误**，用户会看到两条一样的系统提示 | catch 里除 506 分支外，其余应 `pushSystem(...)` 后立即 `break`；或把重试条件收窄为 `if (attempt === 0 && isStaleSession(e)) continue` 且其余路径统一 `break`。**2026-12-03 已修复**：`this.pushSystem(...)` 之后补 `break` |
| P1-4 | L270 `agentChatStream` 调用 | 关闭面板 / 切会话 / 新建会话都**不会真正中断** fetch：后端仍在生成、仍计费，客户端只是丢弃结果 | `agentChatStream` 增加 `signal` 参数透传给 `fetch`，组件持有 `AbortController`，在 `switchSession` / `newSession` / `closePanel`（可选）时 `abort()`；配合 `turnSeq` 双保险。**2026-12-02 已修复**：新增第三个参数 `{ signal, idleTimeout }`，组件在 `switchSession` / `newSession` / `beforeUnmount` 调 `abortStream()`（`closePanel` 仍不中断，保留"关面板后台继续生成"的体验） |
| P1-5 | L205-226 `restoreHistory` | 失败只处理 506；其它错误（501 未登录、网络故障、5xx）**完全静默**，用户看到的是空聊天窗，与"没有历史"无法区分；且 506 时**不清空 `messages`**，`sessionId` 已为空但旧消息仍在，后续提问会新开会话并把消息接到旧内容后面 | catch 里对非 506 错误也 `pushSystem(errorMessage(e))`；506 时同时 `this.messages = []` 并 `pushWelcome()`，保证"会话已失效"的状态在 UI 上自洽 |
| P1-6 | L292 `this.messages.pop()` | 盲删**最后一项**，隐含依赖"占位气泡此刻一定在末尾"；一旦将来在 `catch` 之前插入任何消息（比如加一条"正在重试"提示），就会误删用户可见内容 | 改为按引用删除：`const idx = this.messages.indexOf(live); if (idx > -1) this.messages.splice(idx, 1)` |

### P2

| # | 位置 | 现象 | 建议方向 |
|---|---|---|---|
| P2-1 | L40 `:key="index"` | 消息用 index 作 key，`restoreHistory` 整体替换数组时会**按位置复用 DOM**：角色/内容错位时 Vue 只做 patch 而非重建，切换会话可能出现一瞬间的旧气泡残影；滚动位置也不会重置 | 优先 `:key="msg.id \|\| index"`（历史消息有 `id`），或给每条消息在前端生成稳定 uid |
| P2-2 | L274 每个 token 一次 `scrollToBottom()` | 每个 delta 都 `$nextTick` + 读写 `scrollTop/scrollHeight`，**强制同步布局**；高频 token（几十/秒）在低端机上会掉帧 | 用 `requestAnimationFrame` 合并：设 `pendingScroll = true`，一帧内只滚一次；或只在"用户原本就在底部"时才自动滚（避免打断用户上翻查看） |
| P2-3 | L230-247 `errorBody` / `errorMessage` | 拿不到 errno 时一律落到"网络连接异常"。HTTP 500/404 返回 HTML 或空 body 时，`e.response.data` 不是 JSON，`body.errno` 为 `undefined`，于是**把服务端故障报成网络问题**，误导排查 | `errorBody` 额外读 `e.response.status`（axios error）与 `e.httpStatus`（`agentChatStream` 已挂 L34），在 `errorMessage` 里按 5xx / 4xx 给出更准文案 |
| P2-4 | L372 `$agent-color-light: #E4574F` | 注释 L370 说"气泡/输入/抽屉全部走 tokens"，但这一支是硬编码色值；换主题/换品牌色时会与 `--brand-deep` 渐变脱节 | 在 `design/tokens.css` 里补一支 `--brand-light`，此处改为 `var(--brand-light)` |
| P2-5 | L67-73 输入框 / L35 消息区 | 输入无 `maxlength`；消息区无虚拟滚动或分页，长会话（几百轮）DOM 节点线性增长 | 输入加 `maxlength`（如 200）并在超长时给出提示；消息区可只渲染最近 N 条（"上翻加载更多"） |
| P2-6 | L4 悬浮球 | `<div>` 充当按钮：不可键盘聚焦、无 `role`/`aria-label`、无 `tabindex`，读屏器读不出"打开智能导购" | 改 `<button type="button" aria-label="打开智能导购">`，保留现有类名即可（样式需补 `border:none; padding:0`） |
| P2-7 | L277 vs L308 | **两个分支读返回值的层级不同**：流式 `res.data`（payload 的 data），同步 `res.data.data`（axios response → 业务包 → data）。差一层 `.data`，极易抄错或重构时改错 | 在 `agent.js` 层统一契约为"都返回业务 `data`"，把 axios 的 `.data` 收敛进 api 函数（如 `agentChat` 内部 `return res.data`），组件不再关心传输层形状 |
| P2-8 | L148/L151 | 事件监听用的是全局 `window` 自定义事件，隐式契约（事件名、payload 形状）没有集中声明 | 把事件名提为常量（如 `export const AGENT_OPEN_EVENT = 'leomall:agent-open'`）供两处 import，避免字符串各写一遍后失配 |
| P2-9 | L42/L46 模板分支 | 非 `system` / 非 `user` 的未知 role（如后端未来返回 `tool`、`error`）会静默退化成 AI 白卡 | 在 `restoreHistory`/流式写入处做一次 role 白名单归一化，未知 role 映射到 `system` 或加独立样式 |
| P2-10 | L59 `@click="goDetail(goods)"` | `goods-card` 实际 `emit('click', goods.id)`，但父组件忽略 payload、直接用作用域里的 `goods` 对象。**功能正确（保住了 `recommendationId`），但语义易误读**，后人照 `goods-card` 的 emit 签名改代码就会丢埋点 id | 在 `goods-card` 的 emit 里带上完整对象，或在本组件写一行注释说明"此处刻意不用 emit payload"；也可让 `goDetail` 只收 id、`recommendationId` 另存到 `msg` 上 |
| P2-11 | L375 悬浮球 `bottom: 70px` | 与 Tabbar 高度的耦合只存在于注释（"避开 Tabbar"），Tabbar 高度一变就重叠 | 把 Tabbar 高度提为 token（如 `--tabbar-h`），此处 `bottom: calc(var(--tabbar-h) + 14px)` |
| P2-12 | 全局 | 组件无「滚动到底」浮标、无「重新生成 / 停止生成」按钮；流式中用户无法中断（只能切会话，而切会话会触发 P0-1） | 流式中把「发送」按钮切成「停止」，调用 `AbortController.abort()` 并把 `sending` 复位 —— 顺带把 P0-1 的触发路径堵掉一半 |

---

## 8. 建议补的测试点（当前无单测）

| 场景 | 期望 |
|---|---|
| 未登录点发送 | 不出请求、`inputText` 保留、出现 system 提示 |
| 流式正常 | 逐字出现 → `done` 后内容与 `reply` 完全一致（无重复 delta） |
| 流式中途切会话 | 新会话正常可发消息（**P0-1 回归点**） |
| 流式中途关面板再开 | 内容不丢、不重复、不串会话 |
| 后端不支持流式（首次 `fetch` 非 2xx） | 占位气泡被移除、走 `sendLegacy`、只出现一条 AI 回复 |
| 同步接口 506 | 自动清 token → 重试一次成功；仍失败则提示 |
| 同步接口 502 | **只提示一次**（P1-3 回归点） |
| 历史接口 506 | 清本地 sessionId，UI 回到"空会话 + 欢迎语" |
| 推荐 10 条 | 只渲染 4 条（历史 / 流式 / 同步三条路径都要验） |
| 点推荐卡 | 先上报再跳转；上报失败不影响跳转；面板已关闭、详情页不被遮挡 |

---

## 9. 一句话总结

`index.vue` 用 **Options API + 三态 UI + 一个自增令牌** 把「流式对话」这件本来很脏的事做得很干净：**状态只认 `messages` 一个源，竞态只用 `turnSeq` 一个数，错误只走 `errorBody` 一个口**。真正需要动手修的只有两处半 —— `switchSession` 漏复位 `sending`（P0-1）、`sendLegacy` 漏 `break`（P1-3）、以及遮罩被全屏面板盖死（P1-2）这半处死代码。

---

## 10. 修复记录（2026-12-02）

本次只动「流式通道」相关代码，未触碰业务逻辑与 UI。

### 10.1 改动文件

| 文件 | 改动 |
|---|---|
| `h5/src/api/agent.js` | 重写 `agentChatStream`：新增 `options.signal` / `options.idleTimeout`；抽出 `parseSseFrame`；接帧改为 CRLF 兼容；单帧坏 JSON 跳过；done 立即停读；`finally` 里 `reader.cancel()`；HTTP 非 2xx 解析错误体拿 `errno/errmsg` |
| `h5/src/components/AgentChat/index.vue` | 新增 `streamAbort` 字段与 `abortStream()` 方法；`send()` 传入 `signal`、捕获 `cancelled` 后静默返回；`switchSession` / `newSession` / `beforeUnmount` 调 `abortStream()` |
| `deploy/cloud/nginx/leomall.conf` | `/leomall/` location 增加 `proxy_buffering off;`，否则 nginx 会把 token 攒块下发，流式退化为一次性输出 |

### 10.2 对应问题

| 原问题 | 处理 |
|---|---|
| 无超时/无取消，后端卡住时 `sending` 永久为 true | `options.idleTimeout`（默认 120s 无数据即中止，每收到数据重置）→ 抛 `code='ECONNABORTED'`，复用组件既有「响应有点慢」文案；`options.signal` 支持外部取消 → 抛 `cancelled=true` |
| `throw` 分支不释放连接 | `finally` 统一 `reader.cancel()` |
| `done` 后不主动停读 | 外层 `while (!final)` 感知到 done 立即退出并 cancel |
| 只认 `\n\n`，CRLF 下零输出 | 每块先 `\r\n → \n`、孤立 `\r → \n` 再切帧 |
| 多行 `data:` 直接拼接 | 按规范 `\n` 连接；只吃掉冒号后一个前导空格，token 首空格保留 |
| HTTP 非 2xx 只有 `httpStatus` | 尝试解析错误体，补 `errno/errmsg` |
| `JSON.parse` 无保护 | 单帧失败 `console.warn` 后跳过，不再整条流失败 |
| 501 只提示不跳登录 | **未改**（涉及清 token + 跳转的产品决策，见 §10.3） |
| `onDelta` 同步执行反压 | **未改**（仍建议组件侧 rAF 合并滚动，见 P2-2） |
| 浏览器不支持 `ReadableStream` | 已有 `!res.body` 抛错 + 组件回退同步接口；新增"无 `AbortController` 也退化可用"的保护 |
| 部署侧缓冲 | nginx 配置已补 `proxy_buffering off`（需重新加载才会生效） |

### 10.3 仍需产品/运维决定的点

1. **501 的处置不一致**：axios 拦截器会清 token 并跳 `#/login`，流式路径只弹一句提示。要不要在 `send()` 的 catch 里对 `errno === 501` 做同样动作，属于产品决策。
2. **没有「停止生成」按钮**：`abortStream()` 已具备能力，缺的是 UI 入口（流式中把「发送」切成「停止」）。
3. **nginx 配置改动需在部署机 `nginx -s reload` 后才生效**；若线上还有 CDN / 反向代理层，同样需要关闭缓冲，否则流式仍会成块到达。

### 10.4 验证

- `node --check`：`agent.js`（按 ESM 校验）通过；
- `@vue/compiler-sfc` `parse` + `compileScript`：`AgentChat/index.vue` 编译通过；
- 本地 SSE 假服务端冒烟 9 项全部通过：CRLF + 半帧、token 前导空格、坏帧跳过、done 立即返回、`errno` 透传、外部取消、空闲超时、无 `AbortController` 退化、服务端正常关流。

### 10.5 补充修复（2026-12-03）

- **P1-3 已修复**：`sendLegacy()` 的非 506 失败路径补 `break`，一次失败不再发两遍请求、不再弹两条相同提示。
- **服务间令牌轮换**：`agent/.env` 的 `INTERNAL_API_TOKEN` 从历史默认值换成 64 位强随机串；Java BFF 侧通过用户级环境变量 `LEOMALL_AGENT_INTERNAL_TOKEN` 注入同值。`agent/.env.example` 中的旧默认值同步清空，只留占位说明。
- **端到端验证**：用同一密钥签发测试 JWT 调用 `POST /leomall/wx/agent/chat`，返回 `errno=0`；Agent 访问日志中 `POST /commerce/intents` 为 **200**（旧令牌仍为 401，符合预期）。

---

## 11. 启动前置条件速查（2026-12-03）

本轮改动没有改变任何一端的启动命令，但改变了「启动前必须存在什么」：

| 端 | 启动命令（与改动前一致） | 必须存在的东西 | 改动后的生效方式 |
|---|---|---|---|
| Agent | `.venv\Scripts\python.exe -m uvicorn app.presentation.server:app --host 127.0.0.1 --port 8000`（工作目录 `agent`） | `agent/.env` 的 `INTERNAL_API_TOKEN`（`load_dotenv` 自动读取，进程环境变量优先） | 改 `.env` 后重启进程 |
| BFF | `java -jar server/leomall-all/target/leomall-all-0.1.0-exec.jar` | 进程环境里的 `LEOMALL_AGENT_INTERNAL_TOKEN` 与 `LEOMALL_JWT_SECRET`（后者缺失或短于 32 字符即启动失败；线上 compose 在插值阶段就报错） | 变量是启动时快照，必须**新开终端**再启动 |
| nginx | `docker compose restart nginx` / `nginx -s reload` | — | `proxy_buffering off` 不 reload 不生效 |
| h5 | `npm run dev` / `npm run build` | — | 无变化 |

四条实际结论：

1. 两侧变量名不同：`agent/.env` 的 `INTERNAL_API_TOKEN`，到 Java 侧叫 `LEOMALL_AGENT_INTERNAL_TOKEN`（`application-wx.yml` 无默认值）。
2. **只配一侧必出问题**：本机 agent 有令牌就校验、BFF 空值则不发 `X-Internal-Token` → 401；线上容器里 agent 的 `HOST=0.0.0.0`，令牌为空会被启动自检直接拒绝。
3. 旧终端不继承后设的变量，这是"配置明明改了却还 401"的头号原因。
4. 线上改 `.env` 必须 `docker compose up -d backend agent`；`restart` 复用旧环境，等于没改。

详见 `deploy/cloud/README.md` §3 / §3.1（线上）与 `agent/README.md`「与本机 BFF 联调」（本机）。

