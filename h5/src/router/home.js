const Tabbar = () => import('@/components/Tabbar/');

export default [
  {
    path: '/',
    name: 'home',
    components: {
      default: () => import('@/views/home/tabbar-home'),
      tabbar: Tabbar
    },
    meta: {
      keepAlive: true,
      showHeader:false
    },
  },
  {
    path: '/:pathMatch(.*)*',
    // 兜底：未知路径回首页。redirect 支持传函数，dev 环境补一条告警——
    // 否则拼错的路由会被静默吞掉，排查时容易误判成"页面没生效"。
    redirect: to => {
      if (import.meta.env.DEV) {
        console.warn(`[router] 未匹配的路径 ${to.fullPath}，已重定向到首页`);
      }
      return { name: 'home' };
    }
  }
];
