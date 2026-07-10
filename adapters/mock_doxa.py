"""mock-doxa 어댑터 — born-digital PDF를 doxa 출력 계약과 동일한 구조로 변환한다.

집(macOS) 개발용 대역품. 산출 디렉토리(output.json / markdown/ / page_image/)는
회사의 진짜 doxa zip을 해제한 것과 구조·의미가 같아야 하며, 엔진은 이 구조만 본다.

기본은 오염 주입 모드(진짜 doxa의 알려진 버그를 재현) — 하류의 정제·검수 경로가
집에서 실제로 테스트되게 한다. --clean으로 오염 없이 정제본만 산출한다.

CLI:
    uv run python adapters/mock_doxa.py <pdf> --out data/doxa_out/<name>/ [--clean]
"""

from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import fitz  # PyMuPDF

# ── 텍스트 정규화 상수 ────────────────────────────────────────────────
LIGATURES = {
    "ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl",
    "ﬃ": "ffi", "ﬄ": "ffl", "ﬅ": "st", "ﬆ": "st",
}
SOFT_HYPHEN = "­"

# 지수(위첨자) → 유니코드 위첨자. 오염 모드는 이 문자들을 평문자로 되돌려(=위첨자 소실)
# `10⁴`→`104` 처럼 진짜 doxa 버그를 재현한다. 그래서 복원과 오염이 한 쌍으로 맞물린다.
SUPERSCRIPT = {
    "0": "⁰", "1": "¹", "2": "²", "3": "³", "4": "⁴",
    "5": "⁵", "6": "⁶", "7": "⁷", "8": "⁸", "9": "⁹",
    "+": "⁺", "-": "⁻", "−": "⁻", "(": "⁽", ")": "⁾",
    "n": "ⁿ",
}
SUP_TO_ASCII = {v: (k if k != "−" else "-") for k, v in SUPERSCRIPT.items()}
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
    # 어댑터 내부 전용(직렬화에서 제외되는 보조 필드)
    _clip: fitz.Rect | None = None          # 이미지 클립 영역 (PICTURE/CHART/TABLE)
    _md_lines: list[str] | None = None       # 이 원소의 원본 PDF 줄(br 주입 위치용)
    _img_name: str | None = None             # 이미지 파일명 override(중첩 미디어)
    _grid: list[list[str]] | None = None      # TABLE 전용: html 재생성용 격자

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


# ── 위첨자·리가처 인지 라인 텍스트 복원 ───────────────────────────────
def _emit_span_text(span: dict, out: list[str], sup_runs: list) -> None:
    """span 하나를 정규화해 out에 append. 지수 위첨자는 유니코드로 복원.

    복원한 위첨자 run의 (시작index, 길이)를 sup_runs에 기록해 오염 통계에 쓴다.
    """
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
        # 위첨자 원 = 섭씨 도 기호. 앞의 공백을 정리하고 °로.
        while out and out[-1].endswith(" "):
            out[-1] = out[-1][:-1]
        out.append("°")
        return

    prev = "".join(out)
    prev_char = prev.rstrip()[-1:] if prev.rstrip() else ""
    is_exponent_ctx = prev_char.isalnum() or prev_char in SUP_CHARS or prev_char == ")"
    if is_exponent_ctx and all((c in EXPONENT_INPUT) for c in stripped) and stripped:
        start = len("".join(out))
        mapped = "".join(SUPERSCRIPT[c] for c in stripped)
        out.append(mapped)
        sup_runs.append((start, len(mapped)))
    else:
        # 상표(TM)·저자 소속 번호 등 비지수 위첨자는 베이스라인으로 인라인.
        out.append(text)


def line_text(line: dict, sup_runs: list) -> str:
    out: list[str] = []
    for span in line["spans"]:
        _emit_span_text(span, out, sup_runs)
    return "".join(out)


def block_paragraph(block: dict) -> tuple[str, list[str], list]:
    """텍스트 블록 → (문단 문자열, 원본 줄 리스트, 위첨자run). 줄바꿈 하이픈 재결합."""
    raw_lines: list[str] = []
    sup_runs: list = []
    for line in block["lines"]:
        raw_lines.append(line_text(line, sup_runs))
    # 줄 재결합: 줄끝 하이픈 + 다음 줄 소문자 시작이면 이어붙임, 아니면 공백.
    merged = ""
    for i, ln in enumerate(raw_lines):
        if i == 0:
            merged = ln
            continue
        if merged.endswith("-") and ln[:1].islower():
            merged = merged[:-1] + ln
        else:
            merged = merged.rstrip() + " " + ln.lstrip()
    merged = re.sub(r"[ \t]+", " ", merged).strip()
    return merged, raw_lines, sup_runs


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
    sup_runs: list = []
    for s in spans:
        _emit_span_text(s, out, sup_runs)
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
    해당 컬럼에 배정한다. 값±sd 처럼 촘촘히 붙은 토막이 한 셀로 모이고 컬럼 간 큰 간격은
    유지된다. 토큰은 pymupdf **span**(위첨자 플래그 보존)이라 셀 안에서도 지수를 복원할 수
    있다 — word 추출은 'cm³'를 'cm3'로 이미 뭉개므로 쓰지 않는다.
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

    # 컬럼 경계: 행 투영 프로파일. 여러 행에서 공통으로 빈 세로 띠를 컬럼 경계로.
    # 값±sd 처럼 촘촘한 토막은 한 컬럼에 남고, 헤더가 걸치는 열도 데이터 행의 빈칸으로 분리.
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
    # 비-표 행: 값 행 이어짐(± 또는 숫자 2개+)이면 유지, 아니면 본문 → 중단.
    nums = len(re.findall(r"\d+(?:\.\d+)?", text))
    return not ("±" in text or nums >= 2) or len(text) > 70


MIN_COL_GAP = 8.0  # 컬럼 경계로 인정할 최소 세로 빈 띠 너비(pt)


def _column_spans(table_rows: list[list]) -> list[tuple[float, float]]:
    """행 투영 프로파일로 컬럼 x-구간을 찾는다.

    x축을 1pt로 훑어 각 지점을 덮는 단어가 있는 행 수(coverage)를 세고, coverage가
    낮은(대부분 행에서 빈) MIN_COL_GAP 이상 구간을 컬럼 경계로 삼는다. 헤더가 걸쳐도
    데이터 행들이 그 자리를 비우면 경계가 살아난다(single-linkage 체이닝 회피).
    """
    nrows = len(table_rows)
    xs = [w[0] for r in table_rows for w in r]
    xe = [w[2] for r in table_rows for w in r]
    lo, hi = int(min(xs)) - 1, int(max(xe)) + 2
    thresh = max(1, round(0.15 * nrows))
    covered = []  # 각 1pt 지점이 '컬럼 내부'인지(coverage>thresh)
    for x in range(lo, hi):
        c = sum(1 for r in table_rows for w in r if w[0] <= x <= w[2])
        covered.append(c > thresh)
    # covered True 구간 = 컬럼. 사이의 False 런이 MIN_COL_GAP 이상이어야 컬럼 분리.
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
    # 인접 컬럼 사이 빈 띠가 MIN_COL_GAP 미만이면 병합
    merged: list[list[float]] = []
    for s in spans:
        if merged and s[0] - merged[-1][1] < MIN_COL_GAP:
            merged[-1][1] = s[1]
        else:
            merged.append(s)
    return [(a, b) for a, b in merged]


def grid_to_html(grid: list[list[str]]) -> str:
    """grid → doxa식 raw HTML 표(thead 없음, tbody/tr/td, 셀 내 개행은 <br/>).

    진짜 doxa는 닫는 </table> 뒤에 공백을 붙여 온다 — md와 "정확 일치" 비교하는
    하류가 strip()을 빠뜨리면 여기서 걸린다.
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


def table_html_for_md(html_raw: str, icon_name: str | None) -> str:
    """md에 인라인되는 표 html. 셀 아이콘이 있으면 첫 데이터 셀 안에 그림참조를 끼워 넣는다.

    진짜 doxa의 md는 이렇게 raw json content와 달라진다(정확 일치 검사가 깨지는 이유).
    아이콘이 없는 표는 json content가 md에 바이트 그대로(뒤 공백까지) 인라인된다.
    """
    if not icon_name:
        return html_raw
    # 두 번째 <tr>(첫 데이터 행)의 첫 셀 끝에 그림참조 삽입.
    rows = html_raw.split("<tr>")
    if len(rows) < 3:
        return html_raw
    rows[2] = rows[2].replace("</td>", f" ![](images/{icon_name})</td>", 1)
    return "<tr>".join(rows)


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
def process_page(page: fitz.Page, page_no: int, next_id) -> tuple[list[Element], list[dict]]:
    """한 페이지 → (레이아웃 원소 리스트, 원본 텍스트 블록 메타)."""
    data = page.get_text("dict")
    text_blocks = [b for b in data["blocks"] if b["type"] == 0
                   and any(s["text"].strip() for line in b["lines"] for s in line["spans"])]
    text_blocks.sort(key=lambda b: (round(b["bbox"][1] / 6), round(b["bbox"][0])))

    # 캡션 블록 식별 → 표/그림 영역과 결합
    image_regions = merge_image_regions(page)
    used_images: set[int] = set()

    elements: list[Element] = []
    for block in text_blocks:
        etype = classify(block, page, page_no)
        para, raw_lines, sup_runs = block_paragraph(block)
        if not para:
            continue
        bbox = _bbox_dict(block["bbox"])

        if etype == "CAPTION" and re.match(r"^\s*Table", para, re.IGNORECASE):
            table = extract_table(page, block["bbox"])
            cap_el = Element(next_id(), "CAPTION", bbox, para, _md_lines=raw_lines)
            if table is not None:
                grid, trect = table
                tbl_el = Element(next_id(), "TABLE", _bbox_dict(trect),
                                 grid_to_html(grid), _clip=trect, _grid=grid)
                elements.append(("__TABLE__", cap_el, tbl_el))
            else:
                elements.append(cap_el)
            continue

        if etype == "CAPTION" and re.match(r"^\s*(Figure|Fig|Scheme)", para, re.IGNORECASE):
            # 가장 가까운 미사용 이미지 영역을 이 캡션에 붙인다.
            region_idx = _nearest_region(image_regions, used_images, block["bbox"])
            cap_el = Element(next_id(), "CAPTION", bbox, para, _md_lines=raw_lines)
            if region_idx is not None:
                used_images.add(region_idx)
                r = image_regions[region_idx]
                ftype = figure_type(para)
                fig_el = Element(next_id(), ftype, _bbox_dict(r), "", _clip=r)
                elements.append(("__FIGURE__", fig_el, cap_el))
            else:
                elements.append(cap_el)
            continue

        elements.append(Element(next_id(), etype, bbox, para, _md_lines=raw_lines))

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
        # 캡션은 보통 그림 바로 아래/위. 수직 거리를 우선.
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


# ── 오염 주입 ────────────────────────────────────────────────────────
# doxa 버그를 재현하는 순수 변환들. 켜짐이 기본. 카운팅은 하지 않는다 —
# 로그·검증은 최종 산출 파일을 스캔해 결정적으로 산출한다(measure_corruption).
BR_TOKEN = " <br /> "
SPACED_CAPTION_RE = re.compile(r"\b([A-Z](?: [A-Z]){2,})\b")  # 'T A B L E' 형태


class Corruptor:
    def __init__(self, enabled: bool):
        self.enabled = enabled

    def superscript(self, text: str) -> str:
        """유니코드 위첨자를 평문자로 붙여 위첨자 소실 재현: 10⁴→104, 10⁻⁵→10-5."""
        if not self.enabled:
            return text
        return "".join(SUP_TO_ASCII.get(ch, ch) for ch in text)

    def mult_sign(self, text: str) -> str:
        """곱셈기호 × → 대문자 X. 실제 논문·doxa가 흔히 쓰는 표기다.

        위첨자 소실과 겹치면 "6.8 × 10⁵"가 "6.8 X 105"가 되어, 소문자만 허용하는
        정규식은 지수를 플래그 없이 소실시킨다(value=6.8).
        """
        if not self.enabled:
            return text
        return re.sub(r"(?<=\d)\s*×\s*(?=\d)", " X ", text)

    def caption_spacing(self, text: str) -> str:
        """캡션 자간 벌리기: 'Table 2'→'T A B L E 2', 'Figure'→'F I G U R E'."""
        if not self.enabled:
            return text
        return re.sub(r"\b(Table|Figure|Scheme)\b",
                      lambda m: " ".join(m.group(0).upper()), text)

    def hyphen_escape(self, text: str) -> str:
        """md 전용: 문자-하이픈-문자 합성어의 하이픈을 \\- 로 이스케이프."""
        if not self.enabled:
            return text
        return re.sub(r"(?<![\\])([A-Za-z])-([A-Za-z])", r"\1\\-\2", text)

    def br_lines(self, raw_lines: list[str]) -> str:
        """md 전용: 원본 PDF 줄바꿈 위치에 <br /> 삽입(짝수 줄 문단만 — 일부 대상)."""
        joined = _clean_join(raw_lines)
        if not self.enabled or len(raw_lines) < 2 or len(raw_lines) % 2 == 1:
            return joined
        parts = [ln.strip() for ln in raw_lines if ln.strip()]
        return BR_TOKEN.join(parts) if len(parts) >= 2 else joined


def _clean_join(raw_lines: list[str]) -> str:
    merged = ""
    for i, ln in enumerate(raw_lines):
        if i == 0:
            merged = ln
        elif merged.endswith("-") and ln[:1].islower():
            merged = merged[:-1] + ln
        else:
            merged = merged.rstrip() + " " + ln.lstrip()
    return re.sub(r"[ \t]+", " ", merged).strip()


REVERSED_BRACKET_RE = re.compile(r"\]\s*\d+\s*\[")   # "]85[" — 회전 표 반전 흔적


def measure_corruption(md_text: str, json_obj: dict, enabled: bool,
                       clean_superscripts: int = 0) -> dict:
    """최종 산출물을 스캔해 오염 통계를 결정적으로 산출. verify가 재계산해 대조.

    clean_superscripts: 오염 전 클린 형태의 위첨자 문자 수 = 오염 모드에서
    소실시킨 지수 개수(주입 건수). 0이면 이 문서엔 지수 표기가 없어 위첨자 소실
    경로가 발동하지 않았다는 뜻(다른 문서로 확인 필요).
    """
    def all_content(obj):
        for pg in obj["pages"]:
            for el in _json_iter(pg["layout"]):
                yield el["type"], el["content"]

    sup_json = sum(1 for _, c in all_content(json_obj) for ch in c if ch in SUP_CHARS)
    sup_md = sum(1 for ch in md_text if ch in SUP_CHARS)
    spaced_json = sum(len(SPACED_CAPTION_RE.findall(c))
                      for t, c in all_content(json_obj) if t == "CAPTION")
    reversed_json = sum(len(REVERSED_BRACKET_RE.findall(c))
                        for _, c in all_content(json_obj))
    return {
        "enabled": enabled,
        # 위첨자 소실: 주입 건수(클린 형태에 존재하던 지수 문자 수) — 오염 모드에서 전부 소실.
        "superscripts_flattened": clean_superscripts if enabled else 0,
        # 검증용 불변식: 오염 모드면 잔존 0, 클린 모드면 클린 형태의 지수가 보존됨.
        "unicode_superscripts_remaining_json": sup_json,
        "unicode_superscripts_remaining_md": sup_md,
        "spaced_captions_json": spaced_json,
        "hyphen_escaped_md": md_text.count("\\-"),
        "br_inserted_md": md_text.count(BR_TOKEN.strip()),
        # 회전 표 반전 흔적(오염 모드에서만 나타난다).
        "reversed_cells_json": reversed_json,
    }


def _json_iter(layout):
    for el in layout:
        yield el
        yield from _json_iter(el.get("children", []))


# ── 산출물 조립 ──────────────────────────────────────────────────────
def flatten_tuples(elements: list) -> list[Element]:
    """process_page가 남긴 (__TABLE__/__FIGURE__, a, b) 마커를 실제 원소로 전개.

    children 재귀를 실제로 테스트하기 위해, 페이지 parity에 따라 미디어 원소를
    캡션의 children으로 중첩하거나 형제로 평탄화한다(결정적).
    """
    out: list[Element] = []
    for item in elements:
        if isinstance(item, tuple):
            kind, first, second = item
            # first/second 순서: TABLE은 (마커, 캡션, 표), FIGURE는 (마커, 그림, 캡션)
            out.append(first)
            out.append(second)
        else:
            out.append(item)
    return out


def nest_children(page_elements: dict[int, list[Element]]) -> None:
    """일부 원소를 children으로 중첩(재귀 순회가 하류에서 실제로 걷히도록).

    규칙(결정적): 짝수 페이지에서, TABLE 원소를 바로 앞 CAPTION의 child로,
    그리고 한 TEXT 뒤 CAPTION을 그 TEXT의 child로 옮긴다.
    """
    for page_no, els in page_elements.items():
        if page_no % 2 != 0:
            continue
        new: list[Element] = []
        i = 0
        while i < len(els):
            cur = els[i]
            nxt = els[i + 1] if i + 1 < len(els) else None
            # CAPTION(Table) 다음 TABLE → TABLE을 CAPTION의 child로
            if (cur.type == "CAPTION" and nxt is not None and nxt.type == "TABLE"):
                cur.children.append(nxt)
                new.append(cur)
                i += 2
                continue
            # TEXT 다음 CAPTION(Figure) → CAPTION을 TEXT의 child로
            if (cur.type == "TEXT" and nxt is not None and nxt.type == "CAPTION"
                    and re.match(r"^\s*(Figure|Fig|Scheme)", nxt.content, re.IGNORECASE)):
                cur.children.append(nxt)
                new.append(cur)
                i += 2
                continue
            new.append(cur)
            i += 1
        els[:] = new


def inject_cell_icons(page_element_map: dict[int, list[Element]]) -> None:
    """각 페이지 첫 TABLE에 셀 아이콘 PICTURE를 child로 주입(결정적).

    진짜 doxa의 표는 셀 안 아이콘을 TABLE의 children으로 담아 오고, 그 이미지 파일명은
    top-level 규칙({page}p_{id}.jpeg)이 아니라 전역카운터 {page}p__{n}.jpeg(언더스코어2)를
    쓴다 — 로컬 id와 무관하다. 이 차이 때문에 실제 문서 3건이 등록 단계에서 이미지 누락으로
    실패했으므로, mock도 반드시 이 구조를 만들어야 회귀가 잡힌다.

    짝수 페이지의 첫 표에만 넣는다(결정적) — 아이콘 없는 표를 남겨야 "json content가 md에
    바이트 그대로 인라인된다"는 검사 경로도 함께 살아 있는지 확인할 수 있다.
    """
    for page_no, els in page_element_map.items():
        if page_no % 2 != 0:
            continue
        tables = [el for el in iter_tree(els) if el.type == "TABLE"]
        if not tables:
            continue
        table = tables[0]
        if any(c.type in ("PICTURE", "CHART") for c in table.children):
            continue
        max_id = max((el.id for el in iter_tree(els)), default=0)
        tb = table.bbox
        # 표 좌상단 안쪽의 작은 정사각형 = 셀 아이콘.
        icon_rect = fitz.Rect(tb["l"] + 2, tb["t"] + 2,
                              min(tb["l"] + 14, tb["r"]), min(tb["t"] + 14, tb["b"]))
        table.children.append(Element(
            max_id + 1, "PICTURE", _bbox_dict(icon_rect), "",
            _clip=icon_rect, _img_name=f"{page_no}p__1.jpeg"))


def corrupt_rotated_table(all_pages: list[list[Element]], corruptor: Corruptor) -> int:
    """회전(landscape) 표의 문자 반전 오염을 문서의 마지막 표에 재현.

    진짜 doxa는 회전된 표의 셀 텍스트를 통째로 뒤집어 온다("Reference"→"ecnerefeR",
    "[58]"→"]85["). bbox에 회전 플래그가 없어 json만으론 감지할 수 없고, <br/>가 섞인
    셀은 단순 역순 복구도 맞지 않는다 — 하류는 값을 고치지 않고 트립와이어로 검수를 유도한다.

    회전 표는 문헌 비교표인 경우가 많아 참조 열(Reference, "[58]")을 함께 합성한다.
    그래야 하류의 반전 탐지 패턴(닫는 대괄호가 먼저 오는 형태)이 실제로 발동한다.
    반환: 반전시킨 셀 수(0이면 표가 없어 경로 미발동).
    """
    if not corruptor.enabled:
        return 0
    tables = [el for page in all_pages for el in iter_tree(page)
              if el.type == "TABLE" and el._grid]
    if not tables:
        return 0
    table = tables[-1]
    grid = [list(row) for row in table._grid]
    if len(grid) < 2:
        return 0

    # 참조 열 합성 후 그 열 전체를 문자 반전(= 회전 표의 셀 텍스트 반전).
    n = 0
    for i, row in enumerate(grid):
        cell = "Reference" if i == 0 else f"[{57 + i}]"
        row.append(cell[::-1])
        n += 1
    table._grid = grid
    table.content = grid_to_html(grid)
    return n


def iter_tree(elements: list[Element]):
    """레이아웃 트리를 문서 순서(부모→자식) 깊이우선 순회."""
    for el in elements:
        yield el
        yield from iter_tree(el.children)


def render_clip(page: fitz.Page, rect: fitz.Rect, path: Path, dpi: int = 120) -> None:
    """페이지 영역을 jpeg로 렌더. 계약상 파일은 반드시 존재해야 하므로,
    퇴화한 rect는 페이지에 클램프하고 렌더 실패(예: 소스 임베디드 JPEG의 DNL 마커)는
    빈 플레이스홀더로 대체한다 — mock 산출물이 크래시 없이 계약을 유지하게 한다.
    """
    clip = fitz.Rect(rect) & page.rect          # 페이지 경계로 클램프
    if clip.is_empty or clip.width < 2 or clip.height < 2:
        clip = page.rect
    try:
        pix = page.get_pixmap(clip=clip, dpi=dpi)
        pix.save(path)
    except Exception:
        # 소스가 렌더 불가한 이미지를 품은 경우: 흰 플레이스홀더(파일 실존 보장).
        w = max(2, int(clip.width * dpi / 72))
        h = max(2, int(clip.height * dpi / 72))
        blank = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, w, h))
        blank.clear_with(255)
        blank.save(path)


def build_markdown(all_pages: list[list[Element]], corruptor: Corruptor) -> str:
    """레이아웃 트리 → output.md (page-break 주석, 그림 ![], 표 raw html)."""
    lines: list[str] = []
    for idx, page_els in enumerate(all_pages, start=1):
        lines.append(f"<!-- page-break:page-{idx} -->")
        for el in iter_tree(page_els):
            _md_element(el, idx, lines, corruptor)
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _md_element(el: Element, page_no: int, lines: list[str], corruptor: Corruptor) -> None:
    if el.type in ("PICTURE", "CHART"):
        # 중첩 셀 아이콘은 표 셀 안에 인라인된다 — 독립 그림참조 줄을 만들지 않는다.
        if el._img_name:
            return
        fname = f"{page_no}p_{el.id}.jpeg"
        lines.append(f"![{fname}](images/{fname})")
        lines.append("")
        return
    if el.type == "TABLE":
        # 표 html은 json content와 같은 오염을 공유하되, 셀 아이콘이 있으면 md만 달라진다.
        icon = next((c._img_name for c in el.children if c._img_name), None)
        html = corruptor.mult_sign(corruptor.superscript(el.content))
        lines.append(table_html_for_md(html, icon))
        lines.append("")
        return
    if el.type == "CAPTION":
        text = corruptor.caption_spacing(corruptor.superscript(el.content))
        text = corruptor.hyphen_escape(text)
        lines.append(text)
        lines.append("")
        return
    # 본문류: 원본 줄로 br 주입 → 위첨자·곱셈기호·하이픈 오염
    if el._md_lines:
        text = corruptor.br_lines(el._md_lines)
    else:
        text = el.content
    text = corruptor.hyphen_escape(corruptor.mult_sign(corruptor.superscript(text)))
    prefix = {"TITLE": "# ", "SECTION_HEADER": "## "}.get(el.type, "")
    lines.append(prefix + text)
    lines.append("")


def build_json(name: str, all_pages: list[list[Element]], page_sizes: list[tuple],
               corruptor: Corruptor) -> dict:
    pages = []
    for idx, (page_els, size) in enumerate(zip(all_pages, page_sizes), start=1):
        # json content에도 위첨자·캡션 오염을 적용(하류가 json을 소스로 파싱).
        for el in iter_tree(page_els):
            if el.type == "TABLE":
                el.content = corruptor.mult_sign(corruptor.superscript(el.content))
            elif el.type == "CAPTION":
                el.content = corruptor.caption_spacing(corruptor.superscript(el.content))
            elif el.type in ("PICTURE", "CHART"):
                el.content = ""
            else:
                el.content = corruptor.mult_sign(corruptor.superscript(el.content))
        pages.append({
            "page_no": idx,
            "page_size": {"width": round(size[0], 2), "height": round(size[1], 2)},
            "layout": [el.to_json() for el in page_els],
        })
    return {"name": name, "pages": pages, "errors": [],
            "groups": [], "texts": [], "pictures": [], "tables": []}


# ── 메인 ─────────────────────────────────────────────────────────────
def run(pdf_path: Path, out_dir: Path, clean: bool) -> dict:
    doc = fitz.open(pdf_path)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "markdown" / "images").mkdir(parents=True, exist_ok=True)
    (out_dir / "page_image").mkdir(parents=True, exist_ok=True)

    counter = {"n": 0}
    def next_id():
        counter["n"] += 1
        return counter["n"]

    all_pages: list[list[Element]] = []
    page_sizes: list[tuple] = []
    page_element_map: dict[int, list[Element]] = {}

    for i, page in enumerate(doc):
        page_no = i + 1
        counter["n"] = 0  # id는 페이지별로 리셋(파일명 {page}p_{id} 로 전역 유일)
        raw = process_page(page, page_no, next_id)
        els = flatten_tuples(raw)
        page_element_map[page_no] = els
        all_pages.append(els)
        page_sizes.append((page.rect.width, page.rect.height))

    nest_children(page_element_map)
    # nest 후 all_pages는 같은 리스트 객체를 참조하므로 자동 반영됨.
    inject_cell_icons(page_element_map)   # 표 셀 아이콘(중첩 PICTURE) — 구조 재현

    # 오염 전(클린 형태) 위첨자 문자 수 = 오염 모드에서 소실될 지수 개수(주입 건수).
    # build_json이 content를 오염시키기 전에 세어 둔다.
    clean_superscripts = sum(1 for p in all_pages for el in iter_tree(p)
                             for ch in el.content if ch in SUP_CHARS)

    corruptor = Corruptor(enabled=not clean)
    # 회전 표 반전은 표 content 자체를 바꾸므로 md·json 조립 전에 적용한다.
    reversed_cells = corrupt_rotated_table(all_pages, corruptor)

    # 이미지 렌더 (page_image + PICTURE/CHART/TABLE 클립) — 오염과 무관.
    # 중첩 셀 아이콘은 전역카운터 파일명({page}p__{n}.jpeg)을 쓴다.
    for i, page in enumerate(doc):
        page_no = i + 1
        render_clip(page, page.rect, out_dir / "page_image" / f"page_{page_no}.jpeg")
        for el in iter_tree(all_pages[i]):
            if el._clip is not None:
                fname = el._img_name or f"{page_no}p_{el.id}.jpeg"
                render_clip(page, el._clip, out_dir / "markdown" / "images" / fname)

    md = build_markdown(all_pages, corruptor)
    (out_dir / "markdown" / "output.md").write_text(md, encoding="utf-8")

    js = build_json(pdf_path.stem, all_pages, page_sizes, corruptor)
    (out_dir / "output.json").write_text(
        json.dumps(js, ensure_ascii=False, indent=2), encoding="utf-8")

    # 오염 로그(진짜 doxa엔 없는 파일 — 밑줄 접두, 검증 대조용) — 산출물 스캔으로 산출.
    log = measure_corruption(md, js, enabled=not clean, clean_superscripts=clean_superscripts)
    (out_dir / "_mock_corruption_log.json").write_text(
        json.dumps(log, ensure_ascii=False, indent=2), encoding="utf-8")

    doc.close()

    # 통계 요약
    n_tables = sum(1 for p in all_pages for el in iter_tree(p) if el.type == "TABLE")
    n_pics = sum(1 for p in all_pages for el in iter_tree(p) if el.type in ("PICTURE", "CHART"))
    return {"pages": len(all_pages), "tables": n_tables, "pictures": n_pics,
            "corruption": log if not clean else None}


def main():
    ap = argparse.ArgumentParser(description="mock-doxa: PDF → doxa 출력 구조")
    ap.add_argument("pdf", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--clean", action="store_true", help="오염 주입 끄기")
    args = ap.parse_args()

    stats = run(args.pdf, args.out, args.clean)
    print(f"[mock_doxa] {args.pdf.name} → {args.out}")
    print(f"  pages={stats['pages']} tables={stats['tables']} pictures={stats['pictures']}")
    if stats["corruption"]:
        c = stats["corruption"]
        print(f"  corruption injected: superscripts_flattened={c['superscripts_flattened']} "
              f"spaced_captions={c['spaced_captions_json']} "
              f"hyphen={c['hyphen_escaped_md']} br={c['br_inserted_md']} "
              f"(unicode-sup remaining={c['unicode_superscripts_remaining_json']})")


if __name__ == "__main__":
    main()
