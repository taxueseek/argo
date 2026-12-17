// 本文件由 scripts/gen_native_tools.py 从 Python 真源生成 —— 勿手改；
// 改 mcp_tools.py 或 engine_states.py 后重新生成，
// tests/test_native_tools_sync.py 负责漂移门禁。
//
// 说明：
//   - NATIVE_TOOLS：description / parameters 与 MCP 模型可见 schema 完全一致
//   - allowed = parameters.properties 键序（原生侧 pickArgs 白名单）
//   - 不含 argo_research：分钟级编排不适合 CLI 单发（默认超时会中断），
//     走 MCP 形态或 wide_research 入口
//   - STATES：engine_states.py 状态词表的只读投影，按状态机分组；
//     JS 侧一律从这里取值，不再手写 ready/low/running 等字面量
//
export const NATIVE_TOOLS = {
  "argo_search": {
    "description": "统一搜索（网络/社交/招聘/本地）：多引擎融合、支持时间过滤与域名过滤。默认网络搜索；按 domain 可切换社交 UGC、岗位招聘或本机文件。查资料、找答案、找人找帖的首选工具。",
    "parameters": {
      "type": "object",
      "properties": {
        "query": {
          "type": "string",
          "description": "搜索查询词"
        },
        "domain": {
          "type": "string",
          "enum": [
            "web",
            "social",
            "job",
            "local"
          ],
          "description": "领域：web 网络（默认）、social 社交、job 招聘、local 本机文件"
        },
        "platforms": {
          "type": "string",
          "description": "domain=social 的平台名，逗号分隔。twitter 表示 X 关键词自动选路；固定通道用 engine=fxtwitter/twitter_cli/twitter/x_nitter/grok_x。"
        },
        "engine": {
          "type": "string",
          "description": "指定引擎（默认 auto；可选 anysearch/zhihu/eastmoney/arxiv/bocha/tavily/github/semantic_scholar 等）。deepseek_search 为按次计费官方搜索，新闻时事优先；付费 Grok 仅显式单选 grok_x/grok_web。"
        },
        "max_results": {
          "type": "integer",
          "description": "返回结果条数（1-20，默认 5）"
        },
        "depth": {
          "type": "string",
          "enum": [
            "fast",
            "balanced",
            "deep"
          ],
          "description": "搜索深度：fast 快、deep 全（慢），默认 fast"
        },
        "mode": {
          "type": "string",
          "enum": [
            "fast",
            "auto",
            "deep",
            "budget",
            "sentiment"
          ],
          "description": "预算模式：fast 免费优先、deep 质量优先、budget 配额控制，默认 auto；仅 domain=social 可用 sentiment。"
        },
        "intent": {
          "type": "string",
          "enum": [
            "news",
            "academic",
            "social",
            "image-reverse",
            "calc"
          ],
          "description": "意图路由：news、academic(depth=deep)、social、image-reverse、calc"
        },
        "since": {
          "type": "string",
          "description": "发布时间下限，如 7d / 2026-08-01"
        },
        "until": {
          "type": "string",
          "description": "发布时间上限，如 7d / 2026-08-01"
        },
        "as_of": {
          "type": "string",
          "description": "时间点检索（Time Portal）：以该过去时刻的世界状态检索，如 2026-03-01T00:00:00Z；仅当显式指定支持 as_of 的引擎（epochal_time_portal）时可用"
        },
        "sort": {
          "type": "string",
          "enum": [
            "relevance",
            "oldest",
            "newest"
          ],
          "description": "排序：relevance=相关度, oldest=最早在前, newest=最新在前，默认 relevance"
        },
        "include_domains": {
          "type": "array",
          "items": {
            "type": "string"
          },
          "description": "仅保留这些域名（含子域），如 [\"github.com\"]"
        },
        "exclude_domains": {
          "type": "array",
          "items": {
            "type": "string"
          },
          "description": "排除这些域名（含子域），如 [\"pinterest.com\"]"
        },
        "include_local": {
          "type": "boolean",
          "description": "并入本机文件命中（默认开）"
        },
        "summary": {
          "type": "boolean",
          "description": "精简输出：截断摘要、省 token"
        }
      },
      "required": [
        "query"
      ],
      "additionalProperties": false
    },
    "allowed": [
      "query",
      "domain",
      "platforms",
      "engine",
      "max_results",
      "depth",
      "mode",
      "intent",
      "since",
      "until",
      "as_of",
      "sort",
      "include_domains",
      "exclude_domains",
      "include_local",
      "summary"
    ]
  },
  "argo_local_search": {
    "description": "本机文件/笔记/代码搜索（非联网）：返回文件路径与行号。搜本地资料时用，与网络搜索互补。",
    "parameters": {
      "type": "object",
      "properties": {
        "query": {
          "type": "string",
          "description": "搜索查询词（中文自动扩展召回）"
        },
        "path": {
          "type": "string",
          "description": "搜索目录；缩小范围更快更准（默认 \"~\"）"
        },
        "max_results": {
          "type": "integer",
          "description": "返回结果条数（1-20，默认 5）"
        },
        "exact": {
          "type": "boolean",
          "description": "精确匹配，关闭中文扩展（默认关）"
        }
      },
      "required": [
        "query"
      ],
      "additionalProperties": false
    },
    "allowed": [
      "query",
      "path",
      "max_results",
      "exact"
    ]
  },
  "argo_local_read": {
    "description": "读取白名单内的本地文本文件（预览，非全文）：用于分析本地数据/笔记/研究成果。白名单目录由 ARGO_LOCAL_READ_DIRS 配置（逗号分隔），未配置或路径越权时拒绝（默认拒绝）。",
    "parameters": {
      "type": "object",
      "properties": {
        "path": {
          "type": "string",
          "description": "文件路径（必须位于白名单目录内）"
        },
        "max_chars": {
          "type": "integer",
          "description": "预览字符数上限（200-20000，默认 4000）"
        },
        "line_start": {
          "type": "integer",
          "description": "起始行号（1 基，可选）"
        },
        "line_end": {
          "type": "integer",
          "description": "结束行号（可选）"
        }
      },
      "required": [
        "path"
      ],
      "additionalProperties": false
    },
    "allowed": [
      "path",
      "max_chars",
      "line_start",
      "line_end"
    ]
  },
  "argo_recompute": {
    "description": "可复算执行器（默认拒绝）：在受限子进程中运行计算脚本（只读白名单输入、断网、超时硬杀、内存软限），验证本地数据重算出的数值。用于结论承重要重算数字时；默认拒绝，需显式授权。",
    "parameters": {
      "type": "object",
      "properties": {
        "script": {
          "type": "string",
          "description": "要运行的计算代码（Python）"
        },
        "file_inputs": {
          "type": "string",
          "description": "白名单输入文件 JSON 数组：[{\"path\":\"...\",\"role\":\"原始数据\"}]"
        },
        "timeout_s": {
          "type": "integer",
          "description": "超时秒数（1-120，默认 30）"
        },
        "max_mem_mb": {
          "type": "integer",
          "description": "内存上限 MB（尽力而为，默认 512）"
        },
        "allow_exec": {
          "type": "boolean",
          "description": "是否授权运行（不授权就不执行；未授权时返回 skipped_reason，默认关）"
        }
      },
      "required": [
        "script"
      ],
      "additionalProperties": false
    },
    "allowed": [
      "script",
      "file_inputs",
      "timeout_s",
      "max_mem_mb",
      "allow_exec"
    ]
  },
  "argo_evidence": {
    "description": "来源可信度评估：对搜索结果做权威性+时效性+交叉验证评分，输出逐条可信度分解。用于事实核查、高后果决策、学术引用。",
    "parameters": {
      "type": "object",
      "properties": {
        "query": {
          "type": "string",
          "description": "搜索查询词（用于交叉验证）"
        },
        "results_json": {
          "type": "string",
          "description": "待评估的搜索结果 JSON（为空时自动搜索）。格式：{\"results\": [{\"title\":\"...\",\"url\":\"...\",\"snippet\":\"...\",\"source\":\"...\",\"score\":0.8}]}"
        },
        "max_results": {
          "type": "integer",
          "description": "自动搜索时的结果条数（默认 10）"
        }
      },
      "required": [
        "query"
      ],
      "additionalProperties": false
    },
    "allowed": [
      "query",
      "results_json",
      "max_results"
    ]
  },
  "argo_clarify": {
    "description": "意图消歧：识别查询中的歧义词与多义实体，给出意图分类与推荐搜索策略。查询含歧义词（苹果=公司/水果）或意图不明时用。",
    "parameters": {
      "type": "object",
      "properties": {
        "query": {
          "type": "string",
          "description": "需要消歧的查询"
        }
      },
      "required": [
        "query"
      ],
      "additionalProperties": false
    },
    "allowed": [
      "query"
    ]
  },
  "argo_crawl": {
    "description": "站点级爬取与 URL 地图：按 BFS、sitemap 或 Context.dev 云端抓取整站页面（Markdown），或仅列出站点 URL。auto 有 Key 优先云端并透明回退本地 BFS。适合整站内容审计、站内多页对比、批量阅读。",
    "parameters": {
      "type": "object",
      "properties": {
        "url": {
          "type": "string",
          "description": "站点根 URL"
        },
        "strategy": {
          "type": "string",
          "enum": [
            "auto",
            "bfs",
            "sitemap",
            "contextdev",
            "map"
          ],
          "description": "爬取策略：auto=有 Key 优先 Context.dev 并回退本地 BFS（默认）；bfs/sitemap=本地；contextdev=云端多页 Markdown；map=只列站点 URL"
        },
        "max_pages": {
          "type": "integer",
          "description": "最大页数/URL 数（bfs/sitemap 默认 10，上限 50；contextdev/auto 默认 10，上限 500；map 默认 100，上限 1000）"
        },
        "max_depth": {
          "type": "integer",
          "description": "最大链接深度（默认 2；bfs 1-5，contextdev 支持 0）"
        },
        "query": {
          "type": "string",
          "description": "聚焦词：抓取时按 BM25 聚焦正文；map 时按主题排序 URL"
        },
        "stop_after_ms": {
          "type": "integer",
          "description": "Context.dev crawl 软时间预算（10000-110000 毫秒，默认 30000）"
        },
        "wait_ms": {
          "type": "integer",
          "description": "Context.dev 每页加载后额外等待毫秒（0-30000，默认 500）"
        },
        "include_subdomains": {
          "type": "boolean",
          "description": "跟随子域名（contextdev/map）"
        },
        "pdf": {
          "type": "boolean",
          "description": "解析 PDF 页面（contextdev）"
        },
        "url_regex": {
          "type": "string",
          "description": "只保留匹配的 URL（contextdev/map，RE2）"
        },
        "exclude_url_regex": {
          "type": "string",
          "description": "跳过匹配的 URL（contextdev/map，RE2）"
        },
        "main_only": {
          "type": "boolean",
          "description": "只取正文（contextdev，默认开）"
        }
      },
      "required": [
        "url"
      ],
      "additionalProperties": false
    },
    "allowed": [
      "url",
      "strategy",
      "max_pages",
      "max_depth",
      "query",
      "stop_after_ms",
      "wait_ms",
      "include_subdomains",
      "pdf",
      "url_regex",
      "exclude_url_regex",
      "main_only"
    ]
  },
  "argo_fetch": {
    "description": "读取网页正文、提取网页数据或解析 PDF。",
    "parameters": {
      "type": "object",
      "properties": {
        "url": {
          "type": "string",
          "description": "网页或 PDF 的 URL，或本地 PDF 路径"
        },
        "pages": {
          "type": "string",
          "description": "仅 PDF：页码范围，如 \"1-5\" 或 \"1,3,5\"（默认全部）"
        },
        "password": {
          "type": "string",
          "description": "仅加密 PDF：打开密码"
        },
        "mode": {
          "type": "string",
          "enum": [
            "text",
            "extract",
            "article",
            "pdf"
          ],
          "description": "text=网页正文（默认 text），extract=结构化提取，article=公众号文章（可省略），pdf=解析 PDF（无 .pdf 后缀时指定）"
        },
        "extract_mode": {
          "type": "string",
          "enum": [
            "tables",
            "metadata",
            "jsonld",
            "all"
          ],
          "description": "仅 extract：tables=表格，metadata=元数据，jsonld=JSON-LD，all=全部（默认 all）"
        },
        "focus": {
          "type": "string",
          "description": "仅 text：查询词，优先返回相关段落"
        },
        "max_chars": {
          "type": "integer",
          "description": "字符上限（500–50000，默认 8000，公众号默认 20000；不适用于 PDF）"
        },
        "answer_offset": {
          "type": "integer",
          "description": "仅 text 的知乎回答：首次省略，用户明确要求续查时传上次的 next_offset"
        },
        "use_browser": {
          "type": "boolean",
          "description": "仅 text：强制用浏览器（默认关）"
        },
        "include_links": {
          "type": "boolean",
          "description": "仅 text：附带最多 30 条链接（默认关）"
        }
      },
      "required": [
        "url"
      ],
      "additionalProperties": false
    },
    "allowed": [
      "url",
      "pages",
      "password",
      "mode",
      "extract_mode",
      "focus",
      "max_chars",
      "answer_offset",
      "use_browser",
      "include_links"
    ]
  },
  "argo_screenshot": {
    "description": "网页截图（PNG）：分析页面布局、验证渲染结果、存档快照。支持全页与视口截图。",
    "parameters": {
      "type": "object",
      "properties": {
        "url": {
          "type": "string",
          "description": "目标 URL"
        },
        "full_page": {
          "type": "boolean",
          "description": "全页截图（默认仅当前视口，默认关）"
        },
        "output_path": {
          "type": "string",
          "description": "输出路径（默认写入系统临时目录：<temp>/argo_screenshot_<timestamp>.png）"
        }
      },
      "required": [
        "url"
      ],
      "additionalProperties": false
    },
    "allowed": [
      "url",
      "full_page",
      "output_path"
    ]
  },
  "argo_pdf": {
    "description": "将 PDF 正文转为 Markdown，并提取可用的表格、目录和元数据。",
    "parameters": {
      "type": "object",
      "properties": {
        "url": {
          "type": "string",
          "description": "PDF URL 或本地文件路径"
        },
        "pages": {
          "type": "string",
          "description": "仅 PDF：页码范围，如 \"1-5\" 或 \"1,3,5\"（默认全部）"
        },
        "password": {
          "type": "string",
          "description": "仅加密 PDF：打开密码"
        }
      },
      "required": [
        "url"
      ],
      "additionalProperties": false
    },
    "allowed": [
      "url",
      "pages",
      "password"
    ]
  },
  "argo_social_search": {
    "description": "社交平台搜索：知乎、Hacker News、B站、V2EX、Twitter/X、Reddit、小红书、微博等 UGC 内容。mode=sentiment 输出舆情聚合。注意：hackernews/v2ex/zhihu/bilibili 零密钥可用；twitter/reddit/weibo/xiaohongshu 依赖登录态或第三方 API，可能返回空。",
    "parameters": {
      "type": "object",
      "properties": {
        "query": {
          "type": "string",
          "description": "搜索查询词"
        },
        "mode": {
          "type": "string",
          "enum": [
            "text",
            "sentiment"
          ],
          "description": "text=帖子列表, sentiment=舆情聚合分析，默认 text"
        },
        "platforms": {
          "type": "string",
          "description": "平台列表，逗号分隔；可选 hackernews,v2ex,zhihu,bilibili,twitter,reddit,xiaohongshu,weibo，默认 hackernews,zhihu,bilibili"
        },
        "max_results": {
          "type": "integer",
          "description": "每个平台的结果条数（1-20，默认 5）"
        }
      },
      "required": [
        "query"
      ],
      "additionalProperties": false
    },
    "allowed": [
      "query",
      "mode",
      "platforms",
      "max_results"
    ]
  },
  "argo_article": {
    "description": "读取微信公众号文章正文、标题、作者、发布时间和图片列表。",
    "parameters": {
      "type": "object",
      "properties": {
        "url": {
          "type": "string",
          "description": "mp.weixin.qq.com 文章链接"
        },
        "max_chars": {
          "type": "integer",
          "description": "正文字符上限（500–50000，默认 20000）"
        }
      },
      "required": [
        "url"
      ],
      "additionalProperties": false
    },
    "allowed": [
      "url",
      "max_chars"
    ]
  },
  "argo_job": {
    "description": "招聘岗位多平台聚合：BOSS直聘/猎聘/智联/前程无忧/597/今日招聘，职位+地区并发搜索，三级地区命中判定+结构化字段（薪资/学历/经验）+跨平台去重。招聘市场调研时用。",
    "parameters": {
      "type": "object",
      "properties": {
        "query": {
          "type": "string",
          "description": "职位关键词，如：工艺工程师、会计、电工"
        },
        "city": {
          "type": "string",
          "description": "地区：省/市/县或海外城市（成都、昆山、新加坡…），空=不过滤地区"
        },
        "num": {
          "type": "integer",
          "description": "每后端条数（1-20，默认 5）"
        },
        "platforms": {
          "type": "string",
          "description": "逗号分隔平台: zhipin,liepin,zhaopin,51job,597,jrzp；空=全部"
        },
        "loose": {
          "type": "boolean",
          "description": "宽松：异地岗位也保留；默认严格地区过滤（默认关）"
        },
        "fetch_detail": {
          "type": "integer",
          "description": "对前 N 条高命中结果抓详情页补全结构化字段（0=仅 snippet 提取，范围 0-10，默认 0）"
        }
      },
      "required": [
        "query"
      ],
      "additionalProperties": false
    },
    "allowed": [
      "query",
      "city",
      "num",
      "platforms",
      "loose",
      "fetch_detail"
    ]
  },
  "argo_extract": {
    "description": "网页结构化提取：表格、Meta 元数据（og:/description）、JSON-LD 结构化数据。要拿页面的表格数据或结构化字段时用；正文通读走 argo_fetch。",
    "parameters": {
      "type": "object",
      "properties": {
        "url": {
          "type": "string",
          "description": "目标网页链接"
        },
        "mode": {
          "type": "string",
          "enum": [
            "tables",
            "metadata",
            "jsonld",
            "all"
          ],
          "description": "提取内容：tables=HTML表格, metadata=Meta元数据, jsonld=JSON-LD, all=全部，默认 all"
        },
        "max_chars": {
          "type": "integer",
          "description": "抓取页面最大字符数（1000-200000，默认 50000）"
        }
      },
      "required": [
        "url"
      ],
      "additionalProperties": false
    },
    "allowed": [
      "url",
      "mode",
      "max_chars"
    ]
  },
  "argo_preflight": {
    "description": "批量 URL 预检：把候选链接分类为可用/登录墙/已失效/需联网确认，probe 开启时实测存活。引用或抓取一批来源前先过一遍，避免把死链和登录墙当信源。",
    "parameters": {
      "type": "object",
      "properties": {
        "urls": {
          "type": "array",
          "items": {
            "type": "string"
          },
          "description": "待预检的 URL 列表"
        },
        "probe": {
          "type": "boolean",
          "description": "联网探测存活（404/410 判死；默认纯本地规则，默认关）"
        }
      },
      "required": [
        "urls"
      ],
      "additionalProperties": false
    },
    "allowed": [
      "urls",
      "probe"
    ]
  },
  "argo_answer": {
    "description": "直答：对事实型问题返回带引用的合成答案与置信口径。要一句话答案而非链接列表时用；开放式调研走 argo_research。",
    "parameters": {
      "type": "object",
      "properties": {
        "query": {
          "type": "string",
          "description": "要回答的问题"
        },
        "scope": {
          "type": "string",
          "description": "答案域（如 news）；空=默认"
        },
        "model": {
          "type": "string",
          "description": "答案模型；空=默认"
        }
      },
      "required": [
        "query"
      ],
      "additionalProperties": false
    },
    "allowed": [
      "query",
      "scope",
      "model"
    ]
  },
  "argo_watch": {
    "description": "网页变化监控：对关注页面做快照并在复查时报告变化。add 登记关注、check 复查变化、list 看清单、remove 取消；适合盯价格/公告/版本发布页。",
    "parameters": {
      "type": "object",
      "properties": {
        "action": {
          "type": "string",
          "enum": [
            "add",
            "check",
            "list",
            "remove"
          ],
          "description": "add=登记快照, check=复查变化（可指定单个 url）, list=看清单, remove=取消关注"
        },
        "url": {
          "type": "string",
          "description": "目标页面（add/remove 必填；check 可选=只查这一条）"
        },
        "note": {
          "type": "string",
          "description": "备注（add 可选，默认空）"
        }
      },
      "required": [
        "action"
      ],
      "additionalProperties": false
    },
    "allowed": [
      "action",
      "url",
      "note"
    ]
  },
  "argo_cite": {
    "description": "DOI → 引用条目：GB/T 7714 / 顺序编码 / APA / BibTeX 四格式，Crossref+OpenAlex 免 key。论文引用、参考文献列表生成时用。",
    "parameters": {
      "type": "object",
      "properties": {
        "dois": {
          "type": "array",
          "items": {
            "type": "string"
          },
          "description": "DOI 列表，如 [\"10.1038/s41586-024-0001-x\"]"
        },
        "style": {
          "type": "string",
          "enum": [
            "gbt7714",
            "numeric",
            "apa",
            "bibtex"
          ],
          "description": "引用格式，默认 gbt7714"
        }
      },
      "required": [
        "dois"
      ],
      "additionalProperties": false
    },
    "allowed": [
      "dois",
      "style"
    ]
  },
  "argo_code": {
    "description": "代码搜索门面：qa 查报错排障（GitHub Issues/Stack Overflow），doc 查官方文档与 README，snippet 查真实源码；支持 repo/lang/path/library/regex 过滤，full=true 时二跳读取全文。",
    "parameters": {
      "type": "object",
      "properties": {
        "mode": {
          "type": "string",
          "enum": [
            "qa",
            "doc",
            "snippet"
          ],
          "description": "qa=问题排障, doc=文档说明, snippet=真实源码"
        },
        "query": {
          "type": "string",
          "description": "搜索词；snippet 模式建议传代码片段、符号或正则"
        },
        "repo": {
          "type": "string",
          "description": "限定仓库（owner/repo），如 pallets/flask"
        },
        "lang": {
          "type": "string",
          "description": "限定编程语言（仅 snippet），如 Python"
        },
        "path": {
          "type": "string",
          "description": "限定文件或目录路径（仅 snippet），如 src/components/"
        },
        "library": {
          "type": "string",
          "description": "限定库名或 owner/repo（仅 qa/doc；与 repo 二选一）"
        },
        "regex": {
          "type": "boolean",
          "description": "snippet 模式按正则匹配（默认字面或自动识别）"
        },
        "full": {
          "type": "boolean",
          "description": "二跳读取全文（AnySearch read_id 或 GitHub raw）"
        },
        "max_results": {
          "type": "integer",
          "description": "返回条数（1-10，默认 5）"
        }
      },
      "required": [
        "mode",
        "query"
      ],
      "additionalProperties": false
    },
    "allowed": [
      "mode",
      "query",
      "repo",
      "lang",
      "path",
      "library",
      "regex",
      "full",
      "max_results"
    ]
  }
};

export const STATES = {
  "plugin": {
    "loading": "loading",
    "ready": "ready",
    "unavailable": "unavailable"
  },
  "daemon": {
    "busy": "busy",
    "idle": "idle",
    "running": "running",
    "stopped": "stopped"
  },
  "conclusionCap": {
    "high": "high",
    "low": "low",
    "medium": "medium"
  }
};
