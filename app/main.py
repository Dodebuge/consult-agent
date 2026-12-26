import threading

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from app.agent import run_agent
from app.config import MODEL, TENANTS

app = FastAPI()


class Session:
    def __init__(self):
        self.messages: list = []
        self.lock = threading.Lock()  # 같은 세션의 동시 요청이 대화 순서를 섞지 않게


# ponytail: 메모리 보관이라 재시작하면 사라지고 계속 쌓인다. 운영이면 만료 있는 외부 저장소로.
SESSIONS: dict[tuple[str, str], Session] = {}


class ChatIn(BaseModel):
    tenant: str
    session_id: str = Field(min_length=1, max_length=100)
    message: str = Field(min_length=1, max_length=2000)


@app.post("/chat")
def chat(req: ChatIn):
    tenant = TENANTS.get(req.tenant)
    if tenant is None:
        raise HTTPException(404, f"unknown tenant: {req.tenant}")
    session = SESSIONS.setdefault((req.tenant, req.session_id), Session())
    with session.lock:
        session.messages.append({"role": "user", "content": req.message})
        reply, trace = run_agent(session.messages, tenant, MODEL)
    return {"reply": reply, "trace": trace}
