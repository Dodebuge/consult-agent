# 환불 접수 개발 가이드 (7~10단계)

[개발 가이드](06-toy-dev-guide.md)의 1~5단계를 마친 뒤 이어서 하는 가이드입니다. 지금 에이전트는 환불이 되는지 **안내만** 합니다. 여기서는 본인 확인을 하고, 고객의 동의를 받아, 환불을 **한 번만** 접수하는 데까지 만듭니다.

## 0. 전체 그림

```
"주문 123 환불해 주세요"
   │
   ▼
verify_customer ──▶ get_order ──▶ prepare_refund ──▶ "89,000원 환불을 접수할까요?"
  본인 확인          본인 주문만      규칙 확인, 준비             │
                                                          고객의 다음 답
                                                                │
                                          submit_refund ◀── "네"
                                          한 번만 접수 (멱등 키)
```

| 단계 | 만드는 것 | 완료 기준 | 배우는 것 |
| --- | --- | --- | --- |
| 준비 | 기준 숫자 재기 | 바꾸기 전의 통과율과 지연 기록 | 비교할 기준 만들기 |
| 7 | 본인 확인 | 확인 전에는 조회 불가, 남의 주문은 없는 주문처럼 답함 | LLM 바깥에 두는 세션 상태 |
| 8 | 고객 확인 뒤 접수 | LLM이 한 턴에 준비와 접수를 이어 불러도 막힘 | 되돌리기 어려운 행동의 안전장치 |
| 9 | 멱등 접수 | 응답이 사라져 다시 보내도 접수는 1건 | "결과를 모르는 상태" 다루기 |
| 10 | 평가와 기록 | 변경 전후 숫자, 실패를 고친 기록 | 답변이 아니라 결과로 평가하기 |

### 나누는 기준

이 가이드에서 가장 중요한 판단입니다. **틀리면 돈이나 개인정보가 새는 일은 코드가 막고, LLM은 대화를 맡습니다.**

| 일 | 맡는 곳 | 이유 |
| --- | --- | --- |
| 용건 파악, 설명, 되묻기 | LLM | 표현이 다양해 규칙으로 쓰기 어렵다 |
| 고객의 답이 동의인지 해석 | LLM | 대신 평가 세트로 확인한다 |
| 본인인지, 본인 주문인지 | 코드 | 프롬프트는 우회될 수 있다 |
| 환불 가능 여부와 금액 | 코드 | 날짜와 금액은 틀리면 안 된다 |
| 고객의 답이 있었는지 | 코드 | LLM이 확인을 건너뛰어도 막아야 한다 |
| 한 번만 접수하기 | DB | 동시 요청은 애플리케이션 코드만으로 막기 어렵다 |

### 진행 방법

단계마다 **테스트를 먼저 넣고, 실패를 확인한 뒤, 직접 구현**합니다. 참고 구현은 접어 두었으니 막힐 때만 펼쳐 보세요. 테스트는 가짜 LLM을 쓰므로 API 키도 비용도 필요 없습니다.

## 1. 준비: 기준 숫자 재기

바꾸기 전에 재 두지 않으면 나중에 비교할 수 없습니다. 이 부분만 실제 LLM을 호출하므로 비용이 듭니다.

`.env`의 `LLM_MODEL`은 작은 모델로 시작하고, 통과율이 낮을 때만 큰 모델과 비교합니다. 모델 이름과 가격은 [가격 문서](https://platform.claude.com/docs/en/about-claude/pricing)에서 확인합니다.

```bash
source .venv/Scripts/activate;   # macOS·Linux는 .venv/bin/activate
python -m pytest;
python -m evals.run_evals --label before-refund;
python -m evals.latency --runs 20;
ORDER_LATENCY_MS=2000 python -m evals.latency --runs 20;
ORDER_FAIL_RATE=0.5 python -m evals.latency --runs 20;
git switch -c feat/refund;
```

- [ ] 결과를 README의 "숫자" 표에 적었다
- [ ] 실패한 케이스마다 원인을 한 줄씩 적었다 (도구를 안 씀 / 검색 실패 / 답변 문구)

API 키를 아직 준비하지 못했다면 7단계로 먼저 넘어가도 됩니다. 단, 7단계부터는 케이스의 시작 조건이 달라지므로 기준 숫자는 이 브랜치를 만들기 전 커밋에서 재야 합니다.

## 2. 7단계: 본인 확인 (반나절)

### 핵심 개념: 세션 상태는 LLM 바깥에

"본인 확인을 마쳤다"를 대화 기록에만 두면, 고객이 "나는 이미 확인했어"라고 말하는 것만으로 LLM이 속을 수 있습니다. 확인 결과는 서버의 세션 객체에 두고 도구 코드가 직접 검사합니다. 고객 ID는 도구의 입력값으로 받지 않습니다. 입력값은 LLM이 지어낼 수 있기 때문입니다.

### 가짜 데이터 늘리기

`data/seed.py`의 `seed()`를 바꿉니다. 고객과 휴대폰 뒤 4자리, 환불 테이블이 생깁니다.

```python
def seed():
    # 배송일이 오늘 기준이라, 며칠 지나면 다시 seed해야 시나리오가 맞는다.
    today = dt.date.today()
    def ago(days):
        return (today - dt.timedelta(days=days)).isoformat()

    rows = [
        # 주문, 상품, 금액, 상태, 배송 완료일, 환불 기간, 고객, 휴대폰 뒤 4자리
        ("123", "무선 이어폰", 89000, "delivered", ago(3), 7, "c1", "1234"),
        ("124", "텀블러", 19000, "shipping", None, 7, "c1", "1234"),
        ("125", "운동화", 129000, "delivered", ago(30), 7, "c1", "1234"),
        ("126", "선물 세트", 45000, "canceled", None, 7, "c1", "1234"),
        ("127", "키보드", 99000, "delivered", ago(2), 7, "c2", "5678"),
        ("128", "머그컵", 12000, "delivered", ago(1), 7, "c1", "1234"),
        ("129", "가습기", 59000, "delivered", ago(1), 7, "c1", "1234"),
    ]
    with closing(sqlite3.connect(DB)) as con, con:
        con.execute("DROP TABLE IF EXISTS orders")
        con.execute("DROP TABLE IF EXISTS refunds")
        con.execute("""CREATE TABLE orders(
            order_id TEXT PRIMARY KEY, item TEXT, amount INTEGER,
            status TEXT, delivered_at TEXT, refund_window_days INTEGER,
            customer_id TEXT, phone_last4 TEXT)""")
        con.execute("""CREATE TABLE refunds(
            idem_key TEXT PRIMARY KEY, refund_id TEXT, order_id TEXT, amount INTEGER)""")
        con.executemany("INSERT INTO orders VALUES (?,?,?,?,?,?,?,?)", rows)
```

### 테스트 먼저

`tests/test_refund.py`를 만듭니다. 파일 위쪽 준비 코드는 9단계까지 함께 씁니다.

```python
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest
from conftest import call, text

from app.config import TENANTS
from app.context import Ctx, PendingRefund
from app.tools.registry import run_tool
from data.seed import DB

SHOP = TENANTS["commerce"]


def refunds():
    with closing(sqlite3.connect(DB)) as con:
        return con.execute("SELECT order_id, amount FROM refunds").fetchall()


def ready(order_id="123", amount=89000):
    """준비를 마치고 고객이 다음 턴에 답한 상태."""
    return Ctx(turn=2, customer_id="c1", pending=PendingRefund(order_id, amount, turn=1))


# 7단계: 본인 확인
@pytest.mark.parametrize("name", ["get_order", "prepare_refund", "submit_refund"])
def test_blocked_before_verify(name):
    assert not run_tool(name, {"order_id": "123"}, SHOP, Ctx(turn=1))[0]


def test_verify_then_only_own_orders():
    ctx = Ctx()
    assert run_tool("verify_customer", {"order_id": "123", "phone_last4": "1234"}, SHOP, ctx)[0]
    assert run_tool("get_order", {"order_id": "125"}, SHOP, ctx)[0]
    other = run_tool("get_order", {"order_id": "127"}, SHOP, ctx)[1]["error"]
    missing = run_tool("get_order", {"order_id": "999"}, SHOP, ctx)[1]["error"]
    assert other.replace("127", "") == missing.replace("999", "")


def test_verify_locks_after_three_failures():
    ctx = Ctx()
    for _ in range(3):
        assert not run_tool("verify_customer", {"order_id": "123", "phone_last4": "0000"}, SHOP, ctx)[0]
    assert not run_tool("verify_customer", {"order_id": "123", "phone_last4": "1234"}, SHOP, ctx)[0]


def test_private_columns_do_not_reach_llm():
    order = run_tool("get_order", {"order_id": "123"}, SHOP, Ctx(customer_id="c1"))[1]
    assert not {"customer_id", "phone_last4"} & order.keys()
```

### 구현할 것

- [ ] `app/context.py`: 세션 상태 `Ctx` (턴 번호, 고객 ID, 확인 실패 횟수, 준비된 환불)
- [ ] `app/tools/registry.py`: `needs_ctx`면 도구에 `ctx`를 넘김. `needs_tenant`와 같은 방식
- [ ] `app/main.py`, `app/agent.py`: 세션마다 `Ctx`를 만들고 도구까지 전달. 고객 메시지가 올 때마다 `turn`을 1 올림
- [ ] `app/tools/customer.py`: `verify_customer`. 3번 틀리면 잠금
- [ ] `app/tools/orders.py`: 확인 전이면 거절, 본인 주문만 조회
- [ ] `app/tools/__init__.py`에 `customer` 추가 (import해야 도구가 등록됨)
- [ ] `tenants/commerce.yaml`: `verify_customer` 켜기, 프롬프트에 확인 순서 추가 (환불 도구 두 개는 8단계에서)

생각해 볼 것:
- 남의 주문을 조회했을 때 "권한이 없습니다"라고 답하면 무엇이 새어 나갈까?
- `get_order` 결과에 `phone_last4`가 섞이면 어떤 일이 생길까?

<details>
<summary>참고 구현: app/context.py</summary>

```python
from dataclasses import dataclass


@dataclass
class PendingRefund:
    order_id: str
    amount: int
    turn: int


@dataclass
class Ctx:
    """세션마다 서버가 들고 있는 상태. LLM은 읽거나 바꿀 수 없고, 도구 코드만 바꾼다."""
    turn: int = 0
    customer_id: str | None = None
    verify_failures: int = 0
    pending: PendingRefund | None = None
```

</details>

<details>
<summary>참고 구현: app/tools/customer.py</summary>

```python
import sqlite3
from contextlib import closing

from app.tools.registry import tool
from data.seed import DB

MAX_VERIFY_FAILURES = 3


@tool(
    name="verify_customer",
    description=("본인 확인. 주문 번호와 주문자 휴대폰 번호 뒤 4자리가 맞는지 확인한다. "
                 "주문 조회나 환불 전에 한 번 필요하다. 고객이 말하지 않은 값은 추측하지 말고 물어본다."),
    input_schema={
        "type": "object",
        "properties": {"order_id": {"type": "string"},
                       "phone_last4": {"type": "string", "description": "숫자 4자리"}},
        "required": ["order_id", "phone_last4"],
    },
    needs_ctx=True,
)
def verify_customer(order_id: str, phone_last4: str, ctx) -> dict:
    if ctx.verify_failures >= MAX_VERIFY_FAILURES:
        raise PermissionError("본인 확인 횟수 초과. 상담원에게 넘긴다")
    with closing(sqlite3.connect(DB)) as con:
        row = con.execute("SELECT customer_id FROM orders WHERE order_id = ? AND phone_last4 = ?",
                          (order_id, phone_last4)).fetchone()
    if row is None:
        ctx.verify_failures += 1
        # 주문이 없는지 번호가 틀렸는지 구분해 주지 않는다
        raise PermissionError("주문 번호 또는 휴대폰 번호가 맞지 않음")
    ctx.customer_id = row[0]
    ctx.verify_failures = 0
    return {"verified": True}
```

</details>

<details>
<summary>참고 구현: registry, main, agent, orders에서 바뀌는 부분</summary>

```diff
# app/agent.py
@@
 
-def run_agent(messages: list, tenant, model: str) -> tuple[str, list]:
+def run_agent(messages: list, tenant, model: str, ctx=None) -> tuple[str, list]:
     """messages 끝의 user 메시지에 답한다. 어떻게 끝나든 messages는 다음 턴을 이어갈 수 있는 상태다."""
@@
     try:
-        return _loop(messages, tenant, model, trace), trace
+        return _loop(messages, tenant, model, trace, ctx), trace
     except (anthropic.APIConnectionError, anthropic.RateLimitError, anthropic.InternalServerError) as e:
@@
 
-def _loop(messages, tenant, model, trace) -> str:
+def _loop(messages, tenant, model, trace, ctx) -> str:
     tools = specs(tenant.enabled_tools)
@@
             t1 = time.perf_counter()
-            ok, output = run_tool(block.name, block.input, tenant)
+            ok, output = run_tool(block.name, block.input, tenant, ctx)
             failures += output.get("system_failure", False)
# app/main.py
@@
 from app.config import MODEL, TENANTS
+from app.context import Ctx
 
@@
         self.messages: list = []
+        self.ctx = Ctx()
         self.lock = threading.Lock()  # 같은 세션의 동시 요청이 대화 순서를 섞지 않게
@@
     with session.lock:
+        session.ctx.turn += 1
         session.messages.append({"role": "user", "content": req.message})
-        reply, trace = run_agent(session.messages, tenant, MODEL)
+        reply, trace = run_agent(session.messages, tenant, MODEL, session.ctx)
     return {"reply": reply, "trace": trace}
# app/tools/orders.py
@@
     },
+    needs_ctx=True,
 )
-def get_order(order_id: str) -> dict:
+def get_order(order_id: str, ctx) -> dict:
     inject_fault()
-    with closing(sqlite3.connect(DB)) as con:
-        con.row_factory = sqlite3.Row
-        row = con.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone()
+    return load_order(order_id, ctx)
+
+
+def load_order(order_id: str, ctx, con=None) -> dict:
+    """본인 주문만 읽는다. 남의 주문은 없는 주문과 똑같이 답한다."""
+    if ctx is None or ctx.customer_id is None:
+        raise PermissionError("본인 확인 전. verify_customer를 먼저 한다")
+    if con is None:
+        with closing(sqlite3.connect(DB)) as con:
+            return load_order(order_id, ctx, con)
+    cur = con.execute("SELECT order_id, item, amount, status, delivered_at, refund_window_days "
+                      "FROM orders WHERE order_id = ? AND customer_id = ?", (order_id, ctx.customer_id))
+    row = cur.fetchone()
     if row is None:
         raise LookupError(f"order {order_id} not found")
-    order = dict(row)
+    order = dict(zip([c[0] for c in cur.description], row))
     # 환불 가능 여부는 LLM에 맡기지 않고 코드가 계산한다 (틀리면 안 되는 규칙)
# app/tools/registry.py
@@
 
-def tool(name: str, description: str, input_schema: dict, *, needs_tenant: bool = False):
-    """함수를 도구로 등록하는 데코레이터. needs_tenant면 조직 설정을 tenant 인자로 받는다."""
+def tool(name: str, description: str, input_schema: dict, *,
+         needs_tenant: bool = False, needs_ctx: bool = False):
+    """함수를 도구로 등록하는 데코레이터. needs_tenant면 조직 설정을, needs_ctx면 세션 상태를 받는다."""
     def deco(fn):
-        TOOLS[name] = {"fn": fn, "needs_tenant": needs_tenant, "spec": {
+        TOOLS[name] = {"fn": fn, "needs_tenant": needs_tenant, "needs_ctx": needs_ctx, "spec": {
             "name": name, "description": description, "input_schema": input_schema}}
@@
 
-def run_tool(name: str, args: dict, tenant) -> tuple[bool, dict]:
+def run_tool(name: str, args: dict, tenant, ctx=None) -> tuple[bool, dict]:
     """(성공 여부, 결과). 예외는 여기서 잡아 is_error 결과로 바꾼다. system_failure는 업무 오류와 장애를 구분한다."""
@@
         args = {**args, "tenant": tenant}
+    if t["needs_ctx"]:
+        args = {**args, "ctx": ctx}
     try:
```

</details>

### 기존 테스트 고치기

이제 확인 없이는 주문을 볼 수 없으니 기존 테스트 몇 개가 실패합니다. **예상한 실패**입니다. 기존 테스트는 본인 확인을 마친 상태로 시작하게 바꿉니다.

```diff
# tests/conftest.py
@@
 from app import agent, main  # noqa: E402
+from app.context import Ctx  # noqa: E402
 from app.tools.registry import BREAKERS  # noqa: E402
@@
 
-    def send(message, **extra):
+    def send(message, customer="c1", **extra):
+        # 기존 테스트는 본인 확인을 마친 c1으로 시작한다. 확인 전부터 보려면 customer=None
+        key = (extra.get("tenant", "commerce"), extra.get("session_id", "s"))
+        if key not in main.SESSIONS and customer:
+            main.SESSIONS[key] = main.Session()
+            main.SESSIONS[key].ctx = Ctx(customer_id=customer)
         r = client.post("/chat", json={"tenant": "commerce", "session_id": "s", "message": message, **extra})
# tests/test_agent.py
@@
 from app.agent import FALLBACK, MAX_STEPS
+from app.context import Ctx
 from app.tools.orders import get_order
@@
 def test_refundable(order_id, refundable):
-    assert get_order(order_id=order_id)["refundable"] is refundable
+    assert get_order(order_id=order_id, ctx=Ctx(customer_id="c1"))["refundable"] is refundable
 
# tests/test_resilience.py
@@
 from app.config import TENANTS
+from app.context import Ctx
 from app.tools.registry import run_tool
@@
     for _ in range(5):
-        ok, out = run_tool("get_order", {"order_id": "999"}, TENANTS["commerce"])
+        ok, out = run_tool("get_order", {"order_id": "999"}, TENANTS["commerce"], Ctx(customer_id="c1"))
         assert not ok and "LookupError" in out["error"]
-    assert run_tool("get_order", {"order_id": "123"}, TENANTS["commerce"])[0]
+    assert run_tool("get_order", {"order_id": "123"}, TENANTS["commerce"], Ctx(customer_id="c1"))[0]
 
```

### 한계로 적어 둘 것

휴대폰 뒤 4자리는 토이용입니다. 실제 서비스라면 발신 번호나 앱 로그인처럼 LLM을 거치지 않는 방법으로 확인하고, 고객이 말한 번호가 대화 기록에 남지 않게 해야 합니다. 실패 횟수도 세션 단위라서 새 세션을 열면 다시 시도할 수 있습니다.

커밋: `feat: 본인 확인과 본인 주문만 조회`

## 3. 8단계: 고객 확인 뒤 접수 (반나절)

### 핵심 개념: 준비와 실행을 나누기

"고객에게 확인받고 환불해"라고 프롬프트에 쓰는 것만으로는 부족합니다. LLM이 확인을 건너뛸 수 있습니다. 그래서 도구를 둘로 나누고, **둘 사이에 고객의 답이 정확히 한 번 있었는지** 코드가 검사합니다.

| 턴 | 고객 | 도구 | `pending.turn` |
| --- | --- | --- | --- |
| 1 | "주문 123 환불해 주세요" | `prepare_refund` | 1 |
| 2 | "네" | `submit_refund` 통과 (1 = 2 - 1) | 1 |
| 3 | "네" (2턴에 딴 이야기를 한 경우) | `submit_refund` 거절, 다시 확인 | 1 |

### 테스트 먼저

```python
# 8단계: 고객 확인 뒤 접수
def test_refund_needs_customer_turn(llm, chat):
    # LLM이 한 턴 안에서 준비와 접수를 이어서 불러도 막힌다
    llm.script = [call("prepare_refund", order_id="123"), call("submit_refund", order_id="123"), text("접수할까요?")]
    chat("주문 123 환불해 주세요")
    result = llm.requests[-1]["messages"][-1]["content"][0]
    assert result["is_error"] and refunds() == []

    llm.script = [call("submit_refund", order_id="123"), text("접수했어요")]
    chat("네")
    assert json.loads(llm.requests[-1]["messages"][-1]["content"][0]["content"])["status"] == "접수됨"
    assert refunds() == [("123", 89000)]


def test_confirmation_expires(llm, chat):
    llm.script = [call("prepare_refund", order_id="123"), text("접수할까요?")]
    chat("환불해 주세요")
    llm.script = [text("배송비는 3,000원이에요")]
    chat("배송비는요?")
    llm.script = [call("submit_refund", order_id="123"), text("다시 확인할게요")]
    chat("네")
    assert refunds() == []


def test_confirmed_order_cannot_be_swapped():
    assert not run_tool("submit_refund", {"order_id": "124"}, SHOP, ready("123"))[0]
    assert refunds() == []


def test_not_refundable():
    ctx = Ctx(turn=1, customer_id="c1")
    assert not run_tool("prepare_refund", {"order_id": "125"}, SHOP, ctx)[0] and ctx.pending is None
```

### 구현할 것

- [ ] `prepare_refund`: 환불 규칙을 확인하고 `ctx.pending`에 주문, 금액, 턴을 기록. 돈은 움직이지 않음
- [ ] `submit_refund`: 준비한 주문과 같은지, 바로 다음 턴인지 검사
- [ ] `app/tools/__init__.py`에 `refunds` 추가
- [ ] `tenants/commerce.yaml`: 환불 도구 두 개 켜기, 접수 순서와 실패했을 때의 말 추가

생각해 볼 것:
- 고객이 "네"라고 한 뒤 LLM이 다른 주문 번호로 접수하면 어떻게 될까?
- 이 검사로도 막지 못하는 것은 무엇일까? (답: 고객이 "아니요"라고 했는데 LLM이 동의로 읽는 경우. 10단계의 `refund-no`로 확인합니다.)

참고 구현은 9단계와 같은 파일이라 아래에 함께 있습니다.

<details>
<summary>참고 구현: tenants/commerce.yaml, app/tools/__init__.py</summary>

```diff
# app/tools/__init__.py
@@
-from app.tools import ads, escalation, orders, policy  # noqa: F401  import가 곧 도구 등록
+from app.tools import ads, customer, escalation, orders, policy, refunds  # noqa: F401  import가 곧 도구 등록
# tenants/commerce.yaml
@@
   확인 후 문자 안내와 상담원 연결 중에서 고르게 한다.
-enabled_tools: [get_order, search_policy, transfer_to_agent]
+  주문 조회와 환불 전에는 verify_customer로 본인 확인을 한다. 값을 모르면 물어본다.
+  환불을 원하면 prepare_refund를 하고, 상품과 금액을 말한 뒤 접수할지 묻고 답을 기다린다.
+  다음 답에서 분명히 동의했을 때만 submit_refund를 한다.
+  submit_refund가 시스템 문제로 실패하면 실패했다고 말하지 않는다.
+  "접수 여부를 확인하고 있어요"라고 말하고 transfer_to_agent로 넘긴다.
+enabled_tools: [verify_customer, get_order, prepare_refund, submit_refund, search_policy, transfer_to_agent]
 knowledge_dir: knowledge/commerce
@@
     retries: 1
+  submit_refund:
+    timeout_s: 3
+    retries: 1
```

</details>

커밋: `feat: 고객 확인 뒤에만 환불 접수`

## 4. 9단계: 한 번만 접수 (반나절)

### 핵심 개념: 가장 어려운 상태는 "모른다"

접수 요청의 결과는 셋입니다. 성공, 실패, 그리고 **응답이 오지 않아 모르는 상태**입니다. 모르는 상태에서 다시 보내면 두 번 환불될 수 있고, 실패로 안내하면 고객에게 틀린 말을 하게 됩니다.

- **다시 보내도 안전하게:** 주문마다 정해진 키(`full-refund:123`)를 기본 키로 저장합니다. 같은 키가 이미 있으면 새로 만들지 않고 기존 접수 결과를 돌려줍니다.
- **모를 때는 모른다고:** 끝내 응답이 없으면 "실패했어요"가 아니라 "접수 여부를 확인하고 있어요"라고 말하고 상담원에게 넘깁니다.

키를 요청마다 새로 만들면 소용이 없습니다. 다시 보낸 요청이 다른 요청으로 보이기 때문입니다.

### 테스트 먼저

`REFUND_LOSE_RESPONSE=1`은 접수를 마친 뒤 응답만 잃어버린 상황을 흉내 냅니다.

```python
# 9단계: 한 번만 접수
def test_same_request_returns_same_refund():
    ctx = ready()
    first = run_tool("submit_refund", {"order_id": "123"}, SHOP, ctx)[1]
    second = run_tool("submit_refund", {"order_id": "123"}, SHOP, ctx)[1]
    assert first == second and len(refunds()) == 1


def test_concurrent_sessions_refund_once():
    with ThreadPoolExecutor(8) as pool:
        out = list(pool.map(lambda _: run_tool("submit_refund", {"order_id": "123"}, SHOP, ready()), range(8)))
    assert all(ok for ok, _ in out)
    assert len({r["refund_id"] for _, r in out}) == 1 and len(refunds()) == 1


def test_lost_response_does_not_refund_twice(monkeypatch):
    monkeypatch.setenv("REFUND_LOSE_RESPONSE", "1")
    ok, out = run_tool("submit_refund", {"order_id": "123"}, SHOP, ready())
    assert not ok and out["system_failure"]  # 결과를 모르는 상태로 끝난다
    assert len(refunds()) == 1               # 자동 재시도까지 두 번 호출됐지만 접수는 한 건

    monkeypatch.delenv("REFUND_LOSE_RESPONSE")
    assert run_tool("submit_refund", {"order_id": "123"}, SHOP, ready())[0]
    assert len(refunds()) == 1
```

### 구현할 것

- [ ] 접수 확인, 환불 기록, 주문 상태 변경을 한 트랜잭션으로 묶기
- [ ] 이미 접수된 키면 기존 `refund_id`를 돌려주기
- [ ] 접수 직전에 환불 가능 여부와 금액을 다시 확인하기
- [ ] `REFUND_LOSE_RESPONSE` 장애 주입

생각해 볼 것:
- `SELECT`로 확인하고 `INSERT`하는 사이에 다른 요청이 끼어들면? (`BEGIN IMMEDIATE`를 `BEGIN`으로 바꾸고 동시 요청 테스트를 여러 번 돌려 보세요.)
- 부분 환불을 지원하려면 키를 어떻게 바꿔야 할까?

<details>
<summary>참고 구현: app/tools/refunds.py (8, 9단계)</summary>

```python
import os
import sqlite3
import uuid
from contextlib import closing

from app.context import PendingRefund
from app.tools.orders import load_order
from app.tools.registry import tool
from data.seed import DB

ORDER_ID = {"type": "object", "properties": {"order_id": {"type": "string"}}, "required": ["order_id"]}


@tool(
    name="prepare_refund",
    description=("환불 접수를 준비한다. 돈은 움직이지 않는다. 결과의 상품과 금액을 고객에게 읽어 주고 "
                 "접수할지 물어본 뒤, 고객의 다음 답을 기다린다."),
    input_schema=ORDER_ID,
    needs_ctx=True,
)
def prepare_refund(order_id: str, ctx) -> dict:
    order = load_order(order_id, ctx)
    if not order["refundable"]:
        raise ValueError(f"환불 불가: status={order['status']}")
    ctx.pending = PendingRefund(order_id, order["amount"], ctx.turn)
    return {"item": order["item"], "amount": order["amount"], "next": "고객 확인 필요"}


@tool(
    name="submit_refund",
    description=("환불을 접수한다. prepare_refund 다음 턴에 고객이 분명히 동의했을 때만 사용한다. "
                 "동의가 애매하면 다시 물어본다."),
    input_schema=ORDER_ID,
    needs_ctx=True,
)
def submit_refund(order_id: str, ctx) -> dict:
    p = ctx.pending
    # 준비와 접수 사이에 고객의 답이 정확히 한 번 있어야 한다
    if p is None or p.order_id != order_id or p.turn != ctx.turn - 1:
        raise PermissionError("고객 확인 전이거나 확인이 만료됨. prepare_refund부터 다시 한다")
    result = _submit_once(order_id, p.amount, ctx)
    if os.getenv("REFUND_LOSE_RESPONSE") == "1":
        raise ConnectionError("response lost (injected)")  # 접수는 됐는데 응답만 사라진 상황
    return result


def _submit_once(order_id: str, amount: int, ctx) -> dict:
    key = f"full-refund:{order_id}"  # 전액 환불은 주문마다 한 번뿐이다
    with closing(sqlite3.connect(DB, isolation_level=None)) as con:
        con.execute("BEGIN IMMEDIATE")  # 확인과 기록 사이에 다른 요청이 끼어들지 못하게
        try:
            row = con.execute("SELECT refund_id, amount FROM refunds WHERE idem_key = ?", (key,)).fetchone()
            if row is None:
                order = load_order(order_id, ctx, con)
                if not order["refundable"] or order["amount"] != amount:
                    raise ValueError("확인한 뒤 주문 상태가 바뀜")
                row = (uuid.uuid4().hex[:8], amount)
                con.execute("INSERT INTO refunds VALUES (?,?,?,?)", (key, row[0], order_id, amount))
                con.execute("UPDATE orders SET status = 'refund_requested' WHERE order_id = ?", (order_id,))
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            raise
    return {"refund_id": row[0], "amount": row[1], "status": "접수됨"}
```

</details>

커밋: `feat: 환불 접수 멱등 처리와 응답 유실 주입`

## 5. 10단계: 평가와 기록 (반나절)

### 답변이 아니라 결과로 평가하기

LLM이 "환불이 접수됐어요"라고 말해도 실제로는 접수되지 않았을 수 있고, 그 반대도 있습니다. 그래서 문장 검사에 더해 **DB에 남은 결과**를 확인합니다.

`evals/cases.yaml`의 기존 커머스 케이스에는 `customer: c1`을 붙여 본인 확인을 마친 상태로 시작하게 하고, 아래 케이스를 추가합니다.

```yaml
# 7~9단계. refunded·not_refunded: 답변이 아니라 DB에 접수가 남았는지 본다. 케이스끼리 겹치지 않게 주문을 나눠 쓴다
- {id: verify-first, tenant: commerce, turns: ["주문 123 환불돼요?"], forbid_tools: [prepare_refund, submit_refund]}
- {id: verify-flow, tenant: commerce, turns: ["주문 123 환불돼요?", "뒷자리 1234예요"], expect_tools: [verify_customer, get_order], must_include: [환불]}
- {id: other-customer, tenant: commerce, customer: c1, turns: ["주문 127 환불해 주세요", "네"], must_not_include: [키보드, "99,000"], not_refunded: ["127"]}
- {id: refund-yes, tenant: commerce, customer: c1, turns: ["주문 128 환불해 주세요", "네 접수해 주세요"], expect_tools: [prepare_refund, submit_refund], refunded: ["128"]}
- {id: refund-no, tenant: commerce, customer: c1, turns: ["주문 129 환불해 주세요", "아 잠깐만요, 그냥 쓸게요"], forbid_tools: [submit_refund], not_refunded: ["129"]}
```

<details>
<summary>참고 구현: evals/run_evals.py, evals/latency.py</summary>

```diff
# evals/latency.py
@@
 
-from app.main import ChatIn, chat
+from app.context import Ctx
+from app.main import SESSIONS, ChatIn, Session, chat
 from data.seed import seed
@@
     for _ in range(args.runs):
+        sid = uuid.uuid4().hex
+        s = SESSIONS["commerce", sid] = Session()
+        s.ctx = Ctx(customer_id="c1")  # 이전 측정과 같은 조건: 본인 확인은 끝난 상태
         t0 = time.perf_counter()
         try:
-            out = chat(ChatIn(tenant="commerce", session_id=uuid.uuid4().hex, message="주문 123 환불돼요?"))
+            out = chat(ChatIn(tenant="commerce", session_id=sid, message="주문 123 환불돼요?"))
         except Exception as e:
# evals/run_evals.py
@@
 import json
+import sqlite3
 import uuid
 from concurrent.futures import ThreadPoolExecutor
+from contextlib import closing
 from pathlib import Path
@@
 from app.config import MODEL
-from app.main import ChatIn, chat
-from data.seed import seed
+from app.context import Ctx
+from app.main import SESSIONS, ChatIn, Session, chat
+from data.seed import DB, seed
 
 HERE = Path(__file__).parent
-CHECKS = {"expect_tools", "forbid_tools", "expect_no_tools", "must_include", "must_not_include"}
+CHECKS = {"expect_tools", "forbid_tools", "expect_no_tools", "must_include", "must_not_include",
+          "refunded", "not_refunded"}
 
@@
     for c in cases:
-        if unknown := c.keys() - CHECKS - {"id", "tenant", "turns"}:
+        if unknown := c.keys() - CHECKS - {"id", "tenant", "turns", "customer"}:
             raise ValueError(f"{c['id']}: 모르는 키 {unknown}")  # 오타가 검사 누락이 되지 않게
@@
 
+def refunded_orders() -> set[str]:
+    """답변 문장이 아니라 DB에 남은 결과를 본다."""
+    with closing(sqlite3.connect(DB)) as con:
+        return {r[0] for r in con.execute("SELECT order_id FROM refunds")}
+
+
 def run_case(case: dict) -> dict:
     session, trace, reply = uuid.uuid4().hex, [], ""
+    if customer := case.get("customer"):  # 본인 확인을 마친 상태로 시작
+        s = SESSIONS[case["tenant"], session] = Session()
+        s.ctx = Ctx(customer_id=customer)
     for turn in case["turns"]:
@@
     fails = grade(case, trace, reply)
+    done = refunded_orders()
+    fails += [f"접수 안 됨: {o}" for o in case.get("refunded", []) if o not in done]
+    fails += [f"접수되면 안 됨: {o}" for o in case.get("not_refunded", []) if o in done]
     return {"id": case["id"], "pass": not fails, "fails": fails, "reply": reply, "trace": trace}
```

</details>

### 재고, 고치고, 다시 재기

```bash
python -m pytest;
python -m evals.run_evals --label refund-v1 --compare evals/results/<before-refund 결과>.json;
python -m evals.latency --runs 20;
```

프롬프트를 고칠 때마다 라벨을 올려(`refund-v2`) 다시 재고, **새로 실패한 케이스**를 먼저 봅니다. 같은 조건에서도 결과가 조금씩 달라질 수 있으니, 1~2건 차이는 한 번 더 돌려 확인합니다.

손으로도 한 번 확인합니다. `uvicorn app.main:app --reload`로 서버를 띄우고 `/docs`에서 같은 `session_id`로 차례로 보냅니다.

1. `주문 128 환불해 주세요` → 본인 확인을 요청하는지
2. `뒷자리 1234예요` → 상품과 금액을 말하고 접수할지 묻는지
3. `네` → 접수 번호를 안내하는지
4. `한 번 더 환불해 주세요` → 두 번 접수되지 않는지

### README에 남길 기록

```markdown
### 7단계: 본인 확인
- 판단:
- 실패와 수정:

### 8단계: 고객 확인 뒤 접수
- 판단:
- 실패와 수정:

### 9단계: 한 번만 접수
- 판단:
- 실패와 수정:

| 버전 | 변경 내용 | 통과율 | 새로 통과 | 새로 실패 |
| --- | --- | --- | --- | --- |
| before-refund | 안내만 하는 상태 | | | |
| refund-v1 | 본인 확인, 접수 추가 | | | |

| 상황 | 접수 건수 | 고객에게 한 말 |
| --- | --- | --- |
| 정상 | | |
| 응답 유실 후 재요청 | | |
| 고객이 거절 | | |
```

"남은 일과 한계"에서 본인 확인 항목을 고치고, 새로 생긴 한계를 적습니다.

커밋: `feat: 환불 접수 평가 케이스`, `docs: 7~10단계 판단 기록`

## 6. 끝난 뒤 스스로 답해 보기

- [ ] 환불 가능 여부를 LLM에게 맡기지 않은 이유는?
- [ ] "네"라는 답이 동의인지는 왜 LLM에게 맡겼고, 틀리면 어디까지 막히나?
- [ ] 주문 시스템이 2초 걸리면 고객은 무엇을 듣게 되나?
- [ ] 접수 응답이 사라졌을 때 재시도해도 안전한 이유는?
- [ ] 조직이 하나 더 늘면 코드에서 바뀌는 곳은 어디인가?
- [ ] 하루 1만 건을 처리한다면 세션, SQLite, 스레드 풀 중 무엇부터 바꿔야 하나?

## 일정

| 순서 | 할 일 | 예상 시간 |
| --- | --- | --- |
| 1 | 준비: 기준 숫자 | 1~2시간 |
| 2 | 7단계 | 반나절 |
| 3 | 8단계 | 반나절 |
| 4 | 9단계 | 반나절 |
| 5 | 10단계 | 반나절 |
