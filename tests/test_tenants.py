import json

import pytest
from conftest import call, text
from pydantic import ValidationError

from app import main
from app.agent import FALLBACK, HANDOFF
from app.config import TENANTS, TenantConfig
from app.tools.registry import run_tool


def test_each_tenant_gets_own_tools_and_policy(llm, chat):
    llm.script = [call("search_policy", query="환불"), text("네")]
    chat("충전금 환불돼요?", tenant="ads")
    req = llm.requests[-1]
    assert [t["name"] for t in req["tools"]] == TENANTS["ads"].enabled_tools
    assert req["system"] == TENANTS["ads"].system_prompt
    hits = json.loads(req["messages"][-1]["content"][0]["content"])["hits"]
    assert hits[0]["doc"].startswith("billing#")


def test_disabled_tool_is_blocked():
    assert not run_tool("get_order", {"order_id": "123"}, TENANTS["ads"])[0]


def test_sessions_are_separate_per_tenant(llm, chat):
    llm.script = [text("네")]
    chat("안녕")
    chat("안녕", tenant="ads")
    assert len(llm.requests[-1]["messages"]) == 1
    assert len(main.SESSIONS) == 2


def test_keyword_transfers_without_llm(llm, chat):
    out = chat("상담원 바꿔 주세요")
    assert out["reply"] == HANDOFF and llm.requests == []


def test_sender_question_is_not_a_keyword(llm, chat):
    llm.script = [text("네, 보낸 사람만 가능해요")]
    assert chat("선물 보낸 사람만 환불되나요?")["reply"] != HANDOFF


def test_repeated_outage_transfers(llm, chat, monkeypatch):
    monkeypatch.setenv("ORDER_FAIL_RATE", "1")
    llm.script = [call("get_order", order_id="123")]
    out = chat("주문 123 환불돼요?")
    assert out["reply"] == FALLBACK and len(llm.requests) == 2


def test_not_found_is_not_an_outage(llm, chat):
    llm.script = [call("get_order", order_id="998"), call("get_order", order_id="999"), text("둘 다 없어요")]
    assert chat("998이나 999 환불해 주세요")["reply"] == "둘 다 없어요"


def test_unknown_tenant_404():
    from fastapi.testclient import TestClient
    r = TestClient(main.app).post("/chat", json={"tenant": "x", "session_id": "s", "message": "안녕"})
    assert r.status_code == 404


@pytest.mark.parametrize("bad", [
    {"enabled_tools": ["no_such_tool"]},
    {"knowledge_dir": "knowledge/none"},
    {"typo_key": 1},
    {"tool_options": {"get_order": {"timeout_s": -1}}},
])
def test_bad_config_fails_at_load(bad):
    good = TENANTS["commerce"].model_dump()
    TenantConfig(**good)
    with pytest.raises((ValidationError, ValueError)):
        TenantConfig(**{**good, **bad})
