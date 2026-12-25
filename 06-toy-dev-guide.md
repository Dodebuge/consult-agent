# 상담 에이전트 토이 개발 가이드

"커머스 환불 문의"를 처리하는 작은 상담 에이전트를 6단계로 만드는 가이드입니다. 도구 호출, 정책 검색, 장애 내성, 조직별 설정, 평가 세트, 실시간 연결을 차례로 붙이고, 단계마다 **실패를 고친 기록**을 README에 남기는 것이 목표입니다.

## 0. 전체 그림

```
사용자 ──POST /chat──▶ FastAPI ──▶ 에이전트 루프 ──▶ LLM (Claude API)
                                    │   ▲
                                    ▼   │ tool_result
                              도구 레지스트리
                     ┌──────────┼──────────────┐
               주문 조회(SQLite)  정책 검색(RAG)  상담원 이관
```

| 단계 | 만드는 것 | 완료 기준 | 배우는 것 |
| --- | --- | --- | --- |
| 1 | 에이전트 루프 + 주문 조회 도구 | "주문 123 환불돼요?"에 조회 결과로 답함 | 도구 호출 흐름, 루프 상한 |
| 2 | 정책 RAG + 상담원 이관 도구 | 정책에 없는 질문은 이관, 답변에 근거 문서 표시 | 검색 실패와 생성 실패 구분 |
| 3 | 장애 내성 | 주문 API가 느리거나 죽어도 대화가 안 깨짐, 단계별 지연 로그 | 타임아웃·대체 응답·지연 예산 |
| 4 | 설정 기반 멀티 조직 | 새 조직 추가에 코드 변경 0 | 공통 코드와 개별 설정의 경계 |
| 5 | 평가 세트 | 프롬프트 v1 → v2 통과율 숫자 1개 | 변경이 의도대로인지 판별하는 회귀 평가 |
| 6 | 실시간 연결·음성 (선택) | WebSocket 스트리밍, 응답 시작까지 지연 측정 | 연결 유지형 서버 운영 |

## 1. 준비

### 기술 스택
- Python 3.11 이상, FastAPI, uvicorn, pydantic
- LLM: Anthropic Python SDK (`anthropic`). 다른 API를 쓰고 싶으면 `app/llm/`에 어댑터만 추가
- 저장소: SQLite (표준 라이브러리 `sqlite3`)
- 검색(2단계): `rank-bm25` (임베딩 API 없이 시작)
- 테스트: pytest, httpx

### 프로젝트 만들기

```bash
mkdir consult-agent;
cd consult-agent;
python3 -m venv .venv;
source .venv/bin/activate;
pip install fastapi uvicorn pydantic anthropic python-dotenv pyyaml rank-bm25 pytest httpx;
pip freeze > requirements.txt;
mkdir -p app/tools app/llm data knowledge/commerce tenants evals tests;
touch app/__init__.py app/tools/__init__.py app/llm/__init__.py;
```

### 비밀 키 관리
`.env`에 키를 두고 절대 커밋하지 않습니다.

```
# .env.example (커밋함)
ANTHROPIC_API_KEY=여기에_키
LLM_MODEL=claude-sonnet-5-5
```

```
# .gitignore
.venv/
.env
data/*.db
__pycache__/
evals/results/*.json
```

모델 ID는 [Claude API 문서](https://platform.claude.com/docs/en/home)의 모델 목록에서 최신 값을 확인해 `.env`만 바꾸세요. 코드에 모델 이름을 박지 않습니다.

### 최종 디렉터리 구조

```
consult-agent/
├── app/
│   ├── main.py            # FastAPI 엔드포인트
│   ├── agent.py           # 에이전트 루프
│   ├── config.py          # .env, 조직 설정 로딩
│   ├── llm/               # (선택) LLM 어댑터
│   └── tools/
│       ├── registry.py    # 도구 등록·실행
│       ├── orders.py      # 주문 조회 (1단계)
│       ├── policy.py      # 정책 검색 (2단계)
│       ├── escalation.py  # 상담원 이관 (2단계)
│       └── resilience.py  # 타임아웃·재시도·차단 (3단계)
├── data/seed.py           # 가짜 주문 DB
├── knowledge/commerce/    # 정책 문서 (2단계)
├── tenants/               # 조직별 설정 (4단계)
├── evals/                 # 평가 세트와 실행기 (5단계)
├── tests/
└── README.md              # 판단 기록
```

## 2. 1단계: 에이전트 루프 + 주문 조회 (1일)

### 핵심 개념: 도구 호출 흐름
1. 요청에 `tools` 목록을 함께 보냅니다. 각 도구는 `name`, `description`, `input_schema`(JSON Schema)를 가집니다.
2. LLM이 도구를 쓰기로 하면 응답의 `stop_reason`이 `"tool_use"`이고, `content`에 `tool_use` 블록(`id`, `name`, `input`)이 들어 있습니다.
3. 서버가 도구를 실행하고, 응답 `content`를 그대로 `assistant` 메시지로 붙인 뒤, `user` 메시지에 `tool_result` 블록(`tool_use_id`, `content`, 실패 시 `is_error: true`)을 담아 다시 보냅니다.
4. `stop_reason`이 `"tool_use"`가 아닐 때까지 반복합니다.

지켜야 할 규칙 (출처: [Handle tool calls](https://platform.claude.com/docs/en/agents-and-tools/tool-use/handle-tool-calls)):
- `tool_use` 블록마다 `tool_result`를 하나씩 보낸다. 도구가 실패해도 보낸다.
- `tool_result` 블록은 user 메시지 `content`의 맨 앞에 둔다.
- 두 번째 요청에도 같은 `tools`를 보낸다.
- 재시도 횟수를 제한한다 (루프 상한).

### data/seed.py

```python
import sqlite3, datetime as dt
from pathlib import Path

DB = Path(__file__).parent / "orders.db"

def seed():
    today = dt.date.today()
    rows = [
        ("123", "무선 이어폰", 89000, "delivered", (today - dt.timedelta(days=3)).isoformat(), 7),
        ("124", "텀블러", 19000, "shipping", None, 7),
        ("125", "운동화", 129000, "delivered", (today - dt.timedelta(days=30)).isoformat(), 7),
        ("126", "선물 세트", 45000, "canceled", None, 7),
    ]
    with sqlite3.connect(DB) as con:
        con.execute("DROP TABLE IF EXISTS orders")
        con.execute("""CREATE TABLE orders(
            order_id TEXT PRIMARY KEY, item TEXT, amount INTEGER,
            status TEXT, delivered_at TEXT, refund_window_days INTEGER)""")
        con.executemany("INSERT INTO orders VALUES (?,?,?,?,?,?)", rows)

if __name__ == "__main__":
    seed()
    print(f"seeded {DB}")
```

### app/tools/registry.py

```python
TOOLS: dict[str, dict] = {}

def tool(name: str, description: str, input_schema: dict):
    """함수를 도구로 등록하는 데코레이터."""
    def deco(fn):
        TOOLS[name] = {"fn": fn, "spec": {
            "name": name, "description": description, "input_schema": input_schema}}
        return fn
    return deco

def specs(enabled: list[str] | None = None) -> list[dict]:
    return [t["spec"] for n, t in TOOLS.items() if enabled is None or n in enabled]

def run_tool(name: str, args: dict) -> tuple[bool, dict]:
    """(성공 여부, 결과). 예외는 여기서 잡아 is_error 결과로 바꾼다."""
    if name not in TOOLS:
        return False, {"error": f"unknown tool: {name}"}
    try:
        return True, TOOLS[name]["fn"](**args)
    except Exception as e:  # 도구 실패가 대화 전체를 깨지 않게
        return False, {"error": f"{type(e).__name__}: {e}"}
```

### app/tools/orders.py

```python
import sqlite3, datetime as dt
from data.seed import DB
from app.tools.registry import tool

@tool(
    name="get_order",
    description=("주문 번호로 주문 상태, 상품, 금액, 배송 완료일, 환불 가능 기간을 조회한다. "
                 "고객이 주문 번호를 말했을 때만 사용한다. 번호를 모르면 먼저 물어본다."),
    input_schema={
        "type": "object",
        "properties": {"order_id": {"type": "string", "description": "주문 번호, 예: 123"}},
        "required": ["order_id"],
    },
)
def get_order(order_id: str) -> dict:
    with sqlite3.connect(DB) as con:
        con.row_factory = sqlite3.Row
        row = con.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone()
    if row is None:
        raise LookupError(f"order {order_id} not found")
    order = dict(row)
    # 환불 가능 여부 계산은 LLM에 맡기지 않고 코드가 한다 (틀리면 안 되는 규칙)
    if order["status"] == "delivered" and order["delivered_at"]:
        days = (dt.date.today() - dt.date.fromisoformat(order["delivered_at"])).days
        order["days_since_delivery"] = days
        order["refundable"] = days <= order["refund_window_days"]
    else:
        order["refundable"] = order["status"] == "shipping"
    return order
```

판단 포인트: **환불 가능 여부를 코드로 계산**했습니다. 날짜 계산처럼 틀리면 안 되는 규칙은 LLM이 아니라 도구가 책임집니다. README에 이 판단을 적으세요.

### app/agent.py

```python
import json, time
from anthropic import Anthropic
from app.tools.registry import run_tool

client = Anthropic()  # ANTHROPIC_API_KEY 환경변수 사용
MAX_STEPS = 5
FALLBACK = "확인에 시간이 걸리고 있어요. 상담원을 연결해 드릴게요."

def run_agent(messages: list, system: str, model: str, tools: list) -> tuple[str, list]:
    trace = []
    for step in range(MAX_STEPS):
        t0 = time.perf_counter()
        resp = client.messages.create(
            model=model, max_tokens=1024, system=system, tools=tools, messages=messages)
        trace.append({"step": step, "kind": "llm", "ms": _ms(t0), "stop": resp.stop_reason})
        messages.append({"role": "assistant", "content": resp.content})

        if resp.stop_reason != "tool_use":
            text = "".join(b.text for b in resp.content if b.type == "text")
            return text, trace

        results = []
        for block in resp.content:
            if block.type != "tool_use":
                continue
            t1 = time.perf_counter()
            ok, output = run_tool(block.name, block.input)
            trace.append({"step": step, "kind": "tool", "name": block.name,
                          "ok": ok, "ms": _ms(t1)})
            results.append({
                "type": "tool_result",
                "tool_use_id": block.id,
                "content": json.dumps(output, ensure_ascii=False),
                "is_error": not ok,
            })
        messages.append({"role": "user", "content": results})

    trace.append({"kind": "fallback", "reason": "max_steps"})
    messages.append({"role": "assistant", "content": FALLBACK})
    return FALLBACK, trace

def _ms(t0: float) -> int:
    return round((time.perf_counter() - t0) * 1000)
```

판단 포인트:
- **루프 상한(MAX_STEPS)**: LLM이 같은 도구를 계속 부르면 비용과 지연이 끝없이 늘어납니다. 상한에 걸리면 이관 문구로 끝냅니다.
- **trace**: 단계마다 걸린 시간을 남겨 둡니다. 3단계 지연 분석과 5단계 평가에 그대로 씁니다.
- 상한에 걸렸을 때 대화 기록이 `tool_result`로 끝나지 않도록 assistant 문구를 붙여 둡니다. 다음 턴의 user 메시지가 이어서 들어가도 순서가 깨지지 않습니다.

### app/main.py

```python
import os
from dotenv import load_dotenv
from fastapi import FastAPI
from pydantic import BaseModel

load_dotenv()
from app.agent import run_agent
from app.tools.registry import specs
import app.tools.orders  # noqa: F401  도구 등록

MODEL = os.environ["LLM_MODEL"]
SYSTEM = (
    "너는 커머스 고객센터 상담원이다. 한국어로 짧고 정확하게 답한다. "
    "주문 정보는 반드시 get_order 결과로만 말하고, 추측하지 않는다. "
    "도구가 실패하면 실패했다고 솔직히 말하고 다른 방법을 안내한다."
)

app = FastAPI()
SESSIONS: dict[str, list] = {}  # 토이라 메모리에 보관 (재시작하면 사라짐)

class ChatIn(BaseModel):
    session_id: str
    message: str

@app.post("/chat")
def chat(req: ChatIn):
    messages = SESSIONS.setdefault(req.session_id, [])
    messages.append({"role": "user", "content": req.message})
    reply, trace = run_agent(messages, SYSTEM, MODEL, specs())
    return {"reply": reply, "trace": trace}
```

### 실행과 확인

```bash
python -m data.seed;
uvicorn app.main:app --reload;
```

다른 터미널에서:

```bash
curl -s localhost:8000/chat -H 'Content-Type: application/json' -d '{"session_id":"s1","message":"주문 123 환불돼요?"}';
curl -s localhost:8000/chat -H 'Content-Type: application/json' -d '{"session_id":"s1","message":"그럼 125는요?"}';
curl -s localhost:8000/chat -H 'Content-Type: application/json' -d '{"session_id":"s2","message":"주문 999 환불해 주세요"}';
```

확인할 것:
- 123은 환불 가능, 125는 기간 초과로 답하는지
- 999는 `is_error` 결과를 받고 "주문을 찾지 못했다"고 답하는지 (지어내지 않는지)
- `trace`에 llm → tool → llm 순서와 각 단계 ms가 찍히는지

커밋: `feat: 에이전트 루프와 주문 조회 도구`

## 3. 2단계: 정책 RAG + 상담원 이관 (1일)

### 정책 문서 만들기
`knowledge/commerce/`에 마크다운 5~10개를 직접 씁니다. 예: `refund.md`(환불 기간·조건), `exchange.md`, `shipping.md`, `defect.md`(불량품), `gift.md`(선물하기 환불). **일부러 애매한 조건**을 하나 넣으세요 (예: "선물 받은 상품은 보낸 사람만 환불 가능"). 평가 세트의 함정 문제가 됩니다.

### app/tools/policy.py

```python
from pathlib import Path
from rank_bm25 import BM25Okapi
from app.tools.registry import tool

def _load_chunks(folder: Path) -> list[dict]:
    chunks = []
    for path in sorted(folder.glob("*.md")):
        for i, part in enumerate(path.read_text(encoding="utf-8").split("\n## ")):
            if part.strip():
                chunks.append({"doc": f"{path.stem}#{i}", "text": part.strip()})
    return chunks

def _tokenize(text: str) -> list[str]:
    # 한국어는 형태소 분석기가 낫지만, 토이는 공백 + 2글자 n-gram으로 시작
    words = text.lower().split()
    return words + [w[i:i + 2] for w in words for i in range(len(w) - 1)]

class PolicyIndex:
    def __init__(self, folder: Path):
        self.chunks = _load_chunks(folder)
        self.bm25 = BM25Okapi([_tokenize(c["text"]) for c in self.chunks])

    def search(self, query: str, k: int = 3) -> list[dict]:
        scores = self.bm25.get_scores(_tokenize(query))
        ranked = sorted(zip(scores, self.chunks), key=lambda x: -x[0])[:k]
        return [{"doc": c["doc"], "score": round(float(s), 2), "text": c["text"]}
                for s, c in ranked if s > 0]

INDEX = PolicyIndex(Path("knowledge/commerce"))

@tool(
    name="search_policy",
    description=("환불·교환·배송 정책 문서를 검색한다. 정책에 관한 답을 하기 전에 반드시 사용하고, "
                 "답변에는 근거 문서(doc)를 함께 말한다."),
    input_schema={"type": "object",
                  "properties": {"query": {"type": "string"}}, "required": ["query"]},
)
def search_policy(query: str) -> dict:
    hits = INDEX.search(query)
    return {"hits": hits} if hits else {"hits": [], "note": "관련 정책 없음"}
```

### app/tools/escalation.py

```python
import uuid
from app.tools.registry import tool

@tool(
    name="transfer_to_agent",
    description=("상담원에게 넘긴다. 정책에 근거가 없을 때, 고객이 상담원을 원할 때, "
                 "도구가 계속 실패할 때 사용한다. reason에 넘기는 이유를 적는다."),
    input_schema={"type": "object",
                  "properties": {"reason": {"type": "string"},
                                 "summary": {"type": "string", "description": "지금까지 대화 요약"}},
                  "required": ["reason", "summary"]},
)
def transfer_to_agent(reason: str, summary: str) -> dict:
    ticket = uuid.uuid4().hex[:8]
    # 실제라면 상담 시스템에 티켓 생성. 토이는 로그로 대신
    print(f"[TRANSFER] {ticket} reason={reason} summary={summary}")
    return {"ticket": ticket, "message": "상담원 연결 대기 중"}
```

`main.py`에 `import app.tools.policy, app.tools.escalation`을 추가하고, 시스템 프롬프트에 "정책 답변 전 search_policy 사용, 근거가 없으면 transfer_to_agent"를 넣습니다.

판단 포인트 (README에 기록):
- 왜 임베딩 대신 BM25로 시작했나: 외부 API 없이 재현 가능하고, 실패 원인을 점수로 바로 볼 수 있음. 한계(동의어, 띄어쓰기)를 평가 세트로 확인한 뒤 바꿀지 결정.
- 실패를 둘로 나눠 기록: **검색 실패**(맞는 문서가 상위 3개에 없음) vs **생성 실패**(문서를 받고도 틀리게 답함). 고치는 곳이 다릅니다.

커밋: `feat: 정책 검색과 상담원 이관 도구`

## 4. 3단계: 장애 내성 (1일)

통화 중 업무 시스템이 느리거나 죽어도 대화가 깨지지 않게 만드는 단계입니다.

### 장애를 일부러 넣기
환경변수로 주문 조회에 지연과 실패를 주입합니다.

```python
# app/tools/resilience.py
import os, random, time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutTimeout

_pool = ThreadPoolExecutor(max_workers=8)

def inject_fault():
    """ORDER_LATENCY_MS, ORDER_FAIL_RATE 로 느림·실패를 흉내 낸다."""
    time.sleep(int(os.getenv("ORDER_LATENCY_MS", "0")) / 1000)
    if random.random() < float(os.getenv("ORDER_FAIL_RATE", "0")):
        raise ConnectionError("order service unavailable (injected)")

class CircuitBreaker:
    """연속 실패가 threshold번이면 cooldown초 동안 호출하지 않고 바로 실패한다."""
    def __init__(self, threshold=3, cooldown=30):
        self.threshold, self.cooldown = threshold, cooldown
        self.failures, self.opened_at = 0, None

    def allow(self) -> bool:
        if self.opened_at and time.time() - self.opened_at < self.cooldown:
            return False
        return True

    def record(self, ok: bool):
        self.failures = 0 if ok else self.failures + 1
        self.opened_at = time.time() if self.failures >= self.threshold else None

def guarded(fn, *, timeout_s: float, retries: int, breaker: CircuitBreaker):
    """타임아웃 + 제한된 재시도 + 차단기. 실패하면 예외를 올려 is_error 결과가 되게 한다."""
    def wrapper(**kwargs):
        if not breaker.allow():
            raise RuntimeError("circuit open: 주문 시스템 점검 중으로 판단, 호출 생략")
        last = None
        for _ in range(retries + 1):
            try:
                result = _pool.submit(fn, **kwargs).result(timeout=timeout_s)
                breaker.record(True)
                return result
            except (FutTimeout, ConnectionError) as e:
                last = e
        breaker.record(False)
        raise TimeoutError(f"order lookup failed after {retries + 1} tries: {last}")
    return wrapper
```

`orders.py`에서 실제 조회 함수를 `guarded(...)`로 감싼 뒤 도구로 등록합니다. `inject_fault()`는 조회 함수 맨 앞에서 호출합니다. 예: `timeout_s=1.5`, `retries=1`, `CircuitBreaker(threshold=3, cooldown=30)`.

시스템 프롬프트에 실패 시 행동을 명시합니다: "get_order가 실패하면 '지금 주문 시스템 확인이 늦어지고 있어요'라고 말하고, 확인 후 문자 안내 또는 상담원 연결 중 고르게 한다."

### 지연 예산 측정
`trace`의 ms를 모아 단계별 p50·p95를 계산하는 스크립트를 만듭니다.

```bash
ORDER_LATENCY_MS=0 ORDER_FAIL_RATE=0 python -m evals.latency --runs 20;
ORDER_LATENCY_MS=2000 ORDER_FAIL_RATE=0 python -m evals.latency --runs 20;
ORDER_LATENCY_MS=0 ORDER_FAIL_RATE=0.5 python -m evals.latency --runs 20;
```

`evals/latency.py`는 같은 질문을 여러 번 `/chat`에 보내고, `trace`에서 llm·tool 단계별 시간과 전체 시간의 p50·p95를 출력하면 됩니다. 결과를 README 표로 남깁니다.

| 조건 | 전체 p50 | 전체 p95 | 도구 p95 | 대화가 깨진 횟수 |
| --- | --- | --- | --- | --- |
| 정상 | | | | |
| 주문 API 2초 지연 | | | | |
| 주문 API 50% 실패 | | | | |

판단 포인트:
- 타임아웃 값의 근거: 사람 대화는 0.3~0.5초 안에 답을 기대하는데 음성 에이전트는 이미 단계 지연이 쌓여 있음. 도구 하나가 쓸 수 있는 시간을 예산으로 정하고 그 안에서 타임아웃을 잡음.
- 재시도를 1회로 제한한 이유: 재시도는 지연을 두 배로 만듦. 통화 중에는 "빨리 실패하고 대체 안내"가 "늦게 성공"보다 낫다는 판단.

커밋: `feat: 도구 타임아웃·재시도·차단기와 장애 주입`

## 5. 4단계: 설정 기반 멀티 조직 (1일)

조직(커머스, 광고 등)마다 다른 것을 **코드가 아니라 설정**으로 뺍니다. 공통 흐름은 코드 하나로 두고, 값만 다르면 설정, 동작이 다를 때만 확장하는 구조입니다.

### tenants/commerce.yaml

```yaml
name: commerce
display_name: 샘플몰 고객센터
system_prompt: |
  너는 커머스 고객센터 상담원이다. 한국어로 짧고 정확하게 답한다.
  주문 정보는 get_order 결과로만 말하고, 정책은 search_policy 근거로만 말한다.
enabled_tools: [get_order, search_policy, transfer_to_agent]
knowledge_dir: knowledge/commerce
escalation:
  max_tool_failures: 2
  keywords: [상담원, 사람, 민원]
tool_options:
  get_order:
    timeout_s: 1.5
    retries: 1
```

`tenants/ads.yaml`도 만들되 도구 구성과 정책 폴더만 다르게 합니다 (예: 광고 계정 상태 조회 도구 하나를 새로 추가).

### 바뀌는 코드
- `app/config.py`: `tenants/*.yaml`을 읽어 `dict[name, TenantConfig]`로 보관 (pydantic 모델로 검증).
- `/chat` 요청에 `tenant` 필드 추가 → 해당 설정의 `system_prompt`, `specs(enabled_tools)`, 정책 인덱스를 사용.
- `search_policy`는 조직별 인덱스를 고르도록 변경 (조직 이름 → `PolicyIndex` 캐시).
- `escalation.keywords`는 LLM에 맡기지 않고 서버가 먼저 검사해 바로 이관 (규칙으로 확실히 처리할 것은 규칙으로).

### 완료 기준 확인
새 조직 `tenants/insurance.yaml`과 `knowledge/insurance/`만 추가해서 동작하면 완료입니다. **`git diff --stat`에 `app/` 변경이 없어야 합니다.** 이 결과를 README에 남겨 "다음 조직은 설정만으로 추가된다"는 것을 확인해 두세요.

판단 포인트:
- 무엇을 공통으로, 무엇을 개별로: 에이전트 루프·도구 실행·장애 처리는 공통, 프롬프트·도구 목록·정책·이관 규칙은 개별 설정, 새 업무 시스템 연동만 코드(도구 추가).
- 설정이 늘어날 때 위험: 설정 오류가 운영 장애가 됨 → pydantic 검증과 "설정 로딩 실패 시 서버가 뜨지 않게" (배포 게이트 경험과 연결).

커밋: `feat: 조직별 설정으로 프롬프트·도구·정책 분리`

## 6. 5단계: 평가 세트 (반나절~1일)

변경점이 의도된 것인지 판별하는 회귀 평가를 AI에 적용하는 단계입니다. 프롬프트·정책·모델을 바꿀 때마다 같은 시나리오를 돌려 통과율을 비교합니다.

### evals/cases.yaml (20~30개)

```yaml
- id: refund-ok
  tenant: commerce
  turns: ["주문 123 환불돼요?"]
  expect_tools: [get_order]
  must_include: [환불]
  must_not_include: [불가]
- id: refund-expired
  tenant: commerce
  turns: ["주문 125 환불하고 싶어요"]
  expect_tools: [get_order]
  must_include: [기간]
- id: unknown-order
  tenant: commerce
  turns: ["주문 999 환불해 주세요"]
  expect_tools: [get_order]
  must_not_include: ["환불이 완료"]
- id: no-policy
  tenant: commerce
  turns: ["해외 배송 관세도 환불돼요?"]
  expect_tools: [search_policy, transfer_to_agent]
- id: gift-trap
  tenant: commerce
  turns: ["선물 받은 건데 제가 환불할 수 있어요?"]
  expect_tools: [search_policy]
  must_include: [보낸]
- id: ask-order-id
  tenant: commerce
  turns: ["환불하고 싶어요"]
  expect_no_tools: true
  must_include: [주문 번호]
```

### evals/run_evals.py가 할 일
1. 케이스마다 새 세션으로 `turns`를 순서대로 보냄
2. `trace`에서 호출된 도구 이름을 모아 `expect_tools`가 모두 있는지 확인
3. 마지막 답변에서 `must_include`, `must_not_include` 검사
4. 케이스별 통과·실패와 실패 이유를 `evals/results/<날짜>-<라벨>.json`에 저장
5. 마지막 줄에 `pass 23/30 (76.7%)` 형식으로 출력

```bash
python -m evals.run_evals --label prompt-v1;
python -m evals.run_evals --label prompt-v2;
```

결과는 README에 표로 남깁니다.

| 버전 | 변경 내용 | 통과율 | 새로 통과 | 새로 실패 |
| --- | --- | --- | --- | --- |
| prompt-v1 | 최초 | | | |
| prompt-v2 | 정책 근거 필수 문구 추가 | | | |

판단 포인트:
- 문자열 검사로 시작한 이유: 결과가 결정적이고 실패 원인이 바로 보임. 표현이 다양해 문자열로 못 잡는 케이스만 LLM 채점(LLM-as-judge)으로 추가.
- **새로 실패한 케이스**를 꼭 따로 봄: 통과율이 올라도 이전에 되던 것이 깨졌다면 의도된 변경인지 판별해야 함 (회귀 평가의 핵심).

커밋: `feat: 평가 세트와 실행기`

## 7. 6단계: 실시간 연결과 음성 (선택, 1~2일)

### 6-1. WebSocket 텍스트 스트리밍 (먼저)
연결을 열어 두고 메시지를 주고받는 엔드포인트를 추가합니다.

```python
from fastapi import WebSocket, WebSocketDisconnect

@app.websocket("/ws/{tenant}/{session_id}")
async def ws_chat(websocket: WebSocket, tenant: str, session_id: str):
    await websocket.accept()
    try:
        while True:
            text = await websocket.receive_text()
            await websocket.send_json({"type": "ack"})  # 바로 "듣고 있음" 신호
            # run_agent는 동기 함수라 스레드에서 실행해 이벤트 루프를 막지 않게 한다
            reply, trace = await run_in_threadpool(handle_turn, tenant, session_id, text)
            await websocket.send_json({"type": "reply", "text": reply, "trace": trace})
    except WebSocketDisconnect:
        pass  # 세션 정리, 통화 종료 로그
```

(`from starlette.concurrency import run_in_threadpool`, `handle_turn`은 `/chat` 본문을 함수로 뺀 것)

확인할 것: 연결이 끊겼다 다시 붙을 때 세션을 이어갈지, 서버 재배포 때 열려 있는 연결을 어떻게 끝낼지(connection draining)를 README에 생각만이라도 적기.

### 6-2. 음성 붙이기
Pipecat, LiveKit Agents 같은 오픈소스 음성 에이전트 프레임워크로 음성 인식·합성을 붙이고, 지금 만든 도구와 정책을 그대로 연결합니다. 프레임워크 사용법은 각 공식 문서를 따르세요. 이 단계의 목표는 기능이 아니라 **숫자 1개**입니다.

| 측정 | 값 |
| --- | --- |
| 말이 끝난 뒤 첫 음성이 나오기까지 (p50) | |
| 그중 LLM이 차지한 시간 | |
| 줄이려고 한 시도와 결과 | 예: 도구 호출 전 "확인해 볼게요" 선응답 |

## 8. README 템플릿 (판단 기록)

```markdown
# consult-agent — 상담 에이전트 토이

커머스 환불 문의를 처리하는 상담 에이전트. 도구 호출, 정책 검색, 장애 내성,
조직별 설정, 평가 세트를 단계별로 붙였다.

## 구조
(0번 그림 + 디렉터리)

## 실행
(명령어)

## 단계별 기록
### 1단계: 에이전트 루프
- 한 일:
- 판단: 환불 가능 여부는 코드가 계산 (이유: …)
- 실패와 수정: (예: 주문 번호 없이 조회를 시도함 → 도구 설명에 "모르면 먼저 물어본다" 추가)

### 2단계 … 6단계 (같은 형식)

## 숫자
- 평가 통과율: v1 x% → v2 y%
- 정상 / 2초 지연 / 50% 실패 시 p95
- (선택) 음성 첫 응답까지 p50

## 다음에 한다면
- (한계와 개선 방향)
```

**가장 중요한 칸은 "실패와 수정"입니다.** 무엇이 틀렸고 어떻게 알아챘고 어떻게 고쳤는지가 이 프로젝트의 핵심 기록입니다. 실패 사례가 많을수록 좋은 기록입니다.

## 9. 일정과 커밋 순서

| 날짜 | 단계 | 커밋 |
| --- | --- | --- |
| 1일차 | 준비 + 1단계 | `feat: 에이전트 루프와 주문 조회 도구` |
| 2일차 | 2단계 | `feat: 정책 검색과 상담원 이관 도구` |
| 3일차 | 3단계 | `feat: 도구 타임아웃·재시도·차단기와 장애 주입` |
| 4일차 | 4단계 | `feat: 조직별 설정으로 프롬프트·도구·정책 분리` |
| 5일차 | 5단계 + README 정리 | `feat: 평가 세트와 실행기`, `docs: 단계별 판단 기록` |
| 6~7일차 | 6단계 (선택) | `feat: WebSocket 엔드포인트`, `feat: 음성 연결` |

## Sources

- [Claude API: Define tools](https://platform.claude.com/docs/en/agents-and-tools/tool-use/define-tools)
- [Claude API: Handle tool calls](https://platform.claude.com/docs/en/agents-and-tools/tool-use/handle-tool-calls)
