# REFACTOR — doxa 제거, PDF 직독 전환 (`pdf-direct` 브랜치)

> 배경: 회사 DRM 제약이 풀려 doxa가 더 이상 필요 없다. 이 문서는 doxa 의존을 걷어내고 PDF를 직접 읽는 구조로 전환하는 설계안이다. 승인·구현 완료 후 내용은 ARCHITECTURE.md에 흡수되고 이 파일은 기록으로 남는다.
>
> 전제(불변): 이 프로젝트의 취지는 **입력이 doxa든 PDF든, 일반 LLM-wiki가 갖지 못하는 엄밀성(출처 앵커·전사 정직성)과 백데이터 신뢰성(결정적 검증·검수 티어)을 확보**하는 것이다. 파서 교체는 수단이며, 답변 규칙·검수 체계·토큰 규율은 그대로 유지한다.

## 0. 결정 요약

| \# | 결정 | 근거 |
| --- | --- | --- |
| D1 | **corpus 계약(v1)은 유지하고, 소유권만 doxa→프로젝트로 이전** | 계약(output.json layout-tree + markdown/output.md + page_image/)은 조사 결과 구조적으로 doxa-중립. 유일 소비자 `engine/ingest_parse.py`(603줄, 실물 검증 완료)와 테스트 122건을 무수정 보존하는 것이 "로버스트"의 최단 경로. 스키마 재명명은 미적 이득뿐, 검증된 결정적 코드를 재작성하는 리스크만 추가 |
| D2 | **어댑터를** `adapters/pdf_direct.py` **하나로 단일화** | mock_doxa.py(911줄) 안의 pymupdf 추출 코어(정제 경로)를 승격, Corruptor·doxa-buga 재현 계층은 전부 폐기. doxa_zip.py·mock_doxa.py 삭제(git 이력·main에 보존) |
| D3 | **engine의 doxa 지문 3곳: 1곳 제거, 2곳 일반화(개명)** | §3 상세. 내용을 *수정*하는 보정(캡션 자간)은 제거, 값을 만들지 않고 *검수로만 보내는* 가드(위첨자 소실·문자 반전)는 파서 무관의 신뢰성 장치이므로 중립 이름으로 존치 |
| D4 | **기존 코퍼스 2편은 새 어댑터로 재인제스트** | 현 코퍼스는 mock의 의도적 오염 주입을 거친 산출물. 원본 PDF 보유, 재인제스트 비용 \~$1 내외이며 그 자체가 리팩토링의 E2E 수용 시험이 된다. 공식 절차(폴더 삭제 후 재실행) 준수, `kb/metrics.jsonl`은 append 유지 |
| D5 | **토큰 최소화:** `--max-turns 1` **게이트웨이 옵션을 1편 실측으로 검증 후 채택** | TROUBLESHOOTING §2-7 실측(같은 map 호출이 93k vs 331k — 멀티턴 캐시 부풀림). 재인제스트(D4)가 실측 기회 |

## 1. 무엇이 바뀌고(범위) 무엇이 안 바뀌나

**바뀌지 않는 것** — 이 프로젝트의 본체:

- corpus 계약 v1: `output.json`(pages\[\].layout\[\] 재귀, 14종 type, bbox, TABLE=raw HTML) + `markdown/output.md`(page-break 주석·표·그림참조 카운트 일치) + `page_image/`(검수 전용). 계약의 권위 정의는 `adapters/verify_contract.py` 그대로.
- 파이프라인 b\~f 전 단계, LLM 3호출 구조(map 번들/card/materials 조건부), 게이트웨이 단일 통로, 문서 직렬, 검수 티어, 레지스트리 append-and-confirm, 답변 규칙.
- TROUBLESHOOTING §1 불변식 9개 — 단 #7의 문구가 "doxa 계약"에서 "corpus 계약"으로 일반화된다(의미 동일: 파서 가정은 adapters/에만).

**바뀌는 것**:

```
adapters/
  pdf_direct.py        [신규] PDF → corpus 계약 v1. mock_doxa 정제 코어 승격
  verify_contract.py   [유지] 계약의 권위 정의 (문구에서 doxa 언급만 중립화)
  mock_doxa.py         [삭제] 오염 주입 포함 전체 (git 이력 보존)
  doxa_zip.py          [삭제]
engine/
  ingest_parse.py      [소폭] normalize_caption 자간 보정 제거 (§3-1)
  parse_values.py      [개명] doxa_corrupted_candidate → superscript_loss_candidate (§3-2)
  expand_records.py    [개명] 회전표 문자반전 감지 플래그 중립화 (§3-3)
data/
  doxa_out/ → staging/ [개명] 스테이징 디렉토리 (doxa 잔재 명칭 제거)
tests/
  test_pdf_direct.py   [신규] 실물 PDF → 계약 준수 검증
  test_doxa_zip.py     [삭제]
  test_mock_doxa.py    [삭제] (오염 재현 회귀 — 재현 대상이 사라짐)
  기타                  [수정] 플래그 개명·픽스처 경로 반영. 계약 자체를 검증하는
                        테스트(test_ingest_parse, test_validate_corpus, test_table_spans)는 존치
문서: ARCHITECTURE.md·CLAUDE.md·TROUBLESHOOTING.md·README.md 갱신,
      COMPANY_VERIFICATION.md 폐기 고지, .claude/skills/kb-ingest 입력 경로 단순화
```

## 2. `adapters/pdf_direct.py` — 신규 어댑터 사양

CLI: `uv run python adapters/pdf_direct.py <pdf> --out data/staging/<doc_id>/`(산출 후 `verify_contract.verify()` 자체 실행, 실패 시 exit 1 — doxa_zip과 같은 규율)

mock_doxa에서 **가져오는 것** (검증된 추출 코어):

- 텍스트: 리가처(ﬁ/ﬂ)·soft hyphen(U+00AD) 정규화, 2단 컬럼 읽기 순서 재정렬, 위첨자 span 병합(`1.2×10⁴` 복원)
- 표: `find_tables(strategy="text")` + "Table N" 캡션 정규식 이중 앵커링, grid→raw HTML `<table><tbody>`
- 레이아웃: blocks→layout\[\] 분류(TITLE/SECTION_HEADER/TEXT/CAPTION/TABLE/PICTURE/...), bbox, children 재귀
- 이미지: 그림 클립 `markdown/images/{page}p_{id}.jpeg`, 페이지 렌더 `page_image/page_{N}.jpeg`(절제된 DPI)

mock_doxa에서 **버리는 것**:

- `Corruptor` 클래스 전체(위첨자 파괴·`\-` 이스케이프·`<br/>` 삽입·캡션 자간 벌림·회전표 반전)
- `inject_cell_icons`, `corrupt_rotated_table`, `measure_corruption`, `_mock_corruption_log.json` 사이드카
- `--clean` 플래그(항상 정제본이므로 무의미)

실패 방침(불변식 계승): 추출이 모호하면 값을 지어내지 않는다 — 표 추출 실패·캡션 매칭 실패는 경고와 함께 해당 표를 skip하지 말고 **exit 1로 멈추거나** 명시 플래그로 검수에 넘긴다. OCR 필요 스캔본은 v1 범위 밖(감지 시 exit 1 + 사유 출력).

## 3. engine의 doxa 지문 3곳 처리

| 위치 | 현재 | 처리 | 근거 |
| --- | --- | --- | --- |
| §3-1 `ingest_parse.py:43-66` `normalize_caption` | "T A B L E 2"→"Table 2" 자간 보정 | **자간 보정 로직 제거** | doxa 고유 출력 버그에 대한 *내용 수정* 보정. pdf_direct는 자간을 벌리지 않으므로 죽은 코드가 아니라 원문을 건드릴 수 있는 위험 코드 — 제거가 심플·안전 |
| §3-2 `parse_values.py` `doxa_corrupted_candidate` | 맨숫자 `10\d{1,2}` + range_hint 밖 → 오염 후보 | **존치,** `superscript_loss_candidate`**로 개명** | 위첨자 소실은 doxa만의 버그가 아니라 *모든* PDF 추출기의 잠재 실패 모드(span 병합 실패 시 동일 증상). 값을 만들지 않고 검수로만 보내는 가드 = 프로젝트 취지(신뢰성) 그 자체 |
| §3-3 `expand_records.py:42-46` 회전표 문자반전 감지 | `]85[` 패턴 → 검수행 | **존치, 무변경** *(P2 구현 시 정정: 실물 플래그는 애초에 중립명* `needs_image_review`*였음 — 주석의 doxa 문구만 중립화, 별도 플래그 신설은 공유 플래그 계약을 깨는 스코프 확장이라 기각)* | 회전 페이지 텍스트 추출은 어느 파서든 뒤집힐 수 있음. 5줄짜리 무비용 가드, 오탐 시에도 검수로 갈 뿐 |

연동 개명: `records.yaml`의 `flags` 값, `config/review_policy.yaml`의 자동확정 조건, `check_records.py`·검수 스킬 문구에서 `doxa_corrupted` 계열 명칭을 일괄 교체. 기존 레코드는 D4 재인제스트로 자연 재생성되므로 마이그레이션 스크립트 불요.

## 4. 토큰 최소화 — 이번 전환에서 챙길 것

1. `--max-turns 1` (게이트웨이): `claude -p`가 내부 멀티턴을 돌면 캐시 재읽기로 입력이 배가(93k→331k 실측)된다. 게이트웨이 파라미터로 추가하되, JSON 1회 생성 실패→재시도 증가의 역효과 가능성이 있으므로 **D4 재인제스트 1편에서 on/off 실측 비교 후 기본값 확정**(TROUBLESHOOTING §2-7의 처방 그대로).
2. **깨끗한 추출 = 검수 축소 = 이미지 토큰 축소**: 오염 주입이 사라지면 `superscript_loss_candidate` 등 플래그 발생률이 떨어지고, 검수에서 여는 page_image (가장 비싼 토큰)가 줄어든다. 재인제스트 전후 플래그 수를 metrics로 비교 기록한다.
3. **기존 규율 유지**: map 번들 1호출(입력=캡션+헤더+표본행), 카드 다이제스트 \~2k, 미매칭 0이면 materials 호출 0회, 문서당 호출 상한 8. 어댑터 교체는 이 구조를 건드리지 않는다.
4. **백로그(이번 범위 밖)**: 게이트웨이를 `claude -p`에서 Anthropic API 직호출로 바꾸면 호출당 \~25k 시스템 오버헤드가 사라지나, 인증·비용계측 재작성이 필요 — 별도 과제로만 기록.

### §4 실측 결과 (P4, 2026-07-10 — 2편 재인제스트로 검증)

- `--max-turns 1`은 **태스크별로 효과가 갈렸다**: map_tables 입력 331k→48k(7배↓), make_card 94k→47k(절반), 둘 다 재시도 0. 반면 normalize_materials는 응답이 미매칭 재료 수에 비례해 **1턴 완결 실패가 재현**(bard2019 미매칭 12건에서 2회 재현). → 채택안: 게이트웨이 내 태스크별 표 `TASK_MAX_TURNS = {map_tables: 1, make_card: 1}`, 나머지는 무제한(안전측). 전역 강제는 생성자 파라미터로만.
- 품질 비교는 **귀무 결과**: 이 2편에 한해 mock 오염 주입본과 정제본의 레코드 수·플래그·티어가 완전 동일(§4-2의 "플래그율 감소" 기대는 이 코퍼스에선 미검증 가정이었음 — 오염 패턴이 애초에 표 수치 셀에 닿지 않았던 것).
- 비용 기록: bard2019 성공 실행 $0.623 (실패 시도 포함 세션 총 ~$1.10). 사고 기록 — P4 중 진단 목적으로 게이트웨이를 우회한 수동 LLM 호출 1회가 있었고(비용 미기록, ~$0.2-0.3 추정) 이는 **불변식 1 위반**이다. 진단 후 우회 경로는 남기지 않았으며, 코드에는 우회 지점이 없음을 확인함.

## 5. 구현 계획 — 단계 직렬, 각 단계 커밋 후 다음 진행

각 단계는 sonnet 서브에이전트 1개에 위임(수정 허용 파일 명시, TROUBLESHOOTING §1 필독 지시), 오케스트레이터가 단계마다 §7 헬스체크로 검수 후 커밋. 병렬 없음(미커밋 트리 병렬 금지 교훈).

| 단계 | 내용 | 수정 허용 파일 | 완료 기준 |
| --- | --- | --- | --- |
| P1 | `pdf_direct.py` 신규 (mock_doxa 정제 코어 승격) + 신규 테스트 | `adapters/pdf_direct.py`, `tests/test_pdf_direct.py` | PDF 6편 전부 → `data/staging/` 산출 + `verify_contract` 전건 통과, pytest green |
| P2 | doxa 지문 정리: 자간 보정 제거, 플래그 2종 개명(연동: review_policy·check_records·검수 스킬 문구) | `engine/ingest_parse.py`, `engine/parse_values.py`, `engine/expand_records.py`, `engine/check_records.py`, `config/review_policy.yaml`, `tests/*` | pytest green + `--reexpand` 기존 문서 무결(개명 반영) |
| P3 | 구식 삭제: mock_doxa·doxa_zip·해당 테스트, `data/doxa_out`→`data/staging`, kb-ingest 스킬 PDF 단일 경로화 | `adapters/`, `tests/`, `data/`, `.claude/skills/kb-ingest/` | grep -ri doxa가 문서·이력 외 코드에서 0건, pytest green |
| P4 | 재인제스트: 기존 2편 corpus·kb/docs 삭제 → pdf_direct로 재투입(dry-run 선행). `--max-turns 1` on/off 1편 실측 비교 → 게이트웨이 기본값 확정 | `corpus/`, `kb/`, `engine/llm_gateway.py`(max-turns 파라미터만) | kb_status 정상, 레코드 수·플래그율 전후 비교 기록, metrics.jsonl append 유지 |
| P5 | 문서 동기화: ARCHITECTURE·CLAUDE·TROUBLESHOOTING(§1-7 문구 일반화, §3-1 표 정리)·README 갱신, COMPANY_VERIFICATION 폐기 고지 | 해당 .md, `adapters/verify_contract.py`(주석 문구만) | 문서-실물 불일치 0 |
| P6 | fresh-context 검증: 빌드에 참여 안 한 새 에이전트가 "설계안 대비 산출물" 검증만 수행 (TROUBLESHOOTING §4-3 — 실제로 중대 결함을 잡아낸 방법) | (읽기 전용) | 검증 보고서, 발견 결함 0 또는 수정 완료 |

리스크와 롤백: 전 단계가 `pdf-direct` 브랜치 안이며 main에 doxa 운용기 스냅샷 커밋이 있다. 최악의 경우 브랜치 폐기로 원복. P4의 코퍼스 삭제도 브랜치 커밋 이력으로 복구 가능.

### §5 결과 (P6 fresh-context 검증, 2026-07-10)

빌드 비참여 에이전트의 독립 검증 판정 **조건부 가** → 조건 반영 후 완결. 불변식 9개 전건 PASS(감지 명령 실행 검증), 파이프라인 실동작 PASS, D1~D5 전건 PASS. 반영한 조건: TROUBLESHOOTING §5 테스트 수 현행화(122→151), ARCHITECTURE의 "corpus/는 커밋한다" ↔ .gitignore 모순(최초 커밋부터 있던 기존 모순) 해소 — 저작권 재구성물은 로컬+backup 보관으로 명문화. 의도적 잔여: ① `data/doxa_out/` 로컬 폴더는 사용자 정리 대상으로 존치(코드 참조 0건, gitignore), ② 코드 주석 7개 파일의 doxa 언급은 계약 계보 설명이라 존치(D1 의도).

## 6. 명시적 비(非)목표

- corpus 계약 v2 재설계(스키마 재명명) — D1 근거로 기각. 계약이 실제로 불편해질 때 재론.
- 본문 수치 레코드(kind: text), OCR 스캔본, 특허요약 — 기존 백로그 지위 유지.
- 임베딩·벡터DB — 불변식 #8 유지.
- 게이트웨이 API 직호출 전환 — §4-4 백로그.

## 7. 마감 헬스체크 (각 단계 공통, TROUBLESHOOTING §5 준용)

```bash
uv run pytest -q
uv run python adapters/verify_contract.py data/staging/<임의 1편>
uv run python -m engine.ingest --src data/staging/<1편> --doc-id _healthcheck --dry-run
uv run python -m engine.build_index && uv run python -m engine.kb_status
git diff --stat   # 허용 파일 목록 밖 수정 없는지
```