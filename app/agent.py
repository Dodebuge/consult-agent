import json
import time

import anthropic

from app.tools.escalation import transfer_to_agent
from app.tools.registry import run_tool, specs

# SDK 기본 타임아웃은 10분이라 상담용으로 줄인다.
client = anthropic.Anthropic(timeout=30, max_retries=1)
MAX_STEPS = 5
FALLBACK = "확인에 시간이 걸리고 있어요. 상담원을 연결해 드릴게요."
HANDOFF = "상담원을 연결해 드릴게요. 잠시만 기다려 주세요."


def run_agent(messages: list, tenant, model: str) -> tuple[str, list]:
    """messages 끝의 user 메시지에 답한다. 어떻게 끝나든 messages는 다음 턴을 이어갈 수 있는 상태다."""
    trace = []
    start = len(messages)
    question = messages[-1]["content"]
    if any(k in question for k in tenant.escalation.keywords):
        # 상담원 요청은 LLM 판단에 맡기지 않고 규칙으로 바로 넘긴다
        transfer_to_agent(reason="keyword", summary=question)
        trace.append({"kind": "tool", "name": "transfer_to_agent", "ok": True, "ms": 0})
        messages.append({"role": "assistant", "content": HANDOFF})
        return HANDOFF, trace
    try:
        return _loop(messages, tenant, model, trace), trace
    except (anthropic.APIConnectionError, anthropic.RateLimitError, anthropic.InternalServerError) as e:
        return _fallback(messages, trace, type(e).__name__), trace
    except Exception:
        # 인증·잘못된 요청 등은 숨기지 않고 올린다. 이번 턴은 기록에서 지운다.
        del messages[start - 1:]
        raise


def _loop(messages, tenant, model, trace) -> str:
    tools = specs(tenant.enabled_tools)
    failures = 0
    for step in range(MAX_STEPS):
        t0 = time.perf_counter()
        resp = client.messages.create(
            model=model, max_tokens=8000, system=tenant.system_prompt, tools=tools, messages=messages,
            output_config={"effort": "low"})  # 짧은 상담 답변이라 지연을 우선한다
        trace.append({"step": step, "kind": "llm", "ms": _ms(t0), "stop": resp.stop_reason})

        if resp.stop_reason != "tool_use":
            text = "".join(b.text for b in resp.content if b.type == "text")
            if resp.stop_reason != "end_turn" or not text:
                # 거절·잘린 응답은 미완성 tool_use가 섞일 수 있어 기록에 남기지 않는다
                return _fallback(messages, trace, f"stop:{resp.stop_reason}")
            messages.append({"role": "assistant", "content": resp.content})
            return text

        messages.append({"role": "assistant", "content": resp.content})
        results = []
        for block in resp.content:
            if block.type != "tool_use":
                continue
            t1 = time.perf_counter()
            ok, output = run_tool(block.name, block.input, tenant)
            failures += output.get("system_failure", False)
            trace.append({"step": step, "kind": "tool", "name": block.name,
                          "ok": ok, "ms": _ms(t1)})
            results.append({
                "type": "tool_result",
                "tool_use_id": block.id,
                "content": json.dumps(output, ensure_ascii=False),
                "is_error": not ok,
            })
        messages.append({"role": "user", "content": results})
        if failures >= tenant.escalation.max_tool_failures:
            return _fallback(messages, trace, "tool_failures")
    return _fallback(messages, trace, "max_steps")


def _fallback(messages: list, trace: list, reason: str) -> str:
    trace.append({"kind": "fallback", "reason": reason})
    transfer_to_agent(reason=reason, summary="자동 이관")  # 연결해 준다고 말했으니 실제로 넘긴다
    messages.append({"role": "assistant", "content": FALLBACK})
    return FALLBACK


def _ms(t0: float) -> int:
    return round((time.perf_counter() - t0) * 1000)
