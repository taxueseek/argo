#!/usr/bin/env python3
"""漂移门判定：把夜间「重录 vs 滚动基线」的比较结果变成退出码。"""
from __future__ import annotations
import argparse, json, sys
from pathlib import Path
from typing import Any
KEPT_SLACK = 1          # 允许少 1 条（工具源单条抖动很常见）
BYTES_GROWTH = 1.2      # 体积信息项：超过基线 20% 打一行，不判失败
def _load(path: Path) -> dict[str, Any]: doc = json.loads(path.read_text(encoding="utf-8")); return doc.get("report", doc)
def violations(base: dict[str, Any], cur: dict[str, Any]) -> list[str]:
    by_id = {c.get("id"): c for c in (base.get("cases") or [])}
    cur_ids = {c.get("id") for c in (cur.get("cases") or [])}
    out: list[str] = []
    for case in cur.get("cases") or []:
        cid = case.get("id"); kept = case.get("kept", 0)
        if kept == 0:
            out.append(f"{cid}: 零结果——交付层死了（源挂/解析坏），这不是查询没人问")
            continue
        old = by_id.get(cid)
        if old and kept < old.get("kept", 0) - KEPT_SLACK: out.append(f"{cid}: 结果 {kept} 条，基线 {old.get('kept', 0)} 条")
    for cid in by_id:
        if cid and cid not in cur_ids: out.append(f"{cid}: 本次报告里没有这条（查询集被改了，还是录制失败？）")
    return out
def drift_notes(base: dict[str, Any], cur: dict[str, Any]) -> list[str]:
    """信息项：写进日志供人对照，不参与退出码。"""
    by_id = {c.get("id"): c for c in (base.get("cases") or [])}
    notes: list[str] = []
    for case in cur.get("cases") or []:
        old_bytes = (by_id.get(case.get("id")) or {}).get("bytes", 0); new_bytes = case.get("bytes", 0)
        if old_bytes and new_bytes > old_bytes * BYTES_GROWTH:
            pct = round((new_bytes - old_bytes) / old_bytes * 100)
            notes.append(f"{case.get('id')}: 输出 {new_bytes}B，基线 {old_bytes}B" f"（+{pct}%）——网页常态漂移，仅记录")
    return notes
def main() -> int:
    ap = argparse.ArgumentParser(description="夜间漂移阈值判定（只判结构回归）"); ap.add_argument("--baseline", required=True); ap.add_argument("--current", required=True); args = ap.parse_args()
    try:
        base = _load(Path(args.baseline)); cur = _load(Path(args.current))
    except (OSError, json.JSONDecodeError) as e:
        print(f"读不到报告：{type(e).__name__}: {e}", file=sys.stderr)
        return 2
    for note in drift_notes(base, cur): print(f"信息项：{note}")
    bad = violations(base, cur)
    if bad: print("\n".join(bad), file=sys.stderr); return 1
    print(f"通过：{len(cur.get('cases') or [])} 条，漏录 " f"{cur.get('total_missing', 0)} 个引擎（信息项，不算回归）"); return 0
if __name__ == "__main__": sys.exit(main())
