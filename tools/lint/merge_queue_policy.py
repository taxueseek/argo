#!/usr/bin/env python3
"""merge_queue_policy.py — 并发合入队列（Merge Queue）路径分层判定器。

将一组改动文件确定性地划分为两条合入车道（见 docs/adr/20261229-concurrent-merge-hygiene.md）：
  - solo ：触及核心高耦合模块、安全边界、依赖锁文件或 CI 门禁，必须单走一趟并人工前置确认
  - batch：普通隔离路径（engines/specs/*.yaml、独立测试、独立 ADR 等），可小批量入队（<= 3）

同时检出功能分支误碰「发版聚合文档」（多语 README*.md、docs/CHANGELOG.md），
提前告警以避免多分支在发版前夕互相踩踏聚合文档。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

MAX_BATCH_SIZE = 3

# 核心高耦合路径与安全边界：任一命中即降级为 solo（单走一趟）
SOLO_EXACT_PATHS: frozenset[str] = frozenset({
    "config.yaml",
    "pyproject.toml",
    "uv.lock",
    "package.json",
    "scripts/search_pipeline.py",
    "scripts/route_domains.py",
    "scripts/engine_dispatch.py",
    "scripts/engine_states.py",
    "scripts/content_security.py",
    "scripts/url_safety.py",
    "scripts/recompute.py",
    "scripts/pre-commit",
})

SOLO_PREFIXES: tuple[str, ...] = (
    ".github/workflows/",
)

# 仅在发版或文档同步提交中修改的聚合文档（功能分支误碰极易引发合并冲突）
RELEASE_ONLY_AGGREGATE_DOCS: frozenset[str] = frozenset({
    "README.md",
    "README.zh.md",
    "README.es.md",
    "README.ja.md",
    "README.ko.md",
    "docs/CHANGELOG.md",
})


@dataclass(frozen=True)
class QueueDecision:
    lane: str  # "solo" | "batch"
    max_batch_size: int
    solo_triggers: list[str]
    aggregate_doc_warnings: list[str]
    files_checked: int


def _normalize_path(raw: str) -> str:
    p = raw.strip()
    while p.startswith("./"):
        p = p[2:]
    return p


def classify_paths(paths: list[str]) -> QueueDecision:
    """按路径列表确定性输出合入车道与聚合文档告警。"""
    normalized = sorted({_normalize_path(p) for p in paths if p.strip()})
    solo_triggers = [
        p for p in normalized
        if p in SOLO_EXACT_PATHS or p.startswith(SOLO_PREFIXES)
    ]
    aggregate_warnings = [
        p for p in normalized
        if p in RELEASE_ONLY_AGGREGATE_DOCS
    ]
    if solo_triggers:
        return QueueDecision(
            lane="solo",
            max_batch_size=1,
            solo_triggers=solo_triggers,
            aggregate_doc_warnings=aggregate_warnings,
            files_checked=len(normalized),
        )
    return QueueDecision(
        lane="batch",
        max_batch_size=MAX_BATCH_SIZE,
        solo_triggers=[],
        aggregate_doc_warnings=aggregate_warnings,
        files_checked=len(normalized),
    )


def _git_changed_files(root: Path, base: str | None, staged: bool) -> list[str]:
    if staged:
        cmd = ["git", "-C", str(root), "diff", "--cached", "--name-only"]
    elif base:
        cmd = ["git", "-C", str(root), "diff", "--name-only", f"{base}...HEAD"]
    else:
        cmd = ["git", "-C", str(root), "diff", "--name-only", "HEAD"]
    res = subprocess.run(
        cmd, capture_output=True, text=True, encoding="utf-8", timeout=10, check=True,
    )
    return [ln.strip() for ln in res.stdout.splitlines() if ln.strip()]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="判定 Argo 变更的 Merge Queue 合入车道（solo / batch）")
    parser.add_argument("--staged", action="store_true", help="检查 git 暂存区改动")
    parser.add_argument("--base", default=None, help="对比基准 ref（如 origin/main）")
    parser.add_argument("--json", dest="as_json", action="store_true", help="以 JSON 输出")
    parser.add_argument("paths", nargs="*", help="显式传入待判定路径（优先于 git diff）")
    args = parser.parse_args(argv)

    root = Path(__file__).resolve().parents[2]
    paths = args.paths if args.paths else _git_changed_files(root, args.base, args.staged)
    decision = classify_paths(paths)
    if args.as_json:
        print(json.dumps(asdict(decision), ensure_ascii=False, indent=2))
    else:
        print(
            f"[merge-queue] lane={decision.lane} max_batch={decision.max_batch_size} "
            f"files={decision.files_checked}"
        )
        if decision.solo_triggers:
            print(f"  solo_triggers: {', '.join(decision.solo_triggers)}")
        if decision.aggregate_doc_warnings:
            print(
                f"  aggregate_doc_warnings (建议收口到发版 PR): "
                f"{', '.join(decision.aggregate_doc_warnings)}"
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
