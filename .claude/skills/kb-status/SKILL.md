---
name: kb-status
description: 지식베이스 상태를 보고한다. /kb-status. 문서별 단계, 검수 대기열, 레지스트리 크기, 누적 토큰·비용, 이어하기 제안. 세션 시작 시 첫 실행 권장.
---

# /kb-status — 상태·이어하기

1. `uv run python -m engine.kb_status` 실행, 출력을 그대로 제시한다 (문서별 단계: 코퍼스만/초안/검수대기 n건/확정, 레코드 통계 auto·human·draft, 레지스트리 confirmed+draft 델타, 누적 LLM 호출·토큰·비용).
2. `git status --short`로 미커밋 변경도 요약.
3. **이어하기 제안**: 검수 대기열이 있으면 `/kb-review {doc_id}`부터, 미인제스트 PDF(polymer-paper-download/ 등)가 있으면 `/kb-ingest` 후보로, gap_report가 오래됐으면 `/kb-gap` 갱신을 제안.
