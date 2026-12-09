#!/usr/bin/env python3
"""专用构建器：科研与公共数据库（化学、生物、医药、预印本、地震、地球科学）"""
from __future__ import annotations
import json, logging, re, time, urllib.error, urllib.parse, urllib.request
from typing import Any
from cjk_tokens import cjk_term_grams
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from engines_http import UA, http_json as _http_json
from engines_base import (rank_score, safe_search, http_open)
logger = logging.getLogger("unified_search.engines")
def _build_openfda_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 12)
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        import urllib.parse as up
        to = _timeout or timeout; q = re.sub(r"(?i)\b(drug|medicine|label|openfda|fda)\b", " ", query); q = " ".join(re.findall(r"[A-Za-z0-9][A-Za-z0-9._+-]*", q))
        if not re.search(r"[A-Za-z]{2,}", q): return []
        search = f'openfda.brand_name:"{q}" openfda.generic_name:"{q}"'
        url = "https://api.fda.gov/drug/label.json?" + up.urlencode({"search": search, "limit": min(n, 20)})
        try:
            with http_open(urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"}), timeout=to, engine=spec.get("_name", "")) as resp: data = json.loads(resp.read().decode("utf-8", "replace"))
        except Exception as e:
            try:
                url2 = "https://api.fda.gov/drug/label.json?" + up.urlencode({"search": q, "limit": min(n, 20)})
                with http_open(urllib.request.Request(url2, headers={"User-Agent": UA}), timeout=to, engine=spec.get("_name", "")) as resp: data = json.loads(resp.read().decode("utf-8", "replace"))
            except Exception as e2:
                logger.warning(f"openfda 失败: {e2}")
                return []
        results = []
        for _rk6, item in enumerate((data.get("results") or [])[:n]):
            of = item.get("openfda") or {}; brands = of.get("brand_name") or []; generics = of.get("generic_name") or []
            title = (brands[0] if brands else "") or (generics[0] if generics else "") or item.get("id", "drug label"); purpose = item.get("purpose") or item.get("indications_and_usage") or []
            if isinstance(purpose, list): purpose = purpose[0] if purpose else ""
            set_id = (of.get("spl_set_id") or [None])[0] if isinstance(of.get("spl_set_id"), list) else of.get("spl_set_id")
            url_out = f"https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid={set_id}" if set_id else "https://open.fda.gov/apis/drug/label/"
            results.append({"title": str(title)[:200], "url": url_out, "snippet": str(purpose).replace("\n", " ")[:300], "source": "openfda", "score": rank_score(0.8, _rk6)})
        return results
    return _engine
_PUBCHEM_API = "https://pubchem.ncbi.nlm.nih.gov/rest/pug"
_CHEMBL_API = "https://www.ebi.ac.uk/chembl/api/data"
_RE_FORMULA = re.compile(r"^[A-Z][a-z]?\d*([A-Z][a-z]?\d*)*$")
_CHEM_NOISE_RE = re.compile(r"(?i)\b(?:molecular\s+weight|chemical\s+formula|cas\s*number|iupac|smiles|" r"formula|weight|compound|molecule|mw)\b|" r"分子式|分子量|摩尔质量|化学式|结构式|化合物|药物|CAS号?")
_CHEM_CN_ALIASES: dict[str, str] = {
    "阿司匹林": "aspirin",
    "乙酰水杨酸": "aspirin",
    "布洛芬": "ibuprofen",
    "对乙酰氨基酚": "acetaminophen",
    "扑热息痛": "acetaminophen",
    "咖啡因": "caffeine",
    "葡萄糖": "glucose",
    "乙醇": "ethanol",
    "甲醇": "methanol",
    "胆固醇": "cholesterol",
    "青霉素": "penicillin",
    "阿莫西林": "amoxicillin",
    "二甲双胍": "metformin",
    "奥美拉唑": "omeprazole",
    "硝苯地平": "nifedipine",
    "氨氯地平": "amlodipine",
    "阿托伐他汀": "atorvastatin",
    "氯吡格雷": "clopidogrel",
    "华法林": "warfarin",
    "胰岛素": "insulin",
    "吗啡": "morphine",
    "可待因": "codeine",
    "尼古丁": "nicotine",
    "维生素c": "ascorbic acid",
    "维生素C": "ascorbic acid",
    "抗坏血酸": "ascorbic acid",
}
_CHEM_TOKEN_NOISE = frozenset({"分子量", "分子式", "化学", "化学式", "结构式", "化合物", "药物", "weight", "formula", "molecular", "chemical", "compound", "molecule", "cid", "chembl", "smiles", "iupac", "cas", "mw", "acid", "hydrochloride"})
def _strip_chem_noise(query: str) -> str: cleaned = _CHEM_NOISE_RE.sub(" ", query); cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,;|/"); return cleaned or query.strip()
def _chem_lookup_names(query: str) -> list[str]:
    raw = query.strip(); core = _strip_chem_noise(raw)
    names: list[str] = []
    for candidate in (core, raw):
        if candidate and candidate not in names: names.append(candidate)
    hay = f"{core} {raw}"
    for cn, en in _CHEM_CN_ALIASES.items():
        if cn in hay and en not in names: names.append(en)
    return names
def _chem_tokens(text: str) -> set[str]:
    if not text: return set()
    low = text.lower(); tokens = set(re.findall(r"[a-z][a-z0-9\-]{1,}", low)); tokens.update(cjk_term_grams(text)); tokens.update(re.findall(r"\d{2,}", text)); return {t for t in tokens if t not in _CHEM_TOKEN_NOISE and len(t) >= 2}
def _chem_result_overlaps(query: str, title: str, snippet: str = "", pref_name: str = "") -> bool:
    q_tokens = _chem_tokens(query); core = _strip_chem_noise(query).lower()
    if core: q_tokens |= _chem_tokens(core)
    for cn, en in _CHEM_CN_ALIASES.items():
        if cn in query or cn in core:
            q_tokens.add(en.lower())
            for part in en.lower().split():
                if len(part) >= 2: q_tokens.add(part)
    doc = _chem_tokens(f"{title} {snippet} {pref_name}")
    if not q_tokens:
        return True  # 无法判定时不误杀
    if q_tokens & doc: return True
    hay = f"{title} {snippet} {pref_name}".lower()
    if core and len(core) >= 2 and core in hay: return True
    for cn, en in _CHEM_CN_ALIASES.items():
        if cn in query and en.lower() in hay: return True
    return False
def _build_pubchem_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 10)
    _HEADERS = {"User-Agent": UA, "Accept": "application/json"}
    def _jget(url: str, to: float) -> dict:
        req = urllib.request.Request(url, headers=_HEADERS)
        with http_open(req, timeout=to, engine=spec.get("_name", "")) as resp: return json.loads(resp.read().decode("utf-8", "replace"))
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        q = query.strip()
        if not q: return []
        to = _timeout or timeout
        results: list[dict[str, Any]] = []
        lookup_names = _chem_lookup_names(q); display_name = _strip_chem_noise(q) or q; cid = ""; hit_name = display_name
        for name in lookup_names:
            try:
                d = _jget(f"{_PUBCHEM_API}/compound/name/{urllib.parse.quote(name)}/cids/JSON", to); cids = (d.get("IdentifierList") or {}).get("CID") or []
                if cids: cid = str(cids[0]); hit_name = name; break
            except Exception:
                continue
        if cid:
            try:
                d = _jget(f"{_PUBCHEM_API}/compound/cid/{cid}/property/" f"MolecularFormula,MolecularWeight,IUPACName,CanonicalSMILES/JSON", to)
                props = ((d.get("PropertyTable") or {}).get("Properties") or [{}])[0]; formula = props.get("MolecularFormula", ""); mw = props.get("MolecularWeight", "")
                iupac = props.get("IUPACName", "") or ""; smiles = props.get("CanonicalSMILES", "") or ""; title = f"{display_name} (PubChem CID {cid})"
                if hit_name.lower() != display_name.lower(): title = f"{display_name} / {hit_name} (PubChem CID {cid})"
                if formula: title += f" 分子式 {formula}"
                if mw: title += f" 分子量 {mw}"
                snippet = f"CID {cid}"
                if iupac: snippet += f" | IUPAC: {iupac}"
                if smiles: snippet += f" | SMILES: {smiles}"
                results.append({"title": title, "url": f"https://pubchem.ncbi.nlm.nih.gov/compound/{cid}", "snippet": snippet[:400], "source": "pubchem", "score": 0.95})
            except Exception as e:
                logger.warning(f"PubChem 属性失败: {e}")
        if not results:
            seen_ids: set[str] = set()
            for name in lookup_names:
                try:
                    d = _jget(f"{_CHEMBL_API}/molecule/search.json?" f"q={urllib.parse.quote(name)}&limit={min(n, 5)}", to)
                except Exception as e:
                    logger.warning(f"ChEMBL 失败 ({name}): {e}")
                    continue
                for m in (d.get("molecules") or [])[:n]:
                    props = m.get("molecule_properties") or {}; chembl_id = m.get("molecule_chembl_id", "")
                    if chembl_id in seen_ids: continue
                    pref = (m.get("pref_name") or "") or ""; title_base = pref or chembl_id or name; title = title_base
                    if props.get("mw_freebase"): title += f" 分子量 {props['mw_freebase']}"
                    parts = [f"ChEMBL {chembl_id}"]
                    if props.get("full_molformula"): parts.append(f"分子式 {props['full_molformula']}")
                    if props.get("canonical_smiles"): parts.append(f"SMILES {props['canonical_smiles'][:100]}")
                    snippet = " | ".join(parts)[:400]
                    if not (_chem_result_overlaps(q, title, snippet, pref) or _chem_result_overlaps(name, title, snippet, pref)): continue
                    seen_ids.add(chembl_id)
                    results.append({"title": title, "url": (f"https://www.ebi.ac.uk/chembl/explore/compound/{chembl_id}" if chembl_id else "https://www.ebi.ac.uk/chembl/"), "snippet": snippet, "source": "chembl", "score": rank_score(0.9, len(results))})
                if results: break
            if not results: logger.info("ChEMBL 结果与查询无重叠，返回空（宁空勿假）")
        return results[: max(n, 3)]
    return _engine
_GBIF_API = "https://api.gbif.org/v1"
_GBIF_RANK_ORDER = {"SPECIES": 3, "SUBSPECIES": 2, "GENUS": 1}
def _build_gbif_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 12)
    _HEADERS = {"User-Agent": UA}
    def _jget(url: str, to: float) -> dict:
        req = urllib.request.Request(url, headers=_HEADERS)
        with http_open(req, timeout=to, engine=spec.get("_name", "")) as resp: return json.loads(resp.read().decode("utf-8", "replace"))
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        q = query.strip()
        if not q: return []
        q = re.sub(r"(学名|物种|俗名|拉丁名|生物|分类|是什么|有哪些|查询|搜索)", "", q).strip()
        if not re.search(r"[A-Za-z]{2,}", q): return []
        to = _timeout or timeout; ql = q.lower(); url = f"{_GBIF_API}/species/search?q={urllib.parse.quote(q)}&limit={min(n * 3, 20)}"
        try:
            d = _jget(url, to)
        except Exception as e:
            logger.warning(f"GBIF 失败: {e}")
            return []
        def _key(r: dict) -> tuple:
            sn = (r.get("scientificName") or "").lower()
            name_hit = ql in sn  # 学名包含查询词优先（俗名匹配的噪声大）
            status_ok = (r.get("taxonomicStatus") or "") == "ACCEPTED"; rank = _GBIF_RANK_ORDER.get(r.get("rank"), 0); return (name_hit, status_ok, rank)
        items = sorted((r for r in (d.get("results") or []) if r.get("scientificName")), key=_key, reverse=True); results = []
        for _rk9, r in enumerate(items[:n]):
            sci = r.get("scientificName", ""); rank = r.get("rank", ""); kingdom = r.get("kingdom") or r.get("kingdomKey") or ""; status = r.get("taxonomicStatus") or ""; key = r.get("nubKey") or r.get("key"); title = f"{sci} ({rank})"
            if status == "ACCEPTED": title = f"{sci}（有效名）"
            snip = f"界 {kingdom} | 分类 {rank}"
            if status: snip += f" | 状态 {status}"
            if r.get("vernacularName"): snip += f" | 俗名 {r['vernacularName']}"
            results.append({"title": title, "url": f"https://www.gbif.org/species/{key}" if key else "https://www.gbif.org/", "snippet": snip, "source": "gbif", "score": rank_score(0.92, _rk9)})
        return results[: max(n, 3)]
    return _engine
_UNIPROT_API = "https://rest.uniprot.org/uniprotkb/search"
_UNIPROT_CN = {
    "胰岛素": "insulin", "血红蛋白": "hemoglobin", "肌红蛋白": "myoglobin",
    "白蛋白": "albumin", "胶原蛋白": "collagen", "角蛋白": "keratin",
    "胰蛋白酶": "trypsin", "溶菌酶": "lysozyme", "细胞色素c": "cytochrome c",
    "细胞色素": "cytochrome", "泛素": "ubiquitin", "免疫球蛋白": "immunoglobulin",
    "抗体": "antibody", "转铁蛋白": "transferrin", "纤维蛋白原": "fibrinogen",
    "表皮生长因子受体": "EGFR", "生长激素": "growth hormone",
    "血管内皮生长因子": "VEGF", "肿瘤坏死因子": "TNF", "白介素": "interleukin",
    "干扰素": "interferon", "淀粉酶": "amylase", "胃蛋白酶": "pepsin",
    "弹性蛋白": "elastin", "肌动蛋白": "actin", "肌球蛋白": "myosin",
    "微管蛋白": "tubulin", "组蛋白": "histone", "核糖体蛋白": "ribosomal protein",
    "谷胱甘肽过氧化物酶": "glutathione peroxidase", "超氧化物歧化酶": "superoxide dismutase",
    "载脂蛋白": "apolipoprotein", "脂蛋白": "lipoprotein", "受体蛋白": "receptor protein",
    "蛋白激酶": "protein kinase", "磷酸酶": "phosphatase", "转录因子": "transcription factor",
    "癌基因": "oncogene", "抑癌基因": "tumor suppressor", "p53蛋白": "p53",
}
def _ascii_tokens(q: str) -> str: toks = re.findall(r"[A-Za-z0-9][A-Za-z0-9\-\.\*]*", q); return " ".join(toks).strip()
def _build_uniprot_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 12)
    _HEADERS = {"User-Agent": UA, "Accept": "application/json"}
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        q_raw = query.strip()
        if not q_raw: return []
        q = _ascii_tokens(q_raw)
        if not q:
            q = _UNIPROT_CN.get(q_raw, "")
            if not q: return []
        to = _timeout or timeout
        url = f"{_UNIPROT_API}?" + urllib.parse.urlencode({"query": q, "format": "json", "size": min(n, 25)})
        try:
            with http_open(urllib.request.Request(url, headers=_HEADERS), timeout=to, engine=spec.get("_name", "")) as resp: data = json.loads(resp.read().decode("utf-8", "replace"))
        except Exception as e:
            logger.warning(f"UniProt 失败: {e}")
            return []
        results = []
        for _rk10, x in enumerate((data.get("results") or [])[:n]):
            acc = x.get("primaryAccession", ""); pd = x.get("proteinDescription") or {}; rn = ((pd.get("recommendedName") or {}).get("fullName") or {}).get("value", ""); genes = x.get("genes") or []; gene = ""
            if genes and isinstance(genes[0], dict): gene = ((genes[0].get("geneName") or {}).get("value", ""))
            org = ((x.get("organism") or {}).get("scientificName") or ""); title = rn or (f"{acc}" if acc else q); snip = " · ".join(p for p in (org, gene) if p)
            results.append({"title": f"{title} ({acc})" if acc else title, "url": f"https://www.uniprot.org/uniprotkb/{acc}" if acc else "", "snippet": snip[:300], "source": "uniprot", "score": rank_score(0.9, _rk10)})
        return results
    return _engine
_PDB_SEARCH_API = "https://search.rcsb.org/rcsbsearch/v2/query"
def _build_rcsb_pdb_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 15)
    _HEADERS = {"User-Agent": UA, "Accept": "application/json", "Content-Type": "application/json"}
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        q = _ascii_tokens(query)
        if not q: return []
        to = _timeout or timeout
        body = json.dumps({"query": {"type": "terminal", "service": "full_text", "parameters": {"value": q}}, "return_type": "entry", "request_options": {"return_all_hits": True}}).encode("utf-8")
        try:
            req = urllib.request.Request(_PDB_SEARCH_API, data=body, headers=_HEADERS, method="POST")
            with http_open(req, timeout=to, engine=spec.get("_name", "")) as resp: data = json.loads(resp.read().decode("utf-8", "replace"))
        except Exception as e:
            logger.warning(f"RCSB PDB 失败: {e}")
            return []
        results = []
        for _rk11, x in enumerate((data.get("result_set") or [])[:n]):
            pid = x.get("identifier", "")
            if not pid: continue
            results.append({"title": f"PDB 结构 {pid}（{q}）", "url": f"https://www.rcsb.org/structure/{pid}", "snippet": f"RCSB PDB 实验结构 {pid}，分辨率 {x.get('score', '')}"[:300], "source": "rcsb_pdb", "score": rank_score(0.85, _rk11)})
        return results
    return _engine
_USGS_EQ_API = "https://earthquake.usgs.gov/fdsnws/event/1/query"
_USGS_PLACE_CN = {
    "日本": ("japan", dict(minlatitude=24, maxlatitude=47, minlongitude=122, maxlongitude=147)),
    "台湾": ("taiwan", dict(minlatitude=20, maxlatitude=26, minlongitude=119, maxlongitude=124)),
    "加州": (r"california|, ca\b", dict(minlatitude=32, maxlatitude=42, minlongitude=-125, maxlongitude=-114)),
    "中国": ("china", None), "香港": ("hong kong", None),
    "美国": (r", (ca|nv|ak|or|wa|hi|az|ut|mt|id|nm|tx|ok|ar|mo|ky|tn|sc|nc|ga)\b", None),
    "阿拉斯加": ("alaska", dict(minlatitude=48, maxlatitude=72, minlongitude=-170, maxlongitude=-130)),
    "夏威夷": ("hawaii", None),
    "印尼": ("indonesia", None), "菲律宾": ("philippines", None), "新西兰": ("new zealand", None),
    "智利": ("chile", None), "秘鲁": ("peru", None), "墨西哥": ("mexico", None), "土耳其": ("turkey", None),
    "伊朗": ("iran", None), "印度": ("india", None), "尼泊尔": ("nepal", None), "意大利": ("italy", None),
    "希腊": ("greece", None), "冰岛": ("iceland", None), "阿富汗": ("afghanistan", None), "缅甸": ("myanmar", None),
    "巴布亚": ("papua", None), "所罗门": ("solomon", None), "汤加": ("tonga", None), "瓦努阿图": ("vanuatu", None),
    "斐济": ("fiji", None), "关岛": ("guam", None), "千岛群岛": ("kuril", None),
}
def _build_usgs_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 12)
    _HEADERS = {"User-Agent": UA, "Accept": "application/json"}
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        q = query.strip()
        if not q: return []
        to = _timeout or timeout; place_kw = re.sub(r"(?i)(地震|earthquake|seismic|震级|magnitude|quakes?|最近|最新)", " ", q); place_kw = re.sub(r"\s+", " ", place_kw).strip()
        params = {"format": "geojson", "limit": 50, "starttime": time.strftime("%Y-%m-%d", time.gmtime(time.time() - 30 * 86400)), "minmagnitude": "2.5"}
        if place_kw:
            kw = place_kw.lower(); bbox = None
            if not re.search(r"[a-z]", kw):
                entry = _USGS_PLACE_CN.get(place_kw)
                if entry: kw, bbox = entry
            if bbox: params.update(bbox); params["limit"] = min(n * 3, 30)
            else:
                params["orderby"] = "magnitude"
        url = _USGS_EQ_API + "?" + urllib.parse.urlencode(params)
        try:
            with http_open(urllib.request.Request(url, headers=_HEADERS), timeout=to, engine=spec.get("_name", "")) as resp: data = json.loads(resp.read().decode("utf-8", "replace"))
        except Exception as e:
            logger.warning(f"USGS 失败: {e}")
            return []
        feats = data.get("features") or []
        if place_kw:
            if kw: feats = [f for f in feats if re.search(kw, str(f.get("properties", {}).get("place", "")).lower())]
        results = []
        for _rk15, f in enumerate(feats[:n]):
            p = f.get("properties", {}); mag = p.get("mag"); place = p.get("place", ""); ts = (p.get("time") or 0) // 1000; url_ = p.get("url", "")
            results.append({"title": f"M{mag} {place}", "url": url_ or "", "snippet": f"USGS 地震 · {ts and time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime(ts))}"[:300], "source": "usgs", "score": rank_score(0.85, _rk15)})
        return results
    return _engine
_PREPRINT_DOI_RE = re.compile(r"10\.\d{4,9}/[^\s\"'，。；）(（]+", re.I)
_TIMELY_TRIGGERS = frozenset({"最新", "recent", "预印本", "预印"})
def _build_biorxiv_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 12)
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        from datetime import date, timedelta
        to = _timeout or timeout
        from engines_base import _http_get_raw
        q = (query or "").strip(); m = _PREPRINT_DOI_RE.search(q)
        headers = {"Accept": "application/json"}
        if m:
            doi = m.group(0).rstrip("."); server = "medrxiv" if ("medrxiv" in q.lower()) else "biorxiv"
            url = f"https://api.biorxiv.org/details/{server}/{doi}"
            raw = _http_get_raw(url, headers, to, engine="biorxiv")
            if not raw: return []
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                return []
            coll = data.get("collection") or []; items = coll
        else:
            kws = [w for w in q.lower().split() if w not in _TIMELY_TRIGGERS]
            if kws:
                return []
            end = date.today(); start = end - timedelta(days=3)
            url = (f"https://api.biorxiv.org/details/biorxiv/" f"{start.isoformat()}/{end.isoformat()}/0")
            raw = _http_get_raw(url, headers, to, engine="biorxiv")
            if not raw: return []
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                return []
            coll = data.get("collection") or []
            items = coll[:n]
        results = []
        for c in items:
            doi = str(c.get("doi") or "")
            results.append({"title": str(c.get("title") or "")[:120], "url": f"https://doi.org/{doi}" if doi else "https://www.biorxiv.org/", "snippet": f"{str(c.get('authors') or '')[:80]} | {str(c.get('abstract') or '')[:220]}", "source": "biorxiv", "score": 0.9 if m else 0.75, "published_at": str(c.get("date") or "")[:10]})
        return results
    return _engine
_DOI_RE = re.compile(r"10\.\d{4,9}/[0-9A-Za-z._()/:;-]+")
_LIST_CAP = 5
def _doi_of(query: str) -> str:
    match = _DOI_RE.search(query or "")
    return match.group(0).rstrip(".,;)）]") if match else ""
def _doi_key(doi: str) -> str:
    text = (doi or "").strip().lower()
    for prefix in ("https://doi.org/", "http://doi.org/"):
        if text.startswith(prefix): return text[len(prefix):]
    return text
def _count_of(payload: Any) -> str:
    row = payload[0] if isinstance(payload, list) and payload else payload
    if isinstance(row, dict) and row.get("count") is not None: return str(row.get("count"))
    return ""
def _fetch_json(url: str, timeout: float, engine: str) -> Any:
    try:
        return _http_json(url, timeout, engine=engine)
    except Exception as exc:
        logger.warning(f"{engine} 取数失败: {exc}")
        return None
def _titles_openalex(dois: list[str], timeout: float, engine: str) -> dict[str, str]:
    filt = "|".join(urllib.parse.quote(doi, safe="/") for doi in dois)
    payload = _fetch_json(f"https://api.openalex.org/works?filter=doi:{filt}&per-page={len(dois)}&select=display_name,doi", timeout, engine)
    if not isinstance(payload, dict): return {}
    found: dict[str, str] = {}
    for item in (payload or {}).get("results") or []:
        title = str(item.get("display_name") or "").strip()
        key = _doi_key(str(item.get("doi") or ""))
        if key and title: found[key] = title
    return found
def _titles_crossref(dois: list[str], timeout: float, engine: str) -> dict[str, str]:
    filt = ",".join("doi:" + urllib.parse.quote(doi, safe="/") for doi in dois)
    payload = _fetch_json(f"https://api.crossref.org/works?filter={filt}&select=DOI,title&rows={len(dois)}", timeout, engine)
    if not isinstance(payload, dict): return {}
    found: dict[str, str] = {}
    items = ((payload or {}).get("message") or {}).get("items") or []
    for item in items:
        titles = item.get("title") or []
        title = str(titles[0]).strip() if titles else ""
        key = _doi_key(str(item.get("DOI") or ""))
        if key and title: found[key] = title
    return found
def _paper_title(doi: str, titles: dict[str, str]) -> str:
    return titles.get(_doi_key(doi)) or doi
def _fit_lists(citations: list[dict[str, Any]], references: list[dict[str, Any]], n: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """计数行占 1 条。剩下的名额两边都分，避免默认 5 条时参考文献整段被挤掉。"""
    slots = max(0, int(n or 1) - 1)
    cite_n = min(len(citations), _LIST_CAP, (slots + 1) // 2)
    ref_n = min(len(references), _LIST_CAP, max(0, slots - cite_n))
    spare = slots - cite_n - ref_n
    if spare > 0:
        extra = min(spare, min(len(citations), _LIST_CAP) - cite_n)
        cite_n += extra
        spare -= extra
    if spare > 0: ref_n = min(len(references), _LIST_CAP, ref_n + spare)
    return citations[:cite_n], references[:ref_n]
def _titles_raced(dois: list[str], timeout: float, engine: str) -> dict[str, str]:
    """OpenAlex 与 Crossref 并行补题名。OpenAlex 优先，缺的用 Crossref。"""
    if not dois or timeout < 0.8: return {}
    pool = ThreadPoolExecutor(max_workers=2)
    try:
        jobs = (pool.submit(_titles_openalex, dois, timeout, engine), pool.submit(_titles_crossref, dois, timeout, engine))
        done, pending = wait(jobs, timeout=timeout + 0.4)
        for job in pending: job.cancel()
        found: list[dict[str, str]] = []
        for job in jobs:
            if job not in done: found.append({}); continue
            try: found.append(job.result() or {})
            except Exception: found.append({})
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    titles = dict(found[0])
    for key, title in found[1].items(): titles.setdefault(key, title)
    return titles
def _build_opencitations_engine(spec: dict[str, Any]) -> Any:
    """DOI → 被引次数，加施引与参考文献样本。题名优先 OpenAlex，失败用 Crossref。"""
    timeout = spec.get("timeout", 12); name = spec.get("_name", "opencitations")
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        doi = _doi_of(query)
        if not doi: return []
        started = time.monotonic()
        to = float(_timeout or timeout); encoded = urllib.parse.quote(doi, safe="/")
        base = "https://api.opencitations.net/index/v1"
        urls = {"count": f"{base}/citation-count/{encoded}", "refs": f"{base}/references/{encoded}", "cites": f"{base}/citations/{encoded}"}
        # 免费源把 n=5 抬到缓存桶 10。多返回的新施引会被新鲜度精排占满默认 5 条，
        # 计数行和参考文献就看不见。卡片固定 5 条：计数 + 两侧样本。
        card_n = 5
        count, references, citations, titles = "", [], [], {}
        pool = ThreadPoolExecutor(max_workers=5)
        try:
            fetched = {key: pool.submit(_fetch_json, url, to, name) for key, url in urls.items()}
            subject_job = pool.submit(_titles_crossref, [doi], min(to, 6.0), name)
            ref_title_job = None
            pending = set(fetched.values())
            payload: dict[str, Any] = {}
            while pending:
                left = to - (time.monotonic() - started)
                if left <= 0.05: break
                done, pending = wait(pending, timeout=left, return_when=FIRST_COMPLETED)
                if not done: break
                for job in done:
                    key = next(k for k, item in fetched.items() if item is job)
                    payload[key] = job.result()
                if ref_title_job is None and "refs" in payload:
                    early = [row for row in (payload.get("refs") or []) if isinstance(row, dict) and row.get("cited")]
                    early.sort(key=lambda row: str(row.get("creation") or ""), reverse=True)
                    seed = [str(row.get("cited")) for row in early[:4]]
                    if seed: ref_title_job = pool.submit(_titles_raced, seed, min(to, 4.0), name)
            count = _count_of(payload.get("count"))
            references = [row for row in (payload.get("refs") or []) if isinstance(row, dict) and row.get("cited")]
            citations = [row for row in (payload.get("cites") or []) if isinstance(row, dict) and row.get("citing")]
            references.sort(key=lambda row: str(row.get("creation") or ""), reverse=True)
            citations.sort(key=lambda row: str(row.get("creation") or ""), reverse=True)
            citations, references = _fit_lists(citations, references, card_n)
            title_jobs = [subject_job] if ref_title_job is None else [subject_job, ref_title_job]
            slack = max(0.0, to - (time.monotonic() - started) - 0.4)
            if slack >= 0.8 and any(not job.done() for job in title_jobs):
                wait(title_jobs, timeout=min(3.0, slack))
            if subject_job.done():
                try:
                    subject_title = (subject_job.result() or {}).get(_doi_key(doi)) or ""
                    if subject_title: titles[_doi_key(doi)] = subject_title
                except Exception: pass
            if ref_title_job is not None and ref_title_job.done():
                try: titles.update(ref_title_job.result() or {})
                except Exception: pass
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        if not count and not citations and not references: return []
        wanted = [item for item in [str(row.get("citing")) for row in citations] + [str(row.get("cited")) for row in references] if _doi_key(item) not in titles]
        remain = max(0.0, to - (time.monotonic() - started) - 0.4)
        if wanted and remain >= 1.2:
            for key, title in _titles_raced(wanted, min(remain, 6.0), name).items(): titles.setdefault(key, title)
        paper = titles.pop(_doi_key(doi), "")
        rows: list[dict[str, Any]] = []
        summary = f"{paper} · OpenCitations 被引 {count or '未知'} 次" if paper else f"OpenCitations 被引 {count or '未知'} 次"
        summary += f" · 施引样本 {len(citations)} 篇 · 参考文献样本 {len(references)} 篇"
        rows.append({"title": f"{doi} 被引 {count or '未知'} 次", "url": f"https://doi.org/{doi}", "snippet": summary, "source": name, "score": rank_score(0.85, 0)})
        for rank, row in enumerate(citations, start=1):
            cited_by = str(row.get("citing")); created = str(row.get("creation") or "")[:10]
            rows.append({"title": f"施引 · {_paper_title(cited_by, titles)}"[:200], "url": f"https://doi.org/{cited_by}", "snippet": f"{doi} 的施引 · {created}".strip(), "published_at": created, "source": name, "score": rank_score(0.75, rank)})
        for rank, row in enumerate(references, start=len(citations) + 1):
            cited = str(row.get("cited")); created = str(row.get("creation") or "")[:10]
            rows.append({"title": f"参考文献 · {_paper_title(cited, titles)}"[:200], "url": f"https://doi.org/{cited}", "snippet": f"{doi} 的参考文献 · {created}".strip(), "published_at": created, "source": name, "score": rank_score(0.7, rank)})
        return rows
    return _engine
