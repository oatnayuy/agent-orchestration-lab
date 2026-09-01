---
name: evidence-verification
description: 核对退款工单、客户和订单是否属于同一资源作用域
allowed-tools: [get_ticket, get_customer, list_customer_orders]
---

# 退款证据核验

只接受成功工具观察中的工单、客户和订单。确认订单属于工单客户，并记录证据 ID；信息不足时明确缺口，不推断缺失字段。
