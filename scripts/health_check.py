#!/usr/bin/env python3
"""health_check.py — 引擎健康检查（v2.1 新增，替代 health_probe.py）"""
from __future__ import annotations
import logging, os, sys, time
from pathlib import Path
from typing import Any
SCRIPT_DIR = Path(__file__).parent
sys.path.insert(0, str(SCRIPT_DIR))
from argo_engine_registry import get_registry
from net_proxy import open_url  # 出口调度唯一入口（issue #13 同类修复）
from cli_io import dumps
logger = logging.getLogger("argo.health_check")
if not logger.handlers: logger.setLevel(logging.WARNING); logger.addHandler(logging.StreamHandler())
PROBE_TIMEOUT = 5.0
HEALTH_TTL = 300  # 5 分钟
ANTI_BOT_MARKERS = ["captcha", "recaptcha", "robot", "robots", "cloudflare", "challenge", "blocked", "verification", "please verify", "access denied", "too many requests", "rate limit", "enable javascript", "checking your browser", "ddos-guard", "perimeterx", "arkose"]
def _detect_anti_bot(text: str) -> bool:
    if not text or len(text.strip()) < 100: return True
    text_lower = text.lower(); return any(marker in text_lower for marker in ANTI_BOT_MARKERS)
def check_http_engine(name: str, url: str, spec: dict) -> dict:
    """检查 HTTP/HTML 引擎健康状态。"""
    import urllib.request
    result = {"available": False, "latency_ms": 0, "error": None}
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"})
        t0 = time.time()
        with open_url(req, timeout=PROBE_TIMEOUT) as resp:
            content = resp.read().decode("utf-8", errors="replace"); result["latency_ms"] = round((time.time() - t0) * 1000, 1)
            if _detect_anti_bot(content): result["error"] = "anti_bot_detected"; return result
            container = spec.get("parse_container")
            if container and content:
                try:
                    from bs4 import BeautifulSoup
                    soup = BeautifulSoup(content, "html.parser")
                    if not soup.select(container): result["error"] = "parse_container_not_found"; return result
                except Exception:
                    pass
            result["available"] = True
    except Exception as e:
        result["error"] = str(e)[:200]
    return result
def check_engine(name: str) -> dict:
    """检查单个引擎健康状态。"""
    registry = get_registry(); engines = registry.get_local_search_engines(); spec = engines.get(name)
    if not spec: return {"available": False, "error": "engine_not_found"}
    url = spec.get("url", "")
    if not url: return {"available": False, "error": "no_url"}
    return check_http_engine(name, url, spec)
def _record_health(registry, name: str, result: dict) -> None:
    available = bool(result.get("available"))
    registry.update_health(name, available, **{k: v for k, v in result.items() if k != "available"})
def check_category(category: str) -> dict[str, dict]:
    """检查整个分类的引擎。"""
    registry = get_registry(); engines = registry.get_local_search_engines(); results = {}
    for name, spec in engines.items():
        cats = spec.get("categories", [])
        if isinstance(cats, str): cats = [cats]
        if category not in cats: continue
        url = spec.get("url", "")
        if url: result = check_http_engine(name, url, spec); results[name] = result; _record_health(registry, name, result)
    return results
def check_all() -> dict[str, dict]:
    """全量检查所有 local-search 子引擎。"""
    registry = get_registry(); engines = registry.get_local_search_engines(); results = {}
    for name, spec in engines.items():
        if not spec.get("enabled", True): continue
        url = spec.get("url", "")
        if not url: continue
        result = check_http_engine(name, url, spec); results[name] = result; _record_health(registry, name, result)
    return results
def is_available(name: str) -> bool:
    """查询引擎是否可用（带 TTL 缓存）。"""
    try:
        from circuit_breaker import get_breaker
        _bk = get_breaker()
        if hasattr(_bk, "is_dispatchable"):
            if not _bk.is_dispatchable(name): return False
        else:
            allowed, _ = _bk.allow(name)
            if not allowed: return False
    except Exception:
        pass
    registry = get_registry(); return registry.is_available(name)
def main():
    import argparse
    parser = argparse.ArgumentParser(description="Argo 引擎健康检查"); parser.add_argument("--engine", help="检查单个引擎"); parser.add_argument("--category", help="检查整个分类"); parser.add_argument("--all", action="store_true", help="全量检查")
    args = parser.parse_args()
    if args.engine:
        result = check_engine(args.engine)
        print(dumps({args.engine: result}))
    elif args.category: results = check_category(args.category); print(dumps(results))
    elif args.all:
        results = check_all(); available = sum(1 for r in results.values() if r.get("available"))
        print(f"检查完成: {available}/{len(results)} 可用")
        for name, r in results.items():
            status = "✅" if r.get("available") else "❌"
            print(f"  {status} {name}: {r.get('latency_ms', 0)}ms {r.get('error', '')}")
    else:
        parser.print_help()
if __name__ == "__main__": main()
