"""运行时配置测试。"""
from __future__ import annotations

import unittest
from unittest.mock import patch

from config import load_settings
from runtime.llm import langfuse_enabled


class PostgresSettingsTests(unittest.TestCase):
    def test_loads_separate_business_and_checkpoint_dsns(self) -> None:
        settings = load_settings(
            {
                "SUPPORT_OPS_POSTGRES_DSN": "postgresql://u:p@db:5432/support_ops",
                "LANGGRAPH_CHECKPOINT_POSTGRES_DSN": (
                    "postgresql://u:p@db:5432/support_ops_checkpoint"
                ),
            }
        )

        self.assertEqual(
            settings.postgres.business_dsn,
            "postgresql://u:p@db:5432/support_ops",
        )
        self.assertEqual(
            settings.postgres.checkpoint_dsn,
            "postgresql://u:p@db:5432/support_ops_checkpoint",
        )

    def test_defaults_use_local_databases_without_a_password(self) -> None:
        with patch.dict(
            "os.environ",
            {"SUPPORT_OPS_POSTGRES_DSN": "postgresql://unexpected/environment"},
        ):
            settings = load_settings({})

        self.assertEqual(
            settings.postgres.business_dsn,
            "postgresql://postgres@127.0.0.1:5432/support_ops",
        )
        self.assertEqual(
            settings.postgres.checkpoint_dsn,
            "postgresql://postgres@127.0.0.1:5432/support_ops_checkpoint",
        )


class LangfuseSettingsTests(unittest.TestCase):
    def test_requires_explicit_enable_flag_and_credentials(self) -> None:
        credentials = {
            "LANGFUSE_PUBLIC_KEY": "pk-test",
            "LANGFUSE_SECRET_KEY": "sk-test",
        }
        with patch.dict("os.environ", credentials, clear=True):
            self.assertFalse(langfuse_enabled())

        with patch.dict(
            "os.environ",
            {**credentials, "LANGFUSE_ENABLED": "true"},
            clear=True,
        ):
            self.assertTrue(langfuse_enabled())


if __name__ == "__main__":
    unittest.main()
