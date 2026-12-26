from app.tools.registry import tool

# 토이라 코드에 둔 가짜 데이터. 실제라면 광고 시스템 API를 부른다.
ACCOUNTS = {
    "A-1": {"status": "active", "balance": 120000},
    "A-2": {"status": "paused", "balance": 0, "paused_reason": "충전금 소진"},
}


@tool(
    name="get_ad_account",
    description="광고 계정 번호로 상태와 충전금 잔액을 조회한다. 번호를 모르면 먼저 물어본다.",
    input_schema={"type": "object",
                  "properties": {"account_id": {"type": "string", "description": "계정 번호, 예: A-1"}},
                  "required": ["account_id"]},
)
def get_ad_account(account_id: str) -> dict:
    if account_id not in ACCOUNTS:
        raise LookupError(f"account {account_id} not found")
    return {"account_id": account_id, **ACCOUNTS[account_id]}
