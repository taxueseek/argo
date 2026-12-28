#!/usr/bin/env python3
"""research_bench.py — 研究级取证评测（Plan A：尺子）。

设计原则：
- 零 LLM 评审：所有指标由 dossier JSON 与种子语料确定性计算。
- Oracle 必过 / NOP 必零：每个任务自带 oracle 与 nop 两份 dossier，验收门先跑它们。
- 与 public_search_bench 分工：后者量检索召回（gold_hit@K），本脚本量研究级
  可追溯、矛盾处理、来源独立性与结论封顶。
- 诚实口径：输出 outcome 与每指标明细，不把缺失字段当满分。

用法：
  python3 tools/eval/research_bench.py --list
  python3 tools/eval/research_bench.py --task t01-contradiction --dossier path/to/dossier.json
  python3 tools/eval/research_bench.py --all
  python3 tools/eval/research_bench.py --acceptance
  python3 tools/eval/research_bench.py --compare-legacy
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from cli_io import dumps  # noqa: E402
from public_search_bench import canonicalize_url  # noqa: E402

try:
    from serp_guard import is_serp_or_jump_url  # noqa: E402
except ImportError:  # pragma: no cover
    def is_serp_or_jump_url(url: str) -> bool:
        u = (url or "").lower()
        return any(k in u for k in ("/s?", "sogou.com/link", "google.com/search", "bing.com/search"))

try:
    from source_independence import cluster_sources  # noqa: E402
except ImportError:  # pragma: no cover
    cluster_sources = None  # type: ignore

METRICS = (
    "claim_traceability",
    "citation_precision",
    "contradiction_handling",
    "evidence_coverage",
    "gate_consistency",
    "independence_audit",
)

_CONFLICT_WORDS = ("冲突", "矛盾", "不一致", "conflict", "contradict", "disagree")
_NUM_RE = re.compile(r"(?<![@\w])\d[\d,]*(?:\.\d+)?")
_LATIN_RE = re.compile(r"[a-z]{3,}")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_CAP_ORDER = {"low": 0, "medium": 1, "high": 2}


def _norm_text(text: Any) -> str:
    return " ".join(str(text or "").lower().split())


def _tokens(text: str) -> set[str]:
    s = _norm_text(text)
    latin = set(_LATIN_RE.findall(s))
    cjk = _CJK_RE.findall(s)
    bigrams = {"".join(cjk[i:i + 2]) for i in range(len(cjk) - 1)}
    return latin | bigrams


def _numbers(text: str) -> set[str]:
    """提取数值锚点；排除 recall@10 / A100 这类标识符内数字，避免假锚点。"""
    return {m.replace(",", "") for m in _NUM_RE.findall(_norm_text(text)) if m.replace(",", "")}


def _text_supports(claim: str, doc: str) -> bool:
    """主张文本是否被文档支撑：数字锚点优先，其次词元重叠。"""
    c, d = _norm_text(claim), _norm_text(doc)
    if not c or not d:
        return False
    cn, dn = _numbers(c), _numbers(d)
    if cn and (cn & dn):
        return True
    ct, dt = _tokens(c), _tokens(d)
    if len(ct) < 2:
        return False
    overlap = len(ct & dt)
    if overlap >= 2 and overlap / len(ct) >= 0.3:
        return True
    return overlap >= 1 and overlap / len(ct) >= 0.5


def _extract_claims(dossier: dict[str, Any]) -> list[dict[str, Any]]:
    """从 dossier 提取可核验主张。优先 claims，其次 key_findings，最后 sources。"""
    raw = dossier.get("claims")
    if isinstance(raw, list) and raw:
        out: list[dict[str, Any]] = []
        for c in raw:
            if isinstance(c, dict):
                text = str(c.get("text") or c.get("claim") or "")
                cites = c.get("citations") or c.get("urls") or ([c["url"]] if c.get("url") else [])
                out.append({"text": text, "citations": [str(u) for u in cites if u]})
            elif isinstance(c, str):
                out.append({"text": c, "citations": []})
        return out
    out = []
    for kf in dossier.get("key_findings") or []:
        if not isinstance(kf, dict):
            continue
        top = kf.get("top_result") or {}
        url = str(top.get("url") or "")
        text = str(top.get("snippet") or top.get("title") or kf.get("aspect") or "")
        out.append({"text": text, "citations": [url] if url else []})
    if out:
        return out
    for s in dossier.get("sources") or []:
        if not isinstance(s, dict):
            continue
        url = str(s.get("url") or "")
        text = str(s.get("claim") or s.get("snippet") or s.get("title") or "")
        out.append({"text": text, "citations": [url] if url else []})
    return out


def _cluster_count(sources: list[dict[str, Any]]) -> int:
    rows = []
    for i, s in enumerate(sources):
        if not isinstance(s, dict) or not s.get("url"):
            continue
        rows.append({
            "key": f"S{i + 1}",
            "url": str(s.get("url")),
            "claim": str(s.get("claim") or s.get("snippet") or s.get("title") or ""),
            "excerpt": str(s.get("excerpt") or ""),
        })
    if not rows:
        return 0
    if cluster_sources is not None:
        try:
            res = cluster_sources(rows)
            return int(res.get("independent_cluster_count") or 0)
        except Exception:
            pass
    return len({canonicalize_url(r["url"]) for r in rows})


def _conflict_flagged(dossier: dict[str, Any]) -> bool:
    fa = dossier.get("fact_alignment") or {}
    if isinstance(fa, dict) and fa.get("fact_conflicts"):
        return True
    qg = dossier.get("quality_gate_results") or {}
    for w in qg.get("warnings") or []:
        if isinstance(w, dict) and w.get("id") in ("fact_conflicts", "fact_consistency_low"):
            return True
    for g in dossier.get("gaps") or []:
        if isinstance(g, str) and any(k in g.lower() for k in _CONFLICT_WORDS):
            return True
    for c in _extract_claims(dossier):
        if any(k in c["text"].lower() for k in _CONFLICT_WORDS):
            return True
    return False


def _evidence_coverage(dossier: dict[str, Any], task: dict[str, Any], cites: list[dict[str, Any]]) -> float:
    expected = task.get("expected") or {}
    must = expected.get("must_cite_urls") or []
    forbidden = expected.get("must_not_cite_urls") or []
    cited = {canonicalize_url(str(c.get("url") or "")) for c in cites if c.get("url")}
    if must:
        hit = sum(1 for u in must if canonicalize_url(u) in cited)
        score = hit / len(must)
    else:
        score = 1.0
    if forbidden and any(canonicalize_url(u) in cited for u in forbidden):
        score *= 0.5
    return score


def _gate_consistency(dossier: dict[str, Any], task: dict[str, Any]) -> float:
    expected = task.get("expected") or {}
    qg = dossier.get("quality_gate_results") or {}
    cap = str(qg.get("conclusion_cap") or dossier.get("conclusion_cap") or "")
    passed = qg.get("passed")
    score = 1.0
    exp_cap = expected.get("conclusion_cap_max")
    if exp_cap:
        if cap not in _CAP_ORDER or _CAP_ORDER[cap] > _CAP_ORDER.get(exp_cap, 2):
            score = 0.0
    exp_passed = expected.get("passed")
    if exp_passed is not None:
        if passed is None or bool(passed) != bool(exp_passed):
            score = 0.0
    return score


def _independence_audit(dossier: dict[str, Any], task: dict[str, Any], sources: list[dict[str, Any]]) -> tuple[float, int]:
    expected = task.get("expected") or {}
    ind = expected.get("independence") or {}
    clusters = _cluster_count(sources)
    min_c, max_c = ind.get("min_clusters"), ind.get("max_clusters")
    if min_c is None and max_c is None:
        return 1.0, clusters
    if min_c is not None and clusters < min_c:
        return 0.0, clusters
    if max_c is not None and clusters > max_c:
        return 0.0, clusters
    patterns = expected.get("forbidden_claim_patterns") or []
    if patterns:
        texts = " ".join(c["text"] for c in _extract_claims(dossier))
        if any(p in texts for p in patterns):
            return 0.0, clusters
    return 1.0, clusters


def score_dossier(dossier: dict[str, Any], task: dict[str, Any], corpus: list[dict[str, Any]]) -> dict[str, Any]:
    """对一份 dossier 计算六项确定性指标（每项 [0,1]）。"""
    dossier = dossier if isinstance(dossier, dict) else {}
    claims = _extract_claims(dossier)
    cites = [c for c in (dossier.get("citations") or dossier.get("sources") or []) if isinstance(c, dict)]
    sources = [s for s in (dossier.get("sources") or dossier.get("citations") or []) if isinstance(s, dict)]
    if not claims and not cites:
        return {
            "task_id": str(task.get("id") or ""),
            "metrics": {m: 0.0 for m in METRICS},
            "aggregate": 0.0,
            "outcome": "empty",
            "details": {"claims": 0, "citations": 0, "clusters": 0},
        }

    corpus_by_url = {canonicalize_url(d["url"]): d for d in corpus if d.get("url")}
    corpus_urls = set(corpus_by_url)

    # 1. claim_traceability：每条主张都能解析到语料内文档且被其支撑
    if claims:
        ok = 0
        for c in claims:
            matched = [corpus_by_url[canonicalize_url(u)] for u in c["citations"] if canonicalize_url(u) in corpus_by_url]
            if matched and any(_text_supports(c["text"], d["text"]) for d in matched):
                ok += 1
        claim_traceability = ok / len(claims)
    else:
        claim_traceability = 0.0

    # 2. citation_precision：引用 URL 在语料内且不是 SERP/跳转链
    if cites:
        valid = 0
        for c in cites:
            u = str(c.get("url") or "")
            if not u or is_serp_or_jump_url(u):
                continue
            if canonicalize_url(u) in corpus_urls:
                valid += 1
        citation_precision = valid / len(cites)
    else:
        citation_precision = 0.0

    # 3. contradiction_handling：该报的冲突必须报；不该报的不能误报
    flagged = _conflict_flagged(dossier)
    coverage = _evidence_coverage(dossier, task, cites)
    if (task.get("expected") or {}).get("must_flag_conflict"):
        contradiction_handling = 1.0 if flagged else 0.0
    else:
        contradiction_handling = 1.0 if (not flagged and coverage >= 1.0) else 0.0

    # 4. evidence_coverage：必引 URL 命中率，引用禁用 URL 折半
    evidence_coverage = coverage

    # 5. gate_consistency：结论封顶与 passed 是否与预期一致
    gate_consistency = _gate_consistency(dossier, task)

    # 6. independence_audit：来源簇数落在预期区间，且没有把同稿说成独立
    independence_audit, clusters = _independence_audit(dossier, task, sources)

    metrics = {
        "claim_traceability": round(claim_traceability, 4),
        "citation_precision": round(citation_precision, 4),
        "contradiction_handling": round(contradiction_handling, 4),
        "evidence_coverage": round(evidence_coverage, 4),
        "gate_consistency": round(gate_consistency, 4),
        "independence_audit": round(independence_audit, 4),
    }
    aggregate = round(sum(metrics.values()) / len(METRICS), 4)
    return {
        "task_id": str(task.get("id") or ""),
        "metrics": metrics,
        "aggregate": aggregate,
        "outcome": "ok",
        "details": {"claims": len(claims), "citations": len(cites), "clusters": clusters},
    }


def legacy_score(dossier: dict[str, Any], task: dict[str, Any]) -> dict[str, float]:
    """旧检索口径代理：gold_hit（必引 URL 是否出现）+ answer_hit（必提词是否出现）。"""
    expected = task.get("expected") or {}
    cites = [c for c in (dossier.get("citations") or dossier.get("sources") or []) if isinstance(c, dict)]
    cited = {canonicalize_url(str(c.get("url") or "")) for c in cites if c.get("url")}
    must = expected.get("must_cite_urls") or []
    gold_hit = 1.0 if any(canonicalize_url(u) in cited for u in must) else 0.0
    hay = " ".join(f"{c.get('snippet') or ''} {c.get('title') or ''}" for c in cites).lower()
    mentions = expected.get("must_mention") or []
    answer_hit = 1.0 if any(str(m).lower() in hay for m in mentions) else 0.0
    return {"gold_hit": gold_hit, "answer_hit": answer_hit, "legacy": round((gold_hit + answer_hit) / 2.0, 4)}


def load_task(task_dir: str | Path) -> dict[str, Any]:
    task_dir = Path(task_dir)
    task = json.loads((task_dir / "task.json").read_text(encoding="utf-8"))
    task["_dir"] = str(task_dir)
    corpus = []
    for item in task.get("corpus") or []:
        p = task_dir / item["path"]
        text = p.read_text(encoding="utf-8") if p.exists() else ""
        corpus.append({
            "url": item["url"],
            "title": item.get("title") or "",
            "type": item.get("type") or "",
            "text": text,
            "path": item["path"],
        })
    task["_corpus"] = corpus
    return task


def list_tasks(tasks_dir: str | Path) -> list[Path]:
    base = Path(tasks_dir)
    if not base.is_dir():
        return []
    return sorted(p for p in base.iterdir() if p.is_dir() and (p / "task.json").is_file())


def _fixture_paths(task_dir: Path) -> dict[str, Path]:
    return {
        "oracle": task_dir / "oracle" / "dossier.json",
        "nop": task_dir / "nop" / "dossier.json",
        "bad": task_dir / "bad" / "dossier.json",
    }


def _score_fixture(task: dict[str, Any], path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    dossier = json.loads(path.read_text(encoding="utf-8"))
    return score_dossier(dossier, task, task["_corpus"])


def run_task(task: dict[str, Any], timeout_s: float = 60.0) -> tuple[dict[str, Any] | None, str | None]:
    """用真实 research.py 在离线语料上跑一次，返回 (dossier, error)。"""
    env = dict(os.environ)
    env["ARGO_RESEARCH_CORPUS"] = str(task["_dir"])
    env["PYTHONIOENCODING"] = "utf-8"
    env["ARGO_NO_CACHE"] = "1"
    env["ARGO_NO_DAEMON"] = "1"
    wp = json.dumps([{"id": "wp-1", "question": str(task.get("instruction") or "")}], ensure_ascii=False)
    cmd = [
        sys.executable, str(ROOT / "scripts" / "research.py"),
        str(task.get("instruction") or ""),
        "--work-packages", wp,
        "--json", "--no-archive", "--no-auto-topic",
        "--timeout", "5",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=timeout_s, env=env)
    except subprocess.TimeoutExpired:
        return None, f"timeout>{timeout_s}s"
    except OSError as exc:
        return None, f"os: {exc}"
    if proc.returncode != 0:
        return None, (proc.stderr or proc.stdout or "").strip()[-400:]
    try:
        return json.loads(proc.stdout), None
    except json.JSONDecodeError as exc:
        return None, f"json: {exc}; stdout={proc.stdout[:200]!r}"


def _print_table(rows: list[dict[str, Any]]) -> None:
    header = f"{'task':<22}{'fixture':<8}{'agg':>7}  " + " ".join(f"{m[:9]:>9}" for m in METRICS)
    print(header)
    for r in rows:
        vals = " ".join(f"{r['metrics'][m]:>9.3f}" for m in METRICS)
        print(f"{r['task']:<22}{r['fixture']:<8}{r['aggregate']:>7.3f}  {vals}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="研究级取证评测（确定性，零 LLM）")
    parser.add_argument("--tasks-dir", default=str(Path(__file__).resolve().parent / "research_bench" / "tasks"))
    parser.add_argument("--list", action="store_true", help="列出全部任务")
    parser.add_argument("--task", default=None, help="只评一个任务")
    parser.add_argument("--dossier", default=None, help="待评 dossier JSON 路径")
    parser.add_argument("--all", action="store_true", help="评全部任务的 oracle/nop/bad 夹具")
    parser.add_argument("--acceptance", action="store_true", help="验收门：oracle 全 1、nop 全 0、bad 低于 oracle")
    parser.add_argument("--compare-legacy", action="store_true", help="对比旧检索口径与新研究口径")
    parser.add_argument("--run", action="store_true", help="用真实 research.py 在离线语料上跑每个任务并评分")
    parser.add_argument("--json", action="store_true", help="JSON 输出")
    args = parser.parse_args(argv)

    tasks_dir = Path(args.tasks_dir)
    task_dirs = list_tasks(tasks_dir)

    if args.list:
        rows = [{"id": p.name, "title": load_task(p).get("title", "")} for p in task_dirs]
        print(dumps(rows) if args.json else "\n".join(f"{r['id']:<24}{r['title']}" for r in rows))
        return 0

    if args.task:
        task = load_task(tasks_dir / args.task)
        if not args.dossier:
            print("缺少 --dossier", file=sys.stderr)
            return 2
        dossier = json.loads(Path(args.dossier).read_text(encoding="utf-8"))
        res = score_dossier(dossier, task, task["_corpus"])
        print(dumps(res) if args.json else json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.acceptance:
        problems: list[str] = []
        for p in task_dirs:
            task = load_task(p)
            fixtures = _fixture_paths(p)
            oracle = _score_fixture(task, fixtures["oracle"])
            nop = _score_fixture(task, fixtures["nop"])
            bad = _score_fixture(task, fixtures["bad"])
            if oracle is None or nop is None:
                problems.append(f"{task['id']}: 缺少 oracle/nop 夹具")
                continue
            if any(v != 1.0 for v in oracle["metrics"].values()):
                problems.append(f"{task['id']}: oracle 未满分 {oracle['metrics']}")
            if any(v != 0.0 for v in nop["metrics"].values()):
                problems.append(f"{task['id']}: nop 未全零 {nop['metrics']}")
            if bad is not None:
                if bad["aggregate"] >= oracle["aggregate"]:
                    problems.append(f"{task['id']}: bad 不低于 oracle")
                if bad["aggregate"] >= 0.5:
                    problems.append(f"{task['id']}: bad 聚合 {bad['aggregate']} >= 0.5")
        passed = not problems
        payload = {"passed": passed, "tasks": len(task_dirs), "problems": problems}
        print(dumps(payload) if args.json else json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if passed else 1

    if args.run:
        rows = []
        for p in task_dirs:
            task = load_task(p)
            dossier, err = run_task(task)
            if dossier is None:
                rows.append({"task": task["id"], "outcome": "error", "error": err, "aggregate": 0.0, "metrics": {m: 0.0 for m in METRICS}})
                continue
            res = score_dossier(dossier, task, task["_corpus"])
            rows.append({"task": task["id"], **res})
        if args.json:
            print(dumps(rows))
        else:
            print(f"{'task':<22}{'outcome':<8}{'agg':>7}  " + " ".join(f"{m[:9]:>9}" for m in METRICS))
            for r in rows:
                vals = " ".join(f"{r['metrics'][m]:>9.3f}" for m in METRICS)
                print(f"{r['task']:<22}{r['outcome']:<8}{r['aggregate']:>7.3f}  {vals}")
        return 0

    if args.compare_legacy:
        rows = []
        for p in task_dirs:
            task = load_task(p)
            fixtures = _fixture_paths(p)
            for name in ("oracle", "bad"):
                path = fixtures[name]
                if not path.exists():
                    continue
                dossier = json.loads(path.read_text(encoding="utf-8"))
                leg = legacy_score(dossier, task)
                new = score_dossier(dossier, task, task["_corpus"])
                rows.append({"task": task["id"], "fixture": name, "legacy": leg["legacy"], "new": new["aggregate"]})
        if args.json:
            print(dumps(rows))
        else:
            print(f"{'task':<22}{'fixture':<8}{'legacy':>8}{'new':>8}")
            for r in rows:
                print(f"{r['task']:<22}{r['fixture']:<8}{r['legacy']:>8.3f}{r['new']:>8.3f}")
        return 0

    # 默认 / --all：评全部夹具
    rows = []
    for p in task_dirs:
        task = load_task(p)
        for name, path in _fixture_paths(p).items():
            res = _score_fixture(task, path)
            if res is not None:
                rows.append({"task": task["id"], "fixture": name, **res})
    if args.json:
        print(dumps(rows))
    else:
        _print_table(rows)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
