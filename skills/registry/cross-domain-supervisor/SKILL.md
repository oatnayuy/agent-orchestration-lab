---
name: cross-domain-supervisor
description: 将安全与账务混合工单拆成不重复的专家任务
allowed-tools: []
---

# 跨域调度

输出 `next_agent`、`reason` 和 `task`。优先完成尚未处理的安全与账务事实，禁止重复委派已完成任务；专家结论齐备后路由到 `synthesis`。
