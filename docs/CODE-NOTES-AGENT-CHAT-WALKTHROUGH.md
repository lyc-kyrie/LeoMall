# 逐行讲解 — `h5/src/components/AgentChat/index.vue`

> 对象：`AgentChat`（智能导购：悬浮球 → 全屏抽屉 → 历史侧栏 → SSE 流式对话）
> 关联：`src/api/agent.js`、`src/components/goods-card/index.vue`、`src/App.vue`、`src/utils/request.js`、`h5/vite.config.mjs`
> 说明：本文**只讲代码与语法**，按源码行号顺序逐段推进；不涉及改造建议。

---

## 0. 先建立「一个 .vue 文件被谁处理」的框架

```
index.vue
 ├── <template>  → @vitejs/plugin-vue 交给 Vue 模板编译器
 │                  产物是 render() 函数（运行时创建 VNode）
 ├── <script>    → 交给 babel/esbuild，产物是 defineComponent({...}) 的 options 对象
 └── <style>     → 交给 sass（lang="scss"）+ 插件加 scoped 标记
```

三者是**三个独立编译单元**，互相只通过「模板里出现的方法名/数据名」关联：

- 模板里写 `openPanel`，编译器不会报错，运行时才去 `instance.openPanel` 上找；
- `ref="msgList"` 在模板里只是个字符串，真正的 DOM 引用由运行时的 ref 机制在 `this.$refs` 上挂载；
- 样式里的 `.agent-panel` 能不能命中模板元素，取决于 `scoped` 编译出的属性选择器（见 §3.0）。

读这个文件时，按 **「模板 = 视图契约」「script = 状态与行为」「style = 视觉与层级」** 三条线分开看，就不会被行号打乱。

---

# 第一部分：`<template>` L1-111

## 1.1 L1-2：SFC 根与组件最外层容器

```html
<template>
  <div class="agent-chat">
```

- `<template>` 是 **SFC 语法块**，不是 Vue 的内置 `<template>` 组件（同名但不同层：一个在编译期，一个在运行时）。SFC 顶层**只允许一个 template 块**。
- 根元素 `.agent-chat` 是一个**没有样式的纯容器**（`<style>` 里全文没有 `.agent-chat` 规则）。它的存在意义是给整个组件一个唯一根节点 —— Vue 3 允许多根（fragment），但这里保留单根，便于父组件（`App.vue`）把它当整体摆放。
- 注意它**不是** `position: fixed`：真正浮动的元素（悬浮球、遮罩、面板、侧栏）各自 `fixed`，都锚定到视口。所以 `.agent-chat` 本身在文档流里高度为 0，不会撑开页面。

## 1.2 L3-12：悬浮球

```html
    <!-- 悬浮球：固定右下角，避开 Tabbar -->
    <div class="agent-fab" v-show="!visible" @click="openPanel">
      <svg class="agent-fab-icon" viewBox="0 0 24 24" xmlns="http://www.w3.org/2000/svg">
        <path d="M12 3C6.6 3 2 6.7 2 11.2c0 2.3 1.2 4.3 3.1 5.7L4.4 21l4.2-1.9c1.1.3 2.2.5 3.4.5 5.4 0 10-3.7 10-8.4S17.4 3 12 3z" fill="#ffffff"/>
        <circle cx="7.8" cy="11.2" r="1.25"/>
        <circle cx="12" cy="11.2" r="1.25"/>
        <circle cx="16.2" cy="11.2" r="1.25"/>
      </svg>
      <span class="agent-fab-text">AI</span>
    </div>
```

逐行：

| 行 | 内容 | 说明 |
|---|---|---|
| L3 | HTML 注释 | 模板里的注释**不会**出现在渲染结果（编译期被丢弃），只给读代码的人看。这一点与「运行时要保留的注释」不同 —— 后者得写成 `<!-- -->` 之外的 v-html 或文本。 |
| L4 | `v-show="!visible"` | 指令值是**表达式**（`!visible` 取反），不是字符串。`v-show` 编译为 `vShow(el, value)` 指令，切换 `element.style.display`；这里初始 `visible=false` → `!false=true` → 悬浮球显示。 |
| L4 | `@click="openPanel"` | `@` 是 `v-on:` 的简写。值可以是**方法引用**（`openPanel`）、**内联语句**（`count++`）、**内联函数**（`() => ...`）。这三种形态编译器会走不同分支：方法引用直接当 handler 赋值（不包一层函数），内联语句包成 `$event => (stmt)`。 |
| L5 | `<svg viewBox="0 0 24 24">` | `viewBox` 定义**用户坐标系**：`x y width height`。配合样式里的 `width/height: 22px`，实现「坐标系 24×24、显示 22×22」的等比缩放。缺 `viewBox` 时缩放会按像素硬算而变形。 |
| L5 | `xmlns` | 内联 SVG 在 HTML 文档里其实可省略（HTML 解析器会特殊处理 `<svg>`），保留是习惯写法，对 `<img src="*.svg">` 类用法无影响。 |
| L6 | `path d="M12 3C6.6 3 2 6.7 2 11.2c0 ... z"` | `d` 是路径数据。`M`=绝对 moveto，`C`=三次贝塞尔（绝对），小写 `c`=相对贝塞尔，`L`=绝对 lineto，小写 `l`=相对，`z`=闭合路径。**大小写决定绝对/相对坐标**，这是 SVG path 语法的核心规则。这条路径画的是一个圆角气泡轮廓。 |
| L6 | `fill="#ffffff"` | SVG **表现属性**，等价于 CSS `fill: #fff`。优先级低于 CSS 规则，所以样式里能把 `circle` 的 `fill` 改成品牌色而不影响 `path`。 |
| L7-9 | `<circle cx cy r>` | 三个圆点：`cx/cy` 是圆心坐标（同一用户坐标系），`r` 是半径。**没有写 `fill`** → 继承默认 `fill: black`，随后被 `.agent-fab-icon circle { fill: var(--brand) }`（L400-402）覆盖成品牌色。于是视觉上是「白色气泡 + 品牌色三点」。 |
| L11 | `<span class="agent-fab-text">AI</span>` | 纯文本，无绑定。配合 L404-410 的样式（11px、`line-height: 1`、`letter-spacing`）压在图标下方。 |

**语法点：为什么 `v-show` 而不是 `v-if`**

- `v-if` 在 false 时**不生成 VNode、元素不存在**（`this.$refs` 为 `undefined`）；切换时销毁/重建，会重跑 SVG 解析。
- `v-show` 元素**永远存在**，只改 `display`。成本是首屏多一个节点，收益是切换零重建。
- 本组件还有副作用要考虑：`.agent-fab` 若用 `v-if`，关面板时会消失再出现，`&:active` 的缩放态会闪。

## 1.3 L14-17：遮罩层

```html
    <!-- 遮罩 -->
    <transition name="agent-fade">
      <div class="agent-mask" v-if="visible" @click="closePanel"></div>
    </transition>
```

| 行 | 说明 |
|---|---|
| L14 | 注释说明视觉意图。 |
| L15 | `<transition>` 是 **Vue 内置组件**（运行时的 `Transition`），无需 import、无需注册。它本身**不渲染任何 DOM**，只对唯一子元素做「插入/移除时的类名编排」。 |
| L15 | `name="agent-fade"` 决定过渡类名前缀：`agent-fade-enter-from` / `-enter-active` / `-enter-to` / `-leave-from` / `-leave-active` / `-leave-to`。样式在 L418-425 定义了其中四个。 |
| L16 | `v-if="visible"` —— `transition` **必须**由 `v-if` / `v-show` / 动态组件切换来触发。用 `v-if` 是因为「插入/移除」这个时机会被 `transition` 精确捕获；`v-show` 只改 `display`，不会走 enter/leave 钩子。 |
| L16 | `@click="closePanel"` 绑在遮罩**自身**，靠点击目标就是遮罩来判断「点到了面板外部」。子元素（面板）上的点击不会冒泡成"点遮罩"吗？——会冒泡到 `.agent-mask` 吗？不会，因为面板不是遮罩的子节点，两者是兄弟。 |
| L17 | `</transition>` |

## 1.4 L19-21：抽屉面板的开标签

```html
    <!-- 抽屉式聊天面板 -->
    <transition name="agent-up">
      <div class="agent-panel" v-if="visible">
```

- 同样用 `v-if` 触发过渡，`name="agent-up"` 对应 L436-443（`transform: translateY(100%) → 0`），即「从屏幕下方整屏升起」。
- **`translateY(100%)` 的百分比是相对元素自身高度**，而 `.agent-panel` 是 `inset: 0`（整屏高），所以 100% 恰好等于"完全移到视口下方之外"。
- 这一层与遮罩是**两个独立的 transition**，动画时长不同（0.24s vs 0.22s，见 L419 / L438）。

## 1.5 L22-33：面板头部

```html
        <div class="agent-header">
          <span class="agent-title">智能导购</span>
          <div class="agent-header-actions">
            <button class="agent-btn" type="button" @click="openHist">历史</button>
            <button class="agent-btn" type="button" @click="newSession">新会话</button>
            <button class="agent-close" type="button" @click="closePanel">
              <svg viewBox="0 0 24 24" xmlns="http://www.w3.org/2000/svg">
                <path d="M6 6l12 12M18 6L6 18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/>
              </svg>
            </button>
          </div>
        </div>
```

| 行 | 说明 |
|---|---|
| L22 | `.agent-header` 是 flex 三段式的第一段（`flex: 0 0 auto`，L446）。 |
| L23 | 标题用 `<span>` 而非 `<h1>`：不需要语义层级，也不希望继承全局标题样式。 |
| L25/L26 | `type="button"` **必须写**。原生 `<button>` 默认 `type="submit"`，一旦祖先出现 `<form>`，点击会触发表单提交/刷新。这是「看起来无害但会埋雷」的属性。 |
| L25 | `@click="openHist"` / `@click="newSession"`：方法引用形态，Vue 直接把它注册为监听器，**不会**额外包一层 `$event =>`。 |
| L28-29 | 关闭图标是**内联 SVG**：`fill="none"`（不要填充）+ `stroke="currentColor"` + `stroke-width="2"` + `stroke-linecap="round"`。 |
| L29 | `d="M6 6l12 12M18 6L6 18"`：一条路径里放了**两段互不相连的线**。`M6 6` 移到 (6,6)，`l12 12` 相对画到 (18,18) —— 这是 `\`；再 `M18 6` 跳到 (18,6)，`L6 18` 绝对画到 (6,18) —— 这是 `/`。两段一起就是 ✕。不需要 `z`，因为不是闭合图形。 |
| L29 | `stroke="currentColor"` 是 CSS 关键字：取**元素自身 `color` 属性**的值。由于 `.agent-close` 设了 `color: #fff`（L478），图标自动变白；若父级换肤，图标跟着变，无需改 SVG。 |

## 1.6 L35-42：消息列表容器与前两种角色

```html
        <div class="agent-messages" ref="msgList">
          <div
            class="agent-msg-row"
            :class="'is-' + msg.role"
            v-for="(msg, index) in messages"
            :key="index"
          >
            <div v-if="msg.role === 'system'" class="agent-system">{{ msg.content }}</div>
```

| 行 | 说明 |
|---|---|
| L35 | `ref="msgList"` 是 **Options API 的字符串 ref**。Vue 3 中，普通元素上的 ref 在挂载后指向**真实 DOM 节点**；组件上的 ref 指向组件对外暴露的实例。这里随后在 `scrollToBottom()` 里用它读 `scrollHeight`。 |
| L36-41 | 一个元素上同时出现：静态 `class`、动态 `:class`、`v-for`、`:key`。**Vue 允许静态 class 与 `:class` 共存**，编译时会合并成一个 `normalizeClass([静态, 动态])`。 |
| L38 | `'is-' + msg.role` 是**字符串拼接表达式**（不是模板字符串，这里用 `+` 更短）。产出 `is-user` / `is-assistant` / `is-system`，分别被 L499-511 的三条规则接管布局。 |
| L39 | `v-for="(msg, index) in messages"` —— 数组遍历的**解构签名** `(value, index)`。若遍历对象则是 `(value, key, index)`。第一参数永远是值，这是 Vue 的固定约定（与 `Object.entries` 顺序不同）。 |
| L40 | `:key="index"` 必须放在 `v-for` **所在元素**上。`key` 是 diff 算法的身份标识：同 key 视为同节点，只做属性/子节点 patch。 |
| L42 | `v-if="msg.role === 'system'"` 用**严格相等**而非 `==`：避免类型隐式转换带来的意外匹配。 |
| L42 | `{{ msg.content }}` 是**文本插值**，编译为 `createTextVNode(toDisplayString(msg.content))`。关键：它**不会**解析 HTML（不是 `v-html`），所以模型返回的内容即使含 `<script>` 也只是文本 —— 这是默认安全的渲染方式。 |

## 1.7 L43-50：非 system 分支（用户气泡 / AI 气泡 / 思考中）

```html
            <template v-else>
              <div
                class="agent-bubble"
                :class="msg.role === 'user' ? 'agent-bubble-user' : 'agent-bubble-assistant'"
              >{{ msg.content }}<span
                  v-if="msg.role === 'assistant' && sending && !msg.content"
                  class="agent-typing"
                >思考中…</span></div>
```

| 行 | 说明 |
|---|---|
| L43 | `<template v-else>`：`<template>` 在**渲染期不产生 DOM 节点**（只产生一个 fragment 包裹），所以这里等价于「v-else 分支可以有多根子节点」。`v-else` 必须**紧邻** `v-if`，中间除注释外不能有其他元素 —— 否则编译器报 `v-else/v-else-if has no adjacent v-if`。 |
| L44-46 | `:class` 用**三元表达式**在两种气泡样式中二选一。`msg.role === 'user'` 为真 → 红底白字；否则 → 白卡。这是一条「默认兜底」约定：任何非 user 的 role 都落到 AI 白卡，不会出现无样式的裸气泡。 |
| L47 | `>{{ msg.content }}<span` —— **`}}` 与 `<span` 之间没有空格/换行**。这是有意为之：`{{ }}` 前后若有空白，编译器会保留为文本节点，而气泡样式是 `white-space: pre-wrap`（L531），那个空白会被**真实渲染**成可见空格，导致「思考中…」前面多一个空格。 |
| L48-49 | 三个条件用 `&&` 串联，语义是合取：① 是 AI 消息（用户消息不显示思考中）② 全局 `sending`（正在进行一轮请求）③ `!msg.content`（这条气泡还没有任何文字）。三者同时成立才显示，即「占位气泡的空窗期」。 |
| L48 | **为什么用 `!msg.content`**：占位气泡刚 push 时 `content` 是空串；收到第一个 token 后 `content` 非空，条件自动失效，loading 消失转正文。一个条件同时表达「加载中」与「已开始输出」两个状态，不必额外维护 `loading` 布尔量。 |
| L50 | `</div>` 收尾。注意 `<span>` 在 `.agent-bubble` **内部**，所以 loading 文案会跟着气泡的背景、字体、圆角一起走，不会溢出成独立元素。 |

## 1.8 L51-61：推荐商品区

```html
              <div
                class="agent-recs"
                v-if="msg.role === 'assistant' && msg.recommendations && msg.recommendations.length"
              >
                <goods-card
                  v-for="(goods, gi) in msg.recommendations"
                  :key="gi"
                  :goods="recItem(goods)"
                  @click="goDetail(goods)"
                />
              </div>
```

| 行 | 说明 |
|---|---|
| L51-54 | `class` 与 `v-if` 分两行写只是格式化（`prettier` 对多属性元素的换行）。 |
| L53 | **三层防御式条件**：`role === 'assistant'`（用户消息不展示推荐）、`msg.recommendations`（字段可能不存在，先判断真值）、`.length`（空数组不渲染空容器，避免多出一个 `margin-top: 8px` 的空白块）。 |
| L55-60 | `<goods-card>` 是**局部注册的组件**（见 L363-365 的 `components: { GoodsCard }`）。模板里用 **kebab-case**，注册时用 **PascalCase** —— Vue 3 编译器会把 kebab 归一化为 Pascal 去查注册表，两种写法等价。 |
| L56 | `v-for="(goods, gi) in msg.recommendations"`：`recommendations` 是每条 AI 消息**自己携带**的数组，所以 `v-for` 嵌在行 `v-for` 内层 —— 两层循环，外层是消息，内层是推荐卡。 |
| L57 | `:key="gi"` 用内层索引。因为推荐项没有稳定业务 id（后端字段里没有 `itemId`），用索引保证同一消息内的卡片不串位。 |
| L58 | `:goods="recItem(goods)"` —— **prop 的值是一个方法调用**。每次渲染都会执行 `recItem` 并返回**新对象**。Vue 不比较对象引用做「是否重渲染」判断（那由 `key` 决定），所以新对象不会导致额外渲染，只是每次 patch 时 `props.goods` 是新的。 |
| L59 | `@click="goDetail(goods)"` —— 这里的 `goods` 是**父作用域 `v-for` 的变量**，不是子组件 emit 出来的值。`goods-card` 内部实际 `emit('click', goods.id)`（`goods-card/index.vue` L2），但父组件忽略了 payload、直接用自己手里的原始对象，因为 `recommendationId` 只存在于原始推荐项上。 |
| L60 | `/>` 自闭合：SFC 模板允许自闭合自定义组件（Vue 编译器支持，非 HTML 规范要求）。 |
| L61 | `</div>` |

## 1.9 L66-77：输入区

```html
        <div class="agent-input-bar">
          <input
            class="agent-input"
            v-model="inputText"
            type="text"
            placeholder="说说你想买点什么…"
            @keyup.enter="send"
          />
          <button class="agent-send" type="button" :disabled="sending" @click="send">
            {{ sending ? '思考中…' : '发送' }}
          </button>
        </div>
```

| 行 | 说明 |
|---|---|
| L66 | 输入栏是 flex 三段式的最后一段（`flex: 0 0 auto`，L565）。 |
| L68 | `v-model="inputText"` 作用在**原生 input** 上时，编译产物是 `:value` + `@input`（Vue 3 对原生元素用 `patchProp` 写 `value`，并监听 `input` 事件写回）。所以它是**真正双向**的：`this.inputText = ''`（L259）会立刻清空输入框。 |
| L69 | `type="text"` 显式声明，避免某些浏览器/输入法的默认行为差异。 |
| L70 | `placeholder` 是静态属性，不做绑定。 |
| L71 | `@keyup.enter="send"` —— `.enter` 是**按键修饰符**，编译为 `withKeys(handler, ['enter'])`，内部判断 `event.key` 是否为 `'Enter'`（或兼容的 keyCode 13）。用 `keyup` 而不是 `keydown`：`keydown` 在长按时会重复触发；`keyup` 一次按键只触发一次。 |
| L74 | `:disabled="sending"` 是**布尔 attribute 绑定**：`sending` 为 true 时渲染出 `disabled` 属性，为 false 时移除。原生 button 的 `disabled` 会同时禁止点击与键盘触发（Tab/Enter），这是它优于「自己拦截点击」的地方。 |
| L75 | `{{ sending ? '思考中…' : '发送' }}` 用三元做**状态回显**，与 disabled 状态严格同步，用户能看懂"为什么点不动"。 |
| L72 | `@keyup.enter` 与 `@click` 都指向同一个 `send()`，两个入口共享同一套前置校验（L249-250）。 |

## 1.10 L78-79：面板闭合

```html
      </div>
    </transition>
```

- `</div>` 关掉 `.agent-panel`；
- `</transition>` 关掉 `agent-up` —— 至此面板整块结束。

## 1.11 L82-109：历史会话侧栏

```html
    <!-- 历史会话侧栏抽屉（自绘固定层，层级高于聊天面板 2200） -->
    <transition name="agent-fade">
      <div class="agent-hist-mask" v-if="showHist" @click="showHist = false"></div>
    </transition>
    <transition name="agent-slide-right">
      <div class="agent-hist" v-if="showHist">
        <div class="agent-hist_head">
          <span>历史会话</span>
          <button class="agent-hist_close" type="button" @click="showHist = false">
            <svg viewBox="0 0 24 24" xmlns="http://www.w3.org/2000/svg">
              <path d="M6 6l12 12M18 6L6 18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/>
            </svg>
          </button>
        </div>
        <div class="agent-hist_list">
          <div v-if="!sessions.length" class="agent-hist_empty">暂无历史会话</div>
          <div
            v-for="s in sessions"
            :key="s.sessionId"
            class="agent-hist_item"
            :class="{ 'is-active': s.sessionId === sessionId }"
            @click="switchSession(s)"
          >
            <div class="agent-hist_title">{{ s.title || s.lastQuery || '未命名会话' }}</div>
            <div class="agent-hist_meta">{{ s.addTime }} · {{ s.turnCount || 0 }} 轮</div>
          </div>
        </div>
      </div>
    </transition>
```

| 行 | 说明 |
|---|---|
| L82 | 复用 `agent-fade`（L418-425）—— 过渡是**按名字复用**的，同一组件里可以有多处 `<transition name="agent-fade">`，类名相同、效果一致。 |
| L83 | `@click="showHist = false"` 是**内联赋值语句**。编译器把它包成 `$event => (showHist = false)`（注意这里 `showHist` 是 `this.showHist` 的代理访问）。简单状态翻转不值得单独写一个方法。 |
| L85 | `name="agent-slide-right"`，与面板的 `agent-up` 方向不同（横向 vs 纵向），所以必须用不同的名字、不同的 keyframes。 |
| L86 | `v-if="showHist"` —— 与面板的 `visible` 是**两个独立开关**，因此可以「面板开着的同时弹出历史侧栏」。层级上侧栏（2300）压过面板（2200），符合这个交互。 |
| L87 | `.agent-hist_head` 里的 `<span>`，无绑定。 |
| L89 | 关闭按钮同样 `type="button"`，同样内联赋值，同样内联 SVG（`currentColor` 取 `.agent-hist_close` 的 `color: var(--text-3)`，即灰色 ×）。 |
| L96 | `v-if="!sessions.length"` 空态。**初始 `sessions` 是 `[]`（L133）**，所以首帧就是"暂无历史会话"，不会出现 `undefined.length` 报错。 |
| L98 | `v-for="s in sessions"` —— 只有一个参数时不写括号，`s` 即元素。这是 `v-for` 的简写形态。 |
| L99 | `:key="s.sessionId"` 用**业务 id**。会话列表会整体刷新、可能重排，用业务 id 才能让 diff 准确复用/新建节点。 |
| L101 | `:class="{ 'is-active': s.sessionId === sessionId }"` 是**对象语法**：key 是类名、value 是真值判断。只有当前会话那一项加 `is-active`，样式在 L681-683（`background: var(--brand-soft)`）。注意模板里 `sessionId` 会自动解析成 `this.sessionId`。 |
| L102 | `@click="switchSession(s)"` —— 传参形态。编译器生成 `$event => switchSession(s)`，`$event` 被丢弃。 |
| L104 | `s.title \|\| s.lastQuery \|\| '未命名会话'` 三级兜底。**模板里可用 `\|\|`**，因为插值内部是单表达式 JS 语境（不能写 `if`、不能写多语句）。 |
| L105 | `·` 是一个普通分隔符字符（非实体），`{{ s.turnCount \|\| 0 }}` 对 `undefined` 兜底成 0。注意 `\|\|` 会把 `0` 也当成假值 —— 这里结果是 `0`，恰好等价。 |
| L108-109 | 收尾：`.agent-hist` → `transition`。 |

## 1.12 L110-111

```html
  </div>
</template>
```

关掉根 `.agent-chat`、结束 template 块。**到这一行，整棵视图树的结构就完整了**：三个 fixed 层（悬浮球/遮罩+面板/遮罩+侧栏）都是根的直接子节点（彼此兄弟），没有嵌套依赖，因此各自可以用独立的 z-index 决定前后。

---

# 第二部分：`<script>` L113-367

## 2.1 L114-115：文件头注释

```js
// 阶段2D-3：气泡规范（用户红底白字/AI 白卡）+ 推荐卡复用 goods-card + 胶囊输入 + 历史侧栏抽屉
// 2026-11-25：流式输出（fetch SSE）+ 推荐上限 4 + 点商品自动收起面板
```

两行都是**变更履历**（不是 JSDoc，不进 IDE 提示）。写法约定：`阶段编号 + 日期 + 本次做了什么`。这类注释的价值在于——半年后看到一段奇怪的代码，能立刻定位它是哪次迭代的产物。

## 2.2 L116-117：导入

```js
import { agentChat, agentChatStream, agentSessions, agentHistory, agentClear, agentClick } from '@/api/agent'
import GoodsCard from '@/components/goods-card'
```

| 行 | 说明 |
|---|---|
| L116 | **具名导入**：一次性把 6 个 API 函数从模块里取出。`@` 是 `vite.config.mjs` L30-31 配的 alias（`@ → h5/src`），Vite 在编译期做路径替换，浏览器最终拿到的是相对路径 dom。 |
| L116 | `.js` 后缀省略 —— `vite.config.mjs` L29 的 `resolve.extensions` 里包含 `.js`/`.vue`，所以无扩展名可以解析到。 |
| L117 | **默认导入**组件对象（SFC 的 script 部分 `export default {...}` 就是这个对象）。变量名 `GoodsCard` 是 PascalCase，随后在 L364 用作注册 key。 |

**语法点：`import` 提升**。ESM 的 import 是**静态声明**，在模块求值前完成绑定。所以下面的 `MAX_RECOMMENDATIONS`（L121）虽然定义在 `data()` 之前，`data()` 里引用它也不存在 TDZ 问题 —— 因为 `data()` 是**函数体**，只在实例创建时执行，那时模块顶层语句早已跑完。

## 2.3 L119-121：模块级常量

```js
const STORAGE_KEY = 'agentSessionId'
// 产品决策 2026-11-25：推荐商品上限 4（后端已钳制，前端兜底）
const MAX_RECOMMENDATIONS = 4
```

| 行 | 说明 |
|---|---|
| L119 | 会话 id 的 localStorage key。**为什么抽常量**：它同时被 L140（读）、L201（写）、L222/L311/L332（删）使用，四处字符串字面量极易写错一处；抽常量后拼错会直接 `undefined`，比"静默用了不同的 key"好排查。 |
| L121 | 推荐上限。出现在 L214（历史回放）、L284（流式结果）、L316（同步兜底）**三条不同的数据入口**，是「同一业务规则在多条路径上必须一致」的典型场景。 |

**语法点：为什么放模块作用域而不是 `data()`**

- `data()` 返回的对象会被 `reactive()` 代理 → 读取时多一层 Proxy 拦截，且这些字段会出现在 Vue Devtools 的状态树里（噪声）。
- 常量不参与响应式，放模块顶部（或 `Object.freeze`）即可。判据：**会变化的进 `data`，不变的放模块**。

## 2.4 L123-137：组件选项对象与 `data`

```js
export default {
  name: 'AgentChat',
  data() {
    return {
      visible: false,
      messages: [],
      inputText: '',
      sending: false,
      sessionId: '',
      showHist: false,
      sessions: [],
      // 轮次序号：新会话/切换会话时递增，让仍在跑的旧流式回调失效
      turnSeq: 0
    }
  },
```

| 行 | 说明 |
|---|---|
| L123 | SFC 的 `<script>` 导出**默认对象**即组件选项。`@vitejs/plugin-vue` 会把它包装成 `defineComponent(options)`，从而获得 props/emits 的类型推导与运行时校验。 |
| L124 | `name: 'AgentChat'` 三个用途：Devtools 里显示的名字、递归组件自引用、被 `<keep-alive :include="[...]">` 按名匹配（本项目 include 里没有它，但约束仍在）。 |
| L125 | `data()` **必须是函数**。返回新对象保证每个实例独立；写成对象字面量 Vue 3 直接抛错（`data` must be a function）。 |
| L126 | `return {` —— 返回的每个 key 都会成为实例上的响应式属性。 |
| L127 | `visible: false` 初始关闭：首屏只有悬浮球。 |
| L128 | `messages: []` —— **唯一消息数据源**（模板只做投影）。元素形状约定为 `{ id?, role, content, recommendations, addTime? }`。 |
| L129 | `inputText: ''` 与 `v-model` 双向绑定。 |
| L130 | `sending: false` 单轮进行中标志，同时驱动按钮 disabled 与「思考中」文案。 |
| L131 | `sessionId: ''` **空串 = 没有会话**，下一轮请求会让后端新建并回传 id。 |
| L132 | `showHist: false` 历史侧栏开关，独立于 `visible`。 |
| L133 | `sessions: []` 历史列表，初始空数组（保证 `!sessions.length` 可读）。 |
| L134 | 注释解释 `turnSeq` 的**用途**（不是解释类型，而是解释约定）。好注释的标准：写"为什么"，而不是"是什么"。 |
| L135 | `turnSeq: 0` 竞态令牌。初值 0，`++` 后从 1 开始。 |

**语法点：`data` 的响应式原理（Vue 3）**

`data()` 返回的对象被 `reactive()` 包成 Proxy。之后：

- `this.messages.push(x)` → 命中数组的 `push` 拦截（Vue 对数组方法做了 instrument）→ 触发依赖更新；
- `this.messages[0].content = 'y'` → 命中 `set` 拦截（**Proxy 能拦截索引赋值，Vue 2 的 defineProperty 做不到**）；
- `this.messages = []` → 命中顶层 `set`，替换引用。

这三条是后面 `send()` 里「先 push 再取回代理」写法能成立的根本原因。

## 2.5 L138-145：`created`

```js
  created() {
    // 已有会话且已登录才还原历史；未登录时不发无效请求
    const sid = window.localStorage.getItem(STORAGE_KEY)
    if (sid && window.localStorage.getItem('Authorization')) {
      this.sessionId = sid
      this.restoreHistory(sid)
    }
  },
```

| 行 | 说明 |
|---|---|
| L138 | `created` 是 Vue 3 Options API 的**选项函数**（等价于组合式 API 的 setup 主体）。触发时机：实例创建完成、`data`/`methods` 已就绪、**尚未挂载 DOM**。 |
| L139 | 注释说明这段的**两个前置条件**，对应 L141 的 `&&`。 |
| L140 | 读缓存。`window.localStorage` 是同步 API，无网络开销；key 与 `api/agent.js` 无关（那是 token 的 key `Authorization`）。 |
| L141 | `sid && localStorage.getItem('Authorization')` —— **短路求值**。`sid` 为空串（假值）时右侧不再执行；`Authorization` 不存在时整体为假，不进分支。**结果是不发注定失败的请求**。 |
| L142 | `this.sessionId = sid` 先落到实例状态，后续 `send()` 会带上它续聊。 |
| L143 | 异步拉历史（**不 await**）。`created` 不能是 `async`（Vue 不会等它），所以这里发出去就返回；真正的渲染在 `.then` 里完成。 |
| L145 | `},` 结尾 |

**语法点：为什么这里不能碰 `$refs`**

`created` 早于首次渲染 → DOM 不存在 → `this.$refs.msgList` 是空。所以滚动到底的动作必须放在 `restoreHistory().then`（异步，晚于 mount）里，且被 `$nextTick` 再包一层（见 L217）。

## 2.6 L146-149：`mounted`

```js
  mounted() {
    // 「我的」页 AI 导购入口唤起
    window.addEventListener('leomall:agent-open', this.openPanel)
  },
```

| 行 | 说明 |
|---|---|
| L146 | `mounted`：组件挂载到 DOM 之后触发，此时 `$refs` 可用。 |
| L148 | 订阅**自定义事件**。`leomall:agent-open` 由 `views/user/tabbar-user-module.vue` L57 通过 `window.dispatchEvent(new CustomEvent('leomall:agent-open'))` 派发。 |
| L148 | `this.openPanel` 传的是**方法引用**。Vue 3 在初始化 Options API 时会把每个 method `bind(publicThis)` 一次并缓存到实例上，所以 `this.openPanel` **每次访问都返回同一个函数**（引用相等）。 |

**语法点：为什么"引用相等"很关键**

`removeEventListener` 靠**引用比对**来解绑。这里 L151 用了同一个 `this.openPanel`，所以能解开。若写成 `window.addEventListener('x', () => this.openPanel())`，每次求值都新建箭头函数，`removeEventListener` 必然失败 → 组件销毁后仍响应事件 → 泄漏。**事件监听的 add/remove 必须传同一个函数引用**，这是硬约束。

**为什么用 window 自定义事件而不是 Vuex/emit**

发起方（用户页组件）与接收方（`App.vue` 下的常驻组件）之间**没有父子关系**，中间隔着 `router-view`。跨组件树的广播，最短路径就是原生事件总线（`window`）。用 `CustomEvent` 而非 `new Event` 是为了将来能携带 `detail` 数据。

## 2.7 L150-152：`beforeUnmount`

```js
  beforeUnmount() {
    window.removeEventListener('leomall:agent-open', this.openPanel)
  },
```

- `beforeUnmount` 是 **Vue 3 命名**（Vue 2 叫 `beforeDestroy`）。触发时机：组件即将卸载、DOM 仍在。
- 与 L148 严格配对 —— **凡是 add，必须有 remove**，且同一引用。
- 选择 `beforeUnmount` 而不是 `unmounted`：解绑监听不需要等 DOM 移除，早一步做少一个窗口期。

## 2.8 L154-160：`openPanel`

```js
    openPanel() {
      this.visible = true
      if (this.messages.length === 0) {
        this.pushWelcome()
      }
      this.scrollToBottom()
    },
```

| 行 | 说明 |
|---|---|
| L154 | 方法简写语法（`openPanel() {}`，等价于 `openPanel: function() {}`），ES6 shorthand。 |
| L155 | 打开面板 → 模板 L21 的 `v-if` 变真 → `<transition>` 开始 enter 流程（加 `agent-up-enter-from` → 下一帧移除）。 |
| L156 | **幂等条件**：只在"没有消息"时打招呼。这样反复开合面板不会重复插入欢迎语，不需要额外 `welcomed` 标记。 |
| L157 | 调用 `pushWelcome()`（L164）。 |
| L158 | 滚动到底。此时面板刚插入，`$nextTick` 里 DOM 已就绪（见 L171-178 的拆解）。 |

## 2.9 L161-163：`closePanel`

```js
    closePanel() {
      this.visible = false
    },
```

- 只翻一个布尔值，**`v-if` 转为 false → `<transition>` 走 leave 流程**（加 `agent-leave-from` → `agent-leave-active` → `agent-leave-to`，结束后移除 DOM）。
- **不做任何清理**：`messages`、`sessionId`、`inputText` 都保留 —— 关面板不等于结束会话，下次打开继续聊。这是与 `newSession()` 的关键区别。

## 2.10 L164-170：`pushWelcome`

```js
    pushWelcome() {
      this.messages.push({
        role: 'assistant',
        content: '你好呀～我是你的智能导购。告诉我你想买什么、预算多少，我来帮你挑好物！',
        recommendations: []
      })
    },
```

| 行 | 说明 |
|---|---|
| L165 | `this.messages.push(...)` 命中 Vue 的数组 instrument → 触发依赖更新 → 模板 L39 的 `v-for` 重跑。 |
| L166 | `role: 'assistant'` —— 刻意**不是** `'system'`。因为欢迎语要显示成「AI 白卡」（L539-544），而 system 是居中的灰胶囊（L513-522）。**数据上的 role 决定了视觉上的样式**。 |
| L167 | 文案口语化、带 `～`，与 L254 的系统提示（"你还没有登录…"）语气区分：一个是"导购在说话"，一个是"平台在提示"。 |
| L168 | `recommendations: []` —— **必须给空数组**。模板 L53 的条件里先判断 `msg.recommendations` 是否存在，若缺这个字段会直接短路；给 `[]` 是为了统一消息形状，让所有消息都具备同样的字段。 |
| L169 | `})` |

## 2.11 L171-178：`scrollToBottom`

```js
    scrollToBottom() {
      this.$nextTick(() => {
        const box = this.$refs.msgList
        if (box) {
          box.scrollTop = box.scrollHeight
        }
      })
    },
```

| 行 | 说明 |
|---|---|
| L172 | `this.$nextTick(cb)` 把回调推到**本次 DOM 更新完成之后**执行。这是 Vue 的核心机制：数据变更只标脏，DOM patch 在微任务里批量做。所以"改数据 → 立刻读 DOM 尺寸"必然读到旧值，必须 `nextTick`。 |
| L173 | `this.$refs.msgList` —— 对应模板 L35 的 `ref="msgList"`。普通元素上拿到的是 **DOM 节点**（`HTMLDivElement`）。 |
| L174 | `if (box)` 防御：`v-if="visible"` 为 false 时面板不存在，ref 为 `undefined`（Vue 3 里未挂载的 ref 是 `undefined` 而非 `null`）。 |
| L175 | `scrollTop = scrollHeight` —— **最朴素的滚底**：把滚动位置设成内容总高，浏览器自动钳到"最大值"，即贴底。 |
| L175 | 为什么不用 `scrollTo({behavior:'smooth'})`：流式逐字追加时，平滑滚动会被下一次赋值打断，视觉上抖成一片；瞬间置底反而稳。 |

## 2.12 L179-187：`recItem`

```js
    recItem(goods) {
      return {
        id: goods.goodsId,
        name: goods.name,
        picUrl: goods.picUrl,
        retailPrice: goods.retailPrice,
        counterPrice: goods.counterPrice
      }
    },
```

| 行 | 说明 |
|---|---|
| L179 | 入参是**后端推荐项**（字段名以 `goodsId` 命名）。 |
| L181 | **字段改名**：`goodsId → id`。因为 `goods-card` 的模板里用 `goods.id`（`goods-card/index.vue` L2），而它又是"共用组件"（搜索结果页也在用），不能为导购的字段名去改组件。改名责任落在调用方。 |
| L182-186 | **白名单投影**：只透传卡片真正需要的 5 个字段（名称、图、零售价、划线价）。多余字段（如 `recommendationId`、`isNew`/`isHot`）不传，让子组件的输入形状最小化。 |

**语法点：这是 Adapter（适配器）模式**

`goods-card` 只知道"我要 `id/name/picUrl/retailPrice/counterPrice`"，不知道"后端叫 `goodsId`"。**跨层字段命名差异在边界处翻译一次**，内部所有组件都用自己的语言。这也是本项目里有 `core` 层做字段映射的总原则。

## 2.13 L188-197：`openHist`

```js
    openHist() {
      this.showHist = true
      agentSessions()
        .then(res => {
          this.sessions = (res.data && res.data.data) || []
        })
        .catch(() => {
          this.sessions = []
        })
    },
```

| 行 | 说明 |
|---|---|
| L189 | **先开 UI，再发请求**（乐观 UI）。用户点「历史」立刻看到侧栏，列表位置先显示空态（L96），数据回来再填。若反过来先 await 再开，会有明显延迟感。 |
| L190 | `agentSessions()` 无参数（GET 接口，token 由拦截器加）。 |
| L191 | `.then(res => ...)` —— `res` 是 **axios response**（因为 `request.js` 拦截器 `return response`），不是业务包。 |
| L192 | `(res.data && res.data.data) || []` —— **双层取数 + 双兜底**。`res.data` 是业务包 `{errno, data}`，`res.data.data` 才是数组。中间那层 `&&` 防的是响应结构异常（`res` 为空/`data` 缺失），末尾 `|| []` 防的是"成功但 data 为 null"。 |
| L193 | 赋值给 `sessions` → 模板 L98 的 `v-for` 重渲染。 |
| L194-196 | `.catch(() => { this.sessions = [] })` —— **失败也赋空数组**。目的不是掩盖错误，而是保证**类型稳定**：`sessions` 永远是可 `.length` 的数组，模板不会因为 `undefined` 崩掉。这类失败不该打断用户（他要的是"看历史"，不是"看报错"）。 |

## 2.14 L198-204：`switchSession`

```js
    switchSession(s) {
      this.turnSeq++
      this.sessionId = s.sessionId
      window.localStorage.setItem(STORAGE_KEY, s.sessionId)
      this.showHist = false
      this.restoreHistory(s.sessionId)
    },
```

| 行 | 说明 |
|---|---|
| L198 | 入参 `s` 是 L102 传进来的会话对象（`{sessionId, title, lastQuery, addTime, turnCount}`）。 |
| L199 | `this.turnSeq++` —— **后置自增**：表达式值是**旧值**（但这里不接收返回值，只为了递增）。作用是让所有 `turn !== this.turnSeq` 的旧流回调立即失效（见 L271）。 |
| L200 | 切到目标会话 id。 |
| L201 | 立刻写缓存：下次冷启动 `created` 会读它，恢复到这个会话。 |
| L202 | 关侧栏 —— 选中即收起，符合"选完就走"的移动端手势。 |
| L203 | 异步拉历史（不 await）。成功后 L215 整体替换 `messages`。 |

## 2.15 L205-226：`restoreHistory`

```js
    restoreHistory(sid) {
      agentHistory({ sessionId: sid })
        .then(res => {
          const data = res.data.data
          const list = data && data.messages ? data.messages : []
          this.messages = list.map(m => ({
            id: m.id,
            role: m.role,
            content: m.content || '',
            recommendations: (m.recommendations || []).slice(0, MAX_RECOMMENDATIONS),
            addTime: m.addTime
          }))
          this.scrollToBottom()
        })
        .catch(e => {
          // 会话已失效（506）：清掉本地残留，后续提问会自动开启新会话
          if (this.isStaleSession(e)) {
            window.localStorage.removeItem(STORAGE_KEY)
            this.sessionId = ''
          }
        })
    },
```

| 行 | 说明 |
|---|---|
| L206 | `agentHistory({ sessionId: sid })` —— **对象参数**（axios 的 `params` 会序列化成 query string：`?sessionId=xxx`）。 |
| L208 | 取业务数据。注意这里直接 `res.data.data`（没做 `&&` 防御），因为 `.then` 只在成功分支执行，结构可信。 |
| L209 | `data && data.messages ? data.messages : []` —— 对"老会话没有 messages 字段"的兜底。 |
| L210 | `this.messages = list.map(...)` —— **整体替换而非 push**。触发顶层 `set`，最省心的全量刷新。 |
| L211-215 | 逐字段构造 UI 模型：<br>• `id`：保留后端主键（将来可用作 `:key`）<br>• `role`：原样<br>• `content: m.content \|\| ''`：把 `null` 归一成空串 —— 否则模板 `{{ }}` 会显示 "null"，而且 L48 的 `!msg.content` 判断也会失真<br>• `recommendations: (m.recommendations \|\| []).slice(0, MAX)`：老会话可能存了 10 条（上限改之前），回放时同样钳到 4，保证视觉一致<br>• `addTime`：原样保留，模板目前未用 |
| L217 | 替换完成后滚底（`$nextTick` 内）。 |
| L219 | `.catch(e => ...)` |
| L221 | `isStaleSession(e)` 见 L235-237。 |
| L222-223 | 506 = 会话在服务端已失效 → 清掉本地 id，`sessionId` 置空。这样下一次 `send()` 会带空 id 去请求，后端自动新建会话。 |

## 2.16 L227-229：`pushSystem`

```js
    pushSystem(content) {
      this.messages.push({ role: 'system', content, recommendations: [] })
    },
```

- `role: 'system'` → 模板 L42 命中 → 渲染成居中的灰胶囊（`.agent-system`，L513-522）。
- `content` 用了 **ES6 属性简写**（`content` 等价于 `content: content`）。
- `recommendations: []` 保持消息形状统一。
- **语义**：这不是"AI 说的话"，而是"平台给用户的提示"（未登录、会话失效、服务异常）。视觉上居中、灰色，正是为了不与 AI 气泡混淆。

## 2.17 L230-234：`errorBody`

```js
    errorBody(e) {
      if (!e) return {}
      // 流式错误把 errno/errmsg 直接挂在 Error 上；axios 错误在 response.data
      return e.data || (e.response && e.response.data) || (e.errno !== undefined ? e : {})
    },
```

| 行 | 说明 |
|---|---|
| L231 | `!e` 兜底：`catch` 理论上一定有值，但防御空值避免后续读属性报错。 |
| L233 | 三个分支用 `\|\|` 串联，**第一个真值即命中**。逐分支看：<br>① `e.data`：命中 **axios 业务错误**。因为 `request.js` L54 对 `silentError` 请求执行 `Promise.reject(response)`，抛的是整个 response，业务包就在 `.data`。<br>② `e.response && e.response.data`：命中 **axios 传输错误**（超时/断网/5xx），errno 在服务端响应体里；无响应时 `e.response` 为 `undefined`，`&&` 短路成 `undefined`。<br>③ `e.errno !== undefined ? e : {}`：命中 **流式错误**。`agent.js` L63/L71 是 `const err = new Error(...); err.errno = payload.errno`，errno 直接挂在 Error 自身，所以把 `e` 当 body 用。 |
| L233 | 为什么第三分支要用 `!== undefined` 而不是真值判断：`errno = 0` 表示成功（虽然不会进 catch），用真值判断会误判。**ID/枚举类字段永远用显式空值判断**。 |

## 2.18 L235-237：`isStaleSession`

```js
    isStaleSession(e) {
      return this.errorBody(e).errno === 506
    },
```

- 把「某种错误是不是会话失效」这个判断**收敛成一个谓词方法**，两处调用（L221、L320）共用同一口径。
- `506` 是本项目自定义的业务错误码（会话已失效/过期），与 HTTP 状态码无关。

## 2.19 L238-247：`errorMessage`

```js
    errorMessage(e) {
      const body = this.errorBody(e)
      if (body.errno === 501) return '登录状态已失效，请重新登录后再咨询～'
      if (body.errno === 506) return '上一轮会话已失效，请点「新会话」后重新提问～'
      if (body.errno === 502) return body.errmsg || '导购服务暂时不可用，请稍后再试～'
      const timedOut = e && (e.code === 'ECONNABORTED' || /timeout/i.test(e.message || ''))
      if (timedOut) return '导购服务响应有点慢，请稍后再试一次～'
      if (body.errmsg) return body.errmsg
      return '网络连接异常，请检查网络后重试～'
    },
```

| 行 | 说明 |
|---|---|
| L239 | 先归一化，后面所有判断都基于 `body`，不用反复写三种形态。 |
| L240 | `501` → 未登录。文案给出**动作**（重新登录）。 |
| L241 | `506` → 会话失效。文案**指名按钮**（「新会话」），因为用户不知道这个业务概念。 |
| L242 | `502` → 服务端内部错误。优先用后端 `errmsg`（更具体），没有再兜底。 |
| L243 | 超时判断兼容两种形态：axios 的 `e.code === 'ECONNABORTED'`，以及任何 message 含 `timeout` 的（fetch 抛的 Error 没有 code，只能正则）。`e &&` 前置防 `e` 为空。`/timeout/i` 的 `i` 是不区分大小写。 |
| L245 | `body.errmsg` 兜底：其它业务错误尽量把后端原话给用户。 |
| L246 | 最终兜底。 |

**为什么这些文案要写在这里，而不是靠全局拦截器**

`api/agent.js` L5 给 6 个接口都打了 `silentError: true`。`request.js` L53 和 L80 见到这个标记就：不弹全局 Toast、不跳登录页、把原始错误对象原样 reject 给调用方。于是「501 请登录 / 502 网站内部错误」这些**通用文案不会作用在导购接口上** —— 因为只有本组件知道 506 该引导用户"点新会话"。**全局拦截器负责通用错误，业务组件负责业务语义**，这是职责划分。

## 2.20 L248-302：`send()` —— 拆成 8 段逐行

### 段 A：L248-250 入口与护栏

```js
    async send() {
      const text = this.inputText.trim()
      if (!text || this.sending) return
```

| 行 | 说明 |
|---|---|---|
| L248 | `async` 让函数返回 Promise —— 模板里 `@click="send"` 不会等它，但内部可以 `await`。**错误不会抛到全局**，因为函数内部有 try/catch。 |
| L249 | `trim()` 去掉首尾空白：`"   "` 不算有效输入。同时把清洗后的文本存进 `text`，后面所有请求都用它（而不是再用 `inputText`）。 |
| L250 | 单行双护栏：`!text` 防空、`this.sending` 防连点。这是**逻辑层**的护栏，与 L74 的 `:disabled`（**UI 层**）构成双保险 —— 键盘回车不受 disabled 限制，所以必须有这一行。 |

### 段 B：L252-257 未登录前置拦截

```js
      // 未登录：不发请求，直接给出准确引导（避免 501 被误报成服务故障）
      if (!window.localStorage.getItem('Authorization')) {
        this.pushSystem('你还没有登录，请先登录后就能和导购对话啦～（点底部「我的」进入登录，输入内容已保留）')
        this.scrollToBottom()
        return
      }
```

| 行 | 说明 |
|---|---|
| L253 | 直接查 localStorage 里的 token。为空 → 请求必然 501，与其发出去再报错，不如本地就拦住。 |
| L254 | 用 `pushSystem` 而不是 AI 气泡：这是"平台提示"，语气与身份都对。文案末句"输入内容已保留"是**承诺**，对应下一段的行为。 |
| L255 | 滚底让提示可见。 |
| L256 | `return` —— **注意此时没有清 `inputText`**。用户登录回来后，刚才打的内容还在。这是"体验优先"的具体实现：清空+报错会让用户重打一遍。 |

### 段 C：L259-262 落用户消息 + 占位气泡

```js
      this.inputText = ''
      this.messages.push({ role: 'user', content: text, recommendations: [] })
      // 流式占位气泡：delta 逐字追加；取数组里的响应式代理而非 push 前的原始对象
      this.messages.push({ role: 'assistant', content: '', recommendations: [] })
```

| 行 | 说明 |
|---|---|
| L259 | 清输入框（因为 `v-model` 双向，UI 立即空）。 |
| L260 | 先把用户消息落库 —— **先显示自己的话，再去请求**，符合聊天产品的基本预期。 |
| L261 | 这行注释是**全文件最关键的知识点**，它解释了下一行为什么要"取回代理"。 |
| L262 | 占位气泡：`content: ''` + `recommendations: []`。模板 L48 的 `sending && !msg.content` 会让它显示"思考中…"。 |

**语法点：为什么占位气泡要"先 push 再取回"（L263）**

- `this.messages` 是 `reactive()` 代理。
- `this.messages.push(obj)` 时，**原始 `obj` 被存进 raw 数组**，但你从代理上 `[index]` 读出来的是一个 **reactive proxy 包装**。
- 如果直接持有 push 前的原始对象并改它（`obj.content += token`），**Proxy 拦截不到** → 视图不更新。
- 所以必须 `this.messages[this.messages.length - 1]` 从代理上读回来。**Vue 3 用 Proxy 才能做到这一点；Vue 2 的 `Object.defineProperty` 对数组索引不拦截，这行写法在 Vue 2 下无效**（得用 `Vue.set` 或换做法）。

### 段 D：L263-267 取代理、拿令牌、置状态

```js
      const live = this.messages[this.messages.length - 1]
      const turn = ++this.turnSeq
      this.scrollToBottom()
      this.sending = true
      let streamed = false
```

| 行 | 说明 |
|---|---|
| L263 | `live` = 占位气泡的**响应式代理**。后续所有流式写入都改 `live.content`。 |
| L264 | **前置自增 `++this.turnSeq`**：表达式值是**自增后**的新值。所以 `turn` 一定等于"当前最新序号"，后面 `turn !== this.turnSeq` 的失效判定才成立。若写 `this.turnSeq++`，`turn` 拿到旧值，自己就把自己判失效了 —— 这是极易踩的坑。 |
| L265 | 先滚一次，让占位气泡和"思考中"立刻可见。 |
| L266 | `sending = true` → 按钮变 disabled、文案变"思考中…"。 |
| L267 | `streamed` 是**闭包变量**：由 `onDelta` 写（L272），由 `catch` 读（L287）。它只承担一个语义——"这一轮到底有没有产出可见内容"。 |

### 段 E：L268-275 发起流式请求 + 逐帧回调

```js
      try {
        try {
          const res = await agentChatStream({ sessionId: this.sessionId, query: text }, token => {
            if (turn !== this.turnSeq) return
            streamed = true
            live.content += token
            this.scrollToBottom()
          })
```

| 行 | 说明 |
|---|---|
| L268 | **外层 `try`**：只有 `finally`（L296），不管顾降级。 |
| L269 | **内层 `try`**：负责降级策略（L285 的 catch）。两层分工见 §2.20 末。 |
| L270 | `agentChatStream(data, onDelta)` 是 `api/agent.js` 里的手写 SSE 客户端：`fetch` POST + `ReadableStream`。第一个参数是请求体（`sessionId` 为空时后端会新建），第二个是**逐 token 回调**。 |
| L270 | `await` 等到的是 `done` 帧的 payload（`{errno, data}`），不是 axios response —— 所以 L277 读 `res.data` 而不是 `res.data.data`。 |
| L271 | **令牌校验放在回调内部**，也就是每来一个 token 都判一次。因为流是异步持续的：用户可能在第 50 个 token 时切了会话，后面 150 个必须逐个丢弃。 |
| L272 | `streamed = true` 只在真正收到 token 时置位 —— 这是"降级时回滚整泡还是保留半截"的分水岭。 |
| L273 | `live.content += token` —— 字符串拼接赋值，命中代理的 `set` → 触发重渲染。**必须改 `live` 而不是某个原始对象**。 |
| L274 | 每追加一批就滚底，保证最新文字始终可见。 |

### 段 F：L276-284 收尾对齐

```js
          if (turn !== this.turnSeq) return
          const data = (res && res.data) || {}
          if (data.sessionId) {
            this.sessionId = data.sessionId
            window.localStorage.setItem(STORAGE_KEY, data.sessionId)
          }
          // 以 final 全量文本为准覆盖流式片段（上游瞬时错误重试可能产生重复 delta）
          live.content = data.reply || live.content || '抱歉，我暂时没能组织好语言，请再问我一次～'
          live.recommendations = (data.recommendations || []).slice(0, MAX_RECOMMENDATIONS)
```

| 行 | 说明 |
|---|---|
| L276 | 请求返回后再校验一次令牌：若中途切了会话，**不写 sessionId、不覆盖内容**。 |
| L277 | `(res && res.data) \|\| {}` —— 流式返回的是 payload，`res.data` 就是业务 data。`\|\| {}` 防 `res` 为空。 |
| L278-281 | 新会话：后端在 `done` 帧里回传生成的 `sessionId` → 落到实例 + 缓存。**这是"首次对话自动建会话"的实现点**，前端不需要单独调新建接口。 |
| L283 | **全量覆盖而非追加**：`data.reply` 是完整文本，用它盖掉流式拼出来的那串。原因写在注释里——上游若因瞬时错误重试，可能产生重复 delta，逐字拼出的文本会重复；以 final 为准是最终一致的做法。<br>三级兜底链：`data.reply` → `live.content`（已流出的半截）→ 默认道歉语。 |
| L284 | `(data.recommendations \|\| []).slice(0, MAX)` —— 空值兜底 + 上限钳制。推荐卡的数据是**随 done 帧一次性给出**的，不是流式的。 |

### 段 G：L285-295 内层 catch 的两种降级

```js
        } catch (e) {
          if (turn !== this.turnSeq) return
          if (streamed) {
            // 已有部分流式文本：保留已输出内容，追加错误提示
            this.pushSystem(this.errorMessage(e))
          } else {
            // 流式通道不可用（后端未升级/网络不支持）：移除占位气泡，回退旧同步接口
            this.messages.pop()
            await this.sendLegacy(text)
          }
        }
```

| 行 | 说明 |
|---|---|
| L285 | 捕获点：`fetch` 非 2xx（`agent.js` L32-36）、`event: error` 帧（L61-65）、`done.errno !== 0`（L69-73）、以及 `stream ended without result`（L68）。全部被抛成带 `errno` 的 Error。 |
| L286 | 令牌失效直接放弃 —— 不写任何状态，因为当前视图已经不属于这一轮。 |
| L287-289 | **`streamed === true` 分支**：用户已经看到半句话。整段抹掉会更困惑，所以保留已输出文本 + 追加一条系统提示（居中灰胶囊）说明"没说完"。 |
| L290-293 | **`streamed === false` 分支**：一个 token 都没收到 → 说明流式通道压根没建立（后端未升级 / 代理不支持 chunked / 中间层把 body 缓冲了）。此时占位气泡是纯污染，先 `pop()` 移除，再回退同步接口。 |
| L292 | `this.messages.pop()` 移除**最后一项**（就是那个空占位气泡）。 |
| L293 | `await this.sendLegacy(text)` —— 用同一个 `text` 走旧接口，用户感知不到"降级"，只看到"慢一点但答了"。 |

### 段 H：L296-301 外层 finally

```js
      } finally {
        if (turn === this.turnSeq) {
          this.sending = false
        }
        this.scrollToBottom()
      }
```

| 行 | 说明 |
|---|---|
| L296 | `finally` 无论成功失败都执行 → **`sending` 一定会被处理**，不会出现"永远转圈"。 |
| L297 | 守卫：**只有本轮仍是当前轮才复位** `sending`。设计意图是"旧流不配改新会话的状态"。 |
| L298 | 复位 → 按钮恢复可点。 |
| L300 | 最后一次滚底（内容已定稿）。 |

**语法点：为什么外层 `try` 没有 `catch`**

Java/JS 的 `try` 允许"只有 finally"。这里刻意如此：**降级逻辑全部集中在内层 catch**（"错了怎么办"是一个内聚的策略），外层只保证"不管怎样都要收尾"（"状态一定要复位"）。如果两层都写 catch，很容易出现"内层处理了、外层又处理一次"的重复提示。

## 2.21 L304-328：`sendLegacy`

```js
    // 旧同步接口兜底（流式不可用时）：保留失效会话自动换新重试
    async sendLegacy(text) {
      for (let attempt = 0; attempt < 2; attempt++) {
        try {
          const res = await agentChat({ sessionId: this.sessionId, query: text })
          const data = (res && res.data && res.data.data) || {}
          if (data.sessionId) {
            this.sessionId = data.sessionId
            window.localStorage.setItem(STORAGE_KEY, data.sessionId)
          }
          this.messages.push({
            role: 'assistant',
            content: data.reply || '抱歉，我暂时没能组织好语言，请再问我一次～',
            recommendations: (data.recommendations || []).slice(0, MAX_RECOMMENDATIONS)
          })
          break
        } catch (e) {
          if (attempt === 0 && this.isStaleSession(e)) {
            window.localStorage.removeItem(STORAGE_KEY)
            this.sessionId = ''
            continue
          }
          this.pushSystem(this.errorMessage(e))
        }
      }
    },
```

| 行 | 说明 |
|---|---|
| L304 | 注释点明职责：**只为"流式不可用"服务**，不是主路径。 |
| L305 | `async` —— 内部要 `await`。 |
| L306 | `for (let attempt = 0; attempt < 2; attempt++)` 手写两轮重试。**不用 `while(true)`**：必须给死循环设上限。 |
| L307 | `agentChat` 是同步接口（POST `/agent/chat`，timeout 60s）。 |
| L308 | **三层取数**：`res.data`（axios response 的 data）→ `.data`（业务包的 data）→ `\|\| {}`。比流式分支多一层，因为返回结构不同。 |
| L309-312 | 落 `sessionId`，逻辑与 L278-281 完全一致（新会话由后端生成）。 |
| L313-317 | **直接 push 终态消息**。注意没有占位气泡——因为调用方 L292 已经把占位 `pop()` 掉了，这里补一条完整的 AI 回复即可。 |
| L315 | `data.reply \|\| 默认道歉语` 兜底。 |
| L318 | `break` —— 成功即退出循环。 |
| L319-326 | catch 分支。 |
| L320 | `attempt === 0 && isStaleSession(e)`：**只在第 0 轮**允许"清会话重试"。第 1 轮再 506 就直接报错，防止"清 token → 再 506 → 再清"的循环。 |
| L321-322 | 清缓存 + 清实例状态 → 下一次请求带空 id → 后端新建会话。 |
| L323 | `continue` 进入第 1 轮。 |
| L325 | 非 506 的错误（或第 1 轮仍失败）：给系统提示。 |

**语法点：`break` / `continue` 在这套重试里扮演的角色**

- `continue` = "这次失败属于可恢复类型，进入下一轮"；
- `break` = "成功，重试结束"；
- 都不写 = "失败但不重试，循环自然走完" —— 也就是"错误已处理，结束"。

这套 for-retry 是**确定性错误重试**（会话失效），不带退避、不带抖动，因为 506 的重试不是"等网络恢复"，而是"换个会话立刻重来"。

## 2.22 L329-346：`newSession`

```js
    async newSession() {
      const oldSid = this.sessionId
      this.turnSeq++
      window.localStorage.removeItem(STORAGE_KEY)
      this.sessionId = ''
      this.messages = []
      this.inputText = ''
      this.sending = false
      this.pushWelcome()
      this.scrollToBottom()
      if (oldSid) {
        try {
          await agentClear({ sessionId: oldSid })
        } catch (e) {
          // 清会话失败静默忽略
        }
      }
    },
```

| 行 | 说明 |
|---|---|
| L329 | `async`：末尾要 `await agentClear`。 |
| L330 | **先存旧 id**。因为下面马上要把它清空，但清理服务端会话还需要它。 |
| L331 | `turnSeq++` 让所有在跑的旧流回调失效。 |
| L332 | 删缓存：下次冷启动不再恢复这个会话。 |
| L333 | `sessionId = ''`：下一轮提问让后端新建。 |
| L334 | `messages = []` **整体替换**（不是 `length = 0`），触发顶层 set，最干净的全量刷新。 |
| L335 | 清输入框（用户主动开新会话，残留的草稿也该清）。 |
| L336 | **`sending = false`** —— 关键：L331 已让令牌失效，旧流的 `finally` 会跳过复位（L297 的守卫），所以必须在这里补上，否则按钮会卡住。 |
| L337 | 打招呼（新会话从欢迎语开始）。 |
| L338 | 滚底。 |
| L339-345 | 服务端清理放在**最后**，且失败静默：<br>• `if (oldSid)` 防"本来就没有会话"时白调接口<br>• `try/catch` 包住是因为"用户点了新会话"这件事不能因为后端慢/失败而卡住<br>• `await` 在最末尾，此时 UI 已经是新会话状态（乐观 UI） |

## 2.23 L347-361：`goDetail`

```js
    async goDetail(goods) {
      // 有 recommendationId 才做点击上报，且失败不影响跳转
      if (goods.recommendationId !== undefined && goods.recommendationId !== null) {
        try {
          await agentClick({ recommendationId: goods.recommendationId })
        } catch (e) {
          // 上报失败忽略
        }
      }
      // 2026-11-25：先收起对话面板（含历史侧栏）再跳转，
      // 否则 fixed 全屏面板（z-index 2200）会盖住商品详情页
      this.showHist = false
      this.closePanel()
      this.$router.push({ name: 'detail', params: { itemId: String(goods.goodsId) } })
    },
```

| 行 | 说明 |
|---|---|
| L347 | `async`：要 `await` 埋点。 |
| L349 | **显式空值判断**而不是真值判断。原因：`recommendationId` 可能是 `0`，`if (goods.recommendationId)` 会把 0 当成"没有"。**ID 类字段永远用 `!== undefined && !== null`**。 |
| L350-351 | 先 `await` 埋点再跳转。`agentClick` 失败被 catch 吞掉 —— **埋点是旁路，绝不能阻断主流程**。 |
| L352-354 | 空 catch 带注释说明"故意忽略"。空 catch 必须写注释，否则后人以为是漏写。 |
| L356-357 | 注释解释**为什么要先关面板**：`.agent-panel` 是 `fixed; inset: 0; z-index: 2200`，而组件挂在 `App.vue` 的 `router-view` **之外** —— 路由切换**不会**卸载它，不手动关就会盖住详情页。 |
| L358 | 历史侧栏 z-index 更高（2300），所以也要一起清。 |
| L359 | 调 `closePanel()` 走 leave 过渡（留出 0.24s 动画）。 |
| L360 | `$router.push({...})` —— **命名路由**。`name: 'detail'` 对应 `router/items.js` L27-29 的 `path: '/items/detail/:itemId'`（且 `props: true`，所以 detail 组件以 props 接收 `itemId`）。<br>• 用 `name + params` 而不是拼字符串 URL：改路径时只需改 router 配置，调用方不动。<br>• `String(goods.goodsId)`：**路径参数天然是字符串**，显式转换避免 number 被拼进 URL 后的类型歧义（detail 组件通过 props 拿到的类型也稳定为 string）。 |

## 2.24 L363-366：组件注册

```js
  components: {
    GoodsCard
  }
```

- **ES6 属性简写**：`{ GoodsCard }` 等价于 `{ GoodsCard: GoodsCard }`，key 即模板里可用的标签名。
- 局部注册：只有本组件用得到（搜索结果页另行 import），避免全局注册带来的命名冲突与打包膨胀。
- 注册名 PascalCase ↔ 模板 kebab-case `<goods-card>` 自动归一化，两种写法等价。

---

# 第三部分：`<style lang="scss" scoped>` L369-699

## 3.0 L369-373：样式块头与局部变量

```scss
<style lang="scss" scoped>
// 阶段2D-3：同色相渐变（浅→深），气泡/输入/抽屉全部走 tokens
$agent-color: var(--brand);
$agent-color-light: #E4574F;
$agent-color-deep: var(--brand-deep);
```

| 行 | 说明 |
|---|---|
| L369 | `lang="scss"` → 交给 `sass`（`devDependencies` 里 `sass ^1.80.0`）编译。`scoped` → 编译期为每条选择器追加 `[data-v-xxxxxxx]` 属性选择器，实现**样式隔离**。见下方原理。 |
| L370 | 注释交代设计意图：统一走设计 token。 |
| L371 | **SCSS 变量装 CSS 变量**：编译后 `$agent-color` 被替换成字面量 `var(--brand)`，于是既享受 SCSS 的语义命名（改一处全改），又保留 CSS 变量的运行时能力（主题切换、dark mode）。 |
| L372 | `#E4574F` 是**字面色值**（浅色渐变端）。 |
| L373 | `var(--brand-deep)` 深色端。三者组合出 L452 的头图渐变 `linear-gradient(135deg, light 0%, deep 100%)`。 |

**语法点：`scoped` 到底做了什么**

编译产物大致是：

```css
.agent-panel[data-v-7a1b2c3d] { ... }
```

同时给模板里每个元素加上 `data-v-7a1b2c3d` 属性。因此：

- 本组件自己的元素一定带这个属性 → 命中；
- 子组件的**根元素**会同时继承父的 `data-v`（Vue 规定），所以 `.agent-recs` 的 grid 布局能作用到 `goods-card` 的根节点；
- 子组件**内部**元素不带父的 `data-v` → 命中不了，想穿透必须 `:deep()`。

**语法点：SCSS 变量为什么不用 import**

`vite.config.mjs` L52-56 配了：

```js
scss: { additionalData(source) { return '@use "@/assets/scss/_var.scss" as *;\n@use "@/assets/scss/_mixin.scss" as *;\n' + source } }
```

也就是**每个 SCSS 块编译前自动前置两行 `@use`**。所以 `_var.scss` 里的 `$red: var(--brand)`、`$gray` 等都能直接用。注意 `as *` 表示**不设命名空间、全局扁平** —— 本文件定义的 `$agent-color` 若不重名就安全。

## 3.1 L375-410：悬浮球三块样式

```scss
.agent-fab {
  position: fixed; right: 14px; bottom: 70px; z-index: 2100;
  width: 52px; height: 52px; border-radius: 50%;
  background: $agent-color; box-shadow: 0 6px 16px rgba(217, 58, 58, 0.35);
  display: flex; flex-direction: column; align-items: center; justify-content: center;
  color: #fff; cursor: pointer; user-select: none;
  -webkit-tap-highlight-color: transparent;
  &:active { transform: scale(0.94); }
}
```

| 属性 | 作用 |
|---|---|
| `position: fixed` | 相对**视口**定位，滚动页面不移动。 |
| `right: 14px; bottom: 70px` | 右下角内缩。`bottom: 70px` 是为了避开底部 Tabbar（Tabbar 高度约 50-56px + 余量）。 |
| `z-index: 2100` | 全组件最低层 —— 任何浮层都能盖住它。 |
| `width/height: 52px` + `border-radius: 50%` | 正圆。**50% 而不是 26px**：随尺寸缩放仍然正圆。 |
| `background: $agent-color` | 品牌色底。 |
| `box-shadow: 0 6px 16px rgba(217,58,58,.35)` | `x偏移 y偏移 模糊 颜色`。阴影色**取品牌红**（半透明），而不是黑色 —— 这样阴影"属于这个元素"，不会显脏。 |
| `display: flex` + `column` + `center/center` | 图标在上、文字在下，整体居中。**52px 小圆里用 flex 居中最稳**，不用 line-height 硬算。 |
| `color: #fff` | 供 L429 的 SVG `currentColor` 继承（不过那边显式写了 `#ffffff`）。 |
| `cursor: pointer` | 桌面端手型。 |
| `user-select: none` | 禁止长按选中文字（移动端长按会弹出选择菜单）。 |
| `-webkit-tap-highlight-color: transparent` | 去掉 iOS/Android WebView 点击时的灰色高亮块。 |
| `&:active { transform: scale(0.94) }` | `&` 是 **SCSS 父选择器引用**，展开为 `.agent-fab:active`。按下缩小 6%，给触觉反馈。**注意 `transform` 不会触发重排**（只走合成层），比改 `width` 便宜。 |

```scss
.agent-fab-icon {
  width: 22px; height: 22px;
  circle { fill: var(--brand); }
}
```

| 行 | 说明 |
|---|---|
| L398-399 | 图标显示区 22×22，配合 `viewBox="0 0 24 24"` 等比缩放。 |
| L400-402 | **后代选择器嵌套**：编译成 `.agent-fab-icon circle`，只给三个圆点上色。因为 `path` 有自己的 `fill="#ffffff"`（内联属性），CSS 必须**不匹配 path** 才不会误伤 —— 用 `circle` 标签选择器是最省事的区分方式。 |

```scss
.agent-fab-text {
  font-size: 11px; font-weight: 700; line-height: 1;
  margin-top: 1px; letter-spacing: 0.5px;
}
```

- `line-height: 1` 让 11px 文字的行高恰好等于字号，避免 flex 居中时文字下方多出半行空白；
- `margin-top: 1px` 微调视觉重心（图形与文字的视觉中心不一致）；
- `letter-spacing: .5px` 让 "AI" 两个字母不挤。

## 3.2 L412-425：遮罩 + 淡入淡出

```scss
.agent-mask {
  position: fixed; inset: 0; z-index: 2190; background: rgba(0, 0, 0, 0.38);
}
.agent-fade-enter-active, .agent-fade-leave-active { transition: opacity 0.22s ease-out; }
.agent-fade-enter-from,  .agent-fade-leave-to     { opacity: 0; }
```

| 行 | 说明 |
|---|---|
| L412-417 | `inset: 0` 是 `top/right/bottom/left: 0` 的简写（CSS Logical 规范，现代浏览器支持）。`rgba(0,0,0,.38)` 是 38% 黑 —— 移动端常用区间 0.3~0.5，太浅显不出层次，太深像"页面坏了"。 |
| L418-419 | `-enter-active` / `-leave-active` 定义**过渡过程**（时长、缓动）。同一元素在进入与离开时都要这一段，所以两个选择器用逗号合并。 |
| L422-423 | `-enter-from`（起点）与 `-leave-to`（终点）都是 `opacity: 0` —— 因为过渡的是"透明度从 0 到 1，再从 1 到 0"，两端都是 0，中段由浏览器在 `active` 期间插值。 |

**语法点：Vue 3 的过渡类名（与 Vue 2 的分界线）**

| | 进入起点 | 进入过程 | 进入终点 | 离开起点 | 离开过程 | 离开终点 |
|---|---|---|---|---|---|---|
| Vue 3 | `-enter-from` | `-enter-active` | `-enter-to` | `-leave-from` | `-leave-active` | `-leave-to` |
| Vue 2 | `-enter` | `-enter-active` | `-enter-to` | `-leave` | `-leave-active` | `-leave-to` |

本项目 `vue ^3.5.13`，所以 `-enter-from` 正确。类名写错不会报错，只会"动画不生效"（类加上了但样式里没有对应规则）。

## 3.3 L427-443：面板 + 上滑

```scss
.agent-panel {
  position: fixed; inset: 0; z-index: 2200;
  display: flex; flex-direction: column;
  background: var(--bg); overflow: hidden;
}
.agent-up-enter-active, .agent-up-leave-active { transition: transform 0.24s cubic-bezier(0.22, 0.61, 0.36, 1); }
.agent-up-enter-from,  .agent-up-leave-to     { transform: translateY(100%); }
```

| 行 | 说明 |
|---|---|
| L427-435 | 全屏层（`inset: 0`）+ `z-index: 2200`；`flex column` 是三段式的容器；`overflow: hidden` 保证子元素（尤其滚动区）不会溢出到外部；`background: var(--bg)` 是**不透明**的页面底色 —— 这也是它完全盖住遮罩的原因。 |
| L438 | `cubic-bezier(.22,.61,.36,1)` 是常见的 easeOutCubic 近似：起手快、收尾缓，比 `ease-out` 更有"物理感"。 |
| L442 | `translateY(100%)` —— **百分比相对元素自身高度**。面板高度 = 视口高，所以 100% 恰好是"完全移出屏幕下方"，进入时从下方升起。 |

## 3.4 L445-487：头部

```scss
.agent-header {
  flex: 0 0 auto; height: 50px;
  display: flex; align-items: center; justify-content: space-between;
  padding: 0 12px 0 16px;
  background: linear-gradient(135deg, $agent-color-light 0%, $agent-color-deep 100%);
  color: #fff; box-shadow: 0 1px 6px rgba(0, 0, 0, 0.08);
  box-sizing: border-box;
}
```

| 行 | 说明 |
|---|---|
| L446 | `flex: 0 0 auto` = `flex-grow:0; flex-shrink:0; flex-basis:auto`。**不伸不缩** → 头尾固定高。 |
| L447 | `height: 50px`。**必须配 `box-sizing: border-box`**（L455），否则 `padding` 会把总高撑成 50+左右内边距的上下（这里上下 padding 为 0，其实只影响水平方向，但统一加 border-box 是习惯）。 |
| L448-450 | 经典两端对齐：`space-between` + `align-items: center`。 |
| L451 | `padding: 0 12px 0 16px` 四值顺序：上 右 下 左。右边小 4px 是因为关闭按钮自身有 4px 内边距（L481），视觉上看起来才等距。 |
| L452 | `linear-gradient(135deg, ...)`：135deg 表示"从左上到右下"方向，浅色在前、深色在后。 |
| L453 | 白字 + 极淡阴影（`0 1px 6px rgba(0,0,0,.08)`）给头部一点分离感。 |

```scss
.agent-title { font-size: 17px; font-weight: 600; }
.agent-header-actions { display: flex; align-items: center; }
```

- 标题 17px/600：比正文（14px）大、比常规标题（20px）小 —— 移动端顶部标题的合适量级。
- 右侧按钮组 `flex`，让「历史 / 新会话 / 关闭」横向排布并垂直居中。

```scss
.agent-btn {
  border: 1px solid rgba(255, 255, 255, 0.75); background: transparent; color: #fff;
  font-size: 13px; padding: 4px 10px;
  border-radius: var(--radius-pill); margin-right: 8px; line-height: 1.2;
}
```

| 属性 | 说明 |
|---|---|
| `border: 1px solid rgba(255,255,255,.75)` | **半透明白描边**：在渐变背景上"描边随底色透出"，比纯白 1px 更柔和；也不会因为背景变深而显生硬。 |
| `background: transparent` | 幽灵按钮（ghost button）。**必须显式写**：`<button>` 有浏览器默认背景。 |
| `border-radius: var(--radius-pill)` | 胶囊圆角（通常是 999px）。 |
| `line-height: 1.2` | 按钮内文字行高压缩，配合小 padding 让高度约 26px。 |

```scss
.agent-close {
  border: none; background: transparent; color: #fff;
  width: 28px; height: 28px; padding: 4px;
  svg { width: 100%; height: 100%; display: block; }
}
```

- `width/height: 28px` + `padding: 4px` → 图标实际绘制区 20×20，但**可点击区是 28×28** —— 移动端最小可点尺寸的下限附近（推荐 44×44，这里受头部高度限制）。
- `svg { width: 100%; height: 100% }`：让 SVG 填满内容盒；`display: block` 去掉 inline 元素底部的基线空隙（inline SVG 会按文字基线排版，下方留 2-4px 空白）。

## 3.5 L489-511：消息区与三种行布局

```scss
.agent-messages {
  flex: 1 1 auto; overflow-y: auto;
  -webkit-overflow-scrolling: touch;
  padding: 14px 12px 18px;
  box-sizing: border-box;
}
```

| 行 | 说明 |
|---|---|
| L490 | `flex: 1 1 auto` = 可伸可缩、基准 auto → **占据头部与输入栏之间的所有剩余空间**。这是三段式的中间段。 |
| L491 | `overflow-y: auto` → 只在需要时出纵向滚动条。 |
| L492 | `-webkit-overflow-scrolling: touch`：老 iOS 的惯性滚动（现代浏览器已默认，属兼容残留）。 |
| L493 | `padding: 14px 12px 18px`：上 14、左右 12、下 18（底部多留 4px，让最后一条不贴边）。 |

```scss
.agent-msg-row { margin-bottom: 16px; }
.agent-msg-row.is-user { display: flex; justify-content: flex-end; }
.agent-msg-row.is-assistant { display: flex; flex-direction: column; align-items: flex-start; }
.agent-msg-row.is-system { display: flex; justify-content: center; }
```

| 行 | 说明 |
|---|---|
| L496-498 | 行间距。用 `margin-bottom` 而不是 `gap`：这些行不是同一个 flex 容器的兄弟（`.agent-messages` 没有 `display: flex`），所以 `gap` 不生效。 |
| L499-502 | **用户行右对齐**：flex + `justify-content: flex-end`。 |
| L503-507 | **AI 行左对齐且纵向堆叠**：`flex-direction: column` + `align-items: flex-start`。为什么 AI 行要 column：因为 AI 消息可能有「气泡 + 推荐卡」两块，纵向排列；用户行只有气泡，横向 flex 足够。 |
| L508-511 | **系统行居中**：`justify-content: center`。 |

**这三个类名从哪来**：模板 L38 的 `'is-' + msg.role`。**布局由数据（role）驱动，样式只负责"三种角色长什么样"**，模板里不需要三段 `v-if`。

## 3.6 L513-522：系统消息胶囊

```scss
.agent-system {
  font-size: 12px; color: var(--text-3);
  background: rgba(31, 35, 41, 0.04);
  padding: 5px 12px; border-radius: var(--radius-pill);
  max-width: 80%; text-align: center; line-height: 1.5;
}
```

| 属性 | 说明 |
|---|---|
| `font-size: 12px` | 比正文（14px）小一号 —— 视觉上"次要信息"。 |
| `color: var(--text-3)` | 三级文字色（灰）。 |
| `background: rgba(31,35,41,.04)` | **4% 黑**，几乎不可见但能托出边界；比灰色实底更轻。 |
| `border-radius: var(--radius-pill)` | 胶囊。 |
| `max-width: 80%` | 防止长提示铺满整行，保持"居中胶囊"的形态。 |
| `text-align: center` | 胶囊内部也要居中（块级元素继承的 text-align 是 left）。 |

## 3.7 L524-552：气泡与"思考中"

```scss
.agent-bubble {
  max-width: 78%; font-size: 14px; line-height: 1.6;
  padding: 9px 13px; border-radius: 14px;
  word-break: break-word; white-space: pre-wrap;
  box-sizing: border-box;
}
```

| 属性 | 说明 |
|---|---|
| `max-width: 78%` | 相对**行容器**宽度。留 22% 空白是为了"对齐方向一眼可辨"。 |
| `line-height: 1.6` | 中文正文的舒适行高（1.5~1.7）。 |
| `padding: 9px 13px` | 上下略小于左右，视觉上更紧凑。 |
| `border-radius: 14px` | 大圆角，配合下面的"尖角"做气泡指向感。 |
| `word-break: break-word` | 长英文/URL 强制断行，避免撑破气泡。 |
| `white-space: pre-wrap` | **保留换行与连续空格**，让 AI 回复里的 `\n` 真实换行。因为内容是 `{{ }}` 插值（纯文本），所以这条既有排版作用，也不会带来 HTML 注入风险。 |
| `box-sizing: border-box` | `max-width: 78%` 与 `padding` 共存时必须的，否则实际宽度 = 78% + 26px。 |

```scss
.agent-bubble-user {
  background: $agent-color; color: #fff; border-bottom-right-radius: 4px;
}
.agent-bubble-assistant {
  background: var(--card); color: var(--text-1);
  border-bottom-left-radius: 4px; box-shadow: var(--shadow-1);
}
```

| 行 | 说明 |
|---|---|
| L534-538 | 用户气泡：品牌红底白字 + **右下角圆角缩到 4px** → 形成"尖角朝自己"的指向感（因为用户消息右对齐）。 |
| L539-544 | AI 气泡：白卡底 + 主文字色 + **左下角 4px** → 尖角朝左（AI 消息左对齐）。加 `shadow-1` 与页面底色分离。 |

**语法点：只覆盖一个角的圆角**

`border-radius: 14px` 设四角，再用 `border-bottom-right-radius: 4px` **单独覆盖一个角**。CSS 的层叠规则决定"后声明的更具体属性覆盖简写"，所以这行写法是成立且简洁的 —— 不需要写四行 `border-*-radius`。

```scss
.agent-typing { color: var(--text-3); animation: agent-typing-blink 1.2s ease-in-out infinite; }
@keyframes agent-typing-blink {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.35; }
}
```

| 行 | 说明 |
|---|---|
| L546 | `animation: 名字 时长 缓动 次数`，`infinite` 无限循环。 |
| L549-552 | 三段关键帧：两端全不透明、中点 35% —— "呼吸"效果而非硬闪。`0%, 100%` 用逗号合并同一组声明，省两个块。 |

**语法点：scoped 里的 `@keyframes` 会被重命名**

`vite-plugin-vue` 在编译 `scoped` 样式时，会给 `@keyframes` 加**作用域后缀**（如 `agent-typing-blink-data-v-xxxx`），同时把 `animation` 属性里的引用同步改写。目的是避免多组件定义同名 keyframes 时全局冲突。所以这里的 `animation` 名字能"对得上"，是因为编译器成对处理过 —— 手写全局样式时则要自己保证唯一。

## 3.8 L554-562：推荐卡网格

```scss
.agent-recs {
  margin-top: 8px; width: 100%; max-width: 86%;
  display: grid; grid-template-columns: 1fr 1fr; gap: 8px;
}
```

| 属性 | 说明 |
|---|---|
| `margin-top: 8px` | 与上方气泡拉开距离。 |
| `width: 100%; max-width: 86%` | 撑满可用宽度，但不超过 86%（比气泡的 78% 稍宽，让卡片不被压得太窄）。 |
| `display: grid` + `1fr 1fr` | **两列等宽**。`1fr` 表示"剩余空间均分一份"，两列各占一半。 |
| `gap: 8px` | 行列间距统一 8px。 |

**为什么用 grid 而不是 flex**：`flex` 做两列需要 `flex: 0 0 calc(50% - 4px)` 之类的计算；`grid` 一行声明就能"两列等宽 + 间距"，且换行天然对齐（第 3、4 张自动落第二行）。上限 4 条推荐 → 2×2 正好。

## 3.9 L564-605：输入栏

```scss
.agent-input-bar {
  flex: 0 0 auto;
  display: flex; align-items: center;
  padding: 8px 10px;
  padding-bottom: calc(8px + constant(safe-area-inset-bottom));
  padding-bottom: calc(8px + env(safe-area-inset-bottom));
  background: var(--card); border-top: 1px solid var(--line);
  box-sizing: border-box;
}
```

| 行 | 说明 |
|---|---|
| L565 | 三段式的最后一段：不伸不缩，固定高度由内容决定。 |
| L566 | 横排 + 垂直居中。 |
| L567-570 | **安全区处理**：底部内边距 = 8px + 系统手势区高度。iPhone 刘海屏底部有 Home Indicator，不处理就会被遮住。<br>• `constant()` 是 iOS 11.0–11.2 的旧语法，新浏览器不认识 → **整条声明被丢弃**；<br>• `env()` 是新标准，认识它的浏览器用这一条覆盖上一条；<br>• **两条顺序不能反**：旧语法必须在前面，否则新语法先声明后被不认识的旧语法覆盖（其实旧语法不生效所以无碍，但约定是"旧前新后"）。 |
| L571 | `border-top` 与内容区分隔（1px 细线，用 `--line` token）。 |

```scss
.agent-input {
  flex: 1 1 auto; min-width: 0; height: 38px;
  border: 1px solid transparent; border-radius: var(--radius-pill);
  background: var(--bg); padding: 0 14px;
  font-size: 14px; outline: none; box-sizing: border-box;
  &:focus { border-color: $agent-color; background: var(--card); }
}
```

| 属性 | 说明 |
|---|---|
| `flex: 1 1 auto` | 吃掉除按钮外的所有宽度。 |
| **`min-width: 0`** | **关键**：flex item 默认 `min-width: auto`（不小于内容宽度），长 placeholder 或长输入会把容器撑破、导致 `flex:1` 失效。设 0 才允许收缩。这是 flex 布局最常踩的坑。 |
| `height: 38px` + `box-sizing: border-box` | 固定高，内边距不额外撑高。 |
| `border: 1px solid transparent` | **透明边框占位**：focus 时只改颜色，不改边框宽度 → 避免 1px 的布局跳动。 |
| `background: var(--bg)` | 与页面底色一致（"融入"感）。 |
| `outline: none` | 去掉浏览器默认聚焦轮廓（**用 `border-color` 变化替代聚焦反馈**，否则无障碍上会缺提示）。 |
| L586-589 | `&:focus` 展开为 `.agent-input:focus`：边框变品牌色、底色变卡片白 → 聚焦状态更明显。 |

```scss
.agent-send {
  flex: 0 0 auto; margin-left: 8px; height: 38px;
  padding: 0 16px; border: none; border-radius: var(--radius-pill);
  background: $agent-color; color: #fff; font-size: 14px; line-height: 38px;
  &:disabled { opacity: 0.6; }
}
```

| 属性 | 说明 |
|---|---|
| `flex: 0 0 auto` | 不随容器缩放，宽度由 padding + 文字决定。 |
| `height: 38px` + `line-height: 38px` | 文字垂直居中（按钮里最稳的单行居中法）。 |
| `border: none` | 去掉原生按钮边框。 |
| `padding: 0 16px` | 左右 16px，随文案长度自适应宽（"发送" vs "思考中…"宽度不同，但都由 CSS 决定，不会跳位）。 |
| L602-604 | `&:disabled { opacity: .6 }` —— `:disabled` 是**伪类**，由 L74 的 `disabled` 属性触发。视觉变淡 + 浏览器自动禁用指针事件。 |

## 3.10 L607-635：历史拉幕

```scss
.agent-hist-mask {
  position: fixed; inset: 0; z-index: 2290; background: rgba(0, 0, 0, 0.38);
}
.agent-slide-right-enter-active, .agent-slide-right-leave-active { transition: transform 0.24s ease-out; }
.agent-slide-right-enter-from,  .agent-slide-right-leave-to     { transform: translateX(100%); }
```

- 遮罩与主遮罩同色（0.38 黑），保证"两次遮罩"视觉一致；`z-index: 2290` 夹在面板 2200 与侧栏 2300 之间。
- `agent-slide-right` 用 `translateX(100%)`：**横向**从右侧滑入，与面板的纵向升起区分。

```scss
.agent-hist {
  position: fixed; top: 0; right: 0; bottom: 0;
  width: 78%; z-index: 2300;
  display: flex; flex-direction: column;
  background: var(--bg);
  border-radius: 16px 0 0 16px;
  box-shadow: var(--shadow-2); overflow: hidden;
}
```

| 属性 | 说明 |
|---|---|
| `top/right/bottom: 0` + **不设 left** → 靠宽度 `78%` 决定左边界（右对齐的抽屉）。 |
| `width: 78%` | 留 22% 作为"点空白关闭"的可见/可点区域（对应 L83 的遮罩点击）。 |
| `border-radius: 16px 0 0 16px` | 四值顺序：左上、右上、右下、左下 → 只有左侧两角圆，右侧贴边。 |
| `display: flex; column` | 头部固定 + 列表滚动（与主面板同一套三段式思路）。 |
| `overflow: hidden` | 让圆角裁掉子元素的直角背景。 |

## 3.11 L636-698：侧栏内部

```scss
.agent-hist_head {
  flex: 0 0 auto; display: flex; align-items: center; justify-content: space-between;
  padding: 14px 16px; background: var(--card);
  font-size: 16px; font-weight: 600; color: var(--text-1);
}
.agent-hist_close {
  border: none; background: transparent; color: var(--text-3);
  width: 24px; height: 24px; padding: 2px;
  svg { width: 100%; height: 100%; display: block; }
}
```

- 头部白卡底（`--card`）与列表区分层；16px/600 是"页头标题"量级。
- 关闭按钮 `color: var(--text-3)` 灰色，且 SVG 用 `currentColor`（L91）→ 图标自动跟随。
- `padding: 2px` 让 24×24 的可点区里图标绘制 20×20。

```scss
.agent-hist_list { flex: 1 1 auto; overflow-y: auto; padding: 12px; }
.agent-hist_empty {
  padding: 40px 0; text-align: center; font-size: 13px; color: var(--text-3);
}
```

- `flex: 1 1 auto` + `overflow-y: auto`：列表撑满剩余高度并独立滚动 —— **头部不随列表滚**。
- 空态 `padding: 40px 0`：上下大留白，让"暂无历史会话"落在视觉中部。

```scss
.agent-hist_item {
  background: var(--card); border-radius: var(--radius-card); box-shadow: var(--shadow-1);
  padding: 12px; margin-bottom: 8px; cursor: pointer;
  &:active { opacity: 0.85; }
  &.is-active { background: var(--brand-soft); }
}
```

| 行 | 说明 |
|---|---|
| L672-675 | 卡片化：白底 + 圆角 + 极轻阴影 + 12px 内边距 + 8px 间距。 |
| L678-680 | `&:active` 按下时 85% 不透明 —— 移动端没有 hover，`active` 是唯一的按压反馈。 |
| L681-683 | **`&.is-active`** 是"同元素同时满足 `.agent-hist_item` 与 `.is-active`"（编译成 `.agent-hist_item.is-active`）。`is-active` 由模板 L101 的对象语法条件添加。品牌浅底标示"当前会话"。 |

```scss
.agent-hist_title {
  font-size: 14px; font-weight: 600; color: var(--text-1);
  overflow: hidden; white-space: nowrap; text-overflow: ellipsis;
}
.agent-hist_meta {
  margin-top: 4px; font-size: 12px; color: var(--text-3); font-variant-numeric: tabular-nums;
}
```

- **单行省略三件套**：`overflow: hidden` + `white-space: nowrap` + `text-overflow: ellipsis`。缺任何一个都不出省略号（这是最标准的"三缺一不行"组合）。
- `font-variant-numeric: tabular-nums`：等宽数字，让"3 轮""12 轮""100 轮"的数字纵向对齐，不跳。

---

# 附录：`src/api/agent.js` 的 `agentChatStream`（L22-75）逐行

`send()` 的流式分支完全依赖它，所以把它的语法也过一遍。

```js
export async function agentChatStream(data, onDelta) {
  const base = import.meta.env.VITE_BASE_API || '/leomall/wx'
  const res = await fetch(base + '/agent/chat/stream', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json',
               'X-Leomall-Token': window.localStorage.getItem('Authorization') || '' },
    body: JSON.stringify(data)
  })
```

| 行 | 说明 |
|---|---|
| L22 | `export async function` —— 命名导出 + 异步函数。第二个参数 `onDelta` 是**回调注入**（依赖倒置：网络层不知道 UI 想怎么处理 token，只负责"有了就通知你"）。 |
| L23 | `import.meta.env.VITE_BASE_API` 是 **Vite 的环境变量注入**（`import.meta` 是 ESM 内置对象，Vite 在编译期把它替换成具体值）；`\|\| '/leomall/wx'` 兜底，保证 `.env` 缺失时也能跑。 |
| L24 | 用 **`fetch` 而非 axios**：axios（XHR）拿不到 `response.body` 的 `ReadableStream`，无法逐块读；fetch 才行。 |
| L27 | `'X-Leomall-Token'` 与 `request.js` 拦截器注入的是**同一个头、同一个 key**，保证两套通道鉴权一致。 |
| L28 | `JSON.stringify(data)`：fetch 的 body 必须是字符串/Blob 等，不能直接传对象。 |

```js
  if (!res.ok || !res.body) {
    const err = new Error('stream unavailable')
    err.httpStatus = res.status
    throw err
  }
```

- `res.ok` = `status ∈ [200,300)`；`res.body` 是流对象，某些环境（老浏览器/中间层）可能为 null。
- **给 Error 挂自定义字段**（`err.httpStatus`）是 JS 的常见扩展手法：`Error` 是普通对象，可随意加属性，下游 `errorMessage` 就能读到更多上下文。

```js
  const reader = res.body.getReader()
  const decoder = new TextDecoder('utf-8')
  let buf = ''
  let final = null
```

| 行 | 说明 |
|---|---|
| L37 | `getReader()` 拿到 **ReadableStreamDefaultReader**，之后只能 `read()` 逐块消费。 |
| L38 | `TextDecoder('utf-8')` 把二进制块解码成文本。 |
| L39 | `buf` 是**帧缓冲**：网络 chunk 边界与 SSE 帧边界无关，必须自己攒。 |
| L40 | `final` 存 `done` 帧的 payload，循环结束后统一校验。 |

```js
  for (;;) {
    const { done, value } = await reader.read()
    if (done) break
    buf += decoder.decode(value, { stream: true })
    let sep
    while ((sep = buf.indexOf('\n\n')) >= 0) {
      const block = buf.slice(0, sep)
      buf = buf.slice(sep + 2)
      let event = 'message'
      let dataStr = ''
      for (const line of block.split('\n')) {
        if (line.startsWith('event:')) event = line.slice(6).trim()
        else if (line.startsWith('data:')) dataStr += line.slice(5).trim()
      }
      if (!dataStr) continue
      const payload = JSON.parse(dataStr)
```

| 行 | 说明 |
|---|---|
| L41 | `for(;;)` 无限循环 + 内部 `break`：Web Streams 的标准消费方式（`for...of` 需要 `Symbol.asyncIterator`，浏览器支持不一）。 |
| L42 | `read()` resolve 出 `{done, value}`，`value` 是 `Uint8Array`。 |
| L44 | **`{ stream: true }` 不能省**：它告诉解码器"这不是最后一块"，于是把**块边界处的半个多字节字符**留在内部缓冲。中文是 3 字节 UTF-8，跨块时去掉这个参数必然出现 `�`。 |
| L46 | `while ((sep = buf.indexOf('\n\n')) >= 0)` —— **赋值+比较合写**：找到分隔位置就进循环，`-1` 时退出。 |
| L47-48 | `block` 取当前帧，`buf` 保留剩余。**切完必须把余量写回**，否则下一块到来时会重复解析。 |
| L49-53 | 逐行解析：SSE 的字段是 `event:` / `data:` 前缀。`slice(6)` 跳过 `"event:"`（6 个字符），`slice(5)` 跳过 `"data:"`（5 个字符）。**`data:` 用 `+=` 而不是 `=`**：SSE 允许一帧有多行 `data:`，规范要求拼接。 |
| L55 | 空 `data` 帧（如心跳注释 `: ping`）直接跳过。 |
| L56 | `JSON.parse` 把字符串还原成对象。**包在 try 外**：解析失败会抛出，由调用方 catch 成"流异常"。 |

```js
      if (event === 'delta') { if (payload.token) onDelta(payload.token) }
      else if (event === 'done') { final = payload }
      else if (event === 'error') {
        const err = new Error(payload.errmsg || '智能助手暂时不可用')
        err.errno = payload.errno
        throw err
      }
```

| 行 | 说明 |
|---|---|
| L57-58 | `delta`：只取 `token` 并回调。**先判 `payload.token` 真值**，防"空 token 帧"把空串追加进 UI。 |
| L59-60 | `done`：**只记录不 resolve**。这是关键设计：`done` 之后流可能还有残留帧，继续读到 EOF 才安全。 |
| L61-65 | `error`：把 errno/errmsg 挂到 Error 上再 `throw` —— 这个 `throw` 会**穿透 `for` 循环和 `read`**，直接让 `agentChatStream` 的 Promise reject，从而被组件 L285 的 catch 接住。**「回调式流 + 异常式错误」混合使用**，是这套实现的核心技巧。 |

```js
  if (!final) throw new Error('stream ended without result')
  if (final.errno !== 0) {
    const err = new Error(final.errmsg || '智能助手暂时不可用')
    err.errno = final.errno
    throw err
  }
  return final
}
```

| 行 | 说明 |
|---|---|
| L68 | 流结束但没收到 `done` 帧 → 视为失败（网络中断/服务端未按协议发送）。 |
| L69-73 | `done` 帧里 `errno !== 0` → 同样抛异常。**注意这里用 `!==` 而不是真值判断**：`errno` 是枚举，`0` 是成功值。 |
| L74 | 成功 → 返回 `final`（即 `{errno, data}`）。这就是组件 L277 里 `res.data` 的来源。 |

---

# 语法速查（本篇出现的知识点 → 一句话定义）

## Vue 模板

| 语法 | 定义 | 出现行 |
|---|---|---|
| `v-if` / `v-else` | 条件渲染，false 时不生成 VNode；`v-else` 必须紧邻 | L42-43, L96 |
| `v-show` | 条件显示，元素始终存在，只切 `display` | L4 |
| `v-for="(v, i) in arr"` | 列表渲染，第一参数是值、第二是索引 | L39, L56, L98 |
| `:key` | diff 身份标识，必须放在 `v-for` 元素上 | L40, L57, L99 |
| `:class` 字符串/三元/对象 | 动态类名，可与静态 `class` 共存并合并 | L38, L46, L101 |
| `{{ }}` | 文本插值，转义、不解析 HTML | L42, L47, L104 |
| `@event` / `.enter` | 事件绑定 / 按键修饰符 | L4, L71, L102 |
| `v-model` | 原生元素上编译为 `value` + `input` | L68 |
| `ref="x"` | 字符串 ref，普通元素 → DOM 节点 | L35 |
| `<transition name>` | 内置过渡组件，靠 `v-if` 触发，类名前缀由 `name` 决定 | L15, L20, L82, L85 |
| `<template>`（模板内） | 不产生 DOM 的片段包裹，常用于多根 `v-else` | L43 |
| 组件 kebab ↔ Pascal | 注册 PascalCase，模板可用 kebab-case | L55, L364 |

## Vue 实例与 API

| 语法 | 定义 | 出现行 |
|---|---|---|
| `data()` 函数 | 必须返回新对象，被 `reactive()` 代理 | L125 |
| `created` | 实例就绪、未挂载，不能用 `$refs` | L138 |
| `mounted` | DOM 已挂载，`$refs` 可用 | L146 |
| `beforeUnmount` | Vue 3 卸载前钩子（Vue 2 是 `beforeDestroy`） | L150 |
| `methods` this 绑定 | Vue 自动 `bind(instance)` 一次，引用稳定 | L148/151 |
| `$nextTick` | 等本次 DOM patch 完成后再执行 | L172 |
| `$refs.x` | 访问 ref 对应的 DOM/组件实例 | L173 |
| `$router.push({name, params})` | 命名路由跳转，params 填路径参数 | L360 |

## JavaScript

| 语法 | 定义 | 出现行 |
|---|---|---|
| `++x` vs `x++` | 前置返回新值，后置返回旧值 | L264 vs L199/L331 |
| `a \|\| b \|\| c` | 短路取第一个真值 | L192, L233, L283 |
| `a && b` | 短路求值，左边假则右边不执行 | L141 |
| `!== undefined && !== null` | 显式空值判断，避免把 `0` 当真值丢失 | L349 |
| `===` | 严格相等，不做类型转换 | L42, L208 |
| `.trim()` | 去首尾空白 | L249 |
| `.map()` | 逐项转换并返回新数组 | L210 |
| `.slice(0, n)` | 截取前 n 项 | L214, L284, L316 |
| `.pop()` | 移除并返回末尾元素 | L292 |
| `Promise.then/.catch` | 异步链式处理 | L191-196 |
| `async/await` | 以同步写法等待 Promise | L248, L270, L307 |
| `try/catch/finally` | 捕获 + 无论成败都执行的收尾 | L268/285/296 |
| `for` + `break`/`continue` | 有界重试的标准写法 | L306, L318, L323 |
| 闭包 | 函数捕获外部变量（`turn`/`streamed`/`live`） | L270-295 |
| `String(x)` | 显式类型转换 | L360 |
| `new CustomEvent` + `dispatchEvent` | 原生事件广播，跨组件树通信 | 用户页 L57 |
| `addEventListener/removeEventListener` | 同一函数引用才能解绑 | L148, L151 |
| `localStorage.getItem/setItem/removeItem` | 同步本地持久化 | L140, L201, L222 |
| `new TextDecoder('utf-8')` + `{stream:true}` | 流式解码，块边界安全 | agent.js L38, L44 |
| `ReadableStream.getReader()` | 逐块消费响应体 | agent.js L37 |

## SCSS / CSS

| 语法 | 定义 | 出现行 |
|---|---|---|
| `$var: value` | SCSS 编译期变量，替换成字面量 | L371-373 |
| `&:active` / `&.is-active` | `&` 引用父选择器 | L393, L678, L681 |
| `circle { }` / `svg { }` | 嵌套后代选择器 | L400, L482 |
| `@keyframes`（scoped 内） | 编译期重命名，避免全局冲突 | L549 |
| `position: fixed` + `inset: 0` | 全屏固定层 | L413, L429 |
| `flex: 0 0 auto` / `1 1 auto` | 不伸缩 / 可伸缩的三段式布局 | L446, L490 |
| `min-width: 0` | 允许 flex item 收缩，防撑破 | L577 |
| `box-sizing: border-box` | 高宽含 padding/border | L455, L494 |
| `grid-template-columns: 1fr 1fr` | 两列等宽网格 | L560 |
| `white-space: pre-wrap` | 保留换行/连续空格 | L531 |
| 单行省略三件套 | `overflow:hidden` + `nowrap` + `ellipsis` | L689-691 |
| `linear-gradient(135deg, ...)` | 线性渐变，135° 左上→右下 | L452 |
| `rgba(r,g,b,a)` | 带透明度的颜色 | L384, L416 |
| `border-bottom-right-radius` | 单角圆角，覆盖简写 | L537, L542 |
| `calc(8px + env(...))` | 计算表达式 + 安全区变量 | L569-570 |
| `constant()` / `env()` | iOS 旧/新安全区语法，旧前新后 | L569-570 |
| `font-variant-numeric: tabular-nums` | 等宽数字，纵向对齐 | L697 |
| `-webkit-tap-highlight-color` | 去掉点击高亮块 | L392 |
| `-webkit-overflow-scrolling: touch` | 老 iOS 惯性滚动 | L492 |
| `cursor: pointer` / `user-select: none` | 桌面手型 / 禁止选中 | L390-391 |

## 工程层

| 概念 | 说明 | 出处 |
|---|---|---|
| SFC 三段编译 | template→render，script→options，style→sass+scoped | index.vue 整体 |
| `scoped` | 编译期加 `[data-v-x]` 属性选择器 | L369 |
| `additionalData` | 每个 SCSS 块自动前置 `@use _var.scss` | `vite.config.mjs` L52-56 |
| `@` alias | `@ → h5/src` | `vite.config.mjs` L30-31 |
| `resolve.extensions` | 允许无扩展名 import | `vite.config.mjs` L29 |
| `silentError` | 让全局拦截器不弹提示、原样 reject | `api/agent.js` L5 + `request.js` L53/L80 |
| `X-Leomall-Token` | 自定义认证头，两条通道共用 | `request.js` L14 + `agent.js` L27 |
| `import.meta.env` | Vite 环境变量注入 | `agent.js` L23 |
| 命名路由 + `props: true` | 路径参数自动作为 props 传给组件 | `router/items.js` L27-29 |
