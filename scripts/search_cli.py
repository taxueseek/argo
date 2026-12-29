#!/usr/bin/env python3
"""search_cli.py — 搜索的 CLI 入口（参数解析、人读输出、本地 seek 合并）。"""
from __future__ import annotations
import argparse, json, os, sys, time
from typing import Any
from cli_io import dumps, ensure_utf8_stdio
import engine_states  # 状态词表唯一真源（2026-11-09 收口）
from engine_env import env_flag
from stage_timing import StageTiming
from time_utils import WINDOW_FORMATS_HINT, is_valid_time_window
from search import (available_engines, execute_search, format_text_output, format_timing, super_search, _IMPORTS_DONE, _MODULE_T0, _strip_for_agent)
_TRUE_IMPORT_T0: float | None = None
_TRUE_IMPORTS_DONE: float | None = None
def _resolve_module_timing() -> tuple[float, float]:
    if _TRUE_IMPORT_T0 is not None and _TRUE_IMPORTS_DONE is not None: return _TRUE_IMPORT_T0, _TRUE_IMPORTS_DONE
    main_mod = sys.modules.get("__main__")
    if main_mod is not None:
        t0 = getattr(main_mod, "_MODULE_T0", None); done = getattr(main_mod, "_IMPORTS_DONE", None)
        if isinstance(t0, float) and isinstance(done, float): return t0, done
    return _MODULE_T0, _IMPORTS_DONE
def _auto_verify_k(results: Any, requested: int | None, mode: str) -> int | None:
    """高后果域自动核验：未显式 --verify 时对非 fast/budget 的 fetch_required 结果核验 top 2。

    可用 ARGO_AUTO_VERIFY=0 关闭。只走已有的 verify_results（受 ARGO_VERIFY_BUDGET_S 约束）。
    """
    if requested is not None:
        return None
    raw = str(os.environ.get("ARGO_AUTO_VERIFY", "") or "").strip().lower()
    if raw in ("0", "false", "no", "off", "disable", "disabled"):
        return None
    if str(mode or "").lower() in ("fast", "budget"):
        return None
    if not isinstance(results, dict) or not results.get("fetch_required"):
        return None
    rows = results.get("results") or []
    if not any(isinstance(r, dict) and r.get("url") for r in rows[:2]):
        return None
    return 2


def _window_arg(value: str) -> str:
    if not is_valid_time_window(value): raise argparse.ArgumentTypeError(f"无法解析的时间窗 {value!r}：{WINDOW_FORMATS_HINT}")
    return value
def _as_of_arg(value: str) -> str:
    from time_utils import normalize_as_of
    try:
        return normalize_as_of(value) or ""
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e)) from None
def _max_results_arg(value: str) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise argparse.ArgumentTypeError(f"条数必须是整数，收到 {value!r}") from None
    if n < 0: raise argparse.ArgumentTypeError(f"条数不能为负（收到 {n}）：负数会从尾部截断，返回比不指定时更多的结果")
    return n
def _non_negative_int(value: str) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise argparse.ArgumentTypeError(f"必须是整数，收到 {value!r}") from None
    if n < 0: raise argparse.ArgumentTypeError(f"不能为负（收到 {n}）")
    return n
def _parse_engine_params(values: list[str] | None) -> dict[str, str]:
    """解析可重复的 --engine-param KEY=VALUE；重复键与缺等号直接报错。"""
    out: dict[str, str] = {}
    for raw in values or []:
        if "=" not in raw:
            raise ValueError(f"--engine-param 需要 KEY=VALUE，收到 {raw!r}")
        key, val = raw.split("=", 1); key = key.strip(); val = val.strip()
        if not key: raise ValueError("--engine-param 的 KEY 不能为空")
        if key in out: raise ValueError(f"--engine-param 重复 KEY: {key}")
        out[key] = val
    return out
def _job_auto_eligible(args: Any) -> bool:
    """自动招聘路由前置条件：调用方未显式限定任何搜索面（显式限定一律尊重原行为）。"""
    return (not args.intent and args.engine == "auto" and not args.domain and not args.sub_domain
            and not args.video and not args.local_first and not args.plan_only and not args.as_of
            and not args.academic_deep and not args.include_domains and not args.exclude_domains)


def build_parser() -> argparse.ArgumentParser:
    """构造 CLI 参数解析器。"""
    parser = argparse.ArgumentParser(
        description="Unified Search v2 — 统一搜索 CLI",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例：
  python3 search.py "python async"
  python3 search.py "英伟达财报" --explain --json
  python3 search.py "基金推荐" --mode fast
  python3 search.py "AAPL" --engine anysearch --domain finance --sub_domain finance.us_stock
        """,
    )
    parser.add_argument("query", nargs="?"); parser.add_argument("--engine", "-e", default="auto"); parser.add_argument("--max-results", "-n", type=_max_results_arg, default=5)
    parser.add_argument("--depth", "-d", default="fast", choices=["fast", "balanced", "deep"])
    parser.add_argument("--academic-deep", action="store_true", help="学术多源模式：自动设置 depth=deep + domain=academic，" "禁用 early-stop 让所有学术源参与（arxiv/openalex/" "local_pubmed/core 等），适合深度研究场景")
    parser.add_argument("--no-cache", action="store_true", default=env_flag("ARGO_NO_CACHE", False)); parser.add_argument("--explain", action="store_true"); parser.add_argument("--json", action="store_true", dest="json_output")
    parser.add_argument("--timeout", "-t", type=int)
    parser.add_argument("--list-engines", action="store_true", help="列出引擎；加 --detail 看 env/准入/routable 状态")
    parser.add_argument("--detail", action="store_true", help="与 --list-engines 联用：输出详细状态"); parser.add_argument("--routable-only", action="store_true", help="与 --list-engines 联用：仅可自动路由的引擎")
    parser.add_argument("--all", action="store_true", dest="list_all", help="与 --list-engines --detail 联用：输出全部引擎的" "逐条清单（默认只给分组摘要 + 非可路由项的成因）")
    parser.add_argument("--mode", default="auto", choices=["fast", "auto", "deep", "budget"], help="预算模式: fast=免费优先, auto=成本感知, deep=质量优先, budget=配额控制")
    parser.add_argument("--since", default=None, type=_window_arg, help="发布时间下限（7d / 2026-08-01），下推到支持时间窗的引擎"); parser.add_argument("--until", default=None, type=_window_arg, help="发布时间上限（7d / 2026-08-01），下推到支持时间窗的引擎")
    parser.add_argument("--as-of", default=None, type=_as_of_arg, help="时间点检索（Time Portal）：以该过去时刻的世界状态检索；仅支持声明 supports_as_of 的引擎（如 --engine epochal_time_portal）")
    parser.add_argument("--sort", default="relevance", choices=["relevance", "oldest", "newest"], help="时间排序：relevance=相关度（默认）, oldest=最早在前（溯源）, newest=最新在前")
    parser.add_argument("--video", action="store_true", help="只搜视频源（B 站 + anysearch），并只保留视频结果；" "不带此开关时视频源只按显式意图路由进入 combo")
    parser.add_argument("--min-duration", type=_non_negative_int, default=None, metavar="SEC", help="视频最短时长（秒）；B 站下推 duration 档位，" "其他源按已返回的时长字段后过滤，时长未知的保留")
    parser.add_argument("--max-duration", type=_non_negative_int, default=None, metavar="SEC", help="视频最长时长（秒）；语义同 --min-duration"); parser.add_argument("--include-domains", default="", help="仅保留这些域名（含子域），逗号分隔，如 github.com,arxiv.org")
    parser.add_argument("--exclude-domains", default="", help="排除这些域名（含子域），逗号分隔，如 pinterest.com"); parser.add_argument("--local-first", action="store_true", help="强制优先使用 local_search 零成本聚合引擎")
    parser.add_argument("--include-local", action="store_true", default=None, help="强制并入本机文件命中（source=local_files；fast/budget 模式默认已开）"); parser.add_argument("--no-local", action="store_true", help="关闭本机文件命中（fast/budget 模式默认并入，此项退出）")
    parser.add_argument("--domain", default="", help="AnySearch 垂直域"); parser.add_argument("--sub_domain", default="", help="AnySearch 子域")
    parser.add_argument("--engine-param", action="append", default=[], metavar="KEY=VALUE", help="透传给引擎的附加参数（可重复）；如 anysearch 的 repo/lang/path/regex/precision/read_id，grep_app 的 repo/language/useRegexp")
    parser.add_argument("--input-kind", default="auto", choices=["auto", "keyword", "url-seed", "known-url"], help="输入类型：known-url 默认不热搜；url-seed 只作发现线索"); parser.add_argument("--plan-only", action="store_true", help="仅输出离线计划（不联网）")
    parser.add_argument("--force-search", action="store_true", help="known-url 也强制多引擎搜索（不推荐）"); parser.add_argument("--envelope", action="store_true", help="附加 candidates/sources/coverage（归档/来源追溯用；" "--archive 自动开启）")
    parser.add_argument("--no-envelope", action="store_true", help="兼容保留：默认已不附加，此开关现在等同默认"); _tg = parser.add_mutually_exclusive_group()
    _tg.add_argument("--timing", "--explain-timing", dest="timing", action="store_true", default=True, help="附加各阶段墙钟耗时（默认为开）：stages 按耗时降序带占比、" "dispatch 给出引擎并发效率，另附固定开销与进程总计。" "想知道「这次搜索慢在哪」直接看它")
    _tg.add_argument("--no-timing", dest="timing", action="store_false", help="不附加阶段耗时（省几百字节上下文）")
    parser.add_argument("--fields", choices=("full", "agent"), default=None, help="JSON 字段档位：full=全量；agent=只留答案内容（剥观测标量" "与 null 键，每条 result 留 title/url/snippet/source/score 等；" "fetch_required 保留）。默认 None=自动：stdout 非 tty 时" "启用 agent 档（Agent 消费），否则 full")
    parser.add_argument("--agent", action="store_true", help="Agent 消费单开关：等价于 --json --fields agent；与 --envelope / " "--fields full 互斥（入口直接报错，避免静默剥离 envelope）")
    parser.add_argument("--yaml", action="store_true", dest="yaml_output", help="Agent 紧凑 YAML 输出：在 agent 档基础上无损去重与 YAML-Compact 序列化，" "比 --agent 显著节省上下文 Token；与 --json / --envelope / --fields full 互斥")
    parser.add_argument("--format", choices=("json", "yaml"), default=None, dest="output_format", help="显式指定结构化输出格式（json 或 yaml）；不传时保持原有 --json/文本行为")
    parser.add_argument("--schema", action="store_true", help="离线自描述契约：零网络开销返回参数、互斥规则与结果字段说明（支持 --yaml）")
    parser.add_argument("--intent", choices=("news", "academic", "social", "image-reverse", "calc", "job"), default=None, help="高层意图路由（免记 explicit_only 引擎名）：news=时事（付费策略允许且密钥、预算可用时选用 deepseek_search，否则降级）、academic=学术多源、social=社交、image-reverse=反搜图、calc=精确计算（wolframalpha）、job=招聘（走 argo job 管线，自动识别招聘查询时无需显式指定）")
    parser.add_argument("--archive", action="store_true", help="将本次搜索 envelope 落盘到工作区归档（不抓正文/不下载）"); parser.add_argument("--archive-dir", type=str, default=None, help="归档根目录（默认 ARGO_ARCHIVE_ROOT 或 工作区/数据/argo-search-archive）")
    parser.add_argument("--archive-tag", default=None, help="归档标签，便于 list 过滤"); parser.add_argument("--archive-note", default=None, help="归档备注")
    parser.add_argument("--verify", nargs="?", const=3, type=int, default=None, metavar="TOP_K", help="证据核验：对 top-k 未核验结果 fetch 正文、回填证据分、输出 evidence_revision 分布（默认 3）")
    parser.add_argument("--raw-content", nargs="?", const=5, type=int, default=None, metavar="TOP_K", help="正文直达：对 top-k 结果取正文片段回填 raw_content（学术域默认仅精确标题类 top3，--no-raw 关闭，显式本开关取满 top-k）；每条带 raw_content_status（ok/fetch_failed/paywalled）")
    parser.add_argument("--no-raw", action="store_true", help="关闭学术域默认正文直达（回到仅摘要模式）")
    parser.add_argument("--explain-scores", action="store_true", help="通用域按需查看分项表：对非学术结果合成 score_breakdown（rerank_dims/authority/freshness 分解）；学术域默认已附（见 search.py 学术后处理），本开关不重复合成。与 --explain（路由解释）分工")
    parser.add_argument("--numverify", nargs="?", const=3, type=int, default=None, metavar="TOP_K", help="数值印证：对摘要含价格/百分比/日期的 top-k 结果 fetch 原文比对数字，" "对不上者降权（missing 强降、partial 弱降，默认 3）")
    parser.add_argument("--verify-with", nargs="?", const="auto", default=None, metavar="ENGINE", help="核对配对：主查之外用指定引擎跑一次轻量核对，独立交付官方簇与域级" "重叠（缺省 auto=按查询类型选，如价格类→exa；无规则命中则跳过）"); return parser
_ENGINE_BLOCK_REASONS: tuple[tuple[str, str], ...] = ((engine_states.ENGINE_BLOCK_DISABLED, "enabled=False（未启用）"), (engine_states.ENGINE_BLOCK_MISSING_ENV, "缺环境变量（配好密钥即可用）"), (engine_states.ENGINE_BLOCK_MISSING_DEPS, "缺可选依赖（装好即可用）"), (engine_states.ENGINE_BLOCK_QUOTA_EXHAUSTED, "配额耗尽（等窗口重置）"), (engine_states.ENGINE_BLOCK_NOT_ROUTABLE, "其它不可路由（见 --engine <名> 全量行）"))
def _engine_block_reason(row: dict[str, Any]) -> str | None:
    if not row.get("enabled", True): return engine_states.ENGINE_BLOCK_DISABLED
    if row.get("missing_env"): return engine_states.ENGINE_BLOCK_MISSING_ENV
    if row.get("missing_deps"): return engine_states.ENGINE_BLOCK_MISSING_DEPS
    if row.get("quota_exhausted"): return engine_states.ENGINE_BLOCK_QUOTA_EXHAUSTED
    if not row.get("routable", True): return engine_states.ENGINE_BLOCK_NOT_ROUTABLE
    return None
def _summarize_engine_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    routable: list[str] = []
    explicit_only: list[str] = []
    blocked: list[dict[str, Any]] = []
    by_reason: dict[str, int] = {}
    for row in rows:
        name = str(row.get("engine_id") or "")
        if row.get("explicit_only"): explicit_only.append(name); continue
        reason = _engine_block_reason(row)
        if reason is None: routable.append(name); continue
        by_reason[reason] = by_reason.get(reason, 0) + 1
        blocked.append({"engine_id": name, "reason": reason, **({"disabled_reason": row["disabled_reason"]} if row.get("disabled_reason") else {}), **({"missing_env": row["missing_env"]} if row.get("missing_env") else {}), **({"missing_deps": row["missing_deps"]} if row.get("missing_deps") else {}), **({"status": row["status"]} if row.get("status") else {})})
    return {"total": len(rows), "routable": len(routable), "explicit_only": len(explicit_only), "not_routable": len(blocked), "by_reason": {k: by_reason[k] for k, _ in _ENGINE_BLOCK_REASONS if k in by_reason}, "reason_legend": {k: label for k, label in _ENGINE_BLOCK_REASONS}, "not_routable_engines": sorted(blocked, key=lambda r: r["reason"]), "hint": "逐条全量清单加 --all；单引擎全量诊断用 --engine <名>"}
def _format_engine_summary(summary: dict[str, Any]) -> str:
    lines = [f"引擎清单摘要：共 {summary['total']} 条，可自动路由 {summary['routable']} 条，" f"仅显式点名 {summary['explicit_only']} 条，不可路由 {summary['not_routable']} 条"]
    for reason, count in (summary.get("by_reason") or {}).items():
        label = (summary.get("reason_legend") or {}).get(reason, reason)
        lines.append(f"  · {reason:<16}{count:>4}  {label}")
    blocked = summary.get("not_routable_engines") or []
    if blocked:
        lines.append("不可路由项：")
        for row in blocked:
            extra = ""
            if row.get("missing_env"): extra = f"（另缺 {'/'.join(str(x) for x in row['missing_env'])}）"
            elif row.get("missing_deps"): extra = f"（另缺 {'/'.join(str(x) for x in row['missing_deps'])}）"
            lines.append(f"  - {row['engine_id']:<28}{row['reason']}{extra}")
    lines.append(str(summary.get("hint") or "")); return "\n".join(lines)
def _merge_verify_timing(timing: dict[str, Any], verify_ms: float, stage: str = "verify") -> None:
    total = float(timing.get("stages_ms") or 0) + verify_ms
    timing.setdefault("stages", []).append({"stage": stage, "ms": round(verify_ms, 1), "pct": round(verify_ms * 100.0 / total, 1) if total > 0 else 0.0})
    timing["stages_ms"] = round(total, 1); timing["process_ms"] = round(float(timing.get("process_ms") or 0) + verify_ms, 1); timing["elapsed_ms"] = round(max(float(timing.get("elapsed_ms") or 0), total), 1)
def _main():
    ensure_utf8_stdio(); parser = build_parser(); args = parser.parse_args()
    if args.output_format == "yaml": args.yaml_output = True
    elif args.output_format == "json" and args.yaml_output: parser.error("--yaml 与 --format json 互斥")
    if args.yaml_output and args.json_output: parser.error("--yaml 与 --json 互斥：请二选一")
    if args.yaml_output:
        if args.fields == "full": parser.error("--yaml 与 --fields full 互斥：--yaml 专为 Agent 紧凑输出设计；" "需要全量字段请用 --json --fields full")
        if args.envelope: parser.error("--envelope 与 --yaml 互斥：要 provenance 追溯请用 --json --envelope，" "只要瘦身答案请用 --yaml")
        args.fields = "agent"
    if args.agent:
        if args.yaml_output: parser.error("--agent 与 --yaml 互斥：--agent 为 JSON 输出，紧凑 YAML 请直接用 --yaml")
        if args.fields == "full": parser.error("--agent 与 --fields full 互斥：--agent 等价于 --json --fields agent；" "需要全量字段请用 --json --fields full")
        args.json_output = True; args.fields = "agent"
    if args.schema:
        from agent_output import build_search_schema, dumps_yaml_compact
        schema_obj = build_search_schema()
        if args.yaml_output: print(dumps_yaml_compact(schema_obj))
        else:
            print(dumps(schema_obj))
        return
    if args.envelope and args.fields == "agent": parser.error("--envelope 与 --agent / --fields agent 互斥（agent 档会剥离 envelope 视图）；" "要 provenance 追溯请用 --json --envelope，只要瘦身答案请用 --agent")
    if args.json_output or args.yaml_output:
        import logging
        logging.disable(logging.WARNING)
    if args.list_engines:
        # 与 mcp_handlers._ok 同口径 fail-closed：脱敏不可用时拒绝输出（2026-12-13）
        try:
            from secret_guard import redact_data as _redact
        except Exception as _e:
            raise RuntimeError("secret_guard 不可用：拒绝输出未经脱敏的引擎清单") from _e
        def _emit_json(obj: Any) -> None: print(dumps(_redact(obj)))
        def _emit_text(text: str) -> None: print(_redact(text))
        _wanted = None
        if args.engine and args.engine != "auto": _wanted = [e.strip() for e in args.engine.split(",") if e.strip()] or None
        if args.detail:
            try:
                from engine_status import (list_engines_detail, compact_engine_row, compact_engine_table, format_engines_table)
                rows = list_engines_detail(routable_only=args.routable_only, engines=_wanted, include_state_view=bool(_wanted))
                if not _wanted: rows = [compact_engine_row(r) for r in rows]
                if not _wanted and not args.list_all and args.json_output: _emit_json(_summarize_engine_rows(rows)); return
                if not _wanted and not args.list_all: _emit_text(_format_engine_summary(_summarize_engine_rows(rows))); return
                if _wanted:
                    _got = {r.get("engine_id") for r in rows}; _missing = [e for e in _wanted if e not in _got]
                    if _missing: print(f"[list-engines] 未收录的引擎: {', '.join(_missing)}", file=sys.stderr)
                if args.json_output:
                    if not _wanted: _emit_json(compact_engine_table(rows))
                    else:
                        _emit_json(rows)
                else:
                    _emit_text(format_engines_table(rows))
            except Exception as e:
                _emit_json({"error": str(e), "engines": available_engines()})
        else:
            names = available_engines(routable_only=args.routable_only)
            if _wanted: names = [n for n in names if n in set(_wanted)]
            _emit_json(names)
            if not _wanted: print(f"[list-engines] 有实现的源 {len(names)} 个（routes 实际可用数）" "；总收录与每个不可用项的成因见 --list-engines --detail，" "逐条全量清单加 --all；paths --check 的 engines= 是总收录数", file=sys.stderr)
        return
    if args.engine and args.engine != "auto":
        from engines import unknown_requested_engines
        _unknown = unknown_requested_engines(args.engine)
        if _unknown:
            import difflib
            from engines import available_engines as _avail_engines
            _catalog = _avail_engines()
            _hint = "; ".join(f"{u}（最接近: {', '.join(difflib.get_close_matches(u, _catalog, n=3, cutoff=0.4)) or '无'}）" for u in _unknown)
            parser.error(f"未知引擎: {_hint} —— 全量名单见 --list-engines")
    if not args.query: parser.error("必须提供搜索关键词")
    if (args.min_duration is not None and args.max_duration is not None and args.min_duration > args.max_duration): parser.error("--min-duration 不能大于 --max-duration")
    try: engine_params = _parse_engine_params(args.engine_param)
    except ValueError as e: parser.error(str(e))
    use_envelope = args.envelope or args.archive; _timing = StageTiming() if args.timing else None; _user_domain = bool(args.domain or args.sub_domain)
    if args.academic_deep: depth = "deep"; engine_domain = "academic"
    else:
        depth = args.depth; engine_domain = args.domain or None
    resolved_engine = args.engine
    intent_boost: list[str] | None = None
    intent_res: dict[str, Any] | None = None
    _academic_pipe = bool(args.academic_deep) or (args.intent == "academic")
    if args.intent:
        from intent_router import resolve_intent
        intent_res = resolve_intent(args.intent, engine=resolved_engine, domain=engine_domain, depth=depth, mode=args.mode); resolved_engine = intent_res["engine"]
        engine_domain = intent_res["domain"]; depth = intent_res["depth"]; intent_boost = intent_res.get("engines_boost")
    from engine_capabilities import validate_request as _validate_capability_request
    _cap_err = _validate_capability_request(resolved_engine, args.as_of, local_first=args.local_first, video_only=args.video)
    if _cap_err:
        parser.error(_cap_err)
    # 招聘意图走 argo job 独立管线（不进 327 引擎注册表）：--intent job 显式指定，或未显式限定搜索面时自动识别。
    # 显式 --engine 覆盖 --intent job（resolve_intent 已记录告警），不抢路由。
    _job_route = False
    _job_reason = ""
    if args.intent == "job":
        if args.engine == "auto":
            if args.domain or args.sub_domain or args.video or args.academic_deep:
                parser.error("--intent job 走招聘管线，不接受 --domain/--sub_domain/--video/--academic-deep")
            _job_route = True
            _job_reason = intent_res["reason"] if intent_res else ""
    elif _job_auto_eligible(args):
        from job_bridge import detect_job_intent
        _job_hit, _job_why = detect_job_intent(args.query)
        if _job_hit:
            _job_route = True
            _job_reason = _job_why
            intent_res = {"intent": "job", "engine": "job", "domain": "job", "depth": depth, "degraded": False,
                          "reason": _job_why, "engines_boost": None, "overridden_by_engine": False,
                          "warnings": [], "auto_routed": True}
    _deepseek_targeted = bool(
        resolved_engine
        and any(e.strip() in ("deepseek_search", "deepseek_image", "deepseek_visual") for e in str(resolved_engine).split(","))
    )
    if args.raw_content and _deepseek_targeted and "need_content" not in engine_params:
        engine_params["need_content"] = True
    if _job_route:
        from cache import get_shared_cache
        from job_bridge import search as _job_search
        results = _job_search(args.query, n=args.max_results, limit=args.max_results, mode=args.mode,
                              depth=depth, skip_cache=args.no_cache, cache=get_shared_cache(),
                              intent_reason=_job_reason)
    else:
        results = super_search(
            query=args.query,
            engine=resolved_engine,
            n=args.max_results,
            explain=args.explain,
            skip_cache=args.no_cache,
            timeout=args.timeout,
            depth=depth,
            mode=args.mode,
            local_first=args.local_first,
            input_kind=args.input_kind,
            plan_only=args.plan_only,
            force_search=args.force_search,
            envelope=use_envelope,
            engines_boost=intent_boost,
            since=args.since,
            until=args.until,
            as_of=args.as_of,
            sort=args.sort,
            video_only=args.video,
            min_duration=args.min_duration,
            max_duration=args.max_duration,
            include_domains=[d for d in args.include_domains.split(",") if d.strip()] or None,
            exclude_domains=[d for d in args.exclude_domains.split(",") if d.strip()] or None,
            engine_domain=engine_domain,
            engine_sub_domain=args.sub_domain or None,
            engine_params=engine_params or None,
            timing=_timing,
            include_local=(True if args.include_local else (False if args.no_local else None)),
            academic_pipe=_academic_pipe,
            declared_intent=args.intent,
            quiet=args.json_output,
        )
    if _timing is not None and "timing" in results:
        _mod_t0, _imports_done = _resolve_module_timing(); _now_ms = (time.perf_counter() - _mod_t0) * 1000.0; _stages = results["timing"].get("stages_ms") or 0
        results["timing"]["import_ms"] = round((_imports_done - _mod_t0) * 1000.0, 1); results["timing"]["overhead_ms"] = round(max(0.0, _now_ms - _stages), 1); results["timing"]["process_ms"] = round(_now_ms, 1)
    if args.archive and results.get("status") != engine_states.PLAN_HANDOFF_REQUIRED:
        try:
            from archive_run import write_search_archive, resolve_archive_root
            root = resolve_archive_root(args.archive_dir) if args.archive_dir else None
            if args.archive_dir: root = resolve_archive_root(args.archive_dir)
            meta = write_search_archive(results, root=root, tag=args.archive_tag, note=args.archive_note, source="argo_search")
            if not args.json_output: print(f"  [archive] {meta.get('run_id')} → {meta.get('run_dir')}", file=sys.stderr)
        except Exception as e:
            print(f"  [archive error] {type(e).__name__}: {e}", file=sys.stderr)
    # 正文直达（方案乙，默认收紧版）：学术域默认仅精确/标识/综述高价值题附正文
    # top3（eval20 planB 实测 top5 全量使学术题均时 2.1s→5.4s、exact1 超时零结果，
    # 故默认改为「--raw-content 显式才全量，学术默认 top3 且仅标题/标识类」）。
    # 状态逐条标注（ok/fetch_failed/paywalled），失败不静默用标题冒充正文。
    _raw_k = args.raw_content
    if _raw_k is None and _academic_pipe and not args.no_raw:
        try:
            from academic_pipeline import title_channel_queries as _tcq2
            _is_title_q = bool(_tcq2(args.query))
        except Exception:
            _is_title_q = False
        _raw_k = 3 if _is_title_q else 0
    if _raw_k:
        try:
            from raw_direct import attach_raw_content
            _raw_stats = attach_raw_content(results.get("results") or [], top_k=_raw_k)
            results["raw_content"] = _raw_stats
            if not args.json_output:
                print(f"  [raw] 正文直达 {_raw_stats.get('ok', 0)}/{_raw_stats.get('attempted', 0)} 条 ok，" f"失败 {_raw_stats.get('failed', 0)}（{_raw_stats.get('ms', 0)}ms）", file=sys.stderr)
        except Exception as _raw_e:
            print(f"  [raw error] {type(_raw_e).__name__}: {_raw_e}", file=sys.stderr)
    # 通用域分项表（--explain-scores 接线）：学术行已由 search.py 附
    # score_breakdown，此处只补非学术行已有维度，不另算一套分。
    if args.explain_scores:
        for _r in results.get("results") or []:
            if not isinstance(_r, dict) or _r.get("score_breakdown"):
                continue
            _bd: dict[str, Any] = {}
            if _r.get("score") is not None:
                _bd["score"] = _r.get("score")
            _rd = _r.get("rerank_dims") if isinstance(_r.get("rerank_dims"), dict) else {}
            for _k in ("relevance", "authority", "freshness", "completeness"):
                if _rd.get(_k) is not None:
                    _bd[_k] = _rd[_k]
            if _r.get("authority") is not None:
                _bd.setdefault("authority", _r.get("authority"))
            if _r.get("freshness") is not None:
                _bd.setdefault("freshness", _r.get("freshness"))
            if _bd:
                _r["score_breakdown"] = _bd
    _t_verify0 = time.perf_counter()
    _auto_verify = _auto_verify_k(results, args.verify, args.mode)
    _verify_k = args.verify or _auto_verify
    if _verify_k:
        try:
            from evidence_loop import verify_results, reorder_by_evidence
            v = verify_results(results.get("results") or [], args.query, top_k=_verify_k); results["verify"] = v
            if _auto_verify: results["verify_auto"] = True
            try:
                reorder = reorder_by_evidence(results.get("results") or [])
                if reorder.get("reordered"): results["evidence_reorder"] = reorder
            except Exception as _re:
                print(f"  [verify reorder skipped] {type(_re).__name__}", file=sys.stderr)
            results["fetch_required"] = bool(results.get("fetch_required"))
            try:
                from evidence_loop import gate_results
                gate = gate_results(results.get("results") or [], results.get("domain"))
                results["evidence_loop"] = {"high_consequence_domain": gate["high_consequence_domain"], "suggested": gate["suggested"], "verified_count": gate["verified_count"], "pending_count": gate["pending_count"]}
            except Exception as _ge:
                print(f"  [evidence_loop refresh skipped] {type(_ge).__name__}", file=sys.stderr)
            if not args.json_output:
                rs = v.get("revision_summary") or {}
                print(f"  [verify] 核验 {rs.get('n', 0)} 条，" f"improved={rs.get('improved', 0)} unchanged={rs.get('unchanged', 0)} " f"degraded={rs.get('degraded', 0)} mean_delta={rs.get('mean_delta', 0)}", file=sys.stderr)
                sem = v.get("semantic") or {}
                if sem.get("contradiction_alert"): print(f"  ! [事实反驳预警] 检测到权威信源明确反驳查询前提（{sem.get('contradicts')} 条冲突）", file=sys.stderr)
                if sem.get("primary_sources"): print(f"  * [一手源置顶] 识别到 {sem.get('primary_sources')} 条官方/一手公告并加权", file=sys.stderr)
                if sem.get("substantive_discussions"): print(f"  * [深度探讨置顶] 识别到 {sem.get('substantive_discussions')} 条深度探讨内容并提权", file=sys.stderr)
                if sem.get("passing_mentions"): print(f"  ~ [顺带提及校准] 识别到 {sem.get('passing_mentions')} 条仅顺带提及内容并去噪", file=sys.stderr)
                ro = results.get("evidence_reorder") or {}
                if ro.get("reordered"): print(f"  [verify] 证据回写排序：调整 {len(ro.get('adjusted') or [])} 条，" f"位次变动 {ro.get('moved', 0)} 处", file=sys.stderr)
        except Exception as e:
            print(f"  [verify error] {type(e).__name__}: {e}", file=sys.stderr)
    _t_numverify0 = time.perf_counter()
    if args.numverify:
        try:
            from numeric_verify import numeric_verify_results, reorder_by_numeric
            nv = numeric_verify_results(results.get("results") or [], args.query, top_k=args.numverify)
            if nv is not None:
                results["numverify"] = nv
                try:
                    nre = reorder_by_numeric(results.get("results") or [])
                    if nre.get("reordered"): results["numeric_reorder"] = nre
                except Exception as _nre:
                    print(f"  [numverify reorder skipped] {type(_nre).__name__}", file=sys.stderr)
                if not args.json_output:
                    ns = nv.get("summary") or {}
                    print(f"  [numverify] 核对 {ns.get('checked', 0)} 条，" f"confirmed={ns.get('confirmed', 0)} partial={ns.get('partial', 0)} " f"missing={ns.get('missing', 0)} unfetchable={ns.get('unfetchable', 0)}", file=sys.stderr)
                    nro = results.get("numeric_reorder") or {}
                    if nro.get("reordered"): print(f"  [numverify] 冲突降权：调整 {len(nro.get('adjusted') or [])} 条，" f"位次变动 {nro.get('moved', 0)} 处", file=sys.stderr)
        except Exception as e:
            print(f"  [numverify error] {type(e).__name__}: {e}", file=sys.stderr)
    _t_verifywith0 = time.perf_counter()
    if args.verify_with is not None:
        try:
            from verify_with import attach_verify_with
            vw = attach_verify_with(results, args.query, engine=args.verify_with); results["verify_with"] = vw
            if not args.json_output:
                vwe = vw.get("engine")
                if not vwe: print(f"  [verify-with] skipped: {vw.get('skipped')}", file=sys.stderr)
                else:
                    ov = (vw.get("overlap") or {}); print(f"  [verify-with] {vwe} {vw.get('elapsed_ms', 0)}ms，" f"{len(vw.get('results') or [])} 条，" f"域级重叠 {ov.get('count', 0)}：{', '.join(ov.get('domains') or []) or '无'}", file=sys.stderr)
        except Exception as e:
            print(f"  [verify-with error] {type(e).__name__}: {e}", file=sys.stderr)
    if _timing is not None and "timing" in results:
        if _verify_k: _verify_ms = (time.perf_counter() - _t_verify0) * 1000.0; _merge_verify_timing(results["timing"], _verify_ms)
        if args.numverify: _numverify_ms = (time.perf_counter() - _t_numverify0) * 1000.0; _merge_verify_timing(results["timing"], _numverify_ms, stage="numverify")
        if args.verify_with is not None: _vw_ms = (time.perf_counter() - _t_verifywith0) * 1000.0; _merge_verify_timing(results["timing"], _vw_ms, stage="verify_with")
    if intent_res is not None:
        ir_out: dict[str, Any] = {"intent": intent_res["intent"], "engine": intent_res["engine"], "domain": intent_res["domain"], "depth": intent_res["depth"], "degraded": intent_res["degraded"], "reason": intent_res["reason"]}
        if intent_res.get("auto_routed"): ir_out["auto_routed"] = True
        if intent_res.get("engines_boost"): ir_out["engines_boost"] = intent_res["engines_boost"]
        if intent_res.get("domain") and intent_res["intent"] != "job": ir_out["domain_scope"] = "cache_key_only"
        results["intent_resolution"] = ir_out
        if intent_res.get("warnings"):
            existing_w = results.setdefault("warnings", [])
            for w in intent_res["warnings"]:
                if w not in existing_w: existing_w.append(w)
    if _user_domain:
        _used = results.get("engines_used") or []
        if "anysearch" not in _used:
            _w = (f"--domain/--sub_domain 不参与选源：本次实际调用的引擎 {_used[:3]} " "均不消费该参数，它只隔离了引擎级缓存键；要对单引擎下推垂直域请" "显式 --engine anysearch")
            results.setdefault("warnings", [])
            if _w not in results["warnings"]: results["warnings"].append(_w)
    # 与 mcp_handlers._ok 同口径 fail-closed：脱敏失败丢弃未脱敏结果（2026-12-13）
    try:
        from secret_guard import redact_data
        results = redact_data(results)
    except Exception as _redact_err:
        sys.stderr.write(f"[search] 输出脱敏失败，已丢弃未脱敏结果：{type(_redact_err).__name__}: {_redact_err}\n")
        _err_entry = {"engine": "search_cli", "error": f"output redaction failed: {type(_redact_err).__name__}"}
        results = {"query": results.get("query", ""), "count": 0, "results": [], "outcome": "error", "errors": [_err_entry], "status": "error"}
    if args.yaml_output or args.json_output:
        public = {k: v for k, v in results.items() if not k.startswith("_")}
        from cli_io import stdout_is_tty
        _auto_agent = (not stdout_is_tty() and args.fields is None and not args.envelope)
        if args.yaml_output or args.fields == "agent" or _auto_agent: public = _strip_for_agent(public)
        if args.yaml_output:
            from agent_output import compact_for_yaml, dumps_yaml_compact
            print(dumps_yaml_compact(compact_for_yaml(public)))
        else:
            print(dumps(public))
    else:
        print(format_text_output(results))
        if results.get("timing"): print(format_timing(results["timing"]))
        if results.get("archive"): ar = results["archive"]; print(f"  archived → {ar.get('run_dir')}")
def main():
    """CLI 入口：JSON/YAML 模式的 logging.disable 是进程级副作用，进程内调用也必须归还。"""
    import logging
    prev = logging.root.manager.disable
    try:
        return _main()
    finally:
        if logging.root.manager.disable != prev:
            logging.disable(prev)


if __name__ == "__main__": main()
