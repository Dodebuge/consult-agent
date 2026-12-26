import os
import threading

from dotenv import load_dotenv
from fastapi import FastAPI
from pydantic import BaseModel, Field

load_dotenv()
import app.tools  # noqa: E402,F401  도구 등록
from app.agent import run_agent  # noqa: E402
from app.tools.registry import specs  # noqa: E402

MODEL = os.environ["LLM_MODEL"]
SYSTEM = (
    "너는 커머스 고객센터 상담원이다. 한국어로 짧고 정확하게 답한다. "
    "주문 정보는 반드시 get_order 결과로만 말하고, 추측하지 않는다. "
    "정책 질문은 답하기 전에 search_policy로 찾고, 근거 문서 이름을 함께 말한다. "
    "정책에 근거가 없으면 지어내지 말고 transfer_to_agent로 넘긴다. "
    "get_order가 시스템 문제로 실패하면 '지금 주문 시스템 확인이 늦어지고 있어요'라고 말하고, "
    "확인 후 문자 안내와 상담원 연결 중에서 고르게 한다."
)

app = FastAPI()


class Session:
    def __init__(self):
        self.messages: list = []
        self.lock = threading.Lock()  # 같은 세션의 동시 요청이 대화 순서를 섞지 않게


# ponytail: 메모리 보관이라 재시작하면 사라지고 계속 쌓인다. 운영이면 만료 있는 외부 저장소로.
SESSIONS: dict[str, Session] = {}


class ChatIn(BaseModel):
    session_id: str = Field(min_length=1, max_length=100)
    message: str = Field(min_length=1, max_length=2000)


@app.post("/chat")
def chat(req: ChatIn):
    session = SESSIONS.setdefault(req.session_id, Session())
    with session.lock:
        session.messages.append({"role": "user", "content": req.message})
        reply, trace = run_agent(session.messages, SYSTEM, MODEL, specs())
    return {"reply": reply, "trace": trace}
