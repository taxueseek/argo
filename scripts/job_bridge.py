#!/usr/bin/env python3
"""job_bridge.py — 招聘管线（argo job）与 argo search 的统一桥。

为什么不把招聘塞进引擎注册表：招聘是「向 41 个后端 fan-out + 去重 + 交叉印证 + 四维排序」
的编排管线，不是单源适配器；硬塞进引擎契约会污染 327 引擎口径与单源 canary 门禁。
本模块只做三件事，引擎注册表零改动：
1. 意图识别：detect_job_intent(query) 判断自由文本是否招聘意图（研究/元问题不误判）；
2. 查询拆分：split_query(query) 拆出职位词与地区词，交给 job.search(query, city=...)；
3. 契约统一：search(...) 调 job.search 后转成 argo search 的统一响应形状
   （engine=job / domain=job / outcome / truncated / funnel / limitations + 复用 SearchCache），
   CLI（search_cli）与 MCP（mcp_handlers domain=job）共用同一份交付契约。
"""
from __future__ import annotations

import re
import time
from typing import Any

JOB_DOMAIN = "job"
JOB_ENGINE = "job"
JOB_CACHE_TTL = 1800  # 岗位列表 30 分钟内复用；时效查询另有 REALTIME_TTL_CAP
# 缓存整包（不按 -n 截断），由调用方 limit 裁剪；SearchCache 软命中要求 _max_results >= 请求值
JOB_CACHE_MAX_RESULTS = 10**6

_JOB_CN_RE = re.compile(r"招聘|求职|找工作|找活|岗位|职位|校招|社招|内推|在招|招人|诚聘|急聘")
_JOB_EN_RE = re.compile(r"(?i)\b(?:jobs?|hiring|vacanc(?:y|ies)|job\s+openings?|job\s+search|recruit(?:ment|ing)?)\b")
# 研究/元问题（问行业、问怎么写、问平台）：不是「找岗位」，不得抢路由。
# 这里只放「整句语义就是问信息」的强信号词；职位名内嵌词（数据/分析/系统/平台/软件）
# 另置 _JOB_SOFT_META_RE，避免「软件工程师」「数据分析师」被当成元问题（2026-12-31 修）。
_JOB_META_RE = re.compile(
    r"(?i)(报告|研究|趋势|市场规模|政策|法规|新闻|资讯|百科|定义|是什么|为什么|怎么|如何|"
    r"区别|对比|排行|排名|榜单|平均工资|就业形势|失业率|论文|股价|财报|评测|教程|攻略|指南|有哪些|哪个好|网站|app)"
)
# 职位名内嵌词：单独出现可能是元问题（「数据 招聘」），与职位词共现时是职位名的一部分。
_JOB_SOFT_META_RE = re.compile(r"(?i)(数据|分析|系统|平台|软件)")
_JOB_ROLE_RE = re.compile(
    r"(?:工程师|分析师|开发|经理|设计师|架构师|程序员|研究员|专员|主管|总监|顾问|实习生|"
    r"技师|护士|会计|律师|教师|运营|销售|产品|测试|运维|算法)"
)
_JOB_FILLER_RE = re.compile(
    r"(?i)^(招聘|求职|找工作|找活|岗位|职位|校招|社招|内推|在招|招人|诚聘|急聘|招聘信息|最新招聘|"
    r"jobs?|hiring|vacanc(?:y|ies)|openings?|recruitment|recruiting|careers?|in)$"
)


def _clean_token(tok: str) -> str:
    return tok.strip("，,。.！!？?；;:：、")


def _is_city(token: str) -> bool:
    """单词地区判定：交给 job.region_words（唯一真源）——已知城市/国家/别名展开后 >1 个词。"""
    import job
    t = _clean_token(token)
    if len(t) < 2 or " " in t:
        return False
    return len(job.region_words(t)) > 1


def _is_city_phrase(pair: str) -> bool:
    """双词地区判定（New York / Hong Kong）：大小写不敏感匹配地区索引，防「AI Engineer」误拼。"""
    import job
    if job._INDEX is None:
        job._INDEX = job._build_index()
    if pair not in job._INDEX:
        low = pair.lower()
        if not any(k.lower() == low for k in job._INDEX if " " in k):
            return False
    return len(job.region_words(pair)) > 1


def _is_filler(token: str) -> bool:
    return bool(_JOB_FILLER_RE.match(_clean_token(token)))


def split_query(query: str) -> tuple[str, str]:
    """把自由文本拆成 (职位词, 地区词)。相邻双词地区（New York / Hong Kong）优先整体识别。"""
    tokens = [t for t in (_clean_token(x) for x in (query or "").split()) if t]
    used = [False] * len(tokens)
    city_tokens: list[str] = []
    i = 0
    while i < len(tokens):
        if i + 1 < len(tokens):
            pair = f"{tokens[i]} {tokens[i + 1]}"
            if _is_city_phrase(pair):
                city_tokens.append(pair)
                used[i] = used[i + 1] = True
                i += 2
                continue
        if _is_city(tokens[i]):
            city_tokens.append(tokens[i])
            used[i] = True
        i += 1
    role = [t for j, t in enumerate(tokens) if not used[j] and not _is_filler(t)]
    return " ".join(role).strip(), " ".join(city_tokens).strip()


def detect_job_intent(query: str) -> tuple[bool, str]:
    """自由文本招聘意图判定。返回 (是否招聘, 自明原因)；研究/元问题与裸「招聘」不命中。"""
    q = (query or "").strip()
    if not q or _JOB_META_RE.search(q):
        return False, ""
    # 内嵌词只在无职位词时否决：软件工程师/数据分析师/系统工程师是职位，不是元问题。
    if _JOB_SOFT_META_RE.search(q) and not _JOB_ROLE_RE.search(q):
        return False, ""
    m_cn = _JOB_CN_RE.search(q)
    m_en = _JOB_EN_RE.search(q)
    if not m_cn and not m_en:
        return False, ""
    role, city = split_query(q)
    if not role:
        return False, ""
    if m_cn:
        why = f"招聘意图：命中关键词「{m_cn.group(0)}」+ 职位词「{role}」" + (f" + 地区「{city}」" if city else "")
        return True, why
    if not city:
        return False, ""  # 英文必须有地区词，防 "Steve Jobs" / "job satisfaction" 类误判
    return True, f"招聘意图：命中关键词「{m_en.group(0)}」+ 地区「{city}」"


def _option_suffix(*, engine: str, platforms: str, loose: bool, edu: str, fetch_n: int,
                   n: int = 0, local_only: bool = False) -> str:
    """把影响结果的选项编码进缓存 engine 键，防不同选项互相命中。

    ``n`` 是传给上游的召回条数（不是输出裁剪 limit）：缓存整包按 n 抓取，键里漏掉 n
    时先查 n=3 再查 n=10 会命中只有 3 条的旧包（2027-01-02 实测）。``local_only``
    只影响详情页抓取车道，同样改变结果，必须进键。
    """
    parts = [f"engine={engine}"]
    if platforms:
        parts.append(f"platforms={platforms}")
    if loose:
        parts.append("loose=1")
    if edu:
        parts.append(f"edu={edu}")
    if fetch_n:
        parts.append(f"fetch={fetch_n}")
    if n:
        parts.append(f"n={int(n)}")
    if local_only:
        parts.append("local_only=1")
    return "|" + "|".join(parts)


def _unify_row(row: dict[str, Any]) -> dict[str, Any]:
    out = dict(row)
    out.setdefault("source", row.get("platform") or row.get("backend") or JOB_ENGINE)
    if row.get("date"):
        out.setdefault("published_at", row["date"])
    if row.get("official_confirmed"):
        out.setdefault("authority_level", "official")
    return out


def _limitations(raw: dict[str, Any], *, total: int, shown: int, skipped: list[str], loose: bool) -> list[str]:
    lim = ["招聘结果来自 argo job 独立管线（不在 327 引擎注册表内）；岗位结构化字段见 fields，官方直连源标 official_confirmed=true"]
    if raw.get("strict"):
        lim.append("严格地区过滤：仅保留命中地区的 L1/L2 岗位；放宽用 argo job --loose")
    elif loose:
        lim.append("宽松模式：异地岗位保留并置顶")
    else:
        lim.append("未限定地区（查询未含可识别地区词）：岗位来自不限地区聚合")
    if skipped:
        lim.append(f"{len(skipped)} 个后端因熔断/配额跳过：{', '.join(skipped[:6])}")
    if total > shown:
        lim.append(f"共 {total} 条岗位命中，按 -n {shown} 截断；加大 -n 或直接 argo job 查看全部")
    return lim


def to_search_payload(raw: dict[str, Any], *, query: str, role: str, city: str, mode: str, depth: str,
                      elapsed_ms: int, intent_reason: str = "", loose: bool = False) -> dict[str, Any]:
    """把 job.search 原始输出转成 argo search 的统一响应形状（未截断整包）。"""
    from search_output import derive_honest_header
    all_results = list(raw.get("results") or [])
    total = int(raw.get("total", len(all_results)))
    backends = list(raw.get("backends") or [])
    stats = raw.get("backend_stats") or {}
    errors = [str(e) for e in (raw.get("errors") or [])]
    skipped = list(raw.get("skipped") or [])
    used = [b for b in backends if (stats.get(b) or {}).get("status") != "skipped"]
    returned = sum(int((stats.get(b) or {}).get("raw_count") or 0) for b in backends)
    dropped = {k: int(raw.get(k) or 0) for k in ("dropped_url", "dropped_region", "dropped_edu", "dropped_irrelevant", "dropped_noise")}
    dropped_total = sum(dropped.values())
    results = [_unify_row(r) for r in all_results]
    status = "partial" if (errors and results) else ("error" if errors and not results else "completed")
    funnel = {
        "routed": len(backends), "called": len(used), "returned": returned,
        "deduped": max(0, returned - total - dropped_total), "filtered": dropped_total, "kept": len(results),
    }
    payload: dict[str, Any] = {
        "query": query, "job_query": role, "city": city,
        "engine": JOB_ENGINE, "engines": backends, "engines_used": used,
        "domain": JOB_DOMAIN, "count": len(results), "mode": mode, "depth": depth,
        "status": status, "fetch_required": False, "errors": errors,
        "limitations": _limitations(raw, total=total, shown=len(results), skipped=skipped, loose=loose),
        "elapsed_ms": elapsed_ms, "total": total, "strict": raw.get("strict"),
        "backend_stats": stats, "route_context": raw.get("route_context"), "dropped": dropped,
        "skipped": skipped, "fetch_stats": raw.get("fetch_stats"), "funnel": funnel,
        "results": results, "route_reason": intent_reason,
    }
    payload["outcome"], _ = derive_honest_header(payload)
    payload["truncated"] = total > len(results)  # job 有精确 total，不用漏斗启发式猜截断
    return payload


def _apply_limit(payload: dict[str, Any], limit: int | None) -> dict[str, Any]:
    """按 limit 裁剪（不改写入缓存的整包），重算 count/funnel/outcome/truncated。"""
    from search_output import derive_honest_header
    out = dict(payload)
    full = list(out.get("results") or [])
    sliced = full[:max(0, limit)] if limit is not None else full
    funnel = dict(out.get("funnel") or {})
    base_filtered = int(funnel.get("filtered") or 0)
    funnel["kept"] = len(sliced)
    funnel["filtered"] = base_filtered + (len(full) - len(sliced))
    out["results"] = sliced
    out["count"] = len(sliced)
    out["funnel"] = funnel
    out["outcome"], _ = derive_honest_header(out)
    total = int(out.get("total", len(full)))
    out["truncated"] = total > len(sliced)
    if out["truncated"]:
        lims = [x for x in (out.get("limitations") or []) if not str(x).startswith("共 ")]
        lims.append(f"共 {total} 条岗位命中，按 -n {len(sliced)} 截断；加大 -n 或直接 argo job 查看全部")
        out["limitations"] = lims
    return out


def search(query: str, *, n: int = 5, city: str = "", limit: int | None = 5, engine: str = "all",
           platforms: str = "", loose: bool = False, fetch_n: int = 0, edu: str = "",
           local_only: bool = False, mode: str = "auto", depth: str = "fast",
           skip_cache: bool = False, cache: Any = None, intent_reason: str = "") -> dict[str, Any]:
    """统一入口：拆查询 → 查/写 SearchCache → 调 job.search → 统一响应契约。

    limit=None 表示不截断（MCP domain=job 保持返回全量）；CLI 传 -n 与 search 契约对齐。
    """
    import job
    t0 = time.monotonic()
    role, detected_city = split_query(query)
    city_eff = (city or "").strip() or detected_city
    role_eff = role.strip() or (query or "").strip()
    cache_query = f"{role_eff} {city_eff}".strip()
    engine_key = JOB_ENGINE + _option_suffix(
        engine=engine, platforms=platforms, loose=loose, edu=edu, fetch_n=fetch_n,
        n=n, local_only=local_only,
    )
    from cache_guard import no_cache_enabled
    use_cache = cache is not None and not no_cache_enabled(skip_cache)
    if use_cache:
        hit = cache.get(cache_query, engine_key, JOB_CACHE_MAX_RESULTS, domain=JOB_DOMAIN, mode=mode, depth=depth)
        if hit:
            out = _apply_limit(hit, limit)
            out["query"] = query
            out["cached"] = True
            out["cache_level"] = hit.get("_cache_level") or "L1"
            out["elapsed_ms"] = int((time.monotonic() - t0) * 1000)
            if intent_reason:
                out["route_reason"] = intent_reason
            return out
    raw = job.search(role_eff, city=city_eff, num=n, engine=engine, platforms=platforms, loose=loose,
                     fetch_n=fetch_n, edu=edu, local_only=local_only)
    payload = to_search_payload(raw, query=query, role=role_eff, city=city_eff, mode=mode, depth=depth,
                                elapsed_ms=int((time.monotonic() - t0) * 1000), intent_reason=intent_reason, loose=loose)
    full = _apply_limit(payload, None)
    if use_cache:
        from cache_guard import attempt_cache_write
        attempt_cache_write(
            lambda: cache.set(cache_query, engine_key, JOB_CACHE_MAX_RESULTS, full, domain=JOB_DOMAIN,
                              ttl=JOB_CACHE_TTL, mode=mode, depth=depth),
            context="job_bridge",
        )
    return _apply_limit(full, limit)

