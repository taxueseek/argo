#!/usr/bin/env python3
"""badcase_causes.py — 坏例根因词表（第 27 台状态机，单一真源）。"""
from __future__ import annotations
ROOT_CAUSE_ROUTE = "route_misdispatch"        # 路由选错源（域/语言/引擎组合）
ROOT_CAUSE_PARSE_EMPTY = "parse_empty"        # 解析层零交付（空结果/字段缺失）
ROOT_CAUSE_AUTH = "auth_expired"              # 认证/授权失效
ROOT_CAUSE_QUOTA = "quota_exhausted"          # 配额耗尽
ROOT_CAUSE_RATE_LIMITED = "rate_limited"      # 限流
ROOT_CAUSE_BLOCKED = "source_blocked"         # 源站拦截（反爬/TLS/WAF）
ROOT_CAUSE_UPSTREAM = "upstream_change"       # 上游改版（404/结构失配）
ROOT_CAUSE_NETWORK = "network"                # 网络层（超时/DNS/重置）
ROOT_CAUSE_RECOVERY = "recovery_missed"       # 恢复链未兜住（有策略但全失败）
ROOT_CAUSE_RECOVERY_NO_STRATEGY = "recovery_no_strategy"  # 没有可用的恢复策略
ROOT_CAUSE_BREAKER = "engine_disabled"        # 引擎被停用（opens 达阈值）
ROOT_CAUSE_EXTERNAL = "external_ranking"      # 外部排名漂移（非本项目问题）
ROOT_CAUSE_UNKNOWN = "unattributed"           # 未归因（证据不足，不硬猜）
ROOT_CAUSES = frozenset({ROOT_CAUSE_ROUTE, ROOT_CAUSE_PARSE_EMPTY, ROOT_CAUSE_AUTH, ROOT_CAUSE_QUOTA, ROOT_CAUSE_RATE_LIMITED, ROOT_CAUSE_BLOCKED, ROOT_CAUSE_UPSTREAM, ROOT_CAUSE_NETWORK, ROOT_CAUSE_RECOVERY, ROOT_CAUSE_RECOVERY_NO_STRATEGY, ROOT_CAUSE_BREAKER, ROOT_CAUSE_EXTERNAL, ROOT_CAUSE_UNKNOWN})
OWN_ROOT_CAUSES = frozenset(ROOT_CAUSES - {ROOT_CAUSE_EXTERNAL})
CODE_DEFECT_ROOT_CAUSES = frozenset({ROOT_CAUSE_ROUTE, ROOT_CAUSE_PARSE_EMPTY, ROOT_CAUSE_AUTH, ROOT_CAUSE_BLOCKED, ROOT_CAUSE_UPSTREAM, ROOT_CAUSE_RECOVERY, ROOT_CAUSE_BREAKER})
ENVIRONMENT_ROOT_CAUSES = frozenset(ROOT_CAUSES - CODE_DEFECT_ROOT_CAUSES)
def register() -> None:
    """把 root_cause 登记进 engine_states 的状态机注册表（幂等）。"""
    import engine_states
    if "root_cause" in engine_states.list_state_machines(): return
    engine_states.register_state_machine("root_cause", states=ROOT_CAUSES, description="坏例根因：route_misdispatch / parse_empty / auth_expired / " "quota_exhausted / rate_limited / source_blocked / " "upstream_change / network / recovery_missed / " "recovery_no_strategy / engine_disabled / " "external_ranking / unattributed")
register()
