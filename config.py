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
class MySQLSettings:
    host: str
    port: int
    user: str
    password: str
    database: str
    charset: str = "utf8mb4"
    connect_timeout: int = 5


@dataclass(frozen=True)
class LLMSettings:
    api_key: str
    base_url: str
    model: str


@dataclass(frozen=True)
class SupportOpsSettings:
    mysql: MySQLSettings
    llm: LLMSettings | None
    audit_log_path: Path


def load_mysql_settings(env: Mapping[str, str] | None = None) -> MySQLSettings:
    source = env or os.environ
    return MySQLSettings(
        host=source.get("SUPPORT_OPS_MYSQL_HOST", source.get("MYSQL_HOST", "127.0.0.1")),
        port=int(source.get("SUPPORT_OPS_MYSQL_PORT", source.get("MYSQL_PORT", "3306"))),
        user=source.get("SUPPORT_OPS_MYSQL_USER", source.get("MYSQL_USER", "root")),
        password=source.get("SUPPORT_OPS_MYSQL_PASSWORD", source.get("MYSQL_PASSWORD", "")),
        database=source.get("SUPPORT_OPS_MYSQL_DATABASE", source.get("MYSQL_DATABASE", "support_ops")),
        charset=source.get("SUPPORT_OPS_MYSQL_CHARSET", source.get("MYSQL_CHARSET", "utf8mb4")),
        connect_timeout=int(
            source.get("SUPPORT_OPS_MYSQL_CONNECT_TIMEOUT", source.get("MYSQL_CONNECT_TIMEOUT", "5"))
        ),
    )


def load_llm_settings(env: Mapping[str, str] | None = None) -> LLMSettings | None:
    source = env or os.environ
    api_key = source.get("DEEPSEEK_API_KEY")
    if not api_key:
        return None
    return LLMSettings(
        api_key=api_key,
        base_url=source.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
        model=source.get("MODEL", "deepseek-v4-flash"),
    )


def load_settings(env: Mapping[str, str] | None = None) -> SupportOpsSettings:
    source = env or os.environ
    audit_path = Path(source.get("SUPPORT_OPS_AUDIT_LOG", str(PROJECT_ROOT / "logs" / "support_ops_audit.jsonl")))
    return SupportOpsSettings(
        mysql=load_mysql_settings(source),
        llm=load_llm_settings(source),
        audit_log_path=audit_path,
    )
