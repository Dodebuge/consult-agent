from collections import defaultdict

from app.tools.resilience import CircuitBreaker, call_guarded

TOOLS: dict[str, dict] = {}
DEFAULT_OPTIONS = {"timeout_s": 5, "retries": 0}
# 조직마다 타임아웃이 달라서, 한 조직의 실패가 다른 조직을 막지 않게 차단기를 나눈다
BREAKERS: dict[tuple[str, str], CircuitBreaker] = defaultdict(CircuitBreaker)


def tool(name: str, description: str, input_schema: dict, *, needs_tenant: bool = False):
    """함수를 도구로 등록하는 데코레이터. needs_tenant면 조직 설정을 tenant 인자로 받는다."""
    def deco(fn):
        TOOLS[name] = {"fn": fn, "needs_tenant": needs_tenant, "spec": {
            "name": name, "description": description, "input_schema": input_schema}}
        return fn
    return deco


def specs(enabled: list[str]) -> list[dict]:
    return [TOOLS[n]["spec"] for n in enabled]


def run_tool(name: str, args: dict, tenant) -> tuple[bool, dict]:
    """(성공 여부, 결과). 예외는 여기서 잡아 is_error 결과로 바꾼다. system_failure는 업무 오류와 장애를 구분한다."""
    if name not in tenant.enabled_tools:
        return False, {"error": f"unknown tool: {name}"}
    t = TOOLS[name]
    options = tenant.tool_options[name].model_dump() if name in tenant.tool_options else DEFAULT_OPTIONS
    if t["needs_tenant"]:
        args = {**args, "tenant": tenant}
    try:
        return True, call_guarded(t["fn"], args, breaker=BREAKERS[tenant.name, name], **options)
    except (TimeoutError, ConnectionError) as e:
        return False, {"error": f"{type(e).__name__}: {e}", "system_failure": True}
    except Exception as e:  # 도구 실패가 대화 전체를 깨지 않게
        return False, {"error": f"{type(e).__name__}: {e}"}
