#!/usr/bin/env python3
"""批次九构建器：免密钥垂直数据源扩展（2026-09-13）。"""
from __future__ import annotations
import json, re, time, urllib.error, urllib.parse, urllib.request
from typing import Any
from engines_base import (rank_score, safe_search, http_open)
from engines_http import (UA, http_json as _shared_http_json, http_text as _shared_http_text, lazy_logger)
logger = lazy_logger()
_UA = UA
_EGOV_ENTRIES: list[str] | None = None
_EGOV_FETCHED_AT: float = 0.0
def _latin_query(q: str) -> str:
    if not q: return ""
    stripped = re.sub(r"[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]+", " ", q); stripped = re.sub(r"[^A-Za-z0-9\-\s]", " ", stripped); return " ".join(stripped.split())
def _terms(q: str) -> list[str]: return [t for t in re.split(r"[\s\u3000]+", (q or "").strip()) if t]
def _json(url: str, to: float, engine: str = "") -> Any: return _shared_http_json(url, to, engine=engine, headers={"Accept": "application/json"}, ua=_UA, accept_partial=True, opener=http_open)
def _text(url: str, to: float, engine: str = "", accept: str = "*/*") -> str: return _shared_http_text(url, to, engine=engine, headers={"Accept": accept}, ua=_UA, accept_partial=True, opener=http_open)
def _build_who_don_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 15)
    base = "https://www.who.int/api/news/diseaseoutbreaknews"
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        to = _timeout or timeout; q = (query or "").strip(); url = base
        try:
            data = _json(url, to, spec.get("_name", ""))
        except Exception as e:
            logger.warning(f"WHO DON 失败: {e}")
            return []
        if isinstance(data, list): items = data
        else:
            items = data.get("value") or []
        if not isinstance(items, list): return []
        items = sorted([i for i in items if isinstance(i, dict)], key=lambda i: str(i.get("PublicationDate") or ""), reverse=True)
        items = [i for i in items if (i.get("Title") or i.get("OverrideTitle"))]; terms = [t for t in _terms(q.lower()) if len(t) > 1]; hits, rest = [], []
        for it in items:
            if not isinstance(it, dict): continue
            blob = " ".join(str(it.get(k) or "") for k in ("Title", "OverrideTitle", "Overview")).lower()
            (hits if (terms and any(t in blob for t in terms)) else rest).append(it)
        out = (hits + rest)[:n]
        results = []
        for _rk, it in enumerate(out):
            title = str(it.get("Title") or it.get("OverrideTitle") or "").strip()
            if not title: continue
            results.append({"title": title[:200], "url": f"https://www.who.int/emergencies/disease-outbreak-news/item/{it.get('Id','')}", "snippet": str(it.get("Overview") or it.get("Summary") or "").strip()[:300], "source": "who_don", "score": rank_score(0.9, _rk), "published_at": it.get("PublicationDate") or ""})
        return results
    return _engine
def _build_who_gho_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 15)
    base = "https://ghoapi.azureedge.net/api/Indicator"
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        to = _timeout or timeout; q = (query or "").strip().lower()
        if not q: return []
        try:
            data = _json(base, to, spec.get("_name", ""))
        except Exception as e:
            logger.warning(f"WHO GHO 失败: {e}")
            return []
        vals = data.get("value") or []; terms = [t for t in _terms(q) if len(t) > 2]; scored = []
        for it in vals:
            if not isinstance(it, dict): continue
            name = str(it.get("IndicatorName") or ""); code = str(it.get("IndicatorCode") or ""); low = f"{name} {code}".lower(); hits = sum(1 for t in terms if t in low)
            if hits: scored.append((hits, name, code))
        scored.sort(key=lambda x: -x[0])
        results = []
        for _rk, (_h, name, code) in enumerate(scored[:n]): results.append({"title": name[:200], "url": f"https://www.who.int/data/gho/data/indicators/indicator-details/GHO/{code}", "snippet": f"WHO GHO 指标 · {code}"[:300], "source": "who_gho", "score": rank_score(0.85, _rk)})
        return results
    return _engine
def _build_gdacs_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 20)
    base = ("https://www.gdacs.org/gdacsapi/api/events/geteventlist/SEARCH" "?eventlist=EQ,TC,FL,WF,DR,VO")
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        to = _timeout or timeout; q = (query or "").strip().lower()
        try:
            data = _json(base, to, spec.get("_name", ""))
        except Exception as e:
            logger.warning(f"GDACS 失败: {e}")
            return []
        feats = data.get("features") or []; terms = [t for t in _terms(q) if len(t) > 2]; hits, rest = [], []
        for f in feats:
            if not isinstance(f, dict): continue
            p = f.get("properties") or {}; blob = f"{p.get('name','')} {p.get('eventtype','')} {p.get('htmldescription','')}".lower()
            (hits if (terms and any(t in blob for t in terms)) else rest).append(p)
        out = (hits + rest)[:n]
        results = []
        for _rk, p in enumerate(out):
            name = (p.get("name") or p.get("htmldescription") or "").strip()
            if not name: continue
            alert = (p.get("alertlevel") or "").lower(); base_score = 0.9 if alert in ("red",) else (0.85 if alert == "orange" else 0.8); u = p.get("url")
            if isinstance(u, dict): link = u.get("report") or u.get("geometry") or ""
            else:
                link = u or ""
            if not link: link = "https://www.gdacs.org/"
            results.append({"title": f"[{(p.get('eventtype') or '').upper()}] {name}"[:200], "url": link, "snippet": (p.get("htmldescription") or "")[:300], "source": "gdacs", "score": rank_score(base_score, _rk), "published_at": (p.get("fromdate") or "")[:10]})
        return results
    return _engine
def _build_obis_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 15)
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        to = _timeout or timeout; q = (query or "").strip()
        if not q: return []
        q = _latin_query(q)
        if not q: return []
        url = ("https://api.obis.org/v3/occurrence?scientificname=" f"{urllib.parse.quote(q)}&size={n}")
        try:
            data = _json(url, to, spec.get("_name", ""))
        except Exception as e:
            logger.warning(f"OBIS 失败: {e}")
            return []
        total = data.get("total"); results = []; seen = set()
        for _rk, r in enumerate((data.get("results") or [])[:n]):
            if not isinstance(r, dict): continue
            sci = r.get("scientificName") or r.get("acceptedNameUsage") or ""
            if not sci or sci in seen: continue
            seen.add(sci)
            results.append({"title": f"{sci}（海洋观测记录）"[:200], "url": "https://obis.org/", "snippet": (f"OBIS 海洋生物多样性 · 记录总数 {total} · " f"深度 {r.get('depth','-')} m")[:300], "source": "obis", "score": rank_score(0.85, _rk)})
        return results
    return _engine
def _build_worms_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 15)
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        to = _timeout or timeout; q = (query or "").strip(); q = _latin_query(q)
        if not q: return []
        url = f"https://www.marinespecies.org/rest/AphiaRecordsByName/{urllib.parse.quote(q)}?like=true"
        try:
            data = _json(url, to, spec.get("_name", ""))
        except Exception as e:
            logger.warning(f"WoRMS 失败: {e}")
            return []
        if not isinstance(data, list): return []
        results = []
        for _rk, r in enumerate(data[:n]):
            if not isinstance(r, dict): continue
            name = r.get("scientificname") or ""
            if not name: continue
            results.append({"title": f"{name}（{'已接受名' if r.get('status') == 'accepted' else r.get('status') or ''}）"[:200], "url": f"https://www.marinespecies.org/aphia.php?p=taxdetails&id={r.get('AphiaID','')}", "snippet": (f"WoRMS AphiaID {r.get('AphiaID','')} · {r.get('rank','')} · " f"{r.get('kingdom','')}")[:300], "source": "worms", "score": rank_score(0.85, _rk)})
        return results
    return _engine
_EC_COUNTRY = {"germany": "de", "德国": "de", "france": "fr", "法国": "fr", "spain": "es", "西班牙": "es", "italy": "it", "意大利": "it", "poland": "pl", "波兰": "pl", "austria": "at", "奥地利": "at", "netherlands": "nl", "荷兰": "nl", "belgium": "be", "比利时": "be", "switzerland": "ch", "瑞士": "ch", "denmark": "dk", "丹麦": "dk", "sweden": "se", "瑞典": "se", "norway": "no", "挪威": "no", "portugal": "pt", "葡萄牙": "pt", "czech": "cz", "捷克": "cz"}
_EC_LABEL = {"de": "德国", "fr": "法国", "es": "西班牙", "it": "意大利", "pl": "波兰", "at": "奥地利", "nl": "荷兰", "be": "比利时", "ch": "瑞士", "dk": "丹麦", "se": "瑞典", "no": "挪威", "pt": "葡萄牙", "cz": "捷克"}
def _build_energy_charts_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 20)
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        to = _timeout or timeout; q = (query or "").strip(); low = q.lower(); cc = None
        for k, v in _EC_COUNTRY.items():
            if k in low: cc = v; break
        if cc is None:
            cc = "de"  # 默认德国（数据集覆盖最全）
        from datetime import date, timedelta
        end = date.today(); start = end - timedelta(days=1)
        url = ("https://api.energy-charts.info/public_power?country=" f"{cc}&start={start.isoformat()}&end={end.isoformat()}")
        try:
            data = _json(url, to, spec.get("_name", ""))
        except Exception as e:
            logger.warning(f"Energy-Charts 失败: {e}")
            return []
        types = data.get("production_types") or []
        if not isinstance(types, list): return []
        label = _EC_LABEL.get(cc, cc.upper()); results = []; ranked = []
        for t in types:
            if not isinstance(t, dict): continue
            name = t.get("name") or ""; series = t.get("data") or []; total = sum(v for v in series if isinstance(v, (int, float))); ranked.append((total, name))
        ranked.sort(key=lambda x: -x[0])
        for _rk, (total, name) in enumerate(ranked[:n]):
            if not name: continue
            results.append({"title": f"{label} 发电结构 · {name}"[:200], "url": "https://www.energy-charts.info/", "snippet": (f"{label} 近 24h {name} 累计发电 {round(total/1000, 1)} GWh " f"（数据来源 Fraunhofer ISE Energy-Charts）")[:300], "source": "energy_charts", "score": rank_score(0.85, _rk)})
        return results
    return _engine
def _build_jolpica_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 20)
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        to = _timeout or timeout; q = (query or "").strip().lower(); year = None; m = re.search(r"\b(19|20)\d{2}\b", q)
        if m: year = m.group(0)
        else:
            from datetime import date
            year = str(date.today().year)
        url = f"https://api.jolpi.ca/ergast/f1/{year}/driverstandings/"
        try:
            data = _json(url, to, spec.get("_name", ""))
        except Exception as e:
            logger.warning(f"Jolpica 失败: {e}")
            return []
        try:
            lists = data["MRData"]["StandingsTable"]["StandingsLists"][0]["DriverStandings"]
        except (KeyError, IndexError, TypeError):
            return []
        results = []; terms = [t for t in _terms(q) if len(t) > 2 and not t.isdigit()]; filtered = []
        for d in lists:
            if not isinstance(d, dict): continue
            drv = d.get("Driver") or {}; nm = f"{drv.get('givenName','')} {drv.get('familyName','')}".strip()
            cons = ", ".join((c.get("Constructor") or {}).get("name", "") for c in (d.get("Constructors") or []) if isinstance(c, dict)); blob = f"{nm} {cons}".lower()
            filtered.append((1 if (terms and any(t in blob for t in terms)) else 0, d, nm, cons))
        filtered.sort(key=lambda x: -x[0])
        for _rk, (_h, d, nm, cons) in enumerate(filtered[:n]):
            if not nm: continue
            results.append({"title": f"F1 {year} 车手积分榜 · P{d.get('position','')} {nm}"[:200], "url": (d.get("Driver") or {}).get("url") or "https://www.formula1.com/", "snippet": (f"{nm} · {cons} · 积分 {d.get('points','')} · 胜场 {d.get('wins','')}" f"（{year} 赛季）")[:300], "source": "jolpica", "score": rank_score(0.85, _rk)})
        return results
    return _engine
def _build_openf1_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 20)
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        to = _timeout or timeout; q = (query or "").strip().lower()
        try:
            sessions = _json("https://api.openf1.org/v1/sessions?year=2026", to, spec.get("_name", ""))
        except Exception as e:
            logger.warning(f"OpenF1 sessions 失败: {e}")
            return []
        if not isinstance(sessions, list) or not sessions: return []
        sk = None
        for s in reversed(sessions):
            if isinstance(s, dict) and s.get("session_key"): sk = s["session_key"]; break
        if sk is None: return []
        try:
            drivers = _json(f"https://api.openf1.org/v1/drivers?session_key={sk}", to, spec.get("_name", ""))
        except Exception as e:
            logger.warning(f"OpenF1 drivers 失败: {e}")
            return []
        if not isinstance(drivers, list): return []
        terms = [t for t in _terms(q) if len(t) > 2]; rows = []
        for d in drivers:
            if not isinstance(d, dict): continue
            nm = d.get("full_name") or d.get("broadcast_name") or ""; team = d.get("team_name") or ""; blob = f"{nm} {team}".lower(); rows.append((1 if (terms and any(t in blob for t in terms)) else 0, d, nm, team))
        rows.sort(key=lambda x: -x[0])
        results = []
        for _rk, (_h, d, nm, team) in enumerate(rows[:n]):
            if not nm: continue
            results.append({"title": f"F1 {nm} · {team}"[:200], "url": "https://openf1.org/", "snippet": (f"车号 {d.get('driver_number','')} · {team} · " f"{d.get('country_code','')}（OpenF1 遥测数据）")[:300], "source": "openf1", "score": rank_score(0.8, _rk)})
        return results
    return _engine
def _build_openligadb_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 15)
    LEAGUES = {"bundesliga": "bl1", "德甲": "bl1", "bl1": "bl1", "bl2": "bl2", "德乙": "bl2", "premier": "bl1"}
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        to = _timeout or timeout; q = (query or "").strip(); low = q.lower(); league = "bl1"
        for k, v in LEAGUES.items():
            if k in low: league = v; break
        from datetime import date
        season = date.today().year
        url = f"https://api.openligadb.de/getmatchdata/{league}/{season}"
        try:
            data = _json(url, to, spec.get("_name", ""))
        except Exception as e:
            logger.warning(f"OpenLigaDB 失败: {e}")
            return []
        if not isinstance(data, list): return []
        terms = [t for t in _terms(low) if len(t) > 2 and not t.isdigit()]; rows = []
        for m in data:
            if not isinstance(m, dict): continue
            t1 = ((m.get("team1") or {}).get("teamName") or ""); t2 = ((m.get("team2") or {}).get("teamName") or ""); blob = f"{t1} {t2}".lower(); rows.append((1 if (terms and any(t in blob for t in terms)) else 0, m, t1, t2))
        rows.sort(key=lambda x: x[0])
        hits = [r for r in rows if r[0] == 1]
        pool = (hits if hits else rows)[:n]
        results = []
        for _rk, (_h, m, t1, t2) in enumerate(pool):
            if not t1 and not t2: continue
            res = m.get("matchResults") or []; score_txt = ""
            if res and isinstance(res[-1], dict): score_txt = f" 比分 {res[-1].get('pointsTeam1','')}-{res[-1].get('pointsTeam2','')}"
            results.append({"title": f"{t1} vs {t2}{score_txt}"[:200], "url": "https://www.openligadb.de/", "snippet": (f"{m.get('leagueName','')} · 第 {m.get('groupName') or ''} 轮 · " f"{str(m.get('matchDateTime',''))[:16]}")[:300], "source": "openligadb", "score": rank_score(0.8, _rk), "published_at": str(m.get("matchDateTime") or "")[:10]})
        return results
    return _engine
def _build_listenbrainz_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 15)
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        to = _timeout or timeout; q = (query or "").strip().lower()
        url = "https://api.listenbrainz.org/1/stats/sitewide/artists?range=week"
        try:
            data = _json(url, to, spec.get("_name", ""))
        except Exception as e:
            logger.warning(f"ListenBrainz 失败: {e}")
            return []
        arts = ((data.get("payload") or {}).get("artists")) or []; terms = [t for t in _terms(q) if len(t) > 2]; rows = []
        for a in arts:
            if not isinstance(a, dict): continue
            nm = a.get("artist_name") or ""; rows.append((1 if (terms and any(t in nm.lower() for t in terms)) else 0, a, nm))
        rows.sort(key=lambda x: -x[0])
        results = []
        for _rk, (_h, a, nm) in enumerate(rows[:n]):
            if not nm: continue
            results.append({"title": f"{nm}（本周收听榜）"[:200], "url": f"https://listenbrainz.org/artist/{a.get('artist_mbid','')}", "snippet": f"ListenBrainz 全站本周收听 {a.get('listen_count','')} 次"[:300], "source": "listenbrainz", "score": rank_score(0.75, _rk)})
        return results
    return _engine
def _build_egov_law_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 20)
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        to = _timeout or timeout; q = (query or "").strip()
        if not q: return []
        global _EGOV_ENTRIES, _EGOV_FETCHED_AT
        now = time.time()
        if _EGOV_ENTRIES is None or (now - _EGOV_FETCHED_AT) > 3600:
            try:
                xml = _text("https://laws.e-gov.go.jp/api/1/lawlists/1", to, spec.get("_name", ""), "application/xml")
            except Exception as e:
                logger.warning(f"e-Gov 失败: {e}")
                return []
            _EGOV_ENTRIES = re.findall(r"<LawNameListInfo>(.*?)</LawNameListInfo>", xml, re.S); _EGOV_FETCHED_AT = now
        entries = _EGOV_ENTRIES; _STOP = {"日本", "日语", "日文", "条文", "法律", "法令", "法条", "japan", "japanese"}; terms = [t for t in _terms(q) if t and t.lower() not in _STOP]; expanded = []
        for t in terms:
            if not t: continue
            if t.startswith(("日本", "日本国")): t = t[2:] if t.startswith("日本国") else t[2:]
            if t: expanded.append(t)
            if len(t) >= 4 and not t.isascii():
                for i in range(len(t) - 1): expanded.append(t[i:i + 2])
        terms = list(dict.fromkeys(expanded)) or [q]; hits = []
        for e in entries:
            mid = re.search(r"<LawId>(.*?)</LawId>", e, re.S); mnm = re.search(r"<LawName>(.*?)</LawName>", e, re.S); mno = re.search(r"<LawNo>(.*?)</LawNo>", e, re.S)
            if not mnm: continue
            name = mnm.group(1).strip(); blob = f"{name} {mno.group(1) if mno else ''}"; score = sum(1 for t in terms if t in blob)
            if score or any(t in blob for t in terms): hits.append((score, name, mid.group(1).strip() if mid else "", mno.group(1).strip() if mno else ""))
        hits.sort(key=lambda x: -x[0])
        results = []
        for _rk, (_s, name, lid, lno) in enumerate(hits[:n]):
            _row = {"title": name[:200], "url": f"https://laws.e-gov.go.jp/law/{lid}" if lid else "https://laws.e-gov.go.jp/", "snippet": f"日本法令 · {lno}（e-Gov 法令検索）"[:300], "source": "egov_law", "score": rank_score(0.85, _rk)}
            if lid: _row["full_text_url"] = f"https://laws.e-gov.go.jp/api/1/lawdata/{lid}"
            results.append(_row)
        return results
    return _engine
def _build_k10plus_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 30)
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        to = _timeout or timeout; q = (query or "").strip()
        if not q: return []
        url = ("https://sru.k10plus.de/gvk?version=1.1&operation=searchRetrieve" f"&query={urllib.parse.quote('pica.all=' + q)}" f"&maximumRecords={max(n, 1)}&recordSchema=dc")
        try:
            xml = _text(url, to, spec.get("_name", ""), "application/xml")
        except Exception as e:
            logger.warning(f"K10plus 失败: {e}")
            return []
        recs = re.findall(r"<(?:\w+:)?record[^>]*>(.*?)</(?:\w+:)?record>", xml, re.S)
        if not recs: recs = []
        results = []
        for _rk, r in enumerate(recs[:n]):
            t = re.search(r"<dc:title\b[^>]*>(.*?)</dc:title>", r, re.S)
            c = re.search(r"<dc:(?:creator|contributor)\b[^>]*>(.*?)</dc:(?:creator|contributor)>", r, re.S)
            d = re.search(r"<dc:date\b[^>]*>(.*?)</dc:date>", r, re.S)
            i = re.search(r"<dc:identifier\b[^>]*>(.*?)</dc:identifier>", r, re.S)
            if not t: continue
            title = re.sub(r"<[^>]+>", "", t.group(1)).strip()
            if not title: continue
            results.append({"title": title[:200], "url": (re.sub(r"<[^>]+>", "", i.group(1)).strip() if i else "https://k10plus.de/"), "snippet": (f"{re.sub(r'<[^>]+>','',c.group(1)).strip() if c else ''} · " f"{re.sub(r'<[^>]+>','',d.group(1)).strip() if d else ''}" "（K10plus 联合目录）")[:300], "source": "k10plus", "score": rank_score(0.8, _rk)})
        return results
    return _engine
def _build_ror_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 15)
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        to = _timeout or timeout; q = (query or "").strip()
        if not q: return []
        url = f"https://api.ror.org/organizations?query={urllib.parse.quote(q)}"
        try:
            data = _json(url, to, spec.get("_name", ""))
        except Exception as e:
            logger.warning(f"ROR 失败: {e}")
            return []
        results = []; items = data.get("items")
        if not isinstance(items, list): items = []
        for _rk, o in enumerate(items[:n]):
            if not isinstance(o, dict): continue
            name = ""; names = o.get("names") or []
            for nm in names:
                if not isinstance(nm, dict): continue
                types = nm.get("types") or []
                if "ror_display" in types: name = str(nm.get("value") or "").strip(); break
            if not name:
                for nm in names:
                    if isinstance(nm, dict) and nm.get("value"): name = str(nm["value"]).strip(); break
            if not name: continue
            country = ""
            for loc in (o.get("locations") or []):
                if isinstance(loc, dict):
                    gd = loc.get("geonames_details") or {}
                    if gd.get("country_name"): country = str(gd["country_name"]); break
            domains = ", ".join((o.get("domains") or [])[:2])
            results.append({"title": name[:200], "url": o.get("id") or "", "snippet": (f"ROR {str(o.get('id','')).rsplit('/',1)[-1]} · " f"{country} · {domains}（研究机构唯一标识）")[:300], "source": "ror", "score": rank_score(0.8, _rk)})
        return results
    return _engine
def _build_noaa_swpc_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 15)
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        to = _timeout or timeout; q = (query or "").strip().lower(); results = []
        try:
            kp = _json("https://services.swpc.noaa.gov/products/noaa-planetary-k-index.json", to, spec.get("_name", ""))
            if isinstance(kp, list) and len(kp) > 1:
                for _rk, row in enumerate(list(reversed(kp[1:]))[:max(1, n // 2)]):
                    if not isinstance(row, list) or len(row) < 3: continue
                    results.append({"title": f"行星 Kp 指数 {row[1]}（{str(row[0])[:16]}）"[:200], "url": "https://www.swpc.noaa.gov/products/planetary-k-index", "snippet": f"NOAA SWPC 地磁活动指数 Kp={row[1]} · a_running={row[2]}"[:300], "source": "noaa_swpc", "score": rank_score(0.85, len(results))})
        except Exception as e:
            logger.warning(f"SWPC Kp 失败: {e}")
        try:
            regs = _json("https://services.swpc.noaa.gov/json/solar_regions.json", to, spec.get("_name", ""))
            if isinstance(regs, list):
                for reg in list(reversed(regs))[:max(1, n - len(results))]:
                    if not isinstance(reg, dict): continue
                    results.append({"title": f"太阳活动区 {reg.get('region','')}（{reg.get('location','')}）"[:200], "url": "https://www.swpc.noaa.gov/products/solar-regions", "snippet": (f"NOAA SWPC 太阳活动区 · X 级耀斑 {reg.get('x_xray_events',0)} · " f"M 级 {reg.get('m_flares',0)}")[:300], "source": "noaa_swpc", "score": rank_score(0.8, len(results))})
        except Exception as e:
            logger.warning(f"SWPC regions 失败: {e}")
        return results[:n]
    return _engine
def _build_satnogs_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 20)
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        to = _timeout or timeout; q = (query or "").strip()
        if not q: return []
        if q.isdigit() and 3 <= len(q) <= 6: url = (f"https://db.satnogs.org/api/satellites/?format=json" f"&norad_cat_id={urllib.parse.quote(q)}")
        else:
            url = f"https://db.satnogs.org/api/satellites/?format=json&limit={n}"
        try:
            data = _json(url, to, spec.get("_name", ""))
        except Exception as e:
            logger.warning(f"SatNOGS 失败: {e}")
            return []
        if not isinstance(data, list): return []
        results = []
        for _rk, s in enumerate(data[:n]):
            if not isinstance(s, dict): continue
            name = (s.get("name") or "").strip()
            if not name: continue
            results.append({"title": f"{name}（NORAD {s.get('norad_cat_id','')}）"[:200], "url": f"https://db.satnogs.org/satellite/{s.get('norad_cat_id','')}", "snippet": (f"卫星状态 {s.get('status','')} · 发射 {s.get('launched','')}" "（SatNOGS DB）")[:300], "source": "satnogs", "score": rank_score(0.8, _rk), "published_at": s.get("launched") or ""})
        return results
    return _engine
def _build_tle_mirror_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 15)
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        to = _timeout or timeout; q = (query or "").strip()
        if not q: return []
        url = f"https://tle.ivanstanojevic.me/api/tle?search={urllib.parse.quote(q)}"
        try:
            data = _json(url, to, spec.get("_name", ""))
        except Exception as e:
            logger.warning(f"TLE 镜像失败: {e}")
            return []
        members = data.get("member") or []; results = []
        for _rk, m in enumerate(members[:n]):
            if not isinstance(m, dict): continue
            name = (m.get("name") or "").strip()
            if not name: continue
            line1 = m.get("line1") or ""
            results.append({"title": f"{name}（TLE 轨道根数）"[:200], "url": f"https://tle.ivanstanojevic.me/api/tle/{m.get('satelliteId','')}", "snippet": (f"NORAD {m.get('satelliteId','')} · {str(line1)[:60]}" "（第三方 TLE 镜像，非官方 SLA）")[:300], "source": "tle_mirror", "score": rank_score(0.75, _rk)})
        return results
    return _engine
_VPIC_ZH = {
    "特斯拉": "TESLA", "比亚迪": "BYD", "蔚来": "NIO", "小鹏": "XPENG",
    "理想": "LI AUTO", "吉利": "GEELY", "长城": "GREAT WALL", "奇瑞": "CHERY",
    "长安": "CHANGAN", "上汽": "SAIC", "一汽": "FAW", "广汽": "GAC",
    "东风": "DONGFENG", "北汽": "BAIC", "五菱": "WULING", "红旗": "HONGQI",
    "丰田": "TOYOTA", "本田": "HONDA", "日产": "NISSAN", "马自达": "MAZDA",
    "大众": "VOLKSWAGEN", "奥迪": "AUDI", "宝马": "BMW", "奔驰": "MERCEDES-BENZ",
    "保时捷": "PORSCHE", "福特": "FORD", "通用": "GENERAL MOTORS",
    "别克": "BUICK", "雪佛兰": "CHEVROLET", "凯迪拉克": "CADILLAC",
    "现代": "HYUNDAI", "起亚": "KIA", "沃尔沃": "VOLVO", "路虎": "LAND ROVER",
    "捷豹": "JAGUAR", "标致": "PEUGEOT", "雪铁龙": "CITROEN", "雷诺": "RENAULT",
    "菲亚特": "FIAT", "法拉利": "FERRARI", "兰博基尼": "LAMBORGHINI",
    "玛莎拉蒂": "MASERATI", "宾利": "BENTLEY", "劳斯莱斯": "ROLLS-ROYCE",
    "阿斯顿马丁": "ASTON MARTIN", "三菱": "MITSUBISHI", "铃木": "SUZUKI",
    "斯巴鲁": "SUBARU", "雷克萨斯": "LEXUS", "英菲尼迪": "INFINITI",
    "讴歌": "ACURA", "吉普": "JEEP", "道奇": "DODGE", "克莱斯勒": "CHRYSLER",
    "斯柯达": "SKODA", "西雅特": "SEAT", "欧宝": "OPEL", "依维柯": "IVECO",
}
def _build_nhtsa_vpic_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 20)
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        to = _timeout or timeout; q = (query or "").strip()
        if not q: return []
        try:
            data = _json("https://vpic.nhtsa.dot.gov/api/vehicles/getallmakes?format=json", to, spec.get("_name", ""))
        except Exception as e:
            logger.warning(f"NHTSA vPIC 失败: {e}")
            return []
        makes = (data.get("Results") or []); _NOISE = {"车型", "厂商", "汽车", "牌子", "品牌", "哪个", "什么", "make", "model"}; norm = q
        for zh, en in _VPIC_ZH.items():
            if zh in norm: norm = norm.replace(zh, en); break
        terms = [t for t in _terms(norm.lower()) if len(t) > 1 and t not in _NOISE]; hits = []
        for m in makes:
            if not isinstance(m, dict): continue
            nm = m.get("Make_Name") or ""
            if terms and any(t in nm.lower() for t in terms): hits.append((m.get("Make_ID"), nm))
        results = []
        for _rk, (mid, nm) in enumerate(hits[:n]): results.append({"title": f"{nm}（汽车厂商）"[:200], "url": f"https://vpic.nhtsa.dot.gov/api/vehicles/getmodelsformake/{urllib.parse.quote(nm)}?format=json", "snippet": f"NHTSA vPIC 厂商 ID {mid} · 含该厂商全部车型"[:300], "source": "nhtsa_vpic", "score": rank_score(0.8, _rk)})
        return results
    return _engine
def _build_pubmed_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 12)
    base = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
    tool = "argo-search"
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        to = _timeout or timeout; q = (query or "").strip()
        if not q: return []
        eng = spec.get("_name", "local_pubmed")
        if to > 6.0: t1 = max(3.0, min(to * 0.6, to - 3.0)); t2 = max(3.0, to - t1)
        else:
            t1 = t2 = to
        want = max(1, min(int(n or 5), 20)); url1 = (f"{base}/esearch.fcgi?db=pubmed&retmode=json&sort=relevance" f"&retmax={want}&tool={tool}&term={urllib.parse.quote(q)}")
        try:
            d1 = _json(url1, t1, eng)
        except Exception as e:
            logger.warning(f"PubMed esearch 失败: {e}")
            return []
        ids = (((d1 or {}).get("esearchresult") or {}).get("idlist")) or []
        ids = [str(i) for i in ids if str(i).strip()][:want]
        if not ids: return []
        details: dict[str, dict] = {}
        try:
            url2 = (f"{base}/esummary.fcgi?db=pubmed&retmode=json" f"&tool={tool}&id={','.join(ids)}"); d2 = _json(url2, t2, eng); res = (d2 or {}).get("result") or {}
            for pid in ids:
                it = res.get(pid)
                if isinstance(it, dict): details[pid] = it
        except Exception as e:
            logger.warning(f"PubMed esummary 失败（降级为 PMID 条目）: {e}")
        results: list[dict[str, Any]] = []
        for _rk, pid in enumerate(ids):
            it = details.get(pid) or {}; title = str(it.get("title") or "").strip(); src = str(it.get("source") or "").strip(); pubdate = str(it.get("pubdate") or it.get("epubdate") or "").strip()
            eloc = str(it.get("elocationid") or ""); doi = ""; m = re.search(r"10\.\d{4,9}/\S+", eloc)
            if m: doi = m.group(0).rstrip(".")
            bits = [b for b in (src, pubdate, f"DOI {doi}" if doi else "") if b]; snippet = " · ".join(bits) or "PubMed 记录（详情见原文）"
            results.append({"title": (title or f"PubMed {pid}")[:200], "url": f"https://pubmed.ncbi.nlm.nih.gov/{pid}/", "snippet": snippet[:300], "source": eng, "score": rank_score(0.9, _rk), "published_at": pubdate})
        return results
    return _engine
_CORE_ERROR_KEYS = ("message", "error", "detail")
def _build_core_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 20)
    endpoint = "https://api.core.ac.uk/v3/search/works/"
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        to = _timeout or timeout; q = (query or "").strip()
        if not q: return []
        eng = spec.get("_name", "core"); want = max(1, min(int(n or 5), 20)); url = f"{endpoint}?q={urllib.parse.quote(q)}&limit={want}"
        try:
            data = _json(url, to, eng)
        except Exception as e:
            logger.warning(f"CORE 请求失败: {e}")
            raise
        if isinstance(data, dict) and not data.get("results"):
            for k in _CORE_ERROR_KEYS:
                if data.get(k):
                    msg = str(data[k])[:200]
                    logger.warning(f"CORE 上游错误封套: {msg}")
                    raise RuntimeError(f"core upstream error: {msg}")
        items = (data or {}).get("results") if isinstance(data, dict) else None
        if not isinstance(items, list): return []
        results: list[dict[str, Any]] = []
        for _rk, it in enumerate(items[:want]):
            if not isinstance(it, dict): continue
            title = str(it.get("title") or "").strip()
            if not title: continue
            abstract = str(it.get("abstract") or "").strip(); doi = str(it.get("doi") or "").strip(); dl = str(it.get("downloadUrl") or "").strip(); year = str(it.get("yearPublished") or "").strip()
            pub = str(it.get("publisher") or "").strip()
            if dl: url_out = dl
            elif doi and doi.lower() != "none": url_out = f"https://doi.org/{doi}"
            else:
                url_out = f"https://core.ac.uk/works/{it.get('id','')}"
            bits = [b for b in (pub, year, f"DOI {doi}" if doi and doi.lower() != 'none' else "") if b]
            if abstract: snippet = abstract
            else:
                snippet = " · ".join(bits) or "CORE 开放获取记录"
            results.append({"title": title[:200], "url": url_out, "snippet": snippet[:300], "source": eng, "score": rank_score(0.85, _rk), "published_at": year})
        return results
    return _engine

_VEHICLE_MAKE_ZH = {
    "丰田": "toyota", "本田": "honda", "日产": "nissan", "大众": "volkswagen", "宝马": "bmw",
    "奔驰": "mercedes-benz", "奥迪": "audi", "福特": "ford", "特斯拉": "tesla", "现代": "hyundai",
    "起亚": "kia", "比亚迪": "byd", "吉利": "geely", "长安": "changan", "奇瑞": "chery",
    "蔚来": "nio", "理想": "li auto", "小鹏": "xpeng", "沃尔沃": "volvo", "马自达": "mazda",
    "斯巴鲁": "subaru", "雷克萨斯": "lexus", "保时捷": "porsche", "别克": "buick", "雪佛兰": "chevrolet",
    "凯迪拉克": "cadillac", "林肯": "lincoln", "路虎": "land rover", "捷豹": "jaguar", "三菱": "mitsubishi",
    "铃木": "suzuki", "标致": "peugeot", "雪铁龙": "citroen", "菲亚特": "fiat", "哈弗": "haval",
}
_VEHICLE_MODEL_ZH = {
    "凯美瑞": "camry", "雅阁": "accord", "思域": "civic", "卡罗拉": "corolla", "汉兰达": "highlander",
    "普拉多": "prado", "帕萨特": "passat", "迈腾": "magotan", "途观": "tiguan", "朗逸": "lavida",
    "速腾": "sagitar", "宝来": "bora", "高尔夫": "golf", "天籁": "altima", "轩逸": "sentra",
    "奇骏": "rogue", "逍客": "qashqai", "蒙迪欧": "mondeo", "福克斯": "focus", "锐界": "edge",
    "探险者": "explorer", "翼虎": "escape", "君威": "regal", "君越": "lacrosse", "英朗": "excelle",
    "科鲁兹": "cruze", "迈锐宝": "malibu", "昂科威": "envision", "兰德酷路泽": "land cruiser",
}
_VEHICLE_NOISE_RE = re.compile(r"(?i)(召回|recall|recalls|汽车|车辆|车型|车款|年款|车主|投诉|油耗|安全评级|碰撞测试|safety\s*rating|fuel\s*economy|\bmpg\b|crash\s*test|查询|有哪些|什么|哪些|问题|情况|的)")
_VPIC_MAKES_CACHE: dict[str, Any] = {"ts": 0.0, "names": []}
def _vpic_make_names(timeout: float, engine: str) -> list[str]:
    now = time.time()
    if _VPIC_MAKES_CACHE["names"] and now - _VPIC_MAKES_CACHE["ts"] < 86400: return list(_VPIC_MAKES_CACHE["names"])
    try:
        data = _json("https://vpic.nhtsa.dot.gov/api/vehicles/getallmakes?format=json", timeout, engine)
        names = [str(m.get("Make_Name") or "").strip() for m in (data.get("Results") or []) if isinstance(m, dict) and m.get("Make_Name")]
        if names: _VPIC_MAKES_CACHE["names"] = names; _VPIC_MAKES_CACHE["ts"] = now
        return names
    except Exception as e:
        logger.warning(f"NHTSA vPIC makes 失败: {e}")
        return []
def _parse_vehicle_query(query: str, timeout: float, engine: str) -> tuple[str, str, str]:
    """从自然语言查询抽取 (year, make, model)；缺任一返回空串（不猜测）。"""
    q = (query or "").strip()
    if not q: return "", "", ""
    ym = re.search(r"\b(19[89]\d|20[0-3]\d)\b", q)
    year = ym.group(1) if ym else ""
    norm = q
    for zh, en in _VEHICLE_MAKE_ZH.items():
        if zh in norm: norm = norm.replace(zh, f" {en} "); break
    for zh, en in _VEHICLE_MODEL_ZH.items():
        if zh in norm: norm = norm.replace(zh, f" {en} "); break
    norm = _VEHICLE_NOISE_RE.sub(" ", norm)
    if year: norm = norm.replace(year, " ")
    tokens = re.findall(r"[A-Za-z][A-Za-z0-9\-\.]*", norm)
    if not tokens: return "", "", ""
    low = " " + " ".join(t.lower() for t in tokens) + " "
    make = ""
    for mk in _vpic_make_names(timeout, engine):
        ml = mk.lower()
        if (" " + ml + " ") in low or (len(ml) >= 4 and ml in low):
            if len(mk) > len(make): make = mk
    if make:
        mkset = set(re.split(r"[^a-z0-9]+", make.lower()))
        rest = [t for t in tokens if t.lower() not in mkset and t.lower() != "hybrid"]
    else:
        rest = tokens
    model = " ".join(rest[:2]).strip()
    return year, make, model
def _build_nhtsa_recalls_engine(spec: dict[str, Any]) -> Any:
    """NHTSA 官方车辆召回直连（免密钥）：自然语言车型查询 → 官方召回记录。"""
    timeout = spec.get("timeout", 15); source_name = spec.get("_name", "nhtsa_recalls")
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        to = _timeout or timeout
        year, make, model = _parse_vehicle_query(query, to, source_name)
        if not (year and make and model): return []
        url = f"https://api.nhtsa.gov/recalls/recallsByVehicle?make={urllib.parse.quote(make)}&model={urllib.parse.quote(model)}&modelYear={year}"
        try:
            data = _json(url, to, source_name)
        except Exception as e:
            logger.warning(f"NHTSA 召回失败: {e}")
            return []
        rows = data.get("results") if isinstance(data, dict) else []
        if not isinstance(rows, list): return []
        out: list[dict[str, Any]] = []
        for it in rows[:max(int(n or 5), 1)]:
            if not isinstance(it, dict): continue
            camp = str(it.get("NHTSACampaignNumber") or "").strip()
            comp = str(it.get("Component") or "").strip()
            bits = [str(it.get(k) or "").strip() for k in ("Summary", "Consequence", "Remedy") if it.get(k)]
            title = f"{year} {make.title()} {model.title()} 召回 {camp}" + (f" · {comp}" if comp else "")
            row: dict[str, Any] = {"title": title[:200], "url": f"https://www.nhtsa.gov/recalls?nhtsaId={camp}" if camp else url, "snippet": " ".join(bits)[:300], "source": source_name, "score": rank_score(0.9, len(out))}
            date_raw = str(it.get("ReportReceivedDate") or "").strip()
            dm = re.match(r"(\d{2})/(\d{2})/(\d{4})$", date_raw)
            if dm: row["published_at"] = f"{dm.group(3)}-{dm.group(2)}-{dm.group(1)}"
            out.append(row)
        return out
    return _engine
