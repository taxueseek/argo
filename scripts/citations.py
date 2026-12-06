#!/usr/bin/env python3
"""citations.py — DOI 元数据获取与四种引用格式化（argo cite 子命令的库层）。"""
from __future__ import annotations
import json, re, urllib.error, urllib.parse, urllib.request
from engines_base import http_open  # noqa: E402
_UA = "argo-cite/1.0 (+https://github.com/taxueseek/argo; mailto:argo-cite@users.noreply.github.com)"
_API_TIMEOUT = 15.0
_CROSSREF_WORKS = "https://api.crossref.org/works/"
_OPENALEX_WORKS = "https://api.openalex.org/works/"
_ARXIV_DOI_PREFIX = "10.48550/"
_PREPRINT_SERVERS = ("arxiv", "biorxiv", "medrxiv", "ssrn", "chemrxiv", "research square", "preprints.org", "techrxiv")
_PARTICLES = frozenset(("de", "van", "von", "der", "den", "di", "da", "del", "della", "las", "le", "bin", "ibn"))
_ENTITY_MAP = {"&amp;": "&", "&lt;": "<", "&gt;": ">", "&quot;": '"', "&#39;": "'"}
_ENTITY_RE = re.compile(r"&(?:amp|lt|gt|quot|#39);")
_DOI_RE = re.compile(r"^10\.\d{4,9}/\S+$")
class CiteError(Exception):
    """获取/格式化失败。消息给用户看，必须说清是哪一步、哪个 DOI。"""
def decode_entities(s: str) -> str: return _ENTITY_RE.sub(lambda m: _ENTITY_MAP[m.group(0)], s)
def split_display_name(name: str) -> dict:
    """OpenAlex display_name（"given family" 顺序）拆成 family/given。"""
    name = name.strip(); words = [w for w in name.split() if w]
    if len(words) < 2: return {"family": name, "given": ""}
    i = len(words) - 1
    while i > 0 and words[i - 1].lower() in _PARTICLES: i -= 1
    return {"family": " ".join(words[i:]), "given": " ".join(words[:i])}
def _preprint_server(raw_venue: str) -> str | None:
    v = raw_venue.strip()
    if not v: return None
    for p in _PREPRINT_SERVERS:
        if v.lower().startswith(p): return "arXiv" if p == "arxiv" else v
    return None
def _from_crossref_message(msg: dict, doi: str) -> dict:
    title = decode_entities(str((msg.get("title") or [""])[0])); container = decode_entities(str((msg.get("container-title") or [""])[0])); publisher = decode_entities(str(msg.get("publisher") or "")); year = ""
    for key in ("published", "issued"):
        parts = (msg.get(key) or {}).get("date-parts") or [[None]]; y = (parts[0] or [None])[0]
        if y: year = str(y); break
    return {
        "doi": str(msg.get("DOI") or doi),
        "authors": [{"family": str(a.get("family") or ""), "given": str(a.get("given") or "")} for a in (msg.get("author") or [])],
        "title": title,
        "container": container,
        "year": year,
        "volume": str(msg.get("volume") or ""),
        "issue": str(msg.get("issue") or ""),
        "pages": str(msg.get("page") or ""),
        "publisher": publisher,
        "type": str(msg.get("type") or ""),
        "url": str(msg.get("URL") or f"https://doi.org/{doi}"),
        "preprint_server": None,  # Crossref 路径不会出现 arXiv DOI，见 fetch_metadata
    }
def from_openalex_work(work: dict) -> dict:
    """OpenAlex work → Crossref-message 形状的统一 meta（差异清单见模块头）。"""
    raw_venue = str(((work.get("primary_location") or {}).get("source") or {}) .get("display_name") or ""); server = _preprint_server(raw_venue); venue = "" if server else raw_venue
    biblio = work.get("biblio") or {}; first, last = biblio.get("first_page"), biblio.get("last_page")
    if first and last: pages = f"{first}-{last}"
    else:
        pages = str(first or last or "")
    doi = re.sub(r"^https?://doi\.org/", "", str(work.get("doi") or ""), flags=re.I)
    return {
        "doi": doi,
        "authors": [split_display_name(((a.get("author") or {}).get("display_name")) or "") for a in (work.get("authorships") or []) if isinstance(a.get("author") or {}, dict)],
        "title": decode_entities(str(work.get("title") or "")),
        "container": decode_entities(venue),
        "year": str(work.get("publication_year") or ""),
        "volume": str(biblio.get("volume") or ""),
        "issue": str(biblio.get("issue") or ""),
        "pages": pages,
        "publisher": "",  # OpenAlex 的 host 机构要额外查表，参考实现不取，这里保持一致
        "type": "journal-article" if venue else "posted-content",
        "url": f"https://doi.org/{doi}" if doi else "",
        "preprint_server": server,
    }
def _get_json(url: str) -> object:
    req = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept": "application/json"})
    try:
        with http_open(req, timeout=_API_TIMEOUT, engine="cite") as resp: body = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        try:
            body = e.read().decode("utf-8", errors="replace").strip()
            detail = body.splitlines()[0][:120] if body else ""
        except Exception:
            detail = ""  # HTTP 错误体读取失败（非 UTF-8 / 连接中断），退回空 detail
        raise CiteError(f"HTTP {e.code}: {detail}".rstrip()) from None
    except urllib.error.URLError as e:
        raise CiteError(f"连接失败: {getattr(e, 'reason', e)}") from None
    except OSError as e:
        raise CiteError(f"连接失败: {e}") from None
    try:
        return json.loads(body)
    except json.JSONDecodeError as e:
        raise CiteError(f"响应不是有效 JSON: {e}") from None
def _clean_doi(doi: str) -> str:
    d = doi.strip()
    if not _DOI_RE.match(d): raise CiteError(f"不是合法 DOI: {doi!r}（应形如 10.1234/abcdef）")
    return d
def fetch_metadata(doi: str) -> dict:
    """DOI → 统一 meta。Crossref 优先，OpenAlex 兜底（见模块头路由说明）。"""
    d = _clean_doi(doi)
    if not d.lower().startswith(_ARXIV_DOI_PREFIX):
        try:
            payload = _get_json(_CROSSREF_WORKS + urllib.parse.quote(d, safe="")); msg = payload.get("message") if isinstance(payload, dict) else None
            if not isinstance(msg, dict): raise CiteError("Crossref 响应缺少 message 字段")
            return _from_crossref_message(msg, d)
        except CiteError:
            pass  # 查无此 DOI / 网络失败都落 OpenAlex：单源失败不代表 DOI 不存在
    try:
        work = _get_json(_OPENALEX_WORKS + "https://doi.org/" + urllib.parse.quote(d, safe=""))
    except CiteError as e:
        raise CiteError(f"Crossref 与 OpenAlex 均未查到 {d}（{e}）") from None
    if not isinstance(work, dict): raise CiteError(f"OpenAlex 响应不是对象: {d}")
    meta = from_openalex_work(work)
    if not meta["doi"]:
        meta["doi"] = d  # OpenAlex 个别记录缺 doi 字段，用请求值兜底
    return meta
_GBT_TYPE_MARKS = {"journal-article": "J", "proceedings-article": "C", "monograph": "M", "dissertation": "D", "posted-content": "EB"}
_BIBTEX_TYPES = {"journal-article": "article", "proceedings-article": "inproceedings"}
def _short_name(n: dict) -> str: return f"{n['family']} {n['given'][:1]}".strip()
def _authors_gbt(meta: dict) -> str:
    ns = meta["authors"]
    head = ", ".join(s for s in (_short_name(n) for n in ns[:3]) if s)
    return f"{head}, et al" if len(ns) > 3 else head
def _authors_apa(meta: dict) -> str:
    def fmt(n: dict) -> str: initials = " ".join(w[0] + "." for w in n["given"].split() if w); return ", ".join(p for p in (n["family"], initials) if p)
    ns = meta["authors"]
    head = ", ".join(fmt(n) for n in ns[:3])
    return f"{head}, et al." if len(ns) > 3 else head
def _bibtex_key(meta: dict, used_keys: set | None) -> str:
    family = meta["authors"][0]["family"] if meta["authors"] else ""; base = re.sub(r"[^a-z0-9]", "", family.lower()) or "unknown"; base += str(meta.get("year") or ""); key = base
    if used_keys is not None:
        i = 0
        while key in used_keys: i += 1; key = base + "abcdefghijklmnopqrstuvwxyz"[(i - 1) % 26] * ((i - 1) // 26 + 1)
        used_keys.add(key)
    return key
def format_citation(meta: dict, style: str, used_keys: set | None = None) -> str:
    """统一 meta → 引用条目。纯函数（used_keys 传入时承担批内 BibTeX 键去重）。"""
    doi = meta.get("doi") or ""; title = meta.get("title") or ""; venue = meta.get("container") or meta.get("publisher") or ""; year = str(meta.get("year") or "")
    if style == "gbt7714n": return "[1] " + format_citation(meta, "gbt7714")
    if style == "gbt7714":
        authors = _authors_gbt(meta)
        if meta.get("type") == "posted-content" and not venue:
            y = f" ({year})." if year else ""; head = f"{authors}. " if authors else ""
            return f"{head}{title}[EB/OL].{y} https://doi.org/{doi}."
        mark = _GBT_TYPE_MARKS.get(meta.get("type") or "", "J"); vol = "".join(p for p in (meta.get("volume") or "", f"({meta['issue']})" if meta.get("issue") else "") if p)
        tail = ", ".join(p for p in (venue, year, vol) if p); head = f"{authors}. " if authors else ""; return f"{head}{title}[{mark}]. {tail}."
    if style == "apa":
        authors = _authors_apa(meta); head = f"{authors} " if authors else ""
        parts = [f"{head}({year or 'n.d.'}). {title}.", f"{venue}." if venue else "", f"https://doi.org/{doi}" if doi else ""]
        return " ".join(p for p in parts if p)
    if style == "bibtex":
        ns = meta["authors"]; entry = _BIBTEX_TYPES.get(meta.get("type") or "", "misc"); lines = [f"  author = {{{' and '.join(', '.join(p for p in (n['family'], n['given']) if p) for n in ns)}}}", f"  title = {{{title}}}"]
        if venue: lines.append(f"  {'journal' if entry == 'article' else 'booktitle'} = {{{venue}}}")
        if year: lines.append(f"  year = {{{year}}}")
        if meta.get("volume"): lines.append(f"  volume = {{{meta['volume']}}}")
        if meta.get("issue"): lines.append(f"  number = {{{meta['issue']}}}")
        if meta.get("type") == "posted-content" and not venue: lines.append(f"  howpublished = {{{meta.get('preprint_server') or 'arXiv'} preprint}}")
        if doi: lines.append(f"  doi = {{{doi}}}")
        return f"@{entry}{{{_bibtex_key(meta, used_keys)},\n" + ",\n".join(lines) + "\n}"
    raise CiteError(f"未知引用格式: {style!r}（可选 gbt7714/gbt7714n/apa/bibtex）")
