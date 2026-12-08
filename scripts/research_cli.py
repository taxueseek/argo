#!/usr/bin/env python3
"""research_cli.py — 深度研究 CLI（从 research.py 拆出，压文件规模）。"""
from __future__ import annotations
import argparse, json, sys
from typing import Any
from cli_io import dumps, ensure_utf8_stdio
def _load_work_packages(raw: str | None) -> Any:
    if not raw: return None
    text = raw.strip()
    if text.startswith("[") or text.startswith("{"): return text
    with open(text, encoding="utf-8") as fh: return fh.read()
def main() -> None:
    ensure_utf8_stdio()  # 入口第一件事：钉住 stdout/stderr 编码（见 cli_io）
    parser = argparse.ArgumentParser(description="深度研究取证"); parser.add_argument("query", nargs="?", default=None, help="研究查询（--topic help 时可省略）"); parser.add_argument("--sub-queries", type=int, default=None, help="扩词数量（有工作包时忽略）")
    parser.add_argument("-n", "--max-results", type=int, default=None, help="每个子查询最大结果数"); parser.add_argument("--timeout", type=int, default=15, help="超时秒数")
    parser.add_argument("--depth", choices=["fast", "balanced", "deep"], default=None); parser.add_argument("--mode", choices=["fast", "auto", "deep", "budget", "social-sentiment"], default="auto")
    parser.add_argument("--budget", type=int, default=None, help="子查询工具调用上限"); parser.add_argument("--route-strategy", choices=["local_first", "cost_aware", "full"], default=None)
    parser.add_argument("--work-packages", default=None, help="工作包 JSON 文件路径或内联 JSON 数组；有则跳过扩词、按 depends_on 分阶段"); parser.add_argument("--broaden", action="store_true", help="第一轮来源不足 15 个时自动追加英文/学术方向补充搜索")
    parser.add_argument("--adaptive-hop", action="store_true", help="从首轮高置信证据中激活桥接词并执行第 2 跳补充检索（零外部模型依赖）"); parser.add_argument("--platforms", type=str, default=None, help="社交平台，逗号分隔")
    parser.add_argument("--topic", type=str, default=None, help="选题类型。--topic help 列出全部"); parser.add_argument("--no-auto-topic", action="store_true"); parser.add_argument("--json", action="store_true")
    parser.add_argument("--pointer-only", action="store_true", help="将完整 dossier 落盘并仅向 stdout 返回极简指针 JSON（省主会话上下文）"); parser.add_argument("--straggler-grace", type=float, default=5.0, help="子查询达 75%% 法定人数后对滞后项的宽限秒数（默认 5.0，0 禁用）")
    parser.add_argument("--no-archive", action="store_true"); parser.add_argument("--archive-dir", type=str, default=None); parser.add_argument("--archive-tag", default=None); parser.add_argument("--archive-note", default=None)
    parser.add_argument("--auto-note", action="store_true", help="研究完成后自动生成研究笔记骨架并入库索引（打通 argo note）"); parser.add_argument("--verify", nargs="?", const=3, type=int, default=None, metavar="TOP_K")
    parser.add_argument("--deep-read", action="store_true", help="对 top 3-5 结果 fetch 全文摘要写入 fulltext_excerpts"); parser.add_argument("--allow-recompute", action="store_true", help="授权执行工作包 recompute 计算脚本（默认拒绝：没明确授权就不执行）")
    parser.add_argument("--search-archive", metavar="主题词", help="检索已有研究/搜索归档（成果复用）：按主题词列出历史 run"); parser.add_argument("--archive-since", default=None, help="归档检索起始日期"); parser.add_argument("--archive-until", default=None, help="归档检索截止日期")
    parser.add_argument("--include-notes", action="store_true", help="归档检索时并入研究笔记索引（research-index.jsonl），" "让上次得到的结论也能被搜到"); args = parser.parse_args(); do_archive = (not args.no_archive) or bool(args.pointer_only)
    if args.search_archive:
        try:
            from archive_run import search_archive
            hits = search_archive(args.search_archive, since=args.archive_since, until=args.archive_until, include_notes=args.include_notes)
        except Exception as e:
            print(f"[search-archive] {type(e).__name__}: {e}")
            return
        if not hits: print(f"未找到归档命中：{args.search_archive}" f"（根目录见 archive_run.resolve_archive_root；" "先跑带 --archive 的研究/搜索生成索引）"); return
        print(f"归档命中 {len(hits)} 条（主题：{args.search_archive}）\n")
        for h in hits: print(f"[{h['run_id']}] {h['packed_at']}_{h['query']}"); print(f"    tag={h['tag']} source={h['source']} " f"counts={h['counts']}"); print(f"    → {h['run_dir']}")
        return
    from research import (deep_research, social_sentiment_research, _print_social_report)
    profile_obj: dict[str, Any] | None = None
    profile_applied = None; profile_key = None
    try:
        from topic_research_profiles import (get_profile, list_profiles, detect_topic_from_query, list_triggers)
    except ImportError:
        get_profile = list_profiles = detect_topic_from_query = list_triggers = None  # type: ignore
    if args.topic and str(args.topic).lower() in ("help", "list", "--help"):
        if list_profiles:
            print("可用选题类型（--topic）：")
            print(f"  {'键名':15s} {'名称':14s} {'深度':8s} {'领域':10s} {'引擎':36s}")
            print(f"  {'-'*15} {'-'*14} {'-'*8} {'-'*10} {'-'*36}")
            for p in list_profiles():
                engines = ", ".join(p["engines"][:3])
                print(f"  {p['key']:15s} {p['name']:14s} {p['depth']:8s} " f"{p.get('discipline', ''):10s} {engines}")
            print()
            if list_triggers:
                trig = list_triggers()
                print("深度研究触发词（示例）：", "、".join(trig["deep_research_triggers"][:8]), "…")
                print("主斜杠：", trig.get("main_slash") or "/argo"); print("子技能斜杠：", " ".join(trig.get("slash_commands") or []))
                print("深度研究斜杠：", " ".join(trig.get("research_slash_commands") or [])[:120])
            print(); print("示例："); print("  python3 research.py \"Claude Opus 5\" --topic ai")
            print("  python3 research.py \"固态电池\" --work-packages '[{\"id\":\"d\",\"question\":\"定义\"}]'")
        sys.exit(0)
    if not args.query: parser.error("需要研究查询；或使用 --topic help 查看选题与触发词")
    if args.topic and get_profile and list_profiles:
        profile_obj = get_profile(args.topic)
        if not profile_obj:
            available = ", ".join(p["key"] for p in list_profiles())
            print(f"⚠️  未知选题类型 '{args.topic}'。可用: {available}", file=sys.stderr)
            sys.exit(1)
        profile_key = args.topic.strip().lower()
        from topic_research_profiles import ALIASES
        profile_key = ALIASES.get(args.topic.strip()) or ALIASES.get(profile_key) or profile_key
    elif not args.no_auto_topic and detect_topic_from_query and get_profile:
        auto_key = detect_topic_from_query(args.query)
        if auto_key:
            profile_obj = get_profile(auto_key); profile_key = auto_key
            if profile_obj and not args.json: print(f"  [topic auto] → {auto_key}（{profile_obj['name']}）", file=sys.stderr)
    if profile_obj:
        if args.sub_queries is None: args.sub_queries = int(profile_obj.get("sub_queries") or 4)
        if args.max_results is None: args.max_results = int(profile_obj.get("max_results") or 5)
        if args.depth is None: args.depth = str(profile_obj.get("depth") or "balanced")
        profile_applied = profile_obj["name"]
    if args.sub_queries is None: args.sub_queries = 4
    if args.max_results is None: args.max_results = 5
    if args.depth is None: args.depth = "balanced"
    try:
        work_packages = _load_work_packages(args.work_packages)
    except (OSError, ValueError, json.JSONDecodeError) as e:
        parser.error(f"work-packages 无法解析: {e}")
    if args.mode == "social-sentiment": platforms = [p.strip() for p in args.platforms.split(",")] if args.platforms else None; report = social_sentiment_research(args.query, platforms, args.max_results)
    else:
        report = deep_research(args.query, args.sub_queries, args.max_results, args.timeout, args.depth, args.mode, profile=profile_obj, budget=args.budget, route_strategy=args.route_strategy, work_packages=work_packages, allow_recompute=args.allow_recompute, broaden=args.broaden, straggler_grace_s=args.straggler_grace, adaptive_hop=args.adaptive_hop)
    if profile_applied:
        report["topic_profile"] = profile_applied
        if profile_key: report["topic_profile_key"] = profile_key
    if args.verify and args.deep_read:
        from concurrent.futures import ThreadPoolExecutor
        def _do_verify() -> dict[str, Any] | None:
            try:
                from evidence_loop import verify_results
                targets = []
                for c in report.get("citations") or report.get("sources") or []:
                    if isinstance(c, dict) and c.get("url"): targets.append({"url": c.get("url"), "title": c.get("title") or "", "snippet": c.get("snippet") or ""})
                if not targets:
                    for block in report.get("key_findings") or []:
                        if not isinstance(block, dict): continue
                        top = block.get("top_result") or {}
                        if top.get("url"): targets.append({"url": top.get("url"), "title": top.get("title") or "", "snippet": top.get("snippet") or ""})
                return verify_results(targets[:args.verify], args.query, top_k=args.verify)
            except Exception as e:
                print(f"  [verify error] {type(e).__name__}: {e}", file=sys.stderr); return None
        def _do_deep_read() -> list[dict[str, Any]] | None:
            try:
                from fetch import fetch_pages_parallel
                targets = []
                for c in report.get("citations") or report.get("sources") or []:
                    if isinstance(c, dict) and c.get("url"): targets.append({"url": c.get("url"), "title": c.get("title") or "", "snippet": c.get("snippet") or "", "score": c.get("score", 0)})
                targets.sort(key=lambda x: x.get("score", 0), reverse=True)
                urls = [t["url"] for t in targets[:5]]
                if not urls: return []
                results = fetch_pages_parallel(urls, max_chars=8000, timeout=8, max_workers=5)
                return [{"url": r.get("url", ""), "title": next((t["title"] for t in targets if t["url"] == r.get("url")), ""), "content_excerpt": (r.get("content") or "")[:2000], "length": r.get("length", 0), "success": r.get("success", False)} for r in results]
            except Exception as e:
                print(f"  [deep-read error] {type(e).__name__}: {e}", file=sys.stderr); return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            fv, fd = pool.submit(_do_verify), pool.submit(_do_deep_read)
            v_res, dr_res = fv.result(), fd.result()
        if v_res is not None:
            report["verify"] = v_res
            if not args.json:
                rs = v_res.get("revision_summary") or {}
                print(f"  [verify] 核验 {rs.get('n', 0)} 条，" f"improved={rs.get('improved', 0)} unchanged={rs.get('unchanged', 0)} " f"degraded={rs.get('degraded', 0)} mean_delta={rs.get('mean_delta', 0)}", file=sys.stderr)
        if dr_res is not None:
            report["fulltext_excerpts"] = dr_res
            if not args.json: ok = sum(1 for e in dr_res if e.get("success")); print(f"  [deep-read] fetch {len(dr_res)} 篇，成功 {ok} 篇", file=sys.stderr)
        if v_res is not None or dr_res is not None:
            from research_gates import evaluate_dossier_gates
            report["quality_gate_results"] = evaluate_dossier_gates(report); report["conclusion_cap"] = report["quality_gate_results"]["conclusion_cap"]
    elif args.verify:
        try:
            from evidence_loop import verify_results
            targets = []
            for c in report.get("citations") or report.get("sources") or []:
                if isinstance(c, dict) and c.get("url"): targets.append({"url": c.get("url"), "title": c.get("title") or "", "snippet": c.get("snippet") or ""})
            if not targets:
                for block in report.get("key_findings") or []:
                    if not isinstance(block, dict): continue
                    top = block.get("top_result") or {}
                    if top.get("url"): targets.append({"url": top.get("url"), "title": top.get("title") or "", "snippet": top.get("snippet") or ""})
            v = verify_results(targets[:args.verify], args.query, top_k=args.verify)
            report["verify"] = v
            from research_gates import evaluate_dossier_gates
            report["quality_gate_results"] = evaluate_dossier_gates(report); report["conclusion_cap"] = report["quality_gate_results"]["conclusion_cap"]
            if not args.json:
                rs = v.get("revision_summary") or {}
                print(f"  [verify] 核验 {rs.get('n', 0)} 条，" f"improved={rs.get('improved', 0)} unchanged={rs.get('unchanged', 0)} " f"degraded={rs.get('degraded', 0)} mean_delta={rs.get('mean_delta', 0)}", file=sys.stderr)
        except Exception as e:
            print(f"  [verify error] {type(e).__name__}: {e}", file=sys.stderr)
    elif args.deep_read:
        try:
            from fetch import fetch_pages_parallel
            targets = []
            for c in report.get("citations") or report.get("sources") or []:
                if isinstance(c, dict) and c.get("url"): targets.append({"url": c.get("url"), "title": c.get("title") or "", "snippet": c.get("snippet") or "", "score": c.get("score", 0)})
            targets.sort(key=lambda x: x.get("score", 0), reverse=True)
            urls = [t["url"] for t in targets[:5]]
            if urls:
                results = fetch_pages_parallel(urls, max_chars=8000, timeout=8, max_workers=5); excerpts = []
                for r in results: excerpts.append({"url": r.get("url", ""), "title": next((t["title"] for t in targets if t["url"] == r.get("url")), ""), "content_excerpt": (r.get("content") or "")[:2000], "length": r.get("length", 0), "success": r.get("success", False)})
                report["fulltext_excerpts"] = excerpts
                from research_gates import evaluate_dossier_gates
                report["quality_gate_results"] = evaluate_dossier_gates(report); report["conclusion_cap"] = report["quality_gate_results"]["conclusion_cap"]
                if not args.json: ok = sum(1 for e in excerpts if e.get("success")); print(f"  [deep-read] fetch {len(excerpts)} 篇，成功 {ok} 篇", file=sys.stderr)
        except Exception as e:
            print(f"  [deep-read error] {type(e).__name__}: {e}", file=sys.stderr)
    if do_archive:
        try:
            from archive_run import write_search_archive, resolve_archive_root
            flat_results = []
            for c in report.get("citations") or report.get("sources") or []:
                if isinstance(c, dict) and c.get("url"): flat_results.append({"title": c.get("title") or c.get("url"), "url": c.get("url"), "snippet": c.get("snippet") or "", "source": c.get("source") or c.get("engine") or "research", "score": c.get("score")})
            if not flat_results:
                for block in report.get("key_findings") or []:
                    if not isinstance(block, dict): continue
                    top = block.get("top_result") or {}
                    if top.get("url"): flat_results.append({"title": top.get("title") or top.get("url"), "url": top.get("url"), "snippet": top.get("snippet") or "", "source": top.get("source") or "research"})
            envelope = {
                "query": report.get("query") or args.query,
                "status": "completed",
                "mode": report.get("mode") or args.mode,
                "depth": args.depth,
                "engine": "research",
                "engines": report.get("engines_used") or ["research"],
                "results": flat_results,
                "count": len(flat_results),
                "sources": report.get("sources") or [],
                "citations": report.get("citations") or [],
                "input_kind": "keyword",
                "limitations": ["research archive: dossier; snippets not verified body"],
                "research_meta": {"kind": report.get("kind"), "sub_queries": report.get("sub_queries"), "work_packages": report.get("work_packages"), "gaps": report.get("gaps"), "quality_gate_results": report.get("quality_gate_results"), "topic_profile": report.get("topic_profile"), "key_findings": report.get("key_findings")},
                "errors": report.get("errors") or [],
            }
            root = resolve_archive_root(args.archive_dir) if args.archive_dir else None
            meta = write_search_archive(envelope, root=root, tag=args.archive_tag or "research", note=args.archive_note, source="argo_research"); report["archive"] = meta
            if not args.json: print(f"  [archive] {meta.get('run_id')} → {meta.get('run_dir')}", file=sys.stderr)
            if args.auto_note:
                try:
                    from research_notes import (create_explore_bundle, resolve_root as resolve_note_root, slugify)
                    n_root = resolve_note_root(args.archive_dir)
                    run_ref = f"run:{meta.get('run_id')}" if meta else "无"
                    note_topic = (args.topic or args.query or "").strip() or "research"; bundle = create_explore_bundle(root=n_root, slug=slugify(note_topic), title=note_topic, problem=args.query or note_topic, related=run_ref)
                    report["note"] = {"note": bundle["note"], "index": bundle["index"]}
                    if not args.json: print(f"  [note] {bundle['note']}", file=sys.stderr)
                except Exception as ne:
                    msg = f"{type(ne).__name__}: {ne}"
                    report.setdefault("errors", []).append(f"auto-note: {msg}")
                    print(f"  [note error] {msg}", file=sys.stderr)
        except Exception as e:
            print(f"  [archive error] {type(e).__name__}: {e}", file=sys.stderr)
    if args.pointer_only:
        from pathlib import Path
        import tempfile
        archive_meta = report.get("archive") or {}; run_dir = archive_meta.get("run_dir")
        if run_dir: dossier_dir = Path(run_dir); dossier_dir.mkdir(parents=True, exist_ok=True)
        else:
            dossier_dir = Path(tempfile.mkdtemp(prefix="argo-dossier-"))
        dossier_path = dossier_dir / "dossier.json"; dossier_path.write_text(dumps(report), encoding="utf-8"); gates = report.get("quality_gate_results") or {}
        sub_results = report.get("sub_results") or []; stragglers = sum(1 for sr in sub_results if isinstance(sr, dict) and sr.get("status") == "cancelled_straggler"); top_findings = []
        for block in (report.get("key_findings") or [])[:5]:
            if isinstance(block, dict):
                top = block.get("top_result") or {}
                top_findings.append({"aspect": block.get("aspect") or "", "title": top.get("title") or "", "url": top.get("url") or ""})
        unresolved = list(report.get("gaps") or [])[:8]
        pointer = {
            "kind": "dossier_pointer",
            "delivery_mode": "pointer",
            "query": report.get("query") or args.query,
            "conclusion_cap": report.get("conclusion_cap") or gates.get("conclusion_cap") or "medium",
            "passed": gates.get("passed", True),
            "stats": {"sub_queries": len(sub_results) or len(report.get("sub_queries") or []), "sources": len(report.get("citations") or report.get("sources") or []), "gaps": len(report.get("gaps") or []), "straggler_cutoffs": stragglers, "elapsed_ms": report.get("elapsed_ms", 0)},
            "top_findings": top_findings,
            "unresolved": unresolved,
            "quality_gate_results": gates,
            "dossier_path": str(dossier_path),
            "archive_dir": str(dossier_dir),
        }
        print(dumps(pointer))
    elif args.json: print(dumps(report))
    else:
        if profile_applied: print(f"📋 选题类型：{profile_applied}", file=sys.stderr)
        if report.get("mode") == "social-sentiment": _print_social_report(report)
        else:
            from research_report import print_deep_report
            print_deep_report(report)
if __name__ == "__main__": main()
