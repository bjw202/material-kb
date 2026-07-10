"""pdf_direct 어댑터 — doxa 없이 born-digital PDF를 doxa 출력 계약과 동일한 구조로 변환한다.

mock_doxa.py의 검증된 추출 코어(pymupdf 텍스트 정규화·표 복원·레이아웃 분류·이미지 클립)를
승격한 것이다. mock_doxa와 달리 doxa 버그를 재현하지 않는다 — 이 어댑터의 산출물은 처음부터
정제된 형태이고, 오염 주입(Corruptor)·셀 아이콘 합성(inject_cell_icons)·회전표 반전
(corrupt_rotated_table) 같은 "진짜 doxa 버그 재현" 로직은 애초에 포함하지 않는다.

실패 방침: 추출이 모호해도 값·내용을 지어내지 않는다. 페이지 렌더 실패, 표-캡션 매칭이
문서 전반에서 무너지는 경우, 텍스트 레이어가 없는 스캔본은 조용히 건너뛰지 않고 exit 1 +
사유를 출력한다.

CLI:
    uv run python adapters/pdf_direct.py <pdf> --out data/staging/<name>/
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import fitz  # PyMuPDF

# verify_contract를 라이브러리로 재사용(doxa_zip.py와 같은 방식) — 산출 직후 자가검증한다.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_contract  # noqa: E402

# ── 텍스트 정규화 상수 ────────────────────────────────────────────────
LIGATURES = {
    "ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl",
    "ﬃ": "ffi", "ﬄ": "ffl", "ﬅ": "st", "ﬆ": "st",
}
SOFT_HYPHEN = "­"

# 지수(위첨자) → 유니코드 위첨자로 복원.
SUPERSCRIPT = {
    "0": "⁰", "1": "¹", "2": "²", "3": "³", "4": "⁴",
    "5": "⁵", "6": "⁶", "7": "⁷", "8": "⁸", "9": "⁹",
    "+": "⁺", "-": "⁻", "−": "⁻", "(": "⁽", ")": "⁾",
    "n": "ⁿ",
}
SUP_CHARS = set(SUPERSCRIPT.values())
EXPONENT_INPUT = set(SUPERSCRIPT.keys())  # 위첨자로 취급 가능한 원본 문자

# 진짜 doxa는 미디어 타입의 level을 항상 null로 준다(27건 전수 확인).
MEDIA_LEVEL_NULL = {"PICTURE", "CHART", "TABLE", "HEADER_IMAGE", "FOOTER_IMAGE"}

CAPTION_RE = re.compile(r"^\s*(Table|Figure|Fig\.?|Scheme)\s*\d", re.IGNORECASE)
SECTION_RE = re.compile(r"^\s*(\d+(\.\d+)*\.?\s+[A-Z]|Abstract|Introduction|"
                        r"Conclusions?|References|Materials and Methods|"
                        r"Results and Discussion|Acknow[a-z]*|Author Contributions|"
                        r"Funding|Keywords)\b")
PAGENUMBER_RE = re.compile(r"^\s*\d{1,4}\s*(of\s*\d{1,4})?\s*$")

# 텍스트 레이어가 사실상 없으면 스캔본으로 간주해 구조적 실패 처리한다.
MIN_TEXT_CHARS = 200


# ── 데이터 구조 ──────────────────────────────────────────────────────
@dataclass
class Element:
    """layout[] 원소 하나. doxa 계약의 필드를 그대로 담는다."""
    id: int
    type: str
    bbox: dict
    content: str = ""
    level: int = 0
    children: list["Element"] = field(default_factory=list)
    _clip: fitz.Rect | None = None  # 이미지 클립 영역(PICTURE/CHART/TABLE). 직렬화 제외.

    def to_json(self) -> dict:
        # 미디어 타입의 level은 진짜 doxa에서 null이다(하류가 int를 가정하면 안 된다).
        level = None if self.type in MEDIA_LEVEL_NULL else self.level
        return {
            "id": self.id,
            "type": self.type,
            "bbox": self.bbox,
            "content": self.content,
            "level": level,
            "children": [c.to_json() for c in self.children],
        }


# ── 위첨자·리가처 인지 텍스트 복원 ─────────────────────────────────────
def _emit_span_text(span: dict, out: list[str]) -> None:
    """span 하나를 정규화해 out에 append. 지수 위첨자는 유니코드로 복원한다."""
    text = span["text"]
    for lig, rep in LIGATURES.items():
        text = text.replace(lig, rep)
    text = text.replace(SOFT_HYPHEN, "")
    is_sup = bool(span["flags"] & 1)  # pymupdf: bit0 = superscript

    if not is_sup:
        out.append(text)
        return

    # 위첨자 span: 도(°) 기호와 지수를 구분한다.
    stripped = text.strip()
    if stripped in ("◦", "°", "o", "O") and len(stripped) == 1:
        while out and out[-1].endswith(" "):
            out[-1] = out[-1][:-1]
        out.append("°")
        return

    prev = "".join(out)
    prev_char = prev.rstrip()[-1:] if prev.rstrip() else ""
    is_exponent_ctx = prev_char.isalnum() or prev_char in SUP_CHARS or prev_char == ")"
    if is_exponent_ctx and all((c in EXPONENT_INPUT) for c in stripped) and stripped:
        out.append("".join(SUPERSCRIPT[c] for c in stripped))
    else:
        # 상표(TM)·저자 소속 번호 등 비지수 위첨자는 베이스라인으로 인라인.
        out.append(text)


def line_text(line: dict) -> str:
    out: list[str] = []
    for span in line["spans"]:
        _emit_span_text(span, out)
    return "".join(out)


def block_paragraph(block: dict) -> str:
    """텍스트 블록 → 문단 문자열. 줄바꿈 하이픈 재결합."""
    raw_lines = [line_text(line) for line in block["lines"]]
    merged = ""
    for i, ln in enumerate(raw_lines):
        if i == 0:
            merged = ln
            continue
        if merged.endswith("-") and ln[:1].islower():
            merged = merged[:-1] + ln
        else:
            merged = merged.rstrip() + " " + ln.lstrip()
    return re.sub(r"[ \t]+", " ", merged).strip()


# ── 표 추출: 캡션 앵커 + 멀티컬럼 행 감지 ─────────────────────────────
COL_GAP = 34.0          # 컬럼 경계로 인정할 최소 간격(pt) — 본문/표 구분에도 사용


def _rows_from_words(words: list) -> list[list]:
    """단어들을 y로 묶어 행 리스트로. 각 행은 x정렬된 단어 리스트."""
    by_y: dict[int, list] = defaultdict(list)
    for w in words:
        by_y[round((w[1] + w[3]) / 2 / 3.0)].append(w)  # 3pt 버킷
    rows = []
    for key in sorted(by_y):
        rows.append(sorted(by_y[key], key=lambda w: w[0]))
    # 인접 버킷 병합(같은 시각적 행이 두 버킷에 걸친 경우)
    merged: list[list] = []
    for row in rows:
        ymid = sum((w[1] + w[3]) / 2 for w in row) / len(row)
        if merged:
            pmid = sum((w[1] + w[3]) / 2 for w in merged[-1]) / len(merged[-1])
            if abs(ymid - pmid) < 4.0:
                merged[-1] = sorted(merged[-1] + row, key=lambda w: w[0])
                continue
        merged.append(row)
    return merged


def _span_tokens(page: fitz.Page) -> list[tuple]:
    """페이지의 텍스트 span을 표 토큰으로. (x0, y0, x1, y1, text, span_dict).

    word가 아니라 span을 쓰는 이유: word 추출은 'cm'+위첨자 '3'을 'cm3'로 이미 뭉개
    위첨자 정보를 잃는다. span은 위첨자를 별도 span으로 유지하므로 복원 가능하다.
    """
    tokens = []
    for block in page.get_text("dict")["blocks"]:
        if block["type"] != 0:
            continue
        for line in block["lines"]:
            for s in line["spans"]:
                if not s["text"].strip():
                    continue
                bx = s["bbox"]
                tokens.append((bx[0], bx[1], bx[2], bx[3], s["text"].strip(), s))
    return tokens


def _emit_cell(spans: list[dict]) -> str:
    """셀에 배정된 span들을 위첨자 인지 복원으로 텍스트화(지수→유니코드 위첨자)."""
    out: list[str] = []
    for s in spans:
        _emit_span_text(s, out)
    return re.sub(r"\s+", " ", "".join(out)).strip()


def _row_is_tabular(row: list) -> bool:
    """행 안에 큰 x간격(멀티컬럼)이 있으면 표 행으로 본다. 본문 문장은 간격이 촘촘."""
    xs = sorted(row, key=lambda w: w[0])
    for a, b in zip(xs, xs[1:]):
        if b[0] - a[2] > COL_GAP:
            return True
    return False


def extract_table(page: fitz.Page, caption_bbox) -> tuple[list[list[str]], fitz.Rect] | None:
    """캡션 아래에서 표 격자를 복원한다. (grid, bbox) 반환, 실패 시 None.

    방식: 캡션 아래 표 행들을 모은 뒤, 행 투영 프로파일로 컬럼 경계를 세우고 각 토큰을
    해당 컬럼에 배정한다. 토큰은 pymupdf **span**(위첨자 플래그 보존)이라 셀 안에서도
    지수를 복원할 수 있다.
    """
    top = caption_bbox[3] + 1.0
    tokens = [t for t in _span_tokens(page)
              if t[1] >= top and t[3] < page.rect.height - 30 and t[4].strip()]
    if not tokens:
        return None
    rows = _rows_from_words(tokens)

    table_rows: list[list] = []
    pending: list[list] = []   # 아직 tabular 데이터 행을 못 만난 헤더 후보(비-표 행)
    started = False
    for row in rows:
        row_text = " ".join(w[4] for w in row).strip()
        tabular = _row_is_tabular(row)
        if not started:
            if tabular:
                started = True
                table_rows.extend(pending)
                pending = []
                table_rows.append(row)
            elif not row_text:
                continue
            elif len(row_text) < 70 and not SECTION_RE.match(row_text) and len(pending) < 2:
                pending.append(row)   # 컬럼 헤더/단위 줄일 수 있어 보류
            else:
                break   # 긴 본문/섹션 → 이 캡션엔 표 없음
        else:
            if _stop_row(row, row_text):
                break
            table_rows.append(row)
    if not started or len(table_rows) < 2:
        return None

    spans = _column_spans(table_rows)
    if len(spans) < 2:
        return None

    grid: list[list[str]] = []
    for row in table_rows:
        cell_spans: list[list] = [[] for _ in spans]
        for tok in sorted(row, key=lambda t: t[0]):
            center = (tok[0] + tok[2]) / 2
            ci = min(range(len(spans)),
                     key=lambda i: 0 if spans[i][0] <= center <= spans[i][1]
                     else min(abs(center - spans[i][0]), abs(center - spans[i][1])))
            cell_spans[ci].append(tok[5])
        grid.append([_emit_cell(sps) for sps in cell_spans])

    grid = [r for r in grid if any(c.strip() for c in r)]
    if len(grid) < 2:
        return None

    x0 = min(w[0] for r in table_rows for w in r)
    y0 = min(w[1] for r in table_rows for w in r)
    x1 = max(w[2] for r in table_rows for w in r)
    y1 = max(w[3] for r in table_rows for w in r)
    return grid, fitz.Rect(x0 - 2, y0 - 2, x1 + 2, y1 + 2)


def _stop_row(row: list, text: str) -> bool:
    """표가 끝나고 본문/섹션 헤더가 시작됐는지 판정(경계 끊기)."""
    if not text:
        return True
    if SECTION_RE.match(text):
        return True
    if _row_is_tabular(row):
        return False
    nums = len(re.findall(r"\d+(?:\.\d+)?", text))
    return not ("±" in text or nums >= 2) or len(text) > 70


MIN_COL_GAP = 8.0  # 컬럼 경계로 인정할 최소 세로 빈 띠 너비(pt)


def _column_spans(table_rows: list[list]) -> list[tuple[float, float]]:
    """행 투영 프로파일로 컬럼 x-구간을 찾는다.

    x축을 1pt로 훑어 각 지점을 덮는 단어가 있는 행 수(coverage)를 세고, coverage가
    낮은(대부분 행에서 빈) MIN_COL_GAP 이상 구간을 컬럼 경계로 삼는다.
    """
    nrows = len(table_rows)
    xs = [w[0] for r in table_rows for w in r]
    xe = [w[2] for r in table_rows for w in r]
    lo, hi = int(min(xs)) - 1, int(max(xe)) + 2
    thresh = max(1, round(0.15 * nrows))
    covered = []
    for x in range(lo, hi):
        c = sum(1 for r in table_rows for w in r if w[0] <= x <= w[2])
        covered.append(c > thresh)
    spans: list[list[float]] = []
    i = 0
    n = len(covered)
    while i < n:
        if covered[i]:
            j = i
            while j < n and covered[j]:
                j += 1
            spans.append([lo + i, lo + j - 1])
            i = j
        else:
            i += 1
    merged: list[list[float]] = []
    for s in spans:
        if merged and s[0] - merged[-1][1] < MIN_COL_GAP:
            merged[-1][1] = s[1]
        else:
            merged.append(s)
    return [(a, b) for a, b in merged]


def grid_to_html(grid: list[list[str]]) -> str:
    """grid → doxa식 raw HTML 표(thead 없음, tbody/tr/td, 셀 내 개행은 <br/>).

    진짜 doxa는 닫는 </table> 뒤에 공백을 붙여 온다 — 이 어댑터도 같은 형태로 맞춘다.
    """
    parts = ["<table><tbody>"]
    for row in grid:
        parts.append("<tr>")
        for cell in row:
            cell_html = cell.replace("\n", "<br/>")
            parts.append(f"<td>{cell_html}</td>")
        parts.append("</tr>")
    parts.append("</tbody></table>  ")
    return "".join(parts)


# ── 그림(이미지) 영역 병합 ────────────────────────────────────────────
def _norm_rect(bbox) -> fitz.Rect:
    r = fitz.Rect(bbox)
    r.normalize()
    return r


def merge_image_regions(page: fitz.Page) -> list[fitz.Rect]:
    """겹치거나 인접한 이미지 블록을 하나의 그림 영역으로 병합."""
    rects = [_norm_rect(b["bbox"]) for b in page.get_text("dict")["blocks"]
             if b["type"] == 1]
    rects = [r for r in rects if r.width > 8 and r.height > 8]
    merged: list[fitz.Rect] = []
    for r in sorted(rects, key=lambda r: (round(r.y0), round(r.x0))):
        placed = False
        for i, m in enumerate(merged):
            gap = fitz.Rect(m)
            gap += (-12, -12, 12, 12)
            if gap.intersects(r):
                merged[i] = m | r
                placed = True
                break
        if not placed:
            merged.append(fitz.Rect(r))
    return merged


# ── 블록 분류 ────────────────────────────────────────────────────────
def classify(block: dict, page: fitz.Page, page_no: int) -> str:
    text = " ".join(s["text"] for line in block["lines"] for s in line["spans"]).strip()
    top, bot = block["bbox"][1], block["bbox"][3]
    ph = page.rect.height
    max_size = max((s["size"] for line in block["lines"] for s in line["spans"]), default=10)

    if PAGENUMBER_RE.match(text) and (top < 55 or bot > ph - 45):
        return "PAGENUMBER"
    if CAPTION_RE.match(text):
        return "CAPTION"
    if bot < 55 and len(text) < 120:
        return "PAGE_HEADER"
    if top > ph - 55 and len(text) < 160:
        return "PAGE_FOOTER"
    if page_no == 1 and max_size >= 15 and len(text) > 20:
        return "TITLE"
    if SECTION_RE.match(text) and len(text) < 90 and max_size >= 9.5:
        return "SECTION_HEADER"
    return "TEXT"


CHART_HINT = re.compile(r"\b(curve|vs\.?|versus|distribution|spectra|spectrum|plot|"
                        r"graph|data|conductivity|strength|modulus|content|diagram|"
                        r"relationship)\b", re.IGNORECASE)


def figure_type(caption: str) -> str:
    """CHART(플롯/그래프) vs PICTURE(사진/SEM) 근사 분류."""
    if re.search(r"\b(SEM|TEM|image|images|micro-?CT|photograph|POM|fracture)\b",
                 caption, re.IGNORECASE):
        return "PICTURE"
    if CHART_HINT.search(caption):
        return "CHART"
    return "PICTURE"


# ── 페이지 처리 ──────────────────────────────────────────────────────
def process_page(page: fitz.Page, page_no: int, next_id, table_stat: dict) -> list[Element]:
    """한 페이지 → 레이아웃 원소 리스트.

    table_stat: {"attempts": int, "hits": int} — "Table N" 캡션 중 실제 격자 추출에
    성공한 비율을 문서 전체에서 집계해, 표-캡션 매칭이 구조적으로 무너졌는지 판정하는 데 쓴다.
    """
    data = page.get_text("dict")
    text_blocks = [b for b in data["blocks"] if b["type"] == 0
                   and any(s["text"].strip() for line in b["lines"] for s in line["spans"])]
    text_blocks.sort(key=lambda b: (round(b["bbox"][1] / 6), round(b["bbox"][0])))

    image_regions = merge_image_regions(page)
    used_images: set[int] = set()

    elements: list[Element] = []
    for block in text_blocks:
        etype = classify(block, page, page_no)
        para = block_paragraph(block)
        if not para:
            continue
        bbox = _bbox_dict(block["bbox"])

        if etype == "CAPTION" and re.match(r"^\s*Table", para, re.IGNORECASE):
            table_stat["attempts"] += 1
            table = extract_table(page, block["bbox"])
            cap_el = Element(next_id(), "CAPTION", bbox, para)
            if table is not None:
                table_stat["hits"] += 1
                grid, trect = table
                tbl_el = Element(next_id(), "TABLE", _bbox_dict(trect),
                                 grid_to_html(grid), _clip=trect)
                elements.append(cap_el)
                elements.append(tbl_el)
            else:
                elements.append(cap_el)
            continue

        if etype == "CAPTION" and re.match(r"^\s*(Figure|Fig|Scheme)", para, re.IGNORECASE):
            region_idx = _nearest_region(image_regions, used_images, block["bbox"])
            cap_el = Element(next_id(), "CAPTION", bbox, para)
            if region_idx is not None:
                used_images.add(region_idx)
                r = image_regions[region_idx]
                ftype = figure_type(para)
                fig_el = Element(next_id(), ftype, _bbox_dict(r), "", _clip=r)
                elements.append(fig_el)
                elements.append(cap_el)
            else:
                elements.append(cap_el)
            continue

        elements.append(Element(next_id(), etype, bbox, para))

    # 캡션과 무관한(본문 위에 있는) 남은 이미지 영역 → PICTURE
    for i, r in enumerate(image_regions):
        if i in used_images:
            continue
        if r.width < 40 or r.height < 40:
            continue
        elements.append(Element(next_id(), "PICTURE", _bbox_dict(r), "", _clip=r))

    return elements


def _nearest_region(regions, used, cap_bbox):
    cx = (cap_bbox[0] + cap_bbox[2]) / 2
    cy = (cap_bbox[1] + cap_bbox[3]) / 2
    best, best_d = None, 1e9
    for i, r in enumerate(regions):
        if i in used:
            continue
        d = abs((r.y0 + r.y1) / 2 - cy) + 0.3 * abs((r.x0 + r.x1) / 2 - cx)
        if d < best_d:
            best, best_d = i, d
    if best is not None and best_d < 400:
        return best
    return None


def _bbox_dict(bbox) -> dict:
    r = _norm_rect(bbox)
    return {"l": round(r.x0, 2), "t": round(r.y0, 2),
            "r": round(r.x1, 2), "b": round(r.y1, 2)}


def iter_tree(elements: list[Element]):
    """레이아웃 트리를 문서 순서(부모→자식) 깊이우선 순회."""
    for el in elements:
        yield el
        yield from iter_tree(el.children)


def nest_children(page_elements: dict[int, list[Element]]) -> None:
    """관련 원소를 children으로 중첩한다(실제 문서 구조 반영, 전 페이지 적용):

    - CAPTION(Table) 바로 뒤 TABLE → TABLE을 CAPTION의 child로.
    - TEXT 바로 뒤 CAPTION(Figure, 매칭된 이미지 없이 고아로 남은 경우) → CAPTION을
      TEXT의 child로.
    """
    for els in page_elements.values():
        new: list[Element] = []
        i = 0
        while i < len(els):
            cur = els[i]
            nxt = els[i + 1] if i + 1 < len(els) else None
            if cur.type == "CAPTION" and nxt is not None and nxt.type == "TABLE":
                cur.children.append(nxt)
                new.append(cur)
                i += 2
                continue
            if (cur.type == "TEXT" and nxt is not None and nxt.type == "CAPTION"
                    and re.match(r"^\s*(Figure|Fig|Scheme)", nxt.content, re.IGNORECASE)):
                cur.children.append(nxt)
                new.append(cur)
                i += 2
                continue
            new.append(cur)
            i += 1
        els[:] = new


def render_clip(page: fitz.Page, rect: fitz.Rect, path: Path, dpi: int = 120) -> None:
    """페이지 영역을 jpeg로 렌더.

    퇴화한(거의 0크기) rect는 페이지 전체로 클램프하지만, 렌더 자체의 실패는 삼키지
    않는다 — 값·내용을 지어내지 않는다는 불변식을 이미지에도 적용해, 실패는 예외로
    전파되어 상위에서 exit 1 + 사유로 이어진다.
    """
    clip = fitz.Rect(rect) & page.rect
    if clip.is_empty or clip.width < 2 or clip.height < 2:
        clip = page.rect
    pix = page.get_pixmap(clip=clip, dpi=dpi)
    pix.save(path)


def build_markdown(all_pages: list[list[Element]]) -> str:
    """레이아웃 트리 → output.md (page-break 주석, 그림 ![], 표 raw html)."""
    lines: list[str] = []
    for idx, page_els in enumerate(all_pages, start=1):
        lines.append(f"<!-- page-break:page-{idx} -->")
        for el in iter_tree(page_els):
            _md_element(el, idx, lines)
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _md_element(el: Element, page_no: int, lines: list[str]) -> None:
    if el.type in ("PICTURE", "CHART"):
        fname = f"{page_no}p_{el.id}.jpeg"
        lines.append(f"![{fname}](images/{fname})")
        lines.append("")
        return
    if el.type in ("TABLE", "CAPTION"):
        lines.append(el.content)
        lines.append("")
        return
    prefix = {"TITLE": "# ", "SECTION_HEADER": "## "}.get(el.type, "")
    lines.append(prefix + el.content)
    lines.append("")


def build_json(name: str, all_pages: list[list[Element]], page_sizes: list[tuple]) -> dict:
    pages = []
    for idx, (page_els, size) in enumerate(zip(all_pages, page_sizes), start=1):
        pages.append({
            "page_no": idx,
            "page_size": {"width": round(size[0], 2), "height": round(size[1], 2)},
            "layout": [el.to_json() for el in page_els],
        })
    return {"name": name, "pages": pages, "errors": [],
            "groups": [], "texts": [], "pictures": [], "tables": []}


# ── 메인 ─────────────────────────────────────────────────────────────
def run(pdf_path: Path, out_dir: Path) -> dict:
    doc = fitz.open(pdf_path)
    try:
        if doc.page_count == 0:
            raise ValueError(f"페이지 없음: {pdf_path}")

        total_chars = sum(len(page.get_text("text").strip()) for page in doc)
        if total_chars < MIN_TEXT_CHARS:
            raise ValueError(
                f"텍스트 레이어 거의 없음(총 {total_chars}자 < {MIN_TEXT_CHARS}) — "
                f"스캔본 의심, pdf_direct 범위 밖: {pdf_path}")

        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "markdown" / "images").mkdir(parents=True, exist_ok=True)
        (out_dir / "page_image").mkdir(parents=True, exist_ok=True)

        counter = {"n": 0}
        def next_id():
            counter["n"] += 1
            return counter["n"]

        table_stat = {"attempts": 0, "hits": 0}
        all_pages: list[list[Element]] = []
        page_sizes: list[tuple] = []
        page_element_map: dict[int, list[Element]] = {}

        for i, page in enumerate(doc):
            page_no = i + 1
            counter["n"] = 0  # id는 페이지별로 리셋(파일명 {page}p_{id} 로 전역 유일)
            els = process_page(page, page_no, next_id, table_stat)
            page_element_map[page_no] = els
            all_pages.append(els)
            page_sizes.append((page.rect.width, page.rect.height))

        # 표-캡션 매칭 붕괴 감지: "Table N" 캡션이 여러 번 나왔는데 단 한 번도 격자를
        # 못 세웠다면 이 문서의 표 레이아웃이 추출기 가정과 구조적으로 안 맞는다는 뜻이다.
        # 값을 지어내지 않고 멈춘다(고아 CAPTION 하나 정도는 정상 — 이미지로 박힌 표일 수 있음).
        if table_stat["attempts"] >= 2 and table_stat["hits"] == 0:
            raise ValueError(
                f"표-캡션 매칭 붕괴: 'Table' 캡션 {table_stat['attempts']}건 중 "
                f"격자 추출 성공 0건 — 표 레이아웃 가정이 이 문서와 맞지 않음: {pdf_path}")

        nest_children(page_element_map)
        # nest_children은 같은 리스트 객체를 in-place로 갱신하므로 all_pages에 자동 반영됨.

        for i, page in enumerate(doc):
            page_no = i + 1
            render_clip(page, page.rect, out_dir / "page_image" / f"page_{page_no}.jpeg")
            for el in iter_tree(all_pages[i]):
                if el._clip is not None:
                    fname = f"{page_no}p_{el.id}.jpeg"
                    render_clip(page, el._clip, out_dir / "markdown" / "images" / fname)

        md = build_markdown(all_pages)
        (out_dir / "markdown" / "output.md").write_text(md, encoding="utf-8")

        js = build_json(pdf_path.stem, all_pages, page_sizes)
        (out_dir / "output.json").write_text(
            json.dumps(js, ensure_ascii=False, indent=2), encoding="utf-8")

        n_tables = sum(1 for p in all_pages for el in iter_tree(p) if el.type == "TABLE")
        n_pics = sum(1 for p in all_pages for el in iter_tree(p) if el.type in ("PICTURE", "CHART"))
        return {"pages": len(all_pages), "tables": n_tables, "pictures": n_pics}
    finally:
        doc.close()


def main():
    ap = argparse.ArgumentParser(description="pdf_direct: PDF → doxa 출력 구조 (doxa 미사용)")
    ap.add_argument("pdf", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    try:
        stats = run(args.pdf, args.out)
    except Exception as e:
        print(f"[pdf_direct] 구조적 실패: {e}", file=sys.stderr)
        sys.exit(1)

    print(f"[pdf_direct] {args.pdf.name} → {args.out}")
    print(f"  pages={stats['pages']} tables={stats['tables']} pictures={stats['pictures']}")

    rep = verify_contract.verify(args.out)
    print(f"[verify_contract] {args.out}  검사 {rep.checks}건")
    if not rep.ok():
        print(f"  ✗ 실패 {len(rep.failures)}건:")
        for f in rep.failures:
            print("   -", f)
        sys.exit(1)
    print("  ✓ 전건 통과")


if __name__ == "__main__":
    main()
