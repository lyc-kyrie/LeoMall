# ADR-002：微信支付 v2 现状与 v3 迁移决策

- 状态：Accepted（2026-12-21）
- 关联：`WxOrderService.java`（prepay/h5pay/payNotify）、`WxConfig.java`、实施方案 A1

## 背景

现有支付链路基于 weixin-java-pay 4.6.0 的 **v2 接口**：XML 报文 + MD5 签名
（`WxConfig` 显式 `setSignType("MD5")`），回调 `parseOrderNotifyResult` 验签。
微信已主推 v3（JSON + 平台证书/自动回调验签 + APIv3 密钥），新商户号默认仅开通 v3。

## 备选

1. **保留 v2**：改动最小；但新商户号可能无法开通 v2，MD5 签名安全性弱，
   退款/账单下载等能力受限。
2. **直接迁移 v3**（选定方向）：weixin-java-pay 4.6.0 原生支持 v3
   （`WxPayConfig` 设置 apiV3Key/证书序列号/私钥路径，`parseOrderNotifyV3Result`）；
   回调验签由平台证书自动完成，账单下载（资金对账 A2）仅 v3 提供完整能力。
3. v2/v3 双轨并存：复杂度翻倍，无收益，否决。

## 决策

- **真实支付接入（实施方案 A1）时直接采用 v3**；若商户号仅开通 v2 则保留现链路
  并在本 ADR 追加例外记录。
- 迁移前置：商户号 + APIv3 密钥 + 商户证书 + HTTPS 回调域名（B2 TLS 收尾）。
- 迁移时同步落地：回调 appid/mch_id 一致性校验（已于 2026-12-21 加入）、
  退款结果回调/主动查询、渠道账单资金对账（A2）。
- 已修复的 v2 链路缺陷（N1 元转分截断、N2 h5pay 静默失败、N3 无意义乐观锁更新、
  N7 团购推进重复实现）在 v3 迁移中保持同等语义。

## 后果

- 演示模式（pay-mock）不受影响，本地开发与压测无需商户凭据。
- v3 迁移需要新的配置项与启动校验扩展（PayConfigValidator 增加 apiV3Key/证书校验）。
- 资金对账（A2）依赖 v3 tradebill，v2 例外情形下对账能力降级为 downloadbill。