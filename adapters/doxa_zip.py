"""doxa_zip 어댑터 — 회사의 진짜 doxa zip을 corpus 스테이징 구조로 정규화한다.

mock_doxa가 born-digital PDF로 만드는 것과 **동일한 산출 구조**를, 진짜 doxa zip을
풀어 그대로 만든다. 차이는 단 둘:
  1. 오염 주입이 없다 — 진짜 doxa 출력은 이미 오염돼(위첨자 소실·\\-·<br />) 있다.
  2. 콘텐츠를 생성하지 않고 zip을 풀기만 한다.
그래서 하류(engine/ingest.py --src)는 mock/진짜를 구분하지 않고 같은 파이프라인으로 돈다.

doxa zip은 27건 전수 스캔 결과 **래핑 폴더 없이** output.json/markdown/page_image가 최상위에
바로 나온다(handoff.md, doxa_retrieval_guide §1). 혹시 래핑 폴더가 붙어 오면 감지해 벗긴다.
해제 후 verify_contract의 계약 검사를 그대로 돌려 통과해야 exit 0 — 어떤 doxa 버전이 와도
계약이 깨지면 여기서 멈춘다(하류로 오염된 구조가 흘러가지 않게).

CLI:
    uv run python adapters/doxa_zip.py <doxa.zip> --out corpus/<doc_id>/
"""

from __future__ import annotations

import argparse
import shutil
import sys
import zipfile
from pathlib import Path

# verify_contract를 라이브러리로 재사용(같은 계약 검사를 진짜 산출물에도 적용).
sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_contract  # noqa: E402

_CONTRACT_ROOTS = ("output.json", "markdown", "page_image")


def _safe_members(zf: zipfile.ZipFile) -> list[str]:
    """zip-slip 방어: 절대경로·'..' 탈출 멤버를 거부한다."""
    names = []
    for name in zf.namelist():
        norm = Path(name)
        if norm.is_absolute() or ".." in norm.parts:
            raise ValueError(f"위험한 zip 멤버 경로 거부: {name!r}")
        names.append(name)
    return names


def _find_contract_root(extract_dir: Path) -> Path:
    """계약 루트(output.json이 있는 디렉토리)를 찾는다. 래핑 폴더가 있으면 그 안."""
    if (extract_dir / "output.json").exists():
        return extract_dir
    # 최상위에 단일 디렉토리만 있고 그 안에 output.json이 있으면 래핑 폴더로 간주.
    entries = [p for p in extract_dir.iterdir() if p.name != "__MACOSX"]
    subdirs = [p for p in entries if p.is_dir()]
    if len(subdirs) == 1 and (subdirs[0] / "output.json").exists():
        return subdirs[0]
    # 더 깊은 중첩도 한 단계 더 시도(방어적).
    for d in subdirs:
        if (d / "output.json").exists():
            return d
    raise FileNotFoundError(
        f"zip 안에서 output.json을 찾지 못함(계약 루트 부재). 최상위: "
        f"{[p.name for p in entries]}")


def unpack(zip_path: Path, out_dir: Path) -> Path:
    """zip을 out_dir로 풀고 래핑 폴더를 벗겨 계약 구조로 정규화한다. out_dir 반환."""
    if not zipfile.is_zipfile(zip_path):
        raise ValueError(f"zip 파일이 아님: {zip_path}")
    out_dir = out_dir.resolve()
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)

    staging = out_dir.parent / (out_dir.name + "__unzip_tmp")
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    try:
        with zipfile.ZipFile(zip_path) as zf:
            members = _safe_members(zf)
            zf.extractall(staging, members=members)
        root = _find_contract_root(staging)
        # 계약 루트의 내용물을 out_dir로 이동(래핑 폴더 제거). 계약 외 잡파일은 무시.
        for name in _CONTRACT_ROOTS:
            src = root / name
            if src.exists():
                shutil.move(str(src), str(out_dir / name))
        # 진짜 doxa엔 없지만 혹시 동반된 보조 파일(예: _mock_corruption_log)도 옮겨 둔다.
        for extra in root.iterdir():
            shutil.move(str(extra), str(out_dir / extra.name))
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    return out_dir


def run(zip_path: Path, out_dir: Path) -> verify_contract.Report:
    """zip 정규화 → 계약 검증. 오염 주입 없음. verify Report 반환."""
    unpack(zip_path, out_dir)
    return verify_contract.verify(out_dir)


def main():
    ap = argparse.ArgumentParser(description="doxa zip → corpus 스테이징 정규화 + 계약검증")
    ap.add_argument("zip", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    rep = run(args.zip, args.out)
    print(f"[doxa_zip] {args.zip.name} → {args.out}  검사 {rep.checks}건")
    if rep.ok():
        print("  ✓ 계약 전건 통과 (오염 주입 없음 — 진짜 doxa 출력 그대로)")
        sys.exit(0)
    print(f"  ✗ 계약 위반 {len(rep.failures)}건:")
    for f in rep.failures:
        print("   -", f)
    sys.exit(1)


if __name__ == "__main__":
    main()
