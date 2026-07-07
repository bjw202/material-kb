"""재료명 → canonical ID 결정적 매칭 (ARCHITECTURE §2 d단계).

레지스트리(config/materials.yaml + 로컬 델타)의 id·name·synonyms를 casefold·
공백정규화·하이픈/슬래시 변형 무시로 매칭한다. 복합 표기 분해는 하지 않는다
(그건 LLM 컬럼 매핑 소관) — 단일 이름 lookup만. grep 동의어 확장·섹션 태깅을 위한
find_known(text)는 알려진 synonym이 단어 경계로 나타나는 위치를 돌려준다.

CLI:  uv run python engine/match_registry.py "MWCNT"
"""

from __future__ import annotations

import argparse
import json
import re
from functools import lru_cache
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
MATERIALS_PATH = REPO_ROOT / "config" / "materials.yaml"


def _normalize_name(s: str) -> str:
    """매칭 정규형: casefold + 괄호/하이픈/슬래시/공백 정리. 표기 변형 흡수용."""
    s = s.strip().casefold()
    s = s.replace("‐", "-").replace("‑", "-")  # 특수 하이픈
    s = re.sub(r"[()]", " ", s)
    s = re.sub(r"[\s\-_/]+", " ", s)
    return s.strip()


class MaterialRegistry:
    """레지스트리 로드 + 정규형 인덱스. 로컬 델타를 얹을 수 있다."""

    def __init__(self, materials_path: Path = MATERIALS_PATH,
                 local_delta: list[dict] | None = None):
        data = yaml.safe_load(materials_path.read_text(encoding="utf-8"))
        self.materials: list[dict] = list(data.get("materials", []))
        if local_delta:
            self.materials.extend(local_delta)
        # norm → (material, matched_by)  — 첫 등록 우선.
        self._index: dict[str, tuple[dict, str]] = {}
        for m in self.materials:
            self._register(m)

    def _register(self, m: dict) -> None:
        for kind, keys in (("id", [m["id"]]), ("name", [m["name"]]),
                           ("synonym", list(m.get("synonyms", [])))):
            for k in keys:
                norm = _normalize_name(k)
                if norm and norm not in self._index:
                    self._index[norm] = (m, kind)

    def match(self, name: str) -> dict | None:
        """이름 하나 → 레지스트리 항목(dict) 또는 None."""
        hit = self._index.get(_normalize_name(name))
        return hit[0] if hit else None

    def match_detail(self, name: str) -> dict | None:
        """이름 하나 → {id, matched_by} 또는 None."""
        hit = self._index.get(_normalize_name(name))
        return {"id": hit[0]["id"], "matched_by": hit[1]} if hit else None

    def match_id(self, name: str) -> str | None:
        hit = self._index.get(_normalize_name(name))
        return hit[0]["id"] if hit else None

    def is_confirmed(self, material_id: str) -> bool:
        for m in self.materials:
            if m["id"] == material_id:
                return m.get("status") == "confirmed"
        return False

    def find_known(self, text: str) -> list[dict]:
        """text에서 알려진 재료 표기를 단어 경계로 찾는다 → [{id, matched_by, text, span}].

        긴 표기 우선(예 'MWCNT'가 'CNT'보다 먼저). 겹치는 매치는 긴 것만 남긴다.
        """
        if not text:
            return []
        # 표기 → (id, kind). 긴 것 우선 정렬해 최장 매치.
        variants: list[tuple[str, str, str]] = []  # (raw_key, id, kind)
        for m in self.materials:
            for kind, keys in (("id", [m["id"]]), ("name", [m["name"]]),
                               ("synonym", list(m.get("synonyms", [])))):
                for k in keys:
                    if k and k.strip():
                        variants.append((k, m["id"], kind))
        variants.sort(key=lambda t: len(t[0]), reverse=True)

        results: list[dict] = []
        taken: list[tuple[int, int]] = []
        for key, mid, kind in variants:
            pat = re.compile(r"(?<![A-Za-z0-9])" + re.escape(key) + r"(?![A-Za-z0-9])",
                             re.IGNORECASE)
            for mo in pat.finditer(text):
                span = (mo.start(), mo.end())
                if any(span[0] < e and s < span[1] for s, e in taken):
                    continue  # 이미 더 긴 표기가 차지한 구간
                taken.append(span)
                results.append({"id": mid, "matched_by": kind,
                                "text": mo.group(0), "span": [span[0], span[1]]})
        results.sort(key=lambda r: r["span"][0])
        return results


@lru_cache(maxsize=1)
def _default_registry() -> MaterialRegistry:
    return MaterialRegistry()


def match(name: str, extra_registry: list[dict] | None = None) -> dict | None:
    """재료명 → {id, matched_by} 또는 None (모듈 레벨 편의 API).

    extra_registry(로컬 델타 목록)를 주면 그것을 얹어 매칭. 없으면 캐시된 기본 레지스트리.
    """
    reg = MaterialRegistry(local_delta=extra_registry) if extra_registry else _default_registry()
    return reg.match_detail(name)


def find_known(text: str, extra_registry: list[dict] | None = None) -> list[dict]:
    """text에서 알려진 재료 표기 위치를 찾는다(grep 동의어 확장·섹션 태깅 재사용)."""
    reg = MaterialRegistry(local_delta=extra_registry) if extra_registry else _default_registry()
    return reg.find_known(text)


def match_materials(names: list[str], registry: MaterialRegistry
                    ) -> tuple[dict[str, str], list[str]]:
    """이름 목록 → (매칭맵 {원문:canonical_id}, 미매칭 원문 리스트)."""
    matched: dict[str, str] = {}
    unmatched: list[str] = []
    seen_unmatched: set[str] = set()
    for name in names:
        if not name or not name.strip():
            continue
        mid = registry.match_id(name)
        if mid:
            matched[name] = mid
        else:
            key = _normalize_name(name)
            if key not in seen_unmatched:
                seen_unmatched.add(key)
                unmatched.append(name)
    return matched, unmatched


def main() -> int:
    ap = argparse.ArgumentParser(description="재료명 → canonical ID 매칭")
    ap.add_argument("name")
    ap.add_argument("--find-known", action="store_true",
                    help="name을 텍스트로 보고 알려진 재료 표기 위치를 모두 출력")
    args = ap.parse_args()
    if args.find_known:
        print(json.dumps(find_known(args.name), ensure_ascii=False))
    else:
        print(json.dumps(match(args.name), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
