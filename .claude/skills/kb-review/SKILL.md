---
name: kb-review
description: 인제스트된 문서의 검수 대기 항목을 사람과 대화하며 확정한다. /kb-review [{doc_id}]. 표 단위로 page_image 원본↔grid↔파생 레코드를 3단 대조. 이 스킬만이 page_image를 연다. 확정·병합·재빌드까지.
---

# /kb-review — human-in-the-loop 검수

검수 단위는 **표**(레코드 낱개 아님). 입력: `kb/review/{doc_id}.md`(tier-2만 적재된 대기열) + `kb/docs/{doc_id}/*`. doc_id 생략 시 대기열이 있는 문서 목록을 보여주고 고르게 한다. **page_image를 여는 유일한 경로가 이 스킬이다** — 다른 워크플로에서 이미지를 열었다면 그건 버그다.

## 대화 프로토콜 (블록 = 표 하나, 한 번에 하나)

`kb/review/{doc_id}.md`의 블록 순서대로:

1. **원본**: `corpus/{doc_id}/page_image/page_{N}.jpeg` 를 Read로 띄운다.
2. **grid**: `kb/docs/{doc_id}/tables/p{N}-t{ID}.json` 의 grid를 마크다운 표로 렌더.
3. **파생 레코드**: 그 표의 검수 대상 레코드를 열 단위로 요약(sample·property·unit·value_raw·conditions·secondary·flags).

셋을 나란히 제시하고, 대기열에 기록된 **검수 사유(플래그)별로 짚는다**:
- `superscript_loss_candidate` / `superscript_recovered`: 이미지의 실제 지수 표기와 value 대조 — 다르면 그 자리에서 수정.
- `mapping_low_confidence` / 전치 표: 컬럼 방향·단위 배정이 이미지와 맞는지.
- `new_canonical_id`(레지스트리 델타): canonical ID·synonyms·class가 적절한지.
- `secondary_ambiguous`: 표의 Ref. 열·각주로 문헌 인용값 여부 판정.
- 각주(corpus 계약에 전용 타입 없음, doxa에서 유래한 스키마 특성): 이미지에서 각주 유무를 직접 확인해 conditions 전파 누락 검사.
- `property_extra`: 자유 문자열 물성명이 적절한지, 반복 등장하면 properties.yaml 등록 후보로 메모.

사용자 "ok" 또는 수정 지시를 받는다.

## 수정 반영 규칙

- 수정은 그 자리에서 `kb/docs/{doc_id}/records.yaml`(또는 registry_delta.yaml)에 반영. **value_raw는 불변** — 전사가 틀렸으면 value_raw가 아니라 grid 원본을 의심하고 이미지 기준으로 레코드의 value 필드만 수정 + review_note 기록.
- 수치 분해를 바꿨으면 `uv run python -m engine.parse_values "{value_raw}"` 재실행으로 뽑는다(손계산 금지).

## 확정 (표 블록 통과 시마다)

```
uv run python -m engine.apply_review --doc {doc_id} --confirm-table {p{N}-t{ID}}
```
(일부만: `--confirm-records`, 기각: `--reject-records --reason`). 내부에서 check_records 재검증 후 전이되므로 exit 0 확인. 델타 승인은 `--confirm-delta {id|all}` (직렬 병합). 전 블록 종료 후:

```
uv run python -m engine.apply_review --doc {doc_id} --finalize
```

부분 통과 허용 — 미확정 레코드가 남으면 finalize하지 않고 대기열 파일을 남겨 미완료가 보이게 한다. 끝나면 확정/기각/보류 수와 병합된 레지스트리 델타를 보고하고 커밋을 제안한다.
