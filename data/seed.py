import datetime as dt
import sqlite3
from contextlib import closing
from pathlib import Path

DB = Path(__file__).parent / "orders.db"


def seed():
    # 배송일이 오늘 기준이라, 며칠 지나면 다시 seed해야 시나리오가 맞는다.
    today = dt.date.today()
    rows = [
        ("123", "무선 이어폰", 89000, "delivered", (today - dt.timedelta(days=3)).isoformat(), 7),
        ("124", "텀블러", 19000, "shipping", None, 7),
        ("125", "운동화", 129000, "delivered", (today - dt.timedelta(days=30)).isoformat(), 7),
        ("126", "선물 세트", 45000, "canceled", None, 7),
    ]
    with closing(sqlite3.connect(DB)) as con, con:
        con.execute("DROP TABLE IF EXISTS orders")
        con.execute("""CREATE TABLE orders(
            order_id TEXT PRIMARY KEY, item TEXT, amount INTEGER,
            status TEXT, delivered_at TEXT, refund_window_days INTEGER)""")
        con.executemany("INSERT INTO orders VALUES (?,?,?,?,?,?)", rows)


if __name__ == "__main__":
    seed()
    print(f"seeded {DB}")
