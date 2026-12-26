from app.tools.resilience import CircuitBreaker, call_guarded

TOOLS: dict[str, dict] = {}


def tool(name: str, description: str, input_schema: dict, *, timeout_s: float = 5, retries: int = 0):
    """함수를 도구로 등록하는 데코레이터. 모든 도구는 타임아웃과 차단기를 거친다."""
    def deco(fn):
        TOOLS[name] = {"fn": fn, "breaker": CircuitBreaker(),
                       "options": {"timeout_s": timeout_s, "retries": retries}, "spec": {
            "name": name, "description": description, "input_schema": input_schema}}
        return fn
    return deco


def specs() -> list[dict]:
    return [t["spec"] for t in TOOLS.values()]


def run_tool(name: str, args: dict) -> tuple[bool, dict]:
    """(성공 여부, 결과). 예외는 여기서 잡아 is_error 결과로 바꾼다."""
    if name not in TOOLS:
        return False, {"error": f"unknown tool: {name}"}
    t = TOOLS[name]
    try:
        return True, call_guarded(t["fn"], args, breaker=t["breaker"], **t["options"])
    except Exception as e:  # 도구 실패가 대화 전체를 깨지 않게
        return False, {"error": f"{type(e).__name__}: {e}"}
