import datetime as dt
import sqlite3
from contextlib import closing

from app.tools.registry import tool
from app.tools.resilience import inject_fault
from data.seed import DB


@tool(
    name="get_order",
    description=("주문 번호로 주문 상태, 상품, 금액, 배송 완료일, 환불 가능 여부(refundable)를 조회한다. "
                 "고객이 주문 번호를 말했을 때만 사용한다. 번호를 모르면 먼저 물어본다."),
    input_schema={
        "type": "object",
        "properties": {"order_id": {"type": "string", "description": "주문 번호, 예: 123"}},
        "required": ["order_id"],
    },
    timeout_s=1.5,
    retries=1,
)
def get_order(order_id: str) -> dict:
    inject_fault()
    with closing(sqlite3.connect(DB)) as con:
        con.row_factory = sqlite3.Row
        row = con.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone()
    if row is None:
        raise LookupError(f"order {order_id} not found")
    order = dict(row)
    # 환불 가능 여부는 LLM에 맡기지 않고 코드가 계산한다 (틀리면 안 되는 규칙)
    if order["status"] == "delivered" and order["delivered_at"]:
        days = (dt.date.today() - dt.date.fromisoformat(order["delivered_at"])).days
        order["days_since_delivery"] = days
        order["refundable"] = days <= order["refund_window_days"]
    else:
        order["refundable"] = order["status"] == "shipping"
    return order
