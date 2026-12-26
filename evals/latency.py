"""같은 질문을 여러 번 보내 단계별 p50·p95를 잰다. 장애 주입 환경변수가 먹도록 서버 없이 같은 프로세스에서 부른다."""
import argparse
import sys
import time
import uuid
from statistics import quantiles

from app.main import ChatIn, chat
from data.seed import seed


def pct(ms: list) -> str:
    if len(ms) < 2:
        return f"n={len(ms)}"
    q = quantiles(ms, n=100, method="inclusive")
    return f"p50 {q[49]:.0f}ms  p95 {q[94]:.0f}ms  (n={len(ms)})"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=20)
    args = ap.parse_args()
    seed()
    total, steps, broken, handoff = [], {"llm": [], "tool": []}, [], 0
    for _ in range(args.runs):
        t0 = time.perf_counter()
        try:
            out = chat(ChatIn(tenant="commerce", session_id=uuid.uuid4().hex, message="주문 123 환불돼요?"))
        except Exception as e:
            broken.append(repr(e))
            continue
        total.append((time.perf_counter() - t0) * 1000)
        handoff += any(t["kind"] == "fallback" for t in out["trace"])
        for t in out["trace"]:
            if t["kind"] in steps:
                steps[t["kind"]].append(t["ms"])
    print("전체 ", pct(total))
    print("llm  ", pct(steps["llm"]))
    print("도구 ", pct(steps["tool"]))
    print(f"깨진 대화 {len(broken)}/{args.runs}, 대체 응답 {handoff}/{args.runs}")
    if broken:
        sys.exit(f"첫 오류: {broken[0]}")


if __name__ == "__main__":
    main()
