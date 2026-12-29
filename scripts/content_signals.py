"""Argo 内容质量信号模块 — 内联移植自 Hound envelope.py。"""
from __future__ import annotations
import re
import functools
from datetime import datetime, date, timezone
from typing import Any
from urllib.parse import urlparse
from cli_io import dumps
STALE_DAYS = 365
MIN_ARTICLE_CHARS = 200
_NEWS_DOMAINS = (
    "nytimes.com", "bbc.com", "bbc.co.uk", "reuters.com", "theguardian.com",
    "washingtonpost.com", "bloomberg.com", "apnews.com", "aljazeera.com",
    "cnbc.com", "ft.com", "economist.com", "techcrunch.com", "theverge.com",
    "arstechnica.com", "wired.com", "nature.com", "science.org",
)
_QA_DOMAINS = ("stackoverflow.com", "stackexchange.com", "serverfault.com", "superuser.com", "mathoverflow.com", "askubuntu.com")
_GITHUB_DOMAINS = ("github.com", "raw.githubusercontent.com", "gist.github.com")
_DATE_FORMATS = ("%Y-%m-%d", "%Y/%m/%d", "%B %d, %Y", "%b %d, %Y", "%d %B %Y", "%d %b %Y")
_FORUM_MARKERS = ("phpbb", "discourse", 'class="forum', 'id="forum', 'class="thread', 'class="post-body', 'class="message-body', "data-post-id")
_QA_MARKERS = ("stackoverflow", "stackexchange", 'class="question', 'class="answer', "data-answerid", "data-questionid")
_DOCS_MARKERS = ("mkdocs", "docusaurus", "readthedocs", "sphinx-document", "algolia-docsearch", "md-nav", "theme-doc", 'class="rst-content"', "wy-nav-side")
_PAYWALL_MARKERS = (
    "subscribe to continue", "subscribe to read",
    "this article is for subscribers",
    "create a free account to continue", "sign in to continue reading",
    "you've reached your free article limit", "subscriber-only content",
    "premium content", "paywall",
)
_META_REFRESH_RE = re.compile(r'<meta\b[^>]*?http-equiv=["\']refresh["\'][^>]*?content=["\'][^"\']*url=', re.IGNORECASE)
_JS_REDIRECT_RE = re.compile(r'(?:location\.href\s*=|location\.replace|window\.location\s*=)', re.IGNORECASE)
_ANCHOR_RE = re.compile(r'<a\b[^>]*?href=["\']([^"\']+)["\']', re.IGNORECASE)
_STRIP_BLOCK_RE = re.compile(r'<(nav|header|footer|aside|script|style|noscript)\b[^>]*>.*?</\1>', re.IGNORECASE | re.DOTALL)
_ARTICLE_TAG_RE = re.compile(r'<article\b', re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]+>", re.DOTALL)
_WS_RE = re.compile(r"\s+")

def classify_source(url: str) -> dict:
    """URL 域名权威分类。"""
    if not url: return {"source_type": "unknown", "is_official": False}
    try:
        host = urlparse(url).netloc.lower()
    except Exception:
        return {"source_type": "unknown", "is_official": False}
    if "@" in host: host = host.rsplit("@", 1)[1]
    if ":" in host:
        host = host.split(":", 1)[0]
    if not host: return {"source_type": "unknown", "is_official": False}
    if host.endswith(".gov") or host == "gov" or ".gov." in host: return {"source_type": "gov", "is_official": True}
    if host.endswith(".edu") or host.endswith(".ac.uk") or re.search(r"\.ac\.[a-z]{2}$", host): return {"source_type": "edu", "is_official": True}
    if host in _GITHUB_DOMAINS or host.endswith(".github.io"): return {"source_type": "github", "is_official": True}
    if host.startswith(("docs.", "developer.", "developers.")): return {"source_type": "docs-site", "is_official": True}
    if host in _QA_DOMAINS or host.endswith(".stackexchange.com") or host.endswith(".stackoverflow.com"): return {"source_type": "qa", "is_official": False}
    if any(m in host for m in ("forum", "forums", "community", "discourse", "board")): return {"source_type": "forum", "is_official": False}
    if host in ("reddit.com", "www.reddit.com", "old.reddit.com", "new.reddit.com") or host.endswith(".reddit.com"):
        return {"source_type": "forum", "is_official": False}
    if (host.startswith("blog.") or host in ("medium.com", "wordpress.com", "substack.com") or host.endswith((".substack.com", ".medium.com"))):
        return {"source_type": "blog", "is_official": False}
    if host.startswith(("shop.", "store.")) or host in ("amazon.com", "ebay.com") or host.endswith(".shop"):
        return {"source_type": "ecommerce", "is_official": False}
    if any(host == d or host.endswith("." + d) for d in _NEWS_DOMAINS): return {"source_type": "news", "is_official": False}
    return {"source_type": "unknown", "is_official": False}

def _parse_date(s: str) -> date | None:
    """解析日期：ISO 8601 (含 Z/offset)、压缩 YYYYMMDD、英文格式。"""
    if not s or not s.strip(): return None
    s = s.strip()
    if re.fullmatch(r"\d{8}", s):
        try:
            return datetime.strptime(s, "%Y%m%d").date()
        except ValueError:
            return None
    for cand in (s, s[:10]):
        try:
            return datetime.fromisoformat(cand.replace("Z", "+00:00")).date()
        except ValueError:
            continue
    for fmt in _DATE_FORMATS:
        for cand in (s, s[:32]):
            try:
                return datetime.strptime(cand, fmt).date()
            except ValueError:
                continue
    return None

def compute_freshness(meta_dates: dict, fetched_at: str = None) -> dict:
    """计算内容年龄。"""
    if not meta_dates: return {"content_age_days": -1, "is_stale": False}
    date_str = (meta_dates.get("modified_time") or meta_dates.get("published_time") or meta_dates.get("date") or ""); content_date = _parse_date(date_str) if date_str else None
    if content_date is None: return {"content_age_days": -1, "is_stale": False}
    fetched_date = _parse_date(fetched_at) if fetched_at else datetime.now(timezone.utc).date(); delta = (fetched_date - content_date).days
    if delta < 0: return {"content_age_days": -1, "is_stale": False}
    return {"content_age_days": delta, "is_stale": delta > STALE_DAYS}

def _count_content_links(html: str, host: str) -> int:
    """统计主内容区同域链接数（剥除 nav/header/footer 等 chrome）。"""
    stripped = _STRIP_BLOCK_RE.sub("", html); count = 0
    for m in _ANCHOR_RE.finditer(stripped):
        href = (m.group(1) or "").strip()
        if not href: continue
        low = href.lower()
        if low.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        if href.startswith(("/", "?")):
            count += 1; continue
        try:
            h = urlparse(href).netloc.lower()
        except Exception:
            continue
        if h and (h == host or h.endswith("." + host)): count += 1
    return count

def detect_page_type(html: str, url: str = "", content: str = "") -> dict:
    """从 HTML 判断页面结构类型。"""
    if not html or not html.strip():
        if content and len(content) > MIN_ARTICLE_CHARS: return {"page_type": "article", "confidence": 0.4}
        return {"page_type": "unknown", "confidence": 0.0}
    low = html.lower()
    if _META_REFRESH_RE.search(low): return {"page_type": "redirect", "confidence": 0.9}
    text_len_approx = len(re.sub(r"<[^>]+>", "", low))
    if _JS_REDIRECT_RE.search(low) and text_len_approx < 500: return {"page_type": "redirect", "confidence": 0.85}
    if any(m in low for m in _PAYWALL_MARKERS): return {"page_type": "paywall", "confidence": 0.9}
    if any(m in low for m in _QA_MARKERS): return {"page_type": "qa", "confidence": 0.85}
    if any(m in low for m in _FORUM_MARKERS): return {"page_type": "forum", "confidence": 0.8}
    if any(m in low for m in _DOCS_MARKERS): return {"page_type": "docs", "confidence": 0.85}
    host = ""
    if url:
        try:
            host = urlparse(url).netloc.lower().split(":", 1)[0]
        except Exception:
            host = ""
    if host and not _ARTICLE_TAG_RE.search(low):
        n_links = _count_content_links(html, host)
        if n_links >= 20 and (text_len_approx < 1500 or text_len_approx / n_links < 200): return {"page_type": "list", "confidence": 0.75}
    if _ARTICLE_TAG_RE.search(low): return {"page_type": "article", "confidence": 0.8}
    return {"page_type": "unknown", "confidence": 0.4}
_NUM_RE = re.compile(
    r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?\s*(?:%|％|亿|万|万亿|pct|bp|元|美元|吨|倍)"
    r"|(?:环比|同比|较上[季年]度?)[^\n]{0,12}[+\-＋－]?\d"
    r"|Q[1-4]\b|20\d{2}\s*年"
    # 计数/版本/日期也是可核对的数字证据（实测 GitHub/PyPI 快照的
    # 「466 stars」「27 contributions」「v2.2.0」「Dec 28, 2026」全被判无数字）
    r"|\b\d+(?:\.\d+)?\s*(?:stars?|forks?|contributions?|projects?|commits?|issues?|pull\s*requests?|prs?|users?|downloads?|releases?|versions?|followers?|watchers?|tests?|checks?|files?|lines?|repos?|repositories)\b"
    r"|\bv?\d+\.\d+(?:\.\d+)?\b"
    r"|\b(?:19|20)\d{2}[-/]\d{1,2}[-/]\d{1,2}\b"
    r"|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{1,2},?\s+\d{4}\b",
    re.I,
)
_DEF_RE = re.compile(r"(?:是指|定义为|所谓|即指|指的是|是一种|可定义为" r"|definition of|is defined as|refers to)", re.I)
_CMP_RE = re.compile(r"(?:对比|比较|相较|相比|环比|同比|分别|vs\.?|versus|versus|" r"增持|减持|上升|下降|提升|回落|高于|低于|超过|不及)", re.I)
_HOWTO_RE = re.compile(r"(?:步骤|如何|怎么做|操作建议|方法如下|第[一二三四五六七八九十1-9][步、.]" r"|step\s*\d|how to|tutorial)", re.I)
_QA_FMT_RE = re.compile(r"(?:^|\n)\s*(?:Q\s*[:：]|A\s*[:：]|问\s*[:：]|答\s*[:：])" r"|class=[\"']question[\"']|class=[\"']answer[\"']" r"|(?:怎么样|好不好|靠谱吗)\s*$", re.I | re.M)
_DISCLOSE_RE = re.compile(r"(?:截至|根据|数据显示|研究报告|披露|公告|季报|年报|来源[：:])", re.I)
@functools.lru_cache(maxsize=512)
def _score_evidence_density_cached(text: str, title: str = "") -> tuple:
    """score_evidence_density 的缓存版本：纯函数（仅 regex + 长度判定，"""
    body = f"{title or ''}\n{text or ''}"; has_numbers = bool(_NUM_RE.search(body)); has_definition = bool(_DEF_RE.search(body)); has_comparison = bool(_CMP_RE.search(body)); has_howto = bool(_HOWTO_RE.search(body))
    has_disclose = bool(_DISCLOSE_RE.search(body)); is_qa_format = bool(_QA_FMT_RE.search(body)) or bool(re.search(r"[?？]\s*$", (title or "").strip())); score = 0.15
    if has_numbers: score += 0.22
    if has_definition: score += 0.18
    if has_comparison: score += 0.16
    if has_howto: score += 0.12
    if has_disclose: score += 0.08
    if len(body) >= 80: score += 0.05
    if is_qa_format:
        score -= 0.08  # GEO: 纯 Q&A 格式平均吸收略负
    absorption = round(min(max(score, 0.0), 1.0), 3)
    return (has_numbers, has_definition, has_comparison, has_howto,
            has_disclose, is_qa_format, absorption)

def score_evidence_density(text: str, title: str = "") -> dict:
    """证据密度评分（snippet 或正文均可）。"""
    has_numbers, has_definition, has_comparison, has_howto, \
        has_disclose, is_qa_format, absorption = _score_evidence_density_cached(text, title)
    return {
        "has_numbers": has_numbers,
        "has_definition": has_definition,
        "has_comparison": has_comparison,
        "has_howto": has_howto,
        "has_disclose": has_disclose,
        "is_qa_format": is_qa_format,
        "absorption_score": absorption,
    }

def compute_content_quality(content: str, title: str = "") -> dict:
    """去 HTML 后文本质量评分。"""
    clean = _TAG_RE.sub(" ", content or ""); clean = _WS_RE.sub(" ", clean).strip(); word_count = len(clean); text_len = len(clean.replace(" ", "")); raw_len = max(len(content or ""), 1)
    text_density = text_len / raw_len; has_structure = bool(re.search(r"</?(p|li|h[1-6]|pre|blockquote|section|div)\b", content or "", re.IGNORECASE)); length_score = min(max((word_count - 50) / 1000, 0.0), 1.0)
    density_score = min(text_density / 0.5, 1.0); structure_score = 0.2 if has_structure else 0.0; title_bonus = 0.0
    if title:
        title_words = [w for w in _WS_RE.split(title.lower()) if len(w) > 1]
        if title_words:
            hits = sum(1 for w in title_words if w in clean.lower()); title_bonus = min(hits / len(title_words), 1.0) * 0.1
    evidence = score_evidence_density(clean, title); quality_score = min(length_score * 0.2 + density_score * 0.2 + structure_score + evidence["absorption_score"] * 0.3 + title_bonus, 1.0)
    return {
        "quality_score": round(quality_score, 3),
        "content_ok": quality_score > 0.3 and word_count > 50,
        "word_count": word_count,
        "text_density": round(text_density, 3),
        "has_structure": has_structure,
        **evidence,
    }
_ZH_STOPCHARS: frozenset[str] = frozenset("的了是和与或在有为被把对从到就都也还很更最之其此这那一个" "个们我你他她它上下中里外前后时和及等所可能够会要" "怎幺么样如选哪个多少何呢吗吧啊哦呀嘛")
_ZH_SUSPENSE_WORDS = ("疑", "曝", "露", "公開", "揭秘", "内幕", "真相", "原来")
_ZH_EXAGGERATED_WORDS = ("震惊", "驚", "轟", "必看", "绝对", "史上最", "第一", "唯一",
                         "彻底", "惊呆", "炸了", "翻车", "逆天")
_ZH_FORWARD_REFS = ("这", "那", "他", "她", "它", "此", "该")

def score_clickbait(title: str) -> dict:
    """标题党打分（0-1，越高越像标题党）。"""
    t = (title or "").strip()
    if not t: return {"score": 0.0, "hits": [], "is_clickbait": False}
    hits: list[str] = []
    score = 0.0; sus = [w for w in _ZH_SUSPENSE_WORDS if w in t]; exa = [w for w in _ZH_EXAGGERATED_WORDS if w in t]
    if sus:
        score += 0.30; hits.extend(sus)
    if exa:
        score += 0.35; hits.extend(exa)
    if re.search(r"\d+\s*(?:个|款|种|条|大|招|步|类)", t):
        score += 0.12; hits.append("listicle")
    if len([s for s in re.split(r"[，,、|｜;；【】]", t) if s.strip()]) >= 3:
        score += 0.12; hits.append("segmented")
    if re.search(r"(?:19|20)\d{2}\s*年", t):
        score += 0.08; hits.append("year_prefix")
    if re.search(r"(看完|建议收藏|一篇(?:讲|说|搞懂)|全解析|必看)", t):
        score += 0.10; hits.append("benefit_promise")
    if re.search(r"自费\s*\d+\s*元?实测", t):
        score += 0.25; hits.append("fake_testimony")
    if re.search(r"看完.*(?:你就懂了|你就会)", t):
        score += 0.15; hits.append("clickbait_promise")
    if score > 0:
        if "！" in t or "!" in t:
            score += 0.12; hits.append("!")
        if "？" in t or "?" in t:
            score += 0.08; hits.append("?")
    if t[0] in _ZH_FORWARD_REFS:
        score += 0.10; hits.append("fwd_ref")
    score = round(min(score, 1.0), 3)
    return {"score": score, "hits": hits, "is_clickbait": score >= 0.5}

def score_title_body_consistency(title: str, content: str) -> dict:
    """标题-正文一致性（0-1，越高越一致）。"""
    t = (title or "").strip()
    if not t or not content: return {"score": 0.5, "coverage": 0.0, "unmatched": [], "mismatch": False}
    def _units(text: str) -> list[str]:
        low = text.lower()
        out: list[str] = []
        for run in re.findall(r"[\u4e00-\u9fff]+", low):
            kept = [ch for ch in run if ch not in _ZH_STOPCHARS]
            if len(kept) == 1:
                out.append(kept[0])
            else:
                out.extend(kept[i] + kept[i + 1] for i in range(len(kept) - 1))
        out.extend(re.findall(r"[a-zA-Z0-9]+", low)); return out
    tu = _units(t)
    if not tu: return {"score": 0.5, "coverage": 0.0, "unmatched": [], "mismatch": False}
    if not re.search(r"[\u4e00-\u9fff]", t):
        return {"score": 0.5, "coverage": 0.0, "unmatched": [], "mismatch": False,
                "skipped": "non_cjk_title"}
    uniq_cjk = [u for u in dict.fromkeys(tu) if re.search(r"[\u4e00-\u9fff]", u)]
    if len(uniq_cjk) < 3:
        return {"score": 0.5, "coverage": 0.0, "unmatched": [], "mismatch": False,
                "skipped": "title_too_short"}
    body = set(_units(content))
    uniq = list(dict.fromkeys(tu))          # 去重保序，避免长标题压倒短标题
    hit = [u for u in uniq if u in body]; coverage = len(hit) / len(uniq)
    unmatched = [u for u in uniq if u not in body][:8]
    return {"score": round(coverage, 3), "coverage": round(coverage, 3), "unmatched": unmatched, "mismatch": coverage < 0.5}

def score_template_repetition(content: str) -> dict:
    """句法模板重复率（0-1，越高越像批量生成/模板化内容）。"""
    text = (content or "").strip(); connectors = ("首先", "其次", "然后", "接下来", "最后", "综上所述"); hit_conn = sum(1 for w in connectors if w in text); ai_phrases = ("业内人士表示", "专家分析", "消费者认为", "数据显示", "有望成为")
    hit_ai = sum(1 for w in ai_phrases if w in text); conn_boost = 0.0
    if hit_conn >= 4: conn_boost = 0.85
    elif hit_conn >= 3 and hit_ai >= 1: conn_boost = 0.80
    elif hit_ai >= 3: conn_boost = 0.78
    if len(text) < 120 and conn_boost == 0.0: return {"score": 0.0, "templates": 0, "sentences": 0, "repetition": 0.0}
    sents = [s.strip() for s in re.split(r"[。！？!?；;\n]+", text) if len(s.strip()) >= 6]
    if len(sents) < 4:
        base_rep = conn_boost
        return {"score": round(base_rep, 3), "templates": len(sents), "sentences": len(sents),
                "repetition": round(base_rep, 3)}
    sigs: list[str] = []
    for s in sents:
        head = s[:2]
        tail = s[-2:]
        bucket = "S" if len(s) < 25 else ("M" if len(s) < 60 else "L"); sigs.append(f"{head}|{tail}|{bucket}")
    uniq = len(set(sigs)); repetition = max(1.0 - uniq / len(sigs), conn_boost)
    return {"score": round(min(repetition, 1.0), 3), "templates": uniq, "sentences": len(sigs), "repetition": round(repetition, 3)}
_GROUNDING_COMMON_EN: frozenset[str] = frozenset({
    "this", "that", "with", "from", "have", "will", "would", "should", "could",
    "there", "their", "about", "which", "when", "what", "where", "your", "more",
    "some", "also", "into", "only", "other", "like", "then", "than", "here",
    "http", "https", "www", "html", "article", "content", "information",
    "please", "thanks", "great", "good", "best", "guide", "overview", "summary",
    "introduction", "conclusion", "important", "different", "various", "many",
    "people", "users", "system", "platform", "service", "company", "market",
    "industry", "future", "development", "technology", "solution", "experience",
    "quality", "value", "values", "check", "using", "used", "make", "sure",
})
_GROUNDING_BOILERPLATE_ZH: tuple[str, ...] = (
    "业内人士表示", "专家分析", "专家认为", "消费者认为", "数据显示", "有望成为",
    "综上所述", "总的来说", "总而言之", "值得注意的是", "不可否认", "众所周知",
    "由此可见", "简而言之", "具体来说", "一般来说", "通常情况下", "在此背景下",
    "随着时代的发展", "随着科技的进步", "越来越受到", "具有重要意义", "发挥重要作用",
    "带来全新体验", "引发广泛关注", "持续关注", "了解更多", "点击查看", "欢迎留言",
    "首先", "其次", "然后", "接下来", "最后", "因此", "所以", "但是", "然而", "而且",
    "同时", "此外", "另外", "如果", "虽然", "因为", "可以", "应该", "需要", "进行",
    "实现", "提供", "通过", "方面", "问题", "情况", "方式", "方法", "效果", "影响",
)
_RE_CONCRETE_PATH = re.compile(r"(?<![A-Za-z0-9_])(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+\.[A-Za-z0-9]{1,8}\b")
_RE_CONCRETE_IDENT = re.compile(
    r"\b(?:[a-z][a-z0-9]*_[a-z0-9_]+|[a-z]+[A-Z][A-Za-z0-9]+|"
    r"(?:CVE|RFC|PEP|ISO|GB/T|IEEE|arXiv)[:\s-]?\d[\w.-]*|"
    r"v\d+\.\d+(?:\.\d+)?|0x[0-9a-fA-F]{2,})\b"
)
_RE_CONCRETE_NUM = re.compile(
    r"(?<![A-Za-z0-9])(?:"
    r"\d{4}[-/年]\d{1,2}(?:[-/月]\d{1,2}日?)?|"
    r"\d+(?:\.\d+)?\s*(?:%|‰|ms|µs|us|ns|s|KB|MB|GB|TB|Hz|MHz|GHz|fps|px|bps|x|倍|"
    r"亿元|万元|美元|欧元|日元|元|万|亿|吨|公里|千米|米|毫米|克|千克|℃|°C)|"
    r"[$€£¥]\s*\d+(?:,\d{3})*(?:\.\d+)?[KMBTkmbt]?"
    r")"
)
_RE_EN_TERM = re.compile(r"\b[A-Za-z][A-Za-z0-9_-]{6,}\b")

def _extract_grounding_units(text: str) -> tuple[set[str], set[str]]:
    """提取 (具象实体集合, 领域词集合)，均归一化为小写。"""
    if not text: return set(), set()
    concrete: set[str] = set()
    for pat, min_len in ((_RE_CONCRETE_PATH, 3), (_RE_CONCRETE_IDENT, 3), (_RE_CONCRETE_NUM, 2)):
        for m in pat.finditer(text):
            tok = re.sub(r"\s+", "", m.group(0)).lower()
            if len(tok) >= min_len:
                concrete.add(tok)
    cleaned = text
    for phrase in _GROUNDING_BOILERPLATE_ZH:
        if phrase in cleaned: cleaned = cleaned.replace(phrase, " ")
    terms: set[str] = set()
    for m in _RE_EN_TERM.finditer(cleaned):
        w = m.group(0).lower()
        if w not in _GROUNDING_COMMON_EN and w not in concrete:
            terms.add(w)
    for run in re.findall(r"[\u4e00-\u9fff]+", cleaned):
        kept = [ch for ch in run if ch not in _ZH_STOPCHARS]
        for i in range(len(kept) - 1):
            terms.add(kept[i] + kept[i + 1])
    return concrete, terms

def score_grounding_delta(content: str, title: str = "", snippet: str = "", query: str = "", reference: str = "") -> dict:
    """增量差集验货（0-1，越高表示相对可见词的新增实证越充分）。"""
    body = str(content or "").strip()
    if not body:
        return {
            "mode": "reference" if reference else "single",
            "score": 0.0,
            "grounding_gap": 1.0,
            "novel_concrete": 0,
            "novel_terms": 0,
            "novel_ratio": 0.0,
            "is_ungrounded": False,
        }
    vis_text = " ".join(x for x in (title, snippet, query) if x); vis_concrete, vis_terms = _extract_grounding_units(vis_text); visible = vis_concrete | vis_terms; body_concrete, body_terms = _extract_grounding_units(body)
    if reference and reference.strip():
        ref_concrete, ref_terms = _extract_grounding_units(reference); ref_only_concrete = ref_concrete - visible; ref_only_terms = ref_terms - visible; hit_concrete = sorted(body_concrete & ref_only_concrete)
        hit_terms = sorted(body_terms & ref_only_terms); ref_score = len(hit_concrete) * 2 + len(hit_terms); denom = max(3, min(12, len(ref_only_concrete) * 2 + len(ref_only_terms))); norm_score = round(min(1.0, ref_score / denom), 3)
        return {
            "mode": "reference",
            "score": norm_score,
            "grounding_gap": round(1.0 - norm_score, 3),
            "reference_score": ref_score,
            "concrete_hits": hit_concrete[:12],
            "term_hits": hit_terms[:12],
            "grounded": ref_score >= 3,
            "is_ungrounded": ref_score < 3,
        }
    novel_concrete = body_concrete - visible; novel_terms = body_terms - visible; total_unique = len(body_concrete | body_terms); novel_unique = len(novel_concrete | novel_terms)
    novel_ratio = novel_unique / total_unique if total_unique else 0.0; concrete_score = min(1.0, len(novel_concrete) / 4.0); term_score = min(1.0, len(novel_terms) / 30.0)
    score = round(min(1.0, 0.50 * concrete_score + 0.25 * term_score + 0.25 * novel_ratio), 3); grounding_gap = round(1.0 - score, 3)
    is_ungrounded = len(body) >= 60 and ((len(novel_concrete) == 0 and grounding_gap >= 0.55) or grounding_gap >= 0.70)
    return {
        "mode": "single",
        "score": score,
        "grounding_gap": grounding_gap,
        "novel_concrete": len(novel_concrete),
        "novel_terms": len(novel_terms),
        "novel_ratio": round(novel_ratio, 3),
        "is_ungrounded": is_ungrounded,
    }

def analyze_fetch_result(url: str, html: str, content: str, metadata: dict | None = None) -> dict:
    """综合所有信号返回完整质量信封。"""
    metadata = metadata or {}; title = metadata.get("title", ""); source_info = classify_source(url); quality_info = compute_content_quality(content, title)
    try:
        from evidence_tier import assess_evidence_tier
        has_date = bool(metadata.get("published_time") or metadata.get("modified_time")); has_author = bool(metadata.get("author"))
        has_citation = bool(re.search(r"(https?://|参考文献|references|资料来源)", content or "", re.IGNORECASE))
        evidence = assess_evidence_tier(
            url=url,
            source_type=source_info.get("source_type", "unknown"),
            is_official=source_info.get("is_official", False),
            has_date=has_date,
            has_author=has_author,
            has_citation=has_citation,
            content=content,
        )
        evidence_result = {"tier": evidence.tier, "tier_weight": evidence.tier_weight, "notes": evidence.notes}
    except ImportError:
        evidence_result = {"tier": "unknown", "tier_weight": 0.0, "notes": []}
    try:
        from source_ledger import SourceLedger, create_source_record
        ledger = SourceLedger()
        record = create_source_record(
            url=url,
            publisher=source_info.get("source_type", ""),
            fetch_success=True,
            http_status=200,
            title=title,
            content=content,
            confidence_tier=evidence_result.get("tier", "D"),
        )
        ledger.add_source(record)
        ledger_result = {"freshness_risk": ledger.get_freshness_risk(url), "access_risk": ledger.get_access_risk(url), "overall_risk": ledger.get_overall_risk(url)}
    except ImportError:
        ledger_result = {"freshness_risk": 0.0, "access_risk": 0.0, "overall_risk": 0.0}
    try:
        from stylometry_detector import StylometryDetector
        stylometry = StylometryDetector().score(content)
    except ImportError:
        stylometry = {"score": 0.0, "features": {}, "is_suspicious": False}
    try:
        from burstiness_detector import BurstinessDetector
        burstiness = BurstinessDetector().score(content)
    except ImportError:
        burstiness = {"score": 0.0, "burstiness": {}, "is_suspicious": False}
    return {
        "source": source_info,
        "freshness": compute_freshness(metadata),
        "page_type": detect_page_type(html, url),
        "quality": quality_info,
        "clickbait": score_clickbait(title),
        "title_body": score_title_body_consistency(title, content),
        "template": score_template_repetition(content),
        "grounding": score_grounding_delta(content, title=title, snippet=metadata.get("snippet", ""), query=metadata.get("query", "")),
        "evidence_tier": evidence_result,
        "source_ledger": ledger_result,
        "stylometry": stylometry,
        "burstiness": burstiness,
    }
if __name__ == "__main__":
    test_url = "https://docs.python.org/3/library/asyncio.html"
    body_text = "word " * 200
    test_html = (
        '<html><head><title>asyncio</title></head><body><article><h1>asyncio</h1>'
        "<p>" + body_text + "</p>"
        + '<a href="/library/a.html">a</a>' * 5
        + '<nav><a href="/">home</a></nav>'
        + "</article></body></html>"
    )
    test_content = body_text
    test_meta = {"title": "asyncio", "published_time": "2024-01-15", "modified_time": "2025-06-01"}
    print(dumps(analyze_fetch_result(test_url, test_html, test_content, test_meta)))
