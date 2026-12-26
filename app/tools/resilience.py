import os
import random
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutTimeout

# ponytail: 타임아웃이 나도 이미 도는 스레드는 못 멈춘다. 실제 API는 HTTP 클라이언트 자체 타임아웃도 함께 건다.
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
        return self.opened_at is None or time.monotonic() - self.opened_at >= self.cooldown

    def record(self, ok: bool):
        self.failures = 0 if ok else self.failures + 1
        self.opened_at = time.monotonic() if self.failures >= self.threshold else None


def call_guarded(fn, kwargs: dict, *, timeout_s: float, retries: int, breaker: CircuitBreaker):
    """타임아웃 + 제한된 재시도 + 차단기. 시스템 장애는 TimeoutError/ConnectionError로 올린다."""
    if not breaker.allow():
        raise ConnectionError("circuit open: 시스템 점검 중으로 판단, 호출 생략")
    last = None
    for _ in range(retries + 1):
        future = _pool.submit(fn, **kwargs)
        try:
            result = future.result(timeout=timeout_s)
        except (FutTimeout, ConnectionError) as e:
            future.cancel()
            last = e
        except Exception:
            breaker.record(True)  # "주문 없음" 같은 업무 오류는 시스템이 살아 있다는 뜻
            raise
        else:
            breaker.record(True)
            return result
    breaker.record(False)
    raise TimeoutError(f"failed after {retries + 1} tries: {type(last).__name__} {last}")
