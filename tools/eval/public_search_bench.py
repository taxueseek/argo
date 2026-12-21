#!/usr/bin/env python3
"""public_search_bench.py — 公开搜索评测集离线/实网验证器（SimpleQA Verified + Chinese-SimpleQA）。

设计原则：
- 零 LLM 评审成本：确定性计算 canonical URL 命中率（gold_hit@K / gold_mrr）与
  答案词面命中代理（answer_in_snippet@K / answer_mrr，明确标注为词面代理而非 LLM judge）。
- 防泄漏守卫：排除评测集镜像站（huggingface.co/datasets、相关 GitHub 题库仓等），
  避免把「搜到题库本身」误计为命中。
- 诚实口径：统计 outcome（ok/empty/partial/error）与延迟分位（p50/p95/mean），
  并默认把下载的公开数据缓存在 ~/.cache/argo-eval/，不污染 git 仓库。

用法：
  python3 tools/eval/public_search_bench.py --dataset simpleqa-verified --limit 15 --mode auto
  python3 tools/eval/public_search_bench.py --dataset chinese-simpleqa --limit 15 --mode auto
  python3 tools/eval/public_search_bench.py --fixture path/to/sample.jsonl --json
"""
from __future__ import annotations

import argparse
import json
import math
import statistics
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from cli_io import dumps  # noqa: E402
from engine_env import build_child_env  # noqa: E402

DATASETS: dict[str, dict[str, str]] = {
    "simpleqa-verified": {
        "url": "https://huggingface.co/datasets/desearch/desearch-search-evals/resolve/main/search/runs/simpleqa-verified/questions.jsonl",
        "filename": "simpleqa_verified_questions.jsonl",
        "scoreboard_url": "https://huggingface.co/datasets/desearch/desearch-search-evals/resolve/main/search/runs/simpleqa-verified/scoreboard.json",
        "lang": "en",
    },
    "chinese-simpleqa": {
        "url": "https://huggingface.co/datasets/OpenStellarTeam/Chinese-SimpleQA/resolve/main/chinese_simpleqa.jsonl",
        "filename": "chinese_simpleqa.jsonl",
        "lang": "zh",
    },
}

LEAK_PREFIXES = (
    "huggingface.co/datasets/desearch/desearch-search-evals",
    "huggingface.co/datasets/openstellarteam/chinese-simpleqa",
    "github.com/desearch-ai/desearch-search-evals",
    "github.com/openstellarteam/chinesesimpleqa",
    "github.com/livingfuturelab/chinesesimpleqa",
    "github.com/palin2018/browsecomp-zh",
    "huggingface.co/datasets/palin2018/browsecomp-zh",
)

_TRACKING_PARAMS = frozenset({
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "fbclid", "gclid", "ref", "source",
})

KS = (1, 3, 5, 10)


def canonicalize_url(raw: str) -> str:
    """规范化 URL 以便公平比对 reference_urls（去协议、www.、尾斜杠、fragment、跟踪参数）。"""
    text = (raw or "").strip()
    if not text:
        return ""
    # 去 fragment（含 Chrome Text Fragment #:~:text=...）
    parsed = urllib.parse.urlsplit(text)
    if not parsed.netloc:
        return text.rstrip("/").lower()
    host = parsed.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    path = urllib.parse.unquote(parsed.path).rstrip("/")
    query_pairs = [
        (k, v)
        for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in _TRACKING_PARAMS
    ]
    query_pairs.sort()
    query = urllib.parse.urlencode(query_pairs)
    return f"{host}{path}" + (f"?{query}" if query else "")


def is_leak_url(raw: str) -> bool:
    """判定 URL 是否指向评测集镜像/答案库（命中则剔除，不计入有效检索）。"""
    canon = canonicalize_url(raw).lower()
    return any(canon.startswith(p) for p in LEAK_PREFIXES)


def normalize_text(text: str) -> str:
    """轻量文本归一化，用于词面答案命中代理。"""
    s = (text or "").lower().strip()
    return " ".join(s.split())


def answer_matches_text(answer: str, text: str) -> bool:
    """判断标准答案（或其括号前主形态）是否作为子串出现在候选标题+摘要中。"""
    ans = normalize_text(answer)
    hay = normalize_text(text)
    if not ans or not hay:
        return False
    if ans in hay:
        return True
    # 兼容 "tramp steamer (or collier)" 这类带括注答案
    if "(" in ans:
        primary = normalize_text(ans.split("(", 1)[0])
        if len(primary) >= 2 and primary in hay:
            return True
    return False


def load_jsonl_items(path: Path, limit: int | None = None) -> list[dict[str, Any]]:
    """读取并统一 schema 为 {id, question, answer, reference_urls}。"""
    items: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as fh:
        for idx, line in enumerate(fh):
            s = line.strip()
            if not s:
                continue
            row = json.loads(s)
            ref_urls = row.get("reference_urls")
            if ref_urls is None:
                ref_urls = row.get("urls") or []
            if isinstance(ref_urls, str):
                ref_urls = [ref_urls]
            items.append({
                "id": str(row.get("id") or f"row-{idx}"),
                "question": str(row.get("question") or "").strip(),
                "answer": str(row.get("answer") or "").strip(),
                "reference_urls": [str(u).strip() for u in ref_urls if str(u).strip()],
                "category": str(row.get("primary_category") or row.get("benchmark") or ""),
            })
            if limit is not None and len(items) >= limit:
                break
    return items


def fetch_dataset_file(dataset_name: str, cache_dir: Path | None = None) -> Path:
    """下载并缓存官方公开评测集 JSONL。"""
    if dataset_name not in DATASETS:
        raise ValueError(f"未知评测集: {dataset_name}（可选: {', '.join(DATASETS)}）")
    meta = DATASETS[dataset_name]
    base = cache_dir if cache_dir is not None else (Path.home() / ".cache" / "argo-eval")
    base.mkdir(parents=True, exist_ok=True)
    target = base / meta["filename"]
    if target.exists() and target.stat().st_size > 0:
        return target
    req = urllib.request.Request(meta["url"], headers={"User-Agent": "argo-public-search-bench"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = resp.read()
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(target)
    return target


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    k = (len(ordered) - 1) * (pct / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return float(ordered[int(k)])
    return float(ordered[f] * (c - k) + ordered[c] * (k - f))


def default_argo_runner(query: str, mode: str, n: int, timeout_s: float) -> dict[str, Any]:
    """调用本机 argo search --json 并计时（最小隔离环境）。"""
    cmd = [
        str(ROOT / "bin" / "argo"),
        "search",
        query,
        "--json",
        "-n",
        str(n),
        "--mode",
        mode,
    ]
    env = build_child_env("public_bench", extra_env={"PYTHONIOENCODING": "utf-8", "ARGO_NO_CACHE": "1"})
    t0 = time.monotonic()
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=timeout_s,
            env=env,
        )
        elapsed_ms = round((time.monotonic() - t0) * 1000.0, 1)
        if proc.returncode != 0:
            return {
                "outcome": "error",
                "elapsed_ms": elapsed_ms,
                "results": [],
                "error": (proc.stderr or proc.stdout).strip()[-300:],
            }
        payload = json.loads(proc.stdout)
        return {
            "outcome": str(payload.get("outcome") or "ok"),
            "elapsed_ms": elapsed_ms,
            "results": payload.get("results") or [],
            "engines_used": payload.get("engines_used") or [],
        }
    except (subprocess.TimeoutExpired, OSError, json.JSONDecodeError) as e:
        return {
            "outcome": "error",
            "elapsed_ms": round((time.monotonic() - t0) * 1000.0, 1),
            "results": [],
            "error": str(e),
        }


def score_single_item(item: dict[str, Any], resp: dict[str, Any]) -> dict[str, Any]:
    """对单题检索结果计算防泄漏后的 gold URL 命中与词面答案命中。"""
    gold_urls = {canonicalize_url(u) for u in item.get("reference_urls") or [] if canonicalize_url(u)}
    raw_results = resp.get("results") or []
    clean_results: list[dict[str, Any]] = []
    leaks_dropped = 0
    for r in raw_results:
        url = str(r.get("url") or "")
        if is_leak_url(url):
            leaks_dropped += 1
            continue
        clean_results.append(r)

    gold_rank: int | None = None
    answer_rank: int | None = None
    answer = str(item.get("answer") or "")
    for idx, r in enumerate(clean_results, start=1):
        url_c = canonicalize_url(str(r.get("url") or ""))
        if gold_rank is None and url_c and url_c in gold_urls:
            gold_rank = idx
        if answer_rank is None:
            hay = f"{r.get('title') or ''} {r.get('snippet') or ''}"
            if answer_matches_text(answer, hay):
                answer_rank = idx

    return {
        "id": item["id"],
        "outcome": str(resp.get("outcome") or "unknown"),
        "elapsed_ms": float(resp.get("elapsed_ms") or 0.0),
        "result_count": len(clean_results),
        "leaks_dropped": leaks_dropped,
        "gold_rank": gold_rank,
        "answer_rank": answer_rank,
        "engines_used": resp.get("engines_used") or [],
        "error": resp.get("error"),
    }


def evaluate_items(
    items: list[dict[str, Any]],
    runner: Callable[[str, str, int, float], dict[str, Any]],
    *,
    dataset: str,
    mode: str = "auto",
    n: int = 10,
    timeout_s: float = 45.0,
) -> dict[str, Any]:
    """批量运行并聚合评测指标。"""
    rows: list[dict[str, Any]] = []
    for item in items:
        resp = runner(item["question"], mode, n, timeout_s)
        rows.append(score_single_item(item, resp))

    total = len(rows)
    outcome_counts: dict[str, int] = {}
    latencies: list[float] = []
    leaks_total = 0
    for r in rows:
        oc = r["outcome"]
        outcome_counts[oc] = outcome_counts.get(oc, 0) + 1
        latencies.append(r["elapsed_ms"])
        leaks_total += r["leaks_dropped"]

    def _hit_at(field: str, k: int) -> float:
        if total == 0:
            return 0.0
        return round(sum(1 for r in rows if r[field] is not None and r[field] <= k) / total, 4)

    def _mrr(field: str) -> float:
        if total == 0:
            return 0.0
        return round(sum((1.0 / r[field]) if r[field] is not None else 0.0 for r in rows) / total, 4)

    metrics = {
        "gold_hit_at": {str(k): _hit_at("gold_rank", k) for k in KS},
        "gold_mrr": _mrr("gold_rank"),
        "answer_in_snippet_at": {str(k): _hit_at("answer_rank", k) for k in KS},
        "answer_in_snippet_mrr": _mrr("answer_rank"),
    }
    return {
        "dataset": dataset,
        "mode": mode,
        "n_requested": n,
        "total": total,
        "leaks_dropped": leaks_total,
        "outcome_counts": outcome_counts,
        "latency_ms": {
            "p50": round(_percentile(latencies, 50), 1),
            "p95": round(_percentile(latencies, 95), 1),
            "mean": round(statistics.mean(latencies), 1) if latencies else 0.0,
        },
        "metrics": metrics,
        "note": "answer_in_snippet_at 为词面子串命中代理，不等同于 LLM judge；gold_hit_at 为规范化参考 URL 精确匹配。",
        "items": rows,
    }


def _print_summary(report: dict[str, Any]) -> None:
    m = report["metrics"]
    lat = report["latency_ms"]
    print(f"评测集: {report['dataset']} | mode={report['mode']} | N={report['total']} | 剔除泄漏={report['leaks_dropped']}")
    print(f"  outcome:   {report['outcome_counts']}")
    print(f"  latency:   p50={lat['p50']} ms | p95={lat['p95']} ms | mean={lat['mean']} ms")
    g = m["gold_hit_at"]
    a = m["answer_in_snippet_at"]
    print(f"  gold_hit:  @1={g['1']:.3f} | @3={g['3']:.3f} | @5={g['5']:.3f} | @10={g['10']:.3f} | MRR={m['gold_mrr']:.3f}")
    print(f"  ans_snip*: @1={a['1']:.3f} | @3={a['3']:.3f} | @5={a['5']:.3f} | @10={a['10']:.3f} | MRR={m['answer_in_snippet_mrr']:.3f}")
    print(f"  *口径: {report['note']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Argo 公开搜索评测集验证器")
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument("--dataset", choices=sorted(DATASETS), help="官方公开评测集名称")
    src.add_argument("--fixture", type=Path, help="本地 JSONL 样本文件")
    parser.add_argument("--limit", type=int, default=15, help="评测题数（默认 15）")
    parser.add_argument("--mode", default="auto", choices=("fast", "auto", "deep", "budget"), help="argo search 模式")
    parser.add_argument("-n", type=int, default=10, help="每题返回条数（默认 10）")
    parser.add_argument("--timeout", type=float, default=45.0, help="单题超时秒数")
    parser.add_argument("--out", type=Path, help="将完整 JSON 报告写入该文件")
    parser.add_argument("--json", action="store_true", help="stdout 输出紧凑 JSON")
    args = parser.parse_args(argv)

    if args.fixture is not None:
        path = args.fixture
        dataset_label = f"fixture:{path.name}"
    else:
        path = fetch_dataset_file(args.dataset)
        dataset_label = args.dataset

    items = load_jsonl_items(path, limit=args.limit)
    report = evaluate_items(
        items,
        default_argo_runner,
        dataset=dataset_label,
        mode=args.mode,
        n=args.n,
        timeout_s=args.timeout,
    )
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.json:
        print(dumps(report))
    else:
        _print_summary(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
