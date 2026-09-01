"""客服运行时和 Agent 图共享的结构化契约。"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any, Literal

# 工具风险等级：只读、写入或禁止调用。
RiskTier = Literal["read", "write", "blocked"]

# 工单处理优先级。
Priority = Literal["low", "normal", "high", "urgent"]

# 工单或操作的风险等级。
RiskLevel = Literal["low", "medium", "high"]


# 表示经过工具策略校验、可以进入后续处理的工具调用。
@dataclass(frozen=True)
class ValidatedToolCall:
    # MCP 工具名称。
    name: str

    # 校验和规范化后的工具参数。
    arguments: dict[str, Any]

    # 工具所属的风险等级。
    risk_tier: RiskTier

    # 执行前是否需要人工审批。
    requires_approval: bool

    # 转成普通字典，便于记录日志或作为结果返回。
    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# 表示质检节点对客服处理结果的审核结论。
@dataclass(frozen=True)
class ReviewResult:
    # 是否通过质检。
    approved: bool

    # 未通过时发现的问题；每个实例使用独立列表。
    issues: list[str] = field(default_factory=list)

    # 转成普通字典，便于写入工作流状态。
    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# 表示工作流或 Agent 执行过程中的一条轨迹记录。
@dataclass(frozen=True)
class TraceEntry:
    # 执行动作的节点、角色或组件。
    actor: str

    # 本次执行的动作。
    action: str

    # 对动作的补充说明。
    detail: str = ""

    # 转成普通字典，便于追加到 Trace 列表中。
    def to_dict(self) -> dict[str, str]:
        return asdict(self)


# 表示一张客服工单完成处理后的结构化结果。
@dataclass(frozen=True)
class SupportCaseResult:
    # 工单唯一标识。
    ticket_id: str

    # 工单分类，例如 billing 或 security。
    category: str

    # 工单处理优先级。
    priority: str

    # 工单风险等级。
    risk_level: str

    # 可以发送给客户的回复内容。
    customer_reply: str

    # 仅供客服或运营人员查看的内部备注。
    internal_note: str

    # 建议执行的后续动作，例如退款审核或安全升级。
    recommended_actions: list[dict[str, Any]]

    # 后续动作是否必须经过人工审批。
    requires_approval: bool

    # 生成结论时引用的工单、订单等证据。
    evidence: list[dict[str, Any]]

    # 可选的质检结果；尚未质检时为 None。
    quality_review: dict[str, Any] | None = None

    # 将完整处理结果转成普通字典。
    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class HandoffPacket:
    """专家之间可传递的最小结构化上下文，不包含任何私有会话状态。"""

    from_agent: str
    to_agent: str
    ticket_id: str
    facts: tuple[dict[str, Any], ...] = ()
    evidence: tuple[dict[str, Any], ...] = ()
    unresolved_work: tuple[str, ...] = ()
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class AgentResult:
    """所有单 Agent 和多 Agent 角色共用的最终输出契约。"""

    agent_name: str
    customer_reply: str
    internal_note: str
    evidence: tuple[dict[str, Any], ...]
    recommended_actions: tuple[dict[str, Any], ...] = ()
    requires_approval: bool = False
    status: Literal["complete", "handoff", "stopped", "needs_approval"] = "complete"
    findings: tuple[dict[str, Any], ...] = ()
    handoff: HandoffPacket | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PendingAction:
    """LangGraph interrupt 暴露给人工审批界面的 JSON 友好载荷。"""

    agent_name: str
    tool_name: str
    arguments: dict[str, Any]
    operation_id: str
    reason: str = "写工具会改变客服业务数据"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class RunMetrics:
    """一次运行的可比较成本与效果指标。"""

    model_calls: int = 0
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    tool_calls: int = 0
    tool_failures: int = 0
    retries: int = 0
    elapsed_ms: float = 0.0
    stop_reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class RunEnvelope:
    """CLI、评测器和五类运行模式共用的顶层返回值。"""

    run_id: str
    mode: str
    scenario: str
    ticket_id: str
    status: Literal["complete", "waiting_approval", "stopped", "failed"]
    result: dict[str, Any] | None = None
    pending_action: dict[str, Any] | None = None
    metrics: RunMetrics = field(default_factory=RunMetrics)
    diagnostics: dict[str, Any] = field(default_factory=dict)
    trace: tuple[dict[str, Any], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# 将数据库返回的 datetime 转成可序列化的 ISO 8601 字符串。
def iso_or_none(value: Any) -> Any:
    # 只有 datetime 需要转换，其余值保持不变。
    if isinstance(value, datetime):
        return value.isoformat()
    return value
