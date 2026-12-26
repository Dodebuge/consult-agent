import pytest

from app.tools.policy import policy_index
from app.config import TENANTS

INDEX = policy_index(TENANTS["commerce"].knowledge_dir)


@pytest.mark.parametrize("query,doc", [
    ("환불 기간", "refund#환불 기간"),
    ("선물 받은 상품 환불", "gift#선물 환불"),
    ("불량품 환불", "defect#불량품 환불과 교환"),
    ("반품 배송비 누가 내나요", "refund#반품 배송비"),
    ("사이즈 교환", "exchange#교환 기간"),
    ("배송지 변경", "shipping#배송지 변경"),
])
def test_right_doc_in_top3(query, doc):
    assert doc in [h["doc"] for h in INDEX.search(query)]


def test_no_match():
    assert INDEX.search("xyz") == []
