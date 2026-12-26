"""평가 세트를 돌려 통과율을 낸다. 실제 LLM을 호출하므로 비용이 든다."""
import argparse
import datetime as dt
import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

from app.config import MODEL
from app.main import ChatIn, chat
from data.seed import seed

HERE = Path(__file__).parent
CHECKS = {"expect_tools", "forbid_tools", "expect_no_tools", "must_include", "must_not_include"}


def load_cases() -> list[dict]:
    cases = yaml.safe_load((HERE / "cases.yaml").read_text(encoding="utf-8"))
    for c in cases:
        if unknown := c.keys() - CHECKS - {"id", "tenant", "turns"}:
            raise ValueError(f"{c['id']}: 모르는 키 {unknown}")  # 오타가 검사 누락이 되지 않게
    if len({c["id"] for c in cases}) != len(cases):
        raise ValueError("케이스 id 중복")
    return cases


def grade(case: dict, trace: list, reply: str) -> list[str]:
    """실패 이유 목록. 비어 있으면 통과."""
    used = {t["name"] for t in trace if t["kind"] == "tool"}
    flat = "".join(reply.split())
    fails = [f"대체 응답: {t['reason']}" for t in trace if t["kind"] == "fallback"]
    fails += [f"도구 안 씀: {n}" for n in case.get("expect_tools", []) if n not in used]
    fails += [f"쓰면 안 되는 도구: {n}" for n in case.get("forbid_tools", []) if n in used]
    if case.get("expect_no_tools") and used:
        fails.append(f"도구를 씀: {sorted(used)}")
    fails += [f"없음: {s}" for s in case.get("must_include", []) if "".join(s.split()) not in flat]
    fails += [f"있으면 안 됨: {s}" for s in case.get("must_not_include", []) if "".join(s.split()) in flat]
    return fails


def run_case(case: dict) -> dict:
    session, trace, reply = uuid.uuid4().hex, [], ""
    for turn in case["turns"]:
        out = chat(ChatIn(tenant=case["tenant"], session_id=session, message=turn))
        trace += out["trace"]
        reply = out["reply"]
    fails = grade(case, trace, reply)
    return {"id": case["id"], "pass": not fails, "fails": fails, "reply": reply, "trace": trace}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", required=True)
    ap.add_argument("--compare", type=Path, help="이전 결과 JSON. 새로 통과·실패한 케이스를 보여준다")
    args = ap.parse_args()
    before = json.loads(args.compare.read_text(encoding="utf-8")) if args.compare else None

    seed()
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(run_case, load_cases()))
    for r in results:
        print("PASS" if r["pass"] else "FAIL", r["id"], *r["fails"], sep="  ")

    out = HERE / "results" / f"{dt.datetime.now():%Y%m%d-%H%M%S}-{args.label}.json"
    out.write_text(json.dumps({"label": args.label, "model": MODEL, "results": results},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    print("저장:", out)
    if before:
        old = {r["id"]: r["pass"] for r in before["results"]}
        print("새로 통과:", [r["id"] for r in results if r["pass"] and old.get(r["id"]) is False])
        print("새로 실패:", [r["id"] for r in results if not r["pass"] and old.get(r["id"])])
    n = sum(r["pass"] for r in results)
    print(f"pass {n}/{len(results)} ({n / len(results):.1%})")


if __name__ == "__main__":
    main()
