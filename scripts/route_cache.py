#!/usr/bin/env python3
"""route_cache.py — 路由决策的跨进程缓存（存储层）。

为什么需要（2026-09-17 实测）：route_query 的**首次调用**要付约 103 ms 的
进程级初始化——238 条域正则编译 33 ms（而跑完全部匹配只要 0.2 ms）、惰性导入、
引擎环境/准入与 TF-IDF 装载；同进程内的后续调用只要 3.7 ms。CLI 每次调用都是
新进程，于是这笔启动税每次重付。实测：跳过一次 route_query 后，缓存命中的
一次完整搜索只要 26 ms（对比 route 首调 137 ms + 执行 3 ms）。

判据为什么与 config 磁盘缓存不同：那一层的产物被当作**事实**（db_path 等），
必须逐字节正确，所以用内容摘要；这一层的产物是**优化结果**，偏差的后果只是
一段时间内引擎排序不最优，且有 TTL 与下游失败分型兜底，故用 config_stamp()
这个既有的 mtime 综合戳（registry 热加载同款）——键计算从约 5 ms 降到 0.1 ms。

本模块只管**存储**（键、指纹、读写、清理）；「什么时候用缓存」是编排决策，
留在 route.route_query_cached——那是它唯一的调用方，放这里会绕成
route_cache → route → route_cache 的循环导入。
"""

from __future__ import annotations

import os
import time
from typing import Any

# ── 路由决策缓存（跨进程） ─────────────────────────────────────────────────────
#
# 为什么需要（2026-09-17 实测）：route_query 的**首次调用**要付约 103 ms 的
# 进程级初始化——238 条域正则编译 33 ms（而跑完全部匹配只要 0.2 ms）、惰性导入、
# 引擎环境/准入与 TF-IDF 装载；同进程内的后续调用只要 3.7 ms。CLI 每次调用都是
# 新进程，于是这笔启动税每次重付。实测：跳过一次 route_query 后，缓存命中的
# 一次完整搜索只要 26 ms（对比 route 首调 137 ms + 执行 3 ms）。
#
# 判据为什么与 config 磁盘缓存不同：那一层的产物被当作**事实**（db_path 等），
# 必须逐字节正确，所以用内容摘要；这一层的产物是**优化结果**，偏差的后果只是
# 一段时间内引擎排序不最优，且有 TTL 与下游失败分型兜底，故用 config_stamp()
# 这个既有的 mtime 综合戳（registry 热加载同款）——键计算从约 5 ms 降到 0.1 ms。

_ROUTE_CACHE_SCHEMA = 1
# TTL 只兜自适应学习器（adaptive.db）的渐进漂移——影响路由的持久状态
# （config 改动 / 额度耗尽 / 熔断禁用）都在指纹里，变了键就换。原值 300 s
# 让隔了几分钟的重复查询白付整笔 route_query 启动税（实测 130–300 ms），
# 而指纹盖不住的那点排序漂移在一小时内不构成路由错误，放宽到 1 h。
_ROUTE_CACHE_TTL_S = 3600.0
_ROUTE_CACHE_MAX_ENTRIES = 200
# 体积帽：条数帽管不住单条大小（engines_fallback 大清单的 decision 可达数十 KB），
# 200 条 × 大条目能把缓存文件顶到无界。超限从最旧丢到帽内。
_ROUTE_CACHE_MAX_BYTES = 409_600

# _route_cache_read 的进程内解析缓存：(mtime_ns, size) -> entries。None = 未缓存。
# 声明在此而非函数内，是为了让「这个模块有一个可变全局」这件事在阅读时可见。
_READ_MEMO: tuple[tuple[int, int], dict[str, Any]] | None = None


def _route_cache_enabled() -> bool:
    """ARGO_ROUTE_CACHE=0/false/no/off 关闭；判定链不可用时按「开」处理。

    缓存是纯性能优化，关掉不影响正确性；判不开时维持既有行为（每次都实算）。
    """
    try:
        from engine_env import env_flag
        return env_flag("ARGO_ROUTE_CACHE", default=True)
    except Exception:
        return True


def _route_cache_file():
    import argo_paths
    return argo_paths.state_path("route-cache.json")


def _route_state_fingerprint() -> str:
    """影响路由决策的可变状态摘要；取不到就返回空串（等价于不用缓存）。

    - `config_stamp()`：config.yaml 与外置声明的 mtime，覆盖 enabled / domains /
      engines_combo 的改动。
    - 配额与熔断取**派生集合**（已耗尽额度 / 已自动禁用），不取状态文件的字节或
      mtime。为什么：`quota.json` 每次运行都会被状态机重写（mtime 必变），文件里的
      用量计数也随每次搜索变动——**实测拿 mtime 做摘要会让缓存 100% 失效**
      （第二次调用就换了键）；而真正改变路由结果的只是「哪些源现在不可用」这个
      集合，它只在源真的挂掉或恢复时变化。

    刻意**不含** adaptive.db：自适应学习器每次搜索都写它，同理会让缓存立即失效；
    它只影响引擎排序的软信号、变化渐进，由 TTL 兜住。

    这是**粗粒度**信号：覆盖「源挂了 / 被禁」这类持久状态，瞬时节流
    （rpm 抖动）不在其中，由 TTL 兜住。空串判据与 config 磁盘缓存 digest 取不到
    时的保守选择一致：空摘要永不等于任何已存条目的键，因此不会读到旧结论。

    刻意**不含** quota marks：额度耗尽是 per-engine 信号，已在 _get_engines_combo
    和 _run_one 层面检查；放进指纹会让单个引擎额度变化使所有查询的路由缓存
    失效——实测这是路由缓存命中率最大的敌人。
    """
    try:
        from config import config_stamp
        parts = [f"cfg={config_stamp():.0f}"]
        # 内容摘要补位（2026-11-30）：mtime 会被 `touch -r` / `cp -p` / tar
        # 还原，也能被「读到旧配置的那次运行」掩盖——实测改完 domain combo
        # 后仍有旧决策被命中。摘要只认字节，121 KB 读+哈希约 0.47 ms，且
        # 进程内按 stat 记忆，代价在路由缓存面前可忽略。
        try:
            from config import CONFIG_PATH
            from config_cache import _config_content_digest
            _dg = _config_content_digest(CONFIG_PATH.stat())
            if _dg:
                parts.append("cfgd=" + _dg)
        except Exception:
            pass
    except Exception:
        return ""
    try:
        from circuit_breaker import get_breaker
        parts.append("cb=" + ",".join(sorted(get_breaker().auto_disabled())))
    except Exception:
        return ""
    # 源隔离集合与 cb 同类：都是「哪些源当前不可路由」的派生集合，与 mtime
    # 无关。不进指纹的后果是实测过的：隔离某源后，1 小时内（_ROUTE_CACHE_TTL_S）
    # 的重复查询仍会从缓存里拿到包含该源的 combo。取派生集合而不是文件指纹，
    # 理由同 cb——没有隔离时它是空集常量，不会让缓存无谓失效。
    try:
        from source_lifecycle import quarantined_engines
        parts.append("q=" + ",".join(sorted(quarantined_engines())))
    except Exception:
        return ""
    # 路由旋钮的 env 覆盖必须参与指纹：否则「设了 ARGO_GENERAL_FALLBACK_LEAD
    # 却因缓存命中不生效」，逃生开关与 A/B 臂都变成摆设（2026-10-21 实测踩中）。
    # LEGACY 是同一类开关（改通用兜底链的成员），一并入指纹，避免只修一个入口。
    # 统一经 engine_env.get_env 取值（兼顾 ~/.config/argo/env 文件与进程环境）。
    try:
        from engine_env import get_env as _get_env
    except Exception:
        _get_env = lambda k, d="": os.environ.get(k, d)  # noqa: E731
    parts.append("lead=" + (_get_env("ARGO_GENERAL_FALLBACK_LEAD") or ""))
    parts.append("legacy=" + (_get_env("ARGO_GENERAL_FALLBACK_LEGACY") or ""))
    # 静态臂同样是「改通用兜底链顺序」的开关（2026-10-26 新增）。不进指纹
    # 会让「设了 STATIC=1 但缓存命中」读到动态排序，A/B 两臂变成同一臂。
    parts.append("static=" + (_get_env("ARGO_GENERAL_FALLBACK_STATIC") or ""))
    # 付费对冲位置同样改变 combo：常驻第二位 vs 第三位（免费源先跑）。
    # 不进指纹会让 A/B 两臂在缓存命中时读到同一组合。
    parts.append("hedge_defer=" + (_get_env("ARGO_PAID_HEDGE_DEFER") or ""))
    # 付费对冲开关与月度预算同样改变 combo；不纳入指纹会让开关或预算变更在缓存命中时静默不生效。
    parts.append("paid=" + (_get_env("ARGO_PAID_SEARCH") or ""))
    try:
        from budget import budget_signature
        parts.append(f"bgt={budget_signature()!r}")
    except Exception:
        pass
    return "|".join(parts)


def _route_cache_key(query: str, engine_override: str, mode: str, depth: str,
                     context: str, engines_boost: list[str] | None,
                     fingerprint: str) -> str:
    import hashlib
    import json
    raw = json.dumps({
        "v": _ROUTE_CACHE_SCHEMA,
        # 归一化空白：同一问题多打几个空格不该是两次路由
        "q": " ".join(str(query or "").split()),
        "eo": engine_override or "auto",
        "mode": mode, "depth": depth, "context": context,
        "boost": [str(b) for b in (engines_boost or [])],
        "fp": fingerprint,
    }, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _extract_entries(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict) or payload.get("schema") != _ROUTE_CACHE_SCHEMA:
        return {}
    entries = payload.get("entries")
    return entries if isinstance(entries, dict) else {}


def _route_cache_read() -> dict[str, Any]:
    import json
    # 进程内 memo：一次 argo 调用里 _route_cache_read 可能被调多次，而每次都
    # 全量重解析整份 JSON（实测 24 条目 ≈ 0.4 ms，条目满 200 条时线性放大）。
    # 以 mtime_ns + size 为失效键——写路径走 os.replace 原子替换（换 inode、
    # 换 mtime），所以不会读到半写状态；跨进程则由 mtime 变化自然穿透。
    global _READ_MEMO
    f = _route_cache_file()
    try:
        st = f.stat()
    except OSError:
        _READ_MEMO = None
        return {}
    stamp = (st.st_mtime_ns, st.st_size)
    if _READ_MEMO is not None and _READ_MEMO[0] == stamp:
        return _READ_MEMO[1]
    try:
        entries = _extract_entries(json.loads(f.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return {}
    _READ_MEMO = (stamp, entries)
    return entries


def _route_cache_prune(entries: dict[str, Any]) -> dict[str, Any]:
    now = time.time()
    fresh = {k: v for k, v in entries.items()
             if isinstance(v, dict)
             and now - float(v.get("ts") or 0) <= _ROUTE_CACHE_TTL_S}
    if len(fresh) > _ROUTE_CACHE_MAX_ENTRIES:
        newest = sorted(fresh.items(),
                        key=lambda kv: float(kv[1].get("ts") or 0), reverse=True)
        fresh = dict(newest[:_ROUTE_CACHE_MAX_ENTRIES])
    # 体积帽：从最旧开始丢，直到序列化体积进帽（条数帽管不住单条大小）
    try:
        import json
        while fresh and len(json.dumps(
                {"entries": fresh}, ensure_ascii=False).encode("utf-8")
        ) > _ROUTE_CACHE_MAX_BYTES:
            oldest = min(fresh, key=lambda k: float(fresh[k].get("ts") or 0))
            fresh.pop(oldest, None)
    except (TypeError, ValueError):
        pass
    return fresh


def _route_cache_write(entries: dict[str, Any]) -> None:
    import argo_paths
    global _READ_MEMO
    try:
        argo_paths.atomic_write_json(
            _route_cache_file(),
            {"schema": _ROUTE_CACHE_SCHEMA, "entries": entries},
            indent=None,
        )
        # mtime_ns 理论上会穿透 memo，但同秒内两次写入的 mtime 粒度差异
        # 在部分文件系统上不足 1ms。显式作废是零成本的那道保险。
        _READ_MEMO = None
    except Exception:
        return


def _current_exhausted_set() -> set[str]:
    try:
        import quota
        return set(quota.get_quota_manager().remote_exhausted_marks())
    except Exception:
        return set()


def _route_cache_entry_valid(hit: Any, ttl_s: float = _ROUTE_CACHE_TTL_S) -> bool:
    """缓存条目是否有效：未超 TTL、且缓存 combo 不含新耗尽引擎、且无曾耗尽引擎已恢复。"""
    if not (isinstance(hit, dict) and isinstance(hit.get("decision"), dict)):
        return False
    if time.time() - float(hit.get("ts") or 0) > ttl_s:
        return False
    cur_rex = _current_exhausted_set()
    combo = set(hit["decision"].get("engines_combo") or ())
    old_rex = set(hit.get("rex") or ())
    return not (combo & cur_rex) and not (old_rex - cur_rex)


def _route_cache_pack_entry(decision: dict[str, Any]) -> dict[str, Any]:
    return {"ts": time.time(), "decision": decision,
            "rex": sorted(_current_exhausted_set())}


def invalidate_route_cache() -> bool:
    """删除磁盘上的路由决策缓存（测试隔离与显式失效用）。"""
    global _READ_MEMO
    _READ_MEMO = None
    try:
        _route_cache_file().unlink()
        return True
    except OSError:
        return False
