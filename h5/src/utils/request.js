/**
 * h5/src/utils/request.js —— 全站 axios 实例（智能导购的同步接口也走这里）
 *
 * 在全链路里的位置：api/agent.js 的 agentChat / agentSessions / agentHistory /
 * agentClear / agentClick 都复用这个实例，因此「认证头」和「错误提示」在这里统一处理，
 * 业务层不需要也不应该再关心。
 *
 * 两个关键约定：
 *   1) 请求头 X-Leomall-Token = localStorage 里的 Authorization（登录页写入）；
 *   2) 标记 silentError 的请求（智能导购全部属于此类）不弹全局 Toast/跳登录页，
 *      错误交给调用方按 errno 自行翻译 —— 否则 501/506/超时会被误报成「登录连接超时」。
 */
import axios from 'axios'
import { showDialog, showFailToast } from 'vant';
// 501 / HTTP 401 的收尾动作统一交给 login-state：清 token + 只跳一次 + 带原路径
import { redirectToLogin } from '@/utils/login-state';

// create an axios instance
const service = axios.create({
  // api 的 base_url（.env.* 被 gitignore，兜底保证新克隆可跑）
  // 与后端 @RequestMapping("/leomall/wx/...") 的网关前缀保持一致
  baseURL: import.meta.env.VITE_BASE_API || '/leomall/wx',
  // request timeout（原 5s 对冷启动/秒杀接口偏紧，容易误报超时）
  timeout: 15000
})

// 请求拦截器：统一带上登录令牌
service.interceptors.request.use(
  config => {
    // 允许调用方显式覆盖（流式接口虽然是手写 fetch，但其它场景偶尔需要换 token）
    if (!config.headers['X-Leomall-Token']) {
      config.headers['X-Leomall-Token'] = `${window.localStorage.getItem(
        'Authorization'
      ) || ''}`;
    }
    return config;
  },
  err => Promise.reject(err)
)

/**
 * 把 axios 的传输层错误翻译成用户能看懂的提示。
 *
 * 原实现对所有失败一律弹「登录连接超时」，把超时 / 断网 / 后端未启动 / 4xx / 5xx /
 * 跨域被拦 全部混在一条文案里，既误导用户也让排查无从下手（本次「登录连接超时」
 * 的真实原因就是生产环境把 VITE_BASE_API 写死成 http://localhost:8080 引发的跨域失败）。
 */
function describeRequestError(error) {
  // 1) 传输层超时：axios 自己的超时、系统 ETIMEDOUT，或消息里带 timeout 字样
  if (error && (error.code === 'ECONNABORTED' || error.code === 'ETIMEDOUT' || /timeout/i.test(error.message || ''))) {
    return '请求超时，请检查网络后重试'
  }
  if (!error || !error.response) {
    // 请求根本没到服务端：断网、后端未启动、端口不对，或跨域被浏览器拦下
    return '无法连接服务器，请确认后端已启动且接口地址可达（跨域访问还需后端 CORS 放行）'
  }
  // 2) 有响应但状态码异常：按 HTTP 语义逐档给提示
  const status = error.response.status
  if (status === 401) return '登录状态已失效，请重新登录'
  if (status === 403) return '请求被拒绝：来源校验或权限不足'
  if (status === 404) return '接口不存在，请检查接口地址配置'
  if (status >= 500) return '服务器异常，请稍后重试'
  return `请求失败（HTTP ${status}）`
}

// response interceptor
service.interceptors.response.use(
  response => {
    const res = response.data

    // 标记为 silentError 的请求（如智能导购）自行负责错误提示：
    // 不弹全局 Toast/跳转，且保留完整 response 供调用方读取 errno/errmsg。
    // 注意这里是「reject 整个 response」，调用方从 e.response.data 里取 errno。
    if (res.errno !== 0 && response.config && response.config.silentError) {
      return Promise.reject(response)
    }

    // 以下是全局业务码处理：智能导购永远不会走到这里（上面已提前 return）
    if (res.errno === 501) {
      // 501 = 后端要求登录。三件事必须一起做，缺一个就会"反复弹登录"：
      //   ① 清掉本地 token —— 过期/伪造的 token 留着，守卫会继续放行、接口继续 501；
      //   ② 只跳一次 —— 一个页面并发多个需登录接口会连续返回 501；
      //   ③ 带上当前 hash 路径 —— 登录后才能回到用户本来在看的页面。
      redirectToLogin()
      return Promise.reject('error')
    } else if (res.errno === 502) {
        showFailToast('网站内部错误，请联系网站维护人员')
      return Promise.reject('error')
    } if (res.errno === 401) {
      showFailToast('参数不对');
      return Promise.reject('error')
    } if (res.errno === 402) {
      showFailToast('参数值不对');
      return Promise.reject('error')
    } else if (res.errno !== 0) {
      // 非5xx的错误属于业务错误，留给具体页面处理
      return Promise.reject(response)
    } else {
      // errno === 0：把整个 response 交回去（业务层习惯用 res.data.data 取值）
      return response
    }
  }, error => {
    // 标记为 silentError 的请求不弹全局弹窗，交给调用方给出准确提示
    if (error.config && error.config.silentError) {
      return Promise.reject(error)
    }
    console.log('err' + error)// for debug
    // HTTP 401 是「凭证无效」的唯一强信号：清 token + 统一送回来登录页。
    // 改造前只弹一个"登录状态已失效"的对话框，用户点确定后仍停在原页面反复失败。
    if (error.response && error.response.status === 401) {
      redirectToLogin('登录状态已失效，请重新登录')
      return Promise.reject(error)
    }
    // 统一弹窗：标题固定「提示」，正文由 describeRequestError 翻译
    showDialog({
      title: '提示',
      message: describeRequestError(error)
    });
    return Promise.reject(error)
  })

export default service
