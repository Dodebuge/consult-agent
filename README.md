# consult-agent — 상담 에이전트 토이

커머스 환불 문의를 처리하는 작은 상담 에이전트입니다. 도구 호출, 정책 검색, 장애 내성, 조직별 설정, 평가 세트를 단계별로 붙였습니다.
만드는 과정은 [개발 가이드](06-toy-dev-guide.md)에 있습니다.

> **현재 상태:** 1~5단계를 구현했고 자동 테스트는 가짜 LLM으로 통과합니다. **실제 LLM으로는 아직 돌려 보지 않아** 평가 통과율과 지연 수치가 비어 있습니다.

## 구조

```
사용자 ──POST /chat──▶ FastAPI ──▶ 에이전트 루프 ──▶ LLM (Claude API)
                          │         │   ▲
                 tenants/*.yaml     ▼   │ tool_result
                              도구 레지스트리 (타임아웃·재시도·차단기)
                     ┌──────────┼──────────────┐
               주문 조회(SQLite)  정책 검색(BM25)  상담원 이관
```

| 경로 | 내용 |
| --- | --- |
| `app/main.py` | `/chat` 엔드포인트, 세션 |
| `app/agent.py` | 에이전트 루프, 대체 응답 |
| `app/config.py` | 환경변수, 조직 설정 검증 |
| `app/tools/` | 도구와 레지스트리, 장애 대응 |
| `tenants/`, `knowledge/` | 조직별 설정과 정책 문서 |
| `evals/` | 평가 세트, 지연 측정 |

## 실행

### 필요한 것

- Python 3.11 이상
- Claude API 크레딧 (테스트만 돌릴 때는 필요 없음). 다음 중 하나로 준비합니다.
  - **claude.ai Max 이상 구독(Max, Ultra, Team):** 매달 포함된 API 크레딧을 claude.ai의 Settings → Billing에서 Console 조직에 연결해 받습니다. 새 구독은 7일 뒤부터 받을 수 있습니다. ([안내](https://platform.claude.com/docs/en/about-claude/api-credits-for-subscribers))
  - **그 외(Free, Pro, Enterprise):** 구독에 API 크레딧이 없으므로 [Console](https://platform.claude.com/buy_credits)에서 따로 구매합니다.

### 설치와 실행

아래는 Git Bash 기준이고, macOS·Linux에서는 `.venv/bin/activate`를 씁니다.

```bash
python -m venv .venv
source .venv/Scripts/activate
pip install -r requirements.txt
cp .env.example .env            # ANTHROPIC_API_KEY를 채운다. ant auth login으로 로그인했다면 그 줄을 지운다
python -m data.seed             # 배송일이 오늘 기준이라 며칠 지나면 다시 실행
uvicorn app.main:app --reload
```

`http://localhost:8000/docs`에서 바로 호출해 볼 수 있습니다. 요청 형식은 다음과 같습니다.

```json
{"tenant": "commerce", "session_id": "s1", "message": "주문 123 환불돼요?"}
```

테스트는 API 키 없이 돌아갑니다.

```bash
python -m pytest
```

평가와 지연 측정은 실제 LLM을 호출하므로 비용이 듭니다.

```bash
python -m evals.run_evals --label prompt-v1
python -m evals.run_evals --label prompt-v2 --compare evals/results/<이전 결과>.json
python -m evals.latency --runs 20
ORDER_LATENCY_MS=2000 python -m evals.latency --runs 20
ORDER_FAIL_RATE=0.5 python -m evals.latency --runs 20
```

## 조직 추가

`tenants/<이름>.yaml`과 `knowledge/<이름>/*.md`만 추가하면 됩니다. `insurance` 조직은 `app/` 변경 없이 추가했습니다.
설정에 오타나 없는 도구, 없는 정책 폴더가 있으면 서버가 뜨지 않습니다.

## 단계별 기록

### 1단계: 에이전트 루프
- 판단: 환불 가능 여부는 LLM이 아니라 `get_order`가 계산한다. 날짜 계산은 틀리면 안 되는 규칙이다.
- 판단: 루프는 5번까지만 돈다. LLM 장애, 거절, 잘린 응답도 같은 대체 응답으로 끝내 다음 턴을 이어갈 수 있게 한다.
- 판단: 인증 오류처럼 운영자가 고쳐야 하는 문제는 대체 응답으로 숨기지 않고 오류로 올린다.

### 2단계: 정책 검색과 이관
- 판단: 임베딩 대신 BM25로 시작했다. 외부 API 없이 재현되고 점수로 실패 원인을 볼 수 있다.
- 한계: "해외 배송 관세"처럼 정책에 없는 질문에도 비슷한 문서가 검색된다. 무관한지 판단하는 일은 LLM 몫이라 평가 세트의 `no-policy`로 확인한다.
- 실패와 수정: 이관 로그를 `print`로 남기면 Windows 콘솔에서 이모지 때문에 예외가 날 수 있어 `logging`으로 바꿨다.

### 3단계: 장애 내성
- 판단: 주문 조회는 1.5초 타임아웃에 재시도 1회로, 최대 3초 안에 끝난다. 늦은 성공보다 빠른 안내가 낫다.
- 판단: "주문 없음"은 장애가 아니므로 차단기 실패로 세지 않는다.

### 4단계: 멀티 조직
- 판단: 루프·도구 실행·장애 처리는 공통, 프롬프트·도구 목록·정책·이관 규칙은 설정, 새 업무 시스템 연동만 코드로 둔다.
- 실패와 수정: 가이드 예시대로 이관 키워드에 "사람"을 넣으면 "보낸 사람만 환불되나요?"까지 이관된다. "사람 연결"처럼 구체적인 말로 바꾸고 테스트를 추가했다.

### 5단계: 평가 세트
- 판단: 결과가 결정적이고 실패 원인이 바로 보이는 문자열 검사로 시작했다.
- 판단: 통과율이 올라도 되던 것이 깨질 수 있어 `--compare`로 새로 실패한 케이스를 따로 본다.

## 숫자 (측정 전)

| 버전 | 변경 내용 | 통과율 | 새로 통과 | 새로 실패 |
| --- | --- | --- | --- | --- |
| prompt-v1 | 최초 | | | |

| 조건 | 전체 p50 | 전체 p95 | 도구 p95 | 대화가 깨진 횟수 |
| --- | --- | --- | --- | --- |
| 정상 | | | | |
| 주문 API 2초 지연 | | | | |
| 주문 API 50% 실패 | | | | |

## 남은 일과 한계

- 실제 LLM으로 평가와 지연 측정
- 6단계: WebSocket, 음성 (선택)
- 본인 확인이 없어 주문 번호만 알면 누구나 조회된다. 외부에 공개하면 안 된다.
- 세션은 메모리에만 있어 재시작하면 사라진다.
