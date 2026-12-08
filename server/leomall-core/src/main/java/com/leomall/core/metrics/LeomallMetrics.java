package com.leomall.core.metrics;

import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.core.instrument.Timer;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.stereotype.Component;

import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.TimeUnit;

/**
 * 阶段2E-O2：业务指标的唯一定义出口。
 *
 * 为什么收敛到一处：
 * 1. 指标名/标签是 Prometheus 查询与告警规则的契约，散在各服务里改一次名就要全仓搜；
 * 2. 运行环境可能没有 MeterRegistry（单元测试、未引入 actuator 的模块），
 *    这里用 ObjectProvider + 空实现兜底，业务代码无需判空；
 * 3. Counter 按「指标名+result」缓存，避免每次请求都做一次 registry 查找。
 *
 * 命名约定：Counter 用基础名（导出时自动补 _total）；Timer 一律用 `<基础名>_duration`
 * （导出为 `<基础名>_duration_seconds`）。Micrometer 的 registry 按 name 唯一，
 * Counter 与 Timer 同名会抛 IllegalArgumentException，所以两者必须错开。
 */
@Component
public class LeomallMetrics {

    /** 下单提交：result=ok|reject|error，Timer 为端到端耗时 */
    public static final String ORDER_SUBMIT = "leomall_order_submit";
    /** 优惠券核销：result=ok|conflict（条件更新影响行数为 0） */
    public static final String COUPON_MARK_USED = "leomall_coupon_mark_used";
    /** 支付回调：result=ok|duplicate|amount_mismatch|not_found|conflict|sign_fail */
    public static final String PAY_NOTIFY = "leomall_pay_notify";
    /** 0 元单：应付金额为 0 的订单（券/积分把价格抵完），异常时通常是定价或越权信号 */
    public static final String ORDER_ZERO_AMOUNT = "leomall_order_zero_amount";
    /** 导购聊天：result=ok|timeout|busy|ratelimited|unlogin|bad_request|agent_error|error|client_disconnect */
    public static final String AGENT_CHAT = "leomall_agent_chat";
    /** 登录失败：tag scope=admin|wx */
    public static final String LOGIN_FAILURE = "leomall_login_failure";
    /** Agent 熔断拒绝次数 */
    public static final String AGENT_CIRCUIT_OPEN = "leomall_agent_circuit_open";

    private final MeterRegistry registry;
    private final Map<String, Counter> counters = new ConcurrentHashMap<>();

    public LeomallMetrics(ObjectProvider<MeterRegistry> registries) {
        // 没有 actuator 的环境（纯单测/工具模块）拿不到 registry，所有方法自动降级为空操作
        this.registry = registries.getIfAvailable();
    }

    private void increment(String name, String result) {
        if (registry == null) {
            return;
        }
        counters.computeIfAbsent(name + "|" + result,
                key -> Counter.builder(name).tag("result", result).register(registry)).increment();
    }

    private void record(String name, String result, long millis) {
        if (registry == null || millis <= 0) {
            return;
        }
        // 必须与同名 Counter 错开：registry 里一个 name 只能挂一个 meter
        Timer.builder(name + "_duration")
                .tag("result", result)
                .register(registry)
                .record(millis, TimeUnit.MILLISECONDS);
    }

    /** 下单结果与耗时（成功/拒绝/异常分开，便于算成功率而不是只看总量） */
    public void orderSubmit(String result, long millis) {
        increment(ORDER_SUBMIT, result);
        record(ORDER_SUBMIT, result, millis);
    }

    /** 优惠券原子核销结果：conflict 上升通常意味着重复用券或并发抢券 */
    public void couponMarkUsed(String result) {
        increment(COUPON_MARK_USED, result);
    }

    /** 支付回调处理结果（金额不符/重复通知/订单不存在都要能单独告警） */
    public void payNotify(String result) {
        increment(PAY_NOTIFY, result);
    }

    /** 0 元单计数（下单时应付金额为 0） */
    public void zeroAmountOrder() {
        increment(ORDER_ZERO_AMOUNT, "zero");
    }

    /**
     * 导购一轮结果与耗时。
     * 注意：这是「结果计数」——异步超时后任务仍会跑完并再记一次 ok，
     * 所以 ok 可能大于实际请求数，成功率应以 (ok+error)/(全部结果) 解释，不要当 QPS。
     */
    public void agentChat(String result, long millis) {
        increment(AGENT_CHAT, result);
        record(AGENT_CHAT, result, millis);
    }

    /** 登录失败，scope 区分管理端与用户端，便于分别设阈值 */
    public void loginFailure(String scope) {
        increment(LOGIN_FAILURE, scope);
    }

    /** Agent 熔断开路期间被快速拒绝的调用次数 */
    public void agentCircuitOpen() {
        increment(AGENT_CIRCUIT_OPEN, "open");
    }
}
