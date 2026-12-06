#!/usr/bin/env python3
"""semantic_evidence.py — 可选的语义证据层（三级阶梯降级，默认关闭）。

## 为什么存在

argo 的正文吸收分是**正则密度**（has_numbers / has_definition / …），它测的是
「这段文本长得像不像证据块」，不测「它是否支持这条查询的主张」。2026-09-19 的
实测（reports/classifier-dev-argo/A、B）：密度最高页判 neutral、密度最低页判
supports 0.99，两者近乎反向；而假前提主张（查询预设「降息」、现实是「加息」）
密度分在结构上无法表达，语义判定 5/5 判 contradicts（conf 0.95~1.00）。

## 定位（与热路径解耦）

- **只在显式核验链路调用**（`search --verify` / `research --verify`），不进搜索
  热路径：热命中 78~82ms 且网络为零，一次分类调用 200~680ms，放进热路径是净损失
- **默认关闭**：config.yaml `semantic_evidence.enabled: false`；显式开启用环境变量
  `ARGO_SEMANTIC_EVIDENCE=1`（env 优先于 config）
- **fail-open**：超时 / HTTP 错误 / 429 / 解析失败 / 条数不匹配 → 返回 None，
  调用方行为与未开启时逐位一致（不加字段、不改排序、不改公式）
- **只加并列字段**：`semantic_support` 挂在结果与 verified 条目上，可信度公式
  （selection 0.40 / absorption 0.35 / freshness 0.15 / original 0.10）不动

## 外部服务约束（2026-09-19 实测，见 reports/classifier-dev-argo/D）

- 无密钥、HTTP 通道稳定（1000 条 1.83s、顺序严格保真）；CLI 与 MCP 通道当前不可用
  （npm/PyPI 404、MCP tools/call 返回 not_found），因此只走 HTTP
- 必须带真实 User-Agent（python urllib 默认 UA 被边缘 403）——复用 HttpClient 的
  UA 轮换与 429 退避
- 标签集必须显式含「none of these」：服务永远返回给定标签之一，不加会把无关文本
  硬塞进某个标签
- 同输入置信度有 ±0.08 漂移（标签稳定），所以只做 ≥0.7 的粗门控；实测 conf ≥0.7
  时严格错误为 0（51 条 entailment 样本）
- 限额按出口 IP：fast 3000 次/分钟、20000 次/天；空串输入会让整批 400，调用前过滤
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger("unified_search.semantic_evidence")

# ── classifier.dev 通道（classify）──────────────────────────────────────
# **需付费 workspace key，本机未配 → 当前不可用**。
#
# 来龙去脉：classifier.dev 是语义证据层的原始通道（2026-09-19 接入，e69cd81），
# 背后是 jev-1.13.0 代理。2026-10-22 起匿名路径回 403，实测报文：
#   {"error":"Anonymous proxy traffic requires a funded API key.",
#    "code":"proxy_requires_payment",
#    "action":"Use a funded workspace API key to continue outside the shared free allowance."}
# 于是同日接入 JEV 直连（3379c7d）绕过代理，2026-11-13 起 Gemini Decision 1
# 成为默认（5f99d69）。本通道保留为**不依赖上述三家账号的退路**：配了
# workspace key 即可恢复，fail-open 不影响其它通道。
#
# 不要把它当默认或降级目标——没 key 时每次都会先烧一次 403 再降级。
DEFAULT_ENDPOINT = "https://classifier.dev"
DEFAULT_TIMEOUT_S = 5.0
# 未声明 transport 时的默认通道。优先级：Gemini Decision 1 ➔ TypeSafe JEV ➔
# 本地启发式（allow_heuristic=True 时）。
DEFAULT_TRANSPORT = "gemini"
# subq = SubQ Snap（2026-12-03 接入）：与 JEV 同为 state+questions 形状，端点独立。
# classify 见上方说明：需付费 key，当前不可用，仅在显式 transport: classify 时走。
VALID_TRANSPORTS = ("gemini", "jev", "subq", "classify")

# ── Google Gemini Decision 1 通道（首选优先通道）─────────────────────────
DEFAULT_GEMINI_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/decisions"
DEFAULT_GEMINI_MODEL = "gemini-decision-1"
GEMINI_KEY_ENV = ("ARGO_GEMINI_API_KEY", "GEMINI_API_KEY")

# ── JEV / System One 通道（TypeSafe 备选通道）───────────────────────────
# 官方 API：POST https://api.typesafe.ai/v1/systemone，Bearer 鉴权
# （docs.typesafe.ai/api/system-one）。与 classifier.dev 的 /v1/classify 是
# **两种形状**：那边一次发 N 条文本 + 一组标签；这边一次发一个 state + 若干
# 具名问题，每题独立作答（文档原话：questions are evaluated in parallel and
# in isolation）。所以接过来要做的是形状转换，不是换个 URL。
DEFAULT_JEV_ENDPOINT = "https://api.typesafe.ai/v1/systemone"
DEFAULT_JEV_MODEL = "jev-latest"
# key 候选链：argo 推荐名在前；TYPESAFE_API_KEY 是官方 SDK 与 JEV 插件
# （dsh-verbatim-compaction）用的名字，照文档配的人直接可用。
JEV_KEY_ENV = ("ARGO_JEV_API_KEY", "TYPESAFE_API_KEY")
# state 超过这个长度就带长上下文头。实测（2026-10-22 本机）：
#   不带 TypeSafe-Danger-Zone-Long-Context：32K tokens 通过（32350）、
#     40K 中文字（≈40K tokens）回 `max_tokens_exceeded`（400）
#   带上：40K 字（40358 tokens）与 80K 字（80358 tokens）均通过
# 24000 字是保守拐点（正常路径不带头也稳），不是实测上限。
JEV_LONG_CONTEXT_CHARS = 24000
# 并发上限。官方 cookbook（classifying_rag_passages）取 4，理由是端点限流；
# 429/529 要求指数退避，所以不铺大。
JEV_MAX_WORKERS = 4
# 多并发**整批**硬截止（秒）：实测冷调用在 0.55s 左右，取 1.2s（覆盖 p95），
# 防止网络抖动导致的误杀 fail-open，也防止某条卡死把整批拖住。
# 注意与 config 的 `timeout_s` 区分：那是**每条请求**的超时，这是整批预算。
DEFAULT_JEV_DEADLINE_S = 1.2
# Gemini 通道的**整批**硬截止（秒）：与 JEV 分开，因为两者延迟特征不同。
# 2026-11-13 本机实测（gemini-decision-1，10 条冷调用）：单条中位 689ms、
# p95 2251ms；4 条并发批量 670~1652ms、8 条 910~1534ms。取 5.0s 覆盖 8 条
# 两波的最坏情况（2×2.3s）并留抖动余量。沿用 1.2s 会截断：实测 6 组 4 条里
# 1 组只回 3/4（静默丢结果），故独立取值。
DEFAULT_GEMINI_DEADLINE_S = 5.0

# ── SubQ Snap 通道（SubQ 决策模型，2026-12-03 接入）──────────────────────
# 官方：POST https://api.subq.ai/v1/systemone，Bearer 鉴权。形状与 JEV 同为
# state+questions，但**只支持决策端点**——实测发 /v1/chat/completions 回
# `Model 'subq-snap-1.2' does not support completions requests.`，所以不能当
# 聊天模型用，只能走这条语义证据链路。
DEFAULT_SUBQ_ENDPOINT = "https://api.subq.ai/v1/systemone"
DEFAULT_SUBQ_MODEL = "subq-snap-1.2"
# key 候选链：与 argo 既有命名风格一致（ARGO_ 前缀优先，官方名兜底）。
SUBQ_KEY_ENV = ("ARGO_SUBQ_API_KEY", "SUBQ_API_KEY")
# 整批硬截止（秒）：2026-12-03 本机实测 15 条单条 0.65~1.07s，与 JEV 同档，
# 沿用 1.2s（覆盖 p95，不截断）。
DEFAULT_SUBQ_DEADLINE_S = 1.2

# 结果级缓存（TTL 7 天）：常见事实与热点二次判定 0ms 响应，API 消耗清零
_JEV_MEMORY_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_JEV_CACHE_TTL_S = 7 * 86400

# conf ≥ 0.7 才给结论：低于此值的判定不可信（B 实测 4 个严格错误全部 ≤0.67）
SUPPORT_THRESHOLD = 0.7
# 单条文本上限：核验链路取回的正文 ≤8000 字，再高无收益（A 实测 400→7798 字
# 置信度反而从 0.73 升到 0.98，说明长文不劣化，但也没必要超发）
MAX_TEXT_CHARS = 8000

SUPPORT_LABELS = (
    "supports the query",
    "contradicts the query",
    "neutral",
    "none of these",
)
SOURCE_TYPE_LABELS = (
    "primary data or official announcement",
    "secondary reporting",
    "analysis or opinion",
    "social narrative",
    "none of these",
)
SUBSTANTIVE_DISCUSSION_LABELS = (
    "substantive in-depth discussion",
    "passing mention or brief reference",
    "unrelated chatter",
    "none of these",
)
SUBSTANTIVE_DISCUSSION_CRITERIA = {
    "substantive in-depth discussion": "The topic is a primary subject, core explanation, or key focus of the text.",
    "passing mention or brief reference": "The topic is only mentioned in passing, as a metaphor, an offhand remark, or a minor tangent.",
    "unrelated chatter": "The text is casual talk or unrelated discussion where the topic is absent or irrelevant.",
    "none of these": "None of the above criteria fit the text.",
}


def is_local_target(url_or_path: str) -> bool:
    """本地物理隔离屏障：只放行 http/https 公网 URL，其余一律视为本地。

    为什么改成白名单（2026-11-11）：黑名单靠枚举前缀（`file://`、`~/`、
    `./`、`../`、盘符…），永远列不全。实测 `data:text/plain,...`、
    `localhost:8080/notes.md`、`Users/me/notes.md`（不带 ./ 的相对路径）、
    `C:/Users/x/a.txt`（正斜杠盘符）都会被当成公网 URL 送进 JEV 队列，
    而 assess_* 送出去的是 title + 正文，等于私域内容外发。

    判据反过来：带 scheme 且是 http/https 才算公网；其余（含 ftp/ws、
    data:、无 scheme 的主机名、UNC、相对路径）一律拦。大小写不敏感。
    """
    u = str(url_or_path or "").strip()
    if not u:
        return False
    low = u.lower()
    if low.startswith("http://") or low.startswith("https://"):
        return False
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
    """对正文进行稳态清洗以生成稳固的缓存键，消除时间戳/动态元数据导致的键漂移。

    不做长度截断（2026-11-11 修）：此前取前 1200 字符，而实际送入判定的
    正文上限是 MAX_TEXT_CHARS=8000——两段仅在第 1200 字符后不同的文本会
    得到同一个键，从而共享同一个 label/confidence。对语义核验这是正确性
    缺陷（错误结果还会被缓存 TTL 7 天）。稳态清洗只改「动态元数据」
    （HTML/时间戳/空白），不改语义内容，故全文入键是安全的。
    """
    if not text:
        return ""
    # 1. 剥离 HTML 残留
    s = _RE_HTML_TAGS.sub(" ", text)
    # 2. 剥离常见相对/绝对易变时间戳
    s = _RE_DYNAMIC_TIMESTAMPS.sub(" ", s)
    # 3. 规整空白
    s = _RE_WHITESPACE.sub(" ", s).strip()
    return s


def _get_cache_key(text: str, labels: tuple[str, ...] | list[str],
                   instructions: str | None,
                   criteria: dict[str, str] | None = None,
                   salt: str = "") -> str:
    import hashlib
    crit_repr = str(sorted((criteria or {}).items())) if criteria else str(sorted(str(l) for l in labels))
    norm_text = _normalize_cache_text(text)
    prefix = f"{salt}::" if salt else ""
    raw = f"{prefix}{instructions or ''}::{crit_repr}::{norm_text}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _should_bypass_cache() -> bool:
    import sys
    if os.environ.get("ARGO_NO_CACHE") == "1":
        return True
    if ("pytest" in sys.modules or os.environ.get("PYTEST_CURRENT_TEST")) and not os.environ.get("_TEST_ENABLE_SEMANTIC_CACHE"):
        return True
    return False


def _get_cached_result(key: str) -> Optional[dict[str, Any]]:
    if _should_bypass_cache():
        return None
    cached = _JEV_MEMORY_CACHE.get(key)
    if cached is not None:
        ts, data = cached
        if time.time() - ts < _JEV_CACHE_TTL_S:
            return dict(data)
    try:
        from argo_paths import state_path
        p = Path(state_path("semantic_cache.json"))
        if p.is_file():
            data_map = json.loads(p.read_text(encoding="utf-8"))
            rec = data_map.get(key)
            if rec and isinstance(rec, dict) and time.time() - rec.get("ts", 0) < _JEV_CACHE_TTL_S:
                res = rec.get("result")
                if isinstance(res, dict):
                    _JEV_MEMORY_CACHE[key] = (rec.get("ts", time.time()), res)
                    return dict(res)
    except (OSError, json.JSONDecodeError, TypeError, ValueError) as e:
        logger.debug("读取语义缓存失败: %s", type(e).__name__)
    return None


def _set_cached_result(key: str, result: dict[str, Any]) -> None:
    if _should_bypass_cache():
        return
    now = time.time()
    _JEV_MEMORY_CACHE[key] = (now, result)
    try:
        import argo_paths
        from argo_paths import file_lock, state_path
        p = Path(state_path("semantic_cache.json"))
        p.parent.mkdir(parents=True, exist_ok=True)
        # 读改写全程持锁 + 原子写：此前裸 write_text 且无锁，并发 CLI 互丢
        # 缓存、崩溃残留半截 JSON 让后续全部读到 miss（与 usage_log 同教训）
        with file_lock(p):
            data_map: dict = {}
            if p.is_file():
                try:
                    data_map = json.loads(p.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError, ValueError):
                    data_map = {}
            data_map[key] = {"ts": now, "result": result}
            if len(data_map) > 500:
                # 淘汰最旧而非清空：悬崖式 clear() 会把全部新鲜条目一次丢光
                data_map = dict(sorted(
                    data_map.items(),
                    key=lambda kv: kv[1].get("ts", 0) if isinstance(kv[1], dict) else 0.0,
                    reverse=True,
                )[:500])
            argo_paths.atomic_write_json(p, data_map)
    except (OSError, TypeError, ValueError) as e:
        logger.debug("写入语义缓存失败: %s", type(e).__name__)


def _config() -> dict[str, Any]:
    """读 config.yaml 的 semantic_evidence 段（缺失时用内置默认）。"""
    try:
        from config import load_config
        cfg = load_config().get("semantic_evidence")
        return cfg if isinstance(cfg, dict) else {}
    except Exception:  # pragma: no cover - 配置不可用按默认关处理
        return {}


def _has_any_semantic_key() -> bool:
    """任一语义证据通道（Gemini / JEV / SubQ）已配置密钥时返回 True。"""
    return bool(gemini_api_key() or jev_api_key() or subq_api_key())


def enabled() -> bool:
    """开关判定：环境变量优先，其次 config.yaml；`auto` 在任一通道有密钥时自动启用。

    用 engine_env.get_env/env_flag 读（全仓唯一的布尔解析），所以
    `ARGO_SEMANTIC_EVIDENCE=off`、写进 ~/.config/argo/env 的写法都生效。
    """
    try:
        from engine_env import env_flag, get_env
        if get_env("ARGO_SEMANTIC_EVIDENCE").strip():
            return env_flag("ARGO_SEMANTIC_EVIDENCE", default=False)
    except Exception:  # pragma: no cover - 环境层不可用时不冒险开启
        return False
    cfg_val = _config().get("enabled", False)
    if isinstance(cfg_val, str) and cfg_val.strip().lower() == "auto":
        return _has_any_semantic_key()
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
            if _v:
                return _v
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
    declared = str(_config().get("transport") or "").strip().lower()
    return declared if declared in VALID_TRANSPORTS else DEFAULT_TRANSPORT


def _jev_endpoint() -> str:
    """JEV 端点：**独立于 classify 通道的 endpoint 字段**。

    不共用是刻意的坑修：config.yaml 里 `endpoint` 长期写的是
    https://classifier.dev，JEV 通道若读同一个字段，就会把 System One 的
    请求体发到 classifier.dev，拿回「Invalid API key / Create a workspace
    key at /app/keys」这种指向完全错误方向的 401（2026-10-22 实测踩中）。
    每个通道自带端点，杜绝「换 transport 忘了换 endpoint」。
    """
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
        resp = HttpClient(timeout=timeout, max_retries=1, jitter=False).post(
            url, body, extra_headers=headers)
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
        logger.debug("JEV key 未配置（%s），语义层跳过", " / ".join(JEV_KEY_ENV))
        return None
    body = {
        "model": _jev_model(),
        "state": path_state,
        "questions": questions,
    }
    # Content-Type 必须显式给：HttpClient.post 从不自动设它；缺头时服务端把 body 当字符串返回 422。
    headers = {"Authorization": f"Bearer {key}",
               "Content-Type": "application/json"}
    # 长上下文显式带头，避免 >32K tokens 时触发 400 max_tokens_exceeded。
    if len(json.dumps(path_state, ensure_ascii=False)) > JEV_LONG_CONTEXT_CHARS:
        headers["TypeSafe-Danger-Zone-Long-Context"] = "true"
    return _post_json(_jev_endpoint(), body, headers, timeout, "JEV")


def _jev_choice(text: str, labels: tuple[str, ...] | list[str],
                instructions: str | None, timeout: float,
                criteria: dict[str, str] | None = None
                ) -> Optional[dict[str, Any]]:
    """单条文本 → 一个 Choice 问题（带本地结果级 Hash 缓存，命中 0ms）。

    **每条一个请求**，不是「多段一个 state、每段一问」。理由在官方文档里：
    jaggedness 那篇明写「state 里塞与决策无关的细节会降低准确率（context
    rot）」，而判第 i 段时其余各段就是无关细节；cookbook 的
    classifying_rag_passages 也是「One request per passage」。（我们试过 3 段
    合一，结果全对，但样本太小，不拿它赌准确率。）
    """
    cache_key = _get_cache_key(text, labels, instructions, criteria=criteria)
    cached = _get_cached_result(cache_key)
    if cached is not None:
        return cached

    crit_map = criteria or {str(lab): str(lab) for lab in labels}
    out = _jev_post(text, {
        "cls": {
            "type": "choice",
            "instructions": instructions or "Classify the state into one of the criteria.",
            # criteria 的**值**是描述：jaggedness 说 instructions 与 criteria
            # 不一致时模型会困惑，所以未显式给描述时两边用同一句话。
            "criteria": crit_map,
        },
    }, timeout=timeout)
    if not isinstance(out, dict):
        return None
    ans = (out.get("answers") or {}).get("cls")
    if not isinstance(ans, dict) or not ans.get("choice"):
        if isinstance(ans, dict):
            logger.debug("JEV 答案缺 choice: %s", str(ans)[:120])
        return None
    res = {
        "label": str(ans.get("choice")),
        "confidence": ans.get("confidence"),
        "scores": ans.get("probabilities"),
    }
    _set_cached_result(cache_key, res)
    return res


def _subq_choice(text: str, labels: tuple[str, ...] | list[str],
                 instructions: str | None, timeout: float,
                 criteria: dict[str, str] | None = None
                 ) -> Optional[dict[str, Any]]:
    """单条文本 → 一个 SubQ Snap Choice 问题（与 JEV 同形，独立端点）。

    与 `_jev_choice` 的差别只在端点、模型名与 key：请求体形状相同
    （state + questions，每题独立），响应同为 `answers.<name>.choice`。
    每条文本一个请求，理由同 JEV（context rot）。
    """
    key = subq_api_key()
    if not key:
        logger.debug("SubQ key 未配置（%s），跳过 SubQ 通道", " / ".join(SUBQ_KEY_ENV))
        return None
    cache_key = _get_cache_key(text, labels, instructions, criteria=criteria,
                               salt=f"subq:{_subq_model()}")
    cached = _get_cached_result(cache_key)
    if cached is not None:
        return cached

    crit_map = criteria or {str(lab): str(lab) for lab in labels}
    body = {
        "model": _subq_model(),
        "state": text,
        "questions": {
            "cls": {
                "type": "choice",
                "instructions": instructions or "Classify the state into one of the criteria.",
                "criteria": crit_map,
            },
        },
    }
    headers = {"Authorization": f"Bearer {key}",
               "Content-Type": "application/json"}
    out = _post_json(_subq_endpoint(), body, headers, timeout, "SubQ")
    if not isinstance(out, dict):
        return None
    ans = (out.get("answers") or {}).get("cls")
    if not isinstance(ans, dict) or not ans.get("choice"):
        if isinstance(ans, dict):
            logger.debug("SubQ 答案缺 choice: %s", str(ans)[:120])
        return None
    res = {
        "label": str(ans.get("choice")),
        "confidence": ans.get("confidence"),
        "scores": ans.get("probabilities"),
    }
    _set_cached_result(cache_key, res)
    return res


def _classify_subq(texts: list[str], labels: tuple[str, ...] | list[str], *,
                   instructions: str | None = None,
                   criteria: dict[str, str] | None = None,
                   keep: list[tuple[int, str]],
                   timeout: float) -> Optional[list[Optional[dict[str, Any]]]]:
    """SubQ 通道：每条文本一个请求，并发 4，整批硬截止与 JEV 同档。"""
    return _run_choice_batch(
        len(texts), keep,
        lambda t: _subq_choice(t, labels, instructions, timeout, criteria),
        timeout=timeout,
        deadline_s=DEFAULT_SUBQ_DEADLINE_S,
    )


def _run_choice_batch(texts_len: int,
                      keep: list[tuple[int, str]],
                      choice_fn: Any,
                      *,
                      timeout: float,
                      deadline_s: float | None = None) -> Optional[list[dict[str, Any]]]:
    """每条文本一个请求，并发受限 + 总体硬截止预算（超时即取消未完成任务）。

    `timeout` 是**每条请求**的超时（已通过 choice_fn 闭包传给 HttpClient），
    不是整批预算。整批预算取 `deadline_s`，缺省 DEFAULT_JEV_DEADLINE_S；
    Gemini 通道传 DEFAULT_GEMINI_DEADLINE_S（实测延迟显著高于 JEV，见常量注释）。
    这是一条保护性硬上限，防止某条卡死把整批拖住（也防止调用方把 timeout_s
    调大后整批无上限等待）。

    保留 `timeout` 形参是为了兼容既有调用点与测试 patch，内部不再读它。
    """
    from concurrent.futures import ThreadPoolExecutor, as_completed
    texts_kept = [(idx, t[:MAX_TEXT_CHARS]) for idx, t in keep]
    budget_s = float(deadline_s) if deadline_s and deadline_s > 0 else DEFAULT_JEV_DEADLINE_S
    results: list[Optional[dict[str, Any]]] = [None] * len(texts_kept)

    # 不能用 `with ThreadPoolExecutor(...)`：with 退出时 shutdown(wait=True)
    # 会把 as_completed 超时后仍在跑的请求全部 join 完，硬截止形同虚设。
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

    if not any(r for r in results):
        return None
    out: list[Optional[dict[str, Any]]] = [None] * texts_len
    for (orig_idx, _t), r in zip(texts_kept, results):
        if isinstance(r, dict):
            out[orig_idx] = r
    return out  # type: ignore[return-value]


def _classify_jev(texts: list[str], labels: tuple[str, ...] | list[str], *,
                  instructions: str | None, criteria: dict[str, str] | None = None,
                  keep: list[tuple[int, str]],
                  timeout: float) -> Optional[list[dict[str, Any]]]:
    """JEV 通道：每条文本一个请求，并发 4，带总体时间硬截止预算。"""
    return _run_choice_batch(
        len(texts), keep,
        lambda t: _jev_choice(t, labels, instructions, timeout, criteria),
        timeout=timeout,
    )


def _gemini_choice(text: str, labels: tuple[str, ...] | list[str],
                   instructions: str | None, timeout: float,
                   criteria: dict[str, str] | None = None) -> Optional[dict[str, Any]]:
    key = gemini_api_key()
    if not key:
        logger.debug("Gemini key 未配置（%s），跳过 Gemini 通道", " / ".join(GEMINI_KEY_ENV))
        return None
    cache_key = _get_cache_key(text, labels, instructions, criteria=criteria,
                               salt=f"gemini:{_gemini_model()}")
    cached = _get_cached_result(cache_key)
    if cached is not None:
        return cached
    question_payload: dict[str, Any] = {
        "type": "choice",
        "instructions": instructions or ("Classify the text into one of: " + ", ".join(labels)),
        "criteria": criteria if criteria else {str(l): str(l) for l in labels},
    }
    body = {
        "model": _gemini_model(),
        "input": text[:MAX_TEXT_CHARS],
        "questions": {"eval": question_payload},
    }
    headers = {
        "x-goog-api-key": key,
        "Content-Type": "application/json",
    }
    data = _post_json(_gemini_endpoint(), body, headers, timeout, "Gemini")
    if not isinstance(data, dict):
        return None
    ans = data.get("answers", {}).get("eval", {})
    choice = ans.get("choice")
    if not choice:
        return None
    probs = ans.get("probabilities", {})
    res = {
        "label": str(choice),
        "confidence": float(ans.get("confidence", 0.0)),
        "scores": probs,
        "probabilities": probs,
    }
    _set_cached_result(cache_key, res)
    return res


def _classify_gemini(texts: list[str], labels: tuple[str, ...] | list[str], *,
                     instructions: str | None = None,
                     criteria: dict[str, str] | None = None,
                     keep: list[tuple[int, str]],
                     timeout: float = 5.0) -> Optional[list[Optional[dict[str, Any]]]]:
    """Gemini 通道：每条文本一个请求，并发 4，整批硬截止取 DEFAULT_GEMINI_DEADLINE_S。

    与 JEV 的 1.2s 分开取值：Gemini 单条 p95 实测 2251ms（见常量注释），
    沿用 1.2s 会在批量里静默截断（实测 6 组 4 条里 1 组只回 3/4）。
    """
    if not gemini_api_key():
        return None
    return _run_choice_batch(
        len(texts), keep,
        lambda t: _gemini_choice(t, labels, instructions, timeout, criteria),
        timeout=timeout,
        deadline_s=DEFAULT_GEMINI_DEADLINE_S,
    )


def classify(texts: list[str], labels: tuple[str, ...] | list[str], *,
             instructions: str | None = None,
             criteria: dict[str, str] | None = None,
             timeout: float | None = None,
             tier: str | None = None) -> Optional[list[dict[str, Any]]]:
    """一次批量远程语义分类。任何异常/非 200/条数不匹配 → None。

    远程通道按优先级自适应：Gemini Decision 1 ➔ TypeSafe JEV ➔ SubQ Snap
    （互为备选），或显式走 classify。本地启发式兜底由上层 assess_*
    （allow_heuristic=True）承担。
    """
    if not texts or len(labels) < 2:
        return None
    keep = [(i, t) for i, t in enumerate(texts) if (t or "").strip()]
    if not keep:
        return None
    to = timeout or _timeout()

    tp = _transport()
    if tp == "gemini":
        res = _classify_gemini(texts, labels, instructions=instructions,
                               criteria=criteria, keep=keep, timeout=to)
        if res is not None:
            return res
        # 降级至 JEV 备用通道
        return _classify_jev(texts, labels, instructions=instructions,
                             criteria=criteria, keep=keep, timeout=to)

    if tp == "jev":
        res = _classify_jev(texts, labels, instructions=instructions,
                            criteria=criteria, keep=keep, timeout=to)
        if res is not None:
            return res
        # 降级至 Gemini 备用通道
        return _classify_gemini(texts, labels, instructions=instructions,
                                criteria=criteria, keep=keep, timeout=to)

    if tp == "subq":
        res = _classify_subq(texts, labels, instructions=instructions,
                             criteria=criteria, keep=keep, timeout=to)
        if res is not None:
            return res
        # 降级至 JEV 备用通道
        return _classify_jev(texts, labels, instructions=instructions,
                             criteria=criteria, keep=keep, timeout=to)
    body: dict[str, Any] = {
        "labels": [str(x) for x in labels],
        "inputs": [t[:MAX_TEXT_CHARS] for _i, t in keep],
        "tier": tier or str(_config().get("tier") or "fast"),
    }
    if instructions:
        body["instructions"] = instructions
    try:
        from http_client import HttpClient
        # Content-Type 同 JEV 通道：HttpClient.post 不设它，缺了会被服务端
        # 当字符串解析。这条路径此前只在 403（匿名要付费 key）处止步，没走到
        # body 校验，所以同一个坑没暴露——配了有效 workspace key 就会现形。
        resp = HttpClient(timeout=to, max_retries=1, jitter=False).post(
            _endpoint(), body,
            extra_headers={"Content-Type": "application/json"})
        if resp.get("status") != 200:
            logger.debug(f"语义分类非 200: {resp.get('status')} {resp.get('error')}")
            return None
        data = json.loads(resp.get("text") or "{}")
        results = data.get("results")
        if not isinstance(results, list) or len(results) != len(keep):
            logger.debug("语义分类返回条数与输入不匹配，按失败处理")
            return None
    except Exception as e:  # fail-open：语义层任何问题都不阻断核验
        logger.debug(f"语义分类失败: {type(e).__name__}")
        return None
    out: list[Optional[dict[str, Any]]] = [None] * len(texts)
    for (idx, _t), r in zip(keep, results):
        if isinstance(r, dict):
            out[idx] = r
    return out  # type: ignore[return-value]


def _prepare_usable_texts(
    items: list[dict[str, Any]], *, require_text: bool = True
) -> tuple[list[dict[str, Any]], list[str]]:
    """过滤非本地目标并拼装截断文本，统一三路语义评估的前置隔离逻辑。"""
    usable = []
    for it in items:
        url = it.get("url")
        if not url or is_local_target(url):
            continue
        has_text = bool((it.get("text") or "").strip())
        has_title = bool((it.get("title") or "").strip())
        if has_text or (not require_text and has_title):
            usable.append(it)
    texts = [
        f"{it.get('title') or ''}\n{(it.get('text') or '')[:MAX_TEXT_CHARS]}"
        for it in usable
    ]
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
    if not usable:
        return None
    results = classify(texts, labels, instructions=instructions, criteria=criteria)
    if results is None:
        if not allow_heuristic:
            return None
        results = [heuristic_fn(it) for it in usable]
    out: dict[str, dict] = {}
    for it, r in zip(usable, results):
        if not r:
            continue
        label = str(r.get("label") or "")
        conf = r.get("confidence")
        conf_f = float(conf) if isinstance(conf, (int, float)) else 0.0
        entry: dict[str, Any] = {"label": label, "confidence": conf_f}
        entry.update(build_extra(label, conf_f))
        out[str(it["url"])] = entry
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
    if not deduped and (text or "").strip():
        return [(text or "").strip().lower()]
    return deduped


def heuristic_substantive_discussion(topic: str, text: str, title: str = "") -> dict[str, Any]:
    """本地高精度启发式深度判定：区分实质深入探讨 vs 顺带提及（零网络、零外部 Key 依赖）。"""
    t_clean = (topic or "").strip().lower()
    full_text = f"{title}\n{text}".lower()
    if not t_clean or not full_text.strip():
        return {"label": "none of these", "confidence": 0.5}

    tokens = _heuristic_tokens(topic)
    title_low = (title or "").lower()
    title_hit = any(tok in title_low for tok in tokens)
    sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(text.lower()) if s.strip()]
    sent_hits = sum(1 for s in sentences if any(tok in s for tok in tokens))
    token_hits = sum(1 for tok in tokens if tok in full_text)
    text_len = len(text.strip())

    # 实质探讨：(标题明确命中且正文 >= 30 字) 或 (至少 2 个独立句命中主题且篇幅 >= 60 字)
    if (title_hit and text_len >= 30) or (sent_hits >= 2 and text_len >= 60):
        return {"label": "substantive in-depth discussion", "confidence": 0.88}
    # 顺带提及：单句提及或篇幅不足
    if token_hits >= 1 or sent_hits >= 1 or text_len >= 40:
        return {"label": "passing mention or brief reference", "confidence": 0.78}
    return {"label": "unrelated chatter", "confidence": 0.72}


def heuristic_source_type(url: str, title: str = "", text: str = "") -> dict[str, Any]:
    """本地高精度启发式来源类型分级（零网络、零外部依赖）。"""
    u_low = (url or "").lower()
    full_text = f"{title}\n{text}".lower()

    primary_domains = (
        ".gov", ".edu", "sec.gov", "arxiv.org", "biorxiv.org", "github.com",
        "rfc-editor.org", "federalregister.gov", "w3.org", "nature.com"
    )
    primary_keywords = ("official announcement", "press release", "filing", "whitepaper", "documentation", "公报", "公告", "官方发布")
    if any(d in u_low for d in primary_domains) or any(k in full_text for k in primary_keywords):
        return {"label": "primary data or official announcement", "confidence": 0.86}

    social_domains = ("x.com", "twitter.com", "reddit.com", "weibo.com", "zhihu.com", "v2ex.com", "news.ycombinator.com")
    if any(d in u_low for d in social_domains):
        return {"label": "social narrative", "confidence": 0.82}

    opinion_keywords = ("analysis", "opinion", "commentary", "review", "perspective", "评论", "专栏", "深度分析")
    if any(k in full_text for k in opinion_keywords):
        return {"label": "analysis or opinion", "confidence": 0.76}

    return {"label": "secondary reporting", "confidence": 0.75}


def heuristic_support(query: str, text: str, title: str = "") -> dict[str, Any]:
    """本地高精度启发式证据支持度初筛（零网络、零外部依赖，支持 CJK/多语 2-gram 与同句极性窗口）。"""
    full_text = f"{title}\n{text}".lower()
    tokens = _heuristic_tokens(query)
    if not tokens:
        return {"label": "neutral", "confidence": 0.70}
    hits = sum(1 for tok in tokens if tok in full_text)
    contra_words = (
        "keep unchanged", "remain unchanged", "defying", "opposite", "denied", "contrary",
        "未降息", "维持不变", "并未", "未如", "反驳", "并非", "否认",
    )
    sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(full_text) if s.strip()]
    has_contra = any(
        any(w in s for w in contra_words) and any(tok in s for tok in tokens)
        for s in sentences
    )
    if has_contra:
        return {"label": "contradicts the query", "confidence": 0.85}
    ratio = hits / len(tokens)
    has_cjk = any(ord(c) > 0x2E80 for c in query)
    min_hits = 2 if (has_cjk and len(tokens) > 2) else 1
    threshold = 0.25 if has_cjk else 0.65
    if ratio >= threshold and hits >= min_hits:
        return {"label": "supports the query", "confidence": 0.80}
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
        build_extra=lambda label, conf_f: {
            "is_primary": label == "primary data or official announcement" and conf_f >= SUPPORT_THRESHOLD,
        },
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

