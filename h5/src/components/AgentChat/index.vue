<!--
  AgentChat/index.vue —— 智能导购的「全部前端交互」

  在全链路里的位置：
    App.vue 里 <agent-chat> 常驻 → 本组件负责悬浮球、聊天面板、历史会话抽屉；
    send() 构造请求并调 api/agent.js 的 agentChatStream → 后端 SSE 回流 → 本组件渲染。

  三段结构：
    L1-111    模板：悬浮球 / 遮罩 / 聊天面板 / 历史侧栏
    L113-396  脚本：会话状态、流式接收、竞态控制、兜底同步、埋点跳转
    L398-728  样式：tokens 化的气泡与抽屉
-->
<template>
  <div class="agent-chat">
    <!-- 悬浮球：固定右下角，避开 Tabbar（bottom:70px 就是为了不压在底部 tab 上） -->
    <div class="agent-fab" v-show="!visible" @click="openPanel">
      <svg class="agent-fab-icon" viewBox="0 0 24 24" xmlns="http://www.w3.org/2000/svg">
        <path d="M12 3C6.6 3 2 6.7 2 11.2c0 2.3 1.2 4.3 3.1 5.7L4.4 21l4.2-1.9c1.1.3 2.2.5 3.4.5 5.4 0 10-3.7 10-8.4S17.4 3 12 3z" fill="#ffffff"/>
        <circle cx="7.8" cy="11.2" r="1.25"/>
        <circle cx="12" cy="11.2" r="1.25"/>
        <circle cx="16.2" cy="11.2" r="1.25"/>
      </svg>
      <span class="agent-fab-text">AI</span>
    </div>

    <!-- 遮罩：点击关闭面板；transition 只做透明度，成本最低 -->
    <transition name="agent-fade">
      <div class="agent-mask" v-if="visible" @click="closePanel"></div>
    </transition>

    <!-- 抽屉式聊天面板：从底部推上来（agent-up 动画），z-index 2200 -->
    <transition name="agent-up">
      <div class="agent-panel" v-if="visible">
        <!-- 头部：标题 + 历史 / 新会话 / 关闭 三个动作 -->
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

        <!-- 消息列表：ref="msgList" 供 scrollToBottom 精确控制滚动容器 -->
        <div class="agent-messages" ref="msgList">
          <!--
            三类消息行：
              system    —— 居中灰胶囊（本地提示，如「你还没有登录」，不会发请求）
              user      —— 右侧红气泡
              assistant —— 左侧白卡气泡 + 推荐商品卡
          -->
          <div
            class="agent-msg-row"
            :class="'is-' + msg.role"
            v-for="(msg, index) in messages"
            :key="index"
          >
            <div v-if="msg.role === 'system'" class="agent-system">{{ msg.content }}</div>
            <template v-else>
              <!-- 气泡：内容为空且正在发送时显示「思考中…」，即还没有任何 delta 到达 -->
              <div
                class="agent-bubble"
                :class="msg.role === 'user' ? 'agent-bubble-user' : 'agent-bubble-assistant'"
              >{{ msg.content }}<span
                  v-if="msg.role === 'assistant' && sending && !msg.content"
                  class="agent-typing"
                >思考中…</span></div>
              <!-- 推荐位：只有 assistant 且 recommendations 非空才渲染，避免空占位 -->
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
            </template>
          </div>
        </div>

        <!-- 输入区：回车或点按钮发送；sending 期间按钮禁用，防重复提交 -->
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
      </div>
    </transition>

    <!-- 历史会话侧栏抽屉（自绘固定层，层级高于聊天面板 2200：mask 2290 / 抽屉 2300） -->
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
          <!-- 空态提示；有数据时按 sessionId 渲染，当前会话高亮 is-active -->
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
  </div>
</template>

<script>
// 阶段2D-3：气泡规范（用户红底白字/AI 白卡）+ 推荐卡复用 goods-card + 胶囊输入 + 历史侧栏抽屉
// 2026-11-25：流式输出（fetch SSE）+ 推荐上限 4 + 点商品自动收起面板
import { agentChat, agentChatStream, agentSessions, agentHistory, agentClear, agentClick } from '@/api/agent'
import GoodsCard from '@/components/goods-card'
import { isLoggedIn } from '@/utils/login-state'

// 本地只存「会话号」，不存消息体：真正的消息以服务端 MySQL 为准，换设备登录也能续上
const STORAGE_KEY = 'agentSessionId'
// 产品决策 2026-11-25：推荐商品上限 4（后端已钳制，前端兜底）
const MAX_RECOMMENDATIONS = 4

export default {
  name: 'AgentChat',
  data() {
    return {
      visible: false,        // 面板是否展开
      messages: [],          // 当前展示的消息数组（唯一数据源，模板直接渲染）
      inputText: '',
      sending: false,        // 是否有一轮正在跑：控制按钮禁用与「思考中…」
      sessionId: '',         // 当前会话号；空串表示「后端会自动新建」
      showHist: false,       // 历史侧栏
      sessions: [],          // 历史会话列表
      // 轮次序号：新会话/切换会话时递增，让仍在跑的旧流式回调失效（关键竞态控制）
      turnSeq: 0,
      // 当前流式请求的 AbortController：切会话/新会话/组件卸载时中止，及时释放后端 SSE 连接
      streamAbort: null
    }
  },
  created() {
    // 已有会话且已登录才还原历史；未登录时不发无效请求（否则必然吃 501）
    const sid = window.localStorage.getItem(STORAGE_KEY)
    if (sid && isLoggedIn()) {
      this.sessionId = sid
      this.restoreHistory(sid)
    }
  },
  mounted() {
    // 「我的」页 AI 导购入口唤起（事件由 tabbar-user-module.vue 派发）
    window.addEventListener('leomall:agent-open', this.openPanel)
  },
  beforeUnmount() {
    // 成对移除监听，避免组件多次创建后回调重复触发
    window.removeEventListener('leomall:agent-open', this.openPanel)
    // 组件销毁时中止在跑的流式请求（页面切走后没人消费，继续挂着只会占后端并发）
    this.abortStream()
  },
  methods: {
    // 打开面板：只有「首次打开」才推欢迎语，避免反复开关刷屏
    openPanel() {
      this.visible = true
      if (this.messages.length === 0) {
        this.pushWelcome()
      }
      this.scrollToBottom()
    },
    closePanel() {
      this.visible = false
    },
    // 中止当前流并解锁输入。注意：这里主动置 sending=false，
    // 因为 send() 的 finally 对「已失效的旧轮次」不会再改状态（见 finally 里的 turn 判断）
    abortStream() {
      const ctrl = this.streamAbort
      this.streamAbort = null
      if (ctrl) {
        try {
          ctrl.abort()
        } catch (e) {
          // abort 失败忽略：不影响后续流程
        }
      }
      // 被中止的这轮已经结束，立即解锁输入（send() 的 finally 对旧轮次不会再生效）
      this.sending = false
    },
    // 欢迎语是本地伪造的一条 assistant 消息：不落库、不耗配额
    pushWelcome() {
      this.messages.push({
        role: 'assistant',
        content: '你好呀～我是你的智能导购。告诉我你想买什么、预算多少，我来帮你挑好物！',
        recommendations: []
      })
    },
    // 滚到底：必须等 nextTick（DOM 更新后），否则拿到的 scrollHeight 是旧值
    scrollToBottom() {
      this.$nextTick(() => {
        const box = this.$refs.msgList
        if (box) {
          box.scrollTop = box.scrollHeight
        }
      })
    },
    // 字段映射：后端推荐项（goodsId/picUrl/retailPrice/counterPrice）
    // → goods-card 组件要求的 goods 结构（id/name/picUrl/retailPrice/counterPrice）
    recItem(goods) {
      return {
        id: goods.goodsId,
        name: goods.name,
        picUrl: goods.picUrl,
        retailPrice: goods.retailPrice,
        counterPrice: goods.counterPrice
      }
    },
    // 打开历史抽屉时实时拉一次会话列表（失败就展示空态，不打扰用户）
    openHist() {
      this.showHist = true
      agentSessions()
        .then(res => {
          // axios 响应结构：res.data 是后端包装体，res.data.data 才是业务数组
          this.sessions = (res.data && res.data.data) || []
        })
        .catch(() => {
          this.sessions = []
        })
    },
    // 切换会话：先中止旧流 → 递增 turnSeq 让旧回调失效 → 换 sessionId → 拉历史
    switchSession(s) {
      this.abortStream()
      this.turnSeq++
      this.sessionId = s.sessionId
      window.localStorage.setItem(STORAGE_KEY, s.sessionId)
      this.showHist = false
      this.restoreHistory(s.sessionId)
    },
    // 拉历史消息并整体替换 messages（含每条的推荐快照）
    restoreHistory(sid) {
      agentHistory({ sessionId: sid })
        .then(res => {
          const data = res.data.data
          const list = data && data.messages ? data.messages : []
          this.messages = list.map(m => ({
            id: m.id,
            role: m.role,
            content: m.content || '',
            // 历史里的推荐也按上限 4 截断（老数据可能多于 4 条）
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
    // 本地系统提示（灰胶囊）：用于登录拦截、错误说明，不落库
    pushSystem(content) {
      this.messages.push({ role: 'system', content, recommendations: [] })
    },
    // 统一取出错误体：流式错误把 errno/errmsg 挂在 Error 上；axios 错误在 response.data
    errorBody(e) {
      if (!e) return {}
      return e.data || (e.response && e.response.data) || (e.errno !== undefined ? e : {})
    },
    // 506 = 会话号失效（被清空/服务端重启后丢失），是唯一值得「自动换新会话」的错误
    isStaleSession(e) {
      return this.errorBody(e).errno === 506
    },
    // errno → 人话。顺序很重要：先判业务码，再判超时，最后才是通用网络错误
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

    /**
     * 发送一条消息 —— 全链路前端起点。
     * 步骤：前置校验 → 落用户气泡 + AI 占位气泡 → 建流 → delta 追加 → done 覆盖 → 异常分支
     */
    async send() {
      const text = this.inputText.trim()
      // 空串或上一轮未结束：直接 return（sending 期间按钮也是禁用的）
      if (!text || this.sending) return

      // 未登录：不发请求，直接给出准确引导（避免 501 被误报成服务故障）
      if (!isLoggedIn()) {
        this.pushSystem('你还没有登录，请先登录后就能和导购对话啦～（点底部「我的」进入登录，输入内容已保留）')
        this.scrollToBottom()
        return
      }

      this.inputText = ''
      this.messages.push({ role: 'user', content: text, recommendations: [] })
      // 流式占位气泡：delta 逐字追加；取数组里的响应式代理而非 push 前的原始对象
      // （Vue2 对 push 进去的对象做响应式包装，直接改原对象不会触发视图更新）
      this.messages.push({ role: 'assistant', content: '', recommendations: [] })
      const live = this.messages[this.messages.length - 1]
      const turn = ++this.turnSeq // 本轮编号，回调里用它判断「我还是不是当前轮」
      this.scrollToBottom()
      this.sending = true
      let streamed = false // 是否已经收到过 token，决定失败时走「提示」还是「兜底」
      // 每次发送独立的取消句柄：切会话/新会话/组件卸载时中止本次流
      const ctrl = typeof AbortController !== 'undefined' ? new AbortController() : null
      this.streamAbort = ctrl
      try {
        try {
          const res = await agentChatStream({ sessionId: this.sessionId, query: text }, token => {
            // 旧轮次的迟到回调直接丢弃（切会话/新会话后 turnSeq 已经变了）
            if (turn !== this.turnSeq) return
            streamed = true
            live.content += token
            this.scrollToBottom()
          }, { signal: ctrl ? ctrl.signal : undefined })
          if (turn !== this.turnSeq) return
          const data = (res && res.data) || {}
          // 后端可能新建了会话（首轮 sessionId 为空 / 原会话失效）：立刻落地，后续复用
          if (data.sessionId) {
            this.sessionId = data.sessionId
            window.localStorage.setItem(STORAGE_KEY, data.sessionId)
          }
          // 以 final 全量文本为准覆盖流式片段（上游瞬时错误重试可能产生重复 delta）
          live.content = data.reply || live.content || '抱歉，我暂时没能组织好语言，请再问我一次～'
          live.recommendations = (data.recommendations || []).slice(0, MAX_RECOMMENDATIONS)
        } catch (e) {
          // 主动取消（切会话/新会话/卸载）：不提示错误，也不走同步兜底
          if (e && e.cancelled) return
          // 旧轮次的异常同样丢弃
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
      } finally {
        // 只清自己的句柄，避免把后来者（新一次发送）的 controller 置空
        if (this.streamAbort === ctrl) this.streamAbort = null
        // 只有「自己仍是当前轮」才解锁发送状态
        if (turn === this.turnSeq) {
          this.sending = false
        }
        this.scrollToBottom()
      }
    },

    // 旧同步接口兜底（流式不可用时）：保留失效会话自动换新重试
    async sendLegacy(text) {
      // 最多两次：第一次可能因 506 失败，换新会话后第二次重试
      for (let attempt = 0; attempt < 2; attempt++) {
        try {
          const res = await agentChat({ sessionId: this.sessionId, query: text })
          const data = (res && res.data && res.data.data) || {}
          if (data.sessionId) {
            this.sessionId = data.sessionId
            window.localStorage.setItem(STORAGE_KEY, data.sessionId)
          }
          // 同步接口没有占位气泡，直接 push 一条完整 assistant 消息
          this.messages.push({
            role: 'assistant',
            content: data.reply || '抱歉，我暂时没能组织好语言，请再问我一次～',
            recommendations: (data.recommendations || []).slice(0, MAX_RECOMMENDATIONS)
          })
          break
        } catch (e) {
          // 只有「首轮 + 会话失效」才值得重试一次；其余错误直接提示
          if (attempt === 0 && this.isStaleSession(e)) {
            window.localStorage.removeItem(STORAGE_KEY)
            this.sessionId = ''
            continue
          }
          this.pushSystem(this.errorMessage(e))
          // 2026-12-03：非 506 的失败不再重试。原先缺 break，会把同一个 query 再发一遍、
          // 再报一次相同的错（用户会看到两条一样的系统提示、后端收到两次请求）。
          break
        }
      }
    },

    // 新会话：本地清空 + 通知后端结束旧会话（清空失败静默，不阻断用户）
    async newSession() {
      this.abortStream()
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

    // 点推荐卡：先埋点（只上报 recommendationId），再收起面板，最后跳详情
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
      // params.itemId 转字符串：路由参数统一按 string 处理
      this.$router.push({ name: 'detail', params: { itemId: String(goods.goodsId) } })
    }
  },
  components: {
    GoodsCard
  }
}
</script>

<style lang="scss" scoped>
// 阶段2D-3：同色相渐变（浅→深），气泡/输入/抽屉全部走 tokens
$agent-color: var(--brand);
$agent-color-light: #E4574F;
$agent-color-deep: var(--brand-deep);

/* ---------- 悬浮球：固定右下角，圆底 + 气泡图标 + "AI" 文案 ---------- */
.agent-fab {
  position: fixed;
  right: 14px;
  bottom: 70px; /* 抬高 70px，避免压住底部 Tabbar */
  z-index: 2100;
  width: 52px;
  height: 52px;
  border-radius: 50%;
  background: $agent-color;
  box-shadow: 0 6px 16px rgba(217, 58, 58, 0.35);
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  color: #fff;
  cursor: pointer;
  user-select: none;
  -webkit-tap-highlight-color: transparent; /* 关掉安卓点击高亮方块 */
  &:active {
    transform: scale(0.94); /* 点按反馈 */
  }
}
.agent-fab-icon {
  width: 22px;
  height: 22px;
  circle {
    fill: var(--brand); /* 三个小圆点用品牌色，形成「白气泡 + 红点」的对话图标 */
  }
}
.agent-fab-text {
  font-size: 11px;
  font-weight: 700;
  line-height: 1;
  margin-top: 1px;
  letter-spacing: 0.5px;
}

/* ---------- 面板遮罩与过渡 ---------- */
.agent-mask {
  position: fixed;
  inset: 0;
  z-index: 2190; /* 比面板低 10，点击遮罩即关闭 */
  background: rgba(0, 0, 0, 0.38);
}
.agent-fade-enter-active,
.agent-fade-leave-active {
  transition: opacity 0.22s ease-out;
}
.agent-fade-enter-from,
.agent-fade-leave-to {
  opacity: 0;
}

/* ---------- 聊天面板：全屏 flex 列（头 / 消息区 / 输入区） ---------- */
.agent-panel {
  position: fixed;
  inset: 0;
  z-index: 2200;
  display: flex;
  flex-direction: column;
  background: var(--bg);
  overflow: hidden;
}
.agent-up-enter-active,
.agent-up-leave-active {
  transition: transform 0.24s cubic-bezier(0.22, 0.61, 0.36, 1);
}
.agent-up-enter-from,
.agent-up-leave-to {
  transform: translateY(100%); /* 从底部整屏推上来 */
}

/* 头部：品牌渐变条，高度固定 50px（flex:0 0 auto 不参与伸缩） */
.agent-header {
  flex: 0 0 auto;
  height: 50px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 12px 0 16px;
  background: linear-gradient(135deg, $agent-color-light 0%, $agent-color-deep 100%);
  color: #fff;
  box-shadow: 0 1px 6px rgba(0, 0, 0, 0.08);
  box-sizing: border-box;
}
.agent-title {
  font-size: 17px;
  font-weight: 600;
}
.agent-header-actions {
  display: flex;
  align-items: center;
}
.agent-btn {
  border: 1px solid rgba(255, 255, 255, 0.75);
  background: transparent;
  color: #fff;
  font-size: 13px;
  padding: 4px 10px;
  border-radius: var(--radius-pill);
  margin-right: 8px;
  line-height: 1.2;
}
.agent-close {
  border: none;
  background: transparent;
  color: #fff;
  width: 28px;
  height: 28px;
  padding: 4px;
  svg {
    width: 100%;
    height: 100%;
    display: block;
  }
}

/* 消息区：flex:1 吃掉剩余高度并自己滚动（页面本身不滚，避免和面板抢手势） */
.agent-messages {
  flex: 1 1 auto;
  overflow-y: auto;
  -webkit-overflow-scrolling: touch; /* iOS 惯性滚动 */
  padding: 14px 12px 18px;
  box-sizing: border-box;
}
.agent-msg-row {
  margin-bottom: 16px;
}
.agent-msg-row.is-user {
  display: flex;
  justify-content: flex-end; /* 用户消息靠右 */
}
.agent-msg-row.is-assistant {
  display: flex;
  flex-direction: column;
  align-items: flex-start; /* AI 消息靠左，且气泡与推荐卡纵向排列 */
}
.agent-msg-row.is-system {
  display: flex;
  justify-content: center; /* 系统提示居中 */
}

/* 系统提示：浅灰胶囊，max-width 80% 防止长文案铺满 */
.agent-system {
  font-size: 12px;
  color: var(--text-3);
  background: rgba(31, 35, 41, 0.04);
  padding: 5px 12px;
  border-radius: var(--radius-pill);
  max-width: 80%;
  text-align: center;
  line-height: 1.5;
}

/* 气泡：pre-wrap 保留模型输出里的换行；break-word 防止长英文/URL 撑破 */
.agent-bubble {
  max-width: 78%;
  font-size: 14px;
  line-height: 1.6;
  padding: 9px 13px;
  border-radius: 14px;
  word-break: break-word;
  white-space: pre-wrap;
  box-sizing: border-box;
}
.agent-bubble-user {
  background: $agent-color;
  color: #fff;
  border-bottom-right-radius: 4px; /* 小尖角指向说话人 */
}
.agent-bubble-assistant {
  background: var(--card);
  color: var(--text-1);
  border-bottom-left-radius: 4px;
  box-shadow: var(--shadow-1);
}
/* 「思考中…」闪烁：只改透明度，比重绘光标便宜 */
.agent-typing {
  color: var(--text-3);
  animation: agent-typing-blink 1.2s ease-in-out infinite;
}
@keyframes agent-typing-blink {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.35; }
}

/* 推荐卡复用共用 goods-card：双列网格，最多 4 条正好两行 */
.agent-recs {
  margin-top: 8px;
  width: 100%;
  max-width: 86%;
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}

/* 输入区：底部安全区内边距（全面屏 iPhone 的 home 条） */
.agent-input-bar {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  padding: 8px 10px;
  padding-bottom: calc(8px + constant(safe-area-inset-bottom)); /* iOS 11 兼容写法 */
  padding-bottom: calc(8px + env(safe-area-inset-bottom));
  background: var(--card);
  border-top: 1px solid var(--line);
  box-sizing: border-box;
}
.agent-input {
  flex: 1 1 auto;
  min-width: 0;
  height: 38px;
  border: 1px solid transparent;
  border-radius: var(--radius-pill);
  background: var(--bg);
  padding: 0 14px;
  font-size: 14px;
  outline: none;
  box-sizing: border-box;
  &:focus {
    border-color: $agent-color; /* 聚焦才出现品牌色描边，平时保持极简 */
    background: var(--card);
  }
}
.agent-send {
  flex: 0 0 auto;
  margin-left: 8px;
  height: 38px;
  padding: 0 16px;
  border: none;
  border-radius: var(--radius-pill);
  background: $agent-color;
  color: #fff;
  font-size: 14px;
  line-height: 38px;
  &:disabled {
    opacity: 0.6; /* sending 期间置灰 */
  }
}

/* ---------- 历史会话侧栏（自绘固定层，不依赖 Vant Popup） ---------- */
.agent-hist-mask {
  position: fixed;
  inset: 0;
  z-index: 2290; /* 高于聊天面板 2200 */
  background: rgba(0, 0, 0, 0.38);
}
.agent-slide-right-enter-active,
.agent-slide-right-leave-active {
  transition: transform 0.24s ease-out;
}
.agent-slide-right-enter-from,
.agent-slide-right-leave-to {
  transform: translateX(100%); /* 从右侧滑入 */
}
.agent-hist {
  position: fixed;
  top: 0;
  right: 0;
  bottom: 0;
  width: 78%; /* 留 22% 露出背景，暗示「可点遮罩关闭」 */
  z-index: 2300;
  display: flex;
  flex-direction: column;
  background: var(--bg);
  border-radius: 16px 0 0 16px;
  box-shadow: var(--shadow-2);
  overflow: hidden;
}
.agent-hist_head {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 14px 16px;
  background: var(--card);
  font-size: 16px;
  font-weight: 600;
  color: var(--text-1);
}
.agent-hist_close {
  border: none;
  background: transparent;
  color: var(--text-3);
  width: 24px;
  height: 24px;
  padding: 2px;
  svg {
    width: 100%;
    height: 100%;
    display: block;
  }
}
.agent-hist_list {
  flex: 1 1 auto;
  overflow-y: auto;
  padding: 12px;
}
.agent-hist_empty {
  padding: 40px 0;
  text-align: center;
  font-size: 13px;
  color: var(--text-3);
}
/* 会话项：卡片式，当前会话用品牌浅底高亮 */
.agent-hist_item {
  background: var(--card);
  border-radius: var(--radius-card);
  box-shadow: var(--shadow-1);
  padding: 12px;
  margin-bottom: 8px;
  cursor: pointer;
  &:active {
    opacity: 0.85;
  }
  &.is-active {
    background: var(--brand-soft);
  }
}
.agent-hist_title {
  font-size: 14px;
  font-weight: 600;
  color: var(--text-1);
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis; /* 标题单行省略 */
}
.agent-hist_meta {
  margin-top: 4px;
  font-size: 12px;
  color: var(--text-3);
  font-variant-numeric: tabular-nums; /* 数字等宽，时间/轮次对齐 */
}
</style>
