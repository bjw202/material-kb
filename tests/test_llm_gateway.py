"""engine/llm_gateway.py 검증. 실제 claude CLI 없이 runner를 주입해 시험한다."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from engine.llm_gateway import (
    GatewayLimitError,
    GatewaySchemaError,
    LLMGateway,
    _extract_json,
)

SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "string"}},
    "required": ["answer"],
    "additionalProperties": False,
}


def _outer(result_text: str, *, cost: float = 0.01,
           input_tokens: int = 25000, output_tokens: int = 40) -> str:
    """claude -p --output-format json 의 바깥 JSON 한 덩어리를 흉내낸다."""
    return json.dumps({
        "result": result_text,
        "total_cost_usd": cost,
        "usage": {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cache_read_input_tokens": 0,
            "cache_creation_input_tokens": 0,
        },
    })


def make_gateway(tmp_path: Path, responses, **kwargs) -> LLMGateway:
    """responses: runner 호출마다 순서대로 반환할 stdout 문자열 리스트."""
    calls = {"n": 0}
    seq = list(responses)

    def runner(args):
        i = calls["n"]
        calls["n"] += 1
        return seq[i]

    gw = LLMGateway(runner=runner, repo_root=tmp_path, **kwargs)
    gw._runner_calls = calls  # 시험에서 실제 호출 수 확인용
    return gw


# -- _extract_json ----------------------------------------------------------

def test_extract_plain_json():
    assert _extract_json('{"answer": "x"}') == {"answer": "x"}


def test_extract_fenced_json():
    text = 'Here you go:\n```json\n{"answer": "x"}\n```\nDone.'
    assert _extract_json(text) == {"answer": "x"}


def test_extract_json_with_surrounding_text():
    text = '설명 문장 {"answer": "x", "n": 1} 후행 텍스트'
    assert _extract_json(text) == {"answer": "x", "n": 1}


def test_extract_array():
    assert _extract_json("prefix [1, 2, 3] suffix") == [1, 2, 3]


# -- 정상 파싱 --------------------------------------------------------------

def test_call_happy_path(tmp_path):
    gw = make_gateway(tmp_path, [_outer('{"answer": "PEEK"}')])
    result = gw.call("t", "질문", SCHEMA, doc_id="doc1")
    assert result == {"answer": "PEEK"}
    assert gw._runner_calls["n"] == 1


def test_call_extracts_fenced_json(tmp_path):
    gw = make_gateway(tmp_path, [_outer('```json\n{"answer": "ok"}\n```')])
    result = gw.call("t", "질문", SCHEMA, doc_id="doc1")
    assert result == {"answer": "ok"}


# -- 스키마 실패 → 재시도 → 성공 -------------------------------------------

def test_schema_failure_then_retry_success(tmp_path):
    gw = make_gateway(tmp_path, [
        _outer('{"wrong_field": 1}'),   # 스키마 위반
        _outer('{"answer": "복구"}'),    # 재시도 성공
    ])
    result = gw.call("t", "질문", SCHEMA, doc_id="doc1", max_retries=2)
    assert result == {"answer": "복구"}
    assert gw._runner_calls["n"] == 2


def test_schema_failure_exhausts_retries(tmp_path):
    gw = make_gateway(tmp_path, [_outer('{"bad": 1}')] * 3)
    with pytest.raises(GatewaySchemaError):
        gw.call("t", "질문", SCHEMA, doc_id="doc1", max_retries=2)
    assert gw._runner_calls["n"] == 3


# -- 상한 초과 --------------------------------------------------------------

def test_call_limit_per_doc(tmp_path):
    # 매번 스키마 실패시켜 재시도로 호출 수를 소진, 상한 2로 낮춘다.
    gw = make_gateway(tmp_path, [_outer('{"bad": 1}')] * 10,
                      max_calls_per_doc=2)
    with pytest.raises(GatewayLimitError):
        gw.call("t", "질문", SCHEMA, doc_id="doc1", max_retries=5)
    assert gw._runner_calls["n"] == 2


def test_prompt_length_limit(tmp_path):
    gw = make_gateway(tmp_path, [], max_prompt_chars=50)
    with pytest.raises(GatewayLimitError):
        gw.call("t", "x" * 100, SCHEMA, doc_id="doc1")


def test_batch_cost_limit(tmp_path):
    gw = make_gateway(tmp_path, [_outer('{"answer": "a"}', cost=5.0)] * 3,
                      max_batch_cost_usd=4.0)
    with pytest.raises(GatewayLimitError):
        gw.call("t", "질문", SCHEMA, doc_id="doc1")


# -- metrics 기록 -----------------------------------------------------------

def test_metrics_recorded(tmp_path):
    gw = make_gateway(tmp_path, [_outer('{"answer": "x"}',
                                        cost=0.03, input_tokens=25000,
                                        output_tokens=50)])
    gw.call("map", "질문", SCHEMA, doc_id="docA")

    # 전역 jsonl
    global_path = tmp_path / "kb" / "metrics.jsonl"
    lines = global_path.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    entry = json.loads(lines[0])
    assert entry["task"] == "map"
    assert entry["doc_id"] == "docA"
    assert entry["ok"] is True
    assert entry["input_tokens"] == 25000
    assert entry["cost_usd"] == 0.03

    # 문서별 누적
    doc_path = tmp_path / "kb" / "docs" / "docA" / "metrics.json"
    data = json.loads(doc_path.read_text(encoding="utf-8"))
    assert data["totals"]["calls"] == 1
    assert data["totals"]["input_tokens"] == 25000
    assert data["totals"]["cost_usd"] == 0.03


def test_metrics_accumulate_and_include_retries(tmp_path):
    gw = make_gateway(tmp_path, [
        _outer('{"bad": 1}', cost=0.01),
        _outer('{"answer": "ok"}', cost=0.02),
    ])
    gw.call("map", "질문", SCHEMA, doc_id="docB", max_retries=2)

    global_path = tmp_path / "kb" / "metrics.jsonl"
    lines = global_path.read_text(encoding="utf-8").strip().splitlines()
    # 실패 1건 + 성공 1건 = 2건 기록
    assert len(lines) == 2
    assert json.loads(lines[0])["ok"] is False
    assert json.loads(lines[1])["ok"] is True

    doc_path = tmp_path / "kb" / "docs" / "docB" / "metrics.json"
    data = json.loads(doc_path.read_text(encoding="utf-8"))
    # 누적 비용은 두 호출 합산
    assert data["totals"]["cost_usd"] == pytest.approx(0.03)


# -- 캐시 토큰 합산 ---------------------------------------------------------

def test_input_tokens_include_cache(tmp_path):
    outer = json.dumps({
        "result": '{"answer": "x"}',
        "total_cost_usd": 0.01,
        "usage": {
            "input_tokens": 100,
            "output_tokens": 10,
            "cache_read_input_tokens": 24000,
            "cache_creation_input_tokens": 900,
        },
    })
    gw = make_gateway(tmp_path, [outer])
    gw.call("t", "질문", SCHEMA, doc_id="docC")
    entry = json.loads(
        (tmp_path / "kb" / "metrics.jsonl").read_text(encoding="utf-8").strip()
    )
    assert entry["input_tokens"] == 100 + 24000 + 900


# -- dry-run ----------------------------------------------------------------

def test_dry_run_no_execution(tmp_path):
    gw = make_gateway(tmp_path, [], dry_run=True)
    plan = gw.call("map", "폴리머 질문", SCHEMA, doc_id="docD")
    assert plan["would_call"] is True
    assert plan["task"] == "map"
    assert plan["estimated_input_tokens"] > 0
    # runner가 한 번도 호출되지 않음
    assert gw._runner_calls["n"] == 0
    # dry_run 기록은 남되 totals는 증가하지 않음
    doc_path = tmp_path / "kb" / "docs" / "docD" / "metrics.json"
    data = json.loads(doc_path.read_text(encoding="utf-8"))
    assert data["totals"]["calls"] == 0
    assert len(data["calls"]) == 1
    assert data["calls"][0]["dry_run"] is True
