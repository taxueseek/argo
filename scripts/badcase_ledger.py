#!/usr/bin/env python3
"""badcase_ledger — 坏例账本：把分散三处的失败统一入账、可查、可归因、可做发布门禁。

定位（2026-10-11 方案丙）：argo 的失败证据分散在三处、形态各异——
  1. usage_log/query.jsonl：errors[] 非空或 count=0 的真实查询（含 serp_guard
     整页误杀外露，见 search.py drain 处）；
  2. usage_log/recovery.jsonl：触发过恢复链的查询（triggered=true）；
  3. circuit_breaker.json：state != closed 的引擎（点状快照，引擎级坏例）。
本工具把它们归一进 SQLite 账本（<state>/badcase.db），支持 ingest（幂等去重）、
list、stats、check（发布前门禁：近 N 天新增坏例超阈值即非零退出）与
lessons（把反复出现的根因导成 LESSONS.md 格式的清单）。

与 replay_eval.py 的分工：replay_eval 用录制重放整条管线评打分质量（离线
仲裁）；本账本只收纳「真实发生的失败」并让它们可归因、可回归——对应评测
体系的 badcase 管理环节：发现 → 入账 → 归因 → 修复后 check 不复发。

## 运行方式注记（2026-11-18 审计澄清）

`ingest` 是**手动/定期维护动作**（`python3 scripts/badcase_ledger.py ingest`），
不在搜索热路径自动执行——badcase.db 的时间戳停在最后一次 ingest 的日期属
正常形态，勿据此判「写入路径已断、模块已死」（2026-11-17 审计曾误判）。
本文件同时是静默吞异常棘轮基线（BROAD_SILENT_CATCH_BASELINE）的真源，删除
模块会连棘轮一起丢。

## 2026-11-10 补的归因层：root_cause + Seen N×

原实现只到「发现 → 入账」：`check` 数近 N 天新增坏例的**条数**，不看**根因
是否反复出现**。同一类根因连续 7 天各出 3 条，与 7 天共出 3 条，在这道门
眼里完全一样。而「同一类问题反复出现」才是该升级成硬规则的信号——这正是
外部实践（magpie 的 LESSONS.md）里最值钱的一条：**同一条教训在 3 个不同
日子的复盘里都出现，就从错题本挪进代码规范**。

补的三件：
  1. 每条坏例入账时按证据判一个 `root_cause`（词表见 scripts/badcase_causes.py），
     判不出就 `unattributed`，不硬猜；
  2. 账本记录每条坏例的**首次/末次出现日期**，同一根因聚合出 `seen_days`
     （在多少个不同日期出现过）；
  3. `check` 增加一条判定：**同一 root_cause 的 seen_days ≥ SEEN_PROMOTE_DAYS
     且该根因属于「argo 自己的问题」→ 非零退出**，并在报告里点名「这条该从
     错题本挪进硬规则了」。

`external_ranking`（活网排名漂移）被排除在升级判定之外：它不是 argo 的
问题，算成复发会制造长期噪音（2026-10-28 issue #35 的误报根因，见
scripts/ci_drift_gate.py 文件头）。

数据卫生：engines_used 含表外引擎名（夹具/拼写错）的记录不入账——账本只收
真实坏例，与 usage_log_clean 的隔离口径同源（engines.available_engines）。

用法：
  python3 scripts/badcase_ledger.py ingest            # 三源归一入账（幂等）
  python3 scripts/badcase_ledger.py list --kind query_error --limit 10
  python3 scripts/badcase_ledger.py stats             # 按 kind/引擎/根因聚合
  python3 scripts/badcase_ledger.py check --since 7d --max 50   # 发布门禁
  python3 scripts/badcase_ledger.py check --promote-days 3       # Seen N× 门
  python3 scripts/badcase_ledger.py lessons [--out LESSONS.md]    # 导出错题本
"""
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
from engines import available_engines  # noqa: E402
from usage_log import usage_log_dir  # noqa: E402

# 根因常量从 badcase_causes 取（词表单一真源），此处只做别名绑定，
# 让本模块的其余代码与测试仍写 ROOT_CAUSE_* 的等价形态。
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

_CANON = frozenset(available_engines())

# Seen N× 升级阈值：同一根因在多少个**不同日期**出现就该挪进硬规则。
# 3 是「事不过三」——一次是偶然，两次可能是巧合，三次是规律。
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

# 老库（2026-11-10 之前建的）没有 root_cause 列：补列而不是重建表——
# 账本里已有的坏例是历史证据，重建等于把它们丢掉。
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
    return con


# ── 根因判定 ────────────────────────────────────────────────────────────────
# 判据只用坏例自带的证据（kind / detail），不联网、不读别的库。
# 顺序即裁决：更具体的信号先于更泛的信号。query / engine 不参与文本匹配。

# detail 里的关键词 → 根因。顺序即裁决，先命中先算。
_DETAIL_RULES: tuple[tuple[str, str], ...] = (
    # 恢复链两种失败必须先分开（2026-12-04）：
    #   「无可用恢复策略」= 路由把查询送进了没有恢复手段的域（源/路由问题）；
    #   「所有恢复策略均无结果」= 有策略但都失败（恢复链问题）。
    # 混成一个根因会让前者每天触发 Seen N× 升级，把恢复链门禁变成常态红；
    # 本机 251/457 条未恢复记录全部是前者，其中无一条有 strategy。
    ("无可用恢复策略", ROOT_CAUSE_RECOVERY_NO_STRATEGY),
    # ── failure_kinds 词表（search_attribution 写入，当前日志的语义主来源）──
    # 顺序即优先级：先判更具体的类别，避免 "unknown" 这类泛词抢判。
    ("missing-key", ROOT_CAUSE_AUTH),        # 未配置密钥 → 认证类
    ("failure_kinds=auth", ROOT_CAUSE_AUTH),
    ("failure_kinds=quota", ROOT_CAUSE_QUOTA),
    ("failure_kinds=rate-limit", ROOT_CAUSE_RATE_LIMITED),
    ("failure_kinds=cooldown", ROOT_CAUSE_RATE_LIMITED),  # 冷却=限流的同族
    ("failure_kinds=bot-wall", ROOT_CAUSE_BLOCKED),
    ("failure_kinds=transient", ROOT_CAUSE_NETWORK),      # 瞬时故障=网络层
    ("failure_kinds=unknown", ROOT_CAUSE_UNKNOWN),
    # ── 文本错误信息（早期日志的 errors 是字符串列表时）──
    # 认证（401/login required/cookie）先于 blocked —— 带 auth 语义的 403
    # 不得被误判成被封锁，与 engine_failure 的裁决顺序一致。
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
    # 上游改版：404 / 结构失配 / 解析器过期
    ("404", ROOT_CAUSE_UPSTREAM),
    ("no longer match", ROOT_CAUSE_UPSTREAM),
    ("parse", ROOT_CAUSE_PARSE_EMPTY),
    ("schema", ROOT_CAUSE_PARSE_EMPTY),
    # 网络
    ("timeout", ROOT_CAUSE_NETWORK),
    ("timed out", ROOT_CAUSE_NETWORK),
    ("dns", ROOT_CAUSE_NETWORK),
    ("connection", ROOT_CAUSE_NETWORK),
    ("ssl", ROOT_CAUSE_NETWORK),
    # 源站拦截
    ("captcha", ROOT_CAUSE_BLOCKED),
    ("waf", ROOT_CAUSE_BLOCKED),
    ("anti-bot", ROOT_CAUSE_BLOCKED),
    ("blocked", ROOT_CAUSE_BLOCKED),
    ("403", ROOT_CAUSE_BLOCKED),
    ("451", ROOT_CAUSE_BLOCKED),
    # 依赖缺失
    ("not found: ", ROOT_CAUSE_ROUTE),  # command not found
    ("no such file", ROOT_CAUSE_ROUTE),
    ("command not found", ROOT_CAUSE_ROUTE),
    ("not installed", ROOT_CAUSE_ROUTE),
    ("missing dependency", ROOT_CAUSE_ROUTE),
)

# kind 兜底：detail 没给出线索时按坏例类型给一个粗分类。
_KIND_CAUSE: dict[str, str] = {
    "recovery": ROOT_CAUSE_RECOVERY,
    "breaker": ROOT_CAUSE_BREAKER,
    "empty_result": ROOT_CAUSE_PARSE_EMPTY,
}


def classify_root_cause(kind: str, detail: str, query: str = "",
                        engine: str = "") -> str:
    """按证据把一条坏例归到某个 root_cause（判不出返回 unattributed）。

    纯函数，不读 IO。返回值恒为 badcase_causes.ROOT_CAUSES 的成员。

    只对 ``detail`` 做关键词匹配。``query`` / ``engine`` 保留在签名里是为了
    调用方兼容，但**不参与匹配**：查询原文是用户任意文本，含 "timeout" /
    "connection" / "429" 这类词时会被误归为网络或限流（2026-11-30 梳理发现，
    对 678 条存量回放无变化，属防御性收口）；引擎名若要参与裁决，应走显式
    映射表而不是子串匹配。
    """
    text = str(detail or "").lower()
    for needle, cause in _DETAIL_RULES:
        if needle in text:
            return cause
    # 外部排名漂移：活网结果换血，不是 argo 的问题。放最后判——它的证据
    # （ranking/drift 字样）比前面几条泛，先判会误伤真正的上游改版。
    if "ranking drift" in text or "results drift" in text:
        return ROOT_CAUSE_EXTERNAL
    return _KIND_CAUSE.get(kind, ROOT_CAUSE_UNKNOWN)


# ── 三源读取 ────────────────────────────────────────────────────────────────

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
        used = [e for e in raw_used if e in _CANON]
        if not used and raw_used:
            continue  # 表外名占满 → 夹具行，不入账（口径同 usage_log_clean）
        raw_errors = r.get("errors")
        # 生产日志里 errors 有两种形态：字符串列表（早期）与 int 计数（现在
        # 主流）——后者不含错误文本，归因规则表匹配不到任何关键词，259 条坏例
        # 的 root_cause 全空（2026-11-11 实测）。真正的语义类别在 failure_kinds
        # 与 engine_errors（按引擎映射失败类别与紧凑细节）字段。
        raw_kinds = r.get("failure_kinds") or []
        kinds = [str(k) for k in raw_kinds if k] if isinstance(raw_kinds, list) else []
        raw_eng_errors = r.get("engine_errors")
        eng_errors = (
            {str(k): str(v) for k, v in raw_eng_errors.items() if k and v}
            if isinstance(raw_eng_errors, dict) else {}
        )
        # 调度跳过不是坏例（2026-12-02）：熔断冷却 / 缺密钥 / 预算跳过是调度层
        # 决定，引擎没被调用。新日志已把它们移到 engine_skips；这里再按同一
        # 口径清洗存量记录——否则历史 cooldown 噪音会被归成 rate_limited 根因。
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
        # 整数计数的 errors 不含文本：清洗后若已无任何真实失败信号，计数本身
        # 也不构成坏例证据（它数的就是那些调度跳过）。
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
            # 零结果且只有调度跳过：把「谁被跳过、为什么」写进 detail，
            # 归因层才能把「源被冷却/缺密钥导致零结果」与「真无召回」分开。
            skip_txt = ",".join(f"{k}={v[:40]}" for k, v in list(skips.items())[:3])
            out.append({"kind": "empty_result", "ts": r.get("ts", ""),
                        "query": r.get("query", ""),
                        "engine": ",".join(used[:3]),
                        "detail": f"count=0, mode={r.get('mode')}"
                                  + (f" | skipped: {skip_txt}" if skip_txt else "")})
    return out


# 调度层跳过的类别与明细前缀（与 search_attribution.split_called_and_skipped 同口径）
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
        # recovery.jsonl 每行都 triggered=True（恢复链一进入就置位），
        # 真正区分坏例的是 recovered：成功恢复不是坏例，旧口径把它一律记成
        # recovery_missed，138/323 次成功被记账，seen_days 因此虚高到 15 天。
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
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    for name, st in sorted(engines.items()):
        if st.get("state") == engine_states.BREAKER_CLOSED:
            continue
        out.append({"kind": "breaker", "ts": now, "query": "", "engine": name,
                    "detail": (f"state={st.get('state')} "
                               f"failures={st.get('failures')} "
                               f"opens={st.get('opens')}")})
    return out


def _breaker_fp_ts(ts: Any) -> str:
    """breaker 指纹的时间维度只到「日」——快照按天去重，不按秒。"""
    return str(ts or "")[:10]


def _fingerprint(kind: str, ts: Any, query: Any, engine: Any,
                 detail: Any) -> str:
    """坏例指纹：入账幂等的唯一键。

    入账（ingest）与存量指纹改写共用这一个函数——两处各写一遍是「同一行
    两个指纹」的根源，会让去重与插入互相抵消、条数稳定但每轮都在增删。
    """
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
        # 清理历史误入账的 recovered=True 行（口径修复前的遗留脏数据）
        con.execute(
            "DELETE FROM badcases WHERE kind = 'recovery' AND detail LIKE '%recovered=True%'"
        )
        # 存量口径修复（2026-12-04，幂等）：
        # ① 「无可用恢复策略」历史行原归 recovery_missed，与「策略全失败」
        #    混在一起，每天触发 Seen N×；按新词表回填一次。
        # ② breaker 是快照而非事件，旧指纹含秒级 ts，每读一次账本就重复入账
        #    （本机 7 天 236 行折叠后只有 60 条）。按 (引擎, 详情, 日) 保留
        #    最早一条，历史证据不丢、噪音清掉。
        con.execute(
            "UPDATE badcases SET root_cause = ?"
            " WHERE kind = 'recovery' AND detail LIKE 'level=None strategy=None%'"
            "   AND root_cause != ?",
            (ROOT_CAUSE_RECOVERY_NO_STRATEGY, ROOT_CAUSE_RECOVERY_NO_STRATEGY),
        )
        con.execute(
            "DELETE FROM badcases WHERE kind = 'breaker' AND id NOT IN ("
            " SELECT MIN(id) FROM badcases WHERE kind = 'breaker'"
            " GROUP BY engine, detail, substr(ts, 1, 10))"
        )
        # ③ 折叠完再把留下的行指纹改写成日精度：否则它们仍带旧的秒精度指纹，
        #    每轮都会「插入一条新指纹 → 下一轮去重删掉」，条数稳定但 added
        #    永远非零（实测每轮 12~13 条），并掩盖真正的增量。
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
            # breaker 是**快照**不是事件：同一引擎同一天同一状态只算一条。
            # ts 精确到秒，旧实现每次读账本都重新入账一遍（本机 7 天 236 行
            # 折叠后只有 60 条），量门与 Seen N× 因此常年红。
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


# ── 时间解析 ────────────────────────────────────────────────────────────────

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
    """7d / 24h / 2026-10-01 → datetime（本地时区）。"""
    since = since.strip().lower()
    now = datetime.now().astimezone()
    if since.endswith("d") and since[:-1].isdigit():
        return now - timedelta(days=int(since[:-1]))
    if since.endswith("h") and since[:-1].isdigit():
        return now - timedelta(hours=int(since[:-1]))
    return datetime.fromisoformat(since).astimezone()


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


# ── Seen N× 聚合 ────────────────────────────────────────────────────────────

def root_cause_stats(*, since: datetime | None = None,
                     exclude_kinds: Iterable[str] = ()) -> list[dict[str, Any]]:
    """按 root_cause 聚合：出现次数、涉及引擎数、**不同日期数**、首末日期。

    `seen_days` 是升级判定的依据：同一条教训在 3 个不同日子的复盘里都出现，
    就该从错题本挪进硬规则。跨天的重复才是真正的「复发」，同一天内的 10 条
    只是同一件事的余波。

    参数只服务升级判定（`promotion_candidates`），`stats` / `lessons` 仍取
    全量：错题本要看完整历史，门禁只看本窗口（否则历史里凑够 3 天就永远红）。
    """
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
    """seen_days ≥ 阈值、且该根因能被「转正成硬规则」的候选。

    三条口径，各自对应一类误报：
      - 只认 CODE_DEFECT_ROOT_CAUSES：源端网络/配额/限流、活网漂移与
        「无恢复策略可走」都不是能靠补测试或 lint 修掉的东西；
      - 不含 breaker：那是**状态**不是事件。「引擎 open 了 3 天」是同一个故障
        持续 3 天，不是复发 3 次；引擎该不该降级由 `propose` 按引擎给建议；
      - 与量门同一个窗口：此前复发在**全历史**上判，历史里凑够 3 天就永久红，
        `--since 7d` 永远不可能绿。
    """
    out = []
    for a in root_cause_stats(since=since, exclude_kinds=("breaker",)):
        if a["root_cause"] not in CODE_DEFECT_ROOT_CAUSES:
            continue
        if a["seen_days"] >= promote_days:
            out.append(a)
    return out


# ── 门禁 ────────────────────────────────────────────────────────────────────

def check(since: str, max_new: int,
          promote_days: int = SEEN_PROMOTE_DAYS) -> dict:
    """发布门：条数门 + 复发门，两条独立判定，任不过即非零退出。

    条数门数的是「**可行动事件**」：排除 breaker 快照（引擎状态，不是事件）与
    源端噪音（network / quota / rate_limited / unattributed，口径见
    badcase_causes 的 CODE_DEFECT_ROOT_CAUSES）。此前它数全部行，于是「19 个
    引擎处于 open」这一件事实按秒重复计入、量门永久红——永久红等于没有门禁。

    被排除的量不藏：``breaker_snapshots`` / ``noise_badcases`` 分开报，
    分诊时照样看得见。
    """
    window_start = _parse_since(since)
    all_rows = _fetch(None, window_start, limit=10_000)
    breaker_rows = [r for r in all_rows if r["kind"] == "breaker"]
    event_rows = [r for r in all_rows if r["kind"] != "breaker"]
    actionable = [r for r in event_rows
                  if r["root_cause"] in CODE_DEFECT_ROOT_CAUSES]
    volume_ok = len(actionable) <= max_new
    candidates = promotion_candidates(promote_days, since=window_start)
    # 复发判定与条数判定是两条独立的门：条数门拦「量」，复发门拦「同一类问题
    # 反复出现」。任一不过即非零退出，但报告里分开列，避免混淆根因。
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
            "AND detail LIKE 'level=None strategy=None%'"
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


# ── LESSONS.md 导出 ─────────────────────────────────────────────────────────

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
    """用户查询词掩码——账本唯一含隐私的字段。

    为什么需要：账本存的是「统计」不是「内容」（无正文/结果/URL/凭据），
    归因所需的证据（failure_kinds + engine）天然不含敏感信息。唯一例外是
    `query`——它是用户真实搜索意图，实测样例有「不烧心盒饭 梗 起源 抖音
    博主」「2026年10月 指数成分股调整 沪深300 调入调出名单」这类。

    `list` 出口会把 query 原文打进终端/管道，`lessons --out` 若被提交进仓
    或分享，查询词就外泄了。掩码保留前 4 字与长度感，仍能看出「这条坏例
    长什么样」，但还原不出原词。

    归因不需要 query 全文（failure_kinds + engine 已足够判定根因），故掩码
    不影响机制有效性。stats/check/lessons 三个出口本就只用聚合统计、不含
    query，无需处理。
    """
    q = (query or "").strip()
    if not q:
        return ""
    if len(q) <= 4:
        return q[0] + "…"
    return q[:4] + f"…（{len(q)} 字）"


# 宽口径吞异常棘轮基线的单真源：tests/test_silent_catch_gate.py 消费同一
# 常量做门禁断言，overview 输出同一常量做系统概览——同一数字只写一处
# （首版 overview 手抄 187，棘轮每下调一格就会漂移一次，评审 2026-11-12
# 修正）。窄化一处存量就下调一格。2026-11-13 证据管线收口 24 处
# （fetch_v3 11 + search_rank 5 + search_output 4 + source_selection 4 + semantic_evidence 2），
# 余量集中在 cache/sqlite 读写点（OperationalError 不在词汇表）。
BROAD_SILENT_CATCH_BASELINE = 160


def overview() -> dict[str, Any]:
    """汇总四大系统台账（坏例、休眠源、技术债棘轮、存根日落）全局概览。

    每一路都取真源：坏例读 <state>/badcase.db（SQLite），休眠走
    dormant_ledger.dormant_engines() 派生计算（休眠没有 json 真源——首版
    读 data/dormant_ledger.json 是读一个不存在的文件再静默当 0，评审
    2026-11-12 修正），棘轮基线 import 上方单真源常量，存根扫 scripts 的
    __sunset_version__ 声明。任何一路取不到都显式标 error，不静默降级成
    假 0——概览的职责是让系统状态可见，包括「取不到状态」本身。
    """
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
    """将坏例账本转化为可审阅的自动降级/治理提案（只读，不自动改配置）。

    聚焦「仍在自动路由池（非 explicit_only）且跨多日高频失败」的单引擎：
      - unattributed 占比最高 → fix_attribution（补齐异常归因）
      - quota_exhausted / rate_limited / auth_expired → demote_to_explicit_only
      - 其余持续网络/故障 → review_or_demote
    """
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
        # 读命令先自动入账（2026-12-02）：账本此前只靠手动 ingest，本机实测
        # 8 天 / 24 笔提交零入账，「同一根因 3 天复发即升级硬规则」的闸门
        # 整体停摆。读之前顺手把新日志吃进来，失败不拦读（账本仍是旧快照）。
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
        report = check(args.since, args.max, args.promote_days)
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
