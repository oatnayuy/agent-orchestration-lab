"""客服运营 PostgreSQL 仓储层。"""
from __future__ import annotations

import json
from typing import Any, Callable

from config import PostgresSettings, load_postgres_settings
from domain.models import iso_or_none

MAX_LIMIT = 50

ConnectionFactory = Callable[[], Any]


def default_connection_factory(settings: PostgresSettings | None = None) -> ConnectionFactory:
    def connect():
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as exc:
            raise RuntimeError("运行 PostgreSQL MCP 服务端需要安装 psycopg") from exc

        cfg = settings or load_postgres_settings()
        return psycopg.connect(
            cfg.business_dsn,
            row_factory=dict_row,
            autocommit=False,
        )

    return connect


class SupportRepository:
    def __init__(self, connection_factory: ConnectionFactory | None = None):
        self._connection_factory = connection_factory or default_connection_factory()

    def get_ticket(self, ticket_id: str) -> dict[str, Any] | None:
        sql = """
            SELECT id, customer_id, subject, body, status, category, priority,
                   created_at, updated_at, deleted_at
            FROM support_tickets
            WHERE id = %s AND deleted_at IS NULL
            LIMIT 1
        """
        row = self._fetch(sql, (ticket_id,), single=True)
        return _normalize_ticket(row) if row else None

    def get_customer(self, customer_id: str) -> dict[str, Any] | None:
        sql = """
            SELECT id, name, email, tier, risk_flags, created_at, updated_at
            FROM support_customers
            WHERE id = %s
            LIMIT 1
        """
        row = self._fetch(sql, (customer_id,), single=True)
        return _normalize_customer(row) if row else None

    def list_customer_orders(self, customer_id: str, limit: int = 10) -> list[dict[str, Any]]:
        safe_limit = _clamp_limit(limit)
        sql = """
            SELECT id, customer_id, status, total_cents, currency, created_at, refund_status
            FROM support_orders
            WHERE customer_id = %s
            ORDER BY created_at DESC
            LIMIT %s
        """
        rows = self._fetch(sql, (customer_id, safe_limit))
        return [_normalize_order(row) for row in rows]

    def get_subscription(self, customer_id: str) -> dict[str, Any] | None:
        sql = """
            SELECT id, customer_id, plan, status, renews_at, cancels_at
            FROM support_subscriptions
            WHERE customer_id = %s
            ORDER BY renews_at DESC
            LIMIT 1
        """
        row = self._fetch(sql, (customer_id,), single=True)
        return _normalize_subscription(row) if row else None

    def search_similar_tickets(
        self,
        customer_id: str,
        query: str,
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        safe_limit = _clamp_limit(limit)
        sql = """
            SELECT id, customer_id, subject, body, status, category, priority,
                   created_at, updated_at, deleted_at
            FROM support_tickets
            WHERE customer_id = %s
              AND deleted_at IS NULL
              AND (subject ILIKE %s OR body ILIKE %s)
            ORDER BY created_at DESC
            LIMIT %s
        """
        like = f"%{query}%"
        rows = self._fetch(sql, (customer_id, like, like, safe_limit))
        return [_normalize_ticket(row) for row in rows]

    def append_internal_note(
        self,
        ticket_id: str,
        note: str,
        operation_id: str,
    ) -> dict[str, Any]:
        connection = self._connection_factory()
        try:
            with connection.cursor() as cursor:
                replay = self._begin_operation(
                    cursor,
                    operation_id,
                    "append_internal_note",
                    ticket_id,
                )
                if replay is not None:
                    connection.commit()
                    return replay
                ticket = self._locked_ticket(cursor, ticket_id)
                if ticket is None:
                    raise ValueError(f"工单不存在: {ticket_id}")
                cursor.execute(
                    "INSERT INTO support_case_notes (ticket_id, note) VALUES (%s, %s)",
                    (ticket_id, note),
                )
                result = {"ticket_id": ticket_id, "status": "created"}
                self._finish_operation(cursor, operation_id, result)
            connection.commit()
            return result
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def draft_refund_request(
        self,
        ticket_id: str,
        order_id: str,
        amount_cents: int,
        reason: str,
        operation_id: str,
    ) -> dict[str, Any]:
        connection = self._connection_factory()
        try:
            with connection.cursor() as cursor:
                replay = self._begin_operation(
                    cursor,
                    operation_id,
                    "draft_refund_request",
                    f"{ticket_id}:{order_id}",
                )
                if replay is not None:
                    connection.commit()
                    return replay
                ticket = self._locked_ticket(cursor, ticket_id)
                if ticket is None:
                    raise ValueError(f"工单不存在: {ticket_id}")
                cursor.execute(
                    "SELECT id, customer_id FROM support_orders WHERE id = %s FOR SHARE",
                    (order_id,),
                )
                order = cursor.fetchone()
                if order is None:
                    raise ValueError(f"订单不存在: {order_id}")
                if ticket["customer_id"] != order["customer_id"]:
                    raise ValueError("工单与订单不属于同一客户")
                cursor.execute(
                    """
                    INSERT INTO support_refund_requests
                        (ticket_id, order_id, amount_cents, reason, status)
                    VALUES (%s, %s, %s, %s, 'drafted')
                    """,
                    (ticket_id, order_id, int(amount_cents), reason),
                )
                result = {
                    "ticket_id": ticket_id,
                    "order_id": order_id,
                    "amount_cents": int(amount_cents),
                    "status": "drafted",
                }
                self._finish_operation(cursor, operation_id, result)
            connection.commit()
            return result
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def mark_ticket_escalated(
        self,
        ticket_id: str,
        reason: str,
        operation_id: str,
    ) -> dict[str, Any]:
        connection = self._connection_factory()
        try:
            with connection.cursor() as cursor:
                replay = self._begin_operation(
                    cursor,
                    operation_id,
                    "mark_ticket_escalated",
                    ticket_id,
                )
                if replay is not None:
                    connection.commit()
                    return replay
                ticket = self._locked_ticket(cursor, ticket_id)
                if ticket is None:
                    raise ValueError(f"工单不存在: {ticket_id}")
                cursor.execute(
                    """
                    UPDATE support_tickets
                    SET status = 'escalated', escalation_reason = %s, updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s AND deleted_at IS NULL
                    """,
                    (reason, ticket_id),
                )
                result = {"ticket_id": ticket_id, "status": "escalated", "reason": reason}
                self._finish_operation(cursor, operation_id, result)
            connection.commit()
            return result
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def _locked_ticket(cursor: Any, ticket_id: str) -> dict[str, Any] | None:
        cursor.execute(
            """
            SELECT id, customer_id
            FROM support_tickets
            WHERE id = %s AND deleted_at IS NULL
            FOR SHARE
            """,
            (ticket_id,),
        )
        return cursor.fetchone()

    @staticmethod
    def _begin_operation(
        cursor: Any,
        operation_id: str,
        tool_name: str,
        resource_id: str,
    ) -> dict[str, Any] | None:
        operation_id = str(operation_id).strip()
        if not operation_id:
            raise ValueError("operation_id 不能为空")
        cursor.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
            (operation_id,),
        )
        cursor.execute(
            """
            SELECT tool_name, resource_id, status, result_jsonb
            FROM support_tool_operations
            WHERE operation_id = %s
            FOR UPDATE
            """,
            (operation_id,),
        )
        existing = cursor.fetchone()
        if existing is not None:
            if existing["tool_name"] != tool_name or existing["resource_id"] != resource_id:
                raise ValueError("operation_id 已用于其他工具或资源")
            if existing["status"] != "completed" or existing["result_jsonb"] is None:
                raise RuntimeError("operation_id 存在未完成记录")
            stored = existing["result_jsonb"]
            return json.loads(stored) if isinstance(stored, str) else dict(stored)
        cursor.execute(
            """
            INSERT INTO support_tool_operations
                (operation_id, tool_name, resource_id, status)
            VALUES (%s, %s, %s, 'started')
            """,
            (operation_id, tool_name, resource_id),
        )
        return None

    @staticmethod
    def _finish_operation(cursor: Any, operation_id: str, result: dict[str, Any]) -> None:
        cursor.execute(
            """
            UPDATE support_tool_operations
            SET status = 'completed', result_jsonb = %s::jsonb, completed_at = CURRENT_TIMESTAMP
            WHERE operation_id = %s
            """,
            (json.dumps(result, ensure_ascii=False, default=str), operation_id),
        )

    def _fetch(self, sql: str, params: tuple[Any, ...], single: bool = False):
        connection = self._connection_factory()
        try:
            with connection.cursor() as cursor:
                cursor.execute(sql, params)
                return cursor.fetchone() if single else cursor.fetchall()
        finally:
            connection.close()

def _clamp_limit(limit: int) -> int:
    return max(1, min(int(limit), MAX_LIMIT))


def _normalize_ticket(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row.get("id"),
        "customer_id": row.get("customer_id"),
        "subject": row.get("subject"),
        "body": row.get("body"),
        "status": row.get("status"),
        "category": row.get("category"),
        "priority": row.get("priority"),
        "created_at": iso_or_none(row.get("created_at")),
        "updated_at": iso_or_none(row.get("updated_at")),
        "deleted_at": iso_or_none(row.get("deleted_at")),
    }


def _normalize_customer(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row.get("id"),
        "name": row.get("name"),
        "email": row.get("email"),
        "tier": row.get("tier"),
        "risk_flags": row.get("risk_flags"),
        "created_at": iso_or_none(row.get("created_at")),
        "updated_at": iso_or_none(row.get("updated_at")),
    }


def _normalize_order(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row.get("id"),
        "customer_id": row.get("customer_id"),
        "status": row.get("status"),
        "total_cents": row.get("total_cents"),
        "currency": row.get("currency"),
        "created_at": iso_or_none(row.get("created_at")),
        "refund_status": row.get("refund_status"),
    }


def _normalize_subscription(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row.get("id"),
        "customer_id": row.get("customer_id"),
        "plan": row.get("plan"),
        "status": row.get("status"),
        "renews_at": iso_or_none(row.get("renews_at")),
        "cancels_at": iso_or_none(row.get("cancels_at")),
    }
