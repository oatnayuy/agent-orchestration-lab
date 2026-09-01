---
name: refund-policy
description: 处理退款、重复扣费、支付失败、发票争议等账务工单，禁止直接承诺已退款
allowed-tools: [get_ticket, get_customer, list_customer_orders, get_subscription, search_similar_tickets, draft_refund_request]
---

# 退款处理政策

## 何时触发

当工单提到退款、重复扣费、支付失败、超额扣款、取消订阅、发票争议时，加载本 Skill。

## 工作流

1. 先核对工单、客户、订单、订阅与历史相似工单证据。
2. 对重复扣费诉求，只能建议 `refund_review` 或 `draft_refund_request`，不能说已经完成退款。
3. 如果订单已经处于已退款状态，说明需要做账务核对，不要建议二次退款。
4. 如果证据不完整，要求客户补充收据、交易时间或支付渠道截图。
5. 所有退款相关动作都需要人工审批。

## 禁止事项

- 不要说“已退款”“退款已处理”“已完成退款”，除非可信支付系统明确返回该事实。
- 不要让 agent 直接执行真实退款。
- 不要忽略欺诈、滥用、异常支付等风险信号。
