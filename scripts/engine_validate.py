#!/usr/bin/env python3
"""engine_validate.py — 引擎标准化验证（准入检查）"""
from __future__ import annotations
import argparse, sys, time
from pathlib import Path
from typing import Any
SCRIPT_DIR = Path(__file__).resolve().parent
ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path: sys.path.insert(0, str(SCRIPT_DIR))
from config import load_config  # noqa: E402
import engine_states  # noqa: E402
from engine_env import missing_env_for, env_ready  # noqa: E402
from engine_admission import record_validation, load_admission  # noqa: E402
from engine_status import engine_detail  # noqa: E402
from cli_io import dumps
REQUIRED_KEYS = ("title", "url", "source")
ENGINE_CANARY_QUERIES: dict[str, str] = {"fxtwitter": "OpenAI", "twitter": "OpenAI", "jin10": "美联储", "cls_telegraph": "股市", "em_global_news": "股市", "ths_hot": "热点", "eastmoney": "贵州茅台", "qweather": "北京 天气", "finviz": "AAPL", "seeking_alpha": "AAPL", "arxiv": "transformer", "semantic_scholar": "attention mechanism", "google_scholar": "machine learning", "hackernews": "Python", "stackoverflow": "python asyncio", "v2ex": "Python", "wechat_sogou": "人工智能"}
QUALITY_QUERIES: list[dict[str, str]] = [{"id": "tech_en", "query": "Python asyncio", "category": "tech"}, {"id": "tech_lib", "query": "open source LLM", "category": "tech"}, {"id": "news_en", "query": "OpenAI research", "category": "news"}, {"id": "general", "query": "machine learning", "category": "general"}, {"id": "dev", "query": "kubernetes networking", "category": "tech"}]
QUALITY_QUERIES_CN: list[dict[str, str]] = [{"id": "tech_zh", "query": "Python 异步编程", "category": "tech_zh"}, {"id": "finance_zh", "query": "沪深300 指数", "category": "finance"}, {"id": "general_zh", "query": "人工智能 应用", "category": "general"}, {"id": "news_zh", "query": "美联储 利率", "category": "news"}, {"id": "market_zh", "query": "ETF 增强策略", "category": "finance"}]
def _get_spec(engine_id: str) -> dict[str, Any]: cfg = load_config(force=True); return dict((cfg.get("engines") or {}).get(engine_id) or {})
def _schema_ok(results: list[dict[str, Any]]) -> tuple[bool, str, float]:
    if not isinstance(results, list): return False, "results 非 list", 0.0
    if not results: return False, "空结果", 0.0
    complete = 0; total = 0
    for i, r in enumerate(results):
        if not isinstance(r, dict): return False, f"results[{i}] 非 dict", 0.0
        if "error" in r and not r.get("title"): continue
        total += 1; missing = [k for k in REQUIRED_KEYS if not r.get(k)]
        if r.get("title") or r.get("url"):
            if not missing or missing == ["source"]: complete += 1
            elif "title" not in missing or "url" not in missing: complete += 0.5
        else:
            return False, f"results[{i}] 缺 title/url", complete / max(total, 1)
    if total == 0: return False, "无有效条目", 0.0
    rate = complete / total; ok = rate >= 0.5
    return ok, f"字段完整率 {rate:.0%}", rate
_RELEVANCE_LANG_TAGS: dict[str, tuple[str, ...]] = {"zh": ("chinese", "zh"), "en": ("english", "en"), "ja": ("japanese", "ja"), "ko": ("korean", "ko")}
def _relevance_applicable(spec: dict[str, Any], query: str) -> tuple[bool, str]:
    if spec.get("relevance_check") is False: return False, "declared_off"
    if not query or not query.strip(): return False, "empty_query"
    try:
        from tfidf_router import tokenize
        if not set(tokenize(query)): return False, "no_tokens"
    except ImportError:
        return False, "tokenizer_unavailable"
    try:
        from lang_detect import detect_language, is_non_latin_lang
        lang = detect_language(query)
    except Exception:
        return True, ""
    cov = set(spec.get("coverage") or [])
    if not cov or "general" in cov: return True, ""
    want = _RELEVANCE_LANG_TAGS.get(lang)
    if want and is_non_latin_lang(lang) and not (cov & set(want)): return False, f"cross_lang_{lang}_engine_no_{lang}"
    return True, ""
def _relevance_check(spec: dict[str, Any], results: list[dict[str, Any]], query: str) -> dict[str, Any]:
    applicable, skip_reason = _relevance_applicable(spec, query)
    if not applicable: return {"applicable": False, "ok": True, "hit_rate": None, "relevance_msg": f"not_applicable: {skip_reason}"}
    if not results: return {"applicable": False, "ok": True, "hit_rate": None, "relevance_msg": "not_applicable: no_results"}
    try:
        from tfidf_router import tokenize
        q_set = set(tokenize(query)); covered = sum(1 for r in results if q_set & set(tokenize(f"{r.get('title') or ''} {r.get('snippet') or ''}"))); hit_rate = round(covered / len(results), 3)
    except Exception as e:
        return {"applicable": False, "ok": True, "hit_rate": None, "relevance_msg": f"not_applicable: check_unavailable({type(e).__name__})"}
    return {"applicable": True, "ok": hit_rate > 0.0, "hit_rate": hit_rate, "relevance_msg": "" if hit_rate > 0.0 else "结果与查询零词面交集（疑似语料选错）"}
def _canary_expect_check(spec: dict[str, Any], results: list[dict[str, Any]]) -> tuple[bool, str]:
    """canary_expect 客观验收：min_results 最少条数；host_any 结果域名至少命中其一。"""
    expect = spec.get("canary_expect")
    if not isinstance(expect, dict) or not expect: return True, ""
    need = expect.get("min_results", 1)
    if len(results) < need: return False, f"探针期望至少 {need} 条，实得 {len(results)} 条"
    hosts = expect.get("host_any") or []
    if hosts:
        from urllib.parse import urlparse
        got = {(urlparse(str(r.get("url") or "")).hostname or "").lower() for r in results if isinstance(r, dict)}
        if not any(g == h.lower() or g.endswith("." + h.lower()) for g in got for h in hosts): return False, f"探针期望域名命中 {hosts}，实得 {sorted(g for g in got if g)[:5]}"
    return True, ""
def run_health(engine_id: str, *, query: str | None = None, n: int = 3, timeout: float = 10.0) -> dict[str, Any]:
    """连通性 + schema 健康检查。"""
    from engines import search as engine_search, get_registry
    spec = _get_spec(engine_id)
    if not spec: return {"ok": False, "status": engine_states.VALIDATION_STATUS_ERROR, "engine": engine_id, "error": "engine_not_in_config"}
    if not spec.get("enabled", True): return {"ok": False, "status": engine_states.VALIDATION_STATUS_SKIPPED, "engine": engine_id, "error": "disabled_in_config"}
    if not env_ready(engine_id, spec): return {"ok": False, "status": engine_states.VALIDATION_STATUS_SKIPPED, "engine": engine_id, "error": "missing_env", "missing_env": missing_env_for(engine_id, spec)}
    reg = get_registry()
    if engine_id not in reg: return {"ok": False, "status": engine_states.VALIDATION_STATUS_ERROR, "engine": engine_id, "error": "no_builder_or_not_registered", "type": spec.get("type")}
    if not query: query = (spec.get("canary_query") or ENGINE_CANARY_QUERIES.get(engine_id) or "Python")
    t0 = time.time()
    try:
        _as_of = spec.get("canary_as_of")
        results = engine_search(query, engine_id, n=n, timeout=timeout, **({"as_of": _as_of} if _as_of else {}))
    except Exception as e:
        return {"ok": False, "status": engine_states.VALIDATION_STATUS_ERROR, "engine": engine_id, "error": f"{type(e).__name__}: {e}", "latency_ms": round((time.time() - t0) * 1000, 1)}
    latency = round((time.time() - t0) * 1000, 1)
    from search_outcome import is_search_outcome
    engine_errors: list[str] = []
    if is_search_outcome(results):
        engine_errors = [str(e.get("error") or "") for e in (results.get("errors") or []) if isinstance(e, dict) and e.get("error")]
        results = [r for r in (results.get("items") or []) if isinstance(r, dict)]
    elif not isinstance(results, list): results = []
    schema_ok, schema_msg, field_rate = _schema_ok(results)
    if not results and engine_errors: schema_msg = engine_errors[0][:300]
    if not schema_ok and results:
        patched = []
        for r in results:
            if isinstance(r, dict): rr = dict(r); rr.setdefault("source", engine_id); patched.append(rr)
        schema_ok, schema_msg, field_rate = _schema_ok(patched)
    ok = schema_ok and latency <= timeout * 1000 * 1.2; rel = _relevance_check(spec, results, query)
    if not rel["ok"]: ok = False
    exp_ok, exp_msg = _canary_expect_check(spec, results)
    if not exp_ok: ok = False
    return {
        "ok": ok,
        "status": (engine_states.VALIDATION_STATUS_PASS if ok else engine_states.VALIDATION_STATUS_FAIL),
        "engine": engine_id,
        "query": query,
        "count": len(results),
        "latency_ms": latency,
        "schema_ok": schema_ok,
        "schema_msg": schema_msg,
        "field_complete_rate": round(field_rate, 3),
        "sample_title": (results[0].get("title") if results and isinstance(results[0], dict) else None),
        "relevance_ok": rel["ok"],
        "relevance_applicable": rel["applicable"],
        "relevance_hit_rate": rel["hit_rate"],
        "relevance_msg": rel["relevance_msg"],
        "error": None if ok else (schema_msg if not schema_ok else (rel["relevance_msg"] or "relevance_failed") if not rel["ok"] else exp_msg if not exp_ok else "timeout_or_fail"),
    }
def run_quality(engine_id: str, *, queries: list[dict[str, str]] | None = None, n: int = 3, timeout: float = 10.0, max_queries: int = 5, profile: str = "default") -> dict[str, Any]:
    """质量基准：多 query 空结果率、平均延迟、字段完整率。"""
    spec = _get_spec(engine_id)
    if not spec or not spec.get("enabled", True): return {"ok": False, "status": engine_states.VALIDATION_STATUS_SKIPPED, "engine": engine_id, "error": "disabled_or_missing"}
    if not env_ready(engine_id, spec): return {"ok": False, "status": engine_states.VALIDATION_STATUS_SKIPPED, "engine": engine_id, "error": "missing_env", "missing_env": missing_env_for(engine_id, spec)}
    if queries is not None: base_qs = queries
    else:
        declared = spec.get("quality_queries")
        declared_qs: list[dict[str, str]] = []
        if isinstance(declared, list): declared_qs = [{"id": q.get("id") or f"declared_{i}", "query": q["query"], "category": q.get("category") or "declared"} for i, q in enumerate(declared) if isinstance(q, dict) and q.get("query")]
        if declared_qs: base_qs = declared_qs
        elif profile == "cn": base_qs = QUALITY_QUERIES_CN
        else:
            base_qs = QUALITY_QUERIES
    qs = base_qs[:max_queries]
    runs: list[dict[str, Any]] = []
    for item in qs:
        h = run_health(engine_id, query=item["query"], n=n, timeout=timeout)
        runs.append({"id": item.get("id"), "query": item["query"], "category": item.get("category"), "ok": h.get("ok"), "count": h.get("count", 0), "latency_ms": h.get("latency_ms"), "field_complete_rate": h.get("field_complete_rate", 0), "relevance_applicable": h.get("relevance_applicable"), "relevance_hit_rate": h.get("relevance_hit_rate"), "error": h.get("error")})
    total = len(runs) or 1; empty = sum(1 for r in runs if not r.get("count")); empty_rate = empty / total; latencies = [r["latency_ms"] for r in runs if isinstance(r.get("latency_ms"), (int, float))]
    avg_lat = sum(latencies) / len(latencies) if latencies else None; field_rates = [r.get("field_complete_rate") or 0 for r in runs]
    avg_field = sum(field_rates) / len(field_rates) if field_rates else 0.0; pass_n = sum(1 for r in runs if r.get("ok")); pass_rate = pass_n / total
    rel_runs = [r for r in runs if r.get("relevance_applicable")]; rel_fail = sum(1 for r in rel_runs if r.get("relevance_hit_rate") == 0.0); rel_applicable_n = len(rel_runs)
    rel_fail_rate = (rel_fail / rel_applicable_n) if rel_applicable_n else 0.0; quality_score = round(pass_rate * 0.5 + (1 - empty_rate) * 0.3 + avg_field * 0.2, 3); relevance_capped = False
    if rel_applicable_n and rel_fail_rate > 0.5: quality_score = min(quality_score, 0.3); relevance_capped = True
    ok = pass_rate >= 0.4 and empty_rate <= 0.6 and rel_fail_rate <= 0.5
    return {
        "ok": ok,
        "status": (engine_states.VALIDATION_STATUS_PASS if ok else engine_states.VALIDATION_STATUS_FAIL),
        "engine": engine_id,
        "quality_score": quality_score,
        "pass_rate": round(pass_rate, 3),
        "empty_rate": round(empty_rate, 3),
        "relevance_applicable": rel_applicable_n,
        "relevance_fail": rel_fail,
        "relevance_fail_rate": round(rel_fail_rate, 3),
        "relevance_capped": relevance_capped,
        "avg_latency_ms": round(avg_lat, 1) if avg_lat is not None else None,
        "avg_field_complete_rate": round(avg_field, 3),
        "runs": runs,
    }
def family_claim_missing(engine_id: str, spec: dict[str, Any]) -> bool:
    """family 判定（单引擎口径，准入与全局测试同消费这一份）。"""
    from engine_families import _ENGINE_FAMILY_OVERRIDES
    return not (spec.get("family") or engine_id in _ENGINE_FAMILY_OVERRIDES)
def check_contracts(engine_id: str) -> list[str]:
    """清单契约检查（准入时点可判定的静态对账）：family 显式声明 + skill_registry。"""
    issues: list[str] = []
    cfg = load_config(); engines_map = cfg.get("engines") or {}; spec = engines_map.get(engine_id)
    if spec is None:
        try:
            from config import get_engines
            spec = get_engines(cfg, routable_only=False).get(engine_id)
        except Exception:
            spec = None
    if spec is None: return [f"engine {engine_id} 不在 config.yaml engines 里，清单契约无从检查"]
    if family_claim_missing(engine_id, spec): issues.append("缺 family 显式声明：补 config.yaml 的 family 字段或 " "engine_families._ENGINE_FAMILY_OVERRIDES 覆盖表")
    has_skill = "skill" in (spec.get("coverage") or [])
    if not has_skill:
        spec_path = ROOT / "engines" / "specs" / f"{engine_id}.yaml"
        if spec_path.exists():
            from yaml_load import load as _yaml_load
            raw = _yaml_load(str(spec_path)) or {}; has_skill = "skill" in (raw.get("coverage") or [])
    if has_skill:
        from candidate_envelope import SKILL_REGISTRY_ENGINES
        if engine_id not in SKILL_REGISTRY_ENGINES: issues.append("spec coverage 声明了 skill，但 candidate_envelope." "SKILL_REGISTRY_ENGINES 未含本引擎——新增技能目录源时两边要一起改")
    return issues
def probe_engine_raw(engine_id: str, query: str = "test", timeout: float = 10.0) -> Any:
    """对 HTTP 引擎发起一次探测请求，返回解析后的原生 JSON 结构（供结构漂移诊断用）。"""
    import urllib.request as _urllib_request
    import urllib.parse as _up
    import json as _json
    spec = _get_spec(engine_id)
    if not spec or spec.get("type") != "http": return None
    url_template = spec.get("url", "")
    if not url_template: return None
    query_param = spec.get("query_param", "q"); extra_params = spec.get("extra_params", {}); headers = dict(spec.get("headers", {})); headers.setdefault("User-Agent", "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)")
    headers.setdefault("Accept", "application/json")
    parts: list[str] = []
    if query_param: parts.append(f"{query_param}={_up.quote(query)}")
    for k, v in extra_params.items(): parts.append(f"{k}={_up.quote(str(v))}")
    sep = "&" if "?" in url_template else "?"; full_url = url_template + (sep + "&".join(parts) if parts else "")
    try:
        req = _urllib_request.Request(full_url, headers=headers)
        from net_proxy import open_url as _open_url
        with _open_url(req, timeout=timeout) as resp: raw = resp.read().decode("utf-8", errors="replace"); return _json.loads(raw)
    except Exception:
        return None
def validate_engine(engine_id: str, *, stage: str = engine_states.VALIDATION_STAGE_HEALTH, admit: bool = False, timeout: float = 10.0, write_doc: bool = False, profile: str = "default", diagnose: bool = False) -> dict[str, Any]:
    """执行验证并可选写入 admission。diagnose=True 时只读输出结构漂移诊断。"""
    stages = []
    if stage == "all": stages = [engine_states.VALIDATION_STAGE_CONTRACT, engine_states.VALIDATION_STAGE_HEALTH, engine_states.VALIDATION_STAGE_QUALITY]
    elif stage in engine_states.VALIDATION_STAGES: stages = [stage]
    else:
        return {"ok": False, "error": f"unknown stage: {stage}"}
    report: dict[str, Any] = {"engine": engine_id, "stage_requested": stage, "stages": {}, "ok": True, "status": engine_states.VALIDATION_STATUS_PASS, "profile": profile}
    passed: list[str] = []
    health_res = None; quality_res = None
    contract_issues: list[str] = []
    if engine_states.VALIDATION_STAGE_CONTRACT in stages:
        contract_issues = check_contracts(engine_id)
        report["stages"]["contract"] = {"ok": not contract_issues, "issues": contract_issues}
        if contract_issues: report["ok"] = False; report["status"] = engine_states.VALIDATION_STATUS_FAIL; stages = [s for s in stages if s == engine_states.VALIDATION_STAGE_CONTRACT]
        else:
            passed.append(engine_states.VALIDATION_STAGE_CONTRACT)
    if engine_states.VALIDATION_STAGE_HEALTH in stages:
        health_res = run_health(engine_id, timeout=timeout); report["stages"]["health"] = health_res
        if health_res.get("status") == engine_states.VALIDATION_STATUS_SKIPPED: report["ok"] = False; report["status"] = engine_states.VALIDATION_STATUS_SKIPPED; report["skip_reason"] = health_res.get("error")
        elif health_res.get("ok"): passed.append(engine_states.VALIDATION_STAGE_HEALTH)
        else:
            report["ok"] = False; report["status"] = engine_states.VALIDATION_STATUS_FAIL
    if ("quality" in stages and report.get("status") != engine_states.VALIDATION_STATUS_SKIPPED):
        quality_res = run_quality(engine_id, timeout=timeout, profile=profile); report["stages"]["quality"] = quality_res
        if quality_res.get("status") == engine_states.VALIDATION_STATUS_SKIPPED: report["ok"] = False; report["status"] = engine_states.VALIDATION_STATUS_SKIPPED; report["skip_reason"] = quality_res.get("error")
        elif quality_res.get("ok"): passed.append(engine_states.VALIDATION_STAGE_QUALITY)
        else:
            report["ok"] = False
            if report["status"] != engine_states.VALIDATION_STATUS_SKIPPED: report["status"] = engine_states.VALIDATION_STATUS_FAIL
    if report.get("status") != engine_states.VALIDATION_STATUS_SKIPPED:
        blocked = not (engine_states.VALIDATION_STAGE_HEALTH in passed)
        if blocked: reason = (contract_issues[0] if contract_issues else (health_res or {}).get("error") or engine_states.ADMISSION_REASON_HEALTH_FAILED)
        else:
            reason = ""
        avg_lat = None; qscore = None
        if quality_res: avg_lat = quality_res.get("avg_latency_ms"); qscore = quality_res.get("quality_score")
        elif health_res: avg_lat = health_res.get("latency_ms")
        adm = record_validation(engine_id, stages_passed=passed, quality_score=qscore, avg_latency_ms=avg_lat, blocked=(True if contract_issues else (blocked if (engine_states.VALIDATION_STAGE_HEALTH in stages) else None)), reason=reason, health=health_res, quality=quality_res, admit=admit and not contract_issues and (engine_states.VALIDATION_STAGE_HEALTH in passed))
        report["admission"] = adm
    else:
        report["admission"] = load_admission(engine_id)
    if write_doc and report.get("status") == engine_states.VALIDATION_STATUS_PASS: path = _write_engine_doc(engine_id, report); report["doc_path"] = str(path)
    spec = _get_spec(engine_id)
    if diagnose or (report.get("status") == engine_states.VALIDATION_STATUS_FAIL and spec.get("type") == "http"):
        if spec.get("type") == "http" and (spec.get("output_map") or spec.get("response")):
            try:
                import engines_schema_drift
                canary = spec.get("canary_query") or ENGINE_CANARY_QUERIES.get(engine_id) or "test"; raw_data = probe_engine_raw(engine_id, query=canary, timeout=timeout)
                if raw_data is not None:
                    drift_diag = engines_schema_drift.diagnose_schema_drift(raw_data, spec); report["schema_drift"] = drift_diag; suggested = drift_diag.get("suggested_patch") or {}
                    if suggested: report["suggested_patch"] = suggested
                    if drift_diag.get("shadow_verified") is not None: report["shadow_verified"] = drift_diag.get("shadow_verified"); report["shadow_msg"] = drift_diag.get("shadow_msg")
            except Exception as _ex:
                report["schema_drift_error"] = str(_ex)
    report["detail"] = engine_detail(engine_id); return report
def _write_engine_doc(engine_id: str, report: dict[str, Any]) -> Path:
    docs = ROOT / "docs" / "engines"; docs.mkdir(parents=True, exist_ok=True); path = docs / f"{engine_id}.md"; detail = report.get("detail") or engine_detail(engine_id)
    adm = report.get("admission") or {}; health = (report.get("stages") or {}).get(engine_states.VALIDATION_STAGE_HEALTH) or {}; quality = (report.get("stages") or {}).get(engine_states.VALIDATION_STAGE_QUALITY) or {}
    lines = [
        f"# 引擎：`{engine_id}`",
        "",
        f"- 准入时间: {adm.get('admitted_at') or '（未标记 admit）'}",
        f"- 状态: {detail.get('status')}",
        f"- cost_tier: {detail.get('cost_tier')}",
        f"- type: {detail.get('type')}",
        f"- quality_score: {adm.get('quality_score')}",
        f"- avg_latency_ms: {adm.get('avg_latency_ms')}",
        f"- blocked: {adm.get('blocked')}",
        "",
        "## 环境变量",
        "",
        "| 变量 | 必填 |",
        "|------|------|",
    ]
    req = detail.get("required_env") or []
    if not req: lines.append("| （无） | 否 |")
    else:
        for v in req: lines.append(f"| `{v}` | 是 |")
    lines += [
        "",
        "## 最近验证",
        "",
        f"- health: {health.get('status')} · latency={health.get('latency_ms')}ms · count={health.get('count')}",
        f"- quality: {quality.get('status')} · score={quality.get('quality_score')} · empty_rate={quality.get('empty_rate')}",
        "",
        "## 调用",
        "",
        "```bash",
        f'python3 scripts/search.py "查询词" --engine {engine_id}',
        f"python3 scripts/engine_validate.py --engine {engine_id} --stage health",
        "```",
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8"); return path
def _free_engine_ids() -> list[str]:
    from config import get_cost_tiers
    cfg = load_config(); tiers = get_cost_tiers(cfg); free = set(tiers.get("free") or []); out = []
    for name, spec in (cfg.get("engines") or {}).items():
        if not isinstance(spec, dict) or not spec.get("enabled", True): continue
        if name in free or (name not in (tiers.get("paid") or []) and name not in (tiers.get("low") or []) and name not in (tiers.get("api") or [])):
            if env_ready(name, spec): out.append(name)
    return sorted(out)
def main() -> int:
    parser = argparse.ArgumentParser(description="Argo 引擎标准化验证"); parser.add_argument("--engine", "-e", help="引擎 ID")
    parser.add_argument("--stage", default=engine_states.VALIDATION_STAGE_HEALTH, choices=[*sorted(engine_states.VALIDATION_STAGES), "all"]); parser.add_argument("--admit", action="store_true", help="通过后写入准入状态")
    parser.add_argument("--write-doc", action="store_true", help="通过后生成 docs/engines/<id>.md"); parser.add_argument("--timeout", type=float, default=10.0)
    parser.add_argument("--profile", default="default", choices=["default", "cn"], help="quality 查询集：default=通用/技术，cn=中文/金融"); parser.add_argument("--json", action="store_true")
    parser.add_argument("--all-free", action="store_true", help="对所有 free 且 env 就绪的引擎跑 health"); parser.add_argument("--engines", help="逗号分隔多个引擎")
    parser.add_argument("--strict", action="store_true", help="skipped（缺 key/被禁用/源改名）也算失败——夜间交付门禁用。" "默认宽松：批量体检时跳过未配置的源不是故障。"); parser.add_argument("--diagnose", action="store_true", help="对声明式 HTTP 引擎执行深入结构漂移诊断")
    parser.add_argument("--fix", dest="fix_preview", action="store_true", help="诊断并输出建议的 output_map 补丁（只读预览，不写盘）；" "等同于 --diagnose，保留旧命令名"); args = parser.parse_args()
    targets: list[str] = []
    if args.all_free: targets = _free_engine_ids()
    elif args.engines: targets = [x.strip() for x in args.engines.split(",") if x.strip()]
    elif args.engine: targets = [args.engine]
    else:
        parser.error("请指定 --engine / --engines / --all-free")
    reports = []; exit_ok = True
    for eng in targets:
        stage = args.stage; admit = args.admit
        if args.all_free and args.stage == "all" and len(targets) > 3: stage = engine_states.VALIDATION_STAGE_HEALTH
        rep = validate_engine(eng, stage=stage, admit=admit, timeout=args.timeout, write_doc=args.write_doc, profile=args.profile, diagnose=args.diagnose or args.fix_preview); reports.append(rep)
        if rep.get("status") == engine_states.VALIDATION_STATUS_FAIL: exit_ok = False
        elif (args.strict and rep.get("status") != engine_states.VALIDATION_STATUS_PASS): exit_ok = False
        if not args.json:
            st = rep.get("status"); lat = ""; h = (rep.get("stages") or {}).get(engine_states.VALIDATION_STAGE_HEALTH) or {}
            if h.get("latency_ms") is not None: lat = f" {h['latency_ms']}ms"
            q = (rep.get("stages") or {}).get(engine_states.VALIDATION_STAGE_QUALITY) or {}; qnote = f" q={q.get('quality_score')}" if q else ""
            print(f"[{st}] {eng}{lat}{qnote} stages_passed={ (rep.get('admission') or {}).get('stages_passed')}")
            if rep.get("skip_reason"): print(f"       skip: {rep['skip_reason']}")
            if st == engine_states.VALIDATION_STATUS_FAIL:
                err = h.get("error") or q.get("error") or rep.get("error")
                print(f"       error: {err}")
            if rep.get("schema_drift"):
                from engines_schema_drift import render_drift_report
                print(render_drift_report(rep["schema_drift"], eng))
            elif rep.get("suggested_patch") and not args.json: print("       [fix] 已给出建议补丁（只读预览，未写盘）；请人工核对并更新对应 Spec")
    if args.json: payload = reports if len(reports) > 1 else reports[0]; print(dumps(payload))
    return 0 if exit_ok else 1
if __name__ == "__main__": raise SystemExit(main())
