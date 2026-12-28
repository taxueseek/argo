#!/usr/bin/env python3
"""engine_states.py — 引擎状态词表（单一真源）。"""
from __future__ import annotations
BREAKER_CLOSED = "closed"
BREAKER_OPEN = "open"
BREAKER_HALF_OPEN = "half_open"
BREAKER_DISABLED = "disabled"
BREAKER_STATES = frozenset({BREAKER_CLOSED, BREAKER_OPEN, BREAKER_HALF_OPEN, BREAKER_DISABLED})
BREAKER_ROUTABLE_STATES = frozenset({BREAKER_CLOSED, BREAKER_HALF_OPEN})
def is_breaker_routable(state: str) -> bool:
    """该熔断状态是否允许调用（不含冷却期等动态条件）。"""
    return state in BREAKER_ROUTABLE_STATES
CONFIG_ENABLED = "enabled"
CONFIG_DISABLED = "disabled"
ENGINE_STATUS_READY = "ready"
ENGINE_STATUS_UNKNOWN = "unknown"
ENGINE_STATUS_DISABLED = "disabled"
ENGINE_STATUS_ENV_FILTERED = "env_filtered"
ENGINE_STATUS_MISSING_KEY = "missing_key"
ENGINE_STATUS_MISSING_DEP = "missing_dep"
ENGINE_STATUS_QUOTA_EXHAUSTED = "quota_exhausted"
ENGINE_STATUS_BLOCKED = "blocked"
ENGINE_STATUS_ADMITTED = "admitted"
ENGINE_DETAIL_STATUSES = frozenset({ENGINE_STATUS_READY, ENGINE_STATUS_UNKNOWN, ENGINE_STATUS_DISABLED, ENGINE_STATUS_ENV_FILTERED, ENGINE_STATUS_MISSING_KEY, ENGINE_STATUS_MISSING_DEP, ENGINE_STATUS_QUOTA_EXHAUSTED, ENGINE_STATUS_BLOCKED, ENGINE_STATUS_ADMITTED})
ENGINE_BLOCK_DISABLED = "disabled"
ENGINE_BLOCK_MISSING_ENV = "missing_env"
ENGINE_BLOCK_MISSING_DEPS = "missing_deps"
ENGINE_BLOCK_QUOTA_EXHAUSTED = "quota_exhausted"
ENGINE_BLOCK_NOT_ROUTABLE = "not_routable"
ENGINE_BLOCK_REASONS = frozenset({ENGINE_BLOCK_DISABLED, ENGINE_BLOCK_MISSING_ENV, ENGINE_BLOCK_MISSING_DEPS, ENGINE_BLOCK_QUOTA_EXHAUSTED, ENGINE_BLOCK_NOT_ROUTABLE})
ENV_ALLOWED = "allowed"
ENV_FILTERED = "env_filtered"
ADMISSION_ADMITTED = "admitted"
ADMISSION_BLOCKED = "blocked"
ADMISSION_UNVERIFIED = "unverified"  # 未做准入验证（兼容旧引擎）
HEALTH_AUTH_DOWN = "auth_down"          # 结构性失败（auth/quota）已停用
HEALTH_SUSPECT = "suspect"              # 空结果基线破位（疑似失效）
HEALTH_AUTO_DISABLED = "auto_disabled"  # 连续失败自动禁用
HEALTH_FLAPPING = "flapping"            # 处于 open 冷却
HEALTH_WATCH = "watch"                  # 近期有失败但未熔断
HEALTH_UNKNOWN = "unknown"              # 无证据（低流量或一直健康）
HEALTH_VERDICTS = frozenset({HEALTH_AUTH_DOWN, HEALTH_SUSPECT, HEALTH_AUTO_DISABLED, HEALTH_FLAPPING, HEALTH_WATCH, HEALTH_UNKNOWN})
HEALTH_SEVERITY_ORDER = (HEALTH_AUTH_DOWN, HEALTH_SUSPECT, HEALTH_AUTO_DISABLED, HEALTH_FLAPPING, HEALTH_WATCH)
def health_severity_index(verdict: str) -> int:
    """verdict 的严重度序号（越小越严重）；未知 verdict 排末尾。"""
    try:
        return HEALTH_SEVERITY_ORDER.index(verdict)
    except ValueError:
        return len(HEALTH_SEVERITY_ORDER)
OUTCOME_OK = "ok"
OUTCOME_OK_CACHED = "ok-cached"
OUTCOME_PARTIAL = "partial"
OUTCOME_NO_RESULTS = "no-results"
OUTCOME_TIMEOUT = "timeout"
OUTCOME_ERROR = "error"
OUTCOME_AUTH_FAILED = "auth-failed"
OUTCOME_QUOTA_EXHAUSTED = "quota-exhausted"
OUTCOME_RATE_LIMITED = "rate-limited"
OUTCOME_BLOCKED = "blocked"
OUTCOME_SKIPPED_PREFIX = "skipped-"
OUTCOME_SKIPPED_MISSING_ENV = "skipped-missing-env"
OUTCOME_SKIPPED_QUOTA = "skipped-quota-exhausted"
OUTCOME_SKIPPED_CIRCUIT_OPEN = "skipped-circuit-open"
OUTCOME_SKIPPED_BUDGET = "skipped-budget"
OUTCOME_SKIPPED_POLICY = "skipped-policy"
OUTCOME_CANCELLED = "cancelled"
CONTRIBUTING_OUTCOMES = frozenset({OUTCOME_OK, OUTCOME_OK_CACHED, OUTCOME_PARTIAL})
BREAKER_KIND_EMPTY = "empty"
BREAKER_KIND_TIMEOUT = "timeout"
BREAKER_KIND_BLOCKED = "blocked"
BREAKER_KIND_RATE_LIMITED = "rate-limited"
BREAKER_KIND_ERROR = "error"
NON_DRIVING_BREAKER_KINDS = frozenset({BREAKER_KIND_EMPTY, BREAKER_KIND_BLOCKED, BREAKER_KIND_RATE_LIMITED})
OUTCOME_TO_BREAKER_KIND = {OUTCOME_NO_RESULTS: BREAKER_KIND_EMPTY, OUTCOME_TIMEOUT: BREAKER_KIND_TIMEOUT, OUTCOME_BLOCKED: BREAKER_KIND_BLOCKED, OUTCOME_RATE_LIMITED: BREAKER_KIND_RATE_LIMITED, OUTCOME_AUTH_FAILED: BREAKER_KIND_ERROR, OUTCOME_QUOTA_EXHAUSTED: BREAKER_KIND_ERROR, OUTCOME_ERROR: BREAKER_KIND_ERROR}
OUTCOME_NO_RESULTS_CACHED = "no-results-cached"
FAILURE_DEPENDENCY = "dependency"
FAILURE_AUTH = "auth"
FAILURE_RATE_LIMITED = "rate_limited"
FAILURE_QUOTA_EXHAUSTED = "quota_exhausted"
FAILURE_BLOCKED = "blocked"
FAILURE_UPSTREAM = "upstream"
FAILURE_NETWORK = "network"
FAILURE_QUERY_LIMIT = "query_limit"
FAILURE_LOCAL_BUDGET = "local_budget"
FAILURE_UNKNOWN = "unknown"
FAILURE_CATEGORIES = frozenset({FAILURE_DEPENDENCY, FAILURE_AUTH, FAILURE_RATE_LIMITED, FAILURE_QUOTA_EXHAUSTED, FAILURE_BLOCKED, FAILURE_UPSTREAM, FAILURE_NETWORK, FAILURE_QUERY_LIMIT, FAILURE_LOCAL_BUDGET, FAILURE_UNKNOWN})
CATEGORY_TO_OUTCOME = {FAILURE_AUTH: OUTCOME_AUTH_FAILED, FAILURE_RATE_LIMITED: OUTCOME_RATE_LIMITED, FAILURE_QUOTA_EXHAUSTED: OUTCOME_QUOTA_EXHAUSTED, FAILURE_BLOCKED: OUTCOME_BLOCKED, FAILURE_DEPENDENCY: OUTCOME_ERROR, FAILURE_UPSTREAM: OUTCOME_ERROR, FAILURE_NETWORK: OUTCOME_ERROR, FAILURE_UNKNOWN: OUTCOME_ERROR}
RETRYABLE = "retryable"
NON_RETRYABLE = "non_retryable"
NON_RETRYABLE_OUTCOMES = frozenset({OUTCOME_QUOTA_EXHAUSTED, OUTCOME_AUTH_FAILED, OUTCOME_BLOCKED})
FETCH_HTTP_MD = "http_md"              # HTTP + 内容协商拿到 Markdown
FETCH_HTTP = "http"                    # 普通 HTTP
FETCH_TLS = "tls"                      # TLS 指纹（curl_cffi）
FETCH_JINA = "jina"                    # jina/Parallel 免费云渲染
FETCH_WAYBACK = "wayback"              # Wayback 快照回退
FETCH_BROWSER = "browser"              # 反检测浏览器
FETCH_CHROME_CDP = "chrome_cdp"        # Chrome CDP 通道
FETCH_EGO = "ego"                      # ego-browser 任务空间通道（ARGO_FETCH_BROWSER=ego 时启用）
FETCH_BLOOD = "blood"                  # Blood Browser 轻量只读通道（ARGO_FETCH_BROWSER=blood 时启用，无登录态）
FETCH_PARALLEL_MCP = "parallel_mcp"    # Parallel MCP 渲染
FETCH_JSRUN_CHALLENGE = "jsrun_challenge"  # js-run 算车道跑挑战
FETCH_SOGOU_FALLBACK = "sogou_fallback"    # 搜狗微信兜底
FETCH_WECHAT = "wechat:"               # 公众号前置分支（带冒号，拼子方法名）
FETCH_WECHAT_FAILED = "wechat_failed"  # 公众号分支失败
FETCH_FULLTEXT = "fulltext"            # 从本地 fulltext 存档读全文
FETCH_X_ARTICLE = "x_article"          # X 文章打包
FETCH_BLOCKED = "blocked"              # SSRF/安全拦截
FETCH_PDF_FAILED = "pdf_failed"        # PDF 专用提取失败（含解析依赖缺失）
FETCH_METHODS = frozenset({FETCH_HTTP_MD, FETCH_HTTP, FETCH_TLS, FETCH_JINA, FETCH_WAYBACK, FETCH_BROWSER, FETCH_CHROME_CDP, FETCH_PARALLEL_MCP, FETCH_JSRUN_CHALLENGE, FETCH_SOGOU_FALLBACK, FETCH_WECHAT, FETCH_WECHAT_FAILED, FETCH_FULLTEXT, FETCH_X_ARTICLE, FETCH_BLOCKED})
FETCH_HTTP_MOBILE = "http_mobile"
FETCH_TLS_SPOOF = "tls_spoof"
FETCH_JINA_READER = "jina_reader"
FETCH_MD_VARIANT = "md_variant"
FETCH_LLMS_TXT = "llms_txt"
FETCH_TINYFISH = "tinyfish"
FETCH_CRAWL4AI = "crawl4ai"            # Crawl4AI 云渲染（api.crawl4ai.com）
FETCH_CONTEXTDEV = "contextdev"        # Context.dev 云端抓取（api.context.dev，免 Key 可用）
FETCH_KEENABLE = "keenable"            # Keenable 云端抓取（api.keenable.ai/v1/fetch，有 Key 走配额，无 Key 走 /public）
FETCH_FIRECRAWL_SCRAPE = "firecrawl_scrape"  # Firecrawl /v2/scrape 云端抓取（有 Key 走配额，无 Key 走免费层）
FETCH_PARALLEL = "parallel"
FETCH_ROBOTS_BLOCKED = "robots_blocked"
FETCH_HTTP_DIRECT = "http_direct"
FETCH_FULL = "full"
FETCH_METHODS_ALL = FETCH_METHODS | frozenset({FETCH_HTTP_MOBILE, FETCH_TLS_SPOOF, FETCH_JINA_READER, FETCH_MD_VARIANT, FETCH_LLMS_TXT, FETCH_TINYFISH, FETCH_CRAWL4AI, FETCH_CONTEXTDEV, FETCH_KEENABLE, FETCH_FIRECRAWL_SCRAPE, FETCH_PARALLEL, FETCH_ROBOTS_BLOCKED, FETCH_HTTP_DIRECT, FETCH_FULL, FETCH_PDF_FAILED, FETCH_EGO, FETCH_BLOOD})
MARKDOWN_FETCH_METHODS = frozenset({FETCH_HTTP_MD, FETCH_JINA, FETCH_PARALLEL_MCP, FETCH_MD_VARIANT, FETCH_LLMS_TXT, FETCH_JINA_READER, FETCH_PARALLEL, FETCH_TINYFISH, FETCH_CRAWL4AI, FETCH_CONTEXTDEV, FETCH_KEENABLE, FETCH_FIRECRAWL_SCRAPE, FETCH_BLOOD})
DEGRADED_FETCH_METHODS = frozenset({FETCH_JINA, FETCH_WAYBACK, FETCH_BROWSER, FETCH_CHROME_CDP, FETCH_EGO, FETCH_BLOOD, FETCH_PARALLEL_MCP, FETCH_SOGOU_FALLBACK, FETCH_FULLTEXT, FETCH_TLS, FETCH_TLS_SPOOF, FETCH_HTTP_MOBILE, FETCH_JINA_READER, FETCH_MD_VARIANT, FETCH_LLMS_TXT, FETCH_TINYFISH, FETCH_CRAWL4AI, FETCH_CONTEXTDEV, FETCH_KEENABLE, FETCH_FIRECRAWL_SCRAPE, FETCH_PARALLEL})
def is_degraded_fetch_method(method: str) -> bool:
    """该 fetch_method 是否为降级路径（非首级 HTTP）。"""
    return method in DEGRADED_FETCH_METHODS
DAEMON_RUNNING = "running"
DAEMON_STOPPED = "stopped"
DAEMON_IDLE = "idle"
DAEMON_BUSY = "busy"
DAEMON_STATES = frozenset({DAEMON_RUNNING, DAEMON_STOPPED, DAEMON_IDLE, DAEMON_BUSY})
PLUGIN_READY = "ready"
PLUGIN_LOADING = "loading"
PLUGIN_UNAVAILABLE = "unavailable"
PLUGIN_STATES = frozenset({PLUGIN_READY, PLUGIN_LOADING, PLUGIN_UNAVAILABLE})
RERANK_OK = "ok"
RERANK_FALLBACK = "fallback"
RERANK_SKIPPED_NO_KEY = "skipped_no_key"
RERANK_SKIPPED_SHORT = "skipped_short"
RERANK_SKIPPED_FAST = "skipped_fast"
RERANK_SKIPPED_CIRCUIT_OPEN = "skipped_circuit_open"
RERANK_SKIPPED_QUOTA = "skipped_quota"
RERANK_SKIPPED_CACHE = "skipped_cache"
RERANK_STATUSES = frozenset({RERANK_OK, RERANK_FALLBACK, RERANK_SKIPPED_NO_KEY, RERANK_SKIPPED_SHORT, RERANK_SKIPPED_FAST, RERANK_SKIPPED_CIRCUIT_OPEN, RERANK_SKIPPED_QUOTA, RERANK_SKIPPED_CACHE})
RERANK_DEGRADED_STATUSES = RERANK_STATUSES - {RERANK_OK}
PLAN_READY = "ready"
PLAN_HANDOFF_REQUIRED = "handoff_required"
PLAN_NEEDS_AUTHORIZATION = "needs_authorization"
PLAN_STATUSES = frozenset({PLAN_READY, PLAN_HANDOFF_REQUIRED, PLAN_NEEDS_AUTHORIZATION})
PROBE_UNSUPPORTED = "unsupported"
PROBE_NEEDS_AUTH = "needs_auth"
PROBE_ALREADY_HAVE = "already_have"
PROBE_NOT_FOUND = "not_found"
PROBE_UNKNOWN = "unknown"
PROBE_ITEM_STATES = frozenset({PROBE_UNSUPPORTED, PROBE_NEEDS_AUTH, PROBE_ALREADY_HAVE, PROBE_NOT_FOUND, PROBE_UNKNOWN})
PROBE_GO = "go"
PROBE_GO_WITH_SKIPS = "go_with_skips"
PROBE_STOP = "stop"
PROBE_VERDICTS = frozenset({PROBE_GO, PROBE_GO_WITH_SKIPS, PROBE_STOP})
NUMERIC_CONFIRMED = "confirmed"
NUMERIC_PARTIAL = "partial"
NUMERIC_MISSING = "missing"
NUMERIC_UNFETCHABLE = "unfetchable"
NUMERIC_VERDICTS = frozenset({NUMERIC_CONFIRMED, NUMERIC_PARTIAL, NUMERIC_MISSING, NUMERIC_UNFETCHABLE})
NUMERIC_PENALIZED = frozenset({NUMERIC_MISSING, NUMERIC_PARTIAL})
# 书目核验四态（方案甲）：期望字段 vs 权威记录比对结论；与正文抓取验证不同名义
CITATION_VERIFIED = "verified"
CITATION_MISMATCH = "mismatch"
CITATION_NOT_FOUND = "not_found"
CITATION_MANUAL_NEEDED = "manual_needed"
CITATION_VERDICTS = frozenset({CITATION_VERIFIED, CITATION_MISMATCH, CITATION_NOT_FOUND, CITATION_MANUAL_NEEDED})
CITATION_FIELD_MATCH = "match"
CITATION_FIELD_MISSING = "missing"
CITATION_FIELD_UNCHECKABLE = "uncheckable"
CITATION_FIELD_STATES = frozenset({CITATION_FIELD_MATCH, "mismatch", CITATION_FIELD_MISSING, CITATION_FIELD_UNCHECKABLE})
COVERAGE_COVERED = "COVERED"
COVERAGE_PARTIAL = "PARTIAL"
COVERAGE_NOT_COVERED = "NOT_COVERED"
COVERAGE_STATUSES = frozenset({COVERAGE_COVERED, COVERAGE_PARTIAL, COVERAGE_NOT_COVERED})
# 覆盖**原因码**（2026-12-22）：三态 status 说不出「为什么没覆盖」，而两种
# NOT_COVERED 的后续动作相反（无结果要换源扩查询，无一手要 --verify 抓原文）。
# status × reason_code 构成 MECE 二分：
#   COVERED      ← TWO_PLUS_PRIMARY
#   PARTIAL      ← SINGLE_PRIMARY
#   NOT_COVERED  ← NO_RESULTS | NO_PRIMARY
COVERAGE_REASON_NO_RESULTS = "no_results"
COVERAGE_REASON_NO_PRIMARY = "no_primary"
COVERAGE_REASON_SINGLE_PRIMARY = "single_primary"
COVERAGE_REASON_TWO_PLUS_PRIMARY = "two_plus_primary"
COVERAGE_REASONS = frozenset({
    COVERAGE_REASON_NO_RESULTS,
    COVERAGE_REASON_NO_PRIMARY,
    COVERAGE_REASON_SINGLE_PRIMARY,
    COVERAGE_REASON_TWO_PLUS_PRIMARY,
})
# 覆盖状态 → 唯一允许的原因码（机械对拍用：改 status 判定不改原因码即红）
COVERAGE_STATUS_TO_REASON = {
    COVERAGE_COVERED: COVERAGE_REASON_TWO_PLUS_PRIMARY,
    COVERAGE_PARTIAL: COVERAGE_REASON_SINGLE_PRIMARY,
    COVERAGE_NOT_COVERED: COVERAGE_REASON_NO_PRIMARY,
}
CACHE_LEVEL_L1 = "L1"
CACHE_LEVEL_L2 = "L2"
CACHE_LEVEL_UNKNOWN = "L?"
CACHE_LEVELS = frozenset({CACHE_LEVEL_L1, CACHE_LEVEL_L2, CACHE_LEVEL_UNKNOWN})
VERIFICATION_CANDIDATE = "candidate"
VERIFICATION_OPENED = "opened"
VERIFICATION_STATUSES = frozenset({VERIFICATION_CANDIDATE, VERIFICATION_OPENED})
WATCH_CHANGE_NONE = "none"
WATCH_CHANGE_NOISE = "noise"
WATCH_CHANGE_SUBSTANTIVE = "substantive"
WATCH_CHANGE_UNKNOWN = "unknown"
WATCH_CHANGE_TYPES = frozenset({WATCH_CHANGE_NONE, WATCH_CHANGE_NOISE, WATCH_CHANGE_SUBSTANTIVE, WATCH_CHANGE_UNKNOWN})
ENVELOPE_ROUTE_COMPLETED = "completed"
ENVELOPE_ROUTE_PARTIAL = "partial"
ENVELOPE_ROUTE_STATUSES = frozenset({ENVELOPE_ROUTE_COMPLETED, ENVELOPE_ROUTE_PARTIAL})
RECOVERY_LEVEL_L0 = "L0"
RECOVERY_LEVEL_L1 = "L1"
RECOVERY_LEVEL_L2 = "L2"
RECOVERY_LEVEL_L3 = "L3"
RECOVERY_LEVEL_L4 = "L4"
RECOVERY_LEVELS = frozenset({RECOVERY_LEVEL_L0, RECOVERY_LEVEL_L1, RECOVERY_LEVEL_L2, RECOVERY_LEVEL_L3, RECOVERY_LEVEL_L4})
RECOVERY_LEVEL_TIER = {RECOVERY_LEVEL_L0: -1, RECOVERY_LEVEL_L1: 0, RECOVERY_LEVEL_L2: 1, RECOVERY_LEVEL_L3: 2, RECOVERY_LEVEL_L4: 3}
RECOVERY_FAST_LEVELS = frozenset({RECOVERY_LEVEL_L1, RECOVERY_LEVEL_L3})
def recovery_level_tier(level: str) -> int | None:
    """等级的成本序号；未登记值返回 None（调用方据此 fail-closed，勿回退最高档）。"""
    return RECOVERY_LEVEL_TIER.get(level)
CONCLUSION_CAP_LOW = "low"
CONCLUSION_CAP_MEDIUM = "medium"
CONCLUSION_CAP_HIGH = "high"
CONCLUSION_CAP_STATUSES = frozenset({CONCLUSION_CAP_LOW, CONCLUSION_CAP_MEDIUM, CONCLUSION_CAP_HIGH})
VALIDATION_STATUS_PASS = "pass"
VALIDATION_STATUS_FAIL = "fail"
VALIDATION_STATUS_SKIPPED = "skipped"
VALIDATION_STATUS_ERROR = "error"
VALIDATION_STATUSES = frozenset({VALIDATION_STATUS_PASS, VALIDATION_STATUS_FAIL, VALIDATION_STATUS_SKIPPED, VALIDATION_STATUS_ERROR})
VALIDATION_STAGE_HEALTH = "health"
VALIDATION_STAGE_QUALITY = "quality"
VALIDATION_STAGE_CONTRACT = "contract"
VALIDATION_STAGES = frozenset({VALIDATION_STAGE_CONTRACT, VALIDATION_STAGE_HEALTH, VALIDATION_STAGE_QUALITY})
ADMISSION_REASON_VALIDATION_FAILED = "validation_failed"
ADMISSION_REASON_HEALTH_FAILED = "health_failed"
ADMISSION_REASON_NONE = ""
STATE_REGISTRY: dict[str, dict] = {}
class UnknownStateMachineError(ValueError):
    """请求未注册的状态机时抛出（fail-closed，不返回空集）。"""
def register_state_machine(name: str, states: frozenset | set, routable: frozenset | set | None = None, cost_order: dict | None = None, description: str = "") -> None:
    """注册一台状态机。"""
    if name in STATE_REGISTRY: raise ValueError(f"状态机 '{name}' 已注册，重复注册请检查是否同名异义")
    STATE_REGISTRY[name] = {"states": frozenset(states), "routable": frozenset(routable if routable is not None else states), "cost_order": dict(cost_order or {}), "description": description}
def get_states(name: str) -> frozenset:
    """取某台状态机的全部合法状态值（未注册直接报错）。"""
    entry = STATE_REGISTRY.get(name)
    if entry is None: raise UnknownStateMachineError(f"未知状态机 '{name}'，已注册: {sorted(STATE_REGISTRY)}")
    return entry["states"]
def get_routable(name: str) -> frozenset:
    """取某台状态机允许被路由的状态子集。"""
    entry = STATE_REGISTRY.get(name)
    if entry is None: raise UnknownStateMachineError(f"未知状态机 '{name}'，已注册: {sorted(STATE_REGISTRY)}")
    return entry["routable"]
def get_cost_order(name: str) -> dict:
    """取某台状态机的成本序（未注册直接报错）。"""
    entry = STATE_REGISTRY.get(name)
    if entry is None: raise UnknownStateMachineError(f"未知状态机 '{name}'，已注册: {sorted(STATE_REGISTRY)}")
    return entry["cost_order"]
def list_state_machines() -> dict[str, str]:
    """列出全部已注册状态机（name -> description）。"""
    return {name: entry["description"] for name, entry in STATE_REGISTRY.items()}
register_state_machine("breaker", states=BREAKER_STATES, routable=BREAKER_ROUTABLE_STATES, description="熔断器状态：closed → open → half_open → disabled")
register_state_machine("config", states=frozenset({CONFIG_ENABLED, CONFIG_DISABLED}), description="引擎配置声明层：enabled / disabled")
register_state_machine("env", states=frozenset({ENV_ALLOWED, ENV_FILTERED}), description="环境白黑名单：allowed / filtered")
register_state_machine("admission", states=frozenset({ADMISSION_ADMITTED, ADMISSION_BLOCKED, ADMISSION_UNVERIFIED}), description="准入：admitted / blocked / unverified")
register_state_machine("health", states=HEALTH_VERDICTS, description="运行时健康分诊：auth_down / suspect / auto_disabled / flapping / watch / unknown")
register_state_machine(
    "outcome",
    states=frozenset({OUTCOME_OK, OUTCOME_OK_CACHED, OUTCOME_PARTIAL, OUTCOME_NO_RESULTS, OUTCOME_NO_RESULTS_CACHED, OUTCOME_TIMEOUT, OUTCOME_ERROR, OUTCOME_AUTH_FAILED, OUTCOME_QUOTA_EXHAUSTED, OUTCOME_RATE_LIMITED, OUTCOME_BLOCKED, OUTCOME_SKIPPED_MISSING_ENV, OUTCOME_SKIPPED_QUOTA, OUTCOME_SKIPPED_CIRCUIT_OPEN, OUTCOME_SKIPPED_BUDGET, OUTCOME_SKIPPED_POLICY, OUTCOME_CANCELLED}),
    routable=frozenset({OUTCOME_OK, OUTCOME_OK_CACHED, OUTCOME_PARTIAL}),
    description="调用结局：ok / partial / no-results / timeout / error / skipped-* / cancelled",
)
register_state_machine("failure", states=FAILURE_CATEGORIES, description="失败归因：dependency / auth / rate_limited / quota_exhausted / blocked / upstream / network / query_limit / local_budget / unknown")
register_state_machine("fetch_method", states=FETCH_METHODS, description="抓取降级链：http / tls_spoof / jina / wayback / browser / ...")
register_state_machine("retry", states=frozenset({RETRYABLE, NON_RETRYABLE}), description="重试判据：retryable / non_retryable")
register_state_machine("engine_detail", states=ENGINE_DETAIL_STATUSES, routable=frozenset({ENGINE_STATUS_READY}), description="引擎清单展示态：ready / unknown / disabled / env_filtered / missing_key / ...")
register_state_machine("daemon", states=frozenset({DAEMON_RUNNING, DAEMON_STOPPED, DAEMON_IDLE, DAEMON_BUSY}), description="daemon 运行时状态：running / stopped / idle / busy")
register_state_machine("reranker", states=RERANK_STATUSES, routable=frozenset({RERANK_OK}), description="精排器：ok / fallback / skipped_no_key / ...")
register_state_machine("plan", states=PLAN_STATUSES, description="搜索计划：ready / handoff_required / needs_authorization")
register_state_machine("batch_probe", states=PROBE_ITEM_STATES, description="批处理预检条目态：unsupported / needs_auth / already_have / not_found / unknown")
register_state_machine("batch_probe_verdict", states=PROBE_VERDICTS, description="批处理预检结论：go / go_with_skips / stop")
register_state_machine("numeric", states=NUMERIC_VERDICTS, description="数值印证：confirmed / partial / missing / unfetchable")
register_state_machine("citation_verdict", states=CITATION_VERDICTS, description="书目核验：verified / mismatch / not_found / manual_needed")
register_state_machine("citation_field", states=CITATION_FIELD_STATES, description="书目字段比对：match / mismatch / missing / uncheckable")
register_state_machine("coverage", states=COVERAGE_STATUSES, description="取证覆盖：COVERED / PARTIAL / NOT_COVERED")
register_state_machine("coverage_reason", states=COVERAGE_REASONS, description="取证覆盖原因码：no_results / no_primary / single_primary / two_plus_primary")
register_state_machine("cache", states=CACHE_LEVELS, description="缓存层级：L1 / L2 / L?")
register_state_machine("verification", states=VERIFICATION_STATUSES, description="候选核验：candidate / opened")
register_state_machine("watch", states=WATCH_CHANGE_TYPES, description="观察模式变更：none / noise / substantive / unknown")
register_state_machine("envelope", states=ENVELOPE_ROUTE_STATUSES, description="候选信封路由：completed / partial")
register_state_machine("recovery_level", states=RECOVERY_LEVELS, routable=RECOVERY_LEVELS, cost_order=RECOVERY_LEVEL_TIER, description="恢复链等级：L0 / L1 / L2 / L3 / L4（L0 成本最低）")
register_state_machine("conclusion_cap", states=CONCLUSION_CAP_STATUSES, description="结论上限：low / medium / high")
register_state_machine("validation", states=VALIDATION_STATUSES, description="验证结论：pass / fail / skipped / error")
PAGE_AUTH_READY = "ready"
PAGE_AUTH_LOGIN_WALL = "login_wall"
PAGE_AUTH_SECURITY_VERIFY = "security_verification"
PAGE_AUTH_SIGNED_OUT = "signed_out"
PAGE_AUTH_SEARCH_RESTRICTED = "search_restricted"
PAGE_AUTH_STATES = frozenset({PAGE_AUTH_READY, PAGE_AUTH_LOGIN_WALL, PAGE_AUTH_SECURITY_VERIFY, PAGE_AUTH_SIGNED_OUT, PAGE_AUTH_SEARCH_RESTRICTED})
PAGE_AUTH_NON_RETRYABLE = frozenset({PAGE_AUTH_LOGIN_WALL, PAGE_AUTH_SECURITY_VERIFY, PAGE_AUTH_SIGNED_OUT, PAGE_AUTH_SEARCH_RESTRICTED})
def is_page_auth_usable(state: str | None) -> bool:
    """页面会话是否处于可直接消费状态。"""
    return state == PAGE_AUTH_READY
def is_page_auth_non_retryable(state: str | None) -> bool:
    """页面是否命中不可重试的登录/风控边界（禁止静默降级造假）。"""
    return state in PAGE_AUTH_NON_RETRYABLE
register_state_machine("browser_page_auth", states=PAGE_AUTH_STATES, routable=frozenset({PAGE_AUTH_READY}), description="浏览器页面登录态：ready / login_wall / security_verification / signed_out / search_restricted")
EGO_AUTH_OK, EGO_AUTH_HEALTHY = "ok", "healthy"
EGO_AUTH_FAILED, EGO_AUTH_RESTRICTED, EGO_AUTH_UNKNOWN = "auth_failed", "account_restricted", "unknown"
EGO_AUTH_COOLDOWN_STATES = frozenset({EGO_AUTH_FAILED, EGO_AUTH_RESTRICTED})
EGO_AUTH_TO_PAGE_AUTH = {EGO_AUTH_OK: PAGE_AUTH_READY, EGO_AUTH_HEALTHY: PAGE_AUTH_READY, EGO_AUTH_FAILED: PAGE_AUTH_SIGNED_OUT, EGO_AUTH_RESTRICTED: PAGE_AUTH_SEARCH_RESTRICTED}
