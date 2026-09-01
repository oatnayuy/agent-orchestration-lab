"""暴露客服运营工具的 FastMCP 服务端。"""
from __future__ import annotations

import argparse

from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP

from mcp_server.repository import SupportRepository

load_dotenv()

app = FastMCP("support-ops-postgres-server")


@app.tool()
def get_ticket(ticket_id: str) -> dict | None:
    """按 ID 查询未删除的客服工单。"""
    return SupportRepository().get_ticket(ticket_id)


@app.tool()
def get_customer(customer_id: str) -> dict | None:
    """按 ID 查询客户资料。"""
    return SupportRepository().get_customer(customer_id)


@app.tool()
def list_customer_orders(customer_id: str, limit: int = 10) -> list[dict]:
    """列出客户最近订单；limit 会由仓储层限制。"""
    return SupportRepository().list_customer_orders(customer_id, limit)


@app.tool()
def get_subscription(customer_id: str) -> dict | None:
    """查询客户最近订阅。"""
    return SupportRepository().get_subscription(customer_id)


@app.tool()
def search_similar_tickets(customer_id: str, query: str, limit: int = 5) -> list[dict]:
    """按主题和正文搜索未删除的相似工单。"""
    return SupportRepository().search_similar_tickets(customer_id, query, limit)


@app.tool()
def append_internal_note(ticket_id: str, note: str, operation_id: str) -> dict:
    """追加内部备注；客户端策略应要求审批。"""
    return SupportRepository().append_internal_note(ticket_id, note, operation_id)


@app.tool()
def draft_refund_request(
    ticket_id: str,
    order_id: str,
    amount_cents: int,
    reason: str,
    operation_id: str,
) -> dict:
    """创建退款申请草稿；不会执行真实退款。"""
    return SupportRepository().draft_refund_request(
        ticket_id,
        order_id,
        amount_cents,
        reason,
        operation_id,
    )


@app.tool()
def mark_ticket_escalated(ticket_id: str, reason: str, operation_id: str) -> dict:
    """标记工单已升级；客户端策略应要求审批。"""
    return SupportRepository().mark_ticket_escalated(ticket_id, reason, operation_id)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="客服运营 MCP 服务端", add_help=False)
    parser._optionals.title = "选项"
    parser.add_argument("-h", "--help", action="help", help="显示帮助并退出")
    parser.add_argument("--transport", choices=["stdio", "http"], default="stdio", help="MCP 传输方式")
    parser.add_argument("--host", default="127.0.0.1", help="HTTP 传输监听地址")
    parser.add_argument("--port", type=int, default=8770, help="HTTP 传输监听端口")
    args = parser.parse_args()

    if args.transport == "stdio":
        app.run()
    else:
        app.settings.host = args.host
        app.settings.port = args.port
        app.run(transport="streamable-http")
