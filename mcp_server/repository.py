"""客服运营 MySQL 仓储层。"""
from __future__ import annotations

from typing import Any, Callable

from config import MySQLSettings, load_mysql_settings
from domain.models import iso_or_none

MAX_LIMIT = 50

ConnectionFactory = Callable[[], Any]


def default_connection_factory(settings: MySQLSettings | None = None) -> ConnectionFactory:
    def connect():
        try:
            import pymysql
            from pymysql.cursors import DictCursor
        except ImportError as exc:
            raise RuntimeError("运行 MySQL MCP 服务端需要安装 pymysql") from exc

        cfg = settings or load_mysql_settings()
        return pymysql.connect(
            host=cfg.host,
            port=cfg.port,
            user=cfg.user,
            password=cfg.password,
            database=cfg.database,
            charset=cfg.charset,
            connect_timeout=cfg.connect_timeout,
            cursorclass=DictCursor,
            autocommit=True,
        )

    return connect


class SupportRepository:
    def __init__(self, connection_factory: ConnectionFactory | None = None):
        self._connection_factory = connection_factory or default_connection_factory()

    def get_ticket(self, ticket_id: str) -> dict[str, Any] | None:
        sql = """
            SELECT ID, CUSTOMER_ID, SUBJECT, BODY, STATUS, CATEGORY, PRIORITY, CREATED_AT, UPDATED_AT, DELETED_AT
            FROM SUPPORT_TICKETS
            WHERE ID = %s AND DELETED_AT IS NULL
            LIMIT 1
        """
        row = self._fetch(sql, (ticket_id,), single=True)
        return _normalize_ticket(row) if row else None

    def get_customer(self, customer_id: str) -> dict[str, Any] | None:
        sql = """
            SELECT ID, NAME, EMAIL, TIER, RISK_FLAGS, CREATED_AT, UPDATED_AT
            FROM SUPPORT_CUSTOMERS
            WHERE ID = %s
            LIMIT 1
        """
        row = self._fetch(sql, (customer_id,), single=True)
        return _normalize_customer(row) if row else None

    def list_customer_orders(self, customer_id: str, limit: int = 10) -> list[dict[str, Any]]:
        safe_limit = _clamp_limit(limit)
        sql = """
            SELECT ID, CUSTOMER_ID, STATUS, TOTAL_CENTS, CURRENCY, CREATED_AT, REFUND_STATUS
            FROM SUPPORT_ORDERS
            WHERE CUSTOMER_ID = %s
            ORDER BY CREATED_AT DESC
            LIMIT %s
        """
        rows = self._fetch(sql, (customer_id, safe_limit))
        return [_normalize_order(row) for row in rows]

    def get_subscription(self, customer_id: str) -> dict[str, Any] | None:
        sql = """
            SELECT ID, CUSTOMER_ID, PLAN, STATUS, RENEWS_AT, CANCELS_AT
            FROM SUPPORT_SUBSCRIPTIONS
            WHERE CUSTOMER_ID = %s
            ORDER BY RENEWS_AT DESC
            LIMIT 1
        """
        row = self._fetch(sql, (customer_id,), single=True)
        return _normalize_subscription(row) if row else None

    def search_similar_tickets(self, query: str, limit: int = 5) -> list[dict[str, Any]]:
        safe_limit = _clamp_limit(limit)
        sql = """
            SELECT ID, CUSTOMER_ID, SUBJECT, BODY, STATUS, CATEGORY, PRIORITY, CREATED_AT, UPDATED_AT, DELETED_AT
            FROM SUPPORT_TICKETS
            WHERE DELETED_AT IS NULL AND (SUBJECT LIKE %s OR BODY LIKE %s)
            ORDER BY CREATED_AT DESC
            LIMIT %s
        """
        like = f"%{query}%"
        rows = self._fetch(sql, (like, like, safe_limit))
        return [_normalize_ticket(row) for row in rows]

    def append_internal_note(self, ticket_id: str, note: str) -> dict[str, Any]:
        sql = """
            INSERT INTO SUPPORT_CASE_NOTES (TICKET_ID, NOTE)
            VALUES (%s, %s)
        """
        self._execute(sql, (ticket_id, note))
        return {"ticket_id": ticket_id, "status": "created"}

    def draft_refund_request(
        self,
        ticket_id: str,
        order_id: str,
        amount_cents: int,
        reason: str,
    ) -> dict[str, Any]:
        sql = """
            INSERT INTO SUPPORT_REFUND_REQUESTS (TICKET_ID, ORDER_ID, AMOUNT_CENTS, REASON, STATUS)
            VALUES (%s, %s, %s, %s, 'drafted')
        """
        self._execute(sql, (ticket_id, order_id, int(amount_cents), reason))
        return {
            "ticket_id": ticket_id,
            "order_id": order_id,
            "amount_cents": int(amount_cents),
            "status": "drafted",
        }

    def mark_ticket_escalated(self, ticket_id: str, reason: str) -> dict[str, Any]:
        sql = """
            UPDATE SUPPORT_TICKETS
            SET STATUS = 'escalated', ESCALATION_REASON = %s
            WHERE ID = %s AND DELETED_AT IS NULL
        """
        self._execute(sql, (reason, ticket_id))
        return {"ticket_id": ticket_id, "status": "escalated", "reason": reason}

    def _fetch(self, sql: str, params: tuple[Any, ...], single: bool = False):
        connection = self._connection_factory()
        try:
            with connection.cursor() as cursor:
                cursor.execute(sql, params)
                return cursor.fetchone() if single else cursor.fetchall()
        finally:
            connection.close()

    def _execute(self, sql: str, params: tuple[Any, ...]) -> None:
        connection = self._connection_factory()
        try:
            with connection.cursor() as cursor:
                cursor.execute(sql, params)
        finally:
            connection.close()


def _clamp_limit(limit: int) -> int:
    return max(1, min(int(limit), MAX_LIMIT))


def _normalize_ticket(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row.get("ID"),
        "customer_id": row.get("CUSTOMER_ID"),
        "subject": row.get("SUBJECT"),
        "body": row.get("BODY"),
        "status": row.get("STATUS"),
        "category": row.get("CATEGORY"),
        "priority": row.get("PRIORITY"),
        "created_at": iso_or_none(row.get("CREATED_AT")),
        "updated_at": iso_or_none(row.get("UPDATED_AT")),
        "deleted_at": iso_or_none(row.get("DELETED_AT")),
    }


def _normalize_customer(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row.get("ID"),
        "name": row.get("NAME"),
        "email": row.get("EMAIL"),
        "tier": row.get("TIER"),
        "risk_flags": row.get("RISK_FLAGS"),
        "created_at": iso_or_none(row.get("CREATED_AT")),
        "updated_at": iso_or_none(row.get("UPDATED_AT")),
    }


def _normalize_order(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row.get("ID"),
        "customer_id": row.get("CUSTOMER_ID"),
        "status": row.get("STATUS"),
        "total_cents": row.get("TOTAL_CENTS"),
        "currency": row.get("CURRENCY"),
        "created_at": iso_or_none(row.get("CREATED_AT")),
        "refund_status": row.get("REFUND_STATUS"),
    }


def _normalize_subscription(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row.get("ID"),
        "customer_id": row.get("CUSTOMER_ID"),
        "plan": row.get("PLAN"),
        "status": row.get("STATUS"),
        "renews_at": iso_or_none(row.get("RENEWS_AT")),
        "cancels_at": iso_or_none(row.get("CANCELS_AT")),
    }
