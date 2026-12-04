<!--
  tabbar-user-module.vue —— 「我的」页里的功能模块（收藏 / 地址 / 服务中心 / AI 导购）

  在「智能导购全链路」里的位置：第 2 个入口。
  这里本身不发任何网络请求，只做一件事：向 window 派发自定义事件 'leomall:agent-open'，
  由常驻的全局组件 AgentChat（挂在 App.vue，跨路由不销毁）监听到后把面板打开。
  用全局事件而不是 props/event bus，是因为两者没有父子关系，事件是解耦成本最低的方式。
-->
<template>
  <div class="user_module">
    <!-- 通用功能卡：三项都用 van-cell + 具名图标插槽，to 直接走路由跳转 -->
    <div class="um_card">
      <van-cell title="我的收藏" to="/user/collect" is-link>
        <template #icon>
          <svg class="um_icon" viewBox="0 0 24 24" xmlns="http://www.w3.org/2000/svg">
            <path d="M12 4l2.35 4.76 5.25.76-3.8 3.7.9 5.24L12 16l-4.7 2.46.9-5.24-3.8-3.7 5.25-.76z" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"/>
          </svg>
        </template>
      </van-cell>
      <van-cell title="收货地址" to="/user/address" is-link>
        <template #icon>
          <svg class="um_icon" viewBox="0 0 24 24" xmlns="http://www.w3.org/2000/svg">
            <path d="M12 2.5c-3.6 0-6.5 2.9-6.5 6.5 0 4.6 5.4 11.3 6.1 12.1a.55.55 0 0 0 .8 0c.7-.8 6.1-7.5 6.1-12.1 0-3.6-2.9-6.5-6.5-6.5z" fill="none" stroke="currentColor" stroke-width="1.8"/>
            <circle cx="12" cy="9" r="2.4" fill="none" stroke="currentColor" stroke-width="1.8"/>
          </svg>
        </template>
      </van-cell>
      <van-cell title="服务中心" to="/user/server" is-link>
        <template #icon>
          <svg class="um_icon" viewBox="0 0 24 24" xmlns="http://www.w3.org/2000/svg">
            <path d="M4 13a8 8 0 0 1 16 0" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/>
            <rect x="3" y="13" width="4" height="6" rx="2" fill="none" stroke="currentColor" stroke-width="1.8"/>
            <rect x="17" y="13" width="4" height="6" rx="2" fill="none" stroke="currentColor" stroke-width="1.8"/>
          </svg>
        </template>
      </van-cell>
    </div>

    <!-- AI 导购入口：品牌浅底卡，点击唤起全局 AgentChat（整卡可点，@click 绑在容器上） -->
    <div class="ai_entry" @click="openAgent">
      <!-- 对话气泡图标：纯内联 SVG，避免额外图片请求 -->
      <svg class="ai_entry_icon" viewBox="0 0 24 24" xmlns="http://www.w3.org/2000/svg">
        <path d="M12 3C6.6 3 2 6.7 2 11.2c0 2.3 1.2 4.3 3.1 5.7L4.4 21l4.2-1.9c1.1.3 2.2.5 3.4.5 5.4 0 10-3.7 10-8.4S17.4 3 12 3z" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"/>
        <circle cx="8" cy="11.2" r="1.1" fill="currentColor"/>
        <circle cx="12" cy="11.2" r="1.1" fill="currentColor"/>
        <circle cx="16" cy="11.2" r="1.1" fill="currentColor"/>
      </svg>
      <div class="ai_entry_body">
        <div class="ai_entry_title">AI 导购</div>
        <div class="ai_entry_desc">说出预算和喜好，帮你挑好物</div>
      </div>
      <svg class="ai_entry_arrow" viewBox="0 0 24 24" xmlns="http://www.w3.org/2000/svg">
        <path d="M9 5l7 7-7 7" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>
      </svg>
    </div>
  </div>
</template>

<script>
// 阶段2D-3：service 圆角卡 + 品牌红 SVG 图标 + AI 导购浅底入口
import { Cell } from 'vant';

export default {
  name: 'user-module',
  methods: {
    // 只派发事件、不做跳转：面板是 App.vue 里的常驻组件，由它自己负责显示
    openAgent() {
      // CustomEvent 不携带 payload，AgentChat 侧只关心「有人点了入口」
      window.dispatchEvent(new CustomEvent('leomall:agent-open'));
    }
  },
  components: {
    // 按需注册 Vant Cell（[Cell.name] 即 'van-cell'），减小打包体积
    [Cell.name]: Cell
  }
};
</script>

<style scoped lang="scss">
/* 功能卡容器：统一圆角 + 卡片投影 + overflow:hidden 让子项直角被裁掉 */
.um_card {
  margin: 12px;
  background: var(--card);
  border-radius: var(--radius-card);
  box-shadow: var(--shadow-1);
  overflow: hidden;
}
/* 列表左侧图标：18px，颜色取品牌色 CSS 变量 */
.um_icon {
  width: 18px;
  height: 18px;
  margin-right: 8px;
  color: var(--brand);
}

/* AI 导购入口：浅品牌底色 + 横向 flex 布局（图标 | 文案 | 箭头） */
.ai_entry {
  margin: 12px;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 12px;
  background: var(--brand-soft);
  border-radius: var(--radius-card);
  cursor: pointer;
  /* 移动端点按反馈：不做水波纹，只下沉透明度，成本最低 */
  &:active {
    opacity: 0.85;
  }
}
/* flex: 0 0 auto —— 图标/箭头不参与伸缩，保证尺寸稳定 */
.ai_entry_icon {
  flex: 0 0 auto;
  width: 26px;
  height: 26px;
  color: var(--brand);
}
/* flex: 1 1 auto + min-width: 0 —— 文案区吃掉剩余宽度，且超长文本能省略而不撑破布局 */
.ai_entry_body {
  flex: 1 1 auto;
  min-width: 0;
}
.ai_entry_title {
  font-size: 14px;
  font-weight: 600;
  color: var(--text-1);
}
.ai_entry_desc {
  margin-top: 2px;
  font-size: 12px;
  color: var(--text-2);
}
.ai_entry_arrow {
  flex: 0 0 auto;
  width: 16px;
  height: 16px;
  color: var(--text-3);
}
</style>
