# ARCHITECTURE — 폴리머 연구 지식베이스 (제로베이스 재설계)

> `backup/FABLE_BUILD_REQUEST.md`에 대한 설계 제안. 승인 후 이 문서가 구현의 기준이 된다. 원칙: **결정적-우선, LLM은 좁게** / 토큰 경제는 1급 제약 / git 파일이 원본 / 엔진은 도메인 무관, 도메인은 `config/`.

## 0. 지난 실패 3레버에 대한 구조적 대응 (요약)

| 지난 실패 | 이번 구조 |
| --- | --- |
| ① 서브에이전트마다 설계문서·거대예시 재로딩 | 인제스트의 LLM 판단을 **스크립트 내부의** `claude -p` **게이트웨이 호출**로 이동. 에이전트가 문서를 읽지 않고, 호출 프롬프트에는 grid 헤더+캡션 같은 **압축 입력만** 들어간다. 설계문서·예시 파일은 어떤 LLM 호출에도 입력되지 않는다. |
| ② 이미지 대조를 초안 단계로 앞당김 | 이미지(`page_image`)를 여는 코드 경로는 **review 스킬에만 존재**. 인제스트는 모호하면 값을 지어내지 않고 `needs_image_review` 플래그만 남긴다. |
| ③ 동시성 무제한 + 공유 상태 병렬 쓰기 | 배치 = **문서 직렬 루프**(스크립트에 하드코딩, 브리프 의존 아님). 레지스트리 델타는 문서 로컬(`registry_delta.yaml`)에만 쓰고, 병합은 검수 확정 시 **직렬 2-pass**(`merge_registry.py`)로만. |
| (근본) 토큰 비용이 설계 변수에 없었음 | 모든 LLM 호출이 단일 게이트웨이를 통과하며 **호출수·토큰·비용(USD)이 문서별로 기록**되고 상한이 걸린다. `--dry-run`(호출 계획만 출력)과 1편 실측 리포트 제공. |

## 1. 저장소 레이아웃

```
material-llm-wiki/
├── config/                        # 도메인 지식 (교체 가능한 데이터, 엔진은 이것만 읽음)
│   ├── properties.yaml            # 핵심 물성 ~20종 (id, aliases, default_unit, dimension)
│   ├── materials.yaml             # 재료 레지스트리 (canonical ID + synonyms) — append-and-confirm, 유형 공유
│   ├── units.yaml                 # 단위 정규화·변환 (변환 계수는 데이터, 계산은 코드)
│   ├── domain_context.md          # LLM 프롬프트 주입용 폴리머 배경 (짧게)
│   ├── review_policy.yaml         # 계층적 검수 경계 (자동확정 조건) — §6
│   └── doc_types/
│       ├── paper.yaml             # 청킹 단위, 카드 필드, 리스크 플래그
│       ├── specsheet.yaml         # grade 분리 강제, test_standard 필수, 단위 리스크
│       └── patent_digest.yaml     # 특허번호 정규식 분할 — 스텁 (회사 TODO)
├── adapters/
│   └── pdf_direct.py               # PDF → corpus 계약(v1) 직접 변환 (스키마는 doxa에서 유래)
├── engine/                        # 도메인 무관 파이썬 (uv 프로젝트)
│   ├── llm_gateway.py             # LLM 호출 유일 통로: claude -p, 스키마 검증, usage 기록, 상한
│   ├── ingest_parse.py            # [결정적] output.json 재귀 파싱 → text.md, tables/*.json, 교차검증
│   ├── map_tables.py              # [LLM 1회/문서] 전체 표의 컬럼 의미 매핑 (번들 호출)
│   ├── make_card.py               # [LLM 1회/문서] 카드 topics·key_claims (압축 다이제스트 입력)
│   ├── match_registry.py          # [결정적] 재료명 → canonical 매칭; 미매칭만 → normalize_materials
│   ├── normalize_materials.py     # [LLM ≤1회/문서] 미매칭 재료만 델타 제안 (레지스트리 크면 0회)
│   ├── expand_records.py          # [결정적] 매핑+grid → long-format 레코드, 수치분해, 단위변환, 앵커
│   ├── parse_values.py            # [결정적] value_raw → value/min/max/sd/qualifier + 오염 후보 탐지
│   ├── check_records.py           # [결정적] 전사일치·재파싱·앵커·레지스트리 검증 → 검수 티어 분류
│   ├── merge_registry.py          # [결정적·직렬] 확정 델타 → config/materials.yaml append 병합
│   ├── build_index.py             # [파생] kb/docs/*/records.yaml → DuckDB (삭제·재생성 가능)
│   ├── query_records.py           # [결정적] 수치·범주 필터 CLI (LLM 눈대중 금지)
│   ├── gap_report.py              # [결정적] 커버리지 매트릭스 + 모순 탐지
│   └── kb_status.py               # 상태: 문서별 단계, 검수 대기열, 토큰 지출
├── corpus/{doc_id}/               # 어댑터 산출 = corpus 계약(v1) 그대로 (이후 불변)
│   ├── output.json
│   ├── markdown/output.md, markdown/images/{page}p_{id}.jpeg
│   └── page_image/page_{N}.jpeg
├── kb/
│   ├── docs/{doc_id}/
│   │   ├── card.yaml              # 문서 카드 (~200토큰, 라우팅용)
│   │   ├── text.md                # output.json에서 재구성한 정제 본문 (페이지 앵커 포함)
│   │   ├── tables/p{N}-t{ID}.json # html_raw + grid + caption + 매핑 결과
│   │   ├── records.yaml           # long-format 물성 레코드
│   │   ├── sections.yaml          # 섹션별 재료·물성 태그 (grep 보조)
│   │   ├── registry_delta.yaml    # 이 문서의 신규 재료 제안 (병합 전 로컬)
│   │   └── metrics.json           # 이 문서 인제스트의 LLM 호출·토큰·비용 실측
│   ├── review/{doc_id}.md         # 사람 검수 대기열 (tier-2만; 비면 파일 없음)
│   └── index/                     # 파생 인덱스 (.gitignore, build_index로 재생성)
├── .claude/skills/{ingest,review,query,gap,research,status}/SKILL.md
├── CLAUDE.md                      # 운영 모델·답변 규칙·토큰 규율
├── COMPANY_VERIFICATION.md        # [폐기 2026-07-10, doxa 제거] mock→진짜 doxa 검증 체크리스트 (역사 기록)
└── ARCHITECTURE.md                # 이 문서
```

- git이 원본 — 단, 저작권 있는 논문 재구성물(`corpus/`·`kb/docs/`·`kb/review/`)은 public 레포에서 gitignore로 제외하고 로컬+`backup/` 사본으로 보관한다(재인제스트 전 백업 필수인 이유). 구조·설정·metrics 등 나머지는 전부 커밋. `kb/index/`는 파생(.gitignore).
- 개발 환경: macOS(집, 작성) + Windows(회사, pull only). 파이썬은 `uv run` 통일, 경로는 저장소 상대, 파일 I/O UTF-8 고정. 지난 저장소의 PowerShell/경로 가정은 이월하지 않는다.

## 2. 인제스트 파이프라인 — 단계와 책임

```
PDF ──ᵃ─→ corpus/{doc_id}/ ──ᵇ─→ text.md + tables/*.json ──ᶜ─→ 컬럼 매핑
                                                                      │
                                                                      ▼
kb/review/{doc_id}.md ←──ᶠ── 티어 분류 ←──ᵉ── records.yaml ←──ᵈ── 결정적 전개
```

| 단계 | 종류 | 내용 |
| --- | --- | --- |
| a. adapter | 결정적 | `pdf_direct.py`가 PDF를 직접 읽어 corpus 계약(v1) 구조로 변환(스키마는 doxa에서 유래). 산출 후 `corpus/{doc_id}/` 불변. 페이지수 3중 일치(page-break 주석 = pages\[\] = page_image 수), 표 수 일치(md `<table>` = json TABLE) 교차검증, 불일치 시 exit 1. |
| b. parse | 결정적 | `output.json`의 `pages[].layout[]`을 **children 재귀 포함** 순회(md가 아니라 json이 소스). 정제 text.md(페이지 앵커 주석 유지), TABLE→`tables/p{N}-t{ID}.json`(html_raw 보존 + grid 전개), CAPTION 자간 정규화("T A B L E 2"→"Table 2") 후 bbox 근접도로 표 매칭. 서지 기계 필드(title/authors/year)로 card 뼈대 생성. |
| c. map | **LLM ①** | 문서의 전 표를 **한 번의 번들 호출**로 컬럼 의미 매핑. 입력: 표마다 caption + 헤더 행 + 표본 행 2–3개 (전체 grid 아님). 출력(JSON, 스키마 검증): 표별 {방향, property/value/unit/condition 컬럼 지정, 열별 단위, 각주가 걸리는 행·열, secondary(문헌 인용값) 행, confidence, 플래그}. 검증 실패 표만 개별 재시도(상한 내). |
| d. expand | 결정적 | 매핑+grid → 셀 1개=레코드 1개 long-format. `value_raw` 원문 불변(한 글자도 안 고침), 수치분해는 `parse_values.py`, 단위변환은 `units.yaml` 계수로 코드 계산, 조건·단위 전파(열머리→열 전체, 각주→표 전체), 앵커 `{doc,page,table:p{N}-t{ID},row,col}` 부여. 재료명은 `match_registry.py`로 canonical 자동 매칭(레지스트리가 클수록 여기서 끝나는 비율 증가 — 복리). |
| — | **LLM ②** | 미매칭 재료가 있을 때만 `normalize_materials.py` 1회: 미매칭 이름 목록 + 유사 기존 항목 후보 → canonical ID/synonym 델타 제안 → `registry_delta.yaml` (draft). **미매칭 0이면 호출 0회.** |
| — | **LLM ③** | `make_card.py` 1회: title·abstract·섹션 헤더·표 캡션 다이제스트(\~2k 토큰) 입력 → topics(한국어)·key_claims(각각 앵커 필수)·materials. |
| e. check | 결정적 | `check_records.py`: value_raw ⊂ html_raw(전사 환각 탐지), parse_values 재파싱 일치, 앵커 범위 실재, 재료·물성이 레지스트리(+로컬 델타)에 실재. |
| f. tier | 결정적 | §6 기준으로 레코드를 자동확정 vs 사람검수로 분류, tier-2만 `kb/review/{doc_id}.md`에 표 단위로 적재. |

- **LLM 호출 = 문서당 최대 3종**(map 번들, card, materials 필요시) + 재시도 상한. 문서 크기와 무관하게 호출 수 고정, 입력 토큰은 표 수에 선형.
- 위첨자 소실 대응: `parse_values.py`가 수치 셀에서 오염 후보 패턴(예: `10\d{1,2}` 단독, `×10` 복구 케이스)을 결정적으로 탐지 → `superscript_loss_candidate: true` → 자동확정 불가, 검수 대기열에서 page_image 대조. **초안 단계에서 이미지를 열지 않는다.** 위첨자 소실은 doxa 고유 버그가 아니라 모든 PDF 추출기의 잠재 실패 모드라 파서 무관의 가드로 존치한다.
- 대형 문서 별도 취급 불필요: 호출이 번들 1회라 표 13개짜리도 입력만 커질 뿐 구조 동일. 번들 입력이 게이트웨이 상한(기본 30k 토큰)을 넘는 극단 케이스만 표 절반씩 2회로 분할(코드가 자동).

## 3. LLM 게이트웨이 — 토큰 경제의 측정 지점

`engine/llm_gateway.py`가 유일한 LLM 통로. 실측 검증 완료: `claude -p --output-format json`이 `usage`(토큰)와 `total_cost_usd`를 반환한다(2026-07-07, 호출당 시스템 오버헤드 \~25k 입력 토큰 실측 — 호출 수 최소화·번들링의 근거).

- 기능: 프롬프트 조립(`domain_context.md` 주입) → `claude -p` 실행 → JSON 스키마 검증(실패 시 상한 내 재시도) → `metrics.json`(문서별)·`kb/metrics.jsonl`(전역 append) 기록.
- 상한: 문서당 호출 상한(기본 8: 3종 + 재시도 5), 호출당 입력 토큰 상한, 배치당 비용 상한(USD). 초과 시 해당 문서를 실패로 표시하고 **멈춘다**(조용히 계속하지 않음).
- `--max-turns` 상한은 태스크별 차등(`TASK_MAX_TURNS = {map_tables: 1, make_card: 1}`, 나머지는 무제한): 실측(2026-07-10, 2편 재인제스트) map_tables 입력 331k→48k·make_card 94k→47k로 감소했으나 normalize_materials는 1턴 완결 실패가 재현돼 상한 대상에서 제외했다.
- `--dry-run`: 호출하지 않고 계획(호출 수·입력 토큰 추정)만 출력. 배치 전 1편 실측 → 사용자가 상한 확정(§FABLE-REQ 4).
- 모델: 게이트웨이 파라미터(작업별 config). 기본 제안은 §9 열린사항.
- **보안 플래그 지점**: 게이트웨이가 외부 Anthropic API로 텍스트를 전송하는 유일한 지점이다. 사내 specsheet 처리 가능 여부는 회사 정책 확인 후 결정(사용자 소관) — 정책상 불가하면 이 파일 하나만 사내 엔드포인트로 교체하면 된다.

## 4. 데이터 모델 (요지)

**물성 레코드** (`records.yaml`, 셀 1개=레코드 1개):

```yaml
- id: r-p5-t12-r2-c3              # 앵커에서 유도되는 결정적 ID
  sample: "PPS + 30 wt% MCF"      # 행 라벨 원문 그대로 (샘플 ≠ 재료)
  materials: [pps]                 # canonical ID (블렌드는 복수)
  fillers: [{material: carbon-fiber-milled, fraction: "30 wt%"}]
  property: thermal_conductivity   # config/properties.yaml의 id (미등록이면 자유 문자열 + extra: true)
  value_raw: "0.42 ± 0.03"        # 원문 불변
  value: 0.42                      # parse_values 산출 (사람 손계산·LLM 암산 금지)
  value_sd: 0.03
  unit: "W/m·K"                    # 열머리에서 전파
  unit_normalized: "W/(m*K)"       # units.yaml 코드 변환
  value_normalized: 0.42
  conditions: "through-plane, 25 °C"   # 캡션·각주에서 전파
  secondary: false                 # true = 표 안의 문헌 인용값 (이중계산 방지)
  source: {doc: satoh2025_gnp_pp, page: 5, table: p5-t12, row: 2, col: 3}
  status: draft                    # draft → confirmed
  confirmed_by: null               # auto | human
  flags: []                        # superscript_loss_candidate | needs_image_review | mapping_low_confidence ...
```

- 함정 4규칙 준수: 샘플≠재료 / secondary 구분 / 단위·조건 전파 / 범위·검출한계·불확도를 뭉개지 않는 값 표현 (`value_qualifier: "<" | ">" | "~"`, `value_min/max`).
- 결측 셀은 레코드로 만들지 않는다. 본문 수치 레코드(`kind: text` + quote)는 핵심 물성이 표 밖에만 있을 때 보수적으로만. *(구현 백로그: v1은 미구현 — 본문 수치는 카드 key_claims의 앵커로 커버. 검수 중 필요 사례가 반복 관찰되면 추가.)*

**문서 카드** (`card.yaml`, \~200토큰): doc_id, doc_type, title, authors, year, venue, materials(canonical), topics(한국어), key_claims(각각 anchor 필수), highlight_pages, table/record 통계, duplicates. 전체 카드 합계가 컨텍스트에 통째로 들어가 라우팅한다.

**레지스트리** (`config/materials.yaml`): `{id, name, synonyms[], class(polymer|filler|metal|...), status: confirmed|draft}`. append-and-confirm 단조 성장, 파괴적 재빌드 금지, 문서유형 공유. `properties.yaml`도 동일 패턴(core 20종은 confirmed 고정, 인제스트 중 발견되는 비핵심 물성은 자유 문자열로 두되 반복 등장 시 검수에서 등록 제안).

## 5. 검색·질의 (임베딩 없음)

3중 인덱스의 에이전트형 검색 — ① 카드 전체 로드→라우팅 ② 레지스트리 동의어→grep 패턴 확장 ③ `query_records.py` 수치 필터(코드).

질의 흐름(스킬에 인코딩): 질문 분해 → 레코드 필터(CLI) → 카드 라우팅 → 동의어 grep으로 `kb/docs/*/text.md` 본문 탐색(메커니즘 문단, `sections.yaml` 태그 보조) → 빈칸·모순 체크(`gap_report.py`) → 합성.

**답변 규칙(불변)**: 모든 수치 주장에 (문서,페이지,표) 앵커 / 코퍼스에 없으면 없다고 명시 / confirmed와 draft 레코드를 구분 표기 / 갭은 부록이 아니라 1급 출력.

검색 실패 방어: 동의어 확장, 반복 재질의, 섹션 태그, 최후수단 후보 논문 통째 읽기. acceptance 질의마다 "반드시 검색돼야 할 문서·표" ground truth를 `kb/eval/`에 정의해 회귀 세트로.

## 6. 계층적 검수 — 경계 (`config/review_policy.yaml`, 초안)

**자동 확정** (`confirmed_by: auto`) — 아래 전부 충족:

1. 결정적 검증 전건 통과(전사일치·재파싱일치·앵커실재·레지스트리실재)
2. 재료가 **이미 confirmed된** 레지스트리 항목에 자동 매칭됨 (신규 델타 아님)
3. 컬럼 매핑 confidence=high **이고** 결정적 헤더 휴리스틱과 상충 없음
4. 플래그 없음 (superscript_loss_candidate / needs_image_review / secondary 판정 애매 / 각주 모호 없음)

**사람 검수** (tier-2) — 하나라도 걸리면: 신규 canonical ID 판정, 오염 후보, 매핑 저신뢰, secondary 애매, 본문 text 레코드 전건, 카드 key_claims(문서당 1회, 가벼움). 검수 대화는 기존 방식 유지: **표 단위**, page_image ↔ grid ↔ 파생 레코드 3단 대조, 수정 즉시 반영 후 `check_records.py` 재실행, 부분 확정 허용. 확정 시: status 전이 → 델타 직렬 병합 → 인덱스 재빌드.

레코드 통계상 다수(단순 수치 표의 기존 재료 행)는 자동 확정으로 빠지고, 사람 눈은 문서당 표 몇 개 분량으로 수렴하는 것이 목표. 자동확정 오류가 검수·질의 중 발견되면 해당 패턴을 review_policy에 강화 조건으로 추가(정책이 데이터라 코드 수정 불필요).

## 7. 스킬과 운영 모델

| 스킬 | 트리거 | 동작 |
| --- | --- | --- |
| \`/kb-ingest {pdf | zip | dir}\` |
| `/kb-review [{doc_id}]` | 검수 | 대기열에서 표 단위 3단 대조 대화. 이미지가 열리는 유일한 경로. 확정→병합→재빌드까지. |
| `/kb-query {질문}` | 질의 | §5 흐름. 자유 대화 중에도 CLAUDE.md 답변 규칙 적용. |
| `/kb-gap [주제]` | 갭 분석 | gap_report(커버리지 매트릭스·모순) 실행 + 해석 → 리서치 주제 제안. |
| `/kb-research {주제}` | 리서치 | 웹 리서치 → `kb/research/{slug}.md` 노트(출처 명시) → 필요 시 새 PDF 확보→/kb-ingest 재진입 안내. |
| `/kb-status` | 상태 | 문서별 단계(파싱/초안/검수대기/확정), 검수 대기열 크기, 누적 토큰·비용, 이어하기 포인터. |

일상 루프: 새 문서 → `/kb-ingest`(자동 처리, 대기열 적재) → `/kb-review`(애매한 것만) → 자유 대화 질의(`/kb-query`) → `/kb-gap` → `/kb-research` → 재인제스트. 세션 시작 시 CLAUDE.md가 `/kb-status` 우선 실행을 안내해 "어디까지 했더라"를 없앤다.

위임 모델(재설계): 지난 Advisor/Worker의 "배치를 서브에이전트에 위임"은 폐기한다. 배치성 작업은 **결정적 스크립트가 본체**이고 LLM 판단은 게이트웨이 안에 있으므로, 세션(메인이든 서브든 1개)은 스크립트 실행·오류 대응만 한다. 서브에이전트 fan-out 지점 자체가 없다 — 동시성 문제를 규율이 아니라 구조로 제거.

## 8. pdf_direct 어댑터

`adapters/pdf_direct.py`(pymupdf 기반)가 PDF를 직접 읽어 corpus 계약(v1) 구조로 변환한다. 계약 스키마 자체는 doxa에서 유래했지만(REFACTOR_PDF_DIRECT.md D1), doxa 실물에 대한 의존은 없다 — 조사(2026-07-07, 6편) 반영:

- 텍스트: born-digital 전제. 리가처(ﬁ/ﬂ)·soft hyphen(U+00AD) 정규화, 2단 컬럼 읽기 순서 재정렬, 위첨자 span 병합(`1.2×10⁴` 복원).
- 레이아웃: blocks→layout\[\] {id, type(TITLE/SECTION_HEADER/TEXT/CAPTION/TABLE/PICTURE/...), bbox, content}. 표는 `find_tables(strategy="text")` **필수**(기본 전략은 borderless 저널 표에서 0개) + "Table N" 캡션 정규식 이중 앵커링.
- 표: raw HTML `<table><tbody>` 로 md에 인라인 + json TABLE.content 동일.
- 이미지: 그림·표 클립 → `markdown/images/{page}p_{id}.jpeg`, 전체 페이지 렌더 → `page_image/page_{N}.jpeg`.
- 실패 방침: 추출이 모호하면 값을 지어내지 않는다 — 표 추출 실패·캡션 매칭 실패는 exit 1로 멈추거나 명시 플래그로 검수에 넘긴다. OCR 필요 스캔본은 v1 범위 밖(감지 시 exit 1 + 사유 출력).

어댑터 seam 규칙: **엔진은** `corpus/{doc_id}/` **구조만 본다.** 파서에 대한 가정은 `adapters/`에만 있다.

## 9. 열린 사항 — 초안 (사용자 확정 대상)

1. **핵심 물성 20종 초안** (6편 실측 + specsheet 대비): electrical_conductivity, volume_resistivity, thermal_conductivity, emi_se, tensile_strength, tensile_modulus, elongation_at_break, flexural_strength, flexural_modulus, impact_strength, ifss, ilss, glass_transition_temp, melting_temp, crystallinity, cte, density, hardness, dielectric_constant, dielectric_loss.
2. **저장 포맷**: 검수 대상(records/card/registry)=YAML(git diff·사람 가독), 인덱스=DuckDB 파생(.gitignore). — 권장안.
3. **게이트웨이 모델**: 초기값 sonnet(매핑·카드 품질 우선, 문서당 \~$0.3–0.5 추정) → 1편 실측 후 haiku 강등 실험. — 권장안.
4. **acceptance 질의 4종**: ① 대표(κ↓·강도↑·σ 폴리머 설계) ② "EMI SE ≥30 dB 달성 폴리머 복합재의 필러 종류·함량은?" ③ "탄소섬유 표면처리별 IFSS/ILSS 개선 폭은?" ④ "GNP/PP 복합재의 열전도–강도 트레이드오프 데이터와 코퍼스의 빈칸은?" (④가 갭=1급출력 검증용)
5. **자동확정 경계**: §6 초안.
6. **동시성 상한**: 문서 직렬(=1). 표 매핑은 번들 1호출이라 내부 동시성 없음.

## 10. 성공 기준

acceptance ladder 0–3 (FABLE-REQ §8) + 토큰 경제: 문서당 LLM 호출 ≤3종(고정), 입력 토큰 표 수에 선형, 비용 실측치가 metrics로 남고, 레지스트리 성장 시 normalize 호출이 0회로 수렴(복리) — 1편 dry-run·실측 후 사용자가 상한 확정.