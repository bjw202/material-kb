"""[LLM ③] 문서 카드 1회 (ARCHITECTURE §2, §4).

입력: title·abstract·섹션 헤더·표 캡션 다이제스트(~2k 토큰). 출력: topics(한국어)·
key_claims(각각 앵커 필수)·materials. 서지 기계 필드(title/authors/year)는 결정적으로
채우고 LLM은 topics·claims만 — 토큰 절약 + 환각 최소화.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from engine.llm_gateway import LLMGateway

CARD_SCHEMA = {
    "type": "object",
    "properties": {
        "topics": {"type": "array", "items": {"type": "string"}},
        "key_claims": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "claim": {"type": "string"},
                    "anchor": {
                        "type": "object",
                        "properties": {
                            "page": {"type": ["integer", "null"]},
                            "table": {"type": ["string", "null"]},
                        },
                        "required": ["page"],
                        "additionalProperties": False,
                    },
                },
                "required": ["claim", "anchor"],
                "additionalProperties": False,
            },
        },
        "materials": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["topics", "key_claims", "materials"],
    "additionalProperties": False,
}


def build_digest(text_md: str, tables: list[dict], max_chars: int = 7000) -> str:
    """title·abstract·섹션 헤더·표 캡션만 뽑아 압축(~2k 토큰)."""
    lines = text_md.splitlines()
    title = next((l[2:] for l in lines if l.startswith("# ")), "")
    sections = [l[3:] for l in lines if l.startswith("## ")]
    # abstract: 'Abstract:' 포함 문단
    abstract = ""
    for l in lines:
        if re.search(r"\babstract\b", l, re.IGNORECASE) and len(l) > 80:
            abstract = l
            break
    # 캡션에 내부 table_id·page를 붙여 key_claims가 정확히 앵커하도록.
    captions = [{"table_id": t["table_id"], "page": t["page"], "caption": t["caption"]}
                for t in tables if t.get("caption")]
    digest = {
        "title": title,
        "abstract": abstract[:2500],
        "sections": sections[:40],
        "table_captions": captions,
    }
    return json.dumps(digest, ensure_ascii=False)[:max_chars]


def make_card(doc_dir: Path, gateway: LLMGateway, *, model: str = "sonnet") -> dict:
    """카드의 LLM 부분(topics/key_claims/materials)을 생성해 반환."""
    doc_dir = Path(doc_dir)
    doc_id = doc_dir.name
    text_md = (doc_dir / "text.md").read_text(encoding="utf-8")
    table_paths = sorted((doc_dir / "tables").glob("*.json"))
    tables = [json.loads(p.read_text(encoding="utf-8")) for p in table_paths]

    prompt = (
        "아래 논문 다이제스트로 카드의 세 필드를 만들어라.\n"
        "- topics: 한국어 주제어 3~7개 (예: '열전도', 'GNP/PP 복합재', '결정화도').\n"
        "- key_claims: 핵심 주장 2~5개. 각 claim은 한국어 한 문장. anchor.page 필수 — "
        "table_captions[].page에서 근거 표의 page를 그대로 쓰고, 표 근거면 anchor.table에는 "
        "내부 table_id(예 'p9-t13')를 써라(논문의 'Table 2' 라벨 말고).\n"
        "- materials: 등장 재료명(약어 그대로).\n\n"
        f"다이제스트(JSON):\n{build_digest(text_md, tables)}"
    )
    return gateway.call("make_card", prompt, CARD_SCHEMA, doc_id=doc_id, model=model)
