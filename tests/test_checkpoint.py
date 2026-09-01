"""LangGraph Checkpointer 工厂测试。"""
from __future__ import annotations

import unittest
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch

from langgraph.checkpoint.memory import InMemorySaver

from runtime.checkpoint import memory_checkpointer, postgres_checkpointer, setup_postgres_checkpoint


class CheckpointTests(unittest.IsolatedAsyncioTestCase):
    def test_memory_factory_returns_langgraph_saver(self) -> None:
        self.assertIsInstance(memory_checkpointer(), InMemorySaver)

    async def test_postgres_factory_uses_explicit_dsn_without_connecting_to_defaults(self) -> None:
        sentinel = object()

        @asynccontextmanager
        async def fake_from_conn_string(dsn: str):
            self.assertEqual(dsn, "postgresql://u:p@db/checkpoints")
            yield sentinel

        with patch(
            "runtime.checkpoint.AsyncPostgresSaver.from_conn_string",
            side_effect=fake_from_conn_string,
        ):
            async with postgres_checkpointer("postgresql://u:p@db/checkpoints") as saver:
                self.assertIs(saver, sentinel)

    async def test_setup_calls_official_saver_setup_once(self) -> None:
        saver = type("Saver", (), {"setup": AsyncMock()})()

        @asynccontextmanager
        async def fake_context(_dsn: str):
            yield saver

        with patch("runtime.checkpoint.postgres_checkpointer", side_effect=fake_context):
            await setup_postgres_checkpoint("postgresql://u:p@db/checkpoints")

        saver.setup.assert_awaited_once_with()


if __name__ == "__main__":
    unittest.main()
