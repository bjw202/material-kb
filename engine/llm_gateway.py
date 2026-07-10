"""LLM 호출 유일 통로 (ARCHITECTURE §3).

모든 LLM 판단은 이 게이트웨이를 통과한다. 프롬프트 조립(domain_context 주입) →
`claude -p --output-format json` 실행 → 응답에서 JSON 추출 → jsonschema 검증
(실패 시 상한 내 재시도) → usage/cost를 문서별·전역 metrics에 기록.

상한(문서당 호출 수, 프롬프트 길이, 배치 누적 비용)을 초과하면 조용히 계속하지
않고 예외를 던진다. subprocess 실행은 runner 파라미터로 주입 가능(테스트용).
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

import jsonschema

# 저장소 루트: engine/llm_gateway.py 기준 한 단계 위.
REPO_ROOT = Path(__file__).resolve().parent.parent
DOMAIN_CONTEXT_PATH = REPO_ROOT / "config" / "domain_context.md"

# 상한 기본값 (ARCHITECTURE §3). config 파일 두지 않고 상수로 고정.
DEFAULT_MAX_CALLS_PER_DOC = 8          # 3종 + 재시도 여유 5
DEFAULT_MAX_PROMPT_CHARS = 105_000     # ~30k 토큰 상당 (문자수/3.5 기준)
DEFAULT_MAX_BATCH_COST_USD = 10.0      # 배치 누적 비용 상한
# claude -p 멀티턴 캐시 부풀림 억제(§2 실수7) — 태스크별 차등 (2026-07-10 재인제스트 실측):
# 응답 크기가 작고 예측 가능한 태스크는 1턴 강제로 입력 토큰 대폭 절감(map_tables 331k→48k,
# make_card 94k→47k, 재시도 0). normalize_materials는 응답이 미매칭 재료 수에 비례해
# 1턴 완결 실패가 재현됨 — 제한하지 않는다. 미등록 태스크 기본값 = None(제한 없음, 안전측).
TASK_MAX_TURNS: dict[str, int] = {"map_tables": 1, "make_card": 1}
DEFAULT_MAX_TURNS: Optional[int] = None  # 생성자 전역 강제용. None이면 태스크별 표를 따른다
CHARS_PER_TOKEN = 3.5                  # 입력 토큰 추정 계수
# 호출당 고정 시스템 오버헤드(캐시 입력) — 2026-07-07 실측 ~25k. dry-run 추정에 합산.
PER_CALL_OVERHEAD_TOKENS = 25_000

# JSON only 지시 (result 텍스트가 펜스로 감싸지는 것을 억제).
JSON_ONLY_INSTRUCTION = (
    "출력은 반드시 유효한 JSON 하나만. 마크다운 코드펜스(```), 설명 문장, "
    "선행/후행 텍스트를 절대 붙이지 마라."
)


class GatewayLimitError(RuntimeError):
    """상한(호출 수·프롬프트 길이·배치 비용) 초과. 조용히 계속하지 않고 멈춘다."""


class GatewaySchemaError(RuntimeError):
    """재시도 상한까지 스키마 검증을 통과하지 못함."""


def _default_runner(args: list[str]) -> str:
    """실제 subprocess 실행. stdout(문자열)을 반환한다."""
    proc = subprocess.run(args, capture_output=True, text=True, encoding="utf-8")
    if proc.returncode != 0:
        raise RuntimeError(
            f"claude CLI 실패 (exit {proc.returncode}): {proc.stderr.strip()[:500]}"
        )
    return proc.stdout


def _extract_json(text: str) -> object:
    """result 텍스트에서 JSON 한 덩어리를 추출한다.

    1) 그대로 파싱 시도 2) ```json ... ``` 펜스 제거 후 시도
    3) 첫 여는 괄호~짝 닫는 괄호 구간을 스캔해 파싱.
    """
    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if fence:
        candidate = fence.group(1).strip()
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            text = candidate

    # 균형 괄호 스캔: object 또는 array.
    for opener, closer in (("{", "}"), ("[", "]")):
        start = text.find(opener)
        if start == -1:
            continue
        depth = 0
        in_str = False
        esc = False
        for i in range(start, len(text)):
            ch = text[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == opener:
                depth += 1
            elif ch == closer:
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(text[start:i + 1])
                    except json.JSONDecodeError:
                        break
    raise json.JSONDecodeError("result 텍스트에서 JSON을 추출하지 못함", text, 0)


class LLMGateway:
    """LLM 호출·검증·계량의 단일 지점."""

    def __init__(
        self,
        *,
        runner: Callable[[list[str]], str] = _default_runner,
        max_calls_per_doc: int = DEFAULT_MAX_CALLS_PER_DOC,
        max_prompt_chars: int = DEFAULT_MAX_PROMPT_CHARS,
        max_batch_cost_usd: float = DEFAULT_MAX_BATCH_COST_USD,
        repo_root: Path = REPO_ROOT,
        dry_run: bool = False,
        max_turns: Optional[int] = DEFAULT_MAX_TURNS,
    ) -> None:
        self.runner = runner
        self.max_calls_per_doc = max_calls_per_doc
        self.max_prompt_chars = max_prompt_chars
        self.max_batch_cost_usd = max_batch_cost_usd
        self.repo_root = Path(repo_root)
        self.dry_run = dry_run
        # §2 실수7 대책: claude -p가 내부적으로 여러 턴을 돌면 캐시 재읽기가 누적되어
        # 입력 토큰이 배가된다(실측: 93k→331k). 정수면 전 태스크 전역 강제,
        # None(기본)이면 TASK_MAX_TURNS 태스크별 표를 따른다.
        self.max_turns = max_turns

        self._calls_per_doc: dict[str, int] = {}
        self._batch_cost_usd: float = 0.0
        self._domain_context: Optional[str] = None

    # -- 프롬프트 조립 -------------------------------------------------------

    def _load_domain_context(self) -> str:
        if self._domain_context is None:
            path = self.repo_root / "config" / "domain_context.md"
            self._domain_context = path.read_text(encoding="utf-8") if path.exists() else ""
        return self._domain_context

    def _assemble_prompt(self, prompt: str, schema: dict) -> str:
        parts = [
            "# 도메인 배경",
            self._load_domain_context(),
            "# 출력 규약",
            JSON_ONLY_INSTRUCTION,
            "출력은 아래 JSON 스키마를 만족해야 한다:",
            json.dumps(schema, ensure_ascii=False),
            "# 과제",
            prompt,
        ]
        return "\n\n".join(p for p in parts if p)

    # -- 계량 ---------------------------------------------------------------

    def _record(
        self,
        *,
        ts: str,
        task: str,
        doc_id: str,
        model: str,
        input_tokens: int,
        output_tokens: int,
        cost_usd: float,
        retries: int,
        ok: bool,
        dry_run: bool = False,
    ) -> None:
        """호출 1건을 계량에 기록.

        kb/metrics.jsonl은 전역 **append-only 측정 이력**이다 — 토큰 경제가 1급 제약인
        이 프로젝트의 삭제 금지 대상. 어떤 정리 작업에서도 지우지 마라(없으면 생성).
        """
        entry = {
            "ts": ts,
            "task": task,
            "doc_id": doc_id,
            "model": model,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cost_usd": round(cost_usd, 6),
            "retries": retries,
            "ok": ok,
            "dry_run": dry_run,
        }

        # 전역 append (kb/metrics.jsonl).
        global_path = self.repo_root / "kb" / "metrics.jsonl"
        global_path.parent.mkdir(parents=True, exist_ok=True)
        with global_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

        # 문서별 누적 (kb/docs/{doc_id}/metrics.json).
        doc_path = self.repo_root / "kb" / "docs" / doc_id / "metrics.json"
        doc_path.parent.mkdir(parents=True, exist_ok=True)
        if doc_path.exists():
            data = json.loads(doc_path.read_text(encoding="utf-8"))
        else:
            data = {
                "doc_id": doc_id,
                "calls": [],
                "totals": {
                    "calls": 0,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "cost_usd": 0.0,
                },
            }
        data["calls"].append(entry)
        if not dry_run:
            t = data["totals"]
            t["calls"] += 1
            t["input_tokens"] += input_tokens
            t["output_tokens"] += output_tokens
            t["cost_usd"] = round(t["cost_usd"] + cost_usd, 6)
        doc_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    @staticmethod
    def _usage_input_tokens(usage: dict) -> int:
        """실제 청구 입력 토큰: 신규 + 캐시 읽기 + 캐시 생성."""
        return (
            usage.get("input_tokens", 0)
            + usage.get("cache_read_input_tokens", 0)
            + usage.get("cache_creation_input_tokens", 0)
        )

    # -- 공개 API -----------------------------------------------------------

    def call(
        self,
        task: str,
        prompt: str,
        schema: dict,
        *,
        doc_id: str,
        model: str = "sonnet",
        max_retries: int = 2,
        ts: Optional[str] = None,
    ) -> dict:
        """LLM을 호출해 스키마를 만족하는 dict를 반환한다.

        상한 초과 시 GatewayLimitError, 재시도 소진 시 GatewaySchemaError.
        dry_run 모드에서는 실행 없이 호출 계획을 반환·기록한다.
        """
        ts = ts or datetime.now(timezone.utc).isoformat()
        full_prompt = self._assemble_prompt(prompt, schema)

        if len(full_prompt) > self.max_prompt_chars:
            raise GatewayLimitError(
                f"[{doc_id}/{task}] 프롬프트 길이 {len(full_prompt)}자 > "
                f"상한 {self.max_prompt_chars}자. 입력을 분할하라."
            )

        # 프롬프트 내용 토큰 + 호출당 고정 시스템 오버헤드(실측 ~25k).
        est_content_tokens = int(len(full_prompt) / CHARS_PER_TOKEN)
        est_input_tokens = est_content_tokens + PER_CALL_OVERHEAD_TOKENS

        if self.dry_run:
            plan = {
                "task": task,
                "doc_id": doc_id,
                "model": model,
                "estimated_content_tokens": est_content_tokens,
                "per_call_overhead_tokens": PER_CALL_OVERHEAD_TOKENS,
                "estimated_input_tokens": est_input_tokens,
                "would_call": True,
            }
            self._record(
                ts=ts, task=task, doc_id=doc_id, model=model,
                input_tokens=est_input_tokens, output_tokens=0,
                cost_usd=0.0, retries=0, ok=True, dry_run=True,
            )
            return plan

        args_base = [
            "claude", "-p", full_prompt,
            "--model", model,
            "--output-format", "json",
        ]
        # 전역 강제(self.max_turns)가 없으면 태스크별 표(TASK_MAX_TURNS)를 따른다.
        effective_max_turns = self.max_turns if self.max_turns is not None \
            else TASK_MAX_TURNS.get(task)
        if effective_max_turns is not None:
            args_base += ["--max-turns", str(effective_max_turns)]

        last_error: Optional[str] = None
        retries = 0
        for attempt in range(max_retries + 1):
            # 문서당 호출 상한 (재시도 포함해 실 호출마다 카운트).
            used = self._calls_per_doc.get(doc_id, 0)
            if used >= self.max_calls_per_doc:
                raise GatewayLimitError(
                    f"[{doc_id}] 호출 상한 {self.max_calls_per_doc} 초과 "
                    f"(task={task}). 멈춘다."
                )
            self._calls_per_doc[doc_id] = used + 1

            args = list(args_base)
            if last_error is not None:
                # 재시도: 스키마 오류를 프롬프트 끝에 덧붙인다.
                args[2] = (
                    full_prompt
                    + f"\n\n# 재시도 사유\n이전 출력이 스키마 검증에 실패했다: "
                    + f"{last_error}\n스키마를 정확히 준수한 JSON만 다시 출력하라."
                )

            stdout = self.runner(args)
            outer = json.loads(stdout)
            usage = outer.get("usage", {}) or {}
            cost = float(outer.get("total_cost_usd", 0.0) or 0.0)
            in_tok = self._usage_input_tokens(usage)
            out_tok = usage.get("output_tokens", 0)

            # 배치 누적 비용 상한.
            self._batch_cost_usd += cost
            if self._batch_cost_usd > self.max_batch_cost_usd:
                self._record(
                    ts=ts, task=task, doc_id=doc_id, model=model,
                    input_tokens=in_tok, output_tokens=out_tok,
                    cost_usd=cost, retries=attempt, ok=False,
                )
                raise GatewayLimitError(
                    f"배치 누적 비용 ${self._batch_cost_usd:.4f} > "
                    f"상한 ${self.max_batch_cost_usd:.2f}. 멈춘다."
                )

            result_text = outer.get("result", "")
            try:
                parsed = _extract_json(result_text)
                jsonschema.validate(parsed, schema)
            except (json.JSONDecodeError, jsonschema.ValidationError) as exc:
                last_error = str(exc).splitlines()[0][:300]
                retries = attempt + 1
                self._record(
                    ts=ts, task=task, doc_id=doc_id, model=model,
                    input_tokens=in_tok, output_tokens=out_tok,
                    cost_usd=cost, retries=attempt, ok=False,
                )
                continue

            self._record(
                ts=ts, task=task, doc_id=doc_id, model=model,
                input_tokens=in_tok, output_tokens=out_tok,
                cost_usd=cost, retries=attempt, ok=True,
            )
            return parsed

        raise GatewaySchemaError(
            f"[{doc_id}/{task}] {max_retries + 1}회 시도 후에도 스키마 검증 실패. "
            f"마지막 오류: {last_error}"
        )


# -- CLI 진입점 (스모크 테스트) ---------------------------------------------

def _smoke() -> int:
    """haiku에 사소한 JSON 과제를 시켜 스키마 검증까지 통과함을 확인한다."""
    gw = LLMGateway()
    schema = {
        "type": "object",
        "properties": {
            "polymer": {"type": "string"},
            "is_thermoplastic": {"type": "boolean"},
        },
        "required": ["polymer", "is_thermoplastic"],
        "additionalProperties": False,
    }
    prompt = (
        "PEEK라는 폴리머에 대해 JSON 객체를 출력하라. "
        'polymer 필드에는 "PEEK"를, is_thermoplastic 필드에는 열가소성 여부(boolean)를 넣어라.'
    )
    result = gw.call(
        "smoke", prompt, schema, doc_id="__smoke__", model="haiku",
    )
    print("스모크 결과:", json.dumps(result, ensure_ascii=False))
    doc_metrics = REPO_ROOT / "kb" / "docs" / "__smoke__" / "metrics.json"
    if doc_metrics.exists():
        totals = json.loads(doc_metrics.read_text(encoding="utf-8"))["totals"]
        print("실측 metrics:", json.dumps(totals, ensure_ascii=False))
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="LLM 게이트웨이")
    parser.add_argument("--smoke", action="store_true", help="haiku 스모크 호출 1회")
    args = parser.parse_args(argv)
    if args.smoke:
        return _smoke()
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
