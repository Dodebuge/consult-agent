"""환경변수와 조직 설정. 설정이 틀리면 import 단계에서 실패해 서버가 뜨지 않는다."""
import os
from pathlib import Path

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field, model_validator

import app.tools  # noqa: F401  도구 등록 (enabled_tools 검증에 필요)
from app.tools.policy import policy_index
from app.tools.registry import TOOLS

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")
MODEL = os.environ["LLM_MODEL"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")  # 설정 키 오타를 잡는다


class Escalation(Strict):
    max_tool_failures: int = Field(2, ge=1)  # 한 턴에서 허용하는 시스템 장애 횟수
    keywords: list[str] = []


class ToolOptions(Strict):
    timeout_s: float = Field(5, gt=0)
    retries: int = Field(0, ge=0, le=3)


class TenantConfig(Strict):
    name: str
    display_name: str
    system_prompt: str
    enabled_tools: list[str]
    knowledge_dir: Path
    escalation: Escalation = Escalation()
    tool_options: dict[str, ToolOptions] = {}

    @model_validator(mode="after")
    def check(self):
        if unknown := set(self.enabled_tools) - TOOLS.keys():
            raise ValueError(f"등록되지 않은 도구: {unknown}")
        if unused := self.tool_options.keys() - set(self.enabled_tools):
            raise ValueError(f"켜지 않은 도구의 옵션: {unused}")
        self.knowledge_dir = ROOT / self.knowledge_dir
        policy_index(self.knowledge_dir)  # 정책 문서가 없으면 여기서 실패한다
        return self


def load_tenants(folder: Path) -> dict[str, TenantConfig]:
    tenants = {}
    for path in sorted(folder.glob("*.yaml")):
        t = TenantConfig(**yaml.safe_load(path.read_text(encoding="utf-8")))
        if t.name != path.stem:
            raise ValueError(f"{path.name}: name이 파일 이름과 다름 ({t.name})")
        tenants[t.name] = t
    if not tenants:
        raise ValueError(f"조직 설정이 없음: {folder}")
    return tenants


TENANTS = load_tenants(ROOT / "tenants")
