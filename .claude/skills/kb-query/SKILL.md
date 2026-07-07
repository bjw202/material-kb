---
name: kb-query
description: 지식베이스에 근거(출처 앵커) 있는 질의를 한다. /kb-query {연구 질문}. 수치는 코드 필터, 본문은 카드 라우팅+동의어 grep, 답변엔 (문서,페이지,표) 앵커 필수·갭 1급 출력.
---

# /kb-query — 에이전트형 질의

CLAUDE.md 답변 규칙 5개조가 그대로 적용된다. 자유 대화 중의 연구 질문에도 이 절차를 쓴다.

## 절차

1. **질문 분해**: 요구 물성(수치 조건), 재료 제약, 요구 산출(후보 제안/메커니즘 설명/데이터 비교)로 나눈다.
2. **수치 필터 (코드)**: `uv run python -m engine.query_records --property {id} [--min/--max] [--material {canonical}] [--status confirmed]` — 물성별로 실행. 부족하면 `--status all`로 draft 포함(답변에 미검수 표기). LLM이 records.yaml을 직접 읽지 않는다.
3. **카드 라우팅**: `kb/docs/*/card.yaml` 전체를 읽고(~200토큰/편) 관련 문서를 고른다. key_claims의 앵커를 후보 근거로 수집.
4. **본문 탐색 (메커니즘)**: 레지스트리 동의어 확장(`uv run python engine/match_registry.py {이름}` 또는 config/materials.yaml synonyms) → 후보 문서의 `kb/docs/{doc_id}/text.md`를 grep → 메커니즘 문단을 해당 구간만 Read(페이지 앵커 `<!-- page:N -->` 확인). 어휘 불일치로 못 찾으면 동의어 재확장 → sections.yaml 태그 → 최후수단으로 후보 논문 text.md 통째 읽기.
5. **갭 체크**: 질문이 요구하는 (재료×물성) 조합 중 레코드 0건인 칸, 모순값(gap_report의 contradiction) 확인 — `uv run python -m engine.gap_report` 결과 활용.
6. **합성**: 후보/수치(전부 앵커 인용, value_raw 병기 권장) + 메커니즘(본문 인용, 페이지 앵커) + **갭·모순 명시** + 갭에서 도출한 리서치 제안(`/kb-research` 연결).

## 금지

- 앵커 없는 수치 주장, 코퍼스 밖 지식을 코퍼스 근거처럼 제시(일반 지식은 "코퍼스 밖 일반 지식" 딱지), draft를 confirmed처럼 인용, page_image 열기.
