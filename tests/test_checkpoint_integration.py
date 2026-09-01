"""仅在显式提供测试 DSN 时运行的 PostgreSQL 集成检查。"""
from __future__ import annotations

import os
import unittest

from runtime.checkpoint import postgres_checkpointer


BUSINESS_TEST_DSN = os.getenv("SUPPORT_OPS_TEST_POSTGRES_DSN")
CHECKPOINT_TEST_DSN = os.getenv("LANGGRAPH_TEST_CHECKPOINT_DSN")


@unittest.skipUnless(
    BUSINESS_TEST_DSN and CHECKPOINT_TEST_DSN,
    "未显式提供 PostgreSQL 测试 DSN",
)
class PostgresIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_explicit_business_and_checkpoint_databases_are_reachable(self) -> None:
        import psycopg

        assert BUSINESS_TEST_DSN is not None
        assert CHECKPOINT_TEST_DSN is not None
        async with await psycopg.AsyncConnection.connect(BUSINESS_TEST_DSN) as connection:
            async with connection.cursor() as cursor:
                await cursor.execute("SELECT 1")
                self.assertEqual((await cursor.fetchone())[0], 1)
        async with postgres_checkpointer(CHECKPOINT_TEST_DSN) as saver:
            await saver.setup()
