import json

import anthropic
import httpx2
import pytest
from conftest import call, text
from fastapi.testclient import TestClient

from app import main
from app.agent import FALLBACK, MAX_STEPS
from app.tools.orders import get_order


@pytest.fixture
def chat():
    main.SESSIONS.clear()
    client = TestClient(main.app)

    def send(message, **extra):
        r = client.post("/chat", json={"session_id": "s", "message": message, **extra})
        assert r.status_code == 200, r.text
        return r.json()
    return send


def last_result(llm):
    return llm.requests[-1]["messages"][-1]["content"][0]


@pytest.mark.parametrize("order_id,refundable", [("123", True), ("124", True), ("125", False), ("126", False)])
def test_refundable(order_id, refundable):
    assert get_order(order_id=order_id)["refundable"] is refundable


def test_tool_result_goes_back_to_llm(llm, chat):
    llm.script = [call("get_order", order_id="123"), text("환불 가능해요")]
    out = chat("주문 123 환불돼요?")
    assert out["reply"] == "환불 가능해요"
    assert [t["kind"] for t in out["trace"]] == ["llm", "tool", "llm"]
    r = last_result(llm)
    assert r["tool_use_id"] == "t1" and not r["is_error"] and json.loads(r["content"])["refundable"]


def test_unknown_order_is_error(llm, chat):
    llm.script = [call("get_order", order_id="999"), text("주문을 찾지 못했어요")]
    chat("주문 999 환불해 주세요")
    assert last_result(llm)["is_error"]


def test_loop_limit(llm, chat):
    llm.script = [call("get_order", order_id="123")]
    out = chat("무한 반복")
    assert out["reply"] == FALLBACK and len(llm.requests) == MAX_STEPS


@pytest.mark.parametrize("bad", [
    text("", "refusal"),
    text("잘린 답", "max_tokens"),
    anthropic.APIConnectionError(request=httpx2.Request("POST", "http://x")),
])
def test_llm_failure_keeps_conversation(llm, chat, bad):
    llm.script = [bad]
    assert chat("안녕")["reply"] == FALLBACK
    llm.script = [text("네")]
    assert chat("다시")["reply"] == "네"
    assert [m["role"] for m in llm.requests[-1]["messages"]] == ["user", "assistant", "user"]


def test_unexpected_error_rolls_back_turn(llm, chat):
    llm.script = [RuntimeError("설정 오류")]
    with pytest.raises(RuntimeError):
        chat("안녕")
    assert main.SESSIONS["s"].messages == []
