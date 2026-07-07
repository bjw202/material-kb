"""[결정적] 인제스트 a·b단계: src → corpus/{doc_id}/ → kb/docs/{doc_id}/ (ARCHITECTURE §1·§2).

a단계(등록): src(dir|zip)를 corpus/{doc_id}/로 복사·해제. corpus는 등록 후 불변 —
이미 있으면 exit 1. 복사 직후 교차검증(페이지수 3중 일치·표수 일치·PICTURE/CHART
이미지 실존), 불일치면 복사분을 남기지 않고 exit 1.

b단계(파싱): output.json의 pages[].layout[]을 children 재귀 포함 순회해(md가 아니라
json이 소스) 정제 text.md(페이지 앵커 주석 유지), TABLE→tables/p{N}-t{ID}.json
(html_raw 불변 + grid 전개), CAPTION 자간 정규화("T A B L E 2"→"Table 2") 후 bbox
근접도로 표에 매칭, 서지 기계 필드로 card.yaml 뼈대 생성. LLM 호출 0회.

topics/key_claims/materials 등 판단 필드는 하류 LLM 단계 소관 — 여기서 넣지 않는다.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import html
import json
import re
import shutil
import sys
import zipfile
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent

# 본문에서 제외할 노이즈 유형(ARCHITECTURE §2 b단계).
_NOISE_TYPES = {"PAGE_HEADER", "PAGE_FOOTER", "PAGENUMBER"}
_MEDIA_TYPES = {"PICTURE", "CHART"}
# 캡션 자간 정규화 대상 첫 단어(자간 벌림 복원).
_CAPTION_KEYWORDS = ("TABLE", "FIGURE", "SCHEME")


# --------------------------------------------------------------------------- #
# 캡션 자간 정규화
# --------------------------------------------------------------------------- #
def normalize_caption(text: str) -> str:
    """자간 벌린 캡션 첫 단어 복원 + 공백 정리.

    "T A B L E 2." → "Table 2.", "F I G U R E 3" → "Figure 3".
    단독 대문자 연쇄를 캡션 첫 단어에만 적용하는 일반 규칙 — 알려진 키워드
    (Table/Figure/Scheme)는 표준 표기로 복원한다.
    """
    if not text:
        return ""
    s = text.strip()
    # 첫 단어가 "T A B L E" 같은 단독 대문자 연쇄면 한 단어로 합친다.
    m = re.match(r"^((?:[A-Z]\s+){2,}[A-Z])(?=[\s.:0-9])", s)
    if m:
        collapsed = re.sub(r"\s+", "", m.group(1))
        rest = s[m.end():]
        if collapsed.upper() in _CAPTION_KEYWORDS:
            collapsed = collapsed.capitalize()
        s = collapsed + rest
    else:
        # 키워드가 자간 벌어진 채 첫 단어로 온 경우를 직접 복원.
        for kw in _CAPTION_KEYWORDS:
            spaced = r"\s+".join(list(kw))
            s = re.sub(rf"^{spaced}\b", kw.capitalize(), s, count=1, flags=re.IGNORECASE)
    return re.sub(r"[ \t]+", " ", s).strip()


# --------------------------------------------------------------------------- #
# 표 HTML → grid (stdlib html.parser, rowspan/colspan 직사각형화)
# --------------------------------------------------------------------------- #
class _TableHTMLParser(HTMLParser):
    """doxa식 <table><tbody><tr><td> 파서. 셀 내 <br/>는 개행으로 보존."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[tuple[str, int, int]]] = []
        self._cur: list[tuple[str, int, int]] | None = None
        self._cell: tuple[int, int] | None = None
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "tr":
            self._cur = []
        elif tag in ("td", "th"):
            a = {k: v for k, v in attrs}
            rs = int(a.get("rowspan") or 1)
            cs = int(a.get("colspan") or 1)
            self._cell = (rs, cs)
            self._parts = []
        elif tag == "br" and self._cell is not None:
            self._parts.append("\n")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "br" and self._cell is not None:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("td", "th") and self._cell is not None and self._cur is not None:
            rs, cs = self._cell
            self._cur.append(("".join(self._parts).strip(), rs, cs))
            self._cell = None
            self._parts = []
        elif tag == "tr" and self._cur is not None:
            self.rows.append(self._cur)
            self._cur = None

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._parts.append(data)


def parse_table_html(html_raw: str) -> tuple[list[list[str]], list[dict]]:
    """표 HTML → (grid, spans). grid는 rowspan/colspan을 값 복제로 직사각형화하고,
    spans에는 span>1인 원 셀의 {row,col,rowspan,colspan}을 원본 좌표로 기록한다."""
    parser = _TableHTMLParser()
    parser.feed(html_raw)
    parsed_rows = parser.rows

    grid: list[list[str]] = []
    spans: list[dict] = []
    carry: dict[int, tuple[str, int]] = {}  # col -> (text, 남은 행수)

    for r, cells in enumerate(parsed_rows):
        row: list[str] = []
        col = 0
        ci = 0
        while ci < len(cells) or carry:
            if col in carry:
                text, rem = carry[col]
                row.append(text)
                if rem - 1 > 0:
                    carry[col] = (text, rem - 1)
                else:
                    del carry[col]
                col += 1
                continue
            if ci < len(cells):
                text, rs, cs = cells[ci]
                ci += 1
                if rs > 1 or cs > 1:
                    spans.append({"row": r, "col": col, "rowspan": rs, "colspan": cs})
                for _ in range(cs):
                    row.append(text)
                    if rs > 1:
                        carry[col] = (text, rs - 1)
                    col += 1
            else:
                ahead = [k for k in carry if k >= col]
                if not ahead:
                    break
                col = min(ahead)
        grid.append(row)
    return grid, spans


def html_table_to_grid(html_raw: str) -> list[list[str]]:
    """grid만 필요할 때의 얇은 래퍼(하위호환)."""
    return parse_table_html(html_raw)[0]


# --------------------------------------------------------------------------- #
# layout 순회
# --------------------------------------------------------------------------- #
def _iter_layout(elements: list[dict], parent: dict | None = None):
    """layout 트리를 문서순 DFS로 순회. (element, parent)를 낳는다(children 재귀)."""
    for el in elements:
        yield el, parent
        yield from _iter_layout(el.get("children") or [], el)


def _bbox_top(el: dict) -> float:
    return (el.get("bbox") or {}).get("t") or 0.0


def _page_elements(page: dict) -> list[tuple[dict, dict | None]]:
    """페이지의 모든 원소를 (el, parent)로 평탄화하고 bbox 상단 순으로 정렬.

    bbox가 없으면(합성 입력) 문서순을 보존하도록 안정 정렬을 이용한다.
    """
    flat = list(_iter_layout(page.get("layout") or []))
    return sorted(flat, key=lambda ep: _bbox_top(ep[0]))


# --------------------------------------------------------------------------- #
# 캡션 매칭 / 각주 후보
# --------------------------------------------------------------------------- #
def _match_caption(table_el: dict, parent: dict | None,
                   page_captions: list[dict]) -> tuple[str | None, str]:
    """표에 캡션을 붙인다. 반환 (정규화 캡션|None, caption_matched_by).

    같은 페이지 CAPTION 중 bbox 수직 거리 최근접. bbox가 없으면 표의 부모 CAPTION,
    없으면 문서 순서상 표 직전 CAPTION으로 fallback. 캡션이 없으면 ("none").
    """
    if not page_captions:
        return None, "none"
    t_bbox = table_el.get("bbox") or {}
    t_top = t_bbox.get("t")
    if t_top is not None and any((c.get("bbox") or {}).get("t") is not None
                                 for c in page_captions):
        def dist(c: dict) -> float:
            cb = c.get("bbox") or {}
            c_bot = cb.get("b")
            c_top = cb.get("t") or 0.0
            if c_bot is None:
                return abs(c_top - t_top)
            # 캡션이 표 위면 (표top - 캡션bottom), 아니면 절대 수직 거리.
            return (t_top - c_bot) if c_bot <= t_top else abs(c_top - t_top)
        best = min(page_captions, key=dist)
        return normalize_caption(best.get("content") or ""), "bbox_proximity"
    # bbox 부재 fallback: 부모 캡션 → 문서순 직전 캡션.
    if parent is not None and parent.get("type") == "CAPTION":
        return normalize_caption(parent.get("content") or ""), "bbox_proximity"
    return normalize_caption(page_captions[-1].get("content") or ""), "bbox_proximity"


def _footnote_candidates(table_el: dict,
                         page_flat: list[tuple[dict, dict | None]]) -> list[str]:
    """표 bbox 하단에 근접한 TEXT·FOOTNOTE 원소 content 목록(수집만, 판정은 하류)."""
    tb = table_el.get("bbox") or {}
    t_bot = tb.get("b")
    if t_bot is None:
        return []
    t_l, t_r = tb.get("l"), tb.get("r")
    out: list[str] = []
    for el, _parent in page_flat:
        if el.get("type") not in ("TEXT", "FOOTNOTE"):
            continue
        eb = el.get("bbox") or {}
        e_top = eb.get("t")
        if e_top is None:
            continue
        # 표 하단 바로 아래(≤30pt) + 수평 겹침.
        if not (t_bot - 2 <= e_top <= t_bot + 30):
            continue
        if t_l is not None and t_r is not None:
            e_l, e_r = eb.get("l"), eb.get("r")
            if e_l is not None and e_r is not None and (e_r < t_l or e_l > t_r):
                continue
        content = (el.get("content") or "").strip()
        if content:
            out.append(content)
    return out


# --------------------------------------------------------------------------- #
# 파싱 리포트
# --------------------------------------------------------------------------- #
@dataclass
class ParseReport:
    doc_id: str
    n_pages: int = 0
    n_tables: int = 0
    n_figures: int = 0
    n_page_images: int = 0
    n_md_page_breaks: int = 0
    n_md_tables: int = 0
    table_anchors: list[str] = field(default_factory=list)
    discrepancies: list[str] = field(default_factory=list)

    def ok(self) -> bool:
        return not self.discrepancies

    def to_dict(self) -> dict:
        return {
            "doc_id": self.doc_id,
            "n_pages": self.n_pages,
            "n_tables": self.n_tables,
            "n_figures": self.n_figures,
            "n_page_images": self.n_page_images,
            "n_md_page_breaks": self.n_md_page_breaks,
            "n_md_tables": self.n_md_tables,
            "table_anchors": self.table_anchors,
            "discrepancies": self.discrepancies,
        }


# --------------------------------------------------------------------------- #
# b단계: output.json → text.md + tables/*.json + sections.yaml
# --------------------------------------------------------------------------- #
def parse_document(corpus_dir: Path, out_dir: Path,
                   *, doc_id: str | None = None) -> ParseReport:
    """corpus_dir/output.json → out_dir/{text.md, tables/*.json, sections.yaml}."""
    corpus_dir = Path(corpus_dir)
    out_dir = Path(out_dir)
    doc_json = json.loads((corpus_dir / "output.json").read_text(encoding="utf-8"))
    doc_id = doc_id or out_dir.name

    report = ParseReport(doc_id=doc_id, n_pages=len(doc_json["pages"]))
    (out_dir / "tables").mkdir(parents=True, exist_ok=True)

    md_lines: list[str] = []
    sections: list[dict] = []
    n_tables = 0
    n_figures = 0

    for page in doc_json["pages"]:
        page_no = page["page_no"]
        md_lines.append(f"<!-- page:{page_no} -->")
        page_flat = _page_elements(page)
        page_captions = [el for el, _ in page_flat if el.get("type") == "CAPTION"]

        for el, parent in page_flat:
            etype = el.get("type", "TEXT")
            content = (el.get("content") or "").strip()

            if etype in _NOISE_TYPES:
                continue

            if etype == "CAPTION":
                norm = normalize_caption(content)
                if norm:
                    md_lines.append(f"*{norm}*")
                    md_lines.append("")
                continue

            if etype == "TABLE":
                n_tables += 1
                anchor = f"p{page_no}-t{el['id']}"
                caption, matched_by = _match_caption(el, parent, page_captions)
                grid, spans = parse_table_html(content)
                table_obj = {
                    # 하위호환 소비자(map_tables/expand/make_card)용 키.
                    "table_id": anchor,
                    "doc_id": doc_id,
                    "page": page_no,
                    "caption": caption,
                    "html_raw": content,       # 원문 불변(바이트 동일)
                    "grid": grid,
                    "n_rows": len(grid),
                    "n_cols": max((len(r) for r in grid), default=0),
                    "mapping": None,           # map_tables(LLM)가 채운다
                    # 신 계약 키.
                    "anchor": anchor,
                    "layout_id": el["id"],
                    "spans": spans,
                    "caption_matched_by": matched_by,
                    "footnote_candidates": _footnote_candidates(el, page_flat),
                }
                (out_dir / "tables" / f"{anchor}.json").write_text(
                    json.dumps(table_obj, ensure_ascii=False, indent=2),
                    encoding="utf-8")
                report.table_anchors.append(anchor)
                cap_txt = f": {caption}" if caption else ""
                md_lines.append(f"[table {anchor}{cap_txt}]")
                md_lines.append("")
                continue

            if etype in _MEDIA_TYPES:
                n_figures += 1
                md_lines.append(f"[figure p{page_no}-t{el['id']}]")
                md_lines.append("")
                continue

            if not content:
                continue

            if etype == "TITLE":
                md_lines.append(f"# {content}")
            elif etype == "SECTION_HEADER":
                md_lines.append(f"## {content}")
                sections.append({"section": content, "page": page_no})
            else:
                md_lines.append(content)
            md_lines.append("")

    report.n_tables = n_tables
    report.n_figures = n_figures

    (out_dir / "text.md").write_text(
        "\n".join(md_lines).rstrip() + "\n", encoding="utf-8")
    (out_dir / "sections.yaml").write_text(
        yaml.safe_dump({"doc_id": doc_id, "sections": sections},
                       allow_unicode=True, sort_keys=False),
        encoding="utf-8")

    _cross_validate(corpus_dir, out_dir, report)
    return report


def _cross_validate(corpus_dir: Path, out_dir: Path, report: ParseReport) -> None:
    """페이지수 3중 일치(json=page_image=md page-break) + 표수 일치(json=md <table>)."""
    page_img_dir = corpus_dir / "page_image"
    report.n_page_images = (
        len(list(page_img_dir.glob("page_*.jpeg"))) if page_img_dir.exists() else 0
    )
    md_path = corpus_dir / "markdown" / "output.md"
    if md_path.exists():
        md = md_path.read_text(encoding="utf-8")
        report.n_md_page_breaks = len(re.findall(r"<!--\s*page-break", md))
        report.n_md_tables = len(re.findall(r"<table", md))

    if report.n_page_images and report.n_page_images != report.n_pages:
        report.discrepancies.append(
            f"페이지수 불일치: json {report.n_pages} vs page_image {report.n_page_images}")
    if report.n_md_page_breaks and report.n_md_page_breaks != report.n_pages:
        report.discrepancies.append(
            f"페이지수 불일치: json {report.n_pages} vs md page-break {report.n_md_page_breaks}")
    if report.n_md_tables and report.n_md_tables != report.n_tables:
        report.discrepancies.append(
            f"표수 불일치: json TABLE {report.n_tables} vs md <table> {report.n_md_tables}")


# --------------------------------------------------------------------------- #
# a단계: 등록 + 엄격 교차검증
# --------------------------------------------------------------------------- #
def _validate_corpus(corpus_dir: Path) -> list[str]:
    """등록된 corpus의 계약 준수 검증(엄격). 오류 문자열 목록을 반환(빈=통과)."""
    errors: list[str] = []
    oj = corpus_dir / "output.json"
    if not oj.exists():
        return [f"output.json 없음: {oj}"]
    doc = json.loads(oj.read_text(encoding="utf-8"))
    pages = doc.get("pages", [])
    n_pages = len(pages)

    # 페이지수 3중 일치.
    page_imgs = list((corpus_dir / "page_image").glob("page_*.jpeg"))
    if len(page_imgs) != n_pages:
        errors.append(f"페이지수 불일치: pages {n_pages} vs page_image {len(page_imgs)}")
    md_path = corpus_dir / "markdown" / "output.md"
    if not md_path.exists():
        errors.append(f"markdown/output.md 없음: {md_path}")
        md = ""
    else:
        md = md_path.read_text(encoding="utf-8")
        n_pb = len(re.findall(r"<!--\s*page-break", md))
        if n_pb != n_pages:
            errors.append(f"페이지수 불일치: pages {n_pages} vs md page-break {n_pb}")

    # 표수 일치(json TABLE 재귀 == md <table>).
    n_json_tables = 0
    missing_imgs: list[str] = []
    img_dir = corpus_dir / "markdown" / "images"
    for page in pages:
        pno = page["page_no"]
        for el, _parent in _iter_layout(page.get("layout") or []):
            etype = el.get("type")
            if etype == "TABLE":
                n_json_tables += 1
            elif etype in _MEDIA_TYPES:
                fn = f"{pno}p_{el['id']}.jpeg"
                if not (img_dir / fn).exists():
                    missing_imgs.append(fn)
    n_md_tables = len(re.findall(r"<table", md))
    if n_md_tables != n_json_tables:
        errors.append(f"표수 불일치: json TABLE {n_json_tables} vs md <table> {n_md_tables}")
    if missing_imgs:
        errors.append(f"PICTURE/CHART 이미지 누락 {len(missing_imgs)}건: {missing_imgs[:5]}")
    return errors


def register_corpus(src: Path, doc_id: str, *, repo_root: Path = REPO_ROOT) -> Path:
    """src(dir|zip)를 corpus/{doc_id}/로 등록(불변 구역). 실패 시 SystemExit(1).

    이미 있으면 삭제 안내와 함께 exit 1. 복사 후 엄격 교차검증 실패면 복사분을
    남기지 않고 exit 1.
    """
    src = Path(src)
    corpus_dir = repo_root / "corpus" / doc_id
    if corpus_dir.exists():
        _die(f"corpus/{doc_id}/ 가 이미 존재한다(불변 구역). "
             f"의도적 재인제스트면 먼저 삭제하라: rm -rf {corpus_dir}")

    corpus_dir.parent.mkdir(parents=True, exist_ok=True)
    if src.is_file() and src.suffix.lower() == ".zip":
        with zipfile.ZipFile(src) as zf:
            zf.extractall(corpus_dir)
        # zip이 단일 최상위 폴더를 감싼 경우 평탄화.
        entries = [p for p in corpus_dir.iterdir() if not p.name.startswith(".")]
        if len(entries) == 1 and entries[0].is_dir() \
                and not (corpus_dir / "output.json").exists():
            inner = entries[0]
            for p in list(inner.iterdir()):
                shutil.move(str(p), str(corpus_dir / p.name))
            inner.rmdir()
    elif src.is_dir():
        shutil.copytree(src, corpus_dir, dirs_exist_ok=True)
    else:
        _die(f"src가 디렉토리도 zip도 아니다: {src}")

    errors = _validate_corpus(corpus_dir)
    if errors:
        shutil.rmtree(corpus_dir, ignore_errors=True)
        _die("등록 교차검증 실패(복사분 삭제):\n  - " + "\n  - ".join(errors))
    return corpus_dir


# --------------------------------------------------------------------------- #
# card.yaml 뼈대 (기계적 서지 필드만)
# --------------------------------------------------------------------------- #
_AUTHOR_STOP = re.compile(r"^(abstract|keywords?|received|revised|accepted|"
                          r"published|citation|doi|academic editor)\b", re.IGNORECASE)


def _extract_bibliographic(doc_json: dict, doc_id: str) -> tuple[str, str | None]:
    """(title, authors_raw). title=첫 TITLE(없으면 doc_id). authors=TITLE 다음 첫 TEXT
    블록 휴리스틱 — 저자 패턴이 아니면 null."""
    title: str | None = None
    authors: str | None = None
    seen_title = False
    for page in doc_json["pages"]:
        for el, _parent in _iter_layout(page.get("layout") or []):
            etype = el.get("type")
            content = (el.get("content") or "").strip()
            if etype == "TITLE" and content:
                if title is None:
                    title = content
                seen_title = True
            elif etype == "TEXT" and seen_title and authors is None and content:
                if _AUTHOR_STOP.match(content):
                    continue
                # 저자 블록 휴리스틱: 짧고, 콤마/and/별표 + 대문자 시작 이름들.
                caps = len(re.findall(r"\b[A-Z][a-zäöüéèàA-Za-z.\-]+", content))
                looks_authorish = (len(content) <= 250 and caps >= 2 and
                                   (re.search(r",| and |·|\*", content) is not None))
                authors = content if looks_authorish else None
                # 첫 후보에서 판정 종료(맞으면 저장, 아니면 null 유지).
                seen_title = False  # TITLE 직후 한 블록만 검사
        if title is not None:
            # 서지는 1페이지에서 끝나는 게 보통 — 첫 TITLE 처리 후 저자까지 봤으면 종료.
            if authors is not None or not seen_title:
                break
    return title or doc_id, authors


def write_card_skeleton(corpus_dir: Path, out_dir: Path, report: ParseReport,
                        *, doc_type: str = "paper", year: int | None = None,
                        ts: str | None = None) -> dict:
    """card.yaml 뼈대 — 기계적 필드만. topics/key_claims/materials는 LLM 단계 소관."""
    doc_json = json.loads((corpus_dir / "output.json").read_text(encoding="utf-8"))
    title, authors_raw = _extract_bibliographic(doc_json, report.doc_id)
    card = {
        "doc_id": report.doc_id,
        "doc_type": doc_type,
        "title": title,
        "authors_raw": authors_raw,
        "year": year,
        "pages": report.n_pages,
        "table_count": report.n_tables,
        "figure_count": report.n_figures,
        "table_anchors": report.table_anchors,
        "status": "draft",
        "ingested_at": ts or _dt.datetime.now().isoformat(timespec="seconds"),
    }
    (out_dir / "card.yaml").write_text(
        yaml.safe_dump(card, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return card


# --------------------------------------------------------------------------- #
# 오케스트레이션 (a단계 + b단계)
# --------------------------------------------------------------------------- #
def run_ingest(src: Path, doc_id: str, *, repo_root: Path = REPO_ROOT,
               doc_type: str = "paper", year: int | None = None,
               ts: str | None = None) -> dict:
    """a단계 등록 → b단계 파싱 → card 뼈대. 요약 dict 반환."""
    corpus_dir = register_corpus(src, doc_id, repo_root=repo_root)
    out_dir = repo_root / "kb" / "docs" / doc_id
    report = parse_document(corpus_dir, out_dir, doc_id=doc_id)
    if not report.ok():
        # b단계 재검증 불일치(이론상 a단계에서 걸러짐) — 명시적 실패.
        _die("파싱 교차검증 불일치:\n  - " + "\n  - ".join(report.discrepancies))
    card = write_card_skeleton(corpus_dir, out_dir, report,
                               doc_type=doc_type, year=year, ts=ts)
    return {
        "doc_id": doc_id,
        "corpus_dir": str(corpus_dir.relative_to(repo_root)),
        "out_dir": str(out_dir.relative_to(repo_root)),
        "pages": report.n_pages,
        "tables": report.n_tables,
        "figures": report.n_figures,
        "table_anchors": report.table_anchors,
        "cross_validation": "pass",
        "title": card["title"],
        "authors_raw": card["authors_raw"],
    }


def _die(msg: str) -> None:
    print(f"error: {msg}", file=sys.stderr)
    raise SystemExit(1)


def main() -> int:
    ap = argparse.ArgumentParser(
        description="인제스트 a·b단계: src → corpus/{doc_id} → kb/docs/{doc_id}")
    ap.add_argument("src", type=Path, help="corpus 소스 디렉토리 또는 zip")
    ap.add_argument("--doc-id", required=True)
    ap.add_argument("--doc-type", default="paper")
    ap.add_argument("--year", type=int, default=None)
    ap.add_argument("--ts", default=None, help="ingested_at 고정값(ISO)")
    args = ap.parse_args()

    result = run_ingest(args.src, args.doc_id, doc_type=args.doc_type,
                        year=args.year, ts=args.ts)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print(f"\n요약: {result['pages']}p / 표 {result['tables']} / "
          f"그림 {result['figures']} / 교차검증 {result['cross_validation']} → "
          f"{result['out_dir']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
