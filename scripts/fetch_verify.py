"""fetch --verify：对已抓正文做证据核验并回填（search --verify 同语义的单篇版）。"""
from __future__ import annotations


def apply_verify(r: dict, url: str) -> dict:
    """对抓取结果 r 做证据核验：命中证据缓存回填吸收分，未命中以本次正文评分。

    失败不抛异常——核验是附加信息，抓取本身已成功时不因评分层故障翻红。
    """
    try:
        from evidence_loop import verify_results
        _fetched = dict(r)

        def _once_fetch(_url: str, max_chars: int = 8000, timeout: float = 4.0) -> dict:
            return _fetched

        _probe = [{"url": r.get("url") or url, "title": r.get("title") or ""}]
        _vout = verify_results(_probe, r.get("url") or url, fetch_fn=_once_fetch, top_k=1)
        _done = (_vout.get("verified") or [None])[0]
        _cached_ev = None
        if not _done and _vout.get("skipped_cached"):
            from evidence_loop import lookup_fetch_evidence
            _cached_ev = lookup_fetch_evidence(r.get("url") or url)
        _ev = _cached_ev or {}
        r["verify"] = {
            "verified": bool(_done) or bool(_ev),
            "absorption": (_done.get("post_absorption") if _done else _ev.get("absorption")),
            "content_ok": (_done.get("content_ok") if _done else _ev.get("content_ok")),
            "fetch_method": (_done.get("fetch_method") if _done else _ev.get("fetch_method")),
            "skipped_cached": _vout.get("skipped_cached", 0),
            "pending": _vout.get("pending") or [],
        }
        if _probe and _probe[0].get("post_fetch_absorption") is not None:
            r["post_fetch_absorption"] = _probe[0]["post_fetch_absorption"]
    except Exception as _e:
        r["verify"] = {"verified": False, "error": f"{type(_e).__name__}: {_e}"}
    return r
