import os
from types import SimpleNamespace as NS

import pytest
from fastapi.testclient import TestClient

os.environ.setdefault("LLM_MODEL", "fake-model")

from app import agent, main  # noqa: E402
from app.tools.registry import TOOLS  # noqa: E402
from app.tools.resilience import CircuitBreaker  # noqa: E402
from data import seed  # noqa: E402


def text(t, stop="end_turn"):
    return NS(stop_reason=stop, content=[NS(type="text", text=t)])


def call(name, _id="t1", **args):
    return NS(stop_reason="tool_use", content=[NS(type="tool_use", id=_id, name=name, input=args)])


@pytest.fixture(autouse=True)
def clean_state():
    seed.seed()
    for t in TOOLS.values():
        t["breaker"] = CircuitBreaker()


@pytest.fixture
def llm(monkeypatch):
    """준비한 응답을 차례로 돌려주는 가짜 LLM. 마지막 응답은 반복된다. .requests에 받은 요청이 남는다."""
    fake = NS(script=[], requests=[])

    def create(**kw):
        fake.requests.append({**kw, "messages": list(kw["messages"])})
        r = fake.script.pop(0) if len(fake.script) > 1 else fake.script[0]
        if isinstance(r, Exception):
            raise r
        return r

    monkeypatch.setattr(agent, "client", NS(messages=NS(create=create)))
    return fake


@pytest.fixture
def chat():
    main.SESSIONS.clear()
    client = TestClient(main.app)

    def send(message, **extra):
        r = client.post("/chat", json={"session_id": "s", "message": message, **extra})
        assert r.status_code == 200, r.text
        return r.json()
    return send
