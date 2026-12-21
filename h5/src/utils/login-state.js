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

/**
 * 解析 JWT payload（仅用于前端读取 exp，不做验签；签名/吊销仍由服务端校验）。
 * 畸形 token / 非三段式 / 非法 base64 返回 null。
 */
function parseJwtPayload(token) {
  const parts = String(token || '').split('.');
  if (parts.length !== 3) return null;
  try {
    const base64 = parts[1].replace(/-/g, '+').replace(/_/g, '/');
    const padded = base64 + '='.repeat((4 - (base64.length % 4)) % 4);
    const binary = window.atob(padded);
    // payload 可能含 UTF-8 字符，先按字节还原再转百分比编码
    const json = decodeURIComponent(
      Array.prototype.map
        .call(binary, ch => '%' + ('00' + ch.charCodeAt(0).toString(16)).slice(-2))
        .join('')
    );
    return JSON.parse(json);
  } catch (e) {
    return null;
  }
}

/**
 * 是否持有「未过期」的 token。
 * 后端 JWT 有效期为 2 小时（JwtHelper.createToken），localStorage 不会自动过期：
 * 若只判存在性，过期 token 会让路由守卫误放行；首页 /home/index 是公开接口
 * （过期 token 被 @LoginUser 解析为 null 仍返回 errno=0），于是表现为
 * 「首次输入 URL 直接进首页，点购物车/我的等需要登录的接口才被 501 弹回登录页」。
 * 发现了过期/畸形 token 时顺手清掉，避免反复携带无效凭证。
 * 注意：这里只做前端体验层拦截（不验签名），真正的鉴权仍在服务端 @LoginUser。
 */
export function isLoggedIn() {
  const token = window.localStorage.getItem(TOKEN_KEY);
  if (!token) return false;
  const payload = parseJwtPayload(token);
  const exp = payload && typeof payload.exp === 'number' ? payload.exp : 0;
  if (!exp || exp * 1000 <= Date.now()) {
    clearAuth();
    return false;
  }
  return true;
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
