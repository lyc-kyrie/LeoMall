# 逐行作用表 — `h5/src/components/AgentChat/index.vue`

> 一行为一条记录。空行、纯闭合括号不单列（作用即为「关闭上一结构」）。
> 表格三列：**行** / **代码(节选)** / **作用**。

---

## 一、`<template>` L1-111

| 行 | 代码 | 作用 |
|---|---|---|
| 1 | `<template>` | 声明 SFC 模板块 |
| 2 | `<div class="agent-chat">` | 组件根容器，无样式，只为给整个组件一个唯一根节点 |
| 3 | `<!-- 悬浮球… -->` | 说明悬浮球定位意图，编译期丢弃 |
| 4 | `<div class="agent-fab" v-show="!visible" @click="openPanel">` | 悬浮球：面板关着才显示；点击打开面板；用 v-show 保证 SVG 不被销毁重建 |
| 5 | `<svg class="agent-fab-icon" viewBox="0 0 24 24">` | 图标画布，24×24 坐标系缩放到 22px；class 提供尺寸 |
| 6 | `<path d="M12 3C…z" fill="#ffffff"/>` | 用贝塞尔轮廓画白色气泡外形 |
| 7 | `<circle cx="7.8" … r="1.25"/>` | 气泡内第 1 个点（左侧） |
| 8 | `<circle cx="12" … r="1.25"/>` | 第 2 个点（中间） |
| 9 | `<circle cx="16.2" … r="1.25"/>` | 第 3 个点（右侧） |
| 10 | `</svg>` | 结束图标 |
| 11 | `<span class="agent-fab-text">AI</span>` | 图标下方文字标识 |
| 12 | `</div>` | 结束悬浮球 |
| 14 | `<!-- 遮罩 -->` | 标注遮罩用途 |
| 15 | `<transition name="agent-fade">` | 给遮罩挂透明度过渡，类名前缀 agent-fade |
| 16 | `<div class="agent-mask" v-if="visible" @click="closePanel">` | 压暗层：面板打开时才存在；点它关闭面板 |
| 17 | `</transition>` | 结束过渡包裹 |
| 19 | `<!-- 抽屉式聊天面板 -->` | 标注面板形态 |
| 20 | `<transition name="agent-up">` | 给面板挂上滑过渡 |
| 21 | `<div class="agent-panel" v-if="visible">` | 全屏抽屉层：打开时才插入 DOM（过渡需要插入时机） |
| 22 | `<div class="agent-header">` | 头部容器，三段式第一段（固定高） |
| 23 | `<span class="agent-title">智能导购</span>` | 面板标题 |
| 24 | `<div class="agent-header-actions">` | 右侧按钮组容器 |
| 25 | `<button … @click="openHist">历史</button>` | 打开历史侧栏 |
| 26 | `<button … @click="newSession">新会话</button>` | 清空当前会话并开新的 |
| 27 | `<button class="agent-close" … @click="closePanel">` | 收起整个面板 |
| 28 | `<svg …>` | 关闭图标画布 |
| 29 | `<path d="M6 6l12 12M18 6L6 18" stroke="currentColor" …/>` | 两条对角线组成 ✕；颜色随文字色 |
| 30 | `</svg>` | 结束图标 |
| 31 | `</button>` | 结束关闭按钮 |
| 32 | `</div>` | 结束按钮组 |
| 33 | `</div>` | 结束头部 |
| 35 | `<div class="agent-messages" ref="msgList">` | 消息滚动容器；ref 供滚底时读尺寸 |
| 36 | `<div`（行容器开标签） | 每条消息的外层行 |
| 37 | `class="agent-msg-row"` | 行基础样式（下间距 16px） |
| 38 | `:class="'is-' + msg.role"` | 按角色生成 is-user/is-assistant/is-system，决定对齐方式 |
| 39 | `v-for="(msg, index) in messages"` | 遍历消息数组，逐条渲染 |
| 40 | `:key="index"` | 行的 diff 身份标识 |
| 41 | `>` | 开标签收尾 |
| 42 | `<div v-if="msg.role === 'system'">…</div>` | 系统提示：居中灰胶囊（未登录/会话失效/服务异常） |
| 43 | `<template v-else>` | 非 system 的多根分支包裹，本身不产生 DOM |
| 44 | `<div`（气泡开标签） | 消息气泡 |
| 45 | `class="agent-bubble"` | 气泡通用样式（78% 宽度上限、内边距、圆角、保留换行） |
| 46 | `:class="user ? 'agent-bubble-user' : 'agent-bubble-assistant'"` | 用户红底白字 / AI 白卡，二选一 |
| 47 | `>{{ msg.content }}<span` | 输出消息正文（纯文本转义）；紧贴 span 不留空白节点 |
| 48 | `v-if="role==='assistant' && sending && !msg.content"` | 仅「AI 占位气泡 + 请求进行中 + 还没有字」时显示 |
| 49 | `class="agent-typing"` | 闪烁样式供 loading 文案使用 |
| 50 | `>思考中…</span></div>` | 输出 loading 文案并闭合气泡 |
| 51 | `<div`（推荐区开标签） | 推荐卡容器 |
| 52 | `class="agent-recs"` | 两列网格布局样式 |
| 53 | `v-if="assistant && recommendations && recommendations.length"` | 仅 AI 消息且有非空推荐时才渲染（空数组不占位） |
| 54 | `>` | 开标签收尾 |
| 55 | `<goods-card` | 复用共用商品卡组件 |
| 56 | `v-for="(goods, gi) in msg.recommendations"` | 遍历该条消息携带的推荐 |
| 57 | `:key="gi"` | 卡片身份标识 |
| 58 | `:goods="recItem(goods)"` | 传适配后的 5 字段对象给卡片 |
| 59 | `@click="goDetail(goods)"` | 点击上报埋点并跳详情（传原始对象以保住 recommendationId） |
| 60 | `/>` | 自闭合 |
| 61 | `</div>` | 结束推荐区 |
| 62 | `</template>` | 结束非 system 分支 |
| 63 | `</div>` | 结束行 |
| 64 | `</div>` | 结束消息区 |
| 66 | `<div class="agent-input-bar">` | 底部输入栏，三段式第三段 |
| 67 | `<input` | 输入框开标签 |
| 68 | `class="agent-input"` | 输入框样式（胶囊、透明描边占位） |
| 69 | `v-model="inputText"` | 输入内容双向绑定 |
| 70 | `type="text"` | 指定文本输入 |
| 71 | `placeholder="说说你想买点什么…"` | 空态提示语 |
| 72 | `@keyup.enter="send"` | 回车触发发送（keyup 一次按键只触发一次） |
| 73 | `/>` | 自闭合 |
| 74 | `<button class="agent-send" :disabled="sending" @click="send">` | 发送按钮；进行中禁用；点击发送 |
| 75 | `{{ sending ? '思考中…' : '发送' }}` | 按钮文案随状态切换，解释"为什么点不动" |
| 76 | `</button>` | 结束按钮 |
| 77 | `</div>` | 结束输入栏 |
| 78 | `</div>` | 结束面板 |
| 79 | `</transition>` | 结束面板过渡 |
| 81 | `<!-- 历史会话侧栏… -->` | 标注侧栏层级（高于面板 2200） |
| 82 | `<transition name="agent-fade">` | 侧栏遮罩复用淡入过渡 |
| 83 | `<div class="agent-hist-mask" v-if="showHist" @click="showHist = false">` | 侧栏开启时压暗；点空白区关侧栏 |
| 84 | `</transition>` | 结束过渡 |
| 85 | `<transition name="agent-slide-right">` | 侧栏横向滑入过渡 |
| 86 | `<div class="agent-hist" v-if="showHist">` | 右侧 78% 宽抽屉 |
| 87 | `<div class="agent-hist_head">` | 侧栏头部 |
| 88 | `<span>历史会话</span>` | 头部标题文字 |
| 89 | `<button class="agent-hist_close" @click="showHist = false">` | 关闭侧栏 |
| 90 | `<svg>` | 图标画布 |
| 91 | `<path d="M6 6l12 12M18 6L6 18" …/>` | ✕ 图标 |
| 92 | `</svg>` | 结束图标 |
| 93 | `</button>` | 结束按钮 |
| 94 | `</div>` | 结束头部 |
| 95 | `<div class="agent-hist_list">` | 会话列表滚动区 |
| 96 | `<div v-if="!sessions.length">暂无历史会话</div>` | 空态提示 |
| 97 | `<div`（会话项开标签） | 单个会话卡片 |
| 98 | `v-for="s in sessions"` | 遍历会话列表 |
| 99 | `:key="s.sessionId"` | 用业务 id 做身份，重排时不串位 |
| 100 | `class="agent-hist_item"` | 卡片样式（白底/圆角/阴影/按压反馈） |
| 101 | `:class="{ 'is-active': s.sessionId === sessionId }"` | 当前会话高亮 |
| 102 | `@click="switchSession(s)"` | 点选后切换会话 |
| 103 | `>` | 开标签收尾 |
| 104 | `{{ s.title \|\| s.lastQuery \|\| '未命名会话' }}` | 三级兜底取标题 |
| 105 | `{{ s.addTime }} · {{ s.turnCount \|\| 0 }} 轮` | 显示创建时间与轮次数 |
| 106 | `</div>` | 结束会话项 |
| 107 | `</div>` | 结束列表 |
| 108 | `</div>` | 结束侧栏 |
| 109 | `</transition>` | 结束侧栏过渡 |
| 110 | `</div>` | 结束根容器 |
| 111 | `</template>` | 结束模板块 |

---

## 二、`<script>` L113-367

| 行 | 代码 | 作用 |
|---|---|---|
| 113 | `<script>` | 开始脚本块 |
| 114 | 注释：阶段2D-3 | 记录本次视觉规范变更（气泡/推荐卡/胶囊输入/侧栏） |
| 115 | 注释：2026-11-25 | 记录流式输出、上限 4、点商品收面板 |
| 116 | `import { agentChat, … } from '@/api/agent'` | 引入 6 个接口方法，供会话/消息/埋点使用 |
| 117 | `import GoodsCard from '@/components/goods-card'` | 引入共用商品卡组件 |
| 119 | `const STORAGE_KEY = 'agentSessionId'` | 会话 id 的 localStorage 键名（读写删四处共用） |
| 120 | 注释：产品决策 | 说明推荐上限 4 的来历 |
| 121 | `const MAX_RECOMMENDATIONS = 4` | 推荐上限常量（历史/流式/同步三条入口共用） |
| 123 | `export default {` | 导出组件选项对象（被插件包装成 defineComponent） |
| 124 | `name: 'AgentChat'` | 组件名：Devtools 显示、递归自引用、keep-alive 匹配 |
| 125 | `data() {` | 声明响应式状态（必须是函数，保证实例独立） |
| 126 | `return {` | 状态对象开始 |
| 127 | `visible: false` | 面板初始关闭，首屏只有悬浮球 |
| 128 | `messages: []` | 消息唯一数据源（模板只做投影） |
| 129 | `inputText: ''` | 输入框内容 |
| 130 | `sending: false` | 单轮进行中标志（驱动按钮禁用 + 思考中文案） |
| 131 | `sessionId: ''` | 当前会话 id；空串表示"让后端新建" |
| 132 | `showHist: false` | 历史侧栏开关，独立于面板 |
| 133 | `sessions: []` | 历史会话列表（初始空数组便于 `.length`） |
| 134 | 注释：轮次序号 | 说明 turnSeq 的用途是让旧流回调失效 |
| 135 | `turnSeq: 0` | 竞态令牌，自增后用于判定"我还是不是当前轮" |
| 136-137 | `}` `}` | 结束状态对象 / 结束 data |
| 138 | `created() {` | 实例创建后执行一次（DOM 未挂载，不能用 $refs） |
| 139 | 注释 | 说明"有会话且已登录才还原"的前提 |
| 140 | `const sid = localStorage.getItem(STORAGE_KEY)` | 读上次的会话 id |
| 141 | `if (sid && localStorage.getItem('Authorization'))` | 双条件短路：没 id 或没 token 就不发无效请求 |
| 142 | `this.sessionId = sid` | 落到实例状态，后续请求续聊 |
| 143 | `this.restoreHistory(sid)` | 异步拉历史消息（不 await） |
| 144-145 | `}` `},` | 结束条件 / 结束 created |
| 146 | `mounted() {` | 挂载后执行（此时 DOM 与 $refs 可用） |
| 147 | 注释 | 说明唤起入口来自「我的」页 |
| 148 | `window.addEventListener('leomall:agent-open', this.openPanel)` | 订阅全局唤起事件，点「我的」页 AI 卡片时打开面板 |
| 149 | `},` | 结束 mounted |
| 150 | `beforeUnmount() {` | 卸载前执行（Vue 3 命名） |
| 151 | `window.removeEventListener('leomall:agent-open', this.openPanel)` | 解绑同一引用，防止组件销毁后仍响应事件 |
| 152 | `},` | 结束钩子 |
| 153 | `methods: {` | 方法集合开始 |
| 154 | `openPanel() {` | 打开聊天面板 |
| 155 | `this.visible = true` | 面板显形（触发 v-if 插入 + 上滑过渡） |
| 156 | `if (this.messages.length === 0)` | 只在没有消息时 |
| 157 | `this.pushWelcome()` | 插入欢迎语（保证反复开合不重复打招呼） |
| 158 | `}` | 结束条件 |
| 159 | `this.scrollToBottom()` | 打开后滚到底 |
| 160 | `},` | 结束方法 |
| 161 | `closePanel() {` | 收起面板 |
| 162 | `this.visible = false` | 隐藏（触发 leave 过渡，结束后移除 DOM） |
| 163 | `},` | 结束方法（不清消息、不清会话，下次打开继续） |
| 164 | `pushWelcome() {` | 插入一条欢迎消息 |
| 165 | `this.messages.push({` | 向响应式数组追加（命中 push 拦截，触发渲染） |
| 166 | `role: 'assistant'` | 用 AI 角色 → 显示成白卡而非居中系统胶囊 |
| 167 | `content: '你好呀～…'` | 欢迎文案 |
| 168 | `recommendations: []` | 统一消息形状，避免模板判空出错 |
| 169-170 | `})` `},` | 结束对象 / 结束方法 |
| 171 | `scrollToBottom() {` | 把消息区滚到最底 |
| 172 | `this.$nextTick(() => {` | 等本次 DOM patch 完成再量尺寸（否则读到旧高度） |
| 173 | `const box = this.$refs.msgList` | 取滚动容器 DOM |
| 174 | `if (box) {` | 面板未打开时 ref 为空，防御 |
| 175 | `box.scrollTop = box.scrollHeight` | 置底：位置设成内容总高 |
| 176-178 | `}` `})` `},` | 收尾 |
| 179 | `recItem(goods) {` | 把后端推荐项适配成卡片需要的形状 |
| 180 | `return {` | 投影对象开始 |
| 181 | `id: goods.goodsId` | 字段改名：后端 goodsId → 卡片约定的 id |
| 182 | `name: goods.name` | 商品名透传 |
| 183 | `picUrl: goods.picUrl` | 主图透传 |
| 184 | `retailPrice: goods.retailPrice` | 现价透传 |
| 185 | `counterPrice: goods.counterPrice` | 划线价透传 |
| 186-187 | `}` `},` | 收尾（只透传 5 个字段，不过度暴露） |
| 188 | `openHist() {` | 打开历史会话侧栏 |
| 189 | `this.showHist = true` | 先开 UI（先看到侧栏，不等人等数据） |
| 190 | `agentSessions()` | 拉会话列表 |
| 191 | `.then(res => {` | 成功回调 |
| 192 | `this.sessions = (res.data && res.data.data) \|\| []` | 双层取数（axios response → 业务包）+ 空数组兜底 |
| 193-196 | `})` `.catch(() => { this.sessions = [] })` | 失败也置空数组，保证类型稳定、模板不崩 |
| 197 | `},` | 结束方法 |
| 198 | `switchSession(s) {` | 切到历史里的某个会话 |
| 199 | `this.turnSeq++` | 递增令牌：所有在跑的旧流回调立刻失效 |
| 200 | `this.sessionId = s.sessionId` | 切到目标会话 |
| 201 | `localStorage.setItem(STORAGE_KEY, s.sessionId)` | 记住选择，冷启动恢复到它 |
| 202 | `this.showHist = false` | 选中即收起侧栏 |
| 203 | `this.restoreHistory(s.sessionId)` | 拉该会话的历史消息 |
| 204 | `},` | 结束方法 |
| 205 | `restoreHistory(sid) {` | 按会话 id 还原整个消息列表 |
| 206 | `agentHistory({ sessionId: sid })` | 请求历史（对象参数会序列化成 query） |
| 207-208 | `.then(res => { const data = res.data.data` | 取业务数据 |
| 209 | `const list = data && data.messages ? data.messages : []` | 老会话可能没有 messages 字段，兜底空数组 |
| 210 | `this.messages = list.map(m => ({` | 整体替换消息数组（触发顶层 set，全量刷新） |
| 211 | `id: m.id` | 保留后端主键 |
| 212 | `role: m.role` | 保留角色 |
| 213 | `content: m.content \|\| ''` | null 归一成空串（否则页面显示 "null"、判空失真） |
| 214 | `recommendations: (m.recommendations \|\| []).slice(0, MAX_RECOMMENDATIONS)` | 空值兜底 + 回放时也钳到 4 条 |
| 215 | `addTime: m.addTime` | 保留时间字段 |
| 216-217 | `}))` `this.scrollToBottom()` | 收尾 + 替换后滚底 |
| 218-219 | `})` `.catch(e => {` | 失败回调 |
| 220 | 注释 | 说明 506 的处理意图 |
| 221 | `if (this.isStaleSession(e)) {` | 只在会话失效时处理 |
| 222 | `localStorage.removeItem(STORAGE_KEY)` | 清掉失效缓存 |
| 223 | `this.sessionId = ''` | 置空，下次提问由后端新建 |
| 224-226 | `}` `})` `},` | 收尾 |
| 227 | `pushSystem(content) {` | 插入一条"平台提示"消息 |
| 228 | `this.messages.push({ role: 'system', content, recommendations: [] })` | 系统角色 → 居中灰胶囊；content 用属性简写 |
| 229 | `},` | 结束方法 |
| 230 | `errorBody(e) {` | 把三种形状的错误对象归一成"错误体" |
| 231 | `if (!e) return {}` | 空值兜底，避免后续读属性报错 |
| 232 | 注释 | 说明流式错误挂自身、axios 错误在 response.data |
| 233 | `return e.data \|\| (e.response && e.response.data) \|\| (e.errno !== undefined ? e : {})` | 依次命中：axios 业务错误 → axios 传输错误 → 流式手写 Error → 空对象 |
| 234 | `},` | 结束方法 |
| 235 | `isStaleSession(e) {` | 判定"是不是会话已失效" |
| 236 | `return this.errorBody(e).errno === 506` | 业务码 506 即失效 |
| 237 | `},` | 结束方法 |
| 238 | `errorMessage(e) {` | 把错误翻译成用户能懂的一句话 |
| 239 | `const body = this.errorBody(e)` | 先归一化，后面只判 body |
| 240 | `if (body.errno === 501) return …` | 未登录 → 引导重新登录 |
| 241 | `if (body.errno === 506) return …` | 会话失效 → 指名"点新会话" |
| 242 | `if (body.errno === 502) return body.errmsg \|\| …` | 服务异常 → 优先用后端原话 |
| 243 | `const timedOut = e && (e.code === 'ECONNABORTED' \|\| /timeout/i.test(e.message \|\| ''))` | 兼容 axios 的 code 与 fetch 的 message 两种超时形态 |
| 244 | `if (timedOut) return '导购服务响应有点慢…'` | 超时专用文案 |
| 245 | `if (body.errmsg) return body.errmsg` | 其它业务错误用后端原话 |
| 246 | `return '网络连接异常…'` | 最终兜底 |
| 247 | `},` | 结束方法 |
| 248 | `async send() {` | 发送一轮对话（模板的点击与回车共用） |
| 249 | `const text = this.inputText.trim()` | 清洗输入，后续全用 text |
| 250 | `if (!text \|\| this.sending) return` | 空输入或正在发送 → 直接返回（逻辑层防连点） |
| 252 | 注释 | 说明未登录前置拦截的意图（避免 501 被误报成故障） |
| 253 | `if (!localStorage.getItem('Authorization')) {` | 本地判断未登录 |
| 254 | `this.pushSystem('你还没有登录…（输入内容已保留）')` | 给准确引导，而非发一个注定失败的请求 |
| 255 | `this.scrollToBottom()` | 让提示可见 |
| 256 | `return` | 不继续，**且不清 inputText**（登录后还能接着发） |
| 257 | `}` | 结束拦截分支 |
| 259 | `this.inputText = ''` | 清空输入框（v-model 让 UI 立刻空） |
| 260 | `this.messages.push({ role: 'user', content: text, recommendations: [] })` | 先把自己的话上屏 |
| 261 | 注释 | 解释"取响应式代理"的必要性 |
| 262 | `this.messages.push({ role: 'assistant', content: '', recommendations: [] })` | 先插一个空占位气泡，让"思考中"有位置显示 |
| 263 | `const live = this.messages[this.messages.length - 1]` | 从代理上取回占位气泡（只有代理引用才能触发视图更新） |
| 264 | `const turn = ++this.turnSeq` | 前置自增拿"本轮唯一编号"，供后续失效判定 |
| 265 | `this.scrollToBottom()` | 让占位气泡与"思考中"立刻可见 |
| 266 | `this.sending = true` | 锁按钮、显示思考中文案 |
| 267 | `let streamed = false` | 闭包旗标：本轮是否已产出可见文本 |
| 268 | `try {` | 外层 try：只负责 finally 收尾 |
| 269 | `try {` | 内层 try：负责降级策略 |
| 270 | `const res = await agentChatStream({ sessionId, query }, token => {` | 发起 SSE 请求并注册逐 token 回调 |
| 271 | `if (turn !== this.turnSeq) return` | 每帧校验令牌：不是当前轮就丢弃这个 token |
| 272 | `streamed = true` | 标记"已开始输出" |
| 273 | `live.content += token` | 逐字追加到占位气泡（命中代理 set，触发重渲染） |
| 274 | `this.scrollToBottom()` | 每批追加后滚底 |
| 275 | `})` | 回调结束 |
| 276 | `if (turn !== this.turnSeq) return` | 请求返回后再校验一次：中途切会话就不写状态 |
| 277 | `const data = (res && res.data) \|\| {}` | 取 done 帧里的业务 data（流式返回是 payload，不是 axios response） |
| 278 | `if (data.sessionId) {` | 后端回传了新会话 id |
| 279 | `this.sessionId = data.sessionId` | 落到状态，下一轮续聊 |
| 280 | `localStorage.setItem(STORAGE_KEY, data.sessionId)` | 记住会话，冷启动恢复 |
| 281 | `}` | 结束 |
| 282 | 注释 | 说明为什么用 final 全量覆盖（上游重试会产生重复 delta） |
| 283 | `live.content = data.reply \|\| live.content \|\| '抱歉…'` | 以完整文本覆盖流式片段；三级兜底 |
| 284 | `live.recommendations = (data.recommendations \|\| []).slice(0, MAX)` | 写推荐卡数据并钳上限 |
| 285 | `} catch (e) {` | 流式通道异常（非 2xx / error 帧 / errno≠0 / 提前结束） |
| 286 | `if (turn !== this.turnSeq) return` | 不是当前轮就什么都不做 |
| 287 | `if (streamed) {` | 已经输出过内容 |
| 288 | 注释 | 说明保留已输出内容 |
| 289 | `this.pushSystem(this.errorMessage(e))` | 保留半截文本 + 追加一条提示 |
| 290 | `} else {` | 一个 token 都没收到 |
| 291 | 注释 | 说明流式通道不可用 |
| 292 | `this.messages.pop()` | 移除那个空占位气泡（避免留下空气泡） |
| 293 | `await this.sendLegacy(text)` | 回退旧同步接口，用同一个 text |
| 294-295 | `}` `}` | 收尾 |
| 296 | `} finally {` | 无论成败都执行 |
| 297 | `if (turn === this.turnSeq) {` | 只有本轮仍是当前轮才复位 |
| 298 | `this.sending = false` | 解锁按钮，避免永久转圈 |
| 299 | `}` | 结束 |
| 300 | `this.scrollToBottom()` | 内容定稿后再滚一次 |
| 301-302 | `}` `},` | 结束 send |
| 303 | 注释 | 说明这是"流式不可用"时的兜底 |
| 304 | `async sendLegacy(text) {` | 用旧同步接口发一轮 |
| 305 | `for (let attempt = 0; attempt < 2; attempt++) {` | 最多两轮：第 0 轮可"换新会话重试" |
| 306 | `try {` | 单次请求 |
| 307 | `const res = await agentChat({ sessionId, query: text })` | 调同步接口 |
| 308 | `const data = (res && res.data && res.data.data) \|\| {}` | 三层取数：axios response → 业务包 → data |
| 309 | `if (data.sessionId) {` | 后端回传会话 id |
| 310-311 | `this.sessionId = …` `localStorage.setItem(…)` | 落状态 + 写缓存 |
| 312 | `}` | 结束 |
| 313 | `this.messages.push({` | 直接补一条终态消息（占位气泡已被 pop） |
| 314 | `role: 'assistant'` | AI 角色 |
| 315 | `content: data.reply \|\| '抱歉…'` | 回复内容兜底 |
| 316 | `recommendations: (data.recommendations \|\| []).slice(0, MAX)` | 推荐兜底 + 钳上限 |
| 317 | `})` | 结束 |
| 318 | `break` | 成功即退出重试循环 |
| 319 | `} catch (e) {` | 失败分支 |
| 320 | `if (attempt === 0 && this.isStaleSession(e)) {` | 仅首轮且会话失效，才允许重试 |
| 321 | `localStorage.removeItem(STORAGE_KEY)` | 清失效缓存 |
| 322 | `this.sessionId = ''` | 置空 → 下轮请求让后端新建 |
| 323 | `continue` | 进入第 1 轮重试 |
| 324 | `}` | 结束 |
| 325 | `this.pushSystem(this.errorMessage(e))` | 其它错误：给提示（不重试） |
| 326-328 | `}` `}` `},` | 结束 catch / for / 方法 |
| 329 | `async newSession() {` | 开一个新会话 |
| 330 | `const oldSid = this.sessionId` | 先存旧 id（下面要清空，但服务端清理还需要它） |
| 331 | `this.turnSeq++` | 让在跑的旧流回调全部失效 |
| 332 | `localStorage.removeItem(STORAGE_KEY)` | 删缓存（不再恢复旧会话） |
| 333 | `this.sessionId = ''` | 置空 → 下轮新建 |
| 334 | `this.messages = []` | 清空消息（整体替换，最干净的全量刷新） |
| 335 | `this.inputText = ''` | 清输入框 |
| 336 | `this.sending = false` | 解锁按钮（令牌已失效，旧流的 finally 不会复位，必须这里补） |
| 337 | `this.pushWelcome()` | 新会话从欢迎语开始 |
| 338 | `this.scrollToBottom()` | 滚底 |
| 339 | `if (oldSid) {` | 有旧会话才需要通知服务端 |
| 340 | `try {` | 清理失败不影响已完成的 UI 切换 |
| 341 | `await agentClear({ sessionId: oldSid })` | 结束服务端旧会话 |
| 342-344 | `} catch (e) {}` | 失败静默（注释说明是刻意的） |
| 345-346 | `}` `},` | 收尾（UI 先行、网络后置） |
| 347 | `async goDetail(goods) {` | 点推荐卡：上报后跳详情 |
| 348 | 注释 | 说明"有 id 才上报、失败不影响跳转" |
| 349 | `if (goods.recommendationId !== undefined && … !== null) {` | 显式空值判断（0 也是有效 id） |
| 350 | `try {` | 埋点失败不能阻断跳转 |
| 351 | `await agentClick({ recommendationId: … })` | 点击埋点上报 |
| 352-354 | `} catch (e) {}` | 忽略 |
| 355 | `}` | 结束 |
| 356-357 | 注释 | 说明必须先收面板：fixed 全屏层会盖住详情页 |
| 358 | `this.showHist = false` | 收侧栏（层级比面板更高） |
| 359 | `this.closePanel()` | 收面板 |
| 360 | `this.$router.push({ name: 'detail', params: { itemId: String(goods.goodsId) } })` | 命名路由跳详情；路径参数显式转字符串 |
| 361-362 | `},` `},` | 结束方法 / 结束 methods |
| 363 | `components: {` | 局部组件注册 |
| 364 | `GoodsCard` | 注册 key 即模板可用标签名（kebab 自动等价） |
| 365-366 | `}` `}` | 结束注册 / 结束选项对象 |
| 367 | `</script>` | 结束脚本块 |

---

## 三、`<style lang="scss" scoped>` L369-699

> 每条规则先给规则名（作用），再逐条列该规则内每个声明的作用。

| 行 | 代码 | 作用 |
|---|---|---|
| 369 | `<style lang="scss" scoped>` | 声明样式块：sass 编译 + 编译期加 `[data-v-x]` 作用域属性 |
| 370 | 注释 | 说明渐变走向与"全部走 tokens"的设计约定 |
| 371 | `$agent-color: var(--brand)` | SCSS 变量装 CSS 变量：语义命名 + 运行时换肤 |
| 372 | `$agent-color-light: #E4574F` | 渐变浅色端（字面色值） |
| 373 | `$agent-color-deep: var(--brand-deep)` | 渐变深色端 |
| 375 | `.agent-fab {` | 悬浮球规则 |
| 376 | `position: fixed` | 相对视口定位，滚动页面不跟随 |
| 377 | `right: 14px` | 距右 14px |
| 378 | `bottom: 70px` | 距底 70px，避开 Tabbar |
| 379 | `z-index: 2100` | 最低层，任何浮层都能盖住它 |
| 380-381 | `width: 52px` `height: 52px` | 正圆尺寸 |
| 382 | `border-radius: 50%` | 百分比圆角，随尺寸仍是正圆 |
| 383 | `background: $agent-color` | 品牌色底 |
| 384 | `box-shadow: 0 6px 16px rgba(217,58,58,.35)` | 品牌红半透明阴影（不显脏） |
| 385 | `display: flex` | 让内部图标+文字可居中排版 |
| 386 | `flex-direction: column` | 图标在上、文字在下 |
| 387-388 | `align-items: center` `justify-content: center` | 横纵都居中 |
| 389 | `color: #fff` | 文字白色 |
| 390 | `cursor: pointer` | 桌面端手型 |
| 391 | `user-select: none` | 禁止长按选中文字 |
| 392 | `-webkit-tap-highlight-color: transparent` | 去掉移动端点击灰块 |
| 393 | `&:active {` | 按下态 |
| 394 | `transform: scale(0.94)` | 缩小 6% 做按压反馈（只走合成层，不重排） |
| 395-396 | `}` `}` | 收尾 |
| 397 | `.agent-fab-icon {` | 图标容器规则 |
| 398-399 | `width: 22px` `height: 22px` | 显示尺寸，与 viewBox 24 等比 |
| 400 | `circle {` | 只选中三个圆点（不误伤 path） |
| 401 | `fill: var(--brand)` | 圆点用品牌色，形成"白气泡上的三点" |
| 402-403 | `}` `}` | 收尾 |
| 404 | `.agent-fab-text {` | "AI" 文字规则 |
| 405 | `font-size: 11px` | 小字 |
| 406 | `font-weight: 700` | 加粗 |
| 407 | `line-height: 1` | 行高等于字号，居中时不留半行空白 |
| 408 | `margin-top: 1px` | 微调视觉重心 |
| 409 | `letter-spacing: 0.5px` | 字母间留一点空 |
| 410 | `}` | 收尾 |
| 412 | `.agent-mask {` | 面板遮罩规则 |
| 413 | `position: fixed` | 固定层 |
| 414 | `inset: 0` | 四边贴 0（全屏） |
| 415 | `z-index: 2190` | 介于悬浮球与面板之间 |
| 416 | `background: rgba(0,0,0,.38)` | 38% 黑做压暗 |
| 417 | `}` | 收尾 |
| 418-419 | `.agent-fade-enter-active, .agent-fade-leave-active` | 进入/离开的过渡过程（时长+缓动） |
| 420 | `transition: opacity .22s ease-out` | 只过渡透明度，0.22 秒 |
| 421 | `}` | 收尾 |
| 422-423 | `.agent-fade-enter-from, .agent-fade-leave-to` | 过渡两端状态 |
| 424 | `opacity: 0` | 起点/终点透明 → 淡入淡出 |
| 425 | `}` | 收尾 |
| 427 | `.agent-panel {` | 全屏抽屉规则 |
| 428 | `position: fixed` | 固定层 |
| 429 | `inset: 0` | 铺满视口 |
| 430 | `z-index: 2200` | 盖住遮罩与悬浮球 |
| 431 | `display: flex` | 三段式布局容器 |
| 432 | `flex-direction: column` | 头部/消息/输入栏纵向排列 |
| 433 | `background: var(--bg)` | 不透明页面底色（这也让它完全盖住遮罩） |
| 434 | `overflow: hidden` | 裁掉子元素溢出（配合圆角与滚动区） |
| 435 | `}` | 收尾 |
| 436-437 | `.agent-up-enter-active, .agent-up-leave-active` | 上滑过渡过程 |
| 438 | `transition: transform .24s cubic-bezier(.22,.61,.36,1)` | 位移过渡，缓出曲线更有物理感 |
| 439 | `}` | 收尾 |
| 440-441 | `.agent-up-enter-from, .agent-up-leave-to` | 过渡两端 |
| 442 | `transform: translateY(100%)` | 百分比相对自身高度 → 完全移出屏幕下方 |
| 443 | `}` | 收尾 |
| 445 | `.agent-header {` | 头部规则 |
| 446 | `flex: 0 0 auto` | 不伸不缩，固定高 |
| 447 | `height: 50px` | 头部高度 |
| 448 | `display: flex` | 左右两端布局 |
| 449 | `align-items: center` | 垂直居中 |
| 450 | `justify-content: space-between` | 标题靠左、按钮靠右 |
| 451 | `padding: 0 12px 0 16px` | 左留 16、右留 12（补关闭按钮自身内边距） |
| 452 | `background: linear-gradient(135deg, light, deep)` | 135° 品牌渐变底 |
| 453 | `color: #fff` | 白字 |
| 454 | `box-shadow: 0 1px 6px rgba(0,0,0,.08)` | 极淡阴影，与消息区分层 |
| 455 | `box-sizing: border-box` | 高度含 padding，保证总高 50 |
| 456 | `}` | 收尾 |
| 457 | `.agent-title {` | 标题规则 |
| 458-459 | `font-size: 17px` `font-weight: 600` | 比正文大一号、半粗 |
| 460 | `}` | 收尾 |
| 461 | `.agent-header-actions {` | 按钮组规则 |
| 462-463 | `display: flex` `align-items: center` | 横排 + 垂直居中 |
| 464 | `}` | 收尾 |
| 465 | `.agent-btn {` | 幽灵按钮规则（历史/新会话） |
| 466 | `border: 1px solid rgba(255,255,255,.75)` | 半透明白描边，随渐变底透色 |
| 467 | `background: transparent` | 清掉 button 默认背景 |
| 468 | `color: #fff` | 白字 |
| 469 | `font-size: 13px` | 小一号字 |
| 470 | `padding: 4px 10px` | 左右 10 撑出胶囊形 |
| 471 | `border-radius: var(--radius-pill)` | 胶囊圆角 |
| 472 | `margin-right: 8px` | 按钮间距 |
| 473 | `line-height: 1.2` | 压行高，控制按钮总高 |
| 474 | `}` | 收尾 |
| 475 | `.agent-close {` | 关闭按钮规则 |
| 476 | `border: none` | 去边框 |
| 477 | `background: transparent` | 去默认底 |
| 478 | `color: #fff` | 白 → 供 SVG currentColor 继承 |
| 479-480 | `width: 28px` `height: 28px` | 可点击区 28×28 |
| 481 | `padding: 4px` | 图标绘制区缩到 20×20 |
| 482 | `svg {` | 图标填充 |
| 483-484 | `width: 100%` `height: 100%` | 撑满内容盒 |
| 485 | `display: block` | 去掉 inline SVG 的基线空隙 |
| 486-487 | `}` `}` | 收尾 |
| 489 | `.agent-messages {` | 消息滚动区规则 |
| 490 | `flex: 1 1 auto` | 吃掉头尾之间的剩余高度 |
| 491 | `overflow-y: auto` | 需要时出纵向滚动条 |
| 492 | `-webkit-overflow-scrolling: touch` | 老 iOS 惯性滚动（兼容残留） |
| 493 | `padding: 14px 12px 18px` | 底部多留 4px，最后一条不贴边 |
| 494 | `box-sizing: border-box` | 内边距不额外撑高 |
| 495 | `}` | 收尾 |
| 496 | `.agent-msg-row {` | 消息行基础规则 |
| 497 | `margin-bottom: 16px` | 行间距（不是 flex 容器，不能用 gap） |
| 498 | `}` | 收尾 |
| 499 | `.agent-msg-row.is-user {` | 用户行布局 |
| 500-501 | `display: flex` `justify-content: flex-end` | 右对齐 |
| 502 | `}` | 收尾 |
| 503 | `.agent-msg-row.is-assistant {` | AI 行布局 |
| 504 | `display: flex` | 开启 flex |
| 505 | `flex-direction: column` | 气泡与推荐卡纵向堆叠 |
| 506 | `align-items: flex-start` | 左对齐 |
| 507 | `}` | 收尾 |
| 508 | `.agent-msg-row.is-system {` | 系统行布局 |
| 509-510 | `display: flex` `justify-content: center` | 居中 |
| 511 | `}` | 收尾 |
| 513 | `.agent-system {` | 系统提示胶囊样式 |
| 514 | `font-size: 12px` | 比正文小一号（次要信息） |
| 515 | `color: var(--text-3)` | 三级灰 |
| 516 | `background: rgba(31,35,41,.04)` | 4% 黑托底，几乎不抢眼 |
| 517 | `padding: 5px 12px` | 胶囊内边距 |
| 518 | `border-radius: var(--radius-pill)` | 胶囊圆角 |
| 519 | `max-width: 80%` | 长提示也不铺满整行 |
| 520 | `text-align: center` | 胶囊内部文字居中 |
| 521 | `line-height: 1.5` | 多行时的舒适行高 |
| 522 | `}` | 收尾 |
| 524 | `.agent-bubble {` | 气泡通用样式 |
| 525 | `max-width: 78%` | 宽度上限，留出对齐方向的空白 |
| 526 | `font-size: 14px` | 正文尺寸 |
| 527 | `line-height: 1.6` | 中文舒适行高 |
| 528 | `padding: 9px 13px` | 上下略小于左右，视觉紧凑 |
| 529 | `border-radius: 14px` | 大圆角 |
| 530 | `word-break: break-word` | 长英文/URL 强制断行 |
| 531 | `white-space: pre-wrap` | 保留换行与连续空格（让 \n 真换行） |
| 532 | `box-sizing: border-box` | 宽度上限含内边距 |
| 533 | `}` | 收尾 |
| 534 | `.agent-bubble-user {` | 用户气泡配色 |
| 535 | `background: $agent-color` | 品牌红底 |
| 536 | `color: #fff` | 白字 |
| 537 | `border-bottom-right-radius: 4px` | 单角压小 → 尖角朝自己 |
| 538 | `}` | 收尾 |
| 539 | `.agent-bubble-assistant {` | AI 气泡配色 |
| 540 | `background: var(--card)` | 白卡底 |
| 541 | `color: var(--text-1)` | 主文字色 |
| 542 | `border-bottom-left-radius: 4px` | 单角压小 → 尖角朝左 |
| 543 | `box-shadow: var(--shadow-1)` | 与页面底分离 |
| 544 | `}` | 收尾 |
| 545 | `.agent-typing {` | "思考中"文字样式 |
| 546 | `color: var(--text-3)` | 灰色 |
| 547 | `animation: agent-typing-blink 1.2s ease-in-out infinite` | 1.2 秒无限循环动画 |
| 548 | `}` | 收尾 |
| 549 | `@keyframes agent-typing-blink {` | 闪烁动画（scoped 内会被重命名防冲突） |
| 550 | `0%, 100% { opacity: 1; }` | 两端全不透明 |
| 551 | `50% { opacity: 0.35; }` | 中点 35% → 呼吸感 |
| 552 | `}` | 收尾 |
| 554 | `/* 推荐卡复用共用 goods-card：双列网格 */` | 说明布局意图 |
| 555 | `.agent-recs {` | 推荐区容器规则 |
| 556 | `margin-top: 8px` | 与上方气泡拉开距离 |
| 557 | `width: 100%` | 撑满可用宽 |
| 558 | `max-width: 86%` | 比气泡略宽，卡片不被压太窄 |
| 559 | `display: grid` | 用网格布局 |
| 560 | `grid-template-columns: 1fr 1fr` | 两列等宽，4 条正好 2×2 |
| 561 | `gap: 8px` | 行列间距统一 |
| 562 | `}` | 收尾 |
| 564 | `.agent-input-bar {` | 底部输入栏规则 |
| 565 | `flex: 0 0 auto` | 固定高，不参与伸缩 |
| 566 | `display: flex` | 输入框与按钮横排 |
| 567 | `align-items: center` | 垂直居中 |
| 568 | `padding: 8px 10px` | 基础内边距 |
| 569 | `padding-bottom: calc(8px + constant(safe-area-inset-bottom))` | iOS 11.0–11.2 旧安全区语法 |
| 570 | `padding-bottom: calc(8px + env(safe-area-inset-bottom))` | 新标准，覆盖上一条；避开底部手势条 |
| 571 | `background: var(--card)` | 白卡底与消息区分层 |
| 572 | `border-top: 1px solid var(--line)` | 上边缘细线 |
| 573 | `box-sizing: border-box` | 内边距不撑高 |
| 574 | `}` | 收尾 |
| 575 | `.agent-input {` | 输入框规则 |
| 576 | `flex: 1 1 auto` | 吃掉除按钮外所有宽度 |
| 577 | `min-width: 0` | 允许被压缩，否则内容会把 flex:1 撑破 |
| 578 | `height: 38px` | 固定高 |
| 579 | `border: 1px solid transparent` | 透明边框占位，focus 只改色不改宽 |
| 580 | `border-radius: var(--radius-pill)` | 胶囊 |
| 581 | `background: var(--bg)` | 与页面底色一致 |
| 582 | `padding: 0 14px` | 文字左右留白 |
| 583 | `font-size: 14px` | 输入字号（<16px 在 iOS 上可能触发缩放） |
| 584 | `outline: none` | 去默认聚焦轮廓 |
| 585 | `box-sizing: border-box` | 高度含内边距 |
| 586 | `&:focus {` | 聚焦态 |
| 587 | `border-color: $agent-color` | 边框变品牌色（替代 outline 的聚焦反馈） |
| 588 | `background: var(--card)` | 底色转白，更醒目 |
| 589-590 | `}` `}` | 收尾 |
| 591 | `.agent-send {` | 发送按钮规则 |
| 592 | `flex: 0 0 auto` | 宽度由内容决定，不伸缩 |
| 593 | `margin-left: 8px` | 与输入框间距 |
| 594 | `height: 38px` | 与输入框等高 |
| 595 | `padding: 0 16px` | 左右留白，宽度随文案自适应 |
| 596 | `border: none` | 去原生边框 |
| 597 | `border-radius: var(--radius-pill)` | 胶囊 |
| 598 | `background: $agent-color` | 品牌色 |
| 599 | `color: #fff` | 白字 |
| 600 | `font-size: 14px` | 与输入框一致 |
| 601 | `line-height: 38px` | 单行垂直居中 |
| 602 | `&:disabled {` | 禁用态 |
| 603 | `opacity: 0.6` | 变淡提示"不可点" |
| 604-605 | `}` `}` | 收尾 |
| 607 | `/* 历史会话侧栏（自绘固定层） */` | 说明是自绘层级 |
| 608 | `.agent-hist-mask {` | 侧栏遮罩规则 |
| 609-610 | `position: fixed` `inset: 0` | 全屏固定 |
| 611 | `z-index: 2290` | 高于面板、低于侧栏 |
| 612 | `background: rgba(0,0,0,.38)` | 与面板遮罩同色，视觉一致 |
| 613 | `}` | 收尾 |
| 614-615 | `.agent-slide-right-enter-active, …-leave-active` | 侧滑过渡过程 |
| 616 | `transition: transform .24s ease-out` | 位移过渡 |
| 617 | `}` | 收尾 |
| 618-619 | `.agent-slide-right-enter-from, …-leave-to` | 过渡两端 |
| 620 | `transform: translateX(100%)` | 从右侧整宽滑入/滑出 |
| 621 | `}` | 收尾 |
| 622 | `.agent-hist {` | 侧栏主体规则 |
| 623 | `position: fixed` | 固定层 |
| 624-626 | `top: 0` `right: 0` `bottom: 0` | 上右下贴边，左边界由宽度决定 |
| 627 | `width: 78%` | 抽屉宽度，留 22% 供点击关闭 |
| 628 | `z-index: 2300` | 最高层 |
| 629 | `display: flex` | 头/列表纵向布局 |
| 630 | `flex-direction: column` | 纵向 |
| 631 | `background: var(--bg)` | 页面底色 |
| 632 | `border-radius: 16px 0 0 16px` | 只圆左侧两角 |
| 633 | `box-shadow: var(--shadow-2)` | 更重的投影，强调"浮在上面" |
| 634 | `overflow: hidden` | 圆角裁掉子元素直角 |
| 635 | `}` | 收尾 |
| 636 | `.agent-hist_head {` | 侧栏头部规则 |
| 637 | `flex: 0 0 auto` | 固定高，不随列表滚动 |
| 638 | `display: flex` | 标题与关闭按钮两端 |
| 639 | `align-items: center` | 垂直居中 |
| 640 | `justify-content: space-between` | 两端对齐 |
| 641 | `padding: 14px 16px` | 头部留白 |
| 642 | `background: var(--card)` | 白卡底 |
| 643 | `font-size: 16px` | 页头标题量级 |
| 644 | `font-weight: 600` | 半粗 |
| 645 | `color: var(--text-1)` | 主文字色 |
| 646 | `}` | 收尾 |
| 647 | `.agent-hist_close {` | 侧栏关闭按钮 |
| 648 | `border: none` | 去边框 |
| 649 | `background: transparent` | 去默认底 |
| 650 | `color: var(--text-3)` | 灰色 → SVG currentColor 继承 |
| 651-652 | `width: 24px` `height: 24px` | 可点区 |
| 653 | `padding: 2px` | 图标绘制区 20×20 |
| 654 | `svg {` | 图标填充 |
| 655-656 | `width: 100%` `height: 100%` | 撑满 |
| 657 | `display: block` | 去基线空隙 |
| 658-659 | `}` `}` | 收尾 |
| 660 | `.agent-hist_list {` | 会话列表滚动区 |
| 661 | `flex: 1 1 auto` | 撑满剩余高度 |
| 662 | `overflow-y: auto` | 独立滚动（头部不跟着滚） |
| 663 | `padding: 12px` | 列表内边距 |
| 664 | `}` | 收尾 |
| 665 | `.agent-hist_empty {` | 空态样式 |
| 666 | `padding: 40px 0` | 大留白让提示落在视觉中部 |
| 667 | `text-align: center` | 文字居中 |
| 668 | `font-size: 13px` | 小字 |
| 669 | `color: var(--text-3)` | 灰色 |
| 670 | `}` | 收尾 |
| 671 | `.agent-hist_item {` | 会话卡片规则 |
| 672 | `background: var(--card)` | 白卡底 |
| 673 | `border-radius: var(--radius-card)` | 卡片圆角 |
| 674 | `box-shadow: var(--shadow-1)` | 极轻投影 |
| 675 | `padding: 12px` | 内边距 |
| 676 | `margin-bottom: 8px` | 卡片间距 |
| 677 | `cursor: pointer` | 桌面端手型 |
| 678 | `&:active {` | 按下态 |
| 679 | `opacity: 0.85` | 按压反馈（移动端没有 hover） |
| 680 | `}` | 收尾 |
| 681 | `&.is-active {` | 当前会话态（同元素同时满足两个类） |
| 682 | `background: var(--brand-soft)` | 品牌浅底高亮 |
| 683-684 | `}` `}` | 收尾 |
| 685 | `.agent-hist_title {` | 会话标题文字 |
| 686 | `font-size: 14px` | 正文尺寸 |
| 687 | `font-weight: 600` | 半粗 |
| 688 | `color: var(--text-1)` | 主文字色 |
| 689 | `overflow: hidden` | 省略三件套 1：裁掉溢出 |
| 690 | `white-space: nowrap` | 2：禁止换行 |
| 691 | `text-overflow: ellipsis` | 3：出省略号（三条缺一不可） |
| 692 | `}` | 收尾 |
| 693 | `.agent-hist_meta {` | 元信息文字 |
| 694 | `margin-top: 4px` | 与标题间距 |
| 695 | `font-size: 12px` | 小字 |
| 696 | `color: var(--text-3)` | 灰色 |
| 697 | `font-variant-numeric: tabular-nums` | 等宽数字，"3/12/100 轮"纵向对齐 |
| 698 | `}` | 收尾 |
| 699 | `</style>` | 结束样式块 |
