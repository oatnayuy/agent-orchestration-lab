"""客服运营 Copilot 的运行时配置。"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from dotenv import load_dotenv

load_dotenv()

PROJECT_ROOT = Path(__file__).resolve().parent


@dataclass(frozen=True)
class PostgresSettings:
    business_dsn: str
    checkpoint_dsn: str


@dataclass(frozen=True)
class LLMSettings:
    api_key: str
    base_url: str
    model: str


@dataclass(frozen=True)
class SupportOpsSettings:
    postgres: PostgresSettings
    llm: LLMSettings | None
    audit_log_path: Path


def load_postgres_settings(env: Mapping[str, str] | None = None) -> PostgresSettings:
    source = env if env is not None else os.environ
    return PostgresSettings(
        business_dsn=source.get(
            "SUPPORT_OPS_POSTGRES_DSN",
            "postgresql://postgres@127.0.0.1:5432/support_ops",
        ),
        checkpoint_dsn=source.get(
            "LANGGRAPH_CHECKPOINT_POSTGRES_DSN",
            "postgresql://postgres@127.0.0.1:5432/support_ops_checkpoint",
        ),
    )


def load_llm_settings(env: Mapping[str, str] | None = None) -> LLMSettings | None:
    source = env if env is not None else os.environ
    api_key = source.get("DEEPSEEK_API_KEY")
    if not api_key:
        return None
    return LLMSettings(
        api_key=api_key,
        base_url=source.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
        model=source.get("MODEL", "deepseek-v4-flash"),
    )


def load_settings(env: Mapping[str, str] | None = None) -> SupportOpsSettings:
    source = env if env is not None else os.environ
    audit_path = Path(source.get("SUPPORT_OPS_AUDIT_LOG", str(PROJECT_ROOT / "logs" / "support_ops_audit.jsonl")))
    return SupportOpsSettings(
        postgres=load_postgres_settings(source),
        llm=load_llm_settings(source),
        audit_log_path=audit_path,
    )
