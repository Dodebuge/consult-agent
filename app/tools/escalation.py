import logging
import uuid

from app.tools.registry import tool


@tool(
    name="transfer_to_agent",
    description=("상담원에게 넘긴다. 정책에 근거가 없을 때, 고객이 상담원을 원할 때, "
                 "도구가 계속 실패할 때 사용한다. reason에 넘기는 이유를 적는다."),
    input_schema={"type": "object",
                  "properties": {"reason": {"type": "string"},
                                 "summary": {"type": "string", "description": "지금까지 대화 요약"}},
                  "required": ["reason", "summary"]},
)
def transfer_to_agent(reason: str, summary: str) -> dict:
    ticket = uuid.uuid4().hex[:8]
    # 실제라면 상담 시스템에 티켓을 만든다. 토이는 로그로 대신한다.
    logging.warning("[TRANSFER] %s reason=%s summary=%s", ticket, reason, summary)
    return {"ticket": ticket, "message": "상담원 연결 대기 중"}
