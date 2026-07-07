---
name: kb-ingest
description: 새 문서(PDF 또는 doxa zip)를 지식베이스에 인제스트한다. /kb-ingest {경로} [--doc-id id] [--dry-run]. 배치는 여러 경로를 주면 문서 직렬로 처리. 산출은 kb/docs/{doc_id}/* (draft) + 검수 대기열.
---

# /kb-ingest — 문서 인제스트

입력 1건 = PDF(집, mock-doxa 경유) 또는 doxa zip(회사). 모든 LLM 판단은 스크립트 내부 게이트웨이에서 일어난다 — **이 세션은 문서 본문을 읽지 않는다** (오류 원인 확인 때만 예외적으로 해당 구간만).

## 절차 (문서 1건)

1. **doc_id 결정**: `{제1저자성}{연도}_{슬러그}` ASCII 소문자 (예: `satoh2025_gnp_pp`). PDF 파일명·첫 페이지에서 유도하되 불확실하면 사용자에게 확인. 기존 `kb/docs/*/card.yaml` title과 대조해 **중복이면 중단**하고 사용자에게 보고.
2. **스테이징**: PDF면 `uv run python adapters/mock_doxa.py {pdf} --out data/doxa_out/{doc_id}/` (오염 주입 기본 켜짐 유지). zip이면 `uv run python adapters/doxa_zip.py {zip} --out data/doxa_out/{doc_id}/`.
3. **(선택) 비용 사전 확인**: 사용자가 요청했거나 새 문서 유형이면 `uv run python -m engine.ingest --src data/doxa_out/{doc_id} --doc-id {doc_id} --dry-run` 으로 호출 계획을 먼저 보고.
4. **인제스트**: `uv run python -m engine.ingest --src data/doxa_out/{doc_id} --doc-id {doc_id} [--model sonnet]`
   - 내부: corpus 승격(불변 보호+계약 교차검증) → 결정적 파싱 → LLM 컬럼매핑 번들 1회 → 결정적 전개 → 미매칭 재료 있을 때만 정규화 1회 → 카드 1회 → 검증·티어 분류.
   - 실패(exit≠0) 시 조용히 재시도하지 말고 stderr 원인을 사용자에게 보고.
5. **보고**: stdout 요약 + `kb/docs/{doc_id}/metrics.json`의 실측(호출 수·토큰·비용 USD)을 그대로 인용해 보고. 검수 대기열(`kb/review/{doc_id}.md`) 유무와 항목 수, 자동확정/검수 분할 수, 레지스트리 델타 유무를 함께.

## 배치 (여러 문서)

**반드시 문서 직렬로** — 앞 문서의 인제스트가 끝난 뒤 다음을 시작한다. 병렬 실행·서브에이전트 fan-out 금지(설계 제약). 각 문서 후 누적 비용을 확인하고, 배치 비용 상한(기본 10 USD)에 접근하면 멈추고 사용자에게 보고. 배치 전 첫 1편은 --dry-run으로 계획을 보인 뒤 진행하는 것을 권장.

## 후처리

- 인제스트 완료 문서들은 `git add corpus/{doc_id} kb/docs/{doc_id} kb/review kb/metrics.jsonl` 후 커밋 제안 (사용자 승인 필요).
- 검수 대기열이 생겼으면 `/kb-review {doc_id}` 를 안내.
