"""Agent-Native 输出瘦身、YAML-Compact 序列化与自描述 Schema 契约。

独立模块职责：
1. compact_for_yaml：在 _strip_for_agent 基础上做无损去重（消除 web_results 与 results
   完全重复的副本、省略空容器与冗余 profiling），压缩上下文体积；
2. dumps_yaml_compact：零外部依赖的紧凑 YAML 序列化器，省去 JSON 标点符号 Token；
3. build_search_schema：毫秒级返回 argo search 的自描述参数与契约，减少误调用。
"""
from __future__ import annotations

import json
import re
from typing import Any

_YAML_SPECIAL_PREFIX = set("-?:,[]{}#&*!|>'\"%@`")
_YAML_RESERVED = {
    "true", "false", "null", "none", "yes", "no", "on", "off",
    "y", "n", "~",
}
_NUM_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")


def _needs_quotes(s: str) -> bool:
    if not s:
        return True
    if s[0].isspace() or s[-1].isspace():
        return True
    if s[0] in _YAML_SPECIAL_PREFIX:
        return True
    if s.lower() in _YAML_RESERVED or _NUM_RE.match(s):
        return True
    if any(ch in s for ch in ("\n", "\r", "\t", ": ", " #", "\x00")):
        return True
    if s.endswith(":"):
        return True
    return False


def _format_scalar(val: Any) -> str:
    if val is None:
        return "null"
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, (int, float)):
        return str(val)
    s = str(val)
    if not _needs_quotes(s):
        return s
    # 单引号在无需转义控制字符时最省 Token；含控制字符退回 JSON 双引号
    if not any(ord(ch) < 32 for ch in s):
        return "'" + s.replace("'", "''") + "'"
    return json.dumps(s, ensure_ascii=False)


def _is_scalar(val: Any) -> bool:
    return val is None or isinstance(val, (bool, int, float, str))


def _dump_lines(val: Any, indent: int, out: list[str]) -> None:
    pad = " " * indent
    if _is_scalar(val):
        out.append(f"{pad}{_format_scalar(val)}")
        return
    if isinstance(val, list):
        if not val:
            out.append(f"{pad}[]")
            return
        for item in val:
            if _is_scalar(item):
                out.append(f"{pad}- {_format_scalar(item)}")
            elif isinstance(item, dict):
                if not item:
                    out.append(f"{pad}- {{}}")
                    continue
                first = True
                for k, v in item.items():
                    prefix = f"{pad}- " if first else f"{pad}  "
                    first = False
                    _emit_kv(prefix, str(k), v, indent + 2, out)
            else:
                out.append(f"{pad}-")
                _dump_lines(item, indent + 2, out)
        return
    if isinstance(val, dict):
        if not val:
            out.append(f"{pad}{{}}")
            return
        for k, v in val.items():
            _emit_kv(pad, str(k), v, indent, out)
        return
    out.append(f"{pad}{_format_scalar(str(val))}")


def _emit_kv(prefix: str, key: str, val: Any, base_indent: int, out: list[str]) -> None:
    k_str = _format_scalar(key)
    if _is_scalar(val):
        out.append(f"{prefix}{k_str}: {_format_scalar(val)}")
        return
    if isinstance(val, list):
        if not val:
            out.append(f"{prefix}{k_str}: []")
            return
        if all(_is_scalar(x) for x in val) and len(val) <= 6:
            parts = [_format_scalar(x) for x in val]
            # 流式上下文里 `,` 是分隔符、`[]{}` 是容器记号、`: ` / 尾 `:` / `#` 会
            # 触发映射或注释解析：任一项含这些记号必须退块状，否则会被下游 yaml
            # 静默错拆或错解析为 dict。块状 plain scalar 允许串中逗号，无需引号。
            def _unsafe_flow(part: str) -> bool:
                if any(ch in part for ch in ",[]{}#"):
                    return True
                if ": " in part or part.endswith(":"):
                    return True
                return False

            if len(", ".join(parts)) <= 72 and not any(_unsafe_flow(p) for p in parts):
                out.append(f"{prefix}{k_str}: [{', '.join(parts)}]")
                return
        out.append(f"{prefix}{k_str}:")
        _dump_lines(val, base_indent + 2, out)
        return
    if isinstance(val, dict):
        if not val:
            out.append(f"{prefix}{k_str}: {{}}")
            return
        out.append(f"{prefix}{k_str}:")
        _dump_lines(val, base_indent + 2, out)
        return
    out.append(f"{prefix}{k_str}: {_format_scalar(str(val))}")


def dumps_yaml_compact(data: Any) -> str:
    """将结构化数据序列化为紧凑、零额外依赖的 YAML 文本。"""
    out: list[str] = []
    _dump_lines(data, 0, out)
    return "\n".join(out)


_PRIMARY_HOST_PREFIXES = (
    "docs.", "doc.", "developer.", "developers.", "api.", "spec.", "learn.",
    "man7.", "pkg.go.dev", "docs.rs", "pypi.org", "npmjs.com",
)
_COMMUNITY_HOST_PREFIXES = ("blog.", "forum.", "bbs.", "discuss.", "community.")
_NEWS_HOST_PREFIXES = ("news.",)
_YAML_BOILERPLATE_LIMITATIONS = frozenset({
    "daily tier: direct search; no pre-confirm gate",
    "Do not treat engagement metrics as factual correctness.",
})
_PRIMARY_HOSTS = {
    "github.com", "arxiv.org", "acm.org", "ieee.org", "nature.com",
    "science.org", "pubmed.ncbi.nlm.nih.gov", "pmc.ncbi.nlm.nih.gov",
    "python.org", "sqlite.org", "rust-lang.org", "golang.org",
    "developer.mozilla.org", "w3.org", "ietf.org", "rfc-editor.org",
    "wikipedia.org", "en.wikipedia.org", "zh.wikipedia.org",
    "openai.com", "anthropic.com", "deepmind.google", "cloud.google.com",
    "ai.google.dev", "kubernetes.io", "postgresql.org", "git-scm.com",
    "nobelprize.org", "readthedocs.io", "models.dev",
}
_COMMUNITY_HOSTS = {
    "blog.csdn.net", "csdn.net", "agent.csdn.net", "cnblogs.com",
    "my.oschina.net", "oschina.net", "juejin.cn", "zhihu.com",
    "zhuanlan.zhihu.com", "segmentfault.com", "jianshu.com", "v2ex.com",
    "reddit.com", "old.reddit.com", "stackoverflow.com", "stackexchange.com",
    "medium.com", "dev.to", "hashnode.dev", "x.com", "twitter.com",
    "xiaohongshu.com", "weibo.com", "tieba.baidu.com", "news.ycombinator.com",
}
_NEWS_HOSTS = {
    "reuters.com", "bloomberg.com", "apnews.com", "bbc.com", "bbc.co.uk",
    "nytimes.com", "wsj.com", "ft.com", "cnbc.com", "techcrunch.com",
    "theverge.com", "arstechnica.com", "wired.com", "36kr.com", "ithome.com",
    "infoq.cn", "infoq.com", "caixin.com", "thepaper.cn", "xinhuanet.com",
}


def classify_source_tier(url: str) -> str | None:
    """按域名把结果归入极简三层（primary / news / community），无法判定返回 None。"""
    if not url or "://" not in url:
        return None
    try:
        host = url.split("://", 1)[1].split("/", 1)[0].split(":", 1)[0].lower()
    except Exception:
        return None
    if host.startswith("www."):
        host = host[4:]
    if not host:
        return None
    if host in _COMMUNITY_HOSTS or any(host.endswith("." + h) for h in _COMMUNITY_HOSTS):
        return "community"
    if host in _NEWS_HOSTS or any(host.endswith("." + h) for h in _NEWS_HOSTS):
        return "news"
    if host.startswith(_COMMUNITY_HOST_PREFIXES):
        return "community"
    if host.startswith(_NEWS_HOST_PREFIXES):
        return "news"
    if (
        host in _PRIMARY_HOSTS
        or any(host.endswith("." + h) for h in _PRIMARY_HOSTS)
        or host.startswith(_PRIMARY_HOST_PREFIXES)
        or host.endswith((".gov", ".gov.cn", ".edu", ".edu.cn", ".ac.uk", ".ac.jp"))
    ):
        return "primary"
    return None


def _slim_yaml_result(item: Any) -> Any:
    """为单条结果补充轻量 source_tier，并省略对 Agent 无增量的静态默认值。"""
    if not isinstance(item, dict):
        return item
    out = dict(item)
    if "source_tier" not in out:
        tier = classify_source_tier(str(out.get("url") or ""))
        if tier:
            out["source_tier"] = tier
    if out.get("fetch_suggested") is False:
        out.pop("fetch_suggested", None)
    return out


def compact_for_yaml(agent_payload: dict[str, Any]) -> dict[str, Any]:
    """在 _strip_for_agent 基础上执行无损去重与紧凑化。

    1. 当 local_results 为空且 web_results 与 results 的 URL 序一致时，省略重复的
       web_results、空的 local_results 与冗余 facets；
    2. 省略空列表/空字典（errors/failures）及常态零信息样板字段
       （login_hint.needs_login=false、无异常时的 funnel/status/fetch_required、
       与 results URL 完全重复的 evidence_loop.suggested）；
    3. 为每条结果补充轻量 source_tier（primary/news/community），将详细 timing
       折叠为单行关键摘要（elapsed_ms/engines_run）。
    """
    out: dict[str, Any] = {}
    results = agent_payload.get("results") or []
    local_results = agent_payload.get("local_results")
    web_results = agent_payload.get("web_results")

    has_local = bool(local_results)
    same_web = (
        isinstance(web_results, list)
        and len(web_results) == len(results)
        and [r.get("url") for r in web_results if isinstance(r, dict)]
        == [r.get("url") for r in results if isinstance(r, dict)]
    )
    has_results = bool(results)
    has_engines_used = bool(agent_payload.get("engines_used"))

    for k, v in agent_payload.items():
        if v is None:
            continue
        if k in ("errors", "failures") and not v:
            continue
        if k == "local_results" and not has_local:
            continue
        if k == "web_results" and not has_local and same_web:
            continue
        if k == "facets" and not has_local and same_web:
            continue
        if k == "login_hint" and isinstance(v, dict) and not v.get("needs_login"):
            continue
        if k == "status" and v == "completed":
            continue
        if k == "fetch_required" and v is False:
            continue
        if k == "local_seek_skipped" and not has_local and not agent_payload.get("local_seek_skip_reason"):
            continue
        if k in ("engine", "engines") and has_engines_used:
            continue
        if k == "funnel" and has_results and isinstance(v, dict) and not v.get("serp_dropped"):
            continue
        if k == "evidence_loop" and isinstance(v, dict):
            if (
                not agent_payload.get("fetch_required")
                and not v.get("high_consequence_domain")
                and not v.get("verified_count")
            ):
                continue
            ev = {ek: ev_v for ek, ev_v in v.items() if ek != "suggested"}
            if ev:
                out[k] = ev
            continue
        if k == "limitations" and isinstance(v, list):
            kept = [x for x in v if x not in _YAML_BOILERPLATE_LIMITATIONS]
            if kept:
                out[k] = kept
            continue
        if k == "meta" and isinstance(v, dict):
            unc = v.get("uncertainty")
            if (
                len(v) == 1
                and isinstance(unc, dict)
                and unc.get("level") == "low"
                and not unc.get("notes")
            ):
                continue
        if k == "results" and isinstance(v, list):
            out[k] = [_slim_yaml_result(r) for r in v]
            continue
        if k == "timing" and isinstance(v, dict):
            compact_t: dict[str, Any] = {}
            if "elapsed_ms" in v:
                compact_t["elapsed_ms"] = v["elapsed_ms"]
            disp = v.get("dispatch")
            if isinstance(disp, dict) and "engines_run" in disp:
                compact_t["engines_run"] = disp["engines_run"]
            if compact_t:
                out[k] = compact_t
            continue
        out[k] = v
    return out


def build_search_schema() -> dict[str, Any]:
    """返回 argo search 的自描述契约（零网络开销，供 Agent 首轮自检）。"""
    return {
        "command": "argo search <query>",
        "output_modes": {
            "--yaml": "Agent 推荐：紧凑 YAML + 无损去重（比 --agent 省约 60% Token）",
            "--agent": "等价于 --json --fields agent（向后兼容 JSON 管道）",
            "--json --envelope": "全量溯源视图（含 candidates/sources/coverage）",
        },
        "key_flags": {
            "-n": "结果数（建议 <=10）",
            "--mode": ["fast", "auto", "deep", "budget"],
            "--intent": ["news", "academic", "social", "image-reverse", "calc"],
            "--verify [N]": "抓取 top-N 正文并回填证据分",
            "--numverify [N]": "比对摘要数字与原文一致性",
            "--since / --until": "时间窗过滤（如 7d / 2026-08-01）",
            "--no-cache": "跳过缓存强制实时查询",
        },
        "mutex_rules": [
            "--yaml 与 --json / --envelope / --fields full 互斥",
            "--agent 与 --envelope / --fields full 互斥",
        ],
        "result_fields": [
            "title", "url", "snippet", "source", "score",
            "published_at", "fetch_suggested", "upstream",
        ],
    }
