#!/usr/bin/env python3
"""badcase_ledger — 坏例账本：把分散三处的失败统一入账、可查、可归因、可做发布门禁。"""
from __future__ import annotations
import engine_states  # 状态词表唯一真源（2026-11-09 收口）
import argparse
import hashlib
import json
import re
import sqlite3
import sys
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Iterable
ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))
import argo_paths  # noqa: E402
import badcase_causes  # 坏例根因词表（第 27 台状态机，2026-11-10 拆出）
from usage_log import usage_log_dir  # noqa: E402
ROOT_CAUSE_ROUTE = badcase_causes.ROOT_CAUSE_ROUTE
ROOT_CAUSE_PARSE_EMPTY = badcase_causes.ROOT_CAUSE_PARSE_EMPTY
ROOT_CAUSE_AUTH = badcase_causes.ROOT_CAUSE_AUTH
ROOT_CAUSE_QUOTA = badcase_causes.ROOT_CAUSE_QUOTA
ROOT_CAUSE_RATE_LIMITED = badcase_causes.ROOT_CAUSE_RATE_LIMITED
ROOT_CAUSE_BLOCKED = badcase_causes.ROOT_CAUSE_BLOCKED
ROOT_CAUSE_UPSTREAM = badcase_causes.ROOT_CAUSE_UPSTREAM
ROOT_CAUSE_NETWORK = badcase_causes.ROOT_CAUSE_NETWORK
ROOT_CAUSE_RECOVERY = badcase_causes.ROOT_CAUSE_RECOVERY
ROOT_CAUSE_RECOVERY_NO_STRATEGY = badcase_causes.ROOT_CAUSE_RECOVERY_NO_STRATEGY
ROOT_CAUSE_BREAKER = badcase_causes.ROOT_CAUSE_BREAKER
ROOT_CAUSE_EXTERNAL = badcase_causes.ROOT_CAUSE_EXTERNAL
ROOT_CAUSE_UNKNOWN = badcase_causes.ROOT_CAUSE_UNKNOWN
ROOT_CAUSES = badcase_causes.ROOT_CAUSES
OWN_ROOT_CAUSES = badcase_causes.OWN_ROOT_CAUSES
CODE_DEFECT_ROOT_CAUSES = badcase_causes.CODE_DEFECT_ROOT_CAUSES
_CANON_CACHE: frozenset[str] | None = None
def _canon_engines() -> frozenset[str]:
    """惰性加载引擎白名单：仅 ingest 读日志时需要，stats/list 免拖入全量 324 引擎配置。"""
    global _CANON_CACHE
    if _CANON_CACHE is None:
        from engines import available_engines
        _CANON_CACHE = frozenset(available_engines())
    return _CANON_CACHE
SEEN_PROMOTE_DAYS = 3
_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS badcases ("
    " id INTEGER PRIMARY KEY,"
    " kind TEXT NOT NULL,"        # query_error | empty_result | recovery | breaker
    " ts TEXT NOT NULL,"          # 原始 ISO 时间串；breaker 快照用入账时刻
    " query TEXT NOT NULL DEFAULT '',"
    " engine TEXT NOT NULL DEFAULT '',"
    " detail TEXT NOT NULL DEFAULT '',"
    " root_cause TEXT NOT NULL DEFAULT '',"   # ROOT_CAUSE_*
    " fingerprint TEXT NOT NULL UNIQUE)"
)
_MIGRATIONS = (
    ("ALTER TABLE badcases ADD COLUMN root_cause TEXT NOT NULL DEFAULT ''",
     "root_cause"),
)

def db_path() -> Path:
    return argo_paths.state_path("badcase.db")

def _connect() -> sqlite3.Connection:
    con = sqlite3.connect(str(db_path()), timeout=8)
    con.execute(_SCHEMA)
    cols = {row[1] for row in con.execute("PRAGMA table_info(badcases)")}
    for stmt, need in _MIGRATIONS:
        if need not in cols:
            con.execute(stmt)
    con.execute("CREATE INDEX IF NOT EXISTS idx_badcases_kind_ts ON badcases(kind, ts)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_badcases_root_cause ON badcases(root_cause)")
    return con
_DETAIL_RULES: tuple[tuple[str, str], ...] = (
    ("无可用恢复策略", ROOT_CAUSE_RECOVERY_NO_STRATEGY),
    ("missing-key", ROOT_CAUSE_AUTH),        # 未配置密钥 → 认证类
    ("failure_kinds=auth", ROOT_CAUSE_AUTH),
    ("failure_kinds=quota", ROOT_CAUSE_QUOTA),
    ("failure_kinds=rate-limit", ROOT_CAUSE_RATE_LIMITED),
    ("failure_kinds=cooldown", ROOT_CAUSE_RATE_LIMITED),  # 冷却=限流的同族
    ("rate_limit_", ROOT_CAUSE_RATE_LIMITED),             # 熔断限流冷却跳过不得误归为 parse_empty（兼容 40 字截断）
    ("skipped-circuit-open", ROOT_CAUSE_BREAKER),
    ("skipped-budget", ROOT_CAUSE_QUOTA),
    ("skipped-quota", ROOT_CAUSE_QUOTA),
    ("failure_kinds=bot-wall", ROOT_CAUSE_BLOCKED),
    ("failure_kinds=transient", ROOT_CAUSE_NETWORK),      # 瞬时故障=网络层
    ("failure_kinds=unknown", ROOT_CAUSE_UNKNOWN),
    ("login required", ROOT_CAUSE_AUTH),
    ("401", ROOT_CAUSE_AUTH),
    ("unauthorized", ROOT_CAUSE_AUTH),
    ("cookie", ROOT_CAUSE_AUTH),
    ("auth", ROOT_CAUSE_AUTH),
    ("402", ROOT_CAUSE_QUOTA),
    ("quota", ROOT_CAUSE_QUOTA),
    ("insufficient", ROOT_CAUSE_QUOTA),
    ("balance", ROOT_CAUSE_QUOTA),
    ("429", ROOT_CAUSE_RATE_LIMITED),
    ("rate limit", ROOT_CAUSE_RATE_LIMITED),
    ("retry-after", ROOT_CAUSE_RATE_LIMITED),
    ("404", ROOT_CAUSE_UPSTREAM),
    ("no longer match", ROOT_CAUSE_UPSTREAM),
    ("parse", ROOT_CAUSE_PARSE_EMPTY),
    ("schema", ROOT_CAUSE_PARSE_EMPTY),
    ("timeout", ROOT_CAUSE_NETWORK),
    ("timed out", ROOT_CAUSE_NETWORK),
    ("dns", ROOT_CAUSE_NETWORK),
    ("connection", ROOT_CAUSE_NETWORK),
    ("ssl", ROOT_CAUSE_NETWORK),
    ("captcha", ROOT_CAUSE_BLOCKED),
    ("waf", ROOT_CAUSE_BLOCKED),
    ("anti-bot", ROOT_CAUSE_BLOCKED),
    ("blocked", ROOT_CAUSE_BLOCKED),
    ("403", ROOT_CAUSE_BLOCKED),
    ("451", ROOT_CAUSE_BLOCKED),
    ("not found: ", ROOT_CAUSE_ROUTE),  # command not found
    ("no such file", ROOT_CAUSE_ROUTE),
    ("command not found", ROOT_CAUSE_ROUTE),
    ("not installed", ROOT_CAUSE_ROUTE),
    ("missing dependency", ROOT_CAUSE_ROUTE),
)
_KIND_CAUSE: dict[str, str] = {
    "recovery": ROOT_CAUSE_RECOVERY,
    "breaker": ROOT_CAUSE_BREAKER,
    "empty_result": ROOT_CAUSE_PARSE_EMPTY,
}

def classify_root_cause(kind: str, detail: str, query: str = "",
                        engine: str = "") -> str:
    """按证据把一条坏例归到某个 root_cause（判不出返回 unattributed）。"""
    text = str(detail or "").lower()
    for needle, cause in _DETAIL_RULES:
        if needle in text:
            return cause
    if "ranking drift" in text or "results drift" in text:
        return ROOT_CAUSE_EXTERNAL
    return _KIND_CAUSE.get(kind, ROOT_CAUSE_UNKNOWN)

def _rows_from_query_log(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            continue
        raw_used = r.get("engines_used") or []
        used = [e for e in raw_used if e in _canon_engines()]
        if not used and raw_used:
            continue  # 表外名占满 → 夹具行，不入账（口径同 usage_log_clean）
        raw_errors = r.get("errors")
        raw_kinds = r.get("failure_kinds") or []
        kinds = [str(k) for k in raw_kinds if k] if isinstance(raw_kinds, list) else []
        raw_eng_errors = r.get("engine_errors")
        eng_errors = (
            {str(k): str(v) for k, v in raw_eng_errors.items() if k and v}
            if isinstance(raw_eng_errors, dict) else {}
        )
        kinds = [k for k in kinds if k not in _SKIP_ONLY_KINDS]
        eng_errors = {k: v for k, v in eng_errors.items()
                      if not v.startswith(_SKIP_ONLY_PREFIXES)}
        raw_skips = r.get("engine_skips")
        skips = (
            {str(k): str(v) for k, v in raw_skips.items() if k and v}
            if isinstance(raw_skips, dict) else {}
        )
        errors = (raw_errors if isinstance(raw_errors, list)
                  else ([str(raw_errors)] if raw_errors else []))
        if isinstance(raw_errors, int) and not kinds and not eng_errors:
            errors = []
        if not errors and not kinds and not eng_errors and r.get("count"):
            continue  # 正常条目不是坏例
        if errors or kinds or eng_errors:
            parts = [f"failure_kinds={','.join(kinds)}"] if kinds else []
            if eng_errors:
                parts.extend(f"{k}:{v[:80]}" for k, v in list(eng_errors.items())[:3])
            parts += [str(e)[:160] for e in errors[:3]]
            failed_engs = list(eng_errors)[:3]
            out.append({"kind": "query_error", "ts": r.get("ts", ""),
                        "query": r.get("query", ""),
                        "engine": ",".join(failed_engs or used[:3]),
                        "detail": " | ".join(parts)})
        else:
            skip_txt = ",".join(f"{k}={v[:40]}" for k, v in list(skips.items())[:3])
            out.append({"kind": "empty_result", "ts": r.get("ts", ""),
                        "query": r.get("query", ""),
                        "engine": ",".join(used[:3]),
                        "detail": f"count=0, mode={r.get('mode')}"
                                  + (f" | skipped: {skip_txt}" if skip_txt else "")})
    return out
_SKIP_ONLY_KINDS = frozenset({"cooldown", "dependency", "budget"})
_SKIP_ONLY_PREFIXES = ("cooldown:", "dependency:", "budget:")

def _rows_from_recovery_log(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            continue
        if r.get("recovered"):
            continue
        out.append({"kind": "recovery", "ts": r.get("ts", ""),
                    "query": r.get("query", ""),
                    "engine": "",
                    "detail": (f"level={r.get('level_used')} "
                               f"strategy={r.get('strategy_used')} "
                               f"recovered={r.get('recovered')} "
                               f"note={r.get('note', '')}")})
    return out

def _rows_from_breaker(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    try:
        engines = json.loads(path.read_text(encoding="utf-8")).get("engines", {})
    except (json.JSONDecodeError, OSError):
        return []
    out = []
    import time as _time
    now_ts = _time.time()
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    for name, st in sorted(engines.items()):
        state = st.get("state")
        if state == engine_states.BREAKER_CLOSED:
            continue
        # 无历史失败/熔断计数的 half_open 仅表示等待探测槽，不属故障停用
        if (state == engine_states.BREAKER_HALF_OPEN
                and int(st.get("failures") or 0) == 0
                and int(st.get("opens") or 0) == 0):
            continue
        # 带时间戳且冷却已过期的历史 open/half_open 记录仅因长期未被调用而留在 JSON 中，
        # 并非今日新故障；仅保留仍在活跃冷却期内、无时间戳（待核实）或明确 disabled 的引擎。
        if state != engine_states.BREAKER_DISABLED:
            opened_at = float(st.get("opened_at") or 0)
            cooldown_until = float(st.get("cooldown_until") or 0)
            has_ts = opened_at > 0 or cooldown_until > 0
            if has_ts:
                active_open = (state == engine_states.BREAKER_OPEN and opened_at > 0 and (now_ts - opened_at) < 60.0)
                if not active_open and cooldown_until <= now_ts:
                    continue
        out.append({"kind": "breaker", "ts": now, "query": "", "engine": name,
                    "detail": (f"state={state} "
                               f"failures={st.get('failures')} "
                               f"opens={st.get('opens')}")})
    return out

def _breaker_fp_ts(ts: Any) -> str:
    """breaker 指纹的时间维度只到「日」——快照按天去重，不按秒。"""
    return str(ts or "")[:10]

def _fingerprint(kind: str, ts: Any, query: Any, engine: Any,
                 detail: Any) -> str:
    """坏例指纹：入账幂等的唯一键。"""
    return hashlib.sha1("|".join(
        [str(kind), str(ts), str(query), str(engine), str(detail)[:120]])
        .encode("utf-8")).hexdigest()

def ingest() -> dict:
    log_dir = usage_log_dir()
    rows = (_rows_from_query_log(log_dir / "query.jsonl")
            + _rows_from_recovery_log(log_dir / "recovery.jsonl")
            + _rows_from_breaker(argo_paths.state_path("circuit_breaker.json")))
    con = _connect()
    added = 0
    try:
        con.execute(
            "DELETE FROM badcases WHERE kind = 'recovery' AND detail LIKE '%recovered=True%'"
        )
        con.execute(
            "DELETE FROM badcases WHERE kind = 'breaker' AND detail LIKE 'state=half_open failures=0 opens=0%'"
        )
        con.execute(
            "UPDATE badcases SET root_cause = ? WHERE kind = 'empty_result'"
            " AND detail LIKE '%rate_limit_%' AND root_cause = ?",
            (ROOT_CAUSE_RATE_LIMITED, ROOT_CAUSE_PARSE_EMPTY),
        )
        con.execute(
            "UPDATE badcases SET root_cause = ? WHERE kind = 'empty_result'"
            " AND detail LIKE '%skipped-circuit-open%' AND root_cause = ?",
            (ROOT_CAUSE_BREAKER, ROOT_CAUSE_PARSE_EMPTY),
        )
        con.execute(
            "UPDATE badcases SET root_cause = ? WHERE kind = 'empty_result'"
            " AND (detail LIKE '%skipped-budget%' OR detail LIKE '%skipped-quota%') AND root_cause = ?",
            (ROOT_CAUSE_QUOTA, ROOT_CAUSE_PARSE_EMPTY),
        )
        con.execute(
            "UPDATE badcases SET root_cause = ?"
            " WHERE kind = 'recovery' AND detail LIKE '%note=无可用恢复策略%'"
            "   AND root_cause != ?",
            (ROOT_CAUSE_RECOVERY_NO_STRATEGY, ROOT_CAUSE_RECOVERY_NO_STRATEGY),
        )
        # 历史记录中「所有恢复策略均无结果」曾被 level=None strategy=None 误归为无策略，修正为 recovery_missed
        con.execute(
            "UPDATE badcases SET root_cause = ?"
            " WHERE kind = 'recovery' AND detail LIKE '%note=所有恢复策略均无结果%'"
            "   AND root_cause = ?",
            (ROOT_CAUSE_RECOVERY, ROOT_CAUSE_RECOVERY_NO_STRATEGY),
        )
        con.execute(
            "DELETE FROM badcases WHERE kind = 'breaker' AND id NOT IN ("
            " SELECT MIN(id) FROM badcases WHERE kind = 'breaker'"
            " GROUP BY engine, detail, substr(ts, 1, 10))"
        )
        stale = []
        for old_id, ts, engine, detail, cur_fp in con.execute(
                "SELECT id, ts, engine, detail, fingerprint FROM badcases"
                " WHERE kind = 'breaker'").fetchall():
            want = _fingerprint("breaker", _breaker_fp_ts(ts), "", engine, detail)
            if cur_fp != want:
                stale.append((want, old_id))
        if stale:
            con.executemany(
                "UPDATE badcases SET fingerprint = ? WHERE id = ?", stale)
        for r in rows:
            cause = classify_root_cause(r["kind"], r["detail"],
                                        r["query"], r["engine"])
            fp = _fingerprint(r["kind"],
                              _breaker_fp_ts(r["ts"]) if r["kind"] == "breaker"
                              else r["ts"],
                              r["query"], r["engine"], r["detail"])
            cur = con.execute(
                "INSERT OR IGNORE INTO badcases(ts, query, engine, detail,"
                " kind, root_cause, fingerprint) VALUES (?,?,?,?,?,?,?)",
                (r["ts"], r["query"], r["engine"], r["detail"],
                 r["kind"], cause, fp))
            added += cur.rowcount
        total = con.execute("SELECT COUNT(*) FROM badcases").fetchone()[0]
        con.commit()
    finally:
        con.close()
    return {"sources": len(rows), "added": added, "total": total,
            "db": str(db_path())}

def _day_of(ts: str) -> str:
    """取 ts 的日期部分（YYYY-MM-DD）；解析不了返回空串。"""
    if not ts:
        return ""
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        m = re.match(r"(\d{4}-\d{2}-\d{2})", ts)
        return m.group(1) if m else ""

def _parse_since(since: str) -> datetime:
    """7d / 24h / 2026-10-01 / YYYY-MM / YYYYMMDD / epoch 秒 → datetime（本地时区）。"""
    since = since.strip().lower()
    now = datetime.now().astimezone()
    if since.endswith("d") and since[:-1].isdigit():
        return now - timedelta(days=int(since[:-1]))
    if since.endswith("h") and since[:-1].isdigit():
        return now - timedelta(hours=int(since[:-1]))
    from time_utils import parse_time_value, WINDOW_FORMATS_HINT
    _iso, ts = parse_time_value(since)
    if ts is None:
        raise ValueError(f"无法解析的时间窗 {since!r}：{WINDOW_FORMATS_HINT}")
    return datetime.fromtimestamp(ts).astimezone()

def _fetch(kind: str | None, since: datetime | None,
           limit: int) -> list[dict[str, Any]]:
    con = _connect()
    try:
        sql = ("SELECT ts, kind, query, engine, detail, root_cause FROM badcases"
               " WHERE 1=1")
        params: list = []
        if kind:
            sql += " AND kind = ?"
            params.append(kind)
        if since is not None:
            sql += " AND ts >= ?"
            params.append(since.isoformat(timespec="seconds"))
        sql += " ORDER BY ts DESC LIMIT ?"
        params.append(limit)
        keys = ["ts", "kind", "query", "engine", "detail", "root_cause"]
        return [dict(zip(keys, row)) for row in con.execute(sql, params)]
    finally:
        con.close()

def root_cause_stats(*, since: datetime | None = None,
                     exclude_kinds: Iterable[str] = ()) -> list[dict[str, Any]]:
    """按 root_cause 聚合：出现次数、涉及引擎数、**不同日期数**、首末日期。"""
    sql = "SELECT root_cause, ts, engine FROM badcases WHERE 1=1"
    params: list[Any] = []
    if since is not None:
        sql += " AND ts >= ?"
        params.append(since.isoformat(timespec="seconds"))
    kinds = [k for k in exclude_kinds if k]
    if kinds:
        sql += f" AND kind NOT IN ({','.join('?' * len(kinds))})"
        params.extend(kinds)
    con = _connect()
    try:
        rows = con.execute(sql, params).fetchall()
    finally:
        con.close()
    agg: dict[str, dict[str, Any]] = {}
    for cause, ts, engine in rows:
        day = _day_of(ts)
        a = agg.setdefault(cause, {
            "root_cause": cause, "count": 0, "days": set(),
            "engines": set(), "first_seen": day, "last_seen": day,
        })
        a["count"] += 1
        if day:
            a["days"].add(day)
            a["first_seen"] = min(a["first_seen"] or day, day)
            a["last_seen"] = max(a["last_seen"] or day, day)
        if engine:
            a["engines"].update(e for e in engine.split(",") if e)
    out = []
    for a in agg.values():
        days = sorted(a.pop("days"))
        a["days"] = days
        a["seen_days"] = len(days)
        a["engines"] = sorted(a["engines"])
        out.append(a)
    out.sort(key=lambda x: (-x["seen_days"], -x["count"], x["root_cause"]))
    return out

def promotion_candidates(promote_days: int = SEEN_PROMOTE_DAYS,
                         since: datetime | None = None) -> list[dict]:
    """seen_days ≥ 阈值、且该根因能被「转正成硬规则」的候选。"""
    out = []
    for a in root_cause_stats(since=since, exclude_kinds=("breaker",)):
        if a["root_cause"] not in CODE_DEFECT_ROOT_CAUSES:
            continue
        if a["seen_days"] >= promote_days:
            out.append(a)
    return out

def check(since: str, max_new: int,
          promote_days: int = SEEN_PROMOTE_DAYS) -> dict:
    """发布门：条数门 + 复发门，两条独立判定，任不过即非零退出。"""
    window_start = _parse_since(since)
    all_rows = _fetch(None, window_start, limit=10_000)
    breaker_rows = [r for r in all_rows if r["kind"] == "breaker"]
    event_rows = [r for r in all_rows if r["kind"] != "breaker"]
    actionable = [r for r in event_rows
                  if r["root_cause"] in CODE_DEFECT_ROOT_CAUSES]
    volume_ok = len(actionable) <= max_new
    candidates = promotion_candidates(promote_days, since=window_start)
    return {
        "since": since,
        "new_badcases": len(all_rows),
        "actionable_badcases": len(actionable),
        "breaker_snapshots": len(breaker_rows),
        "noise_badcases": len(event_rows) - len(actionable),
        "max": max_new,
        "volume_ok": volume_ok,
        "promote_days": promote_days,
        "recurrence": candidates,
        "recurrence_ok": not candidates,
        "ok": volume_ok and not candidates,
    }

def stats() -> dict:
    con = _connect()
    try:
        by_kind = dict(con.execute(
            "SELECT kind, COUNT(*) FROM badcases GROUP BY kind").fetchall())
        by_engine = dict(con.execute(
            "SELECT engine, COUNT(*) FROM badcases WHERE engine != ''"
            " GROUP BY engine ORDER BY COUNT(*) DESC LIMIT 8").fetchall())
        total = con.execute("SELECT COUNT(*) FROM badcases").fetchone()[0]
        rec_no_strategy = con.execute(
            "SELECT COUNT(*) FROM badcases WHERE kind = 'recovery' "
            "AND detail LIKE '%note=无可用恢复策略%'"
        ).fetchone()[0]
    finally:
        con.close()
    rec_total = int(by_kind.get("recovery", 0))
    return {
        "total": total,
        "by_kind": by_kind,
        "recovery_breakdown": {
            "no_strategy": rec_no_strategy,
            "strategy_failed": max(0, rec_total - rec_no_strategy),
        },
        "top_engines": by_engine,
        "by_root_cause": root_cause_stats(),
    }
_CAUSE_LABEL = {
    ROOT_CAUSE_ROUTE: "路由选错源",
    ROOT_CAUSE_PARSE_EMPTY: "解析层零交付",
    ROOT_CAUSE_AUTH: "认证失效",
    ROOT_CAUSE_QUOTA: "配额耗尽",
    ROOT_CAUSE_RATE_LIMITED: "限流",
    ROOT_CAUSE_BLOCKED: "源站拦截",
    ROOT_CAUSE_UPSTREAM: "上游改版",
    ROOT_CAUSE_NETWORK: "网络",
    ROOT_CAUSE_RECOVERY: "恢复链未兜住",
    ROOT_CAUSE_RECOVERY_NO_STRATEGY: "无可用恢复策略（路由/源头问题）",
    ROOT_CAUSE_BREAKER: "引擎被停用",
    ROOT_CAUSE_EXTERNAL: "外部排名漂移",
    ROOT_CAUSE_UNKNOWN: "未归因",
}

def render_lessons() -> str:
    """把账本导成 LESSONS.md 格式的清单（规则一句话 + 证据 + Seen N×）。"""
    stats_ = root_cause_stats()
    lines = [
        "# Argo 错题本（badcase LESSONS）",
        "",
        "> 由 `scripts/badcase_ledger.py lessons` 从坏例账本自动生成，**不要手改**。",
        "> 每条含根因、证据（条数/引擎/日期）与 `Seen N×`。",
        f"> 同一根因在 {SEEN_PROMOTE_DAYS} 个不同日期出现 → 该挪进硬规则。",
        "",
        f"生成时间：{datetime.now().astimezone().isoformat(timespec='seconds')}",
        "",
    ]
    if not stats_:
        lines += ["_账本为空：本地使用日志里还没有坏例。_", ""]
        return "\n".join(lines)
    lines += ["## 按复发天数排序", ""]
    for a in stats_:
        label = _CAUSE_LABEL.get(a["root_cause"], a["root_cause"])
        engines = "、".join(a["engines"][:5]) or "（未记录）"
        mark = ("**该挪进硬规则**"
                if a["root_cause"] in CODE_DEFECT_ROOT_CAUSES
                and a["seen_days"] >= SEEN_PROMOTE_DAYS else "")
        lines.append(
            f"### {label}（`{a['root_cause']}`）{mark}")
        lines.append("")
        lines.append(f"- 出现 {a['count']} 条，涉及引擎：{engines}")
        lines.append(f"- 首次 {a['first_seen'] or '未知'}，末次 {a['last_seen'] or '未知'}")
        lines.append(f"- Seen {a['seen_days']}×（{a['first_seen'] or '?'} → {a['last_seen'] or '?'}）")
        lines.append("")
    return "\n".join(lines)

def mask_query(query: str) -> str:
    """用户查询词掩码——账本唯一含隐私的字段。"""
    q = (query or "").strip()
    if not q:
        return ""
    if len(q) <= 4:
        return q[0] + "…"
    return q[:4] + f"…（{len(q)} 字）"
BROAD_SILENT_CATCH_BASELINE = 159
# 子技能侧同形宽捕获基线（2026-12-19 扩围登记时实测 31 处；棘轮只准减）。
# 根因同一真源：scripts/ 基线在此，sub-skills/ 基线亦在此，不另立第二份数字。
SUBSKILL_SILENT_CATCH_BASELINE = 31

def overview() -> dict[str, Any]:
    """汇总四大系统台账（坏例、休眠源、技术债棘轮、存根日落）全局概览。"""
    db_exists = db_path().is_file()
    log_dir = usage_log_dir()
    has_sources = any(p.is_file() for p in (
        log_dir / "query.jsonl",
        log_dir / "recovery.jsonl",
        argo_paths.state_path("circuit_breaker.json"),
    ))
    st = stats()
    bc_status = "ok" if (db_exists or has_sources) else "error"
    bc_block: dict[str, Any] = {
        "status": bc_status,
        "total": st.get("total", 0),
        "unattributed": sum(c.get("count", 0) for c in st.get("by_root_cause", [])
                            if c.get("root_cause") == "unattributed"),
    }
    if bc_status == "error":
        bc_block["reason"] = "no_ledger_or_sources"
    out: dict[str, Any] = {
        "badcases": bc_block,
        "ratchets": {
            "broad_silent_catch_baseline": BROAD_SILENT_CATCH_BASELINE,
            "subskill_silent_catch_baseline": SUBSKILL_SILENT_CATCH_BASELINE,
        },
    }
    try:
        from dormant_ledger import check_dormant_ledger, dormant_engines
        engines = sorted(dormant_engines())
        out["dormant_sources"] = {
            "status": "ok",
            "count": len(engines),
            "engines": engines[:5] + (["..."] if len(engines) > 5 else []),
            "reconciliation_issues": check_dormant_ledger(),
        }
    except Exception as e:  # noqa: BLE001 —— 显式 error 上报，不静默当 0
        out["dormant_sources"] = {
            "status": "error",
            "error": f"{type(e).__name__}: {e}",
        }
    stubs: list[dict[str, str]] = []
    sunset_pattern = re.compile(r'^__sunset_version__\s*=\s*["\']([^"\']+)["\']', re.M)
    for py in sorted(SCRIPTS.glob("*.py")):
        if py.name == "badcase_ledger.py":
            continue
        try:
            txt = py.read_text(encoding="utf-8")
            m = sunset_pattern.search(txt)
            if m:
                stubs.append({"module": py.name, "sunset_version": m.group(1)})
        except OSError:
            continue
    out["sunset_stubs"] = {"count": len(stubs), "modules": stubs}
    return out

def propose_actions(
    *,
    min_count: int = 5,
    min_days: int = 3,
    rows: list[dict[str, Any]] | None = None,
    engines_cfg: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """将坏例账本转化为可审阅的自动降级/治理提案（只读，不自动改配置）。"""
    if rows is None:
        rows = [dict(r) for r in _fetch(None, None, 10000)]
    if engines_cfg is None:
        try:
            from config import get_engines
            engines_cfg = get_engines()
        except (ImportError, OSError, ValueError):
            engines_cfg = {}
    per_engine: dict[str, dict[str, Any]] = {}
    for r in rows:
        eng_raw = str(r.get("engine") or "").strip()
        if not eng_raw or "," in eng_raw:
            continue
        rc = str(r.get("root_cause") or "unattributed")
        day = str(r.get("ts") or "")[:10]
        bucket = per_engine.setdefault(eng_raw, {"count": 0, "days": set(), "causes": {}})
        bucket["count"] += 1
        if len(day) == 10:
            bucket["days"].add(day)
        bucket["causes"][rc] = bucket["causes"].get(rc, 0) + 1
    proposals: list[dict[str, Any]] = []
    for eng, info in sorted(per_engine.items(), key=lambda kv: (-kv[1]["count"], kv[0])):
        cnt = info["count"]
        day_cnt = len(info["days"])
        if cnt < min_count or day_cnt < min_days:
            continue
        spec = engines_cfg.get(eng) if isinstance(engines_cfg, dict) else None
        if isinstance(spec, dict) and spec.get("explicit_only"):
            continue
        top_cause = max(info["causes"].items(), key=lambda kv: kv[1])[0]
        if top_cause == "unattributed":
            action = "fix_attribution"
        elif top_cause in ("quota_exhausted", "rate_limited", "auth_expired"):
            action = "demote_to_explicit_only"
        else:
            action = "review_or_demote"
        proposals.append({
            "engine": eng,
            "count": cnt,
            "seen_days": day_cnt,
            "top_root_cause": top_cause,
            "causes": info["causes"],
            "recommended_action": action,
            "in_registry": isinstance(spec, dict),
        })
    return {
        "min_count": min_count,
        "min_days": min_days,
        "proposal_count": len(proposals),
        "proposals": proposals,
    }

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="坏例账本（badcase 管理）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("ingest")
    p_list = sub.add_parser("list")
    p_list.add_argument("--kind", default=None,
                        choices=["query_error", "empty_result",
                                 "recovery", "breaker"])
    p_list.add_argument("--limit", type=int, default=10)
    sub.add_parser("stats")
    sub.add_parser("overview")
    p_propose = sub.add_parser("propose")
    p_propose.add_argument("--min-count", type=int, default=5)
    p_propose.add_argument("--min-days", type=int, default=3)
    p_check = sub.add_parser("check")
    p_check.add_argument("--since", default="7d")
    p_check.add_argument("--max", type=int, default=50)
    p_check.add_argument("--promote-days", type=int, default=SEEN_PROMOTE_DAYS,
                         help="Seen N× 升级阈值（默认 3，即事不过三）")
    p_lessons = sub.add_parser("lessons")
    p_lessons.add_argument("--out", default=None,
                           help="写出到文件（默认打印到 stdout）")
    args = ap.parse_args(argv)
    if args.cmd != "ingest" and not getattr(args, "no_ingest", False):
        try:
            added = ingest().get("added", 0)
            if added:
                print(f"[badcase] 自动入账 {added} 条", file=sys.stderr)
        except Exception as exc:  # 入账失败不应让 stats/overview 不可用
            print(f"[badcase] 自动入账失败：{exc}", file=sys.stderr)
    if args.cmd == "ingest":
        print(json.dumps(ingest(), ensure_ascii=False))
    elif args.cmd == "list":
        for row in _fetch(args.kind, None, args.limit):
            row = dict(row)
            row["query"] = mask_query(row.get("query", ""))
            print(json.dumps(row, ensure_ascii=False))
    elif args.cmd == "stats":
        print(json.dumps(stats(), ensure_ascii=False))
    elif args.cmd == "overview":
        ov = overview()
        print(json.dumps(ov, ensure_ascii=False))
        if ov.get("dormant_sources", {}).get("status") == "error":
            print("[overview] dormant_sources 取数失败（见输出 error 字段）",
                  file=sys.stderr)
            return 1
    elif args.cmd == "propose":
        print(json.dumps(
            propose_actions(min_count=args.min_count, min_days=args.min_days),
            ensure_ascii=False,
        ))
    elif args.cmd == "check":
        try:
            report = check(args.since, args.max, args.promote_days)
        except ValueError as exc:
            print(f"badcase check: {exc}", file=sys.stderr)
            return 2
        print(json.dumps(report, ensure_ascii=False))
        return 0 if report["ok"] else 1
    elif args.cmd == "lessons":
        text = render_lessons()
        if args.out:
            Path(args.out).write_text(text, encoding="utf-8")
            print(f"已写出 {args.out}（{text.count(chr(10))} 行）")
        else:
            print(text)
    return 0
if __name__ == "__main__":
    sys.exit(main())
