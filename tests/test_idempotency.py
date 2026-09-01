"""PostgreSQL 写工具幂等测试。"""
from __future__ import annotations

import json
import unittest
from typing import Any

from mcp_server.repository import SupportRepository


class OperationCursor:
    def __init__(self, connection: "OperationConnection") -> None:
        self.connection = connection
        self.result: dict[str, Any] | None = None

    def __enter__(self) -> "OperationCursor":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def execute(self, sql: str, params: tuple[Any, ...]) -> None:
        normalized = " ".join(sql.lower().split())
        self.result = None
        if "from support_tool_operations" in normalized:
            self.result = self.connection.operations.get(str(params[0]))
        elif "insert into support_tool_operations" in normalized:
            operation_id, tool_name, resource_id = map(str, params[:3])
            self.connection.operations[operation_id] = {
                "tool_name": tool_name,
                "resource_id": resource_id,
                "status": "started",
                "result_jsonb": None,
            }
        elif "update support_tool_operations" in normalized:
            result_json, operation_id = params
            self.connection.operations[str(operation_id)].update(
                {"status": "completed", "result_jsonb": json.loads(str(result_json))}
            )
        elif "from support_tickets" in normalized:
            self.result = {"id": params[0], "customer_id": "C-PIPELINE"}
        elif "insert into support_case_notes" in normalized:
            self.connection.business_writes += 1

    def fetchone(self) -> dict[str, Any] | None:
        return self.result


class OperationConnection:
    def __init__(self) -> None:
        self.operations: dict[str, dict[str, Any]] = {}
        self.business_writes = 0
        self.commits = 0
        self.rollbacks = 0

    def cursor(self) -> OperationCursor:
        return OperationCursor(self)

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1

    def close(self) -> None:
        return None


class IdempotencyTests(unittest.TestCase):
    def test_replay_returns_stored_result_without_repeating_business_write(self) -> None:
        connection = OperationConnection()
        repository = SupportRepository(lambda: connection)

        first = repository.append_internal_note("T-PIPELINE", "已复核", "op-same")
        second = repository.append_internal_note("T-PIPELINE", "已复核", "op-same")

        self.assertEqual(first, second)
        self.assertEqual(connection.business_writes, 1)
        self.assertEqual(connection.commits, 2)

    def test_operation_id_cannot_be_reused_for_another_resource(self) -> None:
        connection = OperationConnection()
        repository = SupportRepository(lambda: connection)
        repository.append_internal_note("T-PIPELINE", "已复核", "op-conflict")

        with self.assertRaisesRegex(ValueError, "operation_id 已用于其他工具或资源"):
            repository.append_internal_note("T-OTHER", "越界", "op-conflict")

        self.assertEqual(connection.business_writes, 1)
        self.assertEqual(connection.rollbacks, 1)


if __name__ == "__main__":
    unittest.main()
