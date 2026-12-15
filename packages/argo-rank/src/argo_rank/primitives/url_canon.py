# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2026 taxueseek
"""Canonical URL normalization and tracking-parameter stripping."""
from __future__ import annotations

import re
from functools import lru_cache
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

__all__ = ["canonical_url", "TRACKING_PARAMS", "is_tracking_param"]

TRACKING_PARAMS: frozenset[str] = frozenset({
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "utm_id", "utm_name", "utm_cid", "utm_reader", "utm_referrer",
    "utm_social", "utm_social_type", "utm_brand", "utm_adgroup",
    "gclid", "gclsrc", "dclid", "wbraid", "gbraid", "gad_source",
    "fbclid", "msclkid", "yclid", "twclid", "ttclid", "igshid", "igsh",
    "mc_cid", "mc_eid", "_ga", "_gl", "_hsenc", "_hsmi", "vero_id",
    "oly_anon_id", "oly_enc_id", "s_kwcid", "ef_id", "cmpid", "campaign",
    "spm", "scm", "share_token", "share_medium", "share_source", "share_plat",
    "share_tag", "share_session_id", "share_from", "share_scene",
    "from_source", "from_spmid", "from_spmid2", "vd_source", "unique_k",
    "buvid", "buvid3", "buvid4", "up_id", "seid", "spmid", "timestamp",
    "wxshare", "weibo_id", "share_referer", "share_object_id",
    "ref", "ref_src", "ref_url", "refer", "referer", "referrer",
    "source", "from", "src", "cmp", "camp", "srsltid",
    "clickid", "click_id", "clicktime", "scid", "scene", "sessionid",
    "trace", "trace_id", "track", "tracking_id", "trk", "trkcampaign",
    "si", "vl",
})

_MOBILE_PREFIX_RE = re.compile(r"^(?:m|mobile|amp)\.", re.I)
_WWW_PREFIX_RE = re.compile(r"^www\d*\.", re.I)
_PCT_RE = re.compile(r"%[0-9a-fA-F]{2}")
_DEFAULT_PORTS = {"http": "80", "https": "443", "": ""}
_UNRESERVED = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")


def is_tracking_param(name: str) -> bool:
    """Return True if query parameter name is a known tracking parameter."""
    if not name:
        return False
    low = name.lower()
    if low in TRACKING_PARAMS:
        return True
    return low.startswith("utm_")


def _normalize_pct_escape(value: str) -> str:
    if "%" not in value:
        return value
    value = _PCT_RE.sub(lambda m: m.group(0).upper(), value)
    out: list[str] = []
    i = 0
    while i < len(value):
        ch = value[i]
        if ch == "%" and i + 2 < len(value):
            hexpart = value[i + 1 : i + 3]
            try:
                decoded = chr(int(hexpart, 16))
            except ValueError:
                out.append(ch)
                i += 1
                continue
            if decoded in _UNRESERVED:
                out.append(decoded)
            else:
                out.append("%" + hexpart)
            i += 3
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _collapse_slashes(path: str) -> str:
    if not path or "//" not in path:
        return path
    return re.sub(r"/{2,}", "/", path)


@lru_cache(maxsize=4096)
def canonical_url(
    url: str,
    *,
    fold_scheme: bool = True,
    fold_www: bool = True,
    fold_mobile: bool = True,
    drop_tracking: bool = True,
    drop_fragment: bool = True,
    strip_trailing_slash: bool = True,
    sort_query: bool = True,
    drop_query: bool = False,
) -> str:
    """Normalize a URL into a stable deduplication key."""
    if not url:
        return ""
    raw = str(url).strip()
    if not raw:
        return ""
    try:
        p = urlparse(raw)
    except ValueError:
        return raw
    orig_scheme = (p.scheme or "").lower()
    if orig_scheme not in ("http", "https", ""):
        return raw
    if not orig_scheme and not (p.netloc or ""):
        return raw
    scheme = orig_scheme
    if fold_scheme or not scheme:
        scheme = "https"
    host = (p.netloc or "").lower()
    if "@" in host:
        host = host.rsplit("@", 1)[-1]
    if ":" in host and not host.startswith("["):
        h, _, port = host.rpartition(":")
        if port.isdigit() and _DEFAULT_PORTS.get(orig_scheme, "") == port:
            host = h
    for enabled_flag, prefix_re in ((fold_www, _WWW_PREFIX_RE), (fold_mobile, _MOBILE_PREFIX_RE)):
        if not enabled_flag:
            continue
        stripped = prefix_re.sub("", host)
        if stripped != host and stripped.count(".") >= 1:
            host = stripped
    path = _normalize_pct_escape(_collapse_slashes(p.path or ""))
    if strip_trailing_slash and path not in ("", "/") and path.endswith("/"):
        path = path.rstrip("/")
    query = ""
    if not drop_query and p.query:
        pairs = parse_qsl(p.query, keep_blank_values=True)
        if drop_tracking:
            pairs = [(k, v) for k, v in pairs if not is_tracking_param(k)]
        if sort_query:
            pairs.sort(key=lambda kv: (kv[0], kv[1]))
        norm = [(_normalize_pct_escape(k), _normalize_pct_escape(v)) for k, v in pairs]
        query = urlencode(norm)
    fragment = "" if drop_fragment else (p.fragment or "")
    return urlunparse((scheme, host, path, p.params or "", query, fragment))
