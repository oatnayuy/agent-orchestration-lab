"""客服 SOP Skill 的渐进式加载。"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

REGISTRY_DIR = Path(__file__).resolve().parent.parent / "skills" / "registry"


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    body: str
    root: Path
    allowed_tools: list[str] = field(default_factory=list)

    def resource_files(self) -> list[str]:
        files: list[str] = []
        for path in self.root.rglob("*"):
            if path.is_file() and path.name != "SKILL.md":
                files.append(str(path.relative_to(self.root)))
        return sorted(files)


@dataclass(frozen=True)
class SkillBundle:
    names: list[str]
    descriptions: list[str]
    prompt: str
    allowed_tools: frozenset[str]


def select_skill_names(category: str = "general", risk_level: str = "low") -> list[str]:
    names: list[str] = []
    if category == "billing":
        names.append("refund-policy")
    if category == "security" or risk_level == "high":
        names.append("security-escalation")
    names.extend(["sla-triage", "support-reply-style"])
    return list(dict.fromkeys(names))


def load_skill_bundle(names: list[str]) -> SkillBundle:
    skills = [load_skill(name) for name in dict.fromkeys(names)]
    return SkillBundle(
        names=[skill.name for skill in skills],
        descriptions=[skill.description for skill in skills],
        prompt="\n\n".join(f"## Skill: {skill.name}\n\n{skill.body.strip()}" for skill in skills),
        allowed_tools=frozenset(tool for skill in skills for tool in skill.allowed_tools),
    )


def discover_skill_index() -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    for path in sorted(REGISTRY_DIR.iterdir()):
        if not path.is_dir() or not (path / "SKILL.md").exists():
            continue
        skill = load_skill(path.name)
        items.append({"name": skill.name, "description": skill.description})
    return items


def load_skill(name: str) -> Skill:
    skill_dir = REGISTRY_DIR / name
    skill_md = skill_dir / "SKILL.md"
    if not skill_md.exists():
        raise FileNotFoundError(f"找不到 Skill：{name}")
    meta, body = _parse_frontmatter(skill_md.read_text(encoding="utf-8"))
    return Skill(
        name=str(meta.get("name", name)),
        description=str(meta.get("description", "")),
        body=body,
        root=skill_dir,
        allowed_tools=list(meta.get("allowed-tools", []) or []),
    )


def read_skill_file(skill_name: str, relative_path: str) -> str:
    skill_dir = (REGISTRY_DIR / skill_name).resolve()
    target = (skill_dir / relative_path).resolve()
    if target != skill_dir and skill_dir not in target.parents:
        raise ValueError(f"Skill 资源路径越界：{relative_path}")
    if not target.exists():
        raise FileNotFoundError(f"找不到 Skill 资源：{skill_name}/{relative_path}")
    return target.read_text(encoding="utf-8")


def _parse_frontmatter(text: str) -> tuple[dict, str]:
    if not text.startswith("---"):
        raise ValueError("SKILL.md 必须以 frontmatter 开头")
    end = text.find("\n---", 3)
    if end < 0:
        raise ValueError("frontmatter 未闭合")
    head = text[3:end].strip()
    body = text[end + 4 :].lstrip("\n")
    meta: dict = {}
    for line in head.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, _, value = line.partition(":")
        key = key.strip()
        value = value.strip()
        if value.startswith("[") and value.endswith("]"):
            meta[key] = [part.strip() for part in value[1:-1].split(",") if part.strip()]
        else:
            meta[key] = value
    return meta, body
