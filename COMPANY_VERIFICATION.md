# COMPANY_VERIFICATION — mock→진짜 doxa 검증 체크리스트

집에서 만든 `adapters/mock_doxa.py`는 진짜 doxa 출력을 흉내 낸 **가정의 집합**이다. 회사에서 진짜 doxa zip을 처음 받으면, 아래 각 가정을 실물 zip 1\~2편으로 확인하고, 어긋나는 항목만 지정 위치를 고친다.

**원칙**: 진짜 doxa 의존 로직은 전부 어댑터 뒤에 있다. "체크리스트 확인 = `adapters/`만 손보는 일"이 되어야 하며, 엔진(`engine/`)을 고쳐야 하는 항목이 나오면 그건 seam 설계 위반이므로 즉시 보고 대상이다. 현재까지 발견된 필요한 수정은 **전부 어댑터 쪽**이다(§C-3 type 목록은 `adapters/verify_contract.py`에서 흡수 완료).

**근거 문서**(이 체크리스트의 계약 인용 출처):

- `backup/polymer-research-handoff/handoff.md` — 27건 전수 스캔 확정 사실(가장 권위). 이하 **\[HO\]**.
- `backup/polymer-research-handoff/doxa_retrieval_guide.md` — retrieval 관점 구조 가이드. 이하 **\[RG\]**.
- 두 문서가 상충하는 지점(§C-4 children)은 **\[HO\]를 우선**하되 실물로 재확인한다.

## 회사 작업 가이드 — 순서대로 붙여넣는 프롬프트

> 회사 PC에서 이 레포를 클론한 뒤, **doxa zip 파일들을 `data/doxa_in/` 폴더에 넣고** 아래 프롬프트를 Claude Code에 순서대로 붙여넣으면 됩니다. 프롬프트마다 안전장치(수정 금지 범위·보고 의무)가 이미 들어 있으니 그대로 쓰세요. 한 단계가 끝나고 보고를 확인한 뒤 다음 단계로 넘어가세요.

### 0단계. 환경 점검 (클론 직후 1회)

```
이 레포를 방금 클론했다. 환경을 점검하라:
1. `uv sync` 실행 (실패하면 사내 프록시/미러 문제일 수 있으니 오류를 그대로 보여줘라)
2. `uv run pytest -q` — 전건 통과 확인 (122건 기준)
3. `claude -p "Reply OK" --model haiku --output-format json` 1회 실행해
   LLM 게이트웨이가 쓸 claude CLI가 동작하고 usage(토큰·비용)가 반환되는지 확인
4. Windows면 콘솔 한글이 깨지는지 보고, 깨지면 PYTHONUTF8=1 설정을 안내하라
아무 파일도 수정하지 마라. 결과만 항목별로 보고하라.
```

### 1단계. 진짜 doxa 최초 검증 (zip 1편으로, 가장 중요)

```
data/doxa_in/ 에 진짜 doxa zip을 넣어뒀다. 그중 1편으로 mock 가정을 검증하라.
COMPANY_VERIFICATION.md와 TROUBLESHOOTING.md §1(불변식)을 먼저 읽고 시작하라.

1. `uv run python adapters/doxa_zip.py data/doxa_in/{파일명}.zip --out data/doxa_out/_verify/`
   실행 — verify_contract 자동 검사 결과(🟢 항목)를 통과/실패 목록으로 보고하라.
2. 🟡 항목(A-4, C-4, D-1, D-2, D-3, E-3~E-6, F-1, F-2)을 체크리스트의 "확인 방법"
   그대로 실행해 하나씩 판정하라. 특히 E-3(위첨자 소실)은 지수 표기가 있는 표를 찾아
   진짜로 어떻게 깨지는지(104로 뭉개짐 / 보존 / 다른 형태) 반드시 확인하라.
3. 어긋난 항목은 체크리스트의 "어긋나면 고칠 곳"에 따라 adapters/ 안에서만 고쳐라.
   engine/ 을 고쳐야 할 것 같으면 고치지 말고 이유와 함께 보고만 하라 (seam 위반).
4. 확인 결과를 COMPANY_VERIFICATION.md 해당 항목에 확인일자와 함께 기록하라.
완료 기준: verify 전건 통과 + 🟡 전 항목 판정 기록 + `uv run pytest -q` 전건 통과.
```

### 2단계. 첫 인제스트 — 비용 확인 후 1편 실측

```
검증이 끝난 zip 1편을 실제로 인제스트하라. 절차:
1. doc_id를 정하라 ({제1저자성}{연도}_{슬러그}, 예: kim2024_pps_cf)
2. 먼저 dry-run으로 비용 계획만 보고하라:
   `uv run python -m engine.ingest --src data/doxa_out/_verify/ --doc-id {doc_id} --dry-run`
3. 내가 승인하면 --dry-run 없이 실행하고, 끝나면 kb/docs/{doc_id}/metrics.json의
   실측(호출수·토큰·비용 USD)과 레코드 수(자동확정/검수대기)를 보고하라.
4. `uv run python -m engine.kb_status` 결과도 함께 보여줘라.
주의: 실패(exit 1)하면 조용히 재시도하지 말고 stderr를 그대로 보여라.
```

이어서 검수: `/kb-review {doc_id}` — 표 단위로 원본 이미지와 대조하며 "ok" 또는 수정 지시를 주면 됩니다. **첫 1편은 자동확정된 레코드도 몇 개 표본으로 열어 원본과 맞는지 확인하세요** (진짜 doxa에서 자동확정 정책이 유효한지의 첫 증거가 됩니다).

### 3단계. 배치 인제스트 (남은 zip 전부)

```
data/doxa_in/ 의 나머지 zip들을 배치 인제스트하라. 규칙:
1. 반드시 한 편씩 직렬로 (병렬 금지 — TROUBLESHOOTING.md §1 불변식 3)
2. 각 편마다: doxa_zip 정규화 → verify 통과 확인 → ingest → 편당 비용 보고
3. 제목이 비슷한 zip은 중복 후보다 — 첫 페이지를 대조해 중복이면 건너뛰고 보고하라
4. 파일명이 특허요약(선행특허요약_ 접두)이거나 스캔본으로 보이면(verify 실패,
   OCR 깨진 텍스트) 인제스트하지 말고 목록으로 분리해 보고하라 (별도 처리 대상)
5. 누적 비용이 $10에 접근하면 멈추고 보고하라
전부 끝나면 kb_status 요약 + 총비용 + 검수 대기열 목록을 보고하라.
```

### 4단계. 일상 사용

- 검수: `/kb-review` (대기열 있는 문서 목록에서 선택)
- 질문: `/kb-query {연구 질문}` — 모든 수치에 출처 앵커, 없으면 없다고 답함
- 빈칸·모순: `/kb-gap` → 리서치 주제 도출
- 상태·비용: `/kb-status` — 세션 시작 시 먼저 실행
- 새 zip이 오면: `data/doxa_in/`에 넣고 3단계 프롬프트 재사용

### 문제가 생기면

- **하네스를 고쳐야 할 때**: 고치라고 지시하기 전에 `TROUBLESHOOTING.md`를 열어 §4(지시 절차)대로 — 커밋 체크포인트 먼저, 수정 허용 파일 명시, 완료 보고는 §5 헬스체크로 직접 재확인.
- **specsheet를 넣기 전에**: 사내 문서의 외부 API 전송 가능 여부를 회사 정책으로 먼저 확인 (아래 G-3).

---

## 검증 절차

1. 진짜 doxa zip 1편을 `adapters/doxa_zip.py`로 정규화: `uv run python adapters/doxa_zip.py {real.zip} --out corpus/{doc_id}/`— 래핑 폴더가 있으면 벗기고(§A-1), 해제 후 `verify_contract`를 자동 실행한다. **오염 주입은 없다**(진짜 doxa는 이미 오염돼 있음).
2. exit 0(계약 전건 통과)이면 🟢 항목은 자동 커버된 것. 실패 목록이 나오면 그 항목이 어긋난 것.
3. 🟡 항목(좌표계·오염 존재 여부 등 verify가 못 잡는 의미 수준)은 아래 "확인 방법"대로 눈으로 1편 확인하고 이 문서에 결과·일자를 기록.
4. 어긋난 건 "수정 위치"를 고치고 재검증. `adapters/doxa_zip.py` 흡수를 우선한다.

범례: 🟢 verify_contract 자동검사 / 🟡 사람 1편 눈확인 / 🔴 미구현·회사 TODO.

---

## A. zip 내부 구조 · 파일 레이아웃

| \# | 가정 (계약 문서 근거) | 의존 코드 (파일:함수) | 진짜 zip 확인 방법 | 어긋나면 고칠 곳 |
| --- | --- | --- | --- | --- |
| A-1 | 🟢 해제 시 **래핑 폴더 없이** `output.json`·`markdown/`·`page_image/`가 최상위 (\[HO\] "래핑 폴더 없음, 27건 전수 균일"; \[RG\] §1) | `doxa_zip.py:_find_contract_root`, `unpack` | `unzip -l real.zip | head` — `output.json`이 최상위인지, 앞에 폴더가 붙는지. 붙어도 `_find_contract_root`가 단일 래핑 폴더를 자동 감지·제거 | `doxa_zip._find_contract_root`(다중 중첩·특이 구조면 여기) |
| A-2 | 🟢 그림 실제 이미지 = `markdown/images/{page}p_{layout_id}.jpeg` (\[HO\]; \[RG\] §1,§3) | `verify_contract.verify` §6·§7; `doxa_zip.unpack` | verify가 PICTURE/CHART마다 파일 실존+파일명 인코딩 검사. 확장자가 `.png`거나 규칙이 다르면 실패 | `doxa_zip`에서 파일명 재매핑 + `verify_contract` 확장자 |
| A-3 | 🟢 페이지 렌더 = `page_image/page_{N}.jpeg`, N은 1부터 (\[RG\] §1) | `verify_contract.verify` §4 | verify가 page_1..N 실존·개수 검사 | `doxa_zip` 파일명 규칙 |
| A-4 | 🟡 **이미지는 PICTURE·CHART만** 보장(\[RG\] §2 "images/는 PICTURE·CHART의 실제 이미지"). mock은 TABLE 클립도 만들지만 진짜 doxa엔 없을 수 있음 | `verify_contract.IMAGE_TYPES`(={PICTURE,CHART}만 강제); `mock_doxa`는 TABLE도 클립 | 진짜 zip `images/`에 표 클립이 있는지 확인. **verify는 TABLE 이미지 존재를 강제하지 않으므로 없어도 통과** | 진짜 doxa가 표 이미지를 다른 규칙으로 주면 `verify_contract` IMAGE_TYPES 조정 |

---

## B. output.json 최상위 스키마

| \# | 가정 (계약 문서 근거) | 의존 코드 | 진짜 zip 확인 방법 | 어긋나면 고칠 곳 |
| --- | --- | --- | --- | --- |
| B-1 | 🟢 최상위 `{name, pages[], errors, groups, texts, pictures, tables}` (\[HO\] "json 최상위 {errors, groups, name, pages, pictures, tables, texts}") | `verify_contract.verify` §2; `mock_doxa.build_json` | verify 키·타입 검사 | `verify_contract` 키 목록; 엔진은 `pages`만 읽음(`engine/ingest_parse.run_ingest`) |
| B-2 | 🟢 `errors/groups/texts/pictures/tables`는 **항상 빈 배열**, 실내용은 전부 `pages[].layout[]` (\[HO\] "pictures/tables/groups/texts 는 항상 비어있다 — 최상위 배열을 믿고 순회하면 안 된다"; \[RG\] §2) | `verify_contract.verify` §2 (`== []`); `mock_doxa.build_json` | `jq '.pictures,.tables,.groups,.texts,.errors' output.json` — 모두 `[]`인지. **채워 오면 verify 실패** | 채운다면: `verify_contract`의 `==[]` 완화 + `ingest_parse`가 그 필드를 소스로 쓸지 판단(현재 `layout[]`만 소스 — 설계상 최상위 배열 무시가 정답) |

---

## C. layout\[\] 원소 스키마 · type · 재귀

| \# | 가정 (계약 문서 근거) | 의존 코드 | 진짜 zip 확인 방법 | 어긋나면 고칠 곳 |
| --- | --- | --- | --- | --- |
| C-1 | 🟢 `pages[]`={page_no, page_size{width,height}, layout\[\]}; `layout[]`={id, type, bbox{l,t,r,b}, content, level, children\[\]} (\[HO\]; \[RG\] §2) | `verify_contract.verify` §3; `mock_doxa.Element.to_json`, `_bbox_dict` | verify 원소 스키마 검사. **bbox 키가** `x0/y0/x1/y1`**거나 배열이면 실패** | `doxa_zip`에서 bbox 키 정규화 권장(엔진 `ingest_parse._bbox_top`·`expand_records` 앵커가 `l/t/r/b` 가정) |
| C-2 | 🟢 결정적 앵커는 `(page_no, layout_id)` **뿐**(표 내부 ID 없음) → 저장소는 `p{page}-t{layout_id}` (\[HO\] "표 안에 표 ID가 없어서 결정적 앵커는 (page_no, layout_id) 뿐") | `engine/ingest_parse._match_caption`/table_id; `verify_contract` 파일명 인코딩 §6 | verify가 `{page}p_{id}` 파일명 ↔ 원소 page·id 일치 검사 | `ingest_parse` table_id 규칙(현재 `p{page}-t{id}`) |
| C-3 | 🟢 관측된 `type` **14종**: TITLE, SECTION_HEADER, TEXT, PICTURE, CAPTION, TABLE, CHART, HEADER_IMAGE, PAGE_HEADER, PAGE_FOOTER, FOOTNOTE, PAGENUMBER, FORMULA_NUMBER, FOOTER_IMAGE (\[HO\] "관측된 type 14종" — 권위 목록. \[RG\] §2는 12종으로 HEADER_IMAGE만 언급하고 FORMULA_NUMBER·FOOTER_IMAGE 누락 → **\[HO\] 우선**) | `verify_contract.ALLOWED_TYPES`(14종 전부 흡수 완료); `mock_doxa.classify`(일부만 생성) | `jq -r '.. | .type? // empty' output.json | sort -u` (children 포함). **미지 type이 나오면 verify 실패** | `verify_contract.ALLOWED_TYPES` 추가(어댑터). **엔진 침범 아님**: `ingest_parse`는 미지 type을 generic으로 흘려보내 크래시 없음; HEADER_IMAGE/FOOTER_IMAGE는 content 빈 문자열이라 무해, FORMULA_NUMBER("(1)")는 텍스트로 무해. 다만 이 둘을 `ingest_parse` 미디어/노이즈로 스킵하면 더 깔끔(비필수 개선) |
| C-4 | 🟡 **children 재귀** — **\[HO\]: 27건 중 7건에 중첩 원소 실존, 재귀 순회 필수(안 하면 표·텍스트 누락)** / **\[RG\] §2: children은 항상 비어있음** ⚠️ **두 문서 상충** | `verify_contract.iter_layout`(재귀 카운트); `engine/ingest_parse._iter_layout`(재귀); `mock_doxa.nest_children`(짝수 페이지 중첩 재현) | `jq '[.. | .children? // empty | select(length>0)] | length' output.json` 을 여러 zip에 돌려 **중첩이 실존하는 편수** 확인. \[HO\]대로 7/27이면 재귀 필수 | 어느 쪽이든 안전: `ingest_parse._iter_layout`는 이미 재귀. verify도 재귀로 표 카운트. **\[HO\] 우선**해 재귀 유지 |
| C-5 | 🟢 PICTURE/CHART는 `content` **빈 문자열**, 실이미지는 A-2 (\[HO\]; \[RG\] §2) | `mock_doxa.build_json`; `verify_contract` §7 | verify가 그림참조↔원소 1:1. 진짜 PICTURE content에 alt가 들었어도 엔진 무시 | 무해(엔진은 미디어 content 안 읽음) |

---

## D. TABLE HTML · 캡션

| \# | 가정 (계약 문서 근거) | 의존 코드 | 진짜 zip 확인 방법 | 어긋나면 고칠 곳 |
| --- | --- | --- | --- | --- |
| D-1 | 🟢 TABLE `content` = **raw HTML** `<table><tbody>…`, GFM 아님, 셀 내 개행 `<br/>` (\[HO\] "raw HTML, GFM 아님. 셀 내부 개행은 &lt;br/&gt;"; \[RG\] §2,§7-4) | `engine/ingest_parse.parse_table_html`(rowspan/colspan·`<br/>` 처리); `mock_doxa.grid_to_html` | 진짜 TABLE content 앞머리: `<table`로 시작하는지, `<thead>`·속성·`colspan/rowspan`이 붙는지 확인 | 파서는 `<tr>`/`<t[dh] 속성>`/`<br>`/rowspan/colspan을 이미 처리(`parse_table_html`). thead 그룹핑만 tr로 뭉뚱그려짐(대개 무해) |
| D-2 | 🟢 표 캡션은 **별도 CAPTION 원소**, "T A B L E 2"처럼 **자간이 벌어짐** → 정규화 필요, bbox 근접도로 표와 매칭 (\[HO\] "캡션은 별도 CAPTION 원소이고 'T A B L E 2'처럼 자간이 벌어진 형태라 정규화가 필요하며, bbox 근접도로 표와 매칭") | 복원 `engine/ingest_parse.normalize_caption`; 매칭 `_match_caption`; mock 재현 `mock_doxa.Corruptor.caption_spacing` | 진짜 CAPTION content가 자간 벌어져 오는지 확인(예: `"T A B L E 2. …"`) | 다른 형태로 깨지면 `ingest_parse.normalize_caption` 정규식 조정 |
| D-3 | 🟡 표 각주 **전용 타입 없음** — 인접 TEXT·캡션에서 추정, page_image로 재확인 (\[HO\] "표 각주 전용 타입이 없다") | `engine/ingest_parse._footnote_candidates`(수집만) | 진짜 zip에서 표 아래 각주가 TEXT/FOOTNOTE로 오는지 확인 | `_footnote_candidates` 수집 범위 |

---

## E. markdown/output.md · 오염 패턴 (진짜 doxa 버그 — 가장 중요)

md는 **표시용 파생물**이고 엔진 소스는 output.json이다(\[HO\] "output.json이 진짜 소스, output.md는 아니다"). md는 페이지·표 수 교차검증에만 쓴다.

| \# | 가정 (계약 문서 근거) | 의존 코드 | 진짜 zip 확인 방법 | 어긋나면 고칠 곳 |
| --- | --- | --- | --- | --- |
| E-1 | 🟢 `<!-- page-break:page-N -->` 주석이 `pages[]`와 **1:1** (\[HO\] "페이지 구분 주석만 pages\[\]와 1:1로 신뢰 가능"; \[RG\] §2) | `verify_contract` §4(주석수=pages=page_image); `engine/ingest_parse`(교차검증) | verify 3중 일치 검사. 진짜 주석 문자열이 다르면 실패 | `verify_contract.PAGEBREAK_RE` + `ingest_parse` 정규식 통일 |
| E-2 | 🟢 표는 md에 raw `<table>` 인라인(= json TABLE content와 동일) (\[RG\] §2,§7-4 "표는 &lt;table&gt; 태그로 찾아야") | `verify_contract` §5(각 json TABLE content ⊂ md) | verify 표수·인라인 일치. 진짜가 md에선 표를 이미지로 넣으면 불일치 | `ingest_parse`의 md `<table>` 카운트 교차검증 완화 |
| **E-3** | 🟡 **위첨자 소실 버그**(가장 중요): doxa가 `10⁴` 위첨자를 지수 구분 없이 이어붙여 `104` 리터럴로 만든다. `a×10ᵇ`는 "10"이 정규식에서 두 글자를 소비해 **우연히 복구**되지만, 곱셈기호 없는 맨 지수는 **진짜 숫자와 구분 불가 — page_image 대조 없이 못 품** (\[HO\] "위첨자 소실 버그, 배치 인제스트 중 발견, 가장 중요") | mock 재현 `mock_doxa.Corruptor.superscript`(주입건수 로그화); 하류 탐지 `engine/parse_values.py`(오염 후보 `10\d{1,2}`·`×10` 복구), 플래그 `records.yaml:doxa_corrupted`, `check_records.py` | **지수 표기 있는 진짜 표/본문**(예: 전기전도도 `10^n S/m`)에서 `10n`으로 뭉개졌는지 vs 유니코드 `10⁴`·`<sup>`로 보존됐는지 **반드시 눈으로 1편 확인** | **보존됐다면** 오염탐지는 죽은코드(무해). **다른 형태로 깨지면**(예: `<sup>` 잔재, `10 4` 공백) 그 실제 패턴을 `parse_values.py`에 반영. — 이 항목이 doxa_corrupted 설계의 유일한 실질 근거 |
| E-4 | 🟡 md 하이픈 이스케이프 `\-` (예: `PAN\-Based`, `electron\-donating`) (\[HO\] "\\- 같은 이스케이프"; \[RG\] §2 예시) | mock `Corruptor.hyphen_escape`; 엔진은 json 소스라 회피 | 진짜 md에서 `grep -c '\\-' output.md` | md 보조라 영향 작음. text.md 재구성 시 정규화(`ingest_parse`) |
| E-5 | 🟡 md 문장 중 리터럴 `<br />` (원본 줄바꿈 흔적) (\[HO\] "리터럴 &lt;br /&gt; 태그가 끼어든 오염"; \[RG\] §2) | mock `Corruptor.br_lines` | `grep -c '<br />' output.md` | 위와 동일(md 보조) |
| E-6 | 🟡 헤더/푸터(저널명·페이지번호)가 본문 사이 노이즈로 잔류 (\[RG\] §2) | `mock_doxa.classify`(PAGE_HEADER/FOOTER 남김); 엔진 `ingest_parse._NOISE_TYPES`가 걸러냄 | 진짜 json에 PAGE_HEADER/FOOTER 원소가 오는지 | 무해(엔진이 NOISE_TYPES로 제거) |

---

## F. 좌표계 · 시각 강조(하이라이트)

| \# | 가정 (계약 문서 근거) | 의존 코드 | 진짜 zip 확인 방법 | 어긋나면 고칠 곳 |
| --- | --- | --- | --- | --- |
| F-1 | 🟡 bbox 단위 = **PDF 포인트, 원점 좌상단(으로 보임)** (\[HO\]·\[RG\] §2 "원점 좌상단 기준으로 보임" — 추정 표현) | `mock_doxa._bbox_dict`; 엔진 `ingest_parse._bbox_top`·`_match_caption`(수직거리) | 페이지 상단 제목의 `t`가 작고 하단 푸터의 `t`가 큰지 확인. 좌하단 원점이면 t가 뒤집힘 | `doxa_zip`에서 y 뒤집기 정규화(엔진 앵커는 페이지 내 상대 위치만 쓰므로 일관성만 맞으면 됨) |
| F-2 | 🟡 형광펜 **하이라이트는 page_image에만** 존재, json/md 어디에도 마킹 없음. "사람이 중요표시한 부분"은 `page_image/*.jpeg`를 눈으로 봐야 함 (\[HO\] "하이라이트는 시각 정보뿐 — page_image를 직접 훑어…"; \[RG\] §4-1) | 검수/카드 단계(`/kb-review` 스킬, page_image 열람) | `HIGHLIGHTED_` 접두 zip을 열어 page_image에 노란 강조가 있는지, content엔 없는지 확인 | 하이라이트 페이지 번호를 카드에 기록하는 검수 흐름. 엔진 파싱과 무관 |

---

## G. 회사 TODO — mock/집 배치가 다루지 않은 변종 (🔴 미구현)

집 배치는 born-digital 논문만 다뤘다. 아래는 mock 범위 밖이며 회사에서 별도 확인·구현한다.

| \# | 항목 (계약 문서 근거) | 왜 mock/집에 없나 | 회사에서 할 일 | 관련 위치 |
| --- | --- | --- | --- | --- |
| G-1 | 🔴 **OCR 깨진 스캔본**: 1992년 논문 1건, OCR 심하게 깨짐 — `"±"→"-+"`, `"μm"→"tzm"`, `"10¹⁰ Ω cm"→"101~ ~ cm"`. **output.json 자체를 못 믿고 page_image가 유일 근거** (\[HO\] "스캔본은 전혀 다른 리스크") | mock은 born-digital 전제(pymupdf 텍스트 레이어) | 스캔본을 배치에서 **제외**하고 별도 경로 보류. 필요 시 `needs_image_review`로 검수 유도(값 지어내지 않음) | `config/doc_types/paper.yaml` 리스크 플래그; 하류 `check_records` |
| G-2 | 🔴 **특허요약 zip 구조 다름**: 1페이지에 **TITLE 없음**(TITLE이 문서 뒤 특허마다 하나씩), 분할은 섹션헤더가 아니라 **특허번호 정규식** `(?:US|EP|KR|JP|CN)\d{6,}` 기준(특허 1건=1청크) (\[HO\] "특허요약 zip은 구조가 다르다"; \[RG\] §4-2) | 배치 제외 대상이었음 | `patent_digest.yaml` 스텁 활성화 + 특허번호 정규식 분할 구현 | `config/doc_types/patent_digest.yaml`(현재 스텁) |
| G-3 | 🔴 **사내 specsheet 외부 전송 정책**: grade 분리·test_standard 필수·단위 리스크. **사내 문서를 외부 Anthropic API로 보낼 수 있는지 회사 정책 확인 필수** | 집엔 공개 논문만 있음 | 정책 확인. `engine/llm_gateway.py`**가 외부 API로 텍스트를 보내는 유일 지점** — 정책상 불가하면 이 파일 하나만 사내 엔드포인트로 교체 | `config/doc_types/specsheet.yaml`; `engine/llm_gateway.py` |
| G-4 | 🟢 `adapters/doxa_zip.py` **= 진짜 doxa와 엔진의 유일 접합부** (이번에 작성 완료) | — | 진짜 zip 1편으로 A-1 래핑 폴더 감지·정규화가 실제로 되는지 확인(집 테스트는 mock 산출물 왕복 `tests/test_doxa_zip.py`로 대체) | `adapters/doxa_zip.py` |
| G-5 | 🟡 **중복 문서**: 동일 논문이 파일명만 다르게 여러 zip으로 옴(확인된 3건 등) (\[RG\] §6) | 파일명 태그는 doxa 메타 아님 | 제목 유사 zip은 첫 페이지 대조로 중복 판정, 카드 `duplicates`에 기록해 중복 카운트/인용 방지 | 카드 생성(`engine/make_card.py`) |

---

## 합격 기준

- 진짜 zip 1편 → `adapters/doxa_zip.py` 정규화 → `verify_contract` **전건 통과**(🟢 자동 커버).
- 🟡 항목(E-3 위첨자·F-1 좌표·D-2 캡션·D-1 표HTML·A-4 이미지범위·F-2 하이라이트)은 사람이 1편 눈확인 후 이 문서에 **확인일자·결과 기록**.
- 어긋난 항목은 `adapters/doxa_zip.py` **우선** 흡수. 흡수 불가한 계약 변경만 엔진에 반영하고, 그 경우 seam 위반이므로 별도 보고.
- OCR·특허·specsheet(G-1\~3)는 별도 이터레이션으로 분리하고 이 배치 완료 정의에서 제외.