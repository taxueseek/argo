#!/usr/bin/env python3
"""author_cli.py — argo author：作者级文献索引（姓名 → 候选身份 → 去重书目）。

为什么要有这一条（2026-12-31 实测）：
  把作者名丢给通用搜索（"Chelsea Finn arXiv papers" --intent academic）会走 14 个
  学术引擎，返回的却是《Nature》评 arXiv 的评论文章。通用搜索是「主题」检索，不是
  「人」检索：按姓名匹配会被同名、评论标题、RSS 旁文带偏；能回答「这位作者发过哪些
  论文」的是按身份拉全量书目再合并，而不是把名字当关键词。

自明性契约（每条都来自 paper-broadside 作者核查 Skill 的实测教训）：
  1. 姓名不是身份。只给姓名时只返回候选（来源、机构、论文数），不替用户选人；
     要收书目必须给出 --orcid 或 --s2 编号。Kaiming He 实测：ORCID 姓名检索返回
     6 个同名候选，没有一条带可用的 ORCID 作品记录；S2 作者号 39353098 才是检索
     入口（其 externalIds 挂的 ORCID 0000-0001-7318-9658 是空壳，works 为 0）。
  2. 每源一账。每个来源单列 status/count/error；限流（429）如实写进 sources 并
     把整体 outcome 记 partial，不静默丢弃，也不假装成功。
  3. 三键合并版本。DOI、arXiv 号、规范化题名三键取并集分组：实测同一篇 Mask R-CNN
     在 Semantic Scholar 返回 5 条（arXiv / ICCV / TPAMI 与重复项），按题名并组
     后只留 1 条，dois / arxiv / sources 记全；不同工作不并（题名键仅当规范化
     长度 ≥10 字、或多词题名 ≥6 字才启用，避免把 "BERT" 这类单词短题名误并）。
  4. 身份锚定分两级。ORCID 过滤的源（orcid / crossref / openalex / europepmc）
     记 identity=anchored；只在 S2 作者簇或 arXiv au: 姓名检索里出现的记
     identity=name_only 且 needsIdentityCheck=true。实测 S2 作者簇会把同名他人的
     论文并进来（Kaiming He 簇里混入 POI 推荐、天文史、肿瘤期刊等 8 条），
     所以 name_only 只是「待核实」，不是「已确认」。

用法：
  argo author "Kaiming He"                          # 列候选身份（ORCID + S2）
  argo author --orcid 0000-0001-6298-0874 --json    # 按 ORCID 收书目
  argo author "Kaiming He" --s2 39353098            # 按 S2 作者号收书目，并按姓名补 arXiv
  argo author --s2 39353098                         # 姓名从 S2 作者档案回填
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
import urllib.error
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Any, Callable

UA = "argo-author/1.0"
TIMEOUT = 20
PAGE = 100
MAX_PER_SOURCE = 300

ORCID_RE = re.compile(r"^\d{4}-\d{4}-\d{4}-\d{3}[\dX]$")
S2_RE = re.compile(r"^\d+$")
_ATOM = "{http://www.w3.org/2005/Atom}"

Fetcher = Callable[[str], bytes]
def _json(payload: Any) -> Any:
    """解析层收两种输入：已解码的 dict/list（测试与内部组合）或原始 bytes/str。"""
    return payload if isinstance(payload, (dict, list)) else json.loads(payload)



def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _fetch(url: str, timeout: int = TIMEOUT) -> bytes:
    """唯一的网络出口（代理感知，走 net_proxy.open_url 调度）；测试 monkeypatch 本函数。"""
    from net_proxy import http_get
    body, _ = http_get(url, {"User-Agent": UA, "Accept": "application/json"}, timeout=timeout)
    return body


# ── 规范化 ───────────────────────────────────────────────────────────────────

def _norm_doi(value: Any) -> str:
    s = str(value or "").strip().lower()
    s = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:\s*)", "", s)
    return s if s.startswith("10.") else ""


def _norm_arxiv(value: Any) -> str:
    s = str(value or "").strip()
    s = re.sub(r"^(https?://arxiv\.org/(abs|pdf)/|arxiv:\s*)", "", s, flags=re.I)
    s = re.sub(r"\.pdf$", "", s, flags=re.I)
    s = re.sub(r"v\d+$", "", s, flags=re.I)
    return s.lower()


def _norm_title(value: Any) -> str:
    s = unicodedata.normalize("NFKC", str(value or "")).casefold()
    return re.sub(r"[^\w\u4e00-\u9fff]+", "", s)


def _name_key(value: Any) -> str:
    s = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z]", "", s.casefold())


def _year(value: Any) -> int | None:
    m = re.search(r"(19|20)\d{2}", str(value or ""))
    return int(m.group(0)) if m else None


def _rec(source: str, anchored: bool, title: Any, year: Any = None, doi: Any = None,
         arxiv: Any = None, url: Any = None, venue: Any = None,
         authors: list[str] | None = None) -> dict:
    return {
        "source": source, "anchored": anchored, "title": str(title or "").strip(),
        "year": _year(year), "doi": _norm_doi(doi), "arxiv": _norm_arxiv(arxiv),
        "url": str(url or ""), "venue": str(venue or ""), "authors": authors or [],
    }


# ── 各源解析（输入已解码的 payload，输出统一 record）─────────────────────────

def parse_orcid_works(payload: Any) -> list[dict]:
    out = []
    for group in _json(payload).get("group") or []:
        ws = (group.get("work-summary") or [{}])[0]
        title = ((ws.get("title") or {}).get("title") or {}).get("value") or ""
        year = ((ws.get("publication-date") or {}).get("year") or {}).get("value")
        doi = arxiv = ""
        for ext in ((ws.get("external-ids") or {}).get("external-id") or []):
            kind = (ext.get("external-id-type") or "").lower()
            val = ext.get("external-id-value") or ""
            if kind == "doi" and not doi:
                doi = val
            elif kind == "arxiv" and not arxiv:
                arxiv = val
        url = ((ws.get("url") or {}).get("value")) or ""
        out.append(_rec("orcid", True, title, year, doi, arxiv, url))
    return out


def parse_orcid_candidates(payload: Any) -> list[dict]:
    out = []
    for r in _json(payload).get("expanded-result") or []:
        out.append({
            "source": "orcid", "id": r.get("orcid-id") or "",
            "name": " ".join(x for x in (r.get("given-names"), r.get("family-names")) if x),
            "affiliations": list(r.get("institution-name") or []),
        })
    return out


def parse_s2_candidates(payload: Any) -> list[dict]:
    out = []
    for r in _json(payload).get("data") or []:
        ext = r.get("externalIds") or {}
        out.append({
            "source": "semantic_scholar", "id": str(r.get("authorId") or ""),
            "name": r.get("name") or "", "affiliations": list(r.get("affiliations") or []),
            "paperCount": r.get("paperCount"), "hIndex": r.get("hIndex"),
            "orcid": ext.get("ORCID") or "",
        })
    return out


def parse_s2_papers(payload: Any) -> list[dict]:
    out = []
    for p in _json(payload).get("data") or []:
        ext = p.get("externalIds") or {}
        authors = [a.get("name") or "" for a in (p.get("authors") or []) if isinstance(a, dict)]
        out.append(_rec("semantic_scholar", False, p.get("title"), p.get("year"),
                        ext.get("DOI"), ext.get("ArXiv"), venue=p.get("venue"), authors=authors))
    return out


def parse_crossref(payload: Any) -> list[dict]:
    out = []
    for it in (_json(payload).get("message") or {}).get("items") or []:
        title = (it.get("title") or [""])[0] if isinstance(it.get("title"), list) else it.get("title")
        parts = ((it.get("published") or {}).get("date-parts") or [[None]])[0]
        venue = (it.get("container-title") or [""])[0] if isinstance(it.get("container-title"), list) else it.get("container-title")
        out.append(_rec("crossref", True, title, parts[0] if parts else None,
                        it.get("DOI"), None, it.get("URL"), venue))
    return out


def parse_openalex(payload: Any) -> list[dict]:
    out = []
    for w in _json(payload).get("results") or []:
        out.append(_rec("openalex", True, w.get("title"), w.get("publication_year"), w.get("doi")))
    return out


def parse_europepmc(payload: Any) -> list[dict]:
    out = []
    for r in (_json(payload).get("resultList") or {}).get("result") or []:
        out.append(_rec("europepmc", True, r.get("title"), r.get("pubYear"), r.get("doi"),
                        None, None, r.get("journalTitle")))
    return out


def parse_arxiv_atom(payload: Any) -> list[dict]:
    root = ET.fromstring(payload)
    out = []
    for e in root.findall(_ATOM + "entry"):
        eid = e.findtext(_ATOM + "id") or ""
        title = " ".join((e.findtext(_ATOM + "title") or "").split())
        published = e.findtext(_ATOM + "published") or ""
        authors = [a.findtext(_ATOM + "name") or "" for a in e.findall(_ATOM + "author")]
        out.append(_rec("arxiv", False, title, published[:4], None, eid,
                        eid.replace("http://", "https://"), authors=authors))
    return out


# ── 合并 ─────────────────────────────────────────────────────────────────────

def merge_records(records: list[dict]) -> list[dict]:
    """三键（DOI / arXiv 号 / 规范化题名）取并集分组，组内合成一条书目。"""
    parent = list(range(len(records)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    first: dict[str, int] = {}
    for i, r in enumerate(records):
        keys = []
        if r["doi"]:
            keys.append("doi:" + r["doi"])
        if r["arxiv"]:
            keys.append("arxiv:" + r["arxiv"])
        raw = " ".join(str(r["title"] or "").split())
        t = _norm_title(raw)
        # 题名键门槛：规范化 ≥10 字，或多词题名且 ≥6 字（"Mask R-CNN" 归一化 8 字，
        # 实测 S2 会给它返回 5 条，必须并组）；"BERT" 这类单词短题名不进题名键。
        if len(t) >= 10 or (" " in raw and len(t) >= 6):
            keys.append("title:" + t)
        for k in keys:
            if k in first:
                union(first[k], i)
            else:
                first[k] = i

    groups: dict[int, list[dict]] = {}
    for i, r in enumerate(records):
        groups.setdefault(find(i), []).append(r)

    entries = []
    for rs in groups.values():
        titles = [r["title"] for r in rs if r["title"]]
        years = [r["year"] for r in rs if r["year"]]
        dois = sorted({r["doi"] for r in rs if r["doi"]})
        arxiv = sorted({r["arxiv"] for r in rs if r["arxiv"]})
        anchored = any(r["anchored"] for r in rs)
        url = (f"https://doi.org/{dois[0]}" if dois else
               f"https://arxiv.org/abs/{arxiv[0]}" if arxiv else
               next((r["url"] for r in rs if r["url"]), ""))
        entries.append({
            "title": max(titles, key=len) if titles else "",
            "year": min(years) if years else None,
            "venue": next((r["venue"] for r in rs if r["venue"]), ""),
            "dois": dois, "arxiv": arxiv,
            "sources": sorted({r["source"] for r in rs}),
            "identity": "anchored" if anchored else "name_only",
            "needsIdentityCheck": not anchored,
            "url": url,
        })
    entries.sort(key=lambda e: (-(e["year"] or 0), e["title"].casefold()))
    return entries


# ── 取数（每个函数一个源，失败抛异常，由 collect 记账）──────────────────────

def _has_author(record: dict, name: str) -> bool:
    key = _name_key(name)
    return bool(key) and any(_name_key(a) == key for a in record.get("authors") or [])


def fetch_orcid_works(orcid: str, x: Fetcher | None = None, max_n: int = MAX_PER_SOURCE) -> list[dict]:
    x = x or _fetch
    url = f"https://pub.orcid.org/v3.0/{urllib.parse.quote(orcid)}/works"
    return parse_orcid_works(x(url))[:max_n]


def fetch_crossref(orcid: str, x: Fetcher | None = None, max_n: int = MAX_PER_SOURCE) -> list[dict]:
    x = x or _fetch
    out: list[dict] = []
    offset = 0
    while len(out) < max_n:
        url = ("https://api.crossref.org/works?filter=orcid%3A" + urllib.parse.quote(orcid)
               + f"&rows={PAGE}&offset={offset}")
        data = json.loads(x(url))
        message = data.get("message") or {}
        items = message.get("items") or []
        out += parse_crossref({"message": {"items": items}})
        offset += len(items)
        total = int(message.get("total-results") or 0)
        if not items or offset >= total:
            break
    return out[:max_n]


def fetch_openalex(orcid: str, x: Fetcher | None = None, max_n: int = MAX_PER_SOURCE) -> list[dict]:
    x = x or _fetch
    out: list[dict] = []
    cursor = "*"
    while len(out) < max_n:
        url = ("https://api.openalex.org/works?filter=author.orcid:" + urllib.parse.quote(orcid)
               + "&per-page=200&cursor=" + urllib.parse.quote(cursor))
        data = json.loads(x(url))
        results = data.get("results") or []
        out += parse_openalex({"results": results})
        cursor = str((data.get("meta") or {}).get("next_cursor") or "")
        if not results or not cursor:
            break
    return out[:max_n]


def fetch_europepmc(orcid: str, x: Fetcher | None = None, max_n: int = MAX_PER_SOURCE) -> list[dict]:
    x = x or _fetch
    out: list[dict] = []
    cursor = "*"
    while len(out) < max_n:
        query = urllib.parse.quote(f'AUTHORID:"{orcid}"')
        url = ("https://www.ebi.ac.uk/europepmc/webservices/rest/search?query=" + query
               + f"&format=json&pageSize={PAGE}&cursorMark=" + urllib.parse.quote(cursor))
        data = json.loads(x(url))
        results = (data.get("resultList") or {}).get("result") or []
        out += parse_europepmc({"resultList": {"result": results}})
        nxt = str(data.get("nextCursorMark") or "")
        if not results or not nxt or nxt == cursor:
            break
        cursor = nxt
    return out[:max_n]


def fetch_s2_papers(author_id: str, x: Fetcher | None = None, max_n: int = MAX_PER_SOURCE) -> list[dict]:
    x = x or _fetch
    out: list[dict] = []
    offset = 0
    while len(out) < max_n:
        url = (f"https://api.semanticscholar.org/graph/v1/author/{urllib.parse.quote(author_id)}/papers"
               f"?limit={PAGE}&offset={offset}&fields=title,year,externalIds,venue,authors")
        data = json.loads(x(url))
        batch = data.get("data") or []
        out += parse_s2_papers({"data": batch})
        offset += len(batch)
        if not batch or not data.get("next"):
            break
    return out[:max_n]


def fetch_arxiv_author(name: str, x: Fetcher | None = None, max_n: int = MAX_PER_SOURCE) -> list[dict]:
    x = x or _fetch
    out: list[dict] = []
    start = 0
    max_scan = max(max_n * 5, PAGE * 10)
    while len(out) < max_n and start < max_scan:
        query = urllib.parse.quote(f'au:"{name}"')
        url = ("https://export.arxiv.org/api/query?search_query=" + query
               + f"&start={start}&max_results={PAGE}&sortBy=submittedDate&sortOrder=descending")
        recs = parse_arxiv_atom(x(url))
        out += [r for r in recs if _has_author(r, name)]
        start += PAGE
        if len(recs) < PAGE:
            break
    return out[:max_n]


# ── 身份候选与姓名回填 ───────────────────────────────────────────────────────

def _orcid_query(name: str) -> str:
    parts = [p for p in name.split() if p]
    if len(parts) >= 2:
        given, family = " ".join(parts[:-1]), parts[-1]
        return f'given-names:"{given}" AND family-name:"{family}"'
    return name


def resolve_candidates(name: str, x: Fetcher | None = None) -> dict:
    """只给姓名：并列两组候选，不选人、不拉书目。"""
    x = x or _fetch
    candidates: list[dict] = []
    errors: list[dict] = []
    q = urllib.parse.quote(_orcid_query(name))
    try:
        payload = x(f"https://pub.orcid.org/v3.0/expanded-search/?q={q}&rows=10")
        candidates += parse_orcid_candidates(payload)
    except Exception as exc:  # noqa: BLE001 — 逐源记账，不吞
        errors.append({"source": "orcid", **_error_detail(exc)})
    q2 = urllib.parse.quote(name)
    try:
        payload = x("https://api.semanticscholar.org/graph/v1/author/search?query=" + q2
                    + "&fields=name,affiliations,paperCount,hIndex,externalIds&limit=20")
        candidates += parse_s2_candidates(payload)
    except Exception as exc:  # noqa: BLE001
        errors.append({"source": "semantic_scholar", **_error_detail(exc)})
    outcome = "error" if errors and not candidates else ("partial" if errors else "ok")
    if not candidates and not errors:
        outcome = "empty"
    return {
        "stage": "candidates", "name": name, "retrieved": _now(), "outcome": outcome,
        "candidates": candidates, "errors": errors,
        "hint": "姓名不是身份：确认后加 --orcid <id> 或 --s2 <id> 收书目。",
    }


def derive_name(orcid: str = "", s2: str = "", x: Fetcher | None = None) -> str:
    """编号给了但没给姓名时，从该编号的公开档案回填姓名（失败返回空串）。"""
    x = x or _fetch
    try:
        if orcid:
            person = json.loads(x(f"https://pub.orcid.org/v3.0/{urllib.parse.quote(orcid)}/person"))
            g = ((person.get("name") or {}).get("given-names") or {}).get("value") or ""
            f = ((person.get("name") or {}).get("family-name") or {}).get("value") or ""
            return " ".join(p for p in (g, f) if p)
        if s2:
            who = json.loads(x(f"https://api.semanticscholar.org/graph/v1/author/{urllib.parse.quote(s2)}?fields=name"))
            return str(who.get("name") or "")
    except Exception:  # noqa: BLE001 — 回填是可选增强，失败只意味着不做 arXiv 补全
        return ""
    return ""


def _error_detail(exc: Exception) -> dict:
    if isinstance(exc, urllib.error.HTTPError):
        detail = {"error": f"HTTP {exc.code}", "http_status": exc.code}
        retry = exc.headers.get("Retry-After") if getattr(exc, "headers", None) else None
        if retry:
            detail["retry_after"] = str(retry)
        return detail
    if isinstance(exc, urllib.error.URLError):
        return {"error": f"URLError: {exc.reason}"}
    return {"error": f"{type(exc).__name__}: {str(exc)[:200]}"}


# ── 书目收集 ─────────────────────────────────────────────────────────────────

def collect(orcid: str = "", s2: str = "", name: str = "",
            x: Fetcher | None = None, max_per_source: int = MAX_PER_SOURCE) -> dict:
    x = x or _fetch
    plan: list[tuple[str, Callable[[], list[dict]]]] = []
    if orcid:
        plan += [
            ("orcid", lambda: fetch_orcid_works(orcid, x, max_per_source)),
            ("crossref", lambda: fetch_crossref(orcid, x, max_per_source)),
            ("openalex", lambda: fetch_openalex(orcid, x, max_per_source)),
            ("europepmc", lambda: fetch_europepmc(orcid, x, max_per_source)),
        ]
    if s2:
        plan.append(("semantic_scholar", lambda: fetch_s2_papers(s2, x, max_per_source)))
    if name:
        plan.append(("arxiv", lambda: fetch_arxiv_author(name, x, max_per_source)))

    records: list[dict] = []
    sources: list[dict] = []
    failed = 0
    for source, run in plan:
        try:
            recs = run()
        except Exception as exc:  # noqa: BLE001 — 逐源记账
            failed += 1
            sources.append({"source": source, "status": "error", **_error_detail(exc)})
            continue
        records += recs
        sources.append({"source": source, "status": "ok" if recs else "empty", "count": len(recs)})

    entries = merge_records(records)
    if plan and failed == len(plan):
        outcome = "error"
    elif failed:
        outcome = "partial"
    else:
        outcome = "ok"
    return {
        "stage": "bibliography", "name": name, "orcid": orcid or None,
        "semanticScholarId": s2 or None, "retrieved": _now(), "outcome": outcome,
        "sources": sources,
        "counts": {"records": len(records), "unique": len(entries),
                   "needsIdentityCheck": sum(1 for e in entries if e["needsIdentityCheck"])},
        "papers": entries,
    }


# ── 输出 ─────────────────────────────────────────────────────────────────────

def _render_candidates(payload: dict) -> str:
    lines = [f"{payload['name']} — 候选身份 {len(payload['candidates'])} 个（{payload['outcome']}）"]
    for c in payload["candidates"]:
        line = f"  [{c['source']}] {c['id']}  {c['name']}"
        if c.get("affiliations"):
            line += "  " + "; ".join(c["affiliations"])
        if c.get("paperCount") is not None:
            line += f" · {c['paperCount']} 篇"
        if c.get("orcid"):
            line += f" · ORCID {c['orcid']}"
        lines.append(line)
    for e in payload.get("errors") or []:
        lines.append(f"  源失败 [{e['source']}] {e.get('error', '')}")
    if payload.get("hint"):
        lines.append("  " + payload["hint"])
    return "\n".join(lines)


def _render_bibliography(payload: dict) -> str:
    counts = payload["counts"]
    lines = [f"{payload['name']} — 去重后 {counts['unique']} 篇（原始记录 {counts['records']}，"
             f"需人工核对 {counts['needsIdentityCheck']}）　{payload['outcome']}"]
    lines.append("  源: " + "；".join(
        f"{s['source']} {s['status']}" + (f" {s['count']}" if "count" in s else "")
        + (f" ({s.get('error', '')})" if s["status"] == "error" else "")
        for s in payload["sources"]))
    for p in payload["papers"][:50]:
        tag = "待核对" if p["needsIdentityCheck"] else "已锚定"
        lines.append(f"  {p['year'] or '----'}  {p['title'][:88]}  [{tag}] {p['url']}")
    if len(payload["papers"]) > 50:
        lines.append(f"  … 其余 {len(payload['papers']) - 50} 篇见 --json")
    return "\n".join(lines)


# ── CLI ──────────────────────────────────────────────────────────────────────

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="argo author",
        description="作者级文献索引：姓名 → 候选身份（不替你选人）→ 按 ORCID/S2 编号拉全量书目并去重。")
    ap.add_argument("name", nargs="?", default="", help="作者英文姓名（用于候选与 arXiv 检索）")
    ap.add_argument("--orcid", default="", help="ORCID iD（0000-0000-0000-000X），按它做 ORCID 锚定书目")
    ap.add_argument("--s2", default="", help="Semantic Scholar 作者号（数字，如 39353098）")
    ap.add_argument("--max-per-source", type=int, default=MAX_PER_SOURCE,
                    help=f"每源最多取多少条（默认 {MAX_PER_SOURCE}）")
    ap.add_argument("--json", action="store_true", help="JSON 输出")
    args = ap.parse_args(argv)

    if args.orcid and not ORCID_RE.match(args.orcid):
        ap.error(f"--orcid 格式不对：{args.orcid}（应形如 0000-0001-6298-0874）")
    if args.s2 and not S2_RE.match(args.s2):
        ap.error(f"--s2 应为数字作者号：{args.s2}")
    if not args.name and not args.orcid and not args.s2:
        ap.error("给姓名（列候选）或给 --orcid / --s2 编号（收书目）")
    if args.max_per_source <= 0:
        ap.error("--max-per-source 必须为正整数")

    if not args.orcid and not args.s2:
        payload = resolve_candidates(args.name)
        print(json.dumps(payload, ensure_ascii=False) if args.json else _render_candidates(payload))
        return 1 if payload["outcome"] == "error" else 0

    name = args.name or derive_name(args.orcid, args.s2)
    payload = collect(args.orcid, args.s2, name, max_per_source=min(args.max_per_source, 1000))
    print(json.dumps(payload, ensure_ascii=False) if args.json else _render_bibliography(payload))
    return 1 if payload["outcome"] == "error" else 0


if __name__ == "__main__":
    sys.exit(main())

