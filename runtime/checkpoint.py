"""LangGraph 内存与 PostgreSQL Checkpointer 工厂。"""
from __future__ import annotations

import argparse
import asyncio
from contextlib import asynccontextmanager
from typing import AsyncIterator

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver


def memory_checkpointer() -> InMemorySaver:
    return InMemorySaver()


@asynccontextmanager
async def postgres_checkpointer(dsn: str) -> AsyncIterator[AsyncPostgresSaver]:
    if not dsn.strip():
        raise ValueError("Checkpoint PostgreSQL DSN 不能为空")
    async with AsyncPostgresSaver.from_conn_string(dsn) as saver:
        yield saver


async def setup_postgres_checkpoint(dsn: str) -> None:
    async with postgres_checkpointer(dsn) as saver:
        await saver.setup()


def main() -> None:
    parser = argparse.ArgumentParser(description="初始化 LangGraph PostgreSQL Checkpoint 表")
    parser.add_argument("--setup", action="store_true", help="创建或迁移 Checkpoint 表")
    args = parser.parse_args()
    if not args.setup:
        parser.error("请显式传入 --setup")

    from config import load_settings

    dsn = load_settings().postgres.checkpoint_dsn
    asyncio.run(setup_postgres_checkpoint(dsn))


if __name__ == "__main__":
    main()
