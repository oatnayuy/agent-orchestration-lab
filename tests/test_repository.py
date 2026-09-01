"""PostgreSQL 客服仓储单元测试。"""
from __future__ import annotations

import unittest
from datetime import UTC, datetime
from typing import Any

from mcp_server.repository import SupportRepository


class FakeCursor:
    def __init__(self, connection: "FakeConnection") -> None:
        self.connection = connection

    def __enter__(self) -> "FakeCursor":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def execute(self, sql: str, params: tuple[Any, ...]) -> None:
        normalized = " ".join(sql.lower().split())
        self.connection.executions.append((normalized, params))
        self.connection.last_sql = normalized
        self.connection.last_params = params

    def fetchone(self) -> dict[str, Any] | None:
        return self.connection.fetchone(self.connection.last_sql, self.connection.last_params)

    def fetchall(self) -> list[dict[str, Any]]:
        return self.connection.fetchall(self.connection.last_sql, self.connection.last_params)


class FakeConnection:
    def __init__(self) -> None:
        self.executions: list[tuple[str, tuple[Any, ...]]] = []
        self.last_sql = ""
        self.last_params: tuple[Any, ...] = ()
        self.commits = 0
        self.rollbacks = 0
        self.closed = 0
        self.ticket_customer = "C-1001"
        self.order_customer = "C-1001"

    def cursor(self) -> FakeCursor:
        return FakeCursor(self)

    def fetchone(self, sql: str, params: tuple[Any, ...]) -> dict[str, Any] | None:
        if "from support_tickets" in sql:
            return {
                "id": params[0],
                "customer_id": self.ticket_customer,
                "subject": "重复扣费",
                "body": "请核对",
                "status": "open",
                "category": "billing",
                "priority": "high",
                "created_at": datetime(2026, 9, 1, tzinfo=UTC),
                "updated_at": None,
                "deleted_at": None,
            }
        if "from support_orders" in sql:
            return {
                "id": params[0],
                "customer_id": self.order_customer,
                "status": "paid",
                "total_cents": 9900,
                "currency": "CNY",
                "created_at": datetime(2026, 8, 1, tzinfo=UTC),
                "refund_status": None,
            }
        return None

    def fetchall(self, _sql: str, _params: tuple[Any, ...]) -> list[dict[str, Any]]:
        return []

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1

    def close(self) -> None:
        self.closed += 1


class SupportRepositoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.connections: list[FakeConnection] = []

        def factory() -> FakeConnection:
            connection = FakeConnection()
            self.connections.append(connection)
            return connection

        self.repository = SupportRepository(factory)

    def test_get_ticket_normalizes_lowercase_postgres_row(self) -> None:
        ticket = self.repository.get_ticket("T-1001")

        self.assertIsNotNone(ticket)
        assert ticket is not None
        self.assertEqual(ticket["id"], "T-1001")
        self.assertEqual(ticket["customer_id"], "C-1001")
        self.assertEqual(ticket["created_at"], "2026-09-01T00:00:00+00:00")

    def test_list_customer_orders_clamps_limit(self) -> None:
        self.repository.list_customer_orders("C-1001", 999)

        _, params = self.connections[0].executions[0]
        self.assertEqual(params, ("C-1001", 50))

    def test_similar_ticket_search_is_scoped_to_customer(self) -> None:
        self.repository.search_similar_tickets("C-1001", "重复扣费", 5)

        sql, params = self.connections[0].executions[0]
        self.assertIn("customer_id = %s", sql)
        self.assertEqual(params, ("C-1001", "%重复扣费%", "%重复扣费%", 5))

    def test_append_internal_note_commits_once(self) -> None:
        result = self.repository.append_internal_note("T-1001", "已核验", "op-note-1")

        self.assertEqual(result["status"], "created")
        self.assertEqual(self.connections[0].commits, 1)
        self.assertEqual(self.connections[0].rollbacks, 0)

    def test_refund_rejects_ticket_order_customer_mismatch(self) -> None:
        connection = FakeConnection()
        connection.order_customer = "C-OTHER"
        repository = SupportRepository(lambda: connection)

        with self.assertRaisesRegex(ValueError, "不属于同一客户"):
            repository.draft_refund_request(
                "T-1001", "O-1001", 9900, "重复扣费", "op-refund-1"
            )

        self.assertEqual(connection.commits, 0)
        self.assertEqual(connection.rollbacks, 1)


if __name__ == "__main__":
    unittest.main()
