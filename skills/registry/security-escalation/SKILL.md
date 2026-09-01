---
name: security-escalation
description: 处理账号盗用、支付风险、隐私泄露、可疑访问等必须升级的安全工单
allowed-tools: [get_ticket, get_customer, search_similar_tickets, mark_ticket_escalated]
---

# 安全升级规则

## 何时触发

当工单提到账号盗用、未知登录、可疑支付、隐私泄露、密码重置滥用、未授权资料修改时，加载本 Skill。

## 规则

1. 将风险等级标记为 `high`。
2. 推荐 `security_escalation` 动作。
3. 不要向客户暴露内部风控信号。
4. 客户回复要简洁、明确、以安全处置为主。
5. 标记工单升级前必须人工审批。
