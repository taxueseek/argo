#!/usr/bin/env python3
"""专用构建器：影视、音乐播客与体育（IMDb / iTunes / TheSportsDB）"""
from __future__ import annotations
import json, logging, re, urllib.error, urllib.parse, urllib.request
from html import unescape as _unescape
from typing import Any
from engines_http import UA
from engines_base import (rank_score, safe_search, http_open)
from retry_policy import (NON_RETRYABLE_STATUS as _NON_RETRYABLE_STATUS, classify_error_status)
logger = logging.getLogger("unified_search.engines")
_IMDB_SUGGEST = "https://v2.sg.media-imdb.com/suggestion/{first}/{q}.json"
_IMDB_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
_IMDB_STOP = re.compile(r"(?i)\b(movie|film|tv\s*show|tv\s*series|cinema|cast|starring|director|directed\s+by|" r"screenwriter|written\s+by|actor|actress|producer|box\s*office|trailer|review|" r"imdb|豆瓣|电影|电视剧|剧集|影视|影片|导演|主演|演员|编剧|制片|上映|首映|票房|" r"影评|奥斯卡|金像奖|金马奖|网剧|美剧|韩剧|日剧|英剧)\b")
def _imdb_clean_query(query: str) -> str:
    q = (query or "").strip()
    if not q: return ""
    cleaned = _IMDB_STOP.sub(" ", q)
    cleaned = re.sub(r"[?？!！,，.。:：;；]+", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) < 2: return q
    return cleaned
def _build_imdb_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 8); source_name = spec.get("_name", "imdb")
    def _fetch_suggest(q: str, to: float) -> list[dict[str, Any]]:
        if not q: return []
        first = q[0].lower()
        if not (("a" <= first <= "z") or ("0" <= first <= "9")): first = "_"
        path_q = urllib.parse.quote(q[:80], safe="")
        url = _IMDB_SUGGEST.format(first=first, q=path_q)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": _IMDB_UA, "Accept": "application/json"})
            with http_open(req, timeout=to, engine=spec.get("_name", "")) as resp: data = json.loads(resp.read().decode("utf-8", "replace"))
        except Exception as e:
            logger.warning(f"IMDb 失败: {e}")
            return []
        return [x for x in (data.get("d") or []) if isinstance(x, dict)]
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        raw = (query or "").strip()
        if not raw: return []
        to = _timeout or timeout; cleaned = _imdb_clean_query(raw); items = _fetch_suggest(cleaned, to)
        if not items and cleaned != raw: items = _fetch_suggest(raw, to)
        q_tokens = {t.lower() for t in re.findall(r"[A-Za-z0-9\u4e00-\u9fff]{2,}", cleaned or raw)}
        ranked: list[tuple[float, dict[str, Any]]] = []
        for item in items:
            title = item.get("l") or ""; iid = item.get("id") or ""
            if not title and not iid: continue
            t_low = title.lower(); t_tokens = {t.lower() for t in re.findall(r"[A-Za-z0-9\u4e00-\u9fff]{2,}", title)}; overlap = len(q_tokens & t_tokens) / max(len(q_tokens), 1); exact = 1.0 if t_low == (cleaned or raw).lower() else 0.0
            prefix = 0.3 if t_low.startswith((cleaned or raw).lower()[: min(12, len(cleaned or raw))]) else 0.0
            kind_bonus = 0.15 if str(iid).startswith("tt") else (0.05 if str(iid).startswith("nm") else 0.0); year = item.get("y") or 0
            try:
                year_n = int(year) if year else 0
            except (TypeError, ValueError):
                year_n = 0
            recency = min(max(year_n - 1980, 0), 50) / 500.0; score = 0.5 + overlap + exact + prefix + kind_bonus + recency; ranked.append((score, item))
        ranked.sort(key=lambda x: -x[0])
        results = []
        for score, item in ranked[: max(n, 1)]:
            title = item.get("l") or ""; iid = item.get("id") or ""; year = item.get("y"); kind = item.get("q") or item.get("qid") or ""; cast = item.get("s") or ""; parts = [p for p in (str(year) if year else "", kind, cast) if p]
            if str(iid).startswith("tt"): href = f"https://www.imdb.com/title/{iid}/"
            elif str(iid).startswith("nm"): href = f"https://www.imdb.com/name/{iid}/"
            else:
                href = f"https://www.imdb.com/find/?q={urllib.parse.quote(title)}"
            results.append({"title": title, "url": href, "snippet": " · ".join(parts)[:300], "source": source_name, "score": min(0.95, 0.7 + score * 0.15)})
            if len(results) >= n: break
        return results
    return _engine
_PODCAST_HINT_RE = re.compile(r"(?i)(播客|podcast|电台|单集|一期|这期|那期|episode)")
_PODCAST_EPISODE_RE = re.compile(r"(?i)(单集|一期|这期|那期|episode|第\s*\d+\s*集|#\s*\d+)")
_ALBUM_HINT_RE = re.compile(r"(?i)(专辑|album|discography|唱片)")
_MEDIA_INTENT_WORD_RE = re.compile(r"(?i)(专辑|新专辑|唱片|音乐|歌曲|单曲|播客|电台|单集|一期|这期|那期|" r"album|discography|music|song|songs|single|podcast|podcasts|episode)")
_ITUNES_SHOW_ENRICH_MAX = 1
_TRANSCRIPT_MAX_BYTES = 2 * 1024 * 1024
def _itunes_date(raw: Any) -> str:
    s = str(raw or "").strip()
    return s[:10] if len(s) >= 10 else ""
def _transcript_to_text(raw: str, ctype: str) -> str:
    if "html" in ctype: text = re.sub(r"<[^>]+>", " ", raw); text = _unescape(text)
    elif "vtt" in ctype or "srt" in ctype or "plain" in ctype:
        lines: list[str] = []
        for ln in raw.splitlines():
            s = ln.strip()
            if (not s or s == "WEBVTT" or s.startswith(("NOTE", "STYLE", "REGION")) or "-->" in s or s.isdigit()): continue
            s = re.sub(r"<[^>]+>", "", s)  # <c> 高亮、<v 说话人> 内联标签
            if s: lines.append(s)
        text = " ".join(lines)
    else:
        text = raw
    return re.sub(r"\s+", " ", text).strip()
def _build_itunes_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 8); source_name = spec.get("_name", "itunes"); engine_tag = spec.get("_name", "")
    base = spec.get("url") or "https://itunes.apple.com/search"
    lookup_base = (base.replace("/search", "/lookup") if "/search" in base else "https://itunes.apple.com/lookup")
    ua_headers = {"User-Agent": UA, "Accept": "application/json"}
    def _get_json(url: str, to: float) -> dict[str, Any]:
        req = urllib.request.Request(url, headers=ua_headers)
        with http_open(req, timeout=to, engine=engine_tag) as resp: return json.loads(resp.read().decode("utf-8", "replace"))
    def _recent_episode_duration(collection_id: Any, country: str, to: float) -> tuple[int | None, int]:
        import statistics
        if not collection_id: return None, 0
        params = {"id": str(collection_id), "entity": "podcastEpisode", "limit": "5"}
        if country: params["country"] = country
        try:
            data = _get_json(f"{lookup_base}?{urllib.parse.urlencode(params)}", to)
        except Exception as e:
            logger.debug(f"iTunes 单集取样失败: {e}")
            return None, 0
        mins = []
        for it in data.get("results") or []:
            if not isinstance(it, dict): continue
            if str(it.get("wrapperType") or "").lower() != "podcastepisode": continue
            ms = it.get("trackTimeMillis")
            if isinstance(ms, (int, float)) and ms > 0: mins.append(ms / 60000.0)
        if not mins: return None, 0
        return int(round(statistics.median(mins))), len(mins)
    def _show_transcript(feed_url: str, to: float) -> tuple[str, str]:
        if not feed_url: return "", ""
        feed_url = str(feed_url).strip()
        if not feed_url.lower().startswith(("https://", "http://")): return "", ""
        try:
            req = urllib.request.Request(feed_url, headers=ua_headers)
            with http_open(req, timeout=to, engine=engine_tag) as resp: feed_xml = resp.read(_TRANSCRIPT_MAX_BYTES).decode("utf-8", "replace")
        except Exception as e:
            logger.debug(f"iTunes 文字稿 feed 拉取失败: {e}")
            return "", ""
        ok_types = ("text/vtt", "text/srt", "text/plain", "text/html"); ok_exts = ("vtt", "srt", "txt", "html", "htm")
        for m in re.finditer(r"<podcast:transcript\b[^>]*>", feed_xml):
            tag = m.group(0)
            url_m = re.search(r"""\burl=("([^"]+)"|'([^']+)')""", tag)
            if not url_m: continue
            raw_url = url_m.group(2) or url_m.group(3)
            type_m = re.search(r"""\btype=("([^"]+)"|'([^']+)')""", tag)
            ctype = (type_m.group(2) or type_m.group(3) if type_m else "").lower(); ctype = ctype.split(";", 1)[0].strip()
            try:
                parsed = urllib.parse.urlsplit(raw_url)
                if parsed.scheme == "": parsed = urllib.parse.urlsplit(urllib.parse.urljoin(feed_url, raw_url))
                if parsed.scheme != "https" or not parsed.hostname: continue
                t_url = urllib.parse.urlunsplit(parsed)
            except ValueError:
                continue
            if not ctype:
                ext = parsed.path.rsplit(".", 1)[-1].lower() if "." in parsed.path.rsplit("?", 1)[0] else ""
                if ext in ok_exts: ctype = "text/plain" if ext in ("txt", "srt") else f"text/{ext}"
            if ctype not in ok_types: continue
            try:
                req = urllib.request.Request(t_url, headers=ua_headers)
                with http_open(req, timeout=to, engine=engine_tag) as resp: raw = resp.read(_TRANSCRIPT_MAX_BYTES).decode("utf-8", "replace")
            except Exception as e:
                logger.debug(f"iTunes 文字稿下载失败: {e}")
                continue  # 这份坏了不放弃整条节目，试下一份候选
            text = _transcript_to_text(raw, ctype)
            if text: return t_url, text
        return "", ""
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        q = (query or "").strip()
        if not q: return []
        to = _timeout or timeout; want_podcast = bool(_PODCAST_HINT_RE.search(q)); want_episode = want_podcast and bool(_PODCAST_EPISODE_RE.search(q))
        want_album = bool(_ALBUM_HINT_RE.search(q)) and not want_podcast; term = _MEDIA_INTENT_WORD_RE.sub(" ", q); term = re.sub(r"\s+", " ", term).strip() or q
        has_zh = bool(re.search(r"[\u4e00-\u9fff]", term)); country = "cn" if has_zh else ""
        params: dict[str, str] = {"term": term, "limit": str(min(max(n, 1), 25))}
        if want_podcast: params["media"] = "podcast"; params["entity"] = "podcastEpisode" if want_episode else "podcast"
        else:
            params["media"] = "music"
            if want_album: params["entity"] = "album"
        if country: params["country"] = country; params["lang"] = "zh_cn"
        try:
            data = _get_json(f"{base}?{urllib.parse.urlencode(params)}", to)
        except Exception as e:
            logger.warning(f"iTunes 失败: {e}")
            return []
        items = data.get("results") or []; t_keys = {t.lower() for t in re.findall(r"[A-Za-z0-9\u4e00-\u9fff]{2,}", term)}; base_score = 0.88 if want_album else 0.85
        out: list[dict[str, Any]] = []
        for it in items:
            if not isinstance(it, dict): continue
            is_episode = want_podcast and (str(it.get("wrapperType") or "").lower() == "podcastepisode" or (not it.get("wrapperType") and it.get("episodeUrl")))
            if want_podcast and not is_episode:
                title = str(it.get("collectionName") or it.get("trackName") or "").strip(); href = it.get("collectionViewUrl") or it.get("feedUrl") or ""; count = it.get("trackCount"); bits = ["播客"]
                if isinstance(count, int) and count > 0: bits.append(f"{count} 集")
                genre = str(it.get("primaryGenreName") or "").strip()
                if genre: bits.append(genre)
                updated = _itunes_date(it.get("releaseDate"))
                if updated: bits.append(f"更新 {updated}")
                row: dict[str, Any] = {"title": title, "url": str(href or "").strip(), "snippet": " · ".join(bits)[:300], "source": source_name}
                if isinstance(count, int) and count > 0: row["episode_count"] = count
                _published = str(it.get("releaseDate") or "").strip()
                if _published: row["published_at"] = _published[:64]
            elif is_episode:
                title = str(it.get("trackName") or "").strip(); show = str(it.get("collectionName") or "").strip(); bits = [f"《{show}》"] if show else []; ms = it.get("trackTimeMillis")
                row = {"title": title, "url": str(it.get("trackViewUrl") or it.get("episodeUrl") or "").strip(), "snippet": "", "source": source_name}
                if isinstance(ms, (int, float)) and ms > 0: mins = int(round(ms / 60000.0)); row["duration_minutes"] = mins; bits.append(f"时长 {mins} 分")
                pub_date = _itunes_date(it.get("releaseDate"))
                if pub_date: bits.append(pub_date)
                _published = str(it.get("releaseDate") or "").strip()
                if _published: row["published_at"] = _published[:64]
                row["snippet"] = " · ".join(bits)[:300]
            else:
                if want_album: title = str(it.get("collectionName") or it.get("trackName") or "").strip(); href = it.get("collectionViewUrl") or it.get("trackViewUrl") or ""
                else:
                    title = str(it.get("trackName") or it.get("collectionName") or "").strip(); href = it.get("trackViewUrl") or it.get("collectionViewUrl") or ""
                row = {"title": title, "url": str(href or "").strip(), "snippet": str(it.get("artistName") or "").strip()[:300], "source": source_name}
            if not row["title"] or not row["url"]: continue
            blob = f"{row['title']} {row['snippet']}".lower()
            if t_keys and not any(k in blob for k in t_keys): continue
            row["score"] = rank_score(base_score, len(out)); out.append(row)
            if len(out) >= n: break
        if want_podcast and not want_episode:
            enriched = 0
            for it in items:
                if enriched >= _ITUNES_SHOW_ENRICH_MAX: break
                if not isinstance(it, dict): continue
                name = str(it.get("collectionName") or "").strip(); target = next((r for r in out if r["title"] == name), None)
                if target is None or "duration_minutes" in target: continue
                mid, samples = _recent_episode_duration(it.get("collectionId"), country, to)
                if mid is not None: target["duration_minutes"] = mid; target["snippet"] = f"{target['snippet']} · 近 {samples} 期中位 {mid} 分"; enriched += 1
                feed_url = str(it.get("feedUrl") or "").strip()
                if feed_url:
                    t_url, t_prev = _show_transcript(feed_url, to)
                    if t_url: target["transcript_url"] = t_url
                    if t_prev: target["snippet"] = f"{target['snippet']} ｜ {t_prev}"[:300]
                    enriched += 1
        return out
    return _engine
_SPORTSDB_BASE = "https://www.thesportsdb.com/api/v1/json/123"
_SPORTSDB_UA = UA
_ENTITY_HIT_FLOOR = 0.9
_SPORTS_ZH_ALIASES: dict[str, str] = {
    "梅西": "Messi",
    "C罗": "Ronaldo",
    "C羅": "Ronaldo",
    "罗纳尔多": "Ronaldo",
    "Cristiano": "Ronaldo",
    "内马尔": "Neymar",
    "姆巴佩": "Mbappe",
    "哈兰德": "Haaland",
    "库里": "Stephen Curry",
    "斯蒂芬库里": "Stephen Curry",
    "史蒂芬库里": "Stephen Curry",
    "詹姆斯": "LeBron James",
    "勒布朗": "LeBron",
    "杜兰特": "Durant",
    "科比": "Kobe",
    "乔丹": "Jordan",
    "姚明": "Yao Ming",
    "易建联": "Yi Jianlian",
    "皇马": "Real Madrid",
    "巴萨": "Barcelona",
    "曼联": "Manchester United",
    "曼城": "Manchester City",
    "湖人": "Lakers",
    "勇士": "Warriors",
    "凯尔特人": "Celtics",
}
def _sports_expand_aliases(query: str) -> list[str]:
    out: list[str] = []
    for zh, en in _SPORTS_ZH_ALIASES.items():
        if zh in query:
            if en not in out: out.append(en)
    return out
def _build_thesportsdb_engine(spec: dict[str, Any]) -> Any:
    timeout = spec.get("timeout", 10); source_name = spec.get("_name", "thesportsdb")
    def _fetch(path: str, params: dict[str, str], to: float) -> Any:
        url = f"{_SPORTSDB_BASE}/{path}?" + urllib.parse.urlencode(params)
        last: Exception | None = None
        for _attempt in range(2):
            req = urllib.request.Request(url, headers={"User-Agent": _SPORTSDB_UA, "Accept": "application/json"})
            try:
                with http_open(req, timeout=to, engine=spec.get("_name", "")) as resp: return json.loads(resp.read().decode("utf-8", "replace"))
            except Exception as e:
                last = e
                if classify_error_status(str(e)) in _NON_RETRYABLE_STATUS: raise
        raise last  # type: ignore[misc]
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        q = (query or "").strip()
        if not q: return []
        to = _timeout or timeout
        stop = {"finals", "final", "mvp", "vs", "the", "and", "of", "in", "for", "a", "an", "winner", "winners", "who", "won", "what", "which", "year", "years", "team", "club", "player", "coach", "manager", "roster", "squad", "决赛", "半决赛", "总冠军", "联赛", "球员", "俱乐部", "进球", "冠军", "球队", "球星", "效力", "夺冠", "卫冕", "助攻", "得分王"}
        tokens = re.findall(r"[A-Za-z\u4e00-\u9fff]{2,}", q)
        years = re.findall(r"\b((?:19|20)\d{2})\b", q)
        meaningful = [t for t in tokens if t.lower() not in stop and not re.fullmatch(r"\d{4}", t)]
        variants: list[str] = []
        for alias in _sports_expand_aliases(q):
            if alias not in variants: variants.append(alias)
        for i in range(len(meaningful) - 1):
            phrase = f"{meaningful[i]} {meaningful[i + 1]}"
            if phrase not in variants: variants.append(phrase)
        if len(q) <= 40 and q not in variants and re.search(r"[A-Za-z]", q): variants.insert(0, q)
        for t in meaningful:
            if re.fullmatch(r"[\u4e00-\u9fff]+", t): continue
            if t not in variants: variants.append(t)
            if len(variants) >= 5: break
        if not variants: variants = [q]
        q_low = q.lower(); prefer_entity = bool(re.search(r"(?i)(team|club|player|coach|球队|球星|俱乐部|效力|球员|roster|squad)", q))
        prefer_event = bool(re.search(r"(?i)(finals?|mvp|cup|championship|winner|won|决赛|总冠军|世界杯|欧冠|季后赛)", q)) and not prefer_entity
        bucket: list[dict[str, Any]] = []
        seen: set[str] = set()
        endpoints = (
            ("searchplayers.php", "p", "player", "strPlayer", "idPlayer", lambda x: " · ".join(p for p in (x.get("strTeam") or "", x.get("strSport") or "", x.get("strPosition") or "", x.get("strNationality") or "") if p)),
            ("searchteams.php", "t", "team", "strTeam", "idTeam", lambda x: " · ".join(p for p in (x.get("strSport") or "", x.get("strLeague") or "", x.get("strCountry") or "") if p)),
            ("searchevents.php", "e", "event", "strEvent", "idEvent", lambda x: " · ".join(p for p in (x.get("strLeague") or "", x.get("strSport") or "", x.get("dateEvent") or x.get("strTimestamp") or "") if p)),
        )
        list_keys = {"searchplayers.php": "player", "searchteams.php": "teams", "searchevents.php": "event"}
        url_tpl = {"player": "https://www.thesportsdb.com/player/{id}", "team": "https://www.thesportsdb.com/team/{id}", "event": "https://www.thesportsdb.com/event/{id}"}
        score_of = {"player": 0.86, "team": 0.84, "event": 0.82}
        if prefer_entity:
            endpoints = endpoints[:2] + endpoints[2:]  # 顺序已是 p,t,e
        elif prefer_event: endpoints = (endpoints[2], endpoints[0], endpoints[1])
        q_token_set = {t.lower() for t in meaningful}; fatal = False; strong_hit = False
        for v in variants:
            if fatal or strong_hit: break
            for path, param_k, kind, title_k, id_k, snip_fn in endpoints:
                if strong_hit: break
                try:
                    data = _fetch(path, {param_k: v}, to)
                except Exception as e:
                    logger.warning(f"TheSportsDB {path} 失败: {e}")
                    if classify_error_status(str(e)) in _NON_RETRYABLE_STATUS: fatal = True; break
                    continue
                items = data.get(list_keys[path]) if isinstance(data, dict) else None
                if not items: continue
                for x in items[: max(n, 5)]:
                    if not isinstance(x, dict): continue
                    title = x.get(title_k) or ""; iid = str(x.get(id_k) or "")
                    key = f"{kind}:{iid or title}"
                    if not title or key in seen: continue
                    snip = snip_fn(x) or ""; sport = str(x.get("strSport") or ""); league = str(x.get("strLeague") or ""); blob = f"{title} {snip} {sport} {league}".lower()
                    t_tokens = set(re.findall(r"[a-z0-9\u4e00-\u9fff]{2,}", blob)); overlap = len(q_token_set & t_tokens) if q_token_set else 1; world_cup_q = bool(re.search(r"(?i)world\s*cup|世界杯|fifa", q))
                    if world_cup_q:
                        if not re.search(r"(?i)soccer|football|fifa", f"{title} {sport} {league} {snip}"): continue
                    if kind == "event":
                        if q_token_set and overlap == 0: continue
                        date_s = str(x.get("dateEvent") or x.get("strTimestamp") or "")
                        if years and date_s and not any(y in date_s for y in years): continue
                        phrase_hit = any(len(p.split()) >= 2 and p.lower() in title.lower() for p in variants[:3])
                        if q_token_set and overlap < 2 and not phrase_hit: continue
                        rel = 0.35 + 0.15 * overlap + (0.2 if phrase_hit else 0)
                        if years and date_s and any(y in date_s for y in years): rel += 0.2
                        if world_cup_q and re.search(r"(?i)soccer|football|fifa", blob): rel += 0.25
                    else:
                        if prefer_event and overlap < 2 and v.lower() not in title.lower(): continue
                        if world_cup_q and kind == "player" and not re.search(r"(?i)soccer|football", f"{sport} {snip}"): continue
                        rel = 0.35 + 0.25 * overlap
                        if v.lower() in title.lower(): rel += 0.25
                        v_norm = " ".join(meaningful).lower()
                        if (" " in v and v.lower() == title.lower()) or (v_norm and v_norm == title.lower()): rel += 0.3
                    seen.add(key); href = url_tpl[kind].format(id=iid) if iid else ""; base = score_of.get(kind, 0.8)
                    bucket.append({"title": f"[{kind}] {title}", "url": href, "snippet": (snip_fn(x) or kind)[:300], "source": source_name, "score": min(0.95, base * 0.5 + rel), "_kind": kind, "_rel": rel})
                    if (kind in ("player", "team") and not prefer_event and rel >= _ENTITY_HIT_FLOOR): strong_hit = True; break
            if sum(1 for r in bucket if r.get("_rel", 0) >= 0.5) >= n: break
        kind_rank = {"player": 0, "team": 1, "event": 2}
        if prefer_entity: kind_rank = {"player": 0, "team": 0, "event": 3}
        elif prefer_event: kind_rank = {"event": 0, "player": 1, "team": 2}
        bucket.sort(key=lambda r: (kind_rank.get(r.get("_kind", ""), 9), -float(r.get("_rel", 0)), -float(r.get("score", 0))))
        out = []
        for r in bucket[:n]: r.pop("_kind", None); r.pop("_rel", None); out.append(r)
        return out
    return _engine

_ANILIST_URL = "https://graphql.anilist.co"
_ANILIST_QUERY = (
    "query ($s: String, $n: Int) { Page(perPage: $n) { media(search: $s, type: ANIME) { "
    "id title { romaji english native } synonyms siteUrl episodes averageScore "
    "description(asHtml: false) startDate { year } coverImage { medium } format status } } }"
)
_ANIME_NOISE_RE = re.compile(r"(?i)(动漫|动画|番剧|新番|漫画|二次元|acg|anime|推荐|排行榜|好看|有哪些|什么|哪部|求|一下|作品|的)")
def _build_anilist_engine(spec: dict[str, Any]) -> Any:
    """AniList 免密钥 GraphQL 直连：动漫条目结构化元数据（集数/评分/年份/简介/封面）。"""
    timeout = spec.get("timeout", 12); source_name = spec.get("_name", "anilist")
    @safe_search
    def _engine(query: str, n: int = 5, _timeout: float | None = None, **kwargs) -> list[dict[str, Any]]:
        q = (query or "").strip()
        if not q: return []
        cleaned = re.sub(r"\s+", " ", _ANIME_NOISE_RE.sub(" ", q)).strip() or q
        want = max(1, min(int(n or 5), 10))
        payload = {"query": _ANILIST_QUERY, "variables": {"s": cleaned[:80], "n": want}}
        req = urllib.request.Request(_ANILIST_URL, data=json.dumps(payload).encode("utf-8"), headers={"Content-Type": "application/json", "Accept": "application/json", "User-Agent": UA}, method="POST")
        try:
            with http_open(req, timeout=_timeout or timeout, engine=source_name) as resp: data = json.loads(resp.read().decode("utf-8", "replace"))
        except Exception as e:
            logger.warning(f"AniList 失败: {e}")
            return []
        media = (((data or {}).get("data") or {}).get("Page") or {}).get("media") or []
        out = []
        for it in media[:want]:
            if not isinstance(it, dict): continue
            t = it.get("title") if isinstance(it.get("title"), dict) else {}
            title = str(t.get("english") or t.get("romaji") or t.get("native") or "").strip()
            if not title: continue
            syns = [str(x).strip() for x in (it.get("synonyms") or []) if isinstance(x, str) and x.strip()]
            cjk_syn = next((x for x in syns if re.search(r"[一-鿿]", x) and (x in q or any(tok in x for tok in re.findall(r"[一-鿿]{2,}", q)))), "")
            if cjk_syn and cjk_syn not in title: title = f"{title}（{cjk_syn}）"
            bits = [str(it.get(k)) for k in ("format",) if it.get(k)]
            if it.get("episodes"): bits.append(f"{it.get('episodes')} 集")
            if it.get("averageScore"): bits.append(f"评分 {it.get('averageScore')}%")
            year = (it.get("startDate") or {}).get("year") if isinstance(it.get("startDate"), dict) else None
            if year: bits.append(str(year))
            if it.get("status"): bits.append(str(it.get("status")))
            desc = re.sub(r"\s+", " ", str(it.get("description") or "")).strip()
            if syns: bits.append("别名 " + " / ".join(syns[:6]))
            head = " · ".join(b for b in bits if b)
            row = {"title": title[:200], "url": str(it.get("siteUrl") or ""), "snippet": (f"{head} — {desc}" if head and desc else (head or desc))[:300], "source": source_name, "score": rank_score(0.85, len(out))}
            cover = (it.get("coverImage") or {}).get("medium") if isinstance(it.get("coverImage"), dict) else ""
            if cover: row["image_url"] = str(cover)
            out.append(row)
        return out
    return _engine
