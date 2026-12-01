# code notes — `agent/app/presentation/connection.py`

> 对象：`ConnectionManager`（WebSocket 订阅/推送适配器）
> 关联：`app/infrastructure/eventbus.py`、`app/presentation/server.py`、`app/infrastructure/settings.py`
> 说明：本文只做讲解与问题清单，未改动任何源码。

---

## 1. 它在系统里的位置

LeoMall 的 agent 是典型「端口—适配器」分层：

```
domain/          领域模型与规则（不依赖框架）
application/     用例（编排领域 + 基础设施）
infrastructure/  技术实现（eventbus、db、模型客户端…）
presentation/    HTTP/WS 入站适配（server.py、dto.py、connection.py）
composition.py   组装容器（Container），做依赖注入
```

`ConnectionManager` 属于 **presentation（入站适配器）**，职责只有一个：
**把 `TradeEventBus` 里的会话事件，单向推给某一条 WebSocket 连接**。

它不解析业务、不查数据库、不调模型 —— 纯转发，因此可以被单测直接构造（只依赖一个 bus 和一个取 token 的函数）。

### 数据流

```
Agent 执行 / Worker 进程
        │ publish(session_id, type, payload)
        ▼
TradeEventBus（进程内 asyncio.Queue 扇出 + Redis 背板跨进程）
        │ queue.put_nowait(event)
        ▼
ConnectionManager.serve 的 while 循环：queue.get() → asdict → send_json
        ▼
浏览器 / H5 / 小程序 WebSocket 客户端
```

---

## 2. 协议时序（客户端视角）

```
客户端                                   服务端 (serve)
  │  GET /commerce/events  (Upgrade: websocket)
  │ ─────────────────────────────────────►
  │                                        await websocket.accept()
  │  ① {"shopping_session_id":"...","internal_token":"..."}
  │ ─────────────────────────────────────►  await receive_json()
  │                                        token 校验 → 失败 close(4001)
  │                                        session_id 校验 → 失败 close(4000)
  │                                        bus.subscribe(session_id) → queue
  │  ② {"type":"token.delta","payload":{...},"occurred_at":"..."}
  │ ◄─────────────────────────────────────  while True: queue.get() → send_json()
  │  ③ ... 持续单向推送 ...
  │  close / 断网
  │ ─────────────────────────────────────►  WebSocketDisconnect → finally unsubscribe
```

要点：
- **第一条客户端消息是“订阅握手”**，不是业务请求；之后客户端不再被读取（服务端不再调 `receive_*`）。
- 服务端 → 客户端是**单向广播**，没有 ack、没有序号、没有重放。
- token 放在**消息体**而不是 Header，是因为浏览器原生 `WebSocket` 构造函数无法自定义 Header —— 这是常见规避手段。

---

## 3. 逐段讲解

### 3.1 模块头（1–22 行）

```python
# -*- coding: utf-8 -*-
"""ConnectionManager ... P0-6：订阅必须携带内部 token ..."""
from __future__ import annotations
```

- `# -*- coding: utf-8 -*-`：历史遗留声明，Python 3 默认 UTF-8，无害但可删。
- 模块 docstring 承担了「契约文档」作用：说明了端点、握手报文、以及 P0-6 安全约束。
- `from __future__ import annotations`：**把注解变成字符串、惰性求值**。
  - 效果 1：注解里可以写尚未定义的名字（前向引用）。
  - 效果 2：`Optional[Callable[[], str]]` 这类只在类型检查期需要的对象不会在运行时被构造，导入更轻。
  - 约束：它必须是文件里**第一条语句**（docstring 之后）。
  - 副作用：运行时 `__annotations__` 里是字符串，`typing.get_type_hints()` 才会真正解析；依赖注解的框架（Pydantic/FastAPI 参数模型）在个别场景需要 `get_type_hints`。本例无影响。

```python
import asyncio, logging
from dataclasses import asdict
from typing import Callable, Optional
from fastapi import WebSocket, WebSocketDisconnect
from app.infrastructure.eventbus import TradeEventBus
logger = logging.getLogger(__name__)
```

- `asdict`：把 dataclass 实例**递归**转成 `dict`；嵌套 dataclass、list/tuple/dict 都会被转换，**叶子值走 `copy.deepcopy`**。
- `WebSocket` / `WebSocketDisconnect` 是 FastAPI 从 Starlette 转导出的；`WebSocketDisconnect` 是「对端断开」这一控制消息对应的异常。
- `logging.getLogger(__name__)`：以模块名建 logger，层级化配置（`app.presentation.connection`）的基础。

### 3.2 构造与依赖注入（25–32 行）

```python
class ConnectionManager:
    def __init__(
        self,
        bus: TradeEventBus,
        internal_token_getter: Optional[Callable[[], str]] = None,
    ) -> None:
        self._bus = bus
        self._internal_token_getter = internal_token_getter or (lambda: "")
```

- **构造注入**而非在内部 `import settings`：便于测试（传假 bus / 假 token），也让 presentation 层不反向依赖配置细节。
- `Callable[[], str]`：零参、返回 `str` 的可调用对象（函数 / lambda / 方法）。用「取值函数」而不是「值」，是为了**每次连接都读最新配置**（配置热更、测试替换都方便）。
- `internal_token_getter or (lambda: "")` 是 Python 里常见的「默认值兜底」写法：`None` 或其它假值 → 用匿名函数返回空串。
  - ⚠️ 语义后果：**默认构造 = token 校验被静默关闭**（因为 `if expected and ...` 中 `expected == ""` 为假）。安全性完全押在 `server.py` 的启动自检（未配置 token 时只允许绑定回环地址）上，见第 5 节问题 ①。
- `self._` 前缀：私有约定（非强制），提示外部不要直接访问。

### 3.3 连接生命周期（34–48 行）

```python
async def serve(self, websocket: WebSocket) -> None:
    await websocket.accept()
```

- 这是一个**协程**，由 `@api.websocket("/commerce/events")` 端点 `await`（server.py:554–556）。每条连接 = 一个协程 = 一个 task。
- `accept()` 完成 HTTP Upgrade 握手。必须先 `accept` 才能 `receive`/`send`；未 `accept` 就 `close` 会走 HTTP 403 语义（Starlette 支持这种「握手前拒绝」）。

```python
    try:
        subscribe_payload = await websocket.receive_json()
    except WebSocketDisconnect:
        return
```

- `receive_json()`：等下一帧并 `json.loads`。
  - 对端在发消息前就断开 → 抛 `WebSocketDisconnect`，这里直接 `return`（此时尚未订阅，无需清理）。
  - ⚠️ 非 JSON 文本会抛 `json.JSONDecodeError`（`ValueError` 子类），**未被捕获**；非对象 JSON（数组/数字/字符串）会让后面的 `.get()` 抛 `AttributeError`。见问题 ②。

```python
    expected = self._internal_token_getter()
    if expected and subscribe_payload.get("internal_token") != expected:
        await websocket.close(code=4001, reason="内部 token 无效")
        return
```

- `expected` 为空 → 跳过校验（只有回环部署才会这样）。
- 关闭码 `4001`：RFC 6455 规定服务端可用 `1000` 或 **`3000–4999`**（应用私有区间），4000/4001 合法，客户端可据此区分「鉴权失败」与「缺参数」。
- `reason` 会进入 close 帧，长度上限 123 字节（UTF-8）——中文三字约 9 字节，安全。
- `!=` 是普通字符串比较，非恒定时间比较（见问题 ④，低危）。

```python
    session_id = subscribe_payload.get("shopping_session_id")
    if not session_id:
        await websocket.close(code=4000, reason="缺少 shopping_session_id")
        return
```

- 只校验「非空」，不校验类型/格式/长度，也不校验**这个会话是否属于该调用方**——当前模型里 token 是**全局内部密钥**，拿到它就能订阅任意会话（内部服务信任模型，见问题 ⑤）。

### 3.4 订阅与推送主循环（50–62 行）

```python
    queue = self._bus.subscribe(session_id)
    logger.info("WebSocket 已订阅会话：%s", session_id)
```

- `TradeEventBus.subscribe()`：新建 `asyncio.Queue()` 并 append 进 `_subscribers[session_id]` 列表 → 同一会话多连接 = 天然扇出（每个连接一条队列，互不阻塞）。
- 日志用 `%s` 延迟格式化：只有真正输出时才拼串，避免无谓开销；也是「不要把变量拼进格式串」的正确姿势。

```python
    try:
        while True:
            event = await queue.get()
            payload = asdict(event)
            payload.pop("shopping_session_id", None)
            await websocket.send_json(payload)
```

- `await queue.get()`：队列空时**让出事件循环**（不占 CPU），所以 N 条空闲连接几乎零成本；事件到达后由 `put_nowait` 唤醒。
- `asdict(event)`：`TradeEvent` 是 `@dataclass(frozen=True)`，转成 `{"shopping_session_id":…, "type":…, "payload":…, "occurred_at":…}`。
  - `frozen=True` 表示不可变（赋值抛 `FrozenInstanceError`），可作 dict key / 可安全跨协程共享；它**不影响** `asdict`。
  - 注意 `asdict` 对叶子值做 `deepcopy`，`token.delta` 这种高频事件上属于可避免的拷贝开销；其实 `eventbus.py` 里已经提供了 `TradeEvent.to_dict()`（第 53–59 行），两处实现重叠（问题 ⑥）。
- `payload.pop("shopping_session_id", None)`：客户端本来就知道自己在订阅哪个会话，去掉冗余字段；用带默认值的 `pop` 避免 `KeyError`。变量名叫 `payload` 但实际是**整个事件体**，与事件里的 `payload` 字段同名而异义，可读性略差（问题 ⑦）。
- `send_json` 内部 `json.dumps(payload, ...)` 再发文本帧。若 `payload` 里含 `datetime`、`Enum`、自定义对象 → `TypeError`，异常会一路冒到 `finally`（问题 ③）。

```python
    except (WebSocketDisconnect, asyncio.CancelledError):
        pass
    finally:
        self._bus.unsubscribe(session_id, queue)
        logger.info("WebSocket 已退订会话：%s", session_id)
```

- `WebSocketDisconnect`：客户端关连接 / 网络断 / 客户端发 close 帧（`receive`/`send` 时暴露）。
- `asyncio.CancelledError`：服务优雅退出时 uvicorn 取消该 task；**3.8 起它继承 `BaseException`**，所以必须显式列在 except 里。
- `finally` 保证**任何**退出路径（正常、断开、取消、序列化报错）都会退订 → 不会泄漏 `_subscribers` 里的队列，也不会出现「孤儿队列被无限写入」。
- `pass` 吞掉 `CancelledError` 属于**反模式**：取消信号被静默丢弃，外层若依赖取消语义（如 `asyncio.timeout`、task group 收敛）会拿到「正常完成」而非「已取消」。这里因为协程马上返回、影响有限，但更稳妥是 `raise`（问题 ⑧）。

---

## 4. 相关语法点速查

| 语法 / API | 要点 |
|---|---|
| `from __future__ import annotations` | 注解字符串化、惰性求值；必须紧跟 docstring；允许前向引用与前缀更省的导入 |
| `Optional[X]` | 等价 `X \| None`；只在类型层，运行时不强制 |
| `Callable[[], str]` | 参数列表为空、返回 `str` 的可调用协议；`Callable[[int, str], bool]` 同理 |
| `a or b` 做默认值 | 依赖「假值」语义（`None`/`""`/`0`/`[]`/`False`），比 `if a is None` 宽松，可能掩盖误传空值 |
| dataclass + `asdict` | 递归转 dict；叶子 `deepcopy`；只接受 dataclass 实例 |
| `@dataclass(frozen=True)` | 不可变、可哈希（字段本身可哈希时）、可跨协程安全共享 |
| `asyncio.Queue` | `await get()` 挂起等待；`put_nowait()` 不阻塞、**无界**队列不反压 |
| `async def` / `await` | 单线程并发：`await` 处让出控制权；阻塞调用会卡死整个事件循环 |
| `try/except/finally` | `finally` 必执行；`CancelledError` 属 `BaseException`，`except Exception` 抓不到 |
| `websocket.accept/close(code, reason)` | accept 前不能读写；服务端可自定义 3000–4999 |
| `logger.info("x：%s", v)` | 延迟格式化，优于 f-string 直拼 |
| `dict.get(k, default)` / `pop(k, None)` | 缺键不抛异常；`pop` 带默认值即「有则删、无则静默」 |

---

## 5. 问题清单

> 按严重度排序。“建议”仅为方案，未改代码。

### ① 【中】token 未配置时，WS 鉴权静默失效
`internal_token_getter` 默认 `lambda: ""`，`expected` 为空即跳过校验。整条安全链只剩 `server.py:273` 的启动自检（非回环 host + 空 token → 拒绝启动）。
如果部署时 `HOST=0.0.0.0` 却通过反代暴露、或自检被绕过/放宽，WS 端点就是**无鉴权的事件流**。
建议：显式区分「未启用鉴权」与「配置缺失」，例如构造时传入 `required: bool`，或在 `serve` 里对空 `expected` 打 `warning` 日志。

### ② 【中】首帧输入校验不足，异常未处理
- 非 JSON → `json.JSONDecodeError` 未捕获，异常冒到框架层，连接以异常方式断开（客户端只看到 1006/无 reason），日志里是 traceback。
- JSON 是数组/标量 → `.get()` 抛 `AttributeError`，同上。
- `session_id` 只判空，不限长度/字符集。
建议：`try: payload = await websocket.receive_json() except (WebSocketDisconnect, ValueError): ...`；随后 `isinstance(payload, dict)` 判断；`session_id` 加长度与格式白名单。

### ③ 【中】`payload` 非 JSON 可序列化时会中断整条连接
`send_json` 抛 `TypeError` → 走 `finally` 退订 → 连接被异常关闭，且**该会话后续事件也收不到**（客户端需重连）。事件总线对 `payload: Any` 不做任何校验。
建议：发送前包一层 `try/except (TypeError, ValueError)`，记录事件 `type` 后跳过该条，而不是拆掉连接；或在 `TradeEventBus.publish` 入口做一次可序列化校验，把错误留在产生事件的地方。

### ④ 【低】token 用 `!=` 比较，非恒定时间
理论上可做时序侧信道推断（内部网络、全局密钥，实际风险很低）。
建议：`hmac.compare_digest(a, b)`（两者均 `str` 且仅 ASCII 时可直接用）。

### ⑤ 【低-设计】全局 token 不等于「会话归属」
拿到内部 token 即可订阅任意 `shopping_session_id`，也能读到其他买家的会话事件。当前模型假设「内部 token 只发给可信内部服务」，因此可接受；若将来 H5/小程序直连此端点，需要改为**按会话签发的短期票据**（如 `JWT(scope=session_id)`）。

### ⑥ 【低】与 `TradeEvent.to_dict()` 重复实现
`eventbus.py` 已定义 `to_dict()`，`connection.py` 用 `asdict` 重造一份，还多一次 `deepcopy`（`token.delta` 高频）。
建议：统一走 `event.to_dict()`，再 `pop("shopping_session_id")`；或给 `to_dict(include_session=False)` 参数。这样事件结构的唯一真相只在 `eventbus`。

### ⑦ 【低】变量命名遮蔽
`payload = asdict(event)` 之后 `payload["payload"]` 才是业务负载；变量名与字段名撞车。
建议：`body` / `frame`。

### ⑧ 【低】吞掉 `CancelledError`
`except (WebSocketDisconnect, asyncio.CancelledError): pass` 让取消信号失效。
建议：`except WebSocketDisconnect: pass` + `except asyncio.CancelledError: raise`（`finally` 仍会执行清理）。

### ⑨ 【低】无心跳 / 无空闲超时
Nginx 默认 `proxy_read_timeout=60s`，空闲长连接会被中间层掐断；客户端若不自带重连，会「静默掉线」。服务端也没有 `ping` 机制与超时判定。
建议：应用层心跳（服务端定时 `send_json({"type":"ping"})` 或依赖 `websocket.receive` 侧 ping），或至少在部署文档里要求反代调大 read timeout + 前端实现重连退避。

### ⑩ 【低】无界队列、无背压
`asyncio.Queue()` 无 `maxsize`，`put_nowait` 永不阻塞。慢客户端（或断网但连接未判定死亡）会一直堆积事件 → 内存持续增长。
建议：`asyncio.Queue(maxsize=N)` + 溢出策略（丢最旧 / 关闭连接并让前端重连拉快照）。

### ⑪ 【低】`state["connections"]` 直取，缺键即 `KeyError`
WS 端点没有像 `container()` 那样兜底 503（server.py:312–315）。lifespan 未跑完或异常时，`state["connections"]` 不存在 → 端点抛 `KeyError`。正常启动流程下不会命中，属于健壮性缺口。

### ⑫ 【提示】只能收首帧，无「退订/切换会话」能力
`while True` 里只 `queue.get()`，不再 `receive`。客户端若要切会话只能断连重连；后续若要做 ping/ack/切换，需要改成 `asyncio.wait` 双协程（接收与发送并发）或 `asyncio.gather`。

---

## 6. 验证建议（不改码即可做）

1. **正常链路**：`wscat -c ws://127.0.0.1:8000/commerce/events`，首帧发 `{"shopping_session_id":"s1"}`，另开 HTTP 打 `/commerce/intents/stream`，观察 `token.delta` 是否逐条到达。
2. **鉴权失败**：配置 `INTERNAL_API_TOKEN=abc` 后，首帧带错的 token，确认收到 close `4001` 且服务端有日志、无 traceback。
3. **缺参**：首帧 `{}` → close `4000`。
4. **脏输入**：首帧发 `"hello"`（非 JSON）、`[1,2]`（非对象）→ 观察是否出现未捕获 traceback（对应问题 ②）。
5. **清理验证**：连上后强杀客户端，确认 `_subscribers` 里该会话队列被移除（可临时加日志或 `print(len(bus._subscribers))`）。
6. **扇出验证**：同一 `session_id` 开两条连接，确认两条都收到同一事件。
