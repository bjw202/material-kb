# material-llm-wiki — 폴리머 연구 지식베이스

논문·specsheet PDF를 직접 인제스트해 **출처 앵커가 달린 물성 레코드 + 재료 레지스트리 + 문서 카드**로 구조화하고, 에이전트형 검색으로 질의하는 개인 연구 지식베이스. 설계 기준은 `ARCHITECTURE.md`(불변 원칙: 결정적-우선·LLM 좁게, 토큰 경제 1급, git=원본, 엔진 도메인무관+`config/`).

## 세션 시작

`uv run python -m engine.kb_status` 를 먼저 실행해 상태(문서별 단계·검수 대기열·누적 비용)를 파악하고 이어한다. 워크플로는 스킬로: `/kb-ingest` `/kb-review` `/kb-query` `/kb-gap` `/kb-research` `/kb-status`.

## 답변 규칙 (질의·탐구 대화 전체에 적용, 불변)

1. **모든 수치 주장에 (문서, 페이지, 표) 앵커 인용.** 앵커는 `engine.query_records` 출력의 source 필드를 그대로 쓴다 — 눈대중·기억 인용 금지.
2. **코퍼스에 없으면 없다고 명시한다.** 지어내지 않는 것이 이 도구의 존재 이유다.
3. confirmed와 draft 레코드를 구분 표기한다 (draft는 "미검수" 딱지).
4. **갭(빈칸·모순)은 부록이 아니라 1급 출력** — 답변마다 관련 빈칸·모순을 함께 제시하고 리서치 방향으로 연결한다.
5. 수치 비교·필터·단위 변환은 코드(`engine.query_records`, `engine/parse_values.py`)로 한다. LLM 암산 금지.

## 토큰 규율 (지난 실패에서 나온 하드 룰)

- `kb/docs/*/records.yaml` **전문을 컨텍스트로 읽지 마라** — 수치는 `uv run python -m engine.query_records` 필터로 뽑는다.
- corpus 본문 탐색은 카드 라우팅 → 레지스트리 동의어 grep → 해당 `kb/docs/{doc_id}/text.md`의 필요 구간만 Read. 문서 통째 읽기는 최후수단.
- `corpus/*/page_image/`는 **검수(/kb-review)에서만** 연다. 인제스트·질의 중 이미지 금지.
- 인제스트의 LLM 호출은 전부 `engine/llm_gateway.py` 경유(스크립트 내부) — 세션이 직접 표를 해석하지 않는다. 배치는 문서 직렬.
- `kb/metrics.jsonl`은 append-only 측정 이력 — **삭제 금지.**
- 서브에이전트에 작업을 위임할 때 설계 문서 전문·거대 예시 파일을 읽게 하지 마라. 필요한 사실을 브리프에 압축해 전달한다.

## 코드 수정 작업 규약

engine/·adapters/·config/를 수정하는 작업은 **착수 전에 `TROUBLESHOOTING.md` §1(절대 불변식 9개)을 읽고**, 수정이 불변식을 건드리면 구현하지 말고 사용자에게 보고한다. 마감은 `TROUBLESHOOTING.md` §5 헬스체크(pytest 전건 + 실물 `--reexpand` 재확인)로 한다. 지시받은 파일 밖은 수정하지 않는다.

## 저장소 규칙

- `corpus/{doc_id}/`는 인제스트 후 불변. 재인제스트는 폴더 삭제 후. `corpus/`·`kb/docs/`는 gitignore 대상이므로 재인제스트 전 백업 권장.
- `config/materials.yaml`은 append-and-confirm 단조 성장 — 파괴적 재빌드·병렬 쓰기 금지. 델타는 문서 로컬(`registry_delta.yaml`)에 쌓고 검수 확정 때 `engine.merge_registry`로 직렬 병합.
- `kb/index/`는 파생물 — 의심되면 지우고 `engine.build_index` 재실행.
- `value_raw`는 원문 불변(한 글자도 수정 금지). 수정이 필요하면 검수에서 레코드 필드로.
- 파이썬 실행은 `uv run`, 파일 I/O UTF-8, 경로는 저장소 상대.

## 보안

`engine/llm_gateway.py`가 외부(Anthropic API) 전송의 유일한 지점이다. 사내 specsheet 등 민감 문서의 전송 가능 여부는 회사 정책 확인 전까지 보류 — 정책 확인은 사용자 소관.
