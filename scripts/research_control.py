#!/usr/bin/env python3
"""research_control.py — 研究问法、步数预算与阶段停止。

这里只判断「还要不要再搜」。不新增研究入口，不改 argo search。
search_budget 是单个工作包的检索步数，不是 recompute.budget，
也不是 deep_research(..., budget=) 的包个数上限。
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

SEARCH_BUDGET_DEFAULT = 12
SEARCH_BUDGET_MIN = 1
SEARCH_BUDGET_MAX = 12

QUESTION_KINDS = frozenset({"definition", "numeric", "comparison", "other"})
ROLES = frozenset({"claim", "counter", "context"})

# 聚合 / 营销 / 转述站。命中即不算一手，也不算交叉验证。
_AGGREGATOR_SUFFIXES = (
    "zhihu.com", "baidu.com", "csdn.net", "medium.com", "sohu.com",
    "toutiao.com", "wikipedia.org", "reddit.com", "douban.com",
    "bilibili.com", "weibo.com", "xiaohongshu.com", "v2ex.com",
    "ycombinator.com", "xueqiu.com", "eastmoney.com",
)

_PRIMARY_SUFFIXES = (
    "arxiv.org", "doi.org", "openalex.org", "crossref.org",
    "semanticscholar.org", "ncbi.nlm.nih.gov", "github.com",
    "sec.gov", "federalregister.gov", "govinfo.gov",
    "pbc.gov.cn", "csrc.gov.cn", "samr.gov.cn",
)

_RETELLING_SOURCE_MARKERS = (
    "zhihu", "eastmoney", "byted", "bocha", "octen",
    "cls_telegraph", "em_global_news", "jin10",
    "twitter", "reddit", "weibo", "bilibili", "xiaohongshu",
    "douban", "v2ex", "hackernews", "local_sogou", "local_baidu",
    "wikipedia", "csdn", "medium", "sohu", "toutiao", "baidu",
)

# 比较词收紧：不用「和 / 与 / 及」，避免把普通并列句判成比较题。
_COMPARE_RE = re.compile(
    r"(?:\bvs\.?\b|\bversus\b|对比|比较|哪个更|哪条|相比)",
    re.I,
)
_NUMERIC_RE = re.compile(
    r"(?:是多少|有多少|多少钱|同比|环比|增速|百分比|营收|净利润)"
)
_DEFINITION_RE = re.compile(
    r"(?:是什么|定义|术语|指什么|如何分类|什么意思)"
)
_BUDGET_INT_RE = re.compile(r"[0-9]+")


def normalize_search_budget(raw: Any) -> int:
    """缺省 12。越界收进 1–12。非整数拒绝。"""
    if raw is None or raw == "":
        return SEARCH_BUDGET_DEFAULT
    if isinstance(raw, bool) or not isinstance(raw, (int, str)):
        raise ValueError(f"search_budget 须为整数，收到 {raw!r}")
    if isinstance(raw, str):
        text = raw.strip()
        if not _BUDGET_INT_RE.fullmatch(text):
            raise ValueError(f"search_budget 须为整数，收到 {raw!r}")
        value = int(text)
    else:
        value = raw
    if value < SEARCH_BUDGET_MIN:
        return SEARCH_BUDGET_MIN
    if value > SEARCH_BUDGET_MAX:
        return SEARCH_BUDGET_MAX
    return value


def normalize_question_kind(raw: Any) -> str:
    kind = str(raw or "").strip().lower()
    if not kind:
        return ""
    if kind not in QUESTION_KINDS:
        raise ValueError(
            f"question_kind 不受支持: {kind}"
            f"（允许: {', '.join(sorted(QUESTION_KINDS))}）"
        )
    return kind


def normalize_role(raw: Any) -> str:
    role = str(raw or "").strip().lower()
    if not role:
        return ""
    if role not in ROLES:
        raise ValueError(
            f"role 不受支持: {role}（允许: {', '.join(sorted(ROLES))}）"
        )
    return role


def normalize_extra_queries(raw: Any) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError("extra_queries 须为数组")
    out: list[str] = []
    for i, item in enumerate(raw):
        text = str(item or "").strip()
        if not text:
            raise ValueError(f"extra_queries[{i}] 为空")
        out.append(text)
    return out


def looks_comparison(text: str) -> bool:
    return bool(_COMPARE_RE.search(text or ""))


def looks_numeric(text: str) -> bool:
    return bool(_NUMERIC_RE.search(text or ""))


def looks_definition(text: str) -> bool:
    return bool(_DEFINITION_RE.search(text or ""))


def host_of(url: str) -> str:
    if not url:
        return ""
    try:
        host = urlparse(url).netloc.lower().split(":", 1)[0]
    except Exception:
        return ""
    return host[4:] if host.startswith("www.") else host


def _host_is(host: str, suffixes: tuple[str, ...]) -> bool:
    h = host.lower()
    if h.startswith("www."):
        h = h[4:]
    return any(h == s or h.endswith("." + s) for s in suffixes)


def is_aggregator_host(host: str) -> bool:
    return bool(host) and _host_is(host, _AGGREGATOR_SUFFIXES)


def is_primary_host(host: str) -> bool:
    if not host:
        return False
    h = host.lower()
    if h.startswith("www."):
        h = h[4:]
    if h.endswith(".gov") or h.endswith(".gov.cn") or h.endswith(".gov.uk") or h.endswith(".gov.hk"):
        return True
    return _host_is(h, _PRIMARY_SUFFIXES)


def _source_is_retelling_name(source: str) -> bool:
    s = (source or "").lower()
    return any(k in s for k in _RETELLING_SOURCE_MARKERS)


def is_primary_result(result: dict[str, Any], source_grades: dict[str, Any] | None = None) -> bool:
    """一手：监管 / 标准 / 论文主机，或来源名被 evidence_tier 标为 primary。

    聚合站即使源名碰巧含论文词，也不算一手。
    """
    if not isinstance(result, dict):
        return False
    url = str(result.get("url") or "")
    host = host_of(url)
    if host and is_aggregator_host(host):
        return False
    source = str(result.get("source") or "")
    if _source_is_retelling_name(source) and not is_primary_host(host):
        return False
    from research_dossier import evidence_tier
    if source and evidence_tier(source, source_grades) == "primary":
        return True
    return bool(host) and is_primary_host(host)


def is_retelling_result(result: dict[str, Any], source_grades: dict[str, Any] | None = None) -> bool:
    """转述：secondary / tertiary / 聚合站。unknown 不是转述。"""
    if not isinstance(result, dict):
        return False
    if is_primary_result(result, source_grades):
        return False
    url = str(result.get("url") or "")
    host = host_of(url)
    if host and is_aggregator_host(host):
        return True
    source = str(result.get("source") or "")
    if _source_is_retelling_name(source):
        return True
    from research_dossier import evidence_tier
    return evidence_tier(source, source_grades) in ("secondary", "tertiary")


def independent_primaries_agree(
    results: list[dict[str, Any]],
    source_grades: dict[str, Any] | None = None,
) -> bool:
    """两个不同主机的一手 URL，且没有 support / contradict 对冲。

    链接条数不参与。同一主机的多条 URL 只算一个来源。
    """
    primaries = [r for r in results if is_primary_result(r, source_grades)]
    hosts: list[str] = []
    for r in primaries:
        host = host_of(str(r.get("url") or ""))
        if host and host not in hosts:
            hosts.append(host)
    if len(hosts) < 2:
        return False
    stances = {
        str(r.get("stance") or "").strip().lower()
        for r in primaries
        if str(r.get("stance") or "").strip()
    }
    if "support" in stances and "contradict" in stances:
        return False
    return True


def only_retellings(
    results: list[dict[str, Any]],
    source_grades: dict[str, Any] | None = None,
) -> bool:
    usable = [
        r for r in results
        if isinstance(r, dict) and (r.get("url") or r.get("source"))
    ]
    if not usable:
        return False
    return all(is_retelling_result(r, source_grades) for r in usable)


def next_evidence_action(package: dict[str, Any]) -> str:
    kind = str(package.get("question_kind") or "")
    text = str(package.get("question") or "")
    if kind == "numeric" or (not kind and looks_numeric(text)):
        return "对一手 URL 执行 argo search --numverify，核对原文中的数字"
    if kind == "definition" or (not kind and looks_definition(text)):
        return "用 argo template primary_pdf 或 primary_regulation_cn --add 主题，并 argo fetch 原文"
    if kind == "comparison" or (not kind and looks_comparison(text)):
        return "补后置反证包，并 argo fetch 两家不同主机的一手来源"
    return "用 argo template primary_pdf --add 主题，并 argo fetch 监管或标准原文"


def has_later_counter(packages: list[dict[str, Any]], package_id: str) -> bool:
    """反证包必须 depends_on 正题包，这样才会落在后一阶段。同阶段不算。"""
    for p in packages:
        if p.get("role") != "counter":
            continue
        if package_id in (p.get("depends_on") or []):
            return True
    return False


def missing_counter_ids(packages: list[dict[str, Any]]) -> list[str]:
    missing: list[str] = []
    for p in packages:
        if p.get("question_kind") != "comparison":
            continue
        if p.get("role") == "counter":
            continue
        if not has_later_counter(packages, str(p.get("id") or "")):
            missing.append(str(p.get("id") or ""))
    return missing


def inferred_comparison_without_counter(packages: list[dict[str, Any]]) -> bool:
    for p in packages:
        if p.get("question_kind"):
            continue
        if p.get("role") == "counter":
            continue
        if looks_comparison(str(p.get("question") or "")) and not has_later_counter(
            packages, str(p.get("id") or "")
        ):
            return True
    return False


def numeric_needs_numverify(dossier: dict[str, Any]) -> bool:
    packages = dossier.get("work_packages") or []
    hit = False
    for p in packages:
        if not isinstance(p, dict):
            continue
        if p.get("question_kind") == "numeric":
            hit = True
            break
        if not p.get("question_kind") and looks_numeric(str(p.get("question") or "")):
            hit = True
            break
    if not hit:
        return False
    return not dossier.get("numverify")


def claim_has_primary(claim: dict[str, Any]) -> bool:
    urls: list[str] = []
    direct = str(claim.get("url") or "")
    tier = str(claim.get("evidence_tier") or "")
    if direct and tier == "primary" and not is_aggregator_host(host_of(direct)):
        return True
    if direct:
        urls.append(direct)
    for item in claim.get("urls") or []:
        if isinstance(item, str):
            urls.append(item)
        elif isinstance(item, dict) and item.get("url"):
            urls.append(str(item["url"]))
    for item in claim.get("sources") or []:
        if isinstance(item, str):
            urls.append(item)
        elif isinstance(item, dict) and item.get("url"):
            url = str(item["url"])
            if item.get("evidence_tier") == "primary" and not is_aggregator_host(host_of(url)):
                return True
            urls.append(url)
    return any(is_primary_result({"url": u, "source": ""}) for u in urls if u)


def fact_claims_without_primary(claims: list[Any]) -> list[str]:
    bad: list[str] = []
    for i, claim in enumerate(claims):
        if not isinstance(claim, dict):
            continue
        label = str(claim.get("label") or claim.get("kind") or "")
        if label != "事实":
            continue
        if claim_has_primary(claim):
            continue
        bad.append(str(claim.get("text") or claim.get("claim") or f"#{i}"))
    return bad


def ensure_counter_package(packages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """显式 comparison 没有后置反证包时补一个。不删除、不合并用户包。"""
    out = list(packages)
    ids = {str(p.get("id") or "") for p in out}
    for p in list(out):
        if p.get("question_kind") != "comparison":
            continue
        if p.get("role") == "counter":
            continue
        pid = str(p.get("id") or "")
        if has_later_counter(out, pid):
            continue
        cid = f"{pid}-counter"
        n = 2
        while cid in ids:
            cid = f"{pid}-counter-{n}"
            n += 1
        ids.add(cid)
        question = str(p.get("question") or "")
        query = str(p.get("query") or question)
        out.append({
            "id": cid,
            "question": f"反证：{question}",
            "query": f"{query} 反证 局限 失败 相反证据",
            "intent": "反证包",
            "priority_sources": list(p.get("priority_sources") or []),
            "depends_on": [pid],
            "file_inputs": [],
            "recompute": None,
            "question_kind": "comparison",
            "role": "counter",
            "search_budget": int(p.get("search_budget") or SEARCH_BUDGET_DEFAULT),
            "extra_queries": [],
            "synthesized": True,
        })
    return out


def package_search_plan(package: dict[str, Any]) -> tuple[list[dict[str, str]], bool]:
    """返回本包要执行的子查询，以及是否因 search_budget 被截断。

    不把用户的唯一查询改写成只剩 filetype:pdf。额外查询来自 extra_queries。
    """
    from research_work_packages import packages_to_sub_queries

    planned = packages_to_sub_queries([package])
    for text in package.get("extra_queries") or []:
        planned.append({
            "query": text,
            "intent": package.get("intent") or "",
            "strategy": "extra_query",
            "package_id": package.get("id") or "",
        })
    budget = int(package.get("search_budget") or SEARCH_BUDGET_DEFAULT)
    return planned[:budget], len(planned) > budget


def package_outcome(
    package: dict[str, Any],
    executed: list[dict[str, Any]],
    truncated: bool,
    hits: list[dict[str, Any]],
    source_grades: dict[str, Any] | None,
) -> dict[str, Any]:
    steps = len(executed)
    has_primary = bool(package.get("file_inputs")) or any(
        is_primary_result(h, source_grades) for h in hits
    )
    budget = int(package.get("search_budget") or SEARCH_BUDGET_DEFAULT)
    exhausted = (not has_primary) and (truncated or steps >= budget)
    action = next_evidence_action(package) if exhausted else ""
    return {
        "id": package.get("id") or "",
        "search_budget": budget,
        "steps_used": steps,
        "truncated": truncated,
        "exhausted": exhausted,
        "has_primary": has_primary,
        "execution": "ran",
        "conclusion_label": "未知" if exhausted else "",
        "next_evidence_action": action,
    }


def skipped_outcome(package: dict[str, Any], reason: str) -> dict[str, Any]:
    return {
        "id": package.get("id") or "",
        "search_budget": int(package.get("search_budget") or SEARCH_BUDGET_DEFAULT),
        "steps_used": 0,
        "truncated": False,
        "exhausted": False,
        "has_primary": False,
        "execution": "skipped",
        "skip_reason": reason,
        "conclusion_label": "",
        "next_evidence_action": "",
    }


def decide_stop(
    results: list[dict[str, Any]],
    ran_outcomes: list[dict[str, Any]],
    source_grades: dict[str, Any] | None = None,
) -> str:
    """三条停止条件。空字符串表示继续下一阶段。链接条数不是条件。"""
    if independent_primaries_agree(results, source_grades):
        return "two_primary_agree"
    if any(o.get("exhausted") and not o.get("has_primary") for o in ran_outcomes):
        return "budget_exhausted"
    if only_retellings(results, source_grades):
        return "only_retellings"
    return ""


def apply_search_control_gates(
    dossier: dict[str, Any],
    failures: list[dict[str, Any]],
    warnings: list[dict[str, Any]],
) -> None:
    packages = [p for p in (dossier.get("work_packages") or []) if isinstance(p, dict)]
    missing = missing_counter_ids(packages)
    if missing:
        failures.append({
            "id": "missing_counterevidence",
            "detail": "显式比较问题缺少后置反证包: " + ", ".join(missing),
            "package_ids": missing,
        })
    if inferred_comparison_without_counter(packages):
        warnings.append({
            "id": "comparison_needs_counter",
            "detail": "问句像比较，但未写 question_kind=comparison，也没有后置反证包",
        })
    if numeric_needs_numverify(dossier):
        warnings.append({
            "id": "numeric_needs_numverify",
            "detail": "数字问题尚未 --numverify",
        })

    control = dossier.get("search_control") or {}
    exhausted = [
        p for p in (control.get("packages") or [])
        if isinstance(p, dict)
        and p.get("execution") == "ran"
        and p.get("exhausted")
        and not p.get("has_primary")
    ]
    if exhausted:
        by_id = {str(p.get("id") or ""): p for p in packages}
        actions: list[str] = []
        for item in exhausted:
            action = str(item.get("next_evidence_action") or "")
            if not action:
                src = by_id.get(str(item.get("id") or ""))
                action = next_evidence_action(src) if src else next_evidence_action({})
            if action and action not in actions:
                actions.append(action)
        failures.append({
            "id": "budget_exhausted_no_primary",
            "detail": "检索步数用尽且没有一手来源，结论标为未知",
            "conclusion_label": "未知",
            "next_evidence_action": "；".join(actions),
            "package_ids": [str(p.get("id") or "") for p in exhausted],
        })

    claims = dossier.get("claims", None)
    if isinstance(claims, list):
        bad = fact_claims_without_primary(claims)
        if bad:
            failures.append({
                "id": "fact_without_source",
                "detail": "事实条目缺少一手 URL: " + "、".join(bad[:8]),
                "count": len(bad),
            })

    if control.get("stop_reason") == "only_retellings":
        warnings.append({
            "id": "only_retellings",
            "detail": "已有结果全部是转述或聚合页，停止后续检索",
        })
