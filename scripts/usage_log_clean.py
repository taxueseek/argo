#!/usr/bin/env python3
"""usage_log_clean — 生产使用日志的夹具污染隔离（维护工具，隔离不删除）。"""
from __future__ import annotations
import argparse, json, sys, time
from collections import Counter
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from engines import available_engines  # noqa: E402
from usage_log import usage_log_dir  # noqa: E402
import argo_paths  # noqa: E402
_ALIAS_KEEP = frozenset({"openlibrary", "bing"})
_STREAM = "query"
def _fixture_engines(used: list) -> list[str]: return [e for e in used if e not in _ALIAS_KEEP and e not in _CANON]
_CANON = frozenset(available_engines())
def _clean(path: Path, apply: bool) -> dict:
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    kept: list[str] = []
    quarantine: list[str] = []
    bad_names: Counter = Counter()
    for line in lines:
        if not line.strip(): continue
        try:
            used = json.loads(line).get("engines_used") or []
        except json.JSONDecodeError:
            kept.append(line)  # 读不动的行不是隔离对象，原样保留
            continue
        bad = _fixture_engines(used)
        if bad: bad_names.update(bad); quarantine.append(line)
        else:
            kept.append(line)
    report = {"stream": _STREAM, "path": str(path), "total": len(kept) + len(quarantine), "kept": len(kept), "quarantined": len(quarantine), "fixture_engines": dict(bad_names.most_common()), "applied": False}
    if apply and quarantine:
        try:
            current = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            current = lines
        appended = current[len(lines):] if len(current) > len(lines) else []
        kept = kept + [ln for ln in appended if ln.strip()]; stamp = time.strftime("%Y%m%d-%H%M%S"); q_path = path.with_name(f"{path.name}.quarantine-{stamp}"); argo_paths.atomic_write_text(q_path, "\n".join(quarantine) + "\n")
        argo_paths.atomic_write_text(path, "\n".join(kept) + "\n"); report["applied"] = True; report["quarantine_path"] = str(q_path); report["appended_kept"] = len(appended)
    return report
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="使用日志夹具污染隔离（维护工具）"); ap.add_argument("--apply", action="store_true", help="实际执行隔离；默认干跑只报告")
    args = ap.parse_args(argv); path = usage_log_dir() / f"{_STREAM}.jsonl"; print(json.dumps(_clean(path, apply=args.apply), ensure_ascii=False)); return 0
if __name__ == "__main__": sys.exit(main())
