#!/usr/bin/env python3
"""identifier.py — 强标识符识别、规范化与权威记录解析（Resolve 公共层）。

职责单一：只回答两件事——一段文本是不是强标识符（DOI / PMID / PMCID /
arXiv ID / OpenAlex ID / Semantic Scholar ID / NCT），以及给定标识符能取回哪条
权威记录。发现（关键词检索）不在本模块，核验比对在 verdict.py。

设计约束：
- 纯标识符查询（整串即标识符）在 search 入口拦截走本模块，不进关键词管线；
  混排查询（标识符加期望字段）可经 cite --check 与 --resolve 走核验路径。
- 解析顺序按标识符类型分流：DOI→Crossref 优先/OpenAlex 兜底（复用 citations
  元数据层）；arXiv→Atom API；PMID/PMCID→Europe PMC 或 PubMed；OpenAlex→
  OpenAlex works；NCT→ClinicalTrials.gov。单源失败只记录在 errors，不把
  「某源没查到」冒充「论文不存在」——那是 verdict 的 not_found 判定。
- 规范化规则与 Nature 的 _canonical_identifier 同理（自研实现）：DOI 去前缀
  并小写、arXiv 去版本后缀、PMCID 大写、OpenAlex 大写、NCT 大写。
- 本文件只依赖标准库与 citations 元数据层；网络读取打桩点与 citations 一致
  （citations.http_open），离线测试可 mock。
- 源码下限 3.9：注解经 __future__ 延迟求值，不使用 3.10+ 语法。
"""
from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import Any

# 锚点形态（跨域共用，见 anchors.py）：纯数字串（年份/股票代码/PMID等）全球空间
# 碰撞，检测层禁止单义判定——无显式前缀时一律不据此拦截，交锚点层多解释消歧
# （detect_anchor 返回 candidates 并列）或路由层关键词检索。唯一例外是已因显式
# academic 意图钉住学术域的查询：用户已声明语境，数字才可按 PMID 判读（见
# anchors.detect_anchor 的 force_intent 门控）。

# 热路径纪律（test_hotpath_import_lint）：detect/canonical 是每次 search 必经的
# 纯函数层，顶层 import citations→engines_base 会把重模块拖进缓存命中路径。
# 故 CiteError/fetch_metadata/http_open 一律在解析分支内延迟导入（Resolve 真发生时才付费）。
class CiteError(Exception):
    """标识符解析失败（消息给用户看，含哪一步、哪个标识符）。与 citations.CiteError 同义分立，避免顶层耦合。"""


def _fetch_metadata_lazy(doi: str) -> dict[str, Any]:
    from citations import fetch_metadata
    return fetch_metadata(doi)


def _http_open_lazy(req: Any, timeout: float, engine: str):
    from engines_base import http_open
    return http_open(req, timeout=timeout, engine=engine)

_UA = "argo-identifier/1.0 (+https://github.com/taxueseek/argo)"
_TIMEOUT = 15.0

# --------------------------------------------------------------------------
# 标识符形态与规范化
# --------------------------------------------------------------------------

_DOI_CORE = r"10\.\d{4,9}/[^\s\"'<>]+"  # 与 citations._DOI_RE 同口径（放宽尾随标点由清洗处理）
_RE_DOI = re.compile(rf"^(?:doi:\s*)?(?:https?://(?:dx\.)?doi\.org/)?({_DOI_CORE})$", re.I)
_RE_PMID = re.compile(r"^(?:pmid:\s*)?(\d{1,9})$", re.I)
_RE_PMCID = re.compile(r"^(?:pmcid:\s*)?(PMC\d+)$", re.I)
_RE_ARXIV_NEW = re.compile(r"^(\d{4}\.\d{4,5})(?:v\d+)?$", re.I)
_RE_ARXIV_OLD = re.compile(r"^([a-z][a-z\-]*(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?$", re.I)
_RE_ARXIV_URL = re.compile(r"https?://(?:export\.|www\.)?arxiv\.org/(?:abs|pdf)/([^\s?#]+)", re.I)
_RE_OPENALEX = re.compile(r"^(?:https?://openalex\.org/)?(W\d+)$", re.I)
_RE_NCT = re.compile(r"^(NCT\d{8})$", re.I)
# Semantic Scholar 40 位十六进制 Corpus ID：与普通哈希撞形态，仅在显式前缀下识别，
# 避免把裸哈希串误判为标识符（误判代价是绕过正常搜索）。
_RE_S2 = re.compile(r"^(?:s2:|semantic_scholar:)([0-9a-f]{40})$", re.I)

# 结果行可能出现的标识符字段名（引擎输出不统一：url 里藏 DOI 最常见）
IDENTIFIER_FIELDS = ("doi", "pmid", "pmcid", "arxiv_id", "openalex_id", "semantic_scholar_id", "nct_id")


def _clean_trailing(value: str) -> str:
    """去掉 DOI 尾随的句读污染（引用句里 DOI 常粘连句号/逗号/括号）。"""
    v = value.strip().strip("\"'“”")
    while v and v[-1] in ".,;:!?":
        v = v[:-1]
    return v


def canonical_doi(value: Any) -> str:
    """DOI 规范化：去 doi:/doi.org 前缀、小写、去尾随标点。"""
    s = _clean_trailing(str(value or ""))
    s = re.sub(r"^(?:doi:\s*|https?://(?:dx\.)?doi\.org/)", "", s, flags=re.I)
    return s.rstrip(". ").casefold()


def canonical_arxiv(value: Any) -> str:
    """arXiv ID 规范化：去 arxiv:/URL 前缀与版本后缀；新式保持小写，老式保留分类码。"""
    s = _clean_trailing(str(value or ""))
    m = _RE_ARXIV_URL.search(s)
    if m:
        s = m.group(1)
    s = re.sub(r"^(?:arxiv:\s*)", "", s, flags=re.I).rstrip("/")
    s = re.sub(r"v\d+$", "", s, flags=re.I)
    s = re.sub(r"\.pdf$", "", s, flags=re.I)
    return s if "/" in s else s.casefold()


def canonical_identifier(kind: str, value: Any) -> str:
    """按类型规范化；未知类型原样去空白。"""
    raw = _clean_trailing(str(value or ""))
    if kind == "doi":
        return canonical_doi(raw)
    if kind == "arxiv":
        return canonical_arxiv(raw)
    if kind == "pmid":
        return re.sub(r"^pmid:\s*", "", raw, flags=re.I)
    if kind == "pmcid":
        return re.sub(r"^pmcid:\s*", "", raw, flags=re.I).upper()
    if kind == "openalex":
        return re.sub(r"^https?://openalex\.org/", "", raw, flags=re.I).upper()
    if kind == "nct":
        return raw.upper()
    if kind == "semantic_scholar":
        return raw.casefold()
    return raw


def detect_identifier(text: Any) -> dict[str, str] | None:
    """纯标识符检测：整串（去空白后）恰好是一个强标识符时返回 {type, value, canonical}。

    判定顺序特意避开现存误判：
    - 无显式前缀的纯数字串一律不据此单义判定（形态碰撞防线）：5 位以上数字
      既是 PMID 号段、也是 A 股/港股代码常见形态，单义拦截必劫持普通查询
      （实测 `600519` 茅台代码回胃炎论文）。显式 ``pmid:`` 前缀才按 PMID 解析；
      学术语境下的纯数字由 anchors.detect_anchor 以 force_intent 门控判读，
      普通查询则落 anchors 的 disambiguate 候选或正常路由，禁在此猜族。
    - DOI 必须是整串形态（含 10. 前缀），避免正文里顺带出现的 DOI 误触发解析。
    - 含空格或多个标识符的混排串返回 None，交给正常检索管线（核验走 cite --check）。
    """
    s = str(text or "").strip()
    if not s or any(ch.isspace() for ch in s):
        return None
    s_clean = _clean_trailing(s)
    # arXiv URL 先解（URL 本身含 / 与 . ，单独处理）
    m_url = _RE_ARXIV_URL.fullmatch(s_clean)
    if m_url:
        value = canonical_arxiv(m_url.group(1))
        return {"type": "arxiv", "value": value, "canonical": value}
    m = _RE_ARXIV_NEW.fullmatch(s_clean)
    if m:
        value = canonical_arxiv(m.group(1))
        return {"type": "arxiv", "value": value, "canonical": value}
    m = _RE_ARXIV_OLD.fullmatch(s_clean)
    if m:
        value = canonical_arxiv(m.group(1))
        return {"type": "arxiv", "value": value, "canonical": value}
    m = _RE_DOI.fullmatch(s_clean)
    if m:
        value = canonical_doi(m.group(1))
        return {"type": "doi", "value": value, "canonical": value}
    m = _RE_PMCID.fullmatch(s_clean)
    if m:
        value = canonical_identifier("pmcid", m.group(1))
        return {"type": "pmcid", "value": value, "canonical": value}
    m = _RE_OPENALEX.fullmatch(s_clean)
    if m:
        value = canonical_identifier("openalex", m.group(1))
        return {"type": "openalex", "value": value, "canonical": value}
    m = _RE_NCT.fullmatch(s_clean)
    if m:
        value = canonical_identifier("nct", m.group(1))
        return {"type": "nct", "value": value, "canonical": value}
    m = _RE_S2.fullmatch(s_clean)
    if m:
        value = canonical_identifier("semantic_scholar", m.group(1))
        return {"type": "semantic_scholar", "value": value, "canonical": value}
    # 纯数字禁单义（见 docstring）：仅显式 pmid:/PMID 前缀可判读 PMID；
    # 无前缀纯数字（含 5 位以上 PMID 号段样）一律回 None，交 anchors 消歧。
    if s_clean.casefold().startswith("pmid:"):
        m = _RE_PMID.fullmatch(s_clean)
        if m:
            value = m.group(1)
            return {"type": "pmid", "value": value, "canonical": value}
    return None


def extract_identifiers_from_row(row: dict[str, Any]) -> dict[str, str]:
    """从一条搜索结果行抽取强标识符（字段优先，其次从 url 识别 DOI/arXiv/OpenAlex）。

    用于强 ID 去重：同一论文在 PubMed 页、PMC 页、doi.org 页下 URL 各异，
    但 DOI / PMID 相同。抽不到任何强 ID 时返回空 dict，调用方回退 URL 去重。
    """
    out: dict[str, str] = {}
    for field in ("doi", "pmid", "pmcid", "arxiv_id", "openalex_id", "semantic_scholar_id", "nct_id"):
        raw = row.get(field)
        if raw:
            kind = "arxiv" if field == "arxiv_id" else field
            out[field] = canonical_identifier(kind, raw)
    # 字段与 URL 并抽（不设「字段非空即跳过」）：PMC 页带 DOI 字段时仍需登记 pmcid，
    # 否则 PMID 页→PMC 页的跨键合并断链。字段值优先，URL 只补缺。
    url = str(row.get("url") or "")
    if url:
        m = _RE_ARXIV_URL.search(url)
        if m:
            out.setdefault("arxiv_id", canonical_arxiv(m.group(1)))
        else:
            m = re.search(r"(10\.\d{4,9}/[^\s\"'<>?#]+)", url, re.I)
            if m:
                out.setdefault("doi", canonical_doi(m.group(1)))
            else:
                m = re.search(r"(W\d{6,})", url, re.I)
                # OpenAlex 工作 ID 至少 7 位数字，避免误抓普通单词
                if m and len(m.group(1)) >= 8:
                    out.setdefault("openalex_id", canonical_identifier("openalex", m.group(1)))
                else:
                    m = re.search(r"pubmed\.ncbi\.nlm\.nih\.gov/(\d+)", url, re.I) or re.search(r"[?&]term=(\d{5,9})", url)
                    if m:
                        out.setdefault("pmid", m.group(1))
        pmc_m = re.search(r"articles/(PMC\d+)", url, re.I)
        if pmc_m:
            out.setdefault("pmcid", canonical_identifier("pmcid", pmc_m.group(1)))
    return out


def stable_record_id(record: dict[str, Any]) -> str:
    """稳定记录 ID：entity_type + 首选强标识符类型 + 规范值（跨次可比对，不替代 DOI 本身）。"""
    entity = str(record.get("entity_type") or "publication")
    ids = extract_identifiers_from_row(record) if isinstance(record, dict) else {}
    for field in ("doi", "pmid", "pmcid", "arxiv_id", "openalex_id", "semantic_scholar_id", "nct_id"):
        if ids.get(field):
            return f"{entity}:{field}:{ids[field]}"
    return f"{entity}:unresolved:{str(record.get('record_id') or record.get('url') or '')[:80]}"


# --------------------------------------------------------------------------
# 权威记录解析（resolve）
# --------------------------------------------------------------------------

def _get_json(url: str) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept": "application/json"})
    with _http_open_lazy(req, timeout=_TIMEOUT, engine="identifier") as resp:
        body = resp.read().decode("utf-8", errors="replace")
    return json.loads(body)


def _resolve_doi(doi: str) -> dict[str, Any]:
    meta = _fetch_metadata_lazy(doi)  # Crossref 优先、OpenAlex 兜底，CiteError 含双源失败信息
    authors = meta.get("authors") or []
    return {
        "entity_type": "trial" if meta.get("type") == "clinical-trial" else "publication",
        "title": meta.get("title") or "",
        "authors": [{"family": a.get("family") or "", "given": a.get("given") or ""} for a in authors],
        "year": meta.get("year") or "",
        "journal": meta.get("container") or "",
        "doi": canonical_doi(meta.get("doi") or doi),
        "type": meta.get("type") or "",
        "preprint_server": meta.get("preprint_server"),
        "url": meta.get("url") or "",
        "source": "crossref_or_openalex",
    }


def _resolve_arxiv(arxiv_id: str) -> dict[str, Any]:
    url = f"https://export.arxiv.org/api/query?id_list={urllib.parse.quote(arxiv_id)}&max_results=1"
    req = urllib.request.Request(url, headers={"User-Agent": _UA})
    with _http_open_lazy(req, timeout=_TIMEOUT, engine="identifier") as resp:
        text = resp.read(2 * 1024 * 1024).decode("utf-8", errors="replace")
    head = text[:4096].lower()
    if "<!doctype" in head or "<!entity" in head:
        raise CiteError("arXiv Atom 响应含 DOCTYPE/ENTITY，已拒绝解析")
    root = ET.fromstring(text)
    ns = {"a": "http://www.w3.org/2005/Atom", "ar": "http://arxiv.org/schemas/atom"}

    def _t(path: str) -> str:
        el = root.find(path, ns)
        return re.sub(r"\s+", " ", (el.text or "").strip()) if el is not None and el.text else ""

    entry = root.find("a:entry", ns)
    if entry is None:
        raise CiteError(f"arXiv 无此 id 的条目：{arxiv_id}")
    def _et(path: str) -> str:
        el = entry.find(path, ns)
        return re.sub(r"\s+", " ", (el.text or "").strip()) if el is not None and el.text else ""
    authors = []
    for a in entry.findall("a:author", ns):
        name = (a.findtext("a:name", "", ns) or "").strip()
        if name:
            parts = name.rsplit(" ", 1)
            authors.append({"family": parts[-1], "given": parts[0] if len(parts) > 1 else ""})
    pdf_url = ""
    for link in entry.findall("a:link", ns):
        if link.get("type") == "application/pdf":
            pdf_url = link.get("href") or ""
            break
    categories = [c.get("term") for c in entry.findall("a:category", ns) if c.get("term")]
    published = _et("a:published")
    return {
        "entity_type": "publication",
        "title": _et("a:title"),
        "authors": authors,
        "year": published[:4] if published else "",
        "journal": "",
        "arxiv_id": canonical_arxiv(arxiv_id),
        "categories": categories,
        "abstract": _et("a:summary"),
        "url": f"https://arxiv.org/abs/{canonical_arxiv(arxiv_id)}",
        "pdf_url": pdf_url,
        "type": "posted-content",
        "preprint_server": "arXiv",
        "source": "arxiv",
    }


def _resolve_pmid(pmid: str) -> dict[str, Any]:
    # Europe PMC 结构化检索（免 key、字段全）；失败由调用方记 errors 后返 None
    url = ("https://www.ebi.ac.uk/europepmc/webservices/rest/search"
           f"?query=EXT_ID:{urllib.parse.quote(pmid)}&format=json&resultType=core&pageSize=1")
    data = _get_json(url)
    hits = (((data or {}).get("resultList") or {}).get("result") or [])
    if not hits:
        raise CiteError(f"Europe PMC 未查到 PMID {pmid}")
    r = hits[0]
    authors = [{"family": a.get("lastName") or "", "given": a.get("firstName") or ""} for a in (r.get("authorList") or {}).get("author", [])]
    doi = canonical_doi(r.get("doi") or "")
    return {
        "entity_type": "publication",
        "title": r.get("title") or "",
        "authors": authors,
        "year": str(r.get("pubYear") or ""),
        "journal": r.get("journalInfo", {}).get("journal", {}).get("title", "") if isinstance(r.get("journalInfo"), dict) else (r.get("source") or ""),
        "doi": doi,
        "pmid": str(r.get("pmid") or pmid),
        "pmcid": str(r.get("pmcid") or ""),
        "url": r.get("fullTextUrlList", {}).get("fullTextUrl", [{}])[0].get("url", "") if isinstance(r.get("fullTextUrlList"), dict) else f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
        "type": r.get("pubType") or "",
        "source": "europe_pmc",
    }


def _resolve_openalex(work_id: str) -> dict[str, Any]:
    data = _get_json(f"https://api.openalex.org/works/{urllib.parse.quote(work_id)}")
    if not isinstance(data, dict) or not data.get("id"):
        raise CiteError(f"OpenAlex 未查到 {work_id}")
    from citations import from_openalex_work
    meta = from_openalex_work(data)
    return {
        "entity_type": "publication",
        "title": meta.get("title") or "",
        "authors": meta.get("authors") or [],
        "year": meta.get("year") or "",
        "journal": meta.get("container") or "",
        "doi": canonical_doi(meta.get("doi") or ""),
        "openalex_id": canonical_identifier("openalex", work_id),
        "url": meta.get("url") or "",
        "type": meta.get("type") or "",
        "preprint_server": meta.get("preprint_server"),
        "source": "openalex",
    }


def _resolve_nct(nct_id: str) -> dict[str, Any]:
    data = _get_json(f"https://clinicaltrials.gov/api/v2/studies/{urllib.parse.quote(nct_id)}")
    if not isinstance(data, dict):
        raise CiteError(f"ClinicalTrials.gov 未查到 {nct_id}")
    proto = data.get("protocolSection") or {}
    ident = proto.get("identificationModule") or {}
    status = (proto.get("statusModule") or {}).get("overallStatus") or ""
    return {
        "entity_type": "trial",
        "title": ident.get("briefTitle") or ident.get("officialTitle") or "",
        "nct_id": canonical_identifier("nct", nct_id),
        "status": status,
        "overall_status": status,
        "sponsor": ((proto.get("sponsorCollaboratorsModule") or {}).get("leadSponsor") or {}).get("name") or "",
        "url": f"https://clinicaltrials.gov/study/{nct_id}",
        "source": "clinicaltrials_gov",
    }


def _resolve_s2(s2_id: str) -> dict[str, Any]:
    data = _get_json(f"https://api.semanticscholar.org/graph/v1/paper/{s2_id}?fields=title,year,authors,externalIds,venue")
    if not isinstance(data, dict) or not data.get("title"):
        raise CiteError(f"Semantic Scholar 未查到 {s2_id}")
    ext = data.get("externalIds") or {}
    return {
        "entity_type": "publication",
        "title": data.get("title") or "",
        "authors": [{"family": (a.get("name") or "").rsplit(" ", 1)[-1], "given": (a.get("name") or "").rsplit(" ", 1)[0] if " " in (a.get("name") or "") else ""} for a in (data.get("authors") or [])],
        "year": str(data.get("year") or ""),
        "journal": data.get("venue") or "",
        "doi": canonical_doi(ext.get("DOI") or ""),
        "semantic_scholar_id": canonical_identifier("semantic_scholar", s2_id),
        "url": f"https://www.semanticscholar.org/paper/{s2_id}",
        "type": "",
        "source": "semantic_scholar",
    }


_RESOLVERS = {
    "doi": _resolve_doi,
    "arxiv": _resolve_arxiv,
    "pmid": _resolve_pmid,
    "pmcid": _resolve_pmid,  # PMCID 经 EXT_ID 同走 Europe PMC；value 为 PMC 号
    "openalex": _resolve_openalex,
    "nct": _resolve_nct,
    "semantic_scholar": _resolve_s2,
}


def resolve_identifier(kind: str, value: str) -> dict[str, Any]:
    """按类型解析权威记录。失败抛 CiteError（消息给用户看，含哪一步、哪个标识符）。

    pmcid 的 resolver 复用 pmid 路径但查询键不同：此处单独分流，避免把
    PMC 号当 PMID 查。Europe PMC 的 EXT_ID 对 PMCID 同样有效（EXT_ID:PMC...）。
    """
    canonical = canonical_identifier(kind, value)
    if kind == "pmcid":
        url = ("https://www.ebi.ac.uk/europepmc/webservices/rest/search"
               f"?query=EXT_ID:{urllib.parse.quote(canonical)}&format=json&resultType=core&pageSize=1")
        data = _get_json(url)
        hits = (((data or {}).get("resultList") or {}).get("result") or [])
        if not hits:
            raise CiteError(f"Europe PMC 未查到 {canonical}")
        r = hits[0]
        authors = [{"family": a.get("lastName") or "", "given": a.get("firstName") or ""} for a in (r.get("authorList") or {}).get("author", [])]
        return {
            "entity_type": "publication",
            "title": r.get("title") or "",
            "authors": authors,
            "year": str(r.get("pubYear") or ""),
            "journal": "",
            "doi": canonical_doi(r.get("doi") or ""),
            "pmid": str(r.get("pmid") or ""),
            "pmcid": str(r.get("pmcid") or canonical),
            "url": f"https://pmc.ncbi.nlm.nih.gov/articles/{canonical}/",
            "type": r.get("pubType") or "",
            "source": "europe_pmc",
        }
    fn = _RESOLVERS.get(kind)
    if fn is None:
        raise CiteError(f"不支持解析的标识符类型：{kind!r}（支持 doi/arxiv/pmid/pmcid/openalex/nct/semantic_scholar）")
    return fn(canonical)


def resolve_query_identifier(text: Any) -> dict[str, Any] | None:
    """整串标识符 → 权威记录（search 入口的 Resolve 快路径）。

    返回 None 表示不是纯标识符（调用方走正常检索，不得把 None 解释为查无此文）。
    解析失败（查无/网络）返回含 error 的 dict，由调用方决定降级，禁止静默吞。
    """
    det = detect_identifier(text)
    if det is None:
        return None
    try:
        record = resolve_identifier(det["type"], det["value"])
    except Exception as e:
        return {"identifier": det, "error": str(e), "entity_type": "trial" if det["type"] == "nct" else "publication"}
    record["identifier"] = det
    record["record_id"] = stable_record_id(record)
    return record
