<!--
  App.vue —— 移动端 H5 的根组件（全链路起点之一）

  在「智能导购全链路」里的位置：
    - <agent-chat> 挂在 #app 内、router-view 之外，因此它跨路由常驻，
      无论用户切到首页 / 分类 / 我的，面板实例都只有一份（聊天记录不会随路由切换丢失）；
    - 「我的」页（views/user/tabbar-user-module.vue）通过 window.dispatchEvent('leomall:agent-open')
      唤起床这个常驻组件，组件内部监听该事件后打开面板。
-->
<template>
<div id="app">
  <!-- 顶部导航（全站共用） -->
  <v-header></v-header>

  <!--
    主路由出口：用 v-slot 拿到 Component 后再套 keep-alive，
    只缓存列表页（tabbar-home / tabbar-catalog / search-view / tabbar-user），
    避免来回切 tab 时重复请求接口（商品详情等页面不缓存，保证数据最新）。
  -->
  <router-view v-slot="{ Component }">
    <keep-alive :include="['tabbar-home', 'tabbar-catalog', 'search-view', 'tabbar-user']">
      <component :is="Component" class="view-router" />
    </keep-alive>
  </router-view>

  <!-- 底部 tabbar 的命名视图出口（name="tabbar"） -->
  <router-view name="tabbar"></router-view>

  <!--
    智能导购悬浮球 + 聊天面板（全局单例）。
    放在 router-view 之外是关键设计：路由变化不会销毁它，
    所以「我的」页入口和首页悬浮球共用同一个会话与同一份消息列表。
  -->
  <agent-chat v-if="showAgentChat"></agent-chat>
</div>
</template>

<script>
import header from "@/components/Header";
import AgentChat from '@/components/AgentChat';

export default {
  components:{
    'v-header': header,
    // 注册为全局组件 agent-chat，模板里可直接写 <agent-chat>
    'agent-chat': AgentChat
  },
  computed: {
    // 只在认证页（/login 及其子路径）隐藏智能导购，其余页面一律展示（与登录态无关）。
    // 认证页没有可推荐的商品，点开也只会被拦一句「请先登录」，属于纯干扰。
    // 用 v-if 而不是 v-show：离开登录页时组件重建，
    // created() 会按 localStorage 的 agentSessionId + isLoggedIn() 重新拉回历史，会话不丢。
    showAgentChat() {
      return !/^\/login(\/|$)/.test(this.$route.path);
    }
  }
}
</script>
