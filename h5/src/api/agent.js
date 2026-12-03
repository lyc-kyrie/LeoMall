import request from '@/utils/request'

// 智能导购接口统一标记 silentError：由 AgentChat 组件按 errno 给出准确提示，
// 避免 501/506/超时被全局拦截器当成「登录连接超时」或统一显示「连不上服务」。
const silentError = true

// 智能导购 Agent 对话：新建/继续会话并获取推荐语与商品卡
// 聊天可能较慢，单独放开 axios 超时，避免默认 5000ms 被截断
export function agentChat(data) {
  return request({
    url: '/agent/chat',
    method: 'post',
    data,
    timeout: 60000,
    silentError
  })
}

// 解析一帧 SSE 原文：返回事件名与 data 串。
// 多行 data 按 SSE 规范用 \n 连接（原实现直接拼接，遇到多行 JSON 会拼成非法串）；
// 以 `:` 开头的行是注释/心跳，直接忽略。
function parseSseFrame(block) {
  let event = 'message'
  let data = ''
  for (const line of block.split('\n')) {
    if (line.startsWith(':')) continue
    if (line.startsWith('event:')) {
      event = line.slice(6).trim()
    } else if (line.startsWith('data:')) {
      // 规范只吃掉冒号后的一个前导空格，其余空白要保留（token 可能以空格开头）
      const piece = line.slice(5).replace(/^ /, '')
      data = data ? data + '\n' + piece : piece
    }
  }
  return { event, data }
}

// 流式对话（2026-11-25）：SSE 逐 token 回调 onDelta(token)，resolve 完整 {errno, data}。
// 用 fetch + ReadableStream 而非 EventSource：需要自定义认证头 X-Leomall-Token，
// 且 EventSource 只支持 GET。协议：delta / done / error 三种事件。
//
// 2026-12-02 修复：
//   1) 支持取消与空闲超时（options.signal / options.idleTimeout，默认 120s 无数据即中止），
//      避免后端卡住时 sending 永久为 true、切会话后旧请求仍在占用连接；
//   2) done 收到即刻停读并 cancel，错误分支也走 finally cancel，及时释放 SSE 连接；
//   3) 兼容 \r\n 帧分隔符（nginx/网关改写换行时原实现一帧都切不出来）；
//   4) 单帧 JSON 解析失败只跳过该帧，不再整条流失败（已输出半截文字时尤其重要）；
//   5) HTTP 非 2xx 时尝试解析响应体拿 errno/errmsg，并区分「取消」与「超时」错误类型。
export async function agentChatStream(data, onDelta, options = {}) {
  const base = import.meta.env.VITE_BASE_API || '/leomall/wx'
  const externalSignal = options.signal || null
  const idleTimeoutMs = options.idleTimeout === undefined ? 120000 : options.idleTimeout
  // AbortController 在极老的 WebView 里可能不存在：此时退化为无取消/无超时，保证仍能走同步接口兜底
  const ctrl = typeof AbortController !== 'undefined' ? new AbortController() : null
  let timer = null
  let timedOut = false

  const onOuterAbort = () => {
    if (ctrl) ctrl.abort()
  }
  if (ctrl && externalSignal) {
    if (externalSignal.aborted) {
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
      err.code = 'ECONNABORTED'
      err.timeout = true
      return err
    }
    if (e && e.name === 'AbortError') {
      const err = new Error('stream aborted')
      err.cancelled = true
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
        'X-Leomall-Token': window.localStorage.getItem('Authorization') || ''
      },
      body: JSON.stringify(data),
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
    reader = res.body.getReader()
    const decoder = new TextDecoder('utf-8')
    let buf = ''
    let final = null
    while (!final) {
      const { done, value } = await reader.read()
      if (done) break
      armIdleTimer()
      buf += decoder.decode(value, { stream: true })
      // 兼容 CRLF：\r\n 统一成 \n，单独的 \r 也按换行处理（JSON 正文里的换行只会是转义序列）
      buf = buf.replace(/\r\n/g, '\n').replace(/\r/g, '\n')
      let sep
      while (!final && (sep = buf.indexOf('\n\n')) >= 0) {
        const block = buf.slice(0, sep)
        buf = buf.slice(sep + 2)
        const frame = parseSseFrame(block)
        if (!frame.data) continue
        let payload
        try {
          payload = JSON.parse(frame.data)
        } catch (parseErr) {
          // 单帧坏数据不该中断整条流：打日志后跳过，等待后续帧或 done
          console.warn('[agentChatStream] 跳过无法解析的 SSE 帧', frame.data.slice(0, 200))
          continue
        }
        if (frame.event === 'delta') {
          if (payload && typeof payload.token === 'string' && payload.token) {
            onDelta(payload.token)
          }
        } else if (frame.event === 'done') {
          final = payload
        } else if (frame.event === 'error') {
          const err = new Error((payload && payload.errmsg) || '智能助手暂时不可用')
          err.errno = payload && payload.errno
          throw err
        }
      }
    }
    if (!final) throw new Error('stream ended without result')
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

// 会话列表（data 为数组）
export function agentSessions() {
  return request({
    url: '/agent/sessions',
    method: 'get',
    silentError
  })
}

// 某个会话的历史消息
export function agentHistory(params) {
  return request({
    url: '/agent/history',
    method: 'get',
    params,
    silentError
  })
}

// 清空/结束某个会话
export function agentClear(data) {
  return request({
    url: '/agent/clear',
    method: 'post',
    data,
    silentError
  })
}

// 推荐商品点击上报
export function agentClick(data) {
  return request({
    url: '/agent/click',
    method: 'post',
    data,
    silentError
  })
}
