#!/usr/bin/env python3
"""intent_router.py — 高层意图路由（--intent）。"""
from __future__ import annotations
from typing import Any, Callable
SUPPORTED_INTENTS: tuple[str, ...] = ("news", "academic", "social", "image-reverse", "calc", "job")
_REVERSE_IMAGE_CANDIDATES: tuple[str, ...] = ("deepseek_visual", "animetrace", "tracemoe", "saucenao", "google_lens", "byted_global_visual")
_PAID_REVERSE_IMAGE_ENGINES: frozenset[str] = frozenset({"deepseek_visual"})
_INTENT_BOOST: dict[str, list[str]] = {"academic": ["arxiv", "openalex", "semantic_scholar", "local_pubmed"], "social": ["anysearch", "reddit", "zhihu", "hackernews"], "news_fallback": ["anysearch", "google_news", "em_global_news", "cn_ai_news"]}
def _default_get_engines() -> dict[str, dict[str, Any]]:
    from config import get_engines
    return get_engines()
def _default_missing_env(engine_id: str, spec: dict[str, Any] | None) -> list[str]:
    from engine_env import missing_env_for
    return missing_env_for(engine_id, spec)
def _default_quota_available(engine_id: str, mode: str) -> bool:
    from quota import get_quota_manager
    return get_quota_manager().is_available(engine_id, mode=mode)
def _engine_ready(engine_id: str, engines_cfg: dict[str, dict[str, Any]], mode: str, check_env: Callable[[str, dict[str, Any] | None], list[str]], check_quota: Callable[[str, str], bool]) -> tuple[bool, str]:
    spec = engines_cfg.get(engine_id)
    if not isinstance(spec, dict) or not spec.get("enabled", True): return False, f"{engine_id} 未启用"
    missing = check_env(engine_id, spec)
    if missing: return False, f"{engine_id} 缺少环境变量 {', '.join(missing)}"
    if not check_quota(engine_id, mode): return False, f"{engine_id} 配额或月度预算已耗尽"
    return True, ""
def resolve_intent(intent: str, *, engine: str = "auto", domain: str | None = None, depth: str = "fast", mode: str = "auto", get_engines_fn: Callable[[], dict[str, dict[str, Any]]] | None = None, check_env_fn: Callable[[str, dict[str, Any] | None], list[str]] | None = None, check_quota_fn: Callable[[str, str], bool] | None = None) -> dict[str, Any]:
    """将高层意图解析为 (engine, domain, depth) 与可审计的降级说明。"""
    if intent not in SUPPORTED_INTENTS: raise ValueError(f"不支持的意图 {intent!r}，可选: {', '.join(SUPPORTED_INTENTS)}")
    explicit_engine = bool(engine and engine != "auto"); resolved_engine = engine or "auto"; resolved_domain = domain or None; resolved_depth = depth or "fast"; degraded = False; reason = ""
    warnings: list[str] = []
    if intent == "academic":
        if not resolved_domain: resolved_domain = "academic"
        if resolved_depth == "fast": resolved_depth = "deep"
        boost = None if explicit_engine else list(_INTENT_BOOST["academic"]); reason = ("学术多源模式（depth=deep，引擎前置 arxiv/openalex/" "semantic_scholar/local_pubmed）")
        if explicit_engine: warnings.append(f"--engine {engine} 覆盖了 --intent {intent} 的默认多源路由")
        return _pack(intent, resolved_engine, resolved_domain, resolved_depth, degraded, reason, explicit_engine, warnings, engines_boost=boost)
    if intent == "social":
        if not resolved_domain: resolved_domain = "social"
        boost = None if explicit_engine else list(_INTENT_BOOST["social"]); reason = ("社交意图（引擎前置 anysearch/reddit/zhihu/hackernews；" "domain 不参与选源，仅隔离缓存键）")
        if explicit_engine: warnings.append(f"--engine {engine} 覆盖了 --intent {intent} 的默认多源路由")
        return _pack(intent, resolved_engine, resolved_domain, resolved_depth, degraded, reason, explicit_engine, warnings, engines_boost=boost)
    if intent == "job":
        if explicit_engine:
            warnings.append(f"--engine {engine} 覆盖了 --intent {intent} 的招聘管线路由")
            return _pack(intent, resolved_engine, resolved_domain, resolved_depth, False, f"已由显式 --engine {engine} 覆盖", True, warnings)
        reason = "招聘意图：走 argo job 独立管线（官方直连 + 平台白名单聚合，不在 327 引擎注册表内）"
        return _pack(intent, "job", "job", resolved_depth, False, reason, False, warnings)
    if explicit_engine:
        warnings.append(f"--engine {engine} 覆盖了 --intent {intent} 的默认引擎选择")
        if intent == "news" and not resolved_domain: resolved_domain = "news"
        return _pack(intent, resolved_engine, resolved_domain, resolved_depth, False, f"已由显式 --engine {engine} 覆盖", True, warnings)
    engines_cfg = (get_engines_fn or _default_get_engines)(); check_env = check_env_fn or _default_missing_env; check_quota = check_quota_fn or _default_quota_available
    engines_boost: list[str] | None = None
    if intent == "news":
        from paid_policy import paid_search_enabled
        if mode in ("fast", "budget") or not paid_search_enabled():
            policy = f"mode={mode}" if mode in ("fast", "budget") else "ARGO_PAID_SEARCH=off"
            degraded = True
            resolved_domain = resolved_domain or "news"
            engines_boost = list(_INTENT_BOOST["news_fallback"])
            reason = f"{policy} 跳过付费时事源 deepseek_search，已降级为免费新闻优先路由"
            warnings.append(f"[intent:news] {reason}")
        else:
            ok, why = _engine_ready("deepseek_search", engines_cfg, mode, check_env, check_quota)
            if ok: resolved_engine = "deepseek_search"; reason = "时事意图自动命中 deepseek_search（密钥与预算均可用）"
            else:
                degraded = True; resolved_domain = resolved_domain or "news"; engines_boost = list(_INTENT_BOOST["news_fallback"]); reason = f"{why}，已降级为新闻优先自动路由（domain=news）"
                warnings.append(f"[intent:news] {reason}")
    elif intent == "image-reverse":
        from paid_policy import paid_search_enabled
        allow_paid = mode not in ("fast", "budget") and paid_search_enabled()
        usable: list[str] = []
        block_reasons: list[str] = []
        for cand in _REVERSE_IMAGE_CANDIDATES:
            if cand in _PAID_REVERSE_IMAGE_ENGINES and not allow_paid:
                policy = f"mode={mode}" if mode in ("fast", "budget") else "ARGO_PAID_SEARCH=off"
                block_reasons.append(f"{policy} 跳过付费反搜图源 {cand}")
                continue
            ok, why = _engine_ready(cand, engines_cfg, mode, check_env, check_quota)
            if ok: usable.append(cand)
            elif why: block_reasons.append(why)
        if usable:
            chosen = usable[:2]
            resolved_engine = ",".join(chosen)
            reason = f"反搜图自动选取可用源: {resolved_engine}"
        else:
            degraded = True
            reason = f"反搜图候选源均不可用（{'; '.join(block_reasons[:3])}），已降级为自动路由"
            warnings.append(f"[intent:image-reverse] {reason}")
    elif intent == "calc":
        ok, why = _engine_ready("wolframalpha", engines_cfg, mode, check_env, check_quota)
        if ok: resolved_engine = "wolframalpha"; reason = "计算意图自动命中 wolframalpha"
        else:
            degraded = True; reason = f"{why}，已降级为自动路由"
            warnings.append(f"[intent:calc] {reason}")
    return _pack(intent, resolved_engine, resolved_domain, resolved_depth, degraded, reason, False, warnings, engines_boost=engines_boost)
def _pack(intent: str, engine: str, domain: str | None, depth: str, degraded: bool, reason: str, overridden: bool, warnings: list[str], *, engines_boost: list[str] | None = None) -> dict[str, Any]:
    return {"intent": intent, "engine": engine, "domain": domain, "depth": depth, "engines_boost": engines_boost, "degraded": degraded, "reason": reason, "overridden_by_engine": overridden, "warnings": warnings}
