import { createRouter, createWebHashHistory } from 'vue-router';
import { isAuthPath, isLoggedIn } from '@/utils/login-state';

import home from './home';
import items from './items';
import user from './user';
import order from './order';
import login from './login';
import store from '../store/index';

const RouterModel = createRouter({
  history: createWebHashHistory(),
  routes: [...home, ...items, ...user, ...order, ...login]
});

/**
 * 全站准入策略：默认拒绝（deny by default）。
 *
 * 规则只有一条：除认证页（/login 及其子路径）外，任何页面都要求登录。
 *
 * 为什么用白名单而不是给每条路由打 meta.login：
 *   改造前是"按需标记"，30+ 条路由里漏标了 10 条（/order/checkout、/user/order/list/... 等），
 *   只能靠接口返回 501 兜底，表现为「页面先渲染 → 用户填完表单 → 点提交才被弹去登录」，输入全丢。
 *   默认拒绝之后，新增路由天然受保护，只有认证页需要显式开口，漏标风险消失。
 *
 * 边界：这里只判断 token 是否存在，不校验有效性——真正的鉴权在服务端 @LoginUser。
 * 无效 token 由 utils/request.js 的 501 / HTTP 401 分支统一清理并送回来登录页。
 */
RouterModel.beforeEach((to, from, next) => {
  // 1) 认证页永远放行，否则登录页会被自己的守卫拦成死循环
  if (isAuthPath(to.path)) {
    applyHeader(to);
    next();
    return;
  }

  // 2) 未登录：一律去登录页，并带上原目标（fullPath 含 query、含动态参数），
  //    登录成功后由 login.vue 的 routerRedirect 原路返回
  if (!isLoggedIn()) {
    next({ name: 'login', query: { redirect: to.fullPath } });
    return; // 提前 return：被中止的导航连组件都不会创建，也就不该改顶部导航状态
  }

  // 3) 已登录：放行
  applyHeader(to);
  next();
});

/**
 * 顶部导航（v-header）状态。
 * showHeader 与 title 必须分开判断：改造前把两者合并成「meta 非空 && showHeader 已定义」，
 * 于是只写了 title 没写 showHeader 的路由（如 /items/seckill 的「限时秒杀」）标题会被重置成空串。
 */
function applyHeader(to) {
  const meta = to.meta || {};
  store.commit('CHANGE_HEADER', {
    showHeader: meta.showHeader === undefined ? true : meta.showHeader,
    title: meta.title || ''
  });
}

export default RouterModel;
