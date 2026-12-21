# ADR-003：pay-mock 演示口径与转正条件

- 状态：Accepted（2026-12-17 口径，2026-12-21 补记）
- 关联：README 顶部口径、`WxProperties.payMock`、`PayConfigValidator`、compose 默认值

## 背景

项目当前为内测演示阶段，无商户号与真实收款资质。下单/支付流程需要完整可演示，
但绝不能让演示支付被误认为真实交易（资损与合规风险）。

## 备选

1. 去掉支付流程只留下单：演示不完整，否决。
2. 硬编码 mock 分支：无法转正，否决。
3. **配置开关 pay-mock**（选定）：`leomall.wx.pay-mock` 控制，默认 false（安全侧），
   compose 部署默认 true（演示口径显式化）。

## 决策

- mock=true：submit/prepay/h5pay 直接 `completePayment(order, true)`，
  payId 记 `MOCK-` 前缀便于对账分拣；退款记 `MOCK-REFUND-` 前缀。
- mock=false：真实收款模式，`PayConfigValidator` 启动强制校验商户号/API 密钥/
  退款证书/HTTPS 回调，任一不满足拒启（2026-12-21 落地）。
- **转正条件**（全部满足才允许 mock=false 对外）：
  1. HTTPS 入口部署完成（B2）；
  2. 商户凭据齐备且通过 PayConfigValidator；
  3. 沙箱 → 1 分钱真实支付 → 退款全链路验收通过（A1）；
  4. 资金对账任务上线（A2）；
  5. T4 资损回归全绿并进 CI 门禁（C1/C2）。

## 后果

- 本地开发/压测必须显式 `LEOMALL_PAY_MOCK=true`（README 与 jmeter README 已更新）。
- 内测期间对外不得承诺真实交易；README 口径与本 ADR 同步维护。