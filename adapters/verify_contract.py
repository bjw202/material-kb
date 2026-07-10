"""corpus 계약(v1) 자가검증 — 산출 디렉토리가 계약을 지키는지 결정적으로 확인한다.

계약 스키마는 doxa에서 유래했다(현재 유일 어댑터인 adapters/pdf_direct.py의 산출물을 검사한다).
엔진은 corpus/{doc_id}/ 구조만 보므로, 이 검사가 통과하면 하류가 가정하는 불변식이 선다.

전건 통과 시 exit 0, 하나라도 실패 시 exit 1(실패 목록 출력).

CLI:
    uv run python adapters/verify_contract.py data/staging/<name>/
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

# handoff.md §doxa 파싱구조(doxa 시절 27건 전수 스캔에서 관측된 layout type 14종, 권위 목록)에서
# 유래한 허용 집합. pdf_direct는 이 중 일부만 생성하지만, 계약은 14종 전부를 담을 수 있다고
# 정의하므로 허용 집합은 14종 전부를 유지한다.
ALLOWED_TYPES = {
    "TITLE", "SECTION_HEADER", "TEXT", "PICTURE", "CAPTION", "TABLE", "CHART",
    "HEADER_IMAGE", "PAGE_HEADER", "PAGE_FOOTER", "FOOTNOTE", "PAGENUMBER",
    "FORMULA_NUMBER", "FOOTER_IMAGE",
}
# 이미지 파일이 보장되는 타입 = PICTURE·CHART (계약 정의 유래: doxa_retrieval_guide §2 "images/는 이 둘").
# pdf_direct는 TABLE 클립도 만들지만 계약상 TABLE 이미지 존재는 강제하지 않는다.
IMAGE_TYPES = {"PICTURE", "CHART"}          # md에서 ![]로 참조되는 그림
# 계약상 미디어 타입의 level은 항상 null이다(doxa 시절 27건 전수 확인에서 유래). 나머지 타입만 int.
LEVEL_NULLABLE_TYPES = {"PICTURE", "CHART", "TABLE", "HEADER_IMAGE", "FOOTER_IMAGE"}
SUP_CHARS = set("⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁽⁾ⁿ")
REVERSED_BRACKET_RE = re.compile(r"\]\s*\d+\s*\[")   # 회전 표 셀 반전 흔적
PAGEBREAK_RE = re.compile(r"<!--\s*page-break:page-(\d+)\s*-->")
SPACED_CAPTION_RE = re.compile(r"\b([A-Z](?: [A-Z]){2,})\b")
BR_TOKEN = "<br />"


class Report:
    def __init__(self):
        self.failures: list[str] = []
        self.checks = 0

    def check(self, cond: bool, msg: str):
        self.checks += 1
        if not cond:
            self.failures.append(msg)

    def ok(self) -> bool:
        return not self.failures


def iter_layout(layout):
    """layout[]을 children 재귀 포함 깊이우선 순회."""
    for el in layout:
        yield el
        yield from iter_layout(el.get("children", []))


def nested_ids(pages) -> set[tuple[int, int]]:
    """children으로 중첩된(=top-level이 아닌) 원소의 (page_no, id) 집합.

    TABLE 안의 셀 아이콘 PICTURE가 대표 사례다. 이 중첩 미디어는 top-level과 파일명
    규칙이 다르고({page}p__{n}.jpeg, 언더스코어2 전역카운터) md 그림참조에도 잡히지
    않으므로, 이미지 클립·그림참조 검사에서 제외해야 한다.
    """
    nested: set[tuple[int, int]] = set()

    def walk(elems, page_no, top):
        for el in elems:
            if not top:
                nested.add((page_no, el.get("id")))
            walk(el.get("children", []), page_no, top=False)

    for pg in pages:
        walk(pg.get("layout", []), pg.get("page_no"), top=True)
    return nested


def verify(out_dir: Path) -> Report:
    r = Report()

    # ── 1. 필수 파일/디렉토리 ──────────────────────────────────────
    oj = out_dir / "output.json"
    md = out_dir / "markdown" / "output.md"
    img_dir = out_dir / "markdown" / "images"
    page_dir = out_dir / "page_image"
    for p in (oj, md, page_dir):
        r.check(p.exists(), f"필수 경로 없음: {p}")
    if not oj.exists() or not md.exists():
        return r  # 더 볼 수 없음

    doc = json.loads(oj.read_text(encoding="utf-8"))
    md_text = md.read_text(encoding="utf-8")

    # ── 2. output.json 최상위 스키마 ──────────────────────────────
    r.check(isinstance(doc.get("name"), str), "output.json: name이 문자열이 아님")
    r.check(isinstance(doc.get("pages"), list) and doc["pages"], "output.json: pages 비었거나 리스트 아님")
    for key in ("errors", "groups", "texts", "pictures", "tables"):
        r.check(doc.get(key) == [], f"output.json: {key}는 빈 배열이어야 함(계약상 항상 비어 있음)")

    pages = doc["pages"]
    n_pages = len(pages)

    # ── 3. 페이지 스키마 + layout 원소 스키마 ─────────────────────
    all_elements = []
    for i, pg in enumerate(pages, start=1):
        r.check(pg.get("page_no") == i, f"page_no 불일치: {pg.get('page_no')} != {i} (1부터 연속)")
        ps = pg.get("page_size", {})
        r.check(isinstance(ps.get("width"), (int, float)) and isinstance(ps.get("height"), (int, float)),
                f"p{i}: page_size width/height 숫자 아님")
        r.check(isinstance(pg.get("layout"), list), f"p{i}: layout 리스트 아님")
        for el in iter_layout(pg.get("layout", [])):
            all_elements.append((i, el))
            r.check(isinstance(el.get("id"), int), f"p{i}: 원소 id 정수 아님: {el.get('id')!r}")
            r.check(el.get("type") in ALLOWED_TYPES, f"p{i} id={el.get('id')}: 알 수 없는 type {el.get('type')!r}")
            bb = el.get("bbox", {})
            r.check(all(k in bb and isinstance(bb[k], (int, float)) for k in ("l", "t", "r", "b")),
                    f"p{i} id={el.get('id')}: bbox l/t/r/b 불완전")
            r.check(isinstance(el.get("content"), str), f"p{i} id={el.get('id')}: content 문자열 아님")
            lvl = el.get("level")
            r.check(isinstance(lvl, int) or (lvl is None and el.get("type") in LEVEL_NULLABLE_TYPES),
                    f"p{i} id={el.get('id')}: level이 정수도 아니고 미디어 null도 아님")
            r.check(isinstance(el.get("children"), list), f"p{i} id={el.get('id')}: children 리스트 아님")

    # ── 4. 페이지 수 3중 일치: page-break 주석 = pages = page_image ─
    breaks = [int(m) for m in PAGEBREAK_RE.findall(md_text)]
    r.check(len(breaks) == n_pages,
            f"page-break 주석 수({len(breaks)}) != pages 수({n_pages})")
    r.check(breaks == list(range(1, n_pages + 1)),
            f"page-break 번호가 1..{n_pages} 연속이 아님: {breaks}")
    page_files = sorted(page_dir.glob("page_*.jpeg")) if page_dir.exists() else []
    r.check(len(page_files) == n_pages,
            f"page_image 파일 수({len(page_files)}) != pages 수({n_pages})")
    for i in range(1, n_pages + 1):
        r.check((page_dir / f"page_{i}.jpeg").exists(), f"page_image/page_{i}.jpeg 없음")

    # ── 5. 표 수 일치: md <table> = json TABLE 원소(재귀 포함) ─────
    json_tables = [(i, el) for i, el in all_elements if el["type"] == "TABLE"]
    md_table_count = md_text.count("<table>")
    r.check(md_table_count == len(json_tables),
            f"md <table> 수({md_table_count}) != json TABLE 원소 수({len(json_tables)})")
    # 각 json TABLE content는 raw html이어야 한다. 산출물에 따라 </table> 뒤에 공백이
    # 붙거나, 표가 중첩 PICTURE(셀 아이콘)를 품으면 md가 셀 안에 ![]()를 끼워 넣어
    # json content와 달라질 수 있다 — 그 경우 "md에 그대로 인라인" 검사만 면제한다.
    for i, el in json_tables:
        if not el.get("children"):
            r.check(el["content"] in md_text,
                    f"p{i} id={el['id']}: TABLE content가 md에 인라인돼 있지 않음")
        stripped = el["content"].strip()
        r.check(stripped.startswith("<table><tbody>") and stripped.endswith("</table>"),
                f"p{i} id={el['id']}: TABLE content가 raw html 형식이 아님")

    # ── 6·7. 이미지 클립·그림참조는 top-level PICTURE/CHART만 대상 ──
    # 중첩 미디어는 파일명 규칙({page}p__{n}.jpeg)도 참조 방식도 달라 여기서 제외한다.
    nested = nested_ids(pages)
    top_figs = [(i, el) for i, el in all_elements
                if el["type"] in IMAGE_TYPES and (i, el["id"]) not in nested]

    for i, el in top_figs:
        fname = f"{i}p_{el['id']}.jpeg"
        r.check((img_dir / fname).exists(),
                f"p{i} id={el['id']} {el['type']}: 이미지 클립 없음 {fname}")

    md_img_refs = re.findall(r"!\[[^\]]*\]\(images/(\d+)p_(\d+)\.jpeg\)", md_text)
    ref_set = {(int(a), int(b)) for a, b in md_img_refs}
    fig_set = {(i, el["id"]) for i, el in top_figs}
    r.check(ref_set == fig_set,
            f"md 그림참조 != top-level PICTURE/CHART 원소: "
            f"md에만={ref_set - fig_set} json에만={fig_set - ref_set}")
    for a, b in ref_set:
        r.check((img_dir / f"{a}p_{b}.jpeg").exists(),
                f"md가 참조한 images/{a}p_{b}.jpeg 파일 없음")

    # ── 8. 오염 로그 대조(있으면) ─────────────────────────────────
    log_path = out_dir / "_mock_corruption_log.json"
    if log_path.exists():
        _verify_corruption(out_dir, doc, md_text, all_elements, json.loads(log_path.read_text("utf-8")), r)

    return r


def _verify_corruption(out_dir, doc, md_text, all_elements, log, r: Report):
    """corruption_log을 산출물에서 독립 재계산해 대조. (mock 전용 파일)"""
    enabled = log.get("enabled")
    # 산출물에서 독립적으로 재계산
    def json_content():
        for _, el in all_elements:
            yield el["type"], el["content"]

    sup_json = sum(1 for _, c in json_content() for ch in c if ch in SUP_CHARS)
    sup_md = sum(1 for ch in md_text if ch in SUP_CHARS)
    spaced_json = sum(len(SPACED_CAPTION_RE.findall(c)) for t, c in json_content() if t == "CAPTION")
    hyphen_md = md_text.count("\\-")
    br_md = md_text.count(BR_TOKEN)

    r.check(sup_json == log.get("unicode_superscripts_remaining_json"),
            f"오염로그 위첨자(json) 불일치: 재계산 {sup_json} != 로그 {log.get('unicode_superscripts_remaining_json')}")
    r.check(sup_md == log.get("unicode_superscripts_remaining_md"),
            f"오염로그 위첨자(md) 불일치: 재계산 {sup_md} != 로그 {log.get('unicode_superscripts_remaining_md')}")
    r.check(spaced_json == log.get("spaced_captions_json"),
            f"오염로그 자간캡션 불일치: 재계산 {spaced_json} != 로그 {log.get('spaced_captions_json')}")
    r.check(hyphen_md == log.get("hyphen_escaped_md"),
            f"오염로그 하이픈 불일치: 재계산 {hyphen_md} != 로그 {log.get('hyphen_escaped_md')}")
    r.check(br_md == log.get("br_inserted_md"),
            f"오염로그 br 불일치: 재계산 {br_md} != 로그 {log.get('br_inserted_md')}")

    if "reversed_cells_json" in log:
        rev_json = sum(len(REVERSED_BRACKET_RE.findall(c)) for _, c in json_content())
        r.check(rev_json == log["reversed_cells_json"],
                f"오염로그 반전셀 불일치: 재계산 {rev_json} != 로그 {log['reversed_cells_json']}")

    if enabled:
        # 오염 모드: 위첨자 유니코드가 완전히 소실됐어야 함(하류가 진짜 숫자와 구분 못하는 케이스)
        r.check(sup_json == 0, f"오염 모드인데 json에 유니코드 위첨자 {sup_json}개 잔존")
        r.check(sup_md == 0, f"오염 모드인데 md에 유니코드 위첨자 {sup_md}개 잔존")
        r.check(spaced_json > 0, "오염 모드인데 자간 벌린 캡션이 하나도 없음")
        # 위첨자 소실 주입 건수: 지수를 소실시켰다면 잔존은 반드시 0(무결성).
        flattened = log.get("superscripts_flattened", 0)
        r.check(isinstance(flattened, int) and flattened >= 0,
                f"superscripts_flattened 값 이상: {flattened!r}")
        r.check(not (flattened > 0 and sup_json > 0),
                "위첨자를 소실시켰다는데 유니코드 위첨자가 남아있음(모순)")
    else:
        # 클린 모드: 오염 흔적이 없어야 함
        r.check(hyphen_md == 0, "클린 모드인데 md에 \\- 하이픈 이스케이프 존재")
        r.check(br_md == 0, "클린 모드인데 md에 <br /> 존재")
        r.check(spaced_json == 0, "클린 모드인데 자간 벌린 캡션 존재")


def main():
    ap = argparse.ArgumentParser(description="corpus 계약(v1) 자가검증")
    ap.add_argument("out_dir", type=Path)
    args = ap.parse_args()

    rep = verify(args.out_dir)
    print(f"[verify_contract] {args.out_dir}  검사 {rep.checks}건")
    if rep.ok():
        print("  ✓ 전건 통과")
        sys.exit(0)
    print(f"  ✗ 실패 {len(rep.failures)}건:")
    for f in rep.failures:
        print("   -", f)
    sys.exit(1)


if __name__ == "__main__":
    main()
