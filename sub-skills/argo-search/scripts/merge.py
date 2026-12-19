#!/usr/bin/env python3
"""public 常规检索 + login 专业检索 的分析层融合。"""
from __future__ import annotations
import hashlib, json, sys
from pathlib import Path
from typing import Any
_CORE_SCRIPTS = Path(__file__).resolve().parents[3] / "scripts"
if str(_CORE_SCRIPTS) not in sys.path and _CORE_SCRIPTS.exists(): sys.path.insert(0, str(_CORE_SCRIPTS))
from url_canon import canonical_url as canonicalize_url  # noqa: E402,F401
def _items_from_payload(payload: dict[str, Any], *, partition: str) -> list[dict[str, Any]]:
    meta = {"search_partition": payload.get("search_partition") or partition, "runtime": payload.get("runtime") or ("login" if partition == "login" else "public"), "source": payload.get("source") or payload.get("engine") or "unknown", "login_state_used": bool(payload.get("login_state_used") or partition == "login"), "cache_eligible": payload.get("cache_eligible", partition != "login"), "merge_with_public_ok": payload.get("merge_with_public_ok", True)}
    out = [{**meta, "rank_in_source": i + 1, "title": r.get("title") or "", "url": (u := r.get("url") or ""), "canonical_url": canonicalize_url(u), "snippet": (r.get("snippet") or "")[:500], "kind": "serp"} for i, r in enumerate(payload.get("results") or []) if isinstance(r, dict)]
    if payload.get("content") or payload.get("fetch_method") == "browser":
        u = payload.get("url") or ""
        out.append({**meta, "rank_in_source": 0, "title": payload.get("title") or "", "url": u, "canonical_url": canonicalize_url(u), "snippet": (payload.get("content") or "")[:800], "word_count": payload.get("word_count"), "kind": "body", "quality": payload.get("quality")})
    if isinstance(d := payload.get("detail"), dict) and (d.get("content") or d.get("url")):
        u = d.get("url") or ""
        out.append({**meta, "rank_in_source": 0, "title": d.get("title") or "", "url": u, "canonical_url": canonicalize_url(u), "snippet": (d.get("content") or "")[:800], "kind": "body", "quality": d.get("quality")})
    return out
def merge_payloads(public: dict[str, Any] | None, login: dict[str, Any] | None, *, query: str | None = None) -> dict[str, Any]:
    pub, log_p = (public if isinstance(public, dict) else {}), (login if isinstance(login, dict) else {})
    pub_items, log_items = _items_from_payload(pub, partition="public"), _items_from_payload(log_p, partition="login")
    by_url: dict[str, list[dict]] = {}
    for it in pub_items + log_items:
        key = it.get("canonical_url") or it.get("url") or hashlib.sha256(json.dumps(it, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]
        by_url.setdefault(key, []).append(it)
    merged, conflicts = [], []
    for key, grp in by_url.items():
        parts = sorted({g.get("search_partition") for g in grp})
        if len(parts) > 1 and len(grp) >= 2:
            if len(titles := {(g.get("title") or "").strip() for g in grp}) > 1: conflicts.append({"canonical_url": key, "partitions": parts, "titles": list(titles)})
            merged.append({"canonical_url": key, "url": grp[0].get("url"), "partitions": parts, "variants": grp, "dual_sourced": True})
        else:
            g = grp[0]; merged.append({"canonical_url": key, "url": g.get("url"), "partitions": parts, "variants": grp, "dual_sourced": False, **{k: g.get(k) for k in ("title", "snippet", "kind", "source", "runtime", "login_state_used")}})
    out = {"schema": "argo_search_merge_v1", "query": query or pub.get("query") or log_p.get("query") or "", "public_count": len(pub_items), "login_count": len(log_items), "merged_count": len(merged), "dual_sourced_count": sum(1 for m in merged if m.get("dual_sourced")), "conflicts": conflicts, "merged": merged, "isolation": {"public_cache_eligible": True, "login_cache_eligible": False, "note": "login 结果禁止写入 public SearchCache；本对象仅供分析"}, "sources": {"public": {"engine": pub.get("engine"), "source": pub.get("source"), "count": pub.get("count") or len(pub_items)}, "login": {"engine": log_p.get("engine"), "source": log_p.get("source"), "runtime": log_p.get("runtime"), "count": log_p.get("count") or len(log_items)}}}
    try: from usage_log import emit; emit("merge", {"query": out["query"][:60], "public_count": out["public_count"], "login_count": out["login_count"], "merged_count": out["merged_count"], "dual_sourced_count": out["dual_sourced_count"], "conflicts": len(conflicts), "public_engine": pub.get("engine"), "login_engine": log_p.get("engine")})
    except Exception: pass
    return out
def load_json_file(path: str) -> dict[str, Any]:
    with open(path, encoding="utf-8") as f: data = json.load(f)
    if not isinstance(data, dict): raise ValueError(f"expected object JSON: {path}")
    return data
def main(argv: list[str] | None = None) -> None:
    import argparse
    ap = argparse.ArgumentParser(description="融合 public + login 搜索结果")
    ap.add_argument("--public", required=True); ap.add_argument("--login", required=True); ap.add_argument("--query", default=None)
    a = ap.parse_args(argv); print(json.dumps(merge_payloads(load_json_file(a.public), load_json_file(a.login), query=a.query), ensure_ascii=False, indent=2))
if __name__ == "__main__": main()
