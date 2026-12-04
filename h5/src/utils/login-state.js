/**
 * utils/login-state.js —— H5 登录态的唯一判定 / 清理 / 跳转入口
 *
 * 为什么单独抽出来：
 *   改造前"是否登录"这件事散落在四处、口径不一：
 *     - router/index.js        用 getLocalStorage('Authorization') 解构；
 *     - detail/index.vue       data() 里直接读 localStorage；
 *     - tabbar-user-order.vue  created 里直接读 localStorage；
 *     - AgentChat/index.vue    send() 里直接读 localStorage。
 *   同一个事实四种写法，将来换存储 key 或在 token 外再加一层（如过期时间）
 *   就要全站扫一遍，漏一处就出现"某页白屏 + 被弹走"。
 *
 * 注意：本文件只负责"前端体验层"的拦截与引导，真正的鉴权在服务端 @LoginUser
 * （无 token / token 无效一律返回 errno 501）。
 */
import { showFailToast } from 'vant';

// 与 login.vue 写入时用的 key 必须一致
const TOKEN_KEY = 'Authorization';
const AUTH_PATH = '/login';

/** 是否持有 token。只判断存在性，不校验有效性（有效性由服务端判定） */
export function isLoggedIn() {
  return !!window.localStorage.getItem(TOKEN_KEY);
}

/** 清掉登录凭证。avatar / nickName 保留，避免"我的"页头像昵称跟着闪空 */
export function clearAuth() {
  window.localStorage.removeItem(TOKEN_KEY);
}

/**
 * 认证页判定：/login 与 /login/xxx 一律放行。
 * 必须排除 query（hash 模式下 '/login?redirect=%2Forder' 也属于登录页），
 * 否则登录页上的接口若返回 501，会再跳一次登录页形成死循环。
 */
export function isAuthPath(path) {
  const p = String(path || '').split('?')[0];
  return p === AUTH_PATH || p.startsWith(`${AUTH_PATH}/`);
}

/** 当前 hash 路径（去掉 #），作为登录后的回跳目标 */
export function currentHashPath() {
  const hash = window.location.hash || '';
  return hash.startsWith('#/') ? hash.slice(1) : '/';
}

// 全站只允许跳一次登录页。并发多个 501 时逐条跳，会连续弹 toast、抢着改 location。
let redirecting = false;

/**
 * 统一「去登录」：清 token → 提示 → 带上当前路径跳登录页。
 * silentError 的请求（智能导购、秒杀抢券）不经过 axios 拦截器，
 * 需要自己在 catch 里调用本函数，才能和全站行为保持一致。
 */
export function redirectToLogin(message = '请登录') {
  clearAuth();
  if (redirecting) return;
  const path = currentHashPath();
  if (isAuthPath(path)) return; // 已经在登录页，不要再跳
  redirecting = true;
  showFailToast(message);
  setTimeout(() => {
    window.location = `#/login?redirect=${encodeURIComponent(path)}`;
    // 解锁放晚一点：跳转后同一批仍在返回的 501 不应再触发第二次跳转
    setTimeout(() => {
      redirecting = false;
    }, 2000);
  }, 1500);
}
