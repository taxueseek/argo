#!/usr/bin/env python3
"""cite_cli.py — argo cite 子命令：DOI → 引用条目直出；--check 走字段级核验。

--check 的语义（方案甲，同名异义禁令）：书目字段核验（期望 vs 权威库记录四态），
与 search --verify 的正文抓取验证不同名、不共用字段（此处键名 citation_verdict）。
未给期望字段时只解析并回示权威记录（等价 Resolve），不伪造 verified。
"""
from __future__ import annotations
import argparse, sys
from engine_states import CITATION_MANUAL_NEEDED, CITATION_NOT_FOUND
from citations import CiteError, fetch_metadata, format_citation
from cli_io import dumps
STYLES = ("gbt7714", "gbt7714n", "apa", "bibtex")
DEFAULT_STYLE = "gbt7714"
def _expected_from_args(args) -> dict:
    exp: dict = {}
    if args.expected_title: exp["title"] = args.expected_title
    if args.expected_authors: exp["authors"] = [a.strip() for a in args.expected_authors.split(";") if a.strip()]
    if args.expected_year: exp["year"] = args.expected_year
    if args.expected_journal: exp["journal"] = args.expected_journal
    return exp
def _authors_display(authors) -> list[str]:
    out = []
    for a in authors or []:
        if isinstance(a, dict):
            out.append(" ".join(p for p in (a.get("given") or "", a.get("family") or "") if p).strip())
        else:
            out.append(str(a))
    return out
def _run(dois: list[str], style: str, as_json: bool, args=None) -> int:
    failed = False
    used_keys: set[str] = set()  # bibtex 批内键去重：同一批输出不撞键
    results: list[dict] = []
    for doi in dois:
        try:
            meta = fetch_metadata(doi); citation = format_citation(meta, style, used_keys=used_keys)
        except CiteError as e:
            failed = True
            if as_json:
                entry = {"doi": doi, "error": str(e)}
                if args is not None and args.check:
                    entry["citation_verdict"] = {"status": CITATION_NOT_FOUND, "fields": {}, "method": "identifier_lookup"}
                results.append(entry)
            else:
                print(f"错误: {doi}: {e}", file=sys.stderr)
            continue
        if as_json:
            entry = {"doi": doi, "style": style, "citation": citation}
            if args is not None and args.check:
                from verdict import verify_record
                expected = _expected_from_args(args)
                actual = {
                    "entity_type": "publication",
                    "title": meta.get("title") or "",
                    "authors": meta.get("authors") or [],
                    "year": meta.get("year") or "",
                    "journal": meta.get("container") or "",
                    "doi": meta.get("doi") or doi,
                }
                verdict = verify_record(expected, actual) if expected else {"status": CITATION_MANUAL_NEEDED, "fields": {}, "method": "identifier_lookup", "note": "未提供期望字段，仅解析未核验"}
                entry["citation_verdict"] = verdict
                entry["record"] = {"title": actual["title"], "authors": _authors_display(actual["authors"]), "year": actual["year"], "journal": actual["journal"], "doi": actual["doi"]}
            results.append(entry)
        else:
            print(citation)
            if args is not None and args.check:
                from verdict import verify_record
                expected = _expected_from_args(args)
                actual = {"entity_type": "publication", "title": meta.get("title") or "", "authors": meta.get("authors") or [], "year": meta.get("year") or "", "journal": meta.get("container") or "", "doi": meta.get("doi") or doi}
                verdict = verify_record(expected, actual) if expected else {"status": CITATION_MANUAL_NEEDED, "fields": {}, "method": "identifier_lookup"}
                print(f"[核验] {verdict['status']} {doi}", file=sys.stderr)
    if as_json: print(dumps(results))
    return 1 if failed else 0
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="argo cite", description="DOI → 引用条目（GB/T 7714 / 顺序编码 / APA / BibTeX）"); ap.add_argument("dois", nargs="+", help="DOI，可多个（空格分隔）")
    ap.add_argument("--style", choices=STYLES, default=DEFAULT_STYLE, help="引用格式（默认 gbt7714）"); ap.add_argument("--json", action="store_true", help="JSON 输出")
    ap.add_argument("--check", action="store_true", help="字段级引用核验：回查权威记录并与期望逐字段比对，输出 citation_verdict 四态（verified/mismatch/not_found/manual_needed）；与 search --verify 的正文抓取无关")
    ap.add_argument("--expected-title", default="", help="期望题名（--check 时比对）"); ap.add_argument("--expected-authors", default="", help="期望作者，分号分隔（如 Smith；多个用 ; 隔开，et al. 不参与比对）")
    ap.add_argument("--expected-year", default="", help="期望年份（四位整数）"); ap.add_argument("--expected-journal", default="", help="期望期刊/venue")
    args = ap.parse_args(argv); return _run(args.dois, args.style, args.json, args)
if __name__ == "__main__": sys.exit(main())
