#!/usr/bin/env python3
"""semantic_evidence.py — 可选的语义证据层（三级阶梯降级，默认关闭）。"""
from __future__ import annotations
import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any, Optional
logger = logging.getLogger("unified_search.semantic_evidence")
DEFAULT_ENDPOINT = "https://classifier.dev"
DEFAULT_TIMEOUT_S = 5.0
DEFAULT_TRANSPORT = "gemini"
VALID_TRANSPORTS = ("gemini", "jev", "subq", "classify")
DEFAULT_GEMINI_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/decisions"
DEFAULT_GEMINI_MODEL = "gemini-decision-1"
GEMINI_KEY_ENV = ("ARGO_GEMINI_API_KEY", "GEMINI_API_KEY")
DEFAULT_JEV_ENDPOINT = "https://api.typesafe.ai/v1/systemone"
DEFAULT_JEV_MODEL = "jev-latest"
JEV_KEY_ENV = ("ARGO_JEV_API_KEY", "TYPESAFE_API_KEY")
JEV_LONG_CONTEXT_CHARS = 24000
JEV_MAX_WORKERS = 4
DEFAULT_JEV_DEADLINE_S = 1.2
DEFAULT_GEMINI_DEADLINE_S = 5.0
DEFAULT_SUBQ_ENDPOINT = "https://api.subq.ai/v1/systemone"
DEFAULT_SUBQ_MODEL = "subq-snap-1.2"
SUBQ_KEY_ENV = ("ARGO_SUBQ_API_KEY", "SUBQ_API_KEY")
DEFAULT_SUBQ_DEADLINE_S = 1.2
_JEV_MEMORY_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_JEV_CACHE_TTL_S = 7 * 86400
SUPPORT_THRESHOLD = 0.7
MAX_TEXT_CHARS = 8000
SUPPORT_LABELS = ("supports the query", "contradicts the query", "neutral", "none of these")
SOURCE_TYPE_LABELS = ("primary data or official announcement", "secondary reporting", "analysis or opinion", "social narrative", "none of these")
SUBSTANTIVE_DISCUSSION_LABELS = ("substantive in-depth discussion", "passing mention or brief reference", "unrelated chatter", "none of these")
SUBSTANTIVE_DISCUSSION_CRITERIA = {
    "substantive in-depth discussion": "The topic is a primary subject, core explanation, or key focus of the text.",
    "passing mention or brief reference": "The topic is only mentioned in passing, as a metaphor, an offhand remark, or a minor tangent.",
    "unrelated chatter": "The text is casual talk or unrelated discussion where the topic is absent or irrelevant.",
    "none of these": "None of the above criteria fit the text.",
}

def is_local_target(url_or_path: str) -> bool:
    """本地物理隔离屏障：只放行 http/https 公网 URL，其余一律视为本地。"""
    u = str(url_or_path or "").strip()
    if not u: return False
    low = u.lower()
    if low.startswith("http://") or low.startswith("https://"): return False
    return True
_RE_HTML_TAGS = re.compile(r"<[^>]+>", re.S)
_RE_DYNAMIC_TIMESTAMPS = re.compile(
    r"\b(?:\d{4}[-/.]\d{1,2}[-/.]\d{1,2}(?:[ T]\d{1,2}:\d{2}(?::\d{2})?)?|"
    r"\d+\s*(?:seconds?|minutes?|hours?|days?|weeks?|months?|years?|秒|分钟|小时|天|周|月|年)\s*(?:ago|前)|"
    r"(?:today|yesterday|just now|刚刚|今天|昨天))\b",
    re.I,
)
_RE_WHITESPACE = re.compile(r"\s+")

def _normalize_cache_text(text: str) -> str:
    """对正文进行稳态清洗以生成稳固的缓存键，消除时间戳/动态元数据导致的键漂移。"""
    if not text: return ""
    s = _RE_HTML_TAGS.sub(" ", text); s = _RE_DYNAMIC_TIMESTAMPS.sub(" ", s); s = _RE_WHITESPACE.sub(" ", s).strip(); return s

def _get_cache_key(text: str, labels: tuple[str, ...] | list[str],
                   instructions: str | None,
                   criteria: dict[str, str] | None = None,
                   salt: str = "") -> str:
    import hashlib
    crit_repr = str(sorted((criteria or {}).items())) if criteria else str(sorted(str(l) for l in labels)); norm_text = _normalize_cache_text(text)
    prefix = f"{salt}::" if salt else ""
    raw = f"{prefix}{instructions or ''}::{crit_repr}::{norm_text}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()

def _should_bypass_cache() -> bool:
    import sys
    if os.environ.get("ARGO_NO_CACHE") == "1": return True
    if ("pytest" in sys.modules or os.environ.get("PYTEST_CURRENT_TEST")) and not os.environ.get("_TEST_ENABLE_SEMANTIC_CACHE"): return True
    return False

def _get_cached_result(key: str) -> Optional[dict[str, Any]]:
    if _should_bypass_cache(): return None
    cached = _JEV_MEMORY_CACHE.get(key)
    if cached is not None:
        ts, data = cached
        if time.time() - ts < _JEV_CACHE_TTL_S: return dict(data)
    try:
        from argo_paths import state_path
        p = Path(state_path("semantic_cache.json"))
        if p.is_file():
            data_map = json.loads(p.read_text(encoding="utf-8")); rec = data_map.get(key)
            if rec and isinstance(rec, dict) and time.time() - rec.get("ts", 0) < _JEV_CACHE_TTL_S:
                res = rec.get("result")
                if isinstance(res, dict):
                    _JEV_MEMORY_CACHE[key] = (rec.get("ts", time.time()), res); return dict(res)
    except (OSError, json.JSONDecodeError, TypeError, ValueError) as e:
        logger.debug("读取语义缓存失败: %s", type(e).__name__)
    return None

def _set_cached_result(key: str, result: dict[str, Any]) -> None:
    if _should_bypass_cache(): return
    now = time.time(); _JEV_MEMORY_CACHE[key] = (now, result)
    try:
        import argo_paths
        from argo_paths import file_lock, state_path
        p = Path(state_path("semantic_cache.json")); p.parent.mkdir(parents=True, exist_ok=True)
        with file_lock(p):
            data_map: dict = {}
            if p.is_file():
                try:
                    data_map = json.loads(p.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError, ValueError):
                    data_map = {}
            data_map[key] = {"ts": now, "result": result}
            if len(data_map) > 500:
                data_map = dict(sorted(data_map.items(), key=lambda kv: kv[1].get("ts", 0) if isinstance(kv[1], dict) else 0.0, reverse=True)[:500])
            argo_paths.atomic_write_json(p, data_map)
    except (OSError, TypeError, ValueError) as e:
        logger.debug("写入语义缓存失败: %s", type(e).__name__)

def _config() -> dict[str, Any]:
    """读 config.yaml 的 semantic_evidence 段（缺失时用内置默认）。"""
    try:
        from config import load_config
        cfg = load_config().get("semantic_evidence"); return cfg if isinstance(cfg, dict) else {}
    except Exception:  # pragma: no cover - 配置不可用按默认关处理
        return {}

def _has_any_semantic_key() -> bool:
    """任一语义证据通道（Gemini / JEV / SubQ）已配置密钥时返回 True。"""
    return bool(gemini_api_key() or jev_api_key() or subq_api_key())

def enabled() -> bool:
    """开关判定：环境变量优先，其次 config.yaml；`auto` 在任一通道有密钥时自动启用。"""
    try:
        from engine_env import env_flag, get_env
        if get_env("ARGO_SEMANTIC_EVIDENCE").strip(): return env_flag("ARGO_SEMANTIC_EVIDENCE", default=False)
    except Exception:  # pragma: no cover - 环境层不可用时不冒险开启
        return False
    cfg_val = _config().get("enabled", False)
    if isinstance(cfg_val, str) and cfg_val.strip().lower() == "auto": return _has_any_semantic_key()
    return bool(cfg_val)

def _endpoint() -> str:
    return str(_config().get("endpoint") or DEFAULT_ENDPOINT).rstrip("/")

def _timeout() -> float:
    try:
        return float(_config().get("timeout_s") or DEFAULT_TIMEOUT_S)
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUT_S

def _read_env_key(names: tuple[str, ...]) -> str:
    """按候选名读取密钥：os.environ 优先，~/.config/argo/env 热读保底。"""
    try:
        from engine_env import get_env
        return (get_env(list(names)) or "").strip()
    except Exception:  # pragma: no cover - 环境层不可用时不冒险
        for _n in names:
            _v = (os.environ.get(_n) or "").strip()
            if _v: return _v
        return ""

def jev_api_key() -> str:
    """JEV（TypeSafe）key：os.environ 优先，~/.config/argo/env 热读保底。"""
    return _read_env_key(JEV_KEY_ENV)

def gemini_api_key() -> str:
    """Gemini Decision 1 key：os.environ 优先，~/.config/argo/env 热读保底。"""
    return _read_env_key(GEMINI_KEY_ENV)

def subq_api_key() -> str:
    """SubQ Snap key：os.environ 优先，~/.config/argo/env 热读保底。"""
    return _read_env_key(SUBQ_KEY_ENV)

def _gemini_endpoint() -> str:
    return str(_config().get("gemini_endpoint") or DEFAULT_GEMINI_ENDPOINT).rstrip("/")

def _gemini_model() -> str:
    return str(_config().get("gemini_model") or DEFAULT_GEMINI_MODEL)

def _transport() -> str:
    """通道选择：`gemini`（默认）、`jev`、`subq`（SubQ Snap）或 `classify`。"""
    declared = str(_config().get("transport") or "").strip().lower(); return declared if declared in VALID_TRANSPORTS else DEFAULT_TRANSPORT

def _jev_endpoint() -> str:
    """JEV 端点：**独立于 classify 通道的 endpoint 字段**。"""
    return str(_config().get("jev_endpoint") or DEFAULT_JEV_ENDPOINT).rstrip("/")

def _subq_endpoint() -> str:
    return str(_config().get("subq_endpoint") or DEFAULT_SUBQ_ENDPOINT).rstrip("/")

def _subq_model() -> str:
    return str(_config().get("subq_model") or DEFAULT_SUBQ_MODEL)

def _jev_model() -> str:
    return str(_config().get("jev_model") or _config().get("model")
               or DEFAULT_JEV_MODEL)

def _post_json(url: str, body: dict[str, Any], headers: dict[str, str],
               timeout: float, tag: str) -> Optional[dict[str, Any]]:
    """统一 JSON POST 请求与 fail-open 错误处理。"""
    try:
        from http_client import HttpClient
        resp = HttpClient(timeout=timeout, max_retries=1, jitter=False).post(url, body, extra_headers=headers)
        if resp.get("status") != 200:
            logger.debug("%s 非 200: %s %s", tag, resp.get("status"),
                         str(resp.get("text") or resp.get("error") or "")[:160])
            return None
        return json.loads(resp.get("text") or "{}")
    except Exception as e:  # fail-open：语义层任何问题都不阻断核验
        logger.debug("%s 请求失败: %s", tag, type(e).__name__)
        return None

def _jev_post(path_state: Any, questions: dict[str, Any], *,
              timeout: float) -> Optional[dict[str, Any]]:
    """一次 System One 请求；失败返回 None（fail-open 的全部出口都在这里）。"""
    key = jev_api_key()
    if not key:
        logger.debug("JEV key 未配置（%s），语义层跳过", " / ".join(JEV_KEY_ENV)); return None
    body = {"model": _jev_model(), "state": path_state, "questions": questions}
    headers = {"Authorization": f"Bearer {key}",
               "Content-Type": "application/json"}
    if len(json.dumps(path_state, ensure_ascii=False)) > JEV_LONG_CONTEXT_CHARS: headers["TypeSafe-Danger-Zone-Long-Context"] = "true"
    return _post_json(_jev_endpoint(), body, headers, timeout, "JEV")

def _jev_choice(text: str, labels: tuple[str, ...] | list[str],
                instructions: str | None, timeout: float,
                criteria: dict[str, str] | None = None
                ) -> Optional[dict[str, Any]]:
    """单条文本 → 一个 Choice 问题（带本地结果级 Hash 缓存，命中 0ms）。"""
    cache_key = _get_cache_key(text, labels, instructions, criteria=criteria); cached = _get_cached_result(cache_key)
    if cached is not None: return cached
    crit_map = criteria or {str(lab): str(lab) for lab in labels}
    out = _jev_post(text, {"cls": {"type": "choice", "instructions": instructions or "Classify the state into one of the criteria.", "criteria": crit_map}}, timeout=timeout)
    if not isinstance(out, dict): return None
    ans = (out.get("answers") or {}).get("cls")
    if not isinstance(ans, dict) or not ans.get("choice"):
        if isinstance(ans, dict):
            logger.debug("JEV 答案缺 choice: %s", str(ans)[:120])
        return None
    res = {"label": str(ans.get("choice")), "confidence": ans.get("confidence"), "scores": ans.get("probabilities")}
    _set_cached_result(cache_key, res); return res

def _subq_choice(text: str, labels: tuple[str, ...] | list[str],
                 instructions: str | None, timeout: float,
                 criteria: dict[str, str] | None = None
                 ) -> Optional[dict[str, Any]]:
    """单条文本 → 一个 SubQ Snap Choice 问题（与 JEV 同形，独立端点）。"""
    key = subq_api_key()
    if not key:
        logger.debug("SubQ key 未配置（%s），跳过 SubQ 通道", " / ".join(SUBQ_KEY_ENV)); return None
    cache_key = _get_cache_key(text, labels, instructions, criteria=criteria,
                               salt=f"subq:{_subq_model()}")
    cached = _get_cached_result(cache_key)
    if cached is not None: return cached
    crit_map = criteria or {str(lab): str(lab) for lab in labels}
    body = {
        "model": _subq_model(),
        "state": text,
        "questions": {"cls": {"type": "choice", "instructions": instructions or "Classify the state into one of the criteria.", "criteria": crit_map}},
    }
    headers = {"Authorization": f"Bearer {key}",
               "Content-Type": "application/json"}
    out = _post_json(_subq_endpoint(), body, headers, timeout, "SubQ")
    if not isinstance(out, dict): return None
    ans = (out.get("answers") or {}).get("cls")
    if not isinstance(ans, dict) or not ans.get("choice"):
        if isinstance(ans, dict):
            logger.debug("SubQ 答案缺 choice: %s", str(ans)[:120])
        return None
    res = {"label": str(ans.get("choice")), "confidence": ans.get("confidence"), "scores": ans.get("probabilities")}
    _set_cached_result(cache_key, res); return res

def _classify_subq(texts: list[str], labels: tuple[str, ...] | list[str], *,
                   instructions: str | None = None,
                   criteria: dict[str, str] | None = None,
                   keep: list[tuple[int, str]],
                   timeout: float) -> Optional[list[Optional[dict[str, Any]]]]:
    """SubQ 通道：每条文本一个请求，并发 4，整批硬截止与 JEV 同档。"""
    return _run_choice_batch(len(texts), keep, lambda t: _subq_choice(t, labels, instructions, timeout, criteria), timeout=timeout, deadline_s=DEFAULT_SUBQ_DEADLINE_S)

def _run_choice_batch(texts_len: int,
                      keep: list[tuple[int, str]],
                      choice_fn: Any,
                      *,
                      timeout: float,
                      deadline_s: float | None = None) -> Optional[list[dict[str, Any]]]:
    """每条文本一个请求，并发受限 + 总体硬截止预算（超时即取消未完成任务）。"""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    texts_kept = [(idx, t[:MAX_TEXT_CHARS]) for idx, t in keep]
    budget_s = float(deadline_s) if deadline_s and deadline_s > 0 else DEFAULT_JEV_DEADLINE_S
    results: list[Optional[dict[str, Any]]] = [None] * len(texts_kept)
    pool = ThreadPoolExecutor(max_workers=min(JEV_MAX_WORKERS, len(texts_kept)))
    try:
        futures = {pool.submit(choice_fn, t): pos
                   for pos, (_orig_idx, t) in enumerate(texts_kept)}
        try:
            for fut in as_completed(futures, timeout=max(0.1, budget_s)):
                pos = futures[fut]
                try:
                    results[pos] = fut.result()
                except Exception:
                    results[pos] = None
        except TimeoutError:
            pass
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    if not any(r for r in results): return None
    out: list[Optional[dict[str, Any]]] = [None] * texts_len
    for (orig_idx, _t), r in zip(texts_kept, results):
        if isinstance(r, dict): out[orig_idx] = r
    return out  # type: ignore[return-value]

def _classify_jev(texts: list[str], labels: tuple[str, ...] | list[str], *,
                  instructions: str | None, criteria: dict[str, str] | None = None,
                  keep: list[tuple[int, str]],
                  timeout: float) -> Optional[list[dict[str, Any]]]:
    """JEV 通道：每条文本一个请求，并发 4，带总体时间硬截止预算。"""
    return _run_choice_batch(len(texts), keep, lambda t: _jev_choice(t, labels, instructions, timeout, criteria), timeout=timeout)

def _gemini_choice(text: str, labels: tuple[str, ...] | list[str],
                   instructions: str | None, timeout: float,
                   criteria: dict[str, str] | None = None) -> Optional[dict[str, Any]]:
    key = gemini_api_key()
    if not key:
        logger.debug("Gemini key 未配置（%s），跳过 Gemini 通道", " / ".join(GEMINI_KEY_ENV)); return None
    cache_key = _get_cache_key(text, labels, instructions, criteria=criteria,
                               salt=f"gemini:{_gemini_model()}")
    cached = _get_cached_result(cache_key)
    if cached is not None: return cached
    question_payload: dict[str, Any] = {
        "type": "choice",
        "instructions": instructions or ("Classify the text into one of: " + ", ".join(labels)),
        "criteria": criteria if criteria else {str(l): str(l) for l in labels},
    }
    body = {"model": _gemini_model(), "input": text[:MAX_TEXT_CHARS], "questions": {"eval": question_payload}}
    headers = {"x-goog-api-key": key, "Content-Type": "application/json"}
    data = _post_json(_gemini_endpoint(), body, headers, timeout, "Gemini")
    if not isinstance(data, dict): return None
    ans = data.get("answers", {}).get("eval", {}); choice = ans.get("choice")
    if not choice: return None
    probs = ans.get("probabilities", {})
    res = {"label": str(choice), "confidence": float(ans.get("confidence", 0.0)), "scores": probs, "probabilities": probs}
    _set_cached_result(cache_key, res); return res

def _classify_gemini(texts: list[str], labels: tuple[str, ...] | list[str], *,
                     instructions: str | None = None,
                     criteria: dict[str, str] | None = None,
                     keep: list[tuple[int, str]],
                     timeout: float = 5.0) -> Optional[list[Optional[dict[str, Any]]]]:
    """Gemini 通道：每条文本一个请求，并发 4，整批硬截止取 DEFAULT_GEMINI_DEADLINE_S。"""
    if not gemini_api_key(): return None
    return _run_choice_batch(len(texts), keep, lambda t: _gemini_choice(t, labels, instructions, timeout, criteria), timeout=timeout, deadline_s=DEFAULT_GEMINI_DEADLINE_S)

def classify(texts: list[str], labels: tuple[str, ...] | list[str], *,
             instructions: str | None = None,
             criteria: dict[str, str] | None = None,
             timeout: float | None = None,
             tier: str | None = None) -> Optional[list[dict[str, Any]]]:
    """一次批量远程语义分类。任何异常/非 200/条数不匹配 → None。"""
    if not texts or len(labels) < 2: return None
    keep = [(i, t) for i, t in enumerate(texts) if (t or "").strip()]
    if not keep: return None
    to = timeout or _timeout(); tp = _transport()
    if tp == "gemini":
        res = _classify_gemini(texts, labels, instructions=instructions,
                               criteria=criteria, keep=keep, timeout=to)
        if res is not None: return res
        return _classify_jev(texts, labels, instructions=instructions,
                             criteria=criteria, keep=keep, timeout=to)
    if tp == "jev":
        res = _classify_jev(texts, labels, instructions=instructions,
                            criteria=criteria, keep=keep, timeout=to)
        if res is not None: return res
        return _classify_gemini(texts, labels, instructions=instructions,
                                criteria=criteria, keep=keep, timeout=to)
    if tp == "subq":
        res = _classify_subq(texts, labels, instructions=instructions,
                             criteria=criteria, keep=keep, timeout=to)
        if res is not None: return res
        return _classify_jev(texts, labels, instructions=instructions,
                             criteria=criteria, keep=keep, timeout=to)
    body: dict[str, Any] = {"labels": [str(x) for x in labels], "inputs": [t[:MAX_TEXT_CHARS] for _i, t in keep], "tier": tier or str(_config().get("tier") or "fast")}
    if instructions: body["instructions"] = instructions
    try:
        from http_client import HttpClient
        resp = HttpClient(timeout=to, max_retries=1, jitter=False).post(_endpoint(), body, extra_headers={"Content-Type": "application/json"})
        if resp.get("status") != 200:
            logger.debug(f"语义分类非 200: {resp.get('status')} {resp.get('error')}")
            return None
        data = json.loads(resp.get("text") or "{}"); results = data.get("results")
        if not isinstance(results, list) or len(results) != len(keep):
            logger.debug("语义分类返回条数与输入不匹配，按失败处理"); return None
    except Exception as e:  # fail-open：语义层任何问题都不阻断核验
        logger.debug(f"语义分类失败: {type(e).__name__}")
        return None
    out: list[Optional[dict[str, Any]]] = [None] * len(texts)
    for (idx, _t), r in zip(keep, results):
        if isinstance(r, dict): out[idx] = r
    return out  # type: ignore[return-value]

def _prepare_usable_texts(items: list[dict[str, Any]], *, require_text: bool = True) -> tuple[list[dict[str, Any]], list[str]]:
    """过滤非本地目标并拼装截断文本，统一三路语义评估的前置隔离逻辑。"""
    usable = []
    for it in items:
        url = it.get("url")
        if not url or is_local_target(url): continue
        has_text = bool((it.get("text") or "").strip()); has_title = bool((it.get("title") or "").strip())
        if has_text or (not require_text and has_title):
            usable.append(it)
    texts = [f"{it.get('title') or ''}\n{(it.get('text') or '')[:MAX_TEXT_CHARS]}" for it in usable]
    return usable, texts

def _assess_batch(
    items: list[dict[str, Any]],
    *,
    require_text: bool,
    labels: tuple[str, ...],
    instructions: str,
    criteria: dict[str, str] | None = None,
    heuristic_fn: Any,
    allow_heuristic: bool,
    build_extra: Any,
) -> Optional[dict[str, dict]]:
    """三路语义评估的统一批处理框架：隔离本地目标、调用远程分类、按需启发式兜底与阈值判定。"""
    usable, texts = _prepare_usable_texts(items, require_text=require_text)
    if not usable: return None
    results = classify(texts, labels, instructions=instructions, criteria=criteria)
    if results is None:
        if not allow_heuristic: return None
        results = [heuristic_fn(it) for it in usable]
    out: dict[str, dict] = {}
    for it, r in zip(usable, results):
        if not r: continue
        label = str(r.get("label") or ""); conf = r.get("confidence"); conf_f = float(conf) if isinstance(conf, (int, float)) else 0.0
        entry: dict[str, Any] = {"label": label, "confidence": conf_f}
        entry.update(build_extra(label, conf_f)); out[str(it["url"])] = entry
    return out or None

def assess_support(query: str, items: list[dict[str, Any]], *, allow_heuristic: bool = False) -> Optional[dict[str, dict]]:
    """对已抓取的正文批量判定「是否支持查询隐含的主张」。"""
    instructions = (
        f"Judge whether each passage supports the claim implied by this query: {query!r}. "
        "Answer 'supports the query' when the passage backs the claim, "
        "'contradicts the query' when it states the opposite or a conflicting figure, "
        "'neutral' when it is on-topic but neither supports nor contradicts, "
        "and 'none of these' when it is unrelated to the query."
    )
    return _assess_batch(
        items,
        require_text=True,
        labels=SUPPORT_LABELS,
        instructions=instructions,
        heuristic_fn=lambda it: heuristic_support(query, it.get("text") or "", it.get("title") or ""),
        allow_heuristic=allow_heuristic,
        build_extra=lambda label, conf_f: {
            "supports": label == "supports the query" and conf_f >= SUPPORT_THRESHOLD,
            "contradicts": label == "contradicts the query" and conf_f >= SUPPORT_THRESHOLD,
        },
    )
_NON_CJK_EAST_ASIAN_RE = re.compile(r"[\u3040-\u30ff]{2,}|[\uac00-\ud7af]{2,}")
_SENTENCE_SPLIT_RE = re.compile(r"[。！？.!?\n]+")

def _heuristic_tokens(text: str) -> list[str]:
    """复用 cjk_tokens 切分中英信号，并扩展日文假名/韩文音节重叠 2-gram。"""
    from cjk_tokens import cjk_ngrams, signal_tokens
    tokens = signal_tokens(text)
    for run in _NON_CJK_EAST_ASIAN_RE.findall(text or ""):
        tokens.extend(cjk_ngrams(run))
    deduped = list(dict.fromkeys(t for t in tokens if len(t) >= 2))
    if not deduped and (text or "").strip(): return [(text or "").strip().lower()]
    return deduped

def heuristic_substantive_discussion(topic: str, text: str, title: str = "") -> dict[str, Any]:
    """本地高精度启发式深度判定：区分实质深入探讨 vs 顺带提及（零网络、零外部 Key 依赖）。"""
    t_clean = (topic or "").strip().lower(); full_text = f"{title}\n{text}".lower()
    if not t_clean or not full_text.strip(): return {"label": "none of these", "confidence": 0.5}
    tokens = _heuristic_tokens(topic); title_low = (title or "").lower(); title_hit = any(tok in title_low for tok in tokens); sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(text.lower()) if s.strip()]
    sent_hits = sum(1 for s in sentences if any(tok in s for tok in tokens)); token_hits = sum(1 for tok in tokens if tok in full_text); text_len = len(text.strip())
    if (title_hit and text_len >= 30) or (sent_hits >= 2 and text_len >= 60): return {"label": "substantive in-depth discussion", "confidence": 0.88}
    if token_hits >= 1 or sent_hits >= 1 or text_len >= 40: return {"label": "passing mention or brief reference", "confidence": 0.78}
    return {"label": "unrelated chatter", "confidence": 0.72}

def heuristic_source_type(url: str, title: str = "", text: str = "") -> dict[str, Any]:
    """本地高精度启发式来源类型分级（零网络、零外部依赖）。"""
    u_low = (url or "").lower(); full_text = f"{title}\n{text}".lower(); primary_domains = (".gov", ".edu", "sec.gov", "arxiv.org", "biorxiv.org", "github.com", "rfc-editor.org", "federalregister.gov", "w3.org", "nature.com")
    primary_keywords = ("official announcement", "press release", "filing", "whitepaper", "documentation", "公报", "公告", "官方发布")
    if any(d in u_low for d in primary_domains) or any(k in full_text for k in primary_keywords):
        return {"label": "primary data or official announcement", "confidence": 0.86}
    social_domains = ("x.com", "twitter.com", "reddit.com", "weibo.com", "zhihu.com", "v2ex.com", "news.ycombinator.com")
    if any(d in u_low for d in social_domains): return {"label": "social narrative", "confidence": 0.82}
    opinion_keywords = ("analysis", "opinion", "commentary", "review", "perspective", "评论", "专栏", "深度分析")
    if any(k in full_text for k in opinion_keywords): return {"label": "analysis or opinion", "confidence": 0.76}
    return {"label": "secondary reporting", "confidence": 0.75}

def heuristic_support(query: str, text: str, title: str = "") -> dict[str, Any]:
    """本地高精度启发式证据支持度初筛（零网络、零外部依赖，支持 CJK/多语 2-gram 与同句极性窗口）。"""
    full_text = f"{title}\n{text}".lower(); tokens = _heuristic_tokens(query)
    if not tokens: return {"label": "neutral", "confidence": 0.70}
    hits = sum(1 for tok in tokens if tok in full_text); contra_words = ("keep unchanged", "remain unchanged", "defying", "opposite", "denied", "contrary", "未降息", "维持不变", "并未", "未如", "反驳", "并非", "否认")
    sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(full_text) if s.strip()]; has_contra = any(any(w in s for w in contra_words) and any(tok in s for tok in tokens) for s in sentences)
    if has_contra: return {"label": "contradicts the query", "confidence": 0.85}
    ratio = hits / len(tokens); has_cjk = any(ord(c) > 0x2E80 for c in query); min_hits = 2 if (has_cjk and len(tokens) > 2) else 1; threshold = 0.25 if has_cjk else 0.65
    if ratio >= threshold and hits >= min_hits: return {"label": "supports the query", "confidence": 0.80}
    return {"label": "neutral", "confidence": 0.70}

def assess_source_types(items: list[dict[str, Any]], *, allow_heuristic: bool = False) -> Optional[dict[str, dict]]:
    """来源类型分级（研究取证链路用）：一手数据 / 二手报道 / 分析观点 / 社交叙事。"""
    instructions = (
        "Classify each source by its nature: 'primary data or official announcement' "
        "for original datasets, filings, official releases; 'secondary reporting' for "
        "news coverage of someone else's work; 'analysis or opinion' for commentary; "
        "'social narrative' for forum/social posts."
    )
    return _assess_batch(
        items,
        require_text=False,
        labels=SOURCE_TYPE_LABELS,
        instructions=instructions,
        heuristic_fn=lambda it: heuristic_source_type(it.get("url") or "", it.get("title") or "", it.get("text") or ""),
        allow_heuristic=allow_heuristic,
        build_extra=lambda label, conf_f: {"is_primary": label == "primary data or official announcement" and conf_f >= SUPPORT_THRESHOLD},
    )

def assess_substantive_discussion(topic: str, items: list[dict[str, Any]], *, allow_heuristic: bool = False) -> Optional[dict[str, dict]]:
    """批量判定正文对主题是否进行了实质性深入探讨（或顺带提及 / 闲聊）。"""
    return _assess_batch(
        items,
        require_text=True,
        labels=SUBSTANTIVE_DISCUSSION_LABELS,
        instructions=f"Determine the depth of discussion regarding the topic {topic!r} in the text.",
        criteria=SUBSTANTIVE_DISCUSSION_CRITERIA,
        heuristic_fn=lambda it: heuristic_substantive_discussion(topic, it.get("text") or "", it.get("title") or ""),
        allow_heuristic=allow_heuristic,
        build_extra=lambda label, conf_f: {
            "is_substantive": label == "substantive in-depth discussion" and conf_f >= SUPPORT_THRESHOLD,
            "is_passing_mention": label == "passing mention or brief reference" and conf_f >= SUPPORT_THRESHOLD,
        },
    )
