"""Agent 角色能力上限与运行时工具解析。"""
from __future__ import annotations

from dataclasses import dataclass, field

from runtime.skills import SkillBundle


class CapabilityConflictError(ValueError):
    """Skill 申请的工具超出角色或工作流边界。"""


@dataclass(frozen=True)
class AgentSpec:
    name: str
    description: str
    system_prompt: str
    skill_names: tuple[str, ...] = ()
    allowed_tools: frozenset[str] = field(default_factory=frozenset)
    denied_tools: frozenset[str] = field(default_factory=frozenset)
    max_steps: int = 8
    temperature: float = 0.2

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("Agent 名称不能为空")
        if self.max_steps < 1:
            raise ValueError("max_steps 必须大于 0")


@dataclass(frozen=True)
class ResourceScope:
    ticket_id: str
    customer_id: str | None = None
    allowed_order_ids: frozenset[str] = field(default_factory=frozenset)
    allowed_tools: frozenset[str] = field(default_factory=frozenset)


def resolve_tools(
    spec: AgentSpec,
    skill_bundle: SkillBundle,
    workflow_tools: frozenset[str],
    scope: ResourceScope,
) -> frozenset[str]:
    """按 Skill 请求、角色上限、工作流、资源作用域和显式拒绝解析工具。"""

    requested = skill_bundle.allowed_tools
    role_conflicts = requested - spec.allowed_tools
    if role_conflicts:
        raise CapabilityConflictError(
            f"Skill 请求了角色未授权工具: {sorted(role_conflicts)}"
        )
    workflow_conflicts = requested - workflow_tools
    if workflow_conflicts:
        raise CapabilityConflictError(
            f"Skill 请求了工作流未开放工具: {sorted(workflow_conflicts)}"
        )
    return frozenset(
        requested
        & spec.allowed_tools
        & workflow_tools
        & scope.allowed_tools
        - spec.denied_tools
    )
