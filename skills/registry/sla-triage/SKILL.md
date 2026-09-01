---
name: sla-triage
description: 根据客户等级、问题类型和运营风险判断客服工单优先级
allowed-tools: [get_ticket, get_customer, list_customer_orders, get_subscription, search_similar_tickets]
---

# SLA 分诊规则

## 何时触发

所有工单在生成回复前都应加载本 Skill。

## 规则

- 企业客户的账务、安全、可用性问题至少是 `high` 优先级。
- 账号盗用、未知登录、支付风险、隐私泄露是 `urgent`。
- 标准使用咨询、信息查询类请求通常是 `normal`。
- 低风险功能咨询可标记为 `low`，但企业客户除外。

## 输出要求

在内部备注中写明优先级判断依据。
