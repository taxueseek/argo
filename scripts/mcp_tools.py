#!/usr/bin/env python3
"""mcp_tools.py — MCP 工具 schema 唯一来源（P2-4 拆分自 mcp_server.py）。"""
from __future__ import annotations
import copy, os
from typing import Any
CORE_TOOL_NAMES = ("argo_search", "argo_fetch", "argo_research", "argo_screenshot")
# 方案乙工具面收口（2026-12-17）：五个纯别名工具不再进 TOOLS 模型可见面。
# 它们与规范入口完全同构（social_search→search(domain=social)、job→search(domain=job)、
# pdf→fetch(mode=pdf)、article→fetch(mode=article)、extract→fetch(mode=extract)），
# 历史名仅在 execute_tool 层保留软别名转发（见 mcp_handlers.py），不再占 schema。
# 新工具准入棘轮：len(TOOLS) 只减不增，新增须先删一（tests/test_tool_surface_ratchet.py）。
TOOL_SURFACE_BASELINE = 15
LEGACY_ALIAS_TOOLS = ("argo_social_search", "argo_job", "argo_pdf", "argo_article", "argo_extract")
FORBIDDEN_SCHEMA_KEYS = frozenset({"default", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "minItems", "maxItems", "minLength", "maxLength", "pattern"})
def sanitize_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """将 JSON Schema 净化为严格兼容 OpenAI / MaaS 网关的标准形式。"""
    if not isinstance(schema, dict): return schema
    out: dict[str, Any] = {}
    for k, v in schema.items():
        if k in FORBIDDEN_SCHEMA_KEYS: continue
        if k == "properties" and isinstance(v, dict): out[k] = {pk: sanitize_schema(pv) for pk, pv in v.items()}
        elif k == "items" and isinstance(v, dict): out[k] = sanitize_schema(v)
        else:
            out[k] = v
    if out.get("type") == "object":
        if "properties" not in out: out["properties"] = {}
        if "required" not in out: out["required"] = []
        # 严格模式（原帖第 4 项）：根只许声明字段，未知键在 schema 面即拒绝；
        # 历史兼容键（timeout/pretty 等）不在此面声明，靠执行层白名单放行。
        out["additionalProperties"] = False
    return out
# 工具标注（原帖第 3 项）：客户端据此区分只读/破坏性，决定能否自动放行。
# 判据：纯读（含联网搜索/抓取/截图落盘）readOnlyHint=true；执行代码
# (recompute) 与写状态 (watch add/remove) 为 false；destructiveHint 只给
# argo_watch（remove 删除关注项、难撤销），其余一律 false 不得凑数。
ANNOTATIONS: dict[str, dict[str, Any]] = {
    "argo_search": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": True},
    "argo_local_search": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
    "argo_local_read": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
    "argo_recompute": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False},
    "argo_research": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": True},
    "argo_evidence": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": True},
    "argo_clarify": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
    "argo_crawl": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": True},
    "argo_fetch": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": True},
    "argo_screenshot": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": True},
    "argo_preflight": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": True},
    "argo_answer": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": True},
    "argo_watch": {"readOnlyHint": False, "destructiveHint": True, "openWorldHint": True},
    "argo_cite": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": True},
    "argo_code": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": True},
}
# 执行层参数白名单 = schema 字段 ∪ 历史兼容键 ∪ CORE 隐藏字段（全量视图已含）。
# 未知键在触达后端前拒绝（-32602）；兼容键清单见 mcp_handlers._EXTRA_ACCEPTED。
def accepted_params(name: str) -> frozenset[str]:
    """该工具执行层接受的参数全集（schema ∪ CORE 隐藏 ∪ 历史兼容键）。"""
    base: set[str] = set()
    for tool in TOOLS:
        if tool.get("name") == name:
            base |= set(((tool.get("inputSchema") or {}).get("properties") or {}).keys())
            break
    base |= set(CORE_HIDDEN_PARAMS.get(name, frozenset()))
    try:
        from mcp_handlers import _EXTRA_ACCEPTED
        base |= set(_EXTRA_ACCEPTED.get(name, _EXTRA_ACCEPTED.get("*", frozenset())))
    except Exception:
        base |= {"timeout", "num", "pretty", "skip_cache"}
    return frozenset(base)
# 常驻参数分级（2026-12-18，方案 A）：CORE 默认面只展开高频参数，低频参数
# 不进 tools/list 但 handler 仍认全量旧调用（传了就生效，向后兼容）。
# 取舍标准：每轮都变的、决定「这轮做什么」的参数留下；一次性旋钮与
# 仅长尾场景（PDF 口令、知乎续查、Time Portal）收起，正文完整版走
# ARGO_MCP_TOOLS=all。隐藏的参数名在 CORE description 尾注明，避免模型以为不存在。
EXTRA_PARAMS_HINT = (
    "低频参数（不进默认 schema、传了仍生效，完整表 ARGO_MCP_TOOLS=all）："
    "argo_search: as_of/include_local/summary；"
    "argo_fetch: answer_offset/include_links/password；"
    "argo_research: auto_topic/num_sub_queries/tracks/write_html/summary/allow_recompute。"
)
CORE_HIDDEN_PARAMS: dict[str, frozenset[str]] = {
    "argo_search": frozenset({"as_of", "include_local", "summary"}),
    "argo_fetch": frozenset({"answer_offset", "include_links", "password"}),
    "argo_research": frozenset({"auto_topic", "num_sub_queries", "tracks", "write_html", "summary", "allow_recompute"}),
}
def _core_view(tool: dict[str, Any]) -> dict[str, Any]:
    """CORE 常驻视图：隐藏低频参数并在 description 尾声明，TOOLS 真源不动。"""
    name = tool.get("name")
    hide = CORE_HIDDEN_PARAMS.get(name) if isinstance(name, str) else None
    if not hide: return tool
    schema = tool.get("inputSchema")
    if not isinstance(schema, dict): return tool
    props = schema.get("properties")
    if not isinstance(props, dict) or not (hide & props.keys()): return tool
    slim = {k: v for k, v in props.items() if k not in hide}
    desc = str(tool.get("description") or "")
    if "低频参数" not in desc:
        per_tool = "；".join(f"{n.split('_', 1)[1] if '_' in n else n}: {'/'.join(sorted(h))}"
                             for n, h in CORE_HIDDEN_PARAMS.items() if n == name)
        desc = (desc.rstrip() + f" 低频参数（不进默认 schema、传了仍生效，完整表 ARGO_MCP_TOOLS=all）：{per_tool}。")
    return {**tool, "description": desc, "inputSchema": {**schema, "properties": slim}}
def sanitize_tool(tool: dict[str, Any]) -> dict[str, Any]:
    """单个工具的净化出口：只动 inputSchema，其余键原样；缺失 annotations 按名称补齐。"""
    if not isinstance(tool, dict): return tool
    schema = tool.get("inputSchema")
    if not isinstance(schema, dict): return tool
    out = {**tool, "inputSchema": sanitize_schema(schema)}
    if not out.get("annotations"):
        ann = ANNOTATIONS.get(str(tool.get("name") or ""))
        if ann: out["annotations"] = dict(ann)
    return out
TOOLS = [
    {
        "name": "argo_search", "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": True},
        "description": "统一搜索（网络/社交/招聘/本地）：多引擎融合，支持时间与域名过滤。默认网络；按 domain 切换社交、招聘或本机文件。查资料、找答案、找帖的首选；已有 URL 要正文别用本工具，用 argo_fetch。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "搜索查询词"},
                "domain": {"type": "string", "enum": ["web", "social", "job", "local"], "description": "领域：web 网络（默认）、social 社交、job 招聘、local 本机文件"},
                "path": {"type": "string", "description": "domain=local 必填的目录"},
                "platforms": {"type": "string", "description": "social 平台名，逗号分隔；job 时为招聘平台（liepin,zhipin 等），只返回所选；twitter=X 自动选路，固定通道用 engine=fxtwitter/twitter_cli/twitter/x_nitter/grok_x。"},
                "engine": {"type": "string", "description": "指定引擎（默认 auto；如 anysearch/zhihu/arxiv/tavily/github）。deepseek_search 按次计费，新闻时事优先；付费 Grok 仅显式单选 grok_x/grok_web。"},
                "max_results": {"type": "integer", "description": "返回结果条数（1-20，默认 5）"},
                "depth": {"type": "string", "enum": ["fast", "balanced", "deep"], "description": "搜索深度：fast 快、deep 全（慢），默认 fast"},
                "mode": {"type": "string", "enum": ["fast", "auto", "deep", "budget", "sentiment"], "description": "预算模式：fast 免费优先、deep 质量优先、budget 配额控制，默认 auto；仅 domain=social 可用 sentiment。"},
                "intent": {"type": "string", "enum": ["news", "academic", "social", "image-reverse", "calc", "job"], "description": "意图路由：news、academic(depth=deep)、social、image-reverse、calc、job(招聘，走 argo job 管线)"},
                "since": {"type": "string", "description": "发布时间下限，如 7d / 2026-08-01"},
                "until": {"type": "string", "description": "发布时间上限，如 7d / 2026-08-01"},
                "as_of": {"type": "string", "description": "时间点检索（Time Portal）：以过去时刻（如 2026-03-01T00:00:00Z）的世界状态检索；仅 engine=epochal_time_portal 可用"},
                "sort": {"type": "string", "enum": ["relevance", "oldest", "newest"], "description": "排序：relevance=相关度, oldest=最早在前, newest=最新在前，默认 relevance"},
                "include_domains": {"type": "array", "items": {"type": "string"}, "description": "仅保留这些域名（含子域）"},
                "exclude_domains": {"type": "array", "items": {"type": "string"}, "description": "排除这些域名（含子域）"},
                "include_local": {"type": "boolean", "description": "并入本机文件命中（默认开）"},
                "summary": {"type": "boolean", "description": "精简输出：截断摘要、省 token"},
            },
            "required": ["query"],
        },
    },
    {"name": "argo_local_search", "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}, "description": "本机文件/笔记/代码搜索（非联网）：返回文件路径与行号。搜本地资料时用；要联网结果别用本工具，用 argo_search(domain=web)。", "inputSchema": {"type": "object", "properties": {"query": {"type": "string", "description": "搜索查询词（中文自动扩展召回）"}, "path": {"type": "string", "description": "搜索目录；缩小范围更快更准（默认 \"~\"）"}, "max_results": {"type": "integer", "description": "返回结果条数（1-20，默认 5）"}, "exact": {"type": "boolean", "description": "精确匹配，关闭中文扩展（默认关）"}}, "required": ["query"]}},
    {"name": "argo_local_read", "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}, "description": "读取白名单内的本地文本文件（预览，非全文）：分析本地数据/笔记时用，目录由 ARGO_LOCAL_READ_DIRS 配置，未配或越权即拒绝；远程 URL 别用本工具，用 argo_fetch。", "inputSchema": {"type": "object", "properties": {"path": {"type": "string", "description": "文件路径（必须位于白名单目录内）"}, "max_chars": {"type": "integer", "description": "预览字符数上限（200-20000，默认 4000）"}, "line_start": {"type": "integer", "description": "起始行号（1 基，可选）"}, "line_end": {"type": "integer", "description": "结束行号（可选）"}}, "required": ["path"]}},
    {
        "name": "argo_recompute", "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False},
        "description": "可复算执行器（默认拒绝）：受限子进程中运行计算脚本（只读白名单输入、断网、超时硬杀），结论承重要重算数字时用，需显式授权；一次性心算别用本工具。",
        "inputSchema": {"type": "object", "properties": {"script": {"type": "string", "description": "要运行的计算代码（Python）"}, "file_inputs": {"type": "string", "description": "白名单输入文件 JSON 数组：[{\"path\":\"...\",\"role\":\"原始数据\"}]"}, "timeout_s": {"type": "integer", "description": "超时秒数（1-120，默认 30）"}, "max_mem_mb": {"type": "integer", "description": "内存上限 MB（尽力而为，默认 512）"}, "allow_exec": {"type": "boolean", "description": "是否授权运行（不授权就不执行；未授权时返回 skipped_reason，默认关）"}}, "required": ["script"]},
    },
    {
        "name": "argo_research", "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": True},
        "description": "深度/广泛研究：默认多子查询并行取证返 dossier；mode=wide 启动多轨并行广泛研究（MECE 预设/补漏/HTML）。快问别用本工具，用 argo_search。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "研究问题"},
                "topic": {"type": "string", "description": "选题：ai/investment/finance/academic/tech/tool/internet/social；省略自动推断"},
                "auto_topic": {"type": "boolean", "description": "自动推断选题（默认开）"},
                "num_sub_queries": {"type": "integer", "description": "子查询数（2-8）"},
                "max_results": {"type": "integer", "description": "每子查询条数（默认 5）"},
                "depth": {"type": "string", "enum": ["fast", "balanced", "deep"], "description": "深度（默认 balanced）"},
                "mode": {"type": "string", "enum": ["fast", "auto", "deep", "budget", "social-sentiment", "wide"], "description": "模式：auto/fast/deep/budget/social-sentiment/wide"},
                "preset": {"type": "string", "enum": ["industry", "tech", "academic", "general"], "description": "wide 预设"},
                "tracks": {"type": "string", "description": "wide 自定义轨道 JSON"},
                "work_packages": {"type": "string", "description": "工作包 JSON 数组（id/question/depends_on/file_inputs/recompute）"},
                "allow_recompute": {"type": "boolean", "description": "授权执行 recompute（默认关）"},
                "platforms": {"type": "string", "description": "social-sentiment 平台列表"},
                "write_html": {"type": "boolean", "description": "wide 生成离线 HTML（默认关）"},
                "summary": {"type": "boolean", "description": "精简输出（默认开）"},
            },
            "required": ["query"],
        },
    },
    {"name": "argo_evidence", "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": True}, "description": "来源可信度评估：对搜索结果做权威性+时效性+交叉验证评分。事实核查与高后果决策用；只要链接列表别用本工具，用 argo_search。", "inputSchema": {"type": "object", "properties": {"query": {"type": "string", "description": "搜索查询词（用于交叉验证）"}, "results_json": {"type": "string", "description": "待评估的搜索结果 JSON（为空时自动搜索）。格式：{\"results\": [{\"title\":\"...\",\"url\":\"...\",\"snippet\":\"...\",\"source\":\"...\",\"score\":0.8}]}"}, "max_results": {"type": "integer", "description": "自动搜索时的结果条数（默认 10）"}}, "required": ["query"]}},
    {"name": "argo_clarify", "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}, "description": "意图消歧：识别歧义词与多义实体，给出意图分类与推荐策略。查询含歧义词（苹果=公司/水果）或意图不明时用；意图明确别用本工具，直接搜索。", "inputSchema": {"type": "object", "properties": {"query": {"type": "string", "description": "需要消歧的查询"}}, "required": ["query"]}},
    {
        "name": "argo_crawl", "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": True},
        "description": "站点级爬取与 URL 地图：BFS、sitemap 或 Context.dev 云端整站抓取，或仅列站点 URL；整站审计与多页对比用。单页正文别用本工具，用 argo_fetch。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "站点根 URL"},
                "strategy": {"type": "string", "enum": ["auto", "bfs", "sitemap", "contextdev", "map"], "description": "爬取策略：auto=有 Key 优先 Context.dev 并回退本地 BFS（默认）；bfs/sitemap=本地；contextdev=云端多页 Markdown；map=只列站点 URL"},
                "max_pages": {"type": "integer", "description": "最大页数/URL 数（bfs/sitemap 默认 10，上限 50；contextdev/auto 默认 10，上限 500；map 默认 100，上限 1000）"},
                "max_depth": {"type": "integer", "description": "最大链接深度（默认 2；bfs 1-5，contextdev 支持 0）"},
                "query": {"type": "string", "description": "聚焦词：抓取时按 BM25 聚焦正文；map 时按主题排序 URL"},
                "stop_after_ms": {"type": "integer", "description": "Context.dev crawl 软时间预算（10000-110000 毫秒，默认 30000）"},
                "wait_ms": {"type": "integer", "description": "Context.dev 每页加载后额外等待毫秒（0-30000，默认 500）"},
                "include_subdomains": {"type": "boolean", "description": "跟随子域名（contextdev/map）"},
                "pdf": {"type": "boolean", "description": "解析 PDF 页面（contextdev）"},
                "url_regex": {"type": "string", "description": "只保留匹配的 URL（contextdev/map，RE2）"},
                "exclude_url_regex": {"type": "string", "description": "跳过匹配的 URL（contextdev/map，RE2）"},
                "main_only": {"type": "boolean", "description": "只取正文（contextdev，默认开）"},
            },
            "required": ["url"],
        },
    },
    {
        "name": "argo_fetch", "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": True},
        "description": "页面/长文/PDF 抓取：HTTP 优先、反爬自动升级浏览器；公众号与 PDF 自动适配，focus 聚焦提取省 token，mode=extract 抽表格/元数据。未知 URL 先搜索，别用本工具猜链接。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "目标 URL 或本地 PDF 路径"},
                "mode": {"type": "string", "enum": ["text", "extract", "article", "pdf"], "description": "抓取模式：text=正文/聚焦（默认 text）, extract=结构化, article=公众号全文, pdf=PDF解析；微信与PDF链接自动识别"},
                "extract_mode": {"type": "string", "enum": ["tables", "metadata", "jsonld", "all"], "description": "mode=extract 时的提取子模式，默认 all"},
                "focus": {"type": "string", "description": "BM25 聚焦词：只返回相关段落（仅 mode=text）"},
                "max_chars": {"type": "integer", "description": "正文字符上限（500-50000，默认 8000）"},
                "answer_offset": {"type": "integer", "description": "知乎回答续查偏移：首轮省略，仅用户要求续查时传上次 next_offset"},
                "use_browser": {"type": "boolean", "description": "强制反检测浏览器（HTTP 失败自动升级，默认关）"},
                "include_links": {"type": "boolean", "description": "附带正文链接（≤30 条，默认关）"},
                "pages": {"type": "string", "description": "PDF 页码，如 2-4 或 1,3,5"},
                "password": {"type": "string", "description": "PDF 口令（不走命令行）"},
            },
            "required": ["url"],
        },
    },
    {"name": "argo_screenshot", "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": True}, "description": "网页截图（PNG）：看布局、验证渲染、存档；支持全页与视口。要正文别用本工具，用 argo_fetch。", "inputSchema": {"type": "object", "properties": {"url": {"type": "string", "description": "目标 URL"}, "full_page": {"type": "boolean", "description": "全页截图（默认仅当前视口，默认关）"}, "output_path": {"type": "string", "description": "输出路径（默认写入系统临时目录：<temp>/argo_screenshot_<timestamp>.png）"}}, "required": ["url"]}},
    {"name": "argo_preflight", "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": True}, "description": "批量 URL 预检：候选链接分可用/登录墙/已失效，probe 开启实测存活。引用一批来源前先过；单条 URL 通读别用本工具，用 argo_fetch。", "inputSchema": {"type": "object", "properties": {"urls": {"type": "array", "items": {"type": "string"}, "description": "待预检的 URL 列表"}, "probe": {"type": "boolean", "description": "联网探测存活（404/410 判死；默认纯本地规则，默认关）"}}, "required": ["urls"]}},
    {"name": "argo_answer", "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": True}, "description": "直答：对事实型问题返回带引用的合成答案与置信口径。要一句话答案时用；要链接列表或开放调研别用本工具，用 argo_search 或 argo_research。", "inputSchema": {"type": "object", "properties": {"query": {"type": "string", "description": "要回答的问题"}, "scope": {"type": "string", "description": "答案域（如 news）；空=默认"}, "model": {"type": "string", "description": "答案模型；空=默认"}}, "required": ["query"]}},
    {"name": "argo_watch", "annotations": {"readOnlyHint": False, "destructiveHint": True, "openWorldHint": True}, "description": "网页变化监控：快照登记与复查报告。add 登记、check 复查、list 看清单、remove 取消；盯价格/公告/版本页用。一次性抓取别用本工具，用 argo_fetch。", "inputSchema": {"type": "object", "properties": {"action": {"type": "string", "enum": ["add", "check", "list", "remove"], "description": "add=登记快照, check=复查变化（可指定单个 url）, list=看清单, remove=取消关注"}, "url": {"type": "string", "description": "目标页面（add/remove 必填；check 可选=只查这一条）"}, "note": {"type": "string", "description": "备注（add 可选，默认空）"}}, "required": ["action"]}},
    {"name": "argo_cite", "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": True}, "description": "DOI → 引用条目：GB/T 7714 / 顺序编码 / APA / BibTeX 四格式，免 key。论文引用与参考文献生成时用；没有 DOI 别用本工具，先用 argo_search 找。", "inputSchema": {"type": "object", "properties": {"dois": {"type": "array", "items": {"type": "string"}, "description": "DOI 列表，如 [\"10.1038/s41586-024-0001-x\"]"}, "style": {"type": "string", "enum": ["gbt7714", "numeric", "apa", "bibtex"], "description": "引用格式，默认 gbt7714"}}, "required": ["dois"]}},
    {"name": "argo_code", "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": True}, "description": "代码搜索：qa 查报错排障、doc 查官方文档、snippet 查真实源码；支持 repo/lang/path 过滤，full=true 二跳全文。一般网页问题别用本工具，用 argo_search。", "inputSchema": {"type": "object", "properties": {"mode": {"type": "string", "enum": ["qa", "doc", "snippet"], "description": "qa=问题排障, doc=文档说明, snippet=真实源码"}, "query": {"type": "string", "description": "搜索词；snippet 模式建议传代码片段、符号或正则"}, "repo": {"type": "string", "description": "限定仓库（owner/repo），如 pallets/flask"}, "lang": {"type": "string", "description": "限定编程语言（仅 snippet），如 Python"}, "path": {"type": "string", "description": "限定文件或目录路径（仅 snippet），如 src/components/"}, "library": {"type": "string", "description": "限定库名或 owner/repo（仅 qa/doc；与 repo 二选一）"}, "regex": {"type": "boolean", "description": "snippet 模式按正则匹配（默认字面或自动识别）"}, "full": {"type": "boolean", "description": "二跳读取全文（AnySearch read_id 或 GitHub raw）"}, "max_results": {"type": "integer", "description": "返回条数（1-10，默认 5）"}}, "required": ["mode", "query"]}},
]
def listed_tools(spec: str | None = None) -> list[dict]:
    """tools/list 返回集。默认 CORE 4 个正交集（低频参数隐藏视图）；all 全量；逗号名单按名取。"""
    raw = spec if spec is not None else os.environ.get("ARGO_MCP_TOOLS", ""); raw = (raw or "").strip().lower()
    by_name = {t["name"]: t for t in TOOLS}
    if raw in ("", "core", "default"): return [_core_view(by_name[n]) for n in CORE_TOOL_NAMES if n in by_name]
    if raw in ("all", "*"): return list(TOOLS)
    out: list[dict] = []
    seen: set[str] = set()
    for part in raw.split(","):
        name = part.strip()
        if not name: continue
        key = name if name in by_name else (f"argo_{name}" if f"argo_{name}" in by_name else None)
        if key and key not in seen: out.append(by_name[key]); seen.add(key)
    return out
