from functools import lru_cache
from pathlib import Path

from rank_bm25 import BM25Okapi

from app.tools.registry import tool


def _load_chunks(folder: Path) -> list[dict]:
    chunks = []
    for path in sorted(folder.glob("*.md")):
        title, *parts = path.read_text(encoding="utf-8").split("\n## ")
        for part in parts:
            # 문서 제목을 붙여 "선물 환불"과 "환불"처럼 비슷한 절을 구분한다
            chunks.append({"doc": f"{path.stem}#{part.splitlines()[0].strip()}",
                           "text": f"{title.strip('# \n')} - {part.strip()}"})
    return chunks


def _tokenize(text: str) -> list[str]:
    # ponytail: 공백 + 2글자 n-gram. 동의어·띄어쓰기에 약하니 평가에서 검색 실패가 보이면 형태소 분석기나 임베딩으로.
    words = text.lower().split()
    return words + [w[i:i + 2] for w in words for i in range(len(w) - 1)]


class PolicyIndex:
    def __init__(self, folder: Path):
        self.chunks = _load_chunks(folder)
        if not self.chunks:
            raise ValueError(f"정책 문서가 없음: {folder}")
        self.bm25 = BM25Okapi([_tokenize(c["text"]) for c in self.chunks])

    def search(self, query: str, k: int = 3) -> list[dict]:
        scores = self.bm25.get_scores(_tokenize(query))
        ranked = sorted(zip(scores, self.chunks), key=lambda x: -x[0])[:k]
        return [{"doc": c["doc"], "score": round(float(s), 2), "text": c["text"]}
                for s, c in ranked if s > 0]


policy_index = lru_cache(PolicyIndex)  # 폴더마다 한 번만 만든다


@tool(
    name="search_policy",
    description=("정책 문서를 검색한다. 정책에 관한 답을 하기 전에 반드시 사용하고, "
                 "답변에는 근거 문서(doc)를 함께 말한다. 결과가 질문과 무관할 수 있으니 내용을 확인한다."),
    input_schema={"type": "object",
                  "properties": {"query": {"type": "string"}}, "required": ["query"]},
    needs_tenant=True,
)
def search_policy(query: str, tenant) -> dict:
    hits = policy_index(tenant.knowledge_dir).search(query)
    return {"hits": hits} if hits else {"hits": [], "note": "관련 정책 없음"}
