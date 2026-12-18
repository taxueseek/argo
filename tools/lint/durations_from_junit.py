#!/usr/bin/env python3
"""durations_from_junit.py — 从 CI 的分片 JUnit 重建 Linux 耗时表 tests/.test_durations。

为什么存在：pytest-split 按耗时表把全量用例切成连续的几段，表不准切段点就偏。切片依据
不可移植——5bd13d8d 记录过 macOS 实测的表让 Linux 四片差 2.1 倍；2026-12-17 整表在
macOS 上串行重灌后，CI 四片实测 95/131/61/224s（3.67 倍）。所以 CI 用的表只能来自 CI
自己的逐条实测（四份 junit-N 产物），本机的表另存 tests/.test_durations.darwin。

对映规则：节点 ID `tests/test_x.py::TestY::test_z[p]` ↔ JUnit 的
`classname="tests.test_x.TestY"` + `name="test_z[p]"`。
JUnit 里没有的用例（那次 CI 之后新增的）沿用 `--fallback` 表里的值，没有就不写
（pytest-split 按平均耗时估）；已删用例的条目不保留。

用法：
  python3 tools/lint/durations_from_junit.py --junit-dir <含 junit-N/junit-N.xml 的目录> [--out tests/.test_durations]
  加 --dry-run 只打印对映统计与预测分片负载，不落盘。
"""
from __future__ import annotations

import argparse
import json
import pathlib
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import Counter

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
DEFAULT_OUT = ROOT / "tests" / ".test_durations"


def node_key(nodeid: str) -> str:
    """节点 ID → JUnit 的 `classname.name` 形态。"""
    file_part, rest = nodeid.split("::", 1)
    dotted = file_part[:-3].replace("/", ".") if file_part.endswith(".py") else file_part.replace("/", ".")
    return dotted + "." + rest.replace("::", ".")


def load_junit(junit_dir: pathlib.Path, splits: int) -> dict[str, float]:
    """四份 JUnit 的逐条耗时；同一用例出现多次取最大值（重跑取真实成本）。"""
    times: dict[str, float] = {}
    for g in range(1, splits + 1):
        path = junit_dir / f"junit-{g}" / f"junit-{g}.xml"
        if not path.is_file():
            raise SystemExit(f"[durations] 缺 {path}——先 gh run download <run-id> -n junit-1 … -n junit-{splits}")
        for tc in ET.parse(path).getroot().iter("testcase"):
            classname, name = tc.get("classname") or "", tc.get("name") or ""
            if not classname:  # 收集阶段的占位条目（整文件跳过时出现）
                continue
            key = f"{classname}.{name}"
            times[key] = max(times.get(key, 0.0), float(tc.get("time", 0) or 0))
    return times


def build_table(nodeids: list[str], linux: dict[str, float], fallback: dict[str, float]) -> tuple[dict[str, float], Counter]:
    table: dict[str, float] = {}
    stats: Counter = Counter()
    for nid in nodeids:
        key = node_key(nid)
        if key in linux:
            table[nid] = linux[key]; stats["junit"] += 1
        elif nid in fallback:
            table[nid] = fallback[nid]; stats["fallback"] += 1
        else:
            stats["no_data"] += 1
    return table, stats


def predict_groups(nodeids: list[str], table: dict[str, float], splits: int) -> list[float]:
    """按 pytest-split 0.11 的 duration_based_chunks 预测：收集顺序累计，达到总量/片数即换段。"""
    per = sum(table.get(n, 0.0) for n in nodeids) / splits
    sums, idx = [0.0] * splits, 0
    for n in nodeids:
        if sums[idx] >= per and idx < splits - 1:
            idx += 1
        sums[idx] += table.get(n, 0.0)
    return sums


def collect_nodeids(python: str) -> list[str]:
    run = subprocess.run([python, "-m", "pytest", "--collect-only", "-q", "-o", "addopts=", "-p", "no:cacheprovider", "tests"],
                         cwd=ROOT, capture_output=True, text=True,
                         encoding="utf-8", errors="replace", check=True)
    return [ln.strip() for ln in run.stdout.splitlines() if ln.startswith("tests/") and "::" in ln]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="从 CI 分片 JUnit 重建 Linux 耗时表")
    ap.add_argument("--junit-dir", required=True)
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--fallback", default=str(DEFAULT_OUT), help="JUnit 里没有的用例沿用这张表")
    ap.add_argument("--splits", type=int, default=4)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    nodeids = collect_nodeids(sys.executable)
    if len(nodeids) != len(set(nodeids)):
        raise SystemExit("[durations] 收集到重复节点 ID，拒绝重建")
    linux = load_junit(pathlib.Path(args.junit_dir), args.splits)
    fallback_path = pathlib.Path(args.fallback)
    fallback = json.loads(fallback_path.read_text(encoding="utf-8")) if fallback_path.is_file() else {}
    table, stats = build_table(nodeids, linux, fallback)
    sums = predict_groups(nodeids, table, args.splits)
    dropped = sum(1 for nid in fallback if nid not in table)  # fallback 表里已不在收集集合内的条目
    print(f"collected={len(nodeids)} junit={stats['junit']} fallback={stats['fallback']} no_data={stats['no_data']} "
          f"dropped_stale={dropped}")
    print("predicted shard seconds: " + "/".join(f"{s:.1f}" for s in sums) + f"  max/min={max(sums) / min(sums):.2f}")
    if args.dry_run:
        return 0
    out = pathlib.Path(args.out)
    out.write_text(json.dumps(dict(sorted(table.items())), indent=4, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"written {out} ({len(table)} entries)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
