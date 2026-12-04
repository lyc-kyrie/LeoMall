/**
 * h5/src/api/agent.js —— 智能导购的前端 HTTP/SSE 访问层
 *
 * 在全链路里的位置：H5 组件（AgentChat/index.vue）只调用这里的方法，
 * 不直接关心 URL、认证头、超时与 SSE 解析细节。
 *
 * 对外提供 6 个能力：
 *   1. agentChat        同步对话（流式不可用时的兜底通道）
 *   2. agentChatStream  流式对话（SSE，逐 token 回调）
 *   3. agentSessions    会话列表
 *   4. agentHistory     某个会话的历史消息
 *   5. agentClear       清空 / 结束会话
 *   6. agentClick       推荐商品点击埋点
 *
 * 注意：这里的 `/agent/...` 是相对路径，真正的前缀由 request.js 的 baseURL
 * 或流式函数手写的 `VITE_BASE_API || '/leomall/wx'` 补上，最终落到
 * Spring Boot 的 `@RequestMapping("/leomall/wx/agent")`。
 */
import request from '@/utils/request'

// 智能导购接口统一标记 silentError：由 AgentChat 组件按 errno 给出准确提示，
// 避免 501/506/超时被全局拦截器当成「登录连接超时」或统一显示「连不上服务」。
const silentError = true

// 智能导购 Agent 对话（同步版）：新建/继续会话并获取推荐语与商品卡
// 聊天可能较慢，单独放开 axios 超时，避免默认 5000ms 被截断。
// 这条链路不用 SSE，一次性拿到 data.reply + data.recommendations。
export function agentChat(data) {
  return request({
    url: '/agent/chat',
    method: 'post',
    data,
    timeout: 60000,
    silentError
  })
}

/**
 * 解析一帧 SSE 原文：返回事件名与 data 串。
 *
 * SSE 原文形如：
 *   event:delta\n
 *   data:{"token":"给"}\n
 * 一个「帧」以空行结尾，本函数只负责把 block 里的 event / data 两行读出来。
 *
 * - 多行 data 按 SSE 规范用 \n 连接（原实现直接拼接，遇到多行 JSON 会拼成非法串）；
 * - 以 `:` 开头的行是注释/心跳（nginx 常用 `:\n\n` 保活），直接忽略。
 */
function parseSseFrame(block) {
  let event = 'message' // 未写 event: 时按 SSE 规范默认成 message
  let data = ''
  for (const line of block.split('\n')) {
    if (line.startsWith(':')) continue
    if (line.startsWith('event:')) {
      // 'event:' 共 6 个字符，切掉后 trim 掉可能存在的空格
      event = line.slice(6).trim()
    } else if (line.startsWith('data:')) {
      // 规范只吃掉冒号后的一个前导空格，其余空白要保留（token 可能以空格开头）
      const piece = line.slice(5).replace(/^ /, '')
      data = data ? data + '\n' + piece : piece
    }
  }
  return { event, data }
}

/**
 * 流式对话（2026-11-25 引入）：SSE 逐 token 回调 onDelta(token)，resolve 完整 {errno, data}。
 *
 * 为什么用 fetch + ReadableStream 而不是浏览器自带的 EventSource：
 *   1) 需要自定义认证头 X-Leomall-Token，而 EventSource 只能 GET、不能带请求头；
 *   2) 需要「取消」与「空闲超时」能力，EventSource 都没有；
 *   3) 需要 POST + JSON body。
 *
 * 与后端的协议（三种事件）：
 *   event: delta  data: {"token":"..."}    → 调 onDelta 逐字追加
 *   event: done   data: ResponseUtil.ok(...) → 整个流结束，返回该 payload
 *   event: error  data: {errno, errmsg}      → 抛错，由组件展示
 *
 * 2026-12-02 修复（读代码时重点看这几条，都是踩过的坑）：
 *   1) 支持取消与空闲超时（options.signal / options.idleTimeout，默认 120s 无数据即中止），
 *      避免后端卡住时 sending 永久为 true、切会话后旧请求仍在占用连接；
 *   2) done 收到即刻停读并 cancel，错误分支也走 finally cancel，及时释放 SSE 连接；
 *   3) 兼容 \r\n 帧分隔符（nginx/网关改写换行时原实现一帧都切不出来）；
 *   4) 单帧 JSON 解析失败只跳过该帧，不再整条流失败（已输出半截文字时尤其重要）；
 *   5) HTTP 非 2xx 时尝试解析响应体拿 errno/errmsg，并区分「取消」与「超时」错误类型。
 *
 * @param {Object}   data              请求体 {sessionId, query}
 * @param {Function} onDelta           收到 token 的回调（参数是字符串片段）
 * @param {Object}   options           {signal: AbortSignal, idleTimeout: 毫秒}
 * @returns {Promise<Object>}          done 事件的完整 payload
 */
export async function agentChatStream(data, onDelta, options = {}) {
  // 与 request.js 的 baseURL 保持同一套约定：优先环境变量，其次网关默认前缀
  const base = import.meta.env.VITE_BASE_API || '/leomall/wx'
  const externalSignal = options.signal || null
  const idleTimeoutMs = options.idleTimeout === undefined ? 120000 : options.idleTimeout
  // AbortController 在极老的 WebView 里可能不存在：此时退化为无取消/无超时，保证仍能走同步接口兜底
  const ctrl = typeof AbortController !== 'undefined' ? new AbortController() : null
  let timer = null
  let timedOut = false // 区分「谁触发的 abort」：超时 vs 用户主动取消

  // 外部 signal（组件切会话/卸载时给的）——桥接到内部 ctrl 上
  const onOuterAbort = () => {
    if (ctrl) ctrl.abort()
  }
  if (ctrl && externalSignal) {
    if (externalSignal.aborted) {
      // 调用方传进来时就已经是取消状态，直接中止，不用等事件
      ctrl.abort()
    } else if (typeof externalSignal.addEventListener === 'function') {
      externalSignal.addEventListener('abort', onOuterAbort)
    }
  }
  // 每次收到数据就重置，衡量的是「无数据时长」而不是总时长：正常的长回答不会被误杀
  const armIdleTimer = () => {
    if (!ctrl || !idleTimeoutMs) return
    clearTimeout(timer)
    timer = setTimeout(() => {
      timedOut = true
      ctrl.abort()
    }, idleTimeoutMs)
  }
  // 统一清理：定时器 + 外部 signal 的监听器（否则监听器会随组件反复发送而泄漏）
  const release = () => {
    clearTimeout(timer)
    timer = null
    if (ctrl && externalSignal && typeof externalSignal.removeEventListener === 'function') {
      externalSignal.removeEventListener('abort', onOuterAbort)
    }
  }
  // fetch/read 被 abort 时抛的是 AbortError；翻译成调用方可识别的语义
  const normalizeError = e => {
    if (timedOut) {
      const err = new Error('stream idle timeout')
      err.code = 'ECONNABORTED' // 与 axios 超时保持同一 code，组件侧判断逻辑可以复用
      err.timeout = true
      return err
    }
    if (e && e.name === 'AbortError') {
      const err = new Error('stream aborted')
      err.cancelled = true // 组件据此「不报错、不兜底」，安静收尾
      return err
    }
    return e
  }

  let reader = null
  try {
    // 首包前的等待也要受超时保护（连接建立/排队阶段卡住同样会一直 sending）
    armIdleTimer()
    const res = await fetch(base + '/agent/chat/stream', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        // 认证头：值就是登录页写入 localStorage 的 Authorization
        'X-Leomall-Token': window.localStorage.getItem('Authorization') || ''
      },
      body: JSON.stringify(data),
      // 没有 AbortController 时不要传 signal，否则老环境会报错
      ...(ctrl ? { signal: ctrl.signal } : {})
    })
    if (!res.ok || !res.body) {
      const err = new Error('stream unavailable')
      err.httpStatus = res.status
      // 网关/容器层的错误体通常还是 {errno, errmsg}，解析出来 UI 才能给出准确提示
      try {
        const text = await res.text()
        const body = text ? JSON.parse(text) : null
        if (body && body.errno !== undefined) {
          err.errno = body.errno
          err.errmsg = body.errmsg
        }
      } catch (parseErr) {
        // 错误体不是 JSON（如网关 HTML 页），保留 httpStatus 供上层兜底
      }
      throw err
    }
    // ReadableStream 逐块读取，配合 TextDecoder 手动拼 UTF-8（中文可能被切成两块）
    reader = res.body.getReader()
    const decoder = new TextDecoder('utf-8')
    let buf = ''   // 未凑成完整帧的残留文本
    let final = null // done 事件的 payload
    while (!final) {
      const { done, value } = await reader.read()
      if (done) break // 服务端关了连接但没给 done
      armIdleTimer()  // 有数据就重置空闲计时
      buf += decoder.decode(value, { stream: true }) // stream:true 保留半个多字节字符
      // 兼容 CRLF：\r\n 统一成 \n，单独的 \r 也按换行处理（JSON 正文里的换行只会是转义序列）
      buf = buf.replace(/\r\n/g, '\n').replace(/\r/g, '\n')
      let sep
      // 一个 SSE 帧以空行（\n\n）分隔；循环把缓冲区里所有完整帧都消费掉
      while (!final && (sep = buf.indexOf('\n\n')) >= 0) {
        const block = buf.slice(0, sep)
        buf = buf.slice(sep + 2)
        const frame = parseSseFrame(block)
        if (!frame.data) continue // 纯心跳/注释帧
        let payload
        try {
          payload = JSON.parse(frame.data)
        } catch (parseErr) {
          // 单帧坏数据不该中断整条流：打日志后跳过，等待后续帧或 done
          console.warn('[agentChatStream] 跳过无法解析的 SSE 帧', frame.data.slice(0, 200))
          continue
        }
        if (frame.event === 'delta') {
          // delta 只负责「追加」；token 为空串的帧直接忽略，避免界面无意义重渲染
          if (payload && typeof payload.token === 'string' && payload.token) {
            onDelta(payload.token)
          }
        } else if (frame.event === 'done') {
          // 拿到 done 就跳出两层循环，剩下的字节不再读
          final = payload
        } else if (frame.event === 'error') {
          const err = new Error((payload && payload.errmsg) || '智能助手暂时不可用')
          err.errno = payload && payload.errno
          throw err // 由调用方决定提示文案
        }
      }
    }
    // 连接正常关闭但没收到 done：视为协议异常，抛错让组件走兜底
    if (!final) throw new Error('stream ended without result')
    // HTTP 200 但业务码非 0（例如守卫在流开始后才发现问题）：同样按失败处理
    if (final.errno !== 0) {
      const err = new Error(final.errmsg || '智能助手暂时不可用')
      err.errno = final.errno
      throw err
    }
    return final
  } catch (e) {
    throw normalizeError(e)
  } finally {
    release()
    // 出错/提前 done 时主动 cancel，避免连接被挂到服务端超时才释放
    if (reader) {
      try {
        await reader.cancel()
      } catch (cancelErr) {
        // 流已关闭或已中止，忽略
      }
    }
  }
}

// 会话列表（data 为数组）：面板历史抽屉用
export function agentSessions() {
  return request({
    url: '/agent/sessions',
    method: 'get',
    silentError
  })
}

// 某个会话的历史消息（params: {sessionId}）
export function agentHistory(params) {
  return request({
    url: '/agent/history',
    method: 'get',
    params,
    silentError
  })
}

// 清空/结束某个会话（data: {sessionId}）
export function agentClear(data) {
  return request({
    url: '/agent/clear',
    method: 'post',
    data,
    silentError
  })
}

// 推荐商品点击上报：写入 leomall_agent_recommendation.clicked，供后台统计转化率
// data: {recommendationId, goodsId}
export function agentClick(data) {
  return request({
    url: '/agent/click',
    method: 'post',
    data,
    silentError
  })
}
