import time

import pytest
from conftest import call, text

from app.config import TENANTS
from app.tools.registry import run_tool
from app.tools.resilience import CircuitBreaker, call_guarded


def guard(fn, breaker=None, timeout_s=0.1, retries=1):
    return call_guarded(fn, {}, timeout_s=timeout_s, retries=retries, breaker=breaker or CircuitBreaker())


def test_timeout_is_bounded():
    t0 = time.perf_counter()
    with pytest.raises(TimeoutError):
        guard(lambda: time.sleep(0.5))
    assert time.perf_counter() - t0 < 0.4


def test_retry_recovers():
    results = [ConnectionError("x"), "ok"]

    def flaky():
        r = results.pop(0)
        if isinstance(r, Exception):
            raise r
        return r
    assert guard(flaky) == "ok"


def test_breaker_opens_then_recovers():
    breaker, calls = CircuitBreaker(threshold=2, cooldown=0.1), []

    def down():
        calls.append(1)
        raise ConnectionError("x")
    for _ in range(3):
        with pytest.raises((TimeoutError, ConnectionError)):
            guard(down, breaker, retries=0)
    assert len(calls) == 2  # 세 번째는 호출하지 않음
    time.sleep(0.15)
    assert guard(lambda: "ok", breaker) == "ok"
    assert breaker.failures == 0


def test_business_error_does_not_open_breaker():
    for _ in range(5):
        ok, out = run_tool("get_order", {"order_id": "999"}, TENANTS["commerce"])
        assert not ok and "LookupError" in out["error"]
    assert run_tool("get_order", {"order_id": "123"}, TENANTS["commerce"])[0]


def test_chat_survives_dead_order_api(llm, chat, monkeypatch):
    monkeypatch.setenv("ORDER_FAIL_RATE", "1")
    llm.script = [call("get_order", order_id="123"), text("지금 주문 시스템 확인이 늦어지고 있어요")]
    out = chat("주문 123 환불돼요?")
    assert "늦어지고" in out["reply"]
    assert [t["ok"] for t in out["trace"] if t["kind"] == "tool"] == [False]
