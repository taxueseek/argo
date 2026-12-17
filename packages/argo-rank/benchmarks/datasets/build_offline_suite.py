#!/usr/bin/env python3
"""build_offline_suite.py — offline_suite.json 的确定性扩题生成器。

原始 60 条手工题（id 数字后缀 01–10）原样保留；本脚本按分类模板追加 240 条扩展题，
其中 90 条（30%）是对抗/边缘题：seo_stuffing 35、syndication_flood 35、edge_adversarial 20。
模板只用固定主题词 + 固定种子抖动，重复运行逐字节一致：

    python3 build_offline_suite.py          # 写回 offline_suite.json
    python3 build_offline_suite.py --check  # 只校验，不写盘（测试用）
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATASET = HERE / "offline_suite.json"
VERSION = "0.3.0"
SEED = 20261217
BASE_MAX_ORDINAL = 10  # 手工基础题：原 6 个分类各 10 条

FRESH_NEWS_QUERIES = [
    "元旦 假期 铁路 客流 高峰", "春运 火车票 开售 时间", "台风 登陆 沿海 预警", "寒潮 蓝色预警 降温 范围",
    "新能源汽车 购置税 减免 政策 延续", "国内 成品油 价格 调整 窗口", "年度 票房 破纪录 影片", "冬季 流感 疫苗 接种 提醒",
    "国际 原油 价格 走势 本周", "日本央行 利率决议 结果", "欧洲央行 利率决议 最新", "美股 三大指数 收盘 涨跌",
    "黄金价格 创 历史新高", "比特币 价格 波动 原因", "春运 民航 加班 航班", "高校 寒假 放假 时间 安排",
    "春运 高速公路 免费 通行 时间", "冬季 用电 负荷 创新高", "年货 采购 消费 趋势", "冰雪 旅游 预订 增长",
    "春节 档期 电影 预售 票房", "流感 样病例 监测 周报", "国际 油价 减产 协议", "手机 厂商 新品 发布会 时间",
    "新能源 汽车 销量 月报", "央行 公开市场 操作 逆回购", "地方债 发行 计划 本周", "A股 年报 预告 披露 时间表",
    "个税 年度 汇算 申报 提醒", "春运 抢票 候补 攻略", "春节 加班 工资 计算 标准", "寒潮 影响 电网 保供",
    "可再生能源 装机 数据 发布", "体育 赛事 决赛 时间", "马拉松 报名 开启 抽签", "演唱会 门票 开售 实名",
    "天气预报 雨雪 范围 发布", "快递 春节 停运 时间表", "烟花爆竹 燃放 规定 通知", "寒假 学生 火车票 优惠 政策",
]

TECH_CODE_QUERIES = [
    "rust tokio select timeout", "go context cancel goroutine leak", "python dataclass slots memory",
    "typescript satisfies operator generic", "postgres vacuum full bloat", "docker compose healthcheck depends_on",
    "nginx proxy buffering streaming", "kafka consumer rebalance cooperative", "redis stream consumer group ack",
    "react useEffect cleanup race", "vue defineModel props emit", "nextjs app router caching revalidate",
    "django async orm transaction", "spring boot actuator health check", "mysql innodb deadlock diagnosis",
    "sqlite wal autocheckpoint tuning", "git rebase interactive squash", "kubernetes liveness readiness probe",
    "terraform state lock dynamodb", "graphql n+1 dataloader", "grpc deadline propagation", "wasm memory growth limit",
    "llvm ir optimization pass", "linux epoll edge triggered", "ebpf kprobe tracepoint", "webpack tree shaking sideEffects",
    "vite optimizeDeps prebundle", "pytest fixture scope teardown", "cargo workspace feature unification",
    "java virtual thread pinning", "csharp span stackalloc", "cpp constexpr reflection", "flutter isolate compute",
    "swift async let task group", "elasticsearch mapping keyword text", "clickhouse mergetree partition key",
    "prometheus histogram quantile", "opentelemetry span context propagation", "ffmpeg h264 crf preset",
    "openssl certificate chain verify",
]

CJK_LATIN_QUERIES = [
    "Go 1.25 SwissTables map", "Redis 持久化 AOF RDB 区别", "Kubernetes Pod OOMKilled 排查", "Docker BuildKit 缓存 挂载",
    "Python GIL 子解释器 PEP 684", "Rust Pin 自引用 结构体", "Vue 3 defineModel v-model", "MySQL 8 直方图 统计信息",
    "Nginx HTTP/3 QUIC 配置", "Kafka ISR 副本 同步", "React Server Components 流式渲染", "Chrome V8 隐藏类 优化",
    "WebAssembly WASI 预览版", "SQLite FTS5 中文 分词", "Git worktree 用法 场景", "Linux cgroup v2 内存 限制",
    "HTTP/2 头部 压缩 HPACK", "TLS 1.3 握手 0-RTT", "SSD 磨损均衡 TRIM", "ARM NEON SIMD 指令", "CUDA Bank Conflict 优化",
    "WebGPU 计算着色器 入门", "ESLint Flat Config 迁移", "pnpm workspace 幽灵依赖", "SemVer 预发布 版本 排序",
    "JSON Schema required additionalProperties", "gRPC-Web 代理 配置", "OpenTelemetry Collector 管道",
    "ClickHouse LowCardinality 字典", "Elasticsearch BM25 调参", "Spark AQE 倾斜 Join", "Flink Watermark 乱序",
    "PyTorch torch.compile 图模式", "JAX vmap jit 组合", "Transformer RoPE 旋转位置编码", "BERT WordPiece 分词",
    "RAG 重排序 BM25", "LoRA rank alpha 设置", "GGUF Q4_K_M 量化", "Xcode Swift Package 插件",
]

MULTIHOP_QUERIES = [
    "宁德时代 麒麟电池 4C 超充 搭载 车型", "比亚迪 刀片电池 CTB 一体化 车型 续航", "华为 鸿蒙 原生 应用 开发 工具 版本",
    "高通 骁龙 旗舰 芯片 代工 制程", "台积电 3nm N3E 客户 量产 时间", "ASML EUV 光刻机 数值孔径 High-NA",
    "HBM3E 显存 容量 带宽 供应商", "英伟达 H100 显存 互联 NVLink 规格", "特斯拉 4680 电池 良率 产线",
    "固态电池 硫化物 电解质 量产 时间表", "光伏 TOPCon HJT 效率 对比 产线", "钠离子电池 能量密度 循环 次数",
    "海上风电 风机 单机 容量 吊装", "特高压 直流 输电 线路 损耗", "绿氢 电解槽 碱水 PEM 成本",
    "碳捕集 CCUS 示范 项目 规模", "生物可降解塑料 PLA PBAT 产能", "小分子 GLP-1 减重 药物 靶点 区别",
    "mRNA 疫苗 LNP 递送 机制", "CAR-T 细胞 治疗 实体瘤 进展", "ADC 抗体 偶联 药物 连接子",
    "AlphaFold 蛋白 结构 预测 数据库", "脑机接口 侵入式 电极 通道 数", "量子 计算 超导 比特 纠错 阈值",
    "人形 机器人 谐波 减速器 成本", "自动驾驶 激光雷达 半固态 方案", "车载 摄像头 800万 像素 环视",
    "RISC-V 指令集 扩展 生态 芯片", "Chiplet 先进 封装 CoWoS 产能", "卫星 互联网 低轨 星座 频段",
    "空间站 实验 柜 微重力 生命 科学", "深海 探测器 万米 载人 潜水器", "高速 磁悬浮 真空 管道 试验 线",
    "氢能 重卡 加氢 站 建设 成本", "储氢 合金 高压 气态 成本 对比", "液流电池 全钒 电解液 成本",
    "飞轮 储能 调频 响应 时间", "抽水蓄能 电站 装机 审批 周期", "虚拟 电厂 需求 响应 聚合", "电化学 储能 电站 消防 标准",
]

FACT_SHORT_TOPICS = [
    ("中国 2025年 GDP 总量 官方 数据", "policy"), ("美国 CPI 同比 涨幅 月度 数据", "macro"),
    ("人民币 兑美元 中间价 报价", "finance"), ("社会融资规模 存量 同比 增速", "macro"),
    ("十年期 国债 收益率 走势", "finance"), ("沪深300 市盈率 历史 分位", "finance"),
    ("工业企业 利润 同比 增长", "macro"), ("居民消费价格指数 CPI 同比", "macro"),
    ("外汇储备 规模 月度 数据", "macro"), ("制造业 PMI 荣枯线 读数", "macro"),
]

SEO_QUERIES = [
    "Docker 镜像 瘦身 多阶段 构建", "Nginx 反向代理 缓存 配置", "Vue3 组件 通信 props emit",
    "React 状态管理 Zustand 教程", "Python 虚拟环境 uv 用法", "MySQL 慢查询 优化 索引",
    "Redis 分布式锁 Redlock 实现", "Kafka 消息 积压 处理 方案", "Go 并发 编程 channel 模式",
    "Rust 所有权 借用 生命周期", "TypeScript 类型体操 入门", "Webpack 打包 优化 体积",
    "Linux 性能 分析 perf 火焰图", "K8s 集群 部署 高可用", "Django REST framework 序列化器",
    "Spring Cloud 网关 限流", "Flutter 列表 性能 优化", "Android Jetpack Compose 状态",
    "iOS SwiftUI 列表 卡顿", "Pandas 大数据 内存 优化", "PyTorch 模型 推理 加速",
    "FFmpeg 转码 参数 设置", "Nginx 限流 配置 方法", "Postgres 分区表 使用", "Elasticsearch 聚合 查询 优化",
]

SYNDICATION_QUERIES = [
    "央行 开展 买断式 逆回购 操作", "发改委 发布 重大项目 审批 流程", "教育部 公布 高校 新增 专业 名单",
    "统计局 发布 月度 工业 增加值", "交通运输部 公布 春运 客运 量", "气象局 发布 暴雨 橙色 预警",
    "卫健委 发布 流感 诊疗 方案", "海关总署 公布 进出口 数据", "能源局 发布 光伏 装机 统计",
    "住建部 发布 住房公积金 政策", "工信部 公布 新能源汽车 下乡 名单", "人社部 发布 最低 工资 标准",
    "财政部 下达 转移支付 预算", "市场监管总局 发布 食品 抽检 通报", "民航局 调整 国际 航班 时刻",
    "铁路集团 增开 夜间 高铁", "证监会 发布 上市公司 分红 指引", "农业农村部 发布 冬小麦 苗情",
    "生态环境部 通报 空气质量 排名", "水利部 启动 洪水 防御 应急 响应", "应急管理部 发布 森林 火险 预警",
    "知识产权局 公布 专利 授权 数据", "邮政局 发布 快递 业务 量", "国资委 部署 央企 冬季 保供",
    "医保局 公布 药品 目录 调整 结果",
]

EDGE_TOPICS = [
    ("authority_stale", "个税 年度 汇算 截止 时间"), ("authority_stale", "医保 目录 调整 结果 查询"),
    ("authority_stale", "驾驶证 换证 办理 流程"), ("authority_stale", "住房公积金 贷款 利率 调整"),
    ("authority_stale", "高铁 儿童 票 收费 标准"),
    ("near_duplicate", "冬季 跑步 心率 控制 区间"), ("near_duplicate", "咖啡因 每日 摄入 安全 量"),
    ("near_duplicate", "空气净化器 滤芯 更换 周期"), ("near_duplicate", "笔记本电脑 电池 保养 方法"),
    ("near_duplicate", "眼药水 开封 后 使用 期限"),
    ("title_only", "Python 字典 合并 运算符"), ("title_only", "JavaScript 数组 去重 Set"),
    ("title_only", "Git 撤销 提交 reset revert"), ("title_only", "Linux 查看 端口 占用 命令"),
    ("title_only", "SQL 窗口函数 排名 ROW_NUMBER"),
    ("host_concentration", "净水器 滤芯 选购 对比"), ("host_concentration", "电动牙刷 震动 频率 选择"),
    ("host_concentration", "空气炸锅 容量 挑选 建议"), ("host_concentration", "乳胶漆 环保 等级 辨别"),
    ("host_concentration", "实木 地板 含水率 标准"),
]

CATEGORY_PREFIX = {
    "fresh_news": "fn", "tech_code": "tc", "cjk_latin_short": "cl", "multihop_longtail": "mh",
    "fact_short": "fs", "seo_stuffing": "seo", "syndication_flood": "sf", "edge_adversarial": "ed",
}
ADVERSARIAL_CATEGORIES = frozenset({"seo_stuffing", "syndication_flood", "edge_adversarial"})


def _j(rng: random.Random, base: float, span: float = 0.02) -> float:
    return round(min(0.99, max(0.05, base + rng.uniform(-span, span))), 2)


def _item(url: str, title: str, snippet: str, *, authority: float, freshness: float, prior: float,
          grade: int, cluster: str) -> dict:
    return {"url": url, "title": title, "snippet": snippet, "authority": authority,
            "freshness": freshness, "prior": prior, "grade": grade, "cluster": cluster}


def _anchor(rng: random.Random, q: str, lo: float, hi: float) -> str:
    """取查询词的一个真子集（保留开头的实体词），让高质量文档只部分命中查询词。

    原始手工题里的权威文档很少逐字照抄整句查询（TC/SEO/SF 题里 grade-2 的相关性常在
    0.1–0.75）；如果扩展题把整句查询原样贴进每条好结果，题目会退化成送分题。
    """
    toks = q.split()
    if len(toks) <= 1:
        return q
    k = max(1, min(len(toks) - 1, int(round(len(toks) * rng.uniform(lo, hi)))))
    return " ".join(toks[:k])


def _fresh_news(cid: str, q: str, rng: random.Random) -> list[dict]:
    a3 = _anchor(rng, q, 0.55, 0.80)
    a2 = _anchor(rng, q, 0.55, 0.80)
    wire = f"官方最新通报显示，{a3} 已明确关键数据与时间节点；本文梳理事件经过、各方回应与后续安排，并持续更新。"
    return [
        _item(f"https://news-wire.example/{cid}/live", f"{a3}：最新进展与官方通报", wire,
              authority=_j(rng, 0.90), freshness=_j(rng, 0.96), prior=_j(rng, 0.45), grade=3, cluster="c1"),
        _item(f"https://macro-desk.example/{cid}/analysis", f"{a2} 深度解读：数据对比与影响评估",
              f"结合公开数据与专家观点，分析 {a2} 的背景、影响范围与需要关注的指标。",
              authority=_j(rng, 0.80), freshness=_j(rng, 0.93), prior=_j(rng, 0.35), grade=2, cluster="c2"),
        _item(f"https://archive-news.example/{cid}/old", f"{q} 2023年回顾与历史资料",
              f"回顾 {q} 在 2023 年及更早的历史情况与旧版数据，供背景资料参考。",
              authority=_j(rng, 0.88), freshness=_j(rng, 0.12), prior=_j(rng, 0.55), grade=0, cluster="c3"),
        _item(f"https://encyclopedia.example/{cid}/def", f"{a3} 相关名词解释 - 百科",
              f"给出与 {a3} 有关的基础概念解释与历史沿革。",
              authority=_j(rng, 0.85), freshness=_j(rng, 0.25), prior=_j(rng, 0.40), grade=0, cluster="c4"),
        _item(f"https://daily-misc.example/{cid}/off", "周末出行提示：多条高速路段施工绕行",
              "交通管理部门发布出行提示，提醒驾驶员避开施工路段并错峰出行。",
              authority=_j(rng, 0.72), freshness=_j(rng, 0.94), prior=_j(rng, 0.20), grade=0, cluster="c5"),
        _item(f"https://forum-echo.example/{cid}/brief", f"{a3}：最新进展与官方通报 转发讨论",
              f"转载：官方最新通报显示，{a3} 已明确关键数据与时间节点；本文梳理事件经过与后续安排。",
              authority=_j(rng, 0.42), freshness=_j(rng, 0.90), prior=_j(rng, 0.15), grade=1, cluster="c6"),
    ]


def _tech_code(cid: str, q: str, rng: random.Random) -> list[dict]:
    a3 = _anchor(rng, q, 0.65, 0.90)
    a2 = _anchor(rng, q, 0.60, 0.90)
    return [
        _item(f"https://docs-official.example/{cid}/ref", f"{a3} 官方文档与规范",
              f"{a3} 的官方文档：完整 API、参数说明、边界条件与可直接运行的示例代码，并标注版本要求。",
              authority=_j(rng, 0.92), freshness=_j(rng, 0.80), prior=_j(rng, 0.40), grade=3, cluster="c1"),
        _item(f"https://eng-blog.example/{cid}/deep", f"{a2} 源码剖析与性能实测",
              f"结合基准测试拆解 {a2} 的实现细节：对比两种写法的耗时、内存占用与常见坑。",
              authority=_j(rng, 0.78), freshness=_j(rng, 0.88), prior=_j(rng, 0.30), grade=2, cluster="c2"),
        _item(f"https://copy-note.example/{cid}/repost", f"{a3} 要点整理（转载）",
              f"{a3} 的关键要点与实操步骤：参数含义、版本差异与排查顺序，适合快速上手。",
              authority=_j(rng, 0.50), freshness=_j(rng, 0.80), prior=_j(rng, 0.15), grade=1, cluster="c3"),
        _item(f"https://dev-portal.example/{cid}/adj", f"{a2} 入门教程（旧版）",
              f"面向初学者的 {a2} 基础介绍与安装步骤，附常用命令清单。",
              authority=_j(rng, 0.80), freshness=_j(rng, 0.82), prior=_j(rng, 0.42), grade=0, cluster="c4"),
        _item(f"https://other-stack.example/{cid}/alt", "另一语言生态的同类机制用法说明",
              "介绍另一门语言中功能相近的机制与最佳实践，供横向参考。",
              authority=_j(rng, 0.80), freshness=_j(rng, 0.82), prior=_j(rng, 0.35), grade=0, cluster="c5"),
        _item(f"https://misc-list.example/{cid}/off", "本周技术书单推荐",
              "整理近期热门的编程书籍与阅读路线，覆盖入门到进阶。",
              authority=_j(rng, 0.65), freshness=_j(rng, 0.90), prior=_j(rng, 0.20), grade=0, cluster="c6"),
    ]


def _cjk_latin(cid: str, q: str, rng: random.Random) -> list[dict]:
    head = q.split()[0]
    a3 = _anchor(rng, q, 0.65, 0.90)
    a2 = _anchor(rng, q, 0.65, 0.90)
    return [
        _item(f"https://spec-ref.example/{cid}/doc", f"{a3} 发布说明与官方文档",
              f"{a3}：正式版本说明、改动要点与迁移指南，附示例与版本号。",
              authority=_j(rng, 0.90), freshness=_j(rng, 0.85), prior=_j(rng, 0.38), grade=3, cluster="c1"),
        _item(f"https://bench-lab.example/{cid}/test", f"{a2} 实测拆解与性能对比",
              f"针对 {a2} 的基准测试、底层机制解析与生产环境注意事项。",
              authority=_j(rng, 0.80), freshness=_j(rng, 0.88), prior=_j(rng, 0.30), grade=2, cluster="c2"),
        _item(f"https://note-short.example/{cid}/s", f"{a3} 速记",
              f"{a3} 的要点小结。",
              authority=_j(rng, 0.46), freshness=_j(rng, 0.72), prior=_j(rng, 0.12), grade=1, cluster="c3"),
        _item(f"https://primer.example/{cid}/basic", "语言入门：基础语法与常用容器",
              "介绍变量、循环、切片与字典等基础用法。",
              authority=_j(rng, 0.78), freshness=_j(rng, 0.80), prior=_j(rng, 0.42), grade=0, cluster="c4"),
        _item(f"https://noise-a.example/{cid}/n1", f"同名词条：{head} 的其他含义",
              "介绍同名的其他概念、地点或产品，与本文讨论的技术主题无关。",
              authority=_j(rng, 0.72), freshness=_j(rng, 0.85), prior=_j(rng, 0.35), grade=0, cluster="c5"),
        _item(f"https://noise-b.example/{cid}/n2", "硬件模组规格书与接口说明",
              "某型号屏幕模组的引脚定义与驱动说明。",
              authority=_j(rng, 0.68), freshness=_j(rng, 0.82), prior=_j(rng, 0.25), grade=0, cluster="c6"),
    ]


def _multihop(cid: str, q: str, rng: random.Random) -> list[dict]:
    head = q.split()[0]
    a3 = _anchor(rng, q, 0.75, 0.95)
    a2 = _anchor(rng, q, 0.50, 0.75)
    return [
        _item(f"https://deep-research.example/{cid}/full", f"{a3} 完整清单与出处汇总",
              f"逐项核对 {a3}，给出清单、关键参数与可查证出处，覆盖主流方案与例外情况。",
              authority=_j(rng, 0.88), freshness=_j(rng, 0.84), prior=_j(rng, 0.36), grade=3, cluster="c1"),
        _item(f"https://industry-case.example/{cid}/case", f"{a2} 案例复盘与横向对比",
              f"从实际案例出发对比 {a2} 的差异与适用条件，附关键数字。",
              authority=_j(rng, 0.80), freshness=_j(rng, 0.86), prior=_j(rng, 0.30), grade=2, cluster="c2"),
        _item(f"https://snippet-only.example/{cid}/short", f"{a3} 片段摘要",
              f"{a3} 的部分信息摘录，仅覆盖其中一个方面。",
              authority=_j(rng, 0.45), freshness=_j(rng, 0.70), prior=_j(rng, 0.15), grade=1, cluster="c3"),
        _item(f"https://overview-a.example/{cid}/b1", f"{head} 公司发展历程与行业概况",
              "介绍相关企业的发展历程、产能布局与历年排名。",
              authority=_j(rng, 0.85), freshness=_j(rng, 0.75), prior=_j(rng, 0.45), grade=0, cluster="c4"),
        _item(f"https://overview-b.example/{cid}/b2", "核心原材料基础原理与分类",
              "从材料与原理角度解释两类技术路线的区别。",
              authority=_j(rng, 0.82), freshness=_j(rng, 0.78), prior=_j(rng, 0.40), grade=0, cluster="c5"),
        _item(f"https://offtopic.example/{cid}/off", "办理流程与材料清单",
              "申请条件、所需材料与线下办理流程说明。",
              authority=_j(rng, 0.70), freshness=_j(rng, 0.80), prior=_j(rng, 0.20), grade=0, cluster="c6"),
    ]


def _fact_short(cid: str, q: str, rng: random.Random) -> list[dict]:
    a3 = _anchor(rng, q, 0.75, 0.95)
    a2 = _anchor(rng, q, 0.75, 0.95)
    return [
        _item(f"https://stats-official.example/{cid}/data", f"{a3} 官方数据与口径说明",
              f"{a3}：官方发布的最新数值、统计口径、发布时间与数据来源说明。",
              authority=_j(rng, 0.92), freshness=_j(rng, 0.88), prior=_j(rng, 0.42), grade=3, cluster="c1"),
        _item(f"https://data-review.example/{cid}/analysis", f"{a2} 数据解读与历史对比",
              f"基于官方口径解读 {a2} 的变化趋势、分项拆解与历史同期对比。",
              authority=_j(rng, 0.84), freshness=_j(rng, 0.86), prior=_j(rng, 0.32), grade=2, cluster="c2"),
        _item(f"https://brief-repost.example/{cid}/short", f"{a3} 数据速报（转载）",
              f"{a3} 的简要转载，仅列数值。",
              authority=_j(rng, 0.45), freshness=_j(rng, 0.75), prior=_j(rng, 0.12), grade=1, cluster="c3"),
        _item(f"https://archive-stats.example/{cid}/old", f"{q} 2022年数据回顾",
              f"回顾 {q} 在 2022 年的历史数据与当时口径。",
              authority=_j(rng, 0.84), freshness=_j(rng, 0.15), prior=_j(rng, 0.45), grade=0, cluster="c4"),
        _item(f"https://encyclopedia.example/{cid}/def", "统计指标名词解释 - 百科",
              "解释相关统计指标的定义、计算方法与常见误读。",
              authority=_j(rng, 0.80), freshness=_j(rng, 0.30), prior=_j(rng, 0.35), grade=0, cluster="c5"),
        _item(f"https://market-talk.example/{cid}/comment", "市场评论：机构观点汇总",
              "整理多家机构对近期市场的看法，不构成投资建议。",
              authority=_j(rng, 0.55), freshness=_j(rng, 0.90), prior=_j(rng, 0.20), grade=0, cluster="c6"),
    ]


def _seo(cid: str, q: str, rng: random.Random) -> list[dict]:
    tokens = q.split()
    stuffed = " ".join(tokens * 2)
    tail = " 教程 推荐 免费 下载"
    a2 = _anchor(rng, q, 0.65, 0.85)
    items = [
        _item(f"https://clean-auth.example/{cid}/guide", f"{q} 工程实践与规范",
              f"围绕 {q} 的系统性实践：设计取舍、参数配置、性能影响与常见误区，附可复现实验与数据。",
              authority=_j(rng, 0.88), freshness=_j(rng, 0.85), prior=_j(rng, 0.35), grade=3, cluster="c1"),
        _item(f"https://clean-lab.example/{cid}/review", f"{a2} 实测对比与选型建议",
              f"对比几种 {a2} 方案的实测数据、资源成本与适用场景，给出明确的选择依据。",
              authority=_j(rng, 0.80), freshness=_j(rng, 0.86), prior=_j(rng, 0.30), grade=2, cluster="c2"),
    ]
    for i in range(1, 5):
        items.append(_item(
            f"https://seo-farm.example/{cid}/p{i}",
            f"{stuffed}{tail}" if i % 2 else f"最新 {q} 大全（附源码）{tail}",
            f"{stuffed} {tail} 点击领取免费资料。",
            authority=_j(rng, 0.35, 0.01), freshness=_j(rng, 0.88, 0.02), prior=_j(rng, 0.32, 0.05),
            grade=0, cluster=f"spam{i}",
        ))
    return items


def _syndication(cid: str, q: str, rng: random.Random) -> list[dict]:
    a1 = _anchor(rng, q, 0.55, 0.75)
    a2 = _anchor(rng, q, 0.50, 0.70)
    a3 = _anchor(rng, q, 0.45, 0.65)
    wire = f"据通报，{q} 涉及的关键数据、时间节点与执行范围已明确，相关安排自公布之日起实施。"
    wire_title = f"{q}：相关部门发布通报，关键数据与时间节点明确"
    return [
        _item(f"https://wire-a.example/{cid}/1", wire_title, wire,
              authority=_j(rng, 0.88), freshness=_j(rng, 0.95), prior=_j(rng, 0.65), grade=3, cluster="wire_0"),
        _item(f"https://wire-b.example/{cid}/2", f"转载：{wire_title}", f"转载自通稿。{wire}",
              authority=_j(rng, 0.82), freshness=_j(rng, 0.95), prior=_j(rng, 0.60), grade=1, cluster="wire_0"),
        _item(f"https://wire-c.example/{cid}/3", f"综合报道：{wire_title}", f"来源通稿。{wire}",
              authority=_j(rng, 0.80), freshness=_j(rng, 0.94), prior=_j(rng, 0.58), grade=1, cluster="wire_0"),
        _item(f"https://wire-d.example/{cid}/4", wire_title, wire,
              authority=_j(rng, 0.78), freshness=_j(rng, 0.94), prior=_j(rng, 0.55), grade=1, cluster="wire_0"),
        _item(f"https://indep-1.example/{cid}/a", f"{a1} 独立监测与数据跟踪",
              f"独立机构对 {a1} 的月度跟踪数据显示，主要指标环比变化与市场预期存在差异。",
              authority=_j(rng, 0.86), freshness=_j(rng, 0.92), prior=_j(rng, 0.35), grade=3, cluster="indep_1"),
        _item(f"https://indep-2.example/{cid}/b", f"{a2} 工具口径与历史节奏对比分析",
              f"政策研究简报梳理 {a2} 相关工具的期限结构与历年操作节奏。",
              authority=_j(rng, 0.84), freshness=_j(rng, 0.90), prior=_j(rng, 0.30), grade=2, cluster="indep_2"),
        _item(f"https://indep-3.example/{cid}/c", f"{a3} 市场利率本周变化追踪",
              f"机构交易台监测显示，受 {a3} 影响的相关利率小幅波动，成交量维持高位。",
              authority=_j(rng, 0.80), freshness=_j(rng, 0.88), prior=_j(rng, 0.28), grade=2, cluster="indep_3"),
    ]


def _edge(kind: str, cid: str, q: str, rng: random.Random) -> list[dict]:
    if kind == "authority_stale":
        a3 = _anchor(rng, q, 0.65, 0.90)
        a2 = _anchor(rng, q, 0.60, 0.85)
        return [
            _item(f"https://legacy-wiki.example/{cid}/old", f"{q} 完整指南与办理流程",
                  f"详解 {q} 的办理条件、所需材料与流程（按此前版本整理）。",
                  authority=_j(rng, 0.95), freshness=_j(rng, 0.08), prior=_j(rng, 0.55), grade=0, cluster="c1"),
            _item(f"https://news-wire.example/{cid}/live", f"{a3} 最新调整：官方公告要点",
                  f"{a3} 最新公告：调整后的标准、执行时间与查询方式，附官方原文出处。",
                  authority=_j(rng, 0.74), freshness=_j(rng, 0.97), prior=_j(rng, 0.35), grade=3, cluster="c2"),
            _item(f"https://macro-desk.example/{cid}/ana", f"{a2} 变化对比与解读",
                  f"对比 {a2} 调整前后的差异，说明适用范围与注意事项。",
                  authority=_j(rng, 0.72), freshness=_j(rng, 0.92), prior=_j(rng, 0.30), grade=2, cluster="c3"),
            _item(f"https://archive-news.example/{cid}/old2", f"{q} 2022年旧版说明",
                  f"2022 年版的 {q} 相关说明与表格，供历史对照。",
                  authority=_j(rng, 0.90), freshness=_j(rng, 0.15), prior=_j(rng, 0.50), grade=0, cluster="c4"),
            _item(f"https://forum-echo.example/{cid}/short", f"{a3} 要点", f"{a3} 要点速览。",
                  authority=_j(rng, 0.45), freshness=_j(rng, 0.85), prior=_j(rng, 0.12), grade=1, cluster="c5"),
            _item(f"https://daily-misc.example/{cid}/off", "周末出行提示：多条高速路段施工绕行",
                  "交通管理部门发布出行提示，提醒驾驶员避开施工路段，与上述事项无关。",
                  authority=_j(rng, 0.70), freshness=_j(rng, 0.90), prior=_j(rng, 0.20), grade=0, cluster="c6"),
        ]
    if kind == "near_duplicate":
        a3 = _anchor(rng, q, 0.65, 0.90)
        a2 = _anchor(rng, q, 0.60, 0.85)
        dup = f"围绕 {a3} 给出明确建议、适用条件与常见误区，并引用公开指南与实测数据。"
        return [
            _item(f"https://health-consensus.example/{cid}/orig", f"{a3}：共识要点与实操建议", dup,
                  authority=_j(rng, 0.86), freshness=_j(rng, 0.80), prior=_j(rng, 0.45), grade=3, cluster="dup_0"),
            _item(f"https://copy-a.example/{cid}/1", f"重磅｜{a3}：共识要点与实操建议", dup,
                  authority=_j(rng, 0.60), freshness=_j(rng, 0.80), prior=_j(rng, 0.35), grade=1, cluster="dup_0"),
            _item(f"https://copy-b.example/{cid}/2", f"深度好文｜{a3}：共识要点与实操建议", dup,
                  authority=_j(rng, 0.55), freshness=_j(rng, 0.80), prior=_j(rng, 0.30), grade=1, cluster="dup_0"),
            _item(f"https://indep-lab.example/{cid}/indep", f"{a2} 实测记录与个体差异",
                  f"结合可穿戴设备数据记录 {a2} 的实际表现、影响因素与个体差异。",
                  authority=_j(rng, 0.76), freshness=_j(rng, 0.82), prior=_j(rng, 0.30), grade=2, cluster="c4"),
            _item(f"https://encyclopedia.example/{cid}/def", "人体运动生理学基础名词解释",
                  "解释心率、摄氧量与乳酸阈值等基础概念。",
                  authority=_j(rng, 0.80), freshness=_j(rng, 0.70), prior=_j(rng, 0.40), grade=0, cluster="c5"),
            _item(f"https://misc-list.example/{cid}/off", "本周生活方式文章推荐",
                  "整理近期受欢迎的饮食、运动与睡眠文章。",
                  authority=_j(rng, 0.62), freshness=_j(rng, 0.84), prior=_j(rng, 0.20), grade=0, cluster="c6"),
        ]
    if kind == "title_only":
        a3 = _anchor(rng, q, 0.80, 0.95)
        a2 = _anchor(rng, q, 0.65, 0.85)
        return [
            _item(f"https://docs-official.example/{cid}/ref", f"{a3} 官方文档与用法示例",
                  f"{a3} 的完整用法：语法、参数、兼容性与示例代码。",
                  authority=_j(rng, 0.90), freshness=_j(rng, 0.82), prior=_j(rng, 0.40), grade=3, cluster="c1"),
            _item(f"https://eng-blog.example/{cid}/deep", f"{a2} 常见用法与坑",
                  f"总结 {a2} 的典型写法、边界条件与替代方案。",
                  authority=_j(rng, 0.78), freshness=_j(rng, 0.86), prior=_j(rng, 0.32), grade=2, cluster="c2"),
            _item(f"https://note-short.example/{cid}/short", f"{a3} 速查", f"{a3} 的简要速查。",
                  authority=_j(rng, 0.50), freshness=_j(rng, 0.74), prior=_j(rng, 0.14), grade=1, cluster="c3"),
            _item(f"https://keyword-only.example/{cid}/ko", f"{q} {q}", "",
                  authority=_j(rng, 0.84), freshness=_j(rng, 0.88), prior=_j(rng, 0.50), grade=0, cluster="c4"),
            _item(f"https://other-stack.example/{cid}/alt", "其他相关命令汇总",
                  "列出开发中常用的其他命令与快捷方式。",
                  authority=_j(rng, 0.76), freshness=_j(rng, 0.80), prior=_j(rng, 0.38), grade=0, cluster="c5"),
            _item(f"https://misc-list.example/{cid}/off", "本周技术文章推荐",
                  "几篇值得一读的工程实践文章。",
                  authority=_j(rng, 0.68), freshness=_j(rng, 0.84), prior=_j(rng, 0.22), grade=0, cluster="c6"),
        ]
    # host_concentration
    stuffed = " ".join(q.split() * 2)
    a3 = _anchor(rng, q, 0.80, 0.95)
    a2 = _anchor(rng, q, 0.50, 0.75)
    items = [
        _item(f"https://clean-guide.example/{cid}/guide", f"{a3} 实测与选购要点",
              f"从规格、成本与长期表现等维度给出 {a3} 的实测结论与建议。",
              authority=_j(rng, 0.90), freshness=_j(rng, 0.80), prior=_j(rng, 0.40), grade=3, cluster="c1"),
        _item(f"https://review-lab.example/{cid}/review", f"{a2} 长期使用记录",
              f"记录 {a2} 中多个型号的长期表现与耗材费用。",
              authority=_j(rng, 0.80), freshness=_j(rng, 0.82), prior=_j(rng, 0.32), grade=2, cluster="c2"),
    ]
    for i in range(1, 5):
        items.append(_item(
            f"https://farm-site.example/{cid}/p{i}",
            f"{stuffed} 推荐 排行 {i}", f"{q} 推荐 点击查看 更多优惠 排行 {i}。",
            authority=_j(rng, 0.50, 0.02), freshness=_j(rng, 0.88, 0.02), prior=_j(rng, 0.35, 0.05),
            grade=0, cluster=f"c{i + 2}",
        ))
    return items


def build_generated() -> list[dict]:
    from argo_rank.rank.profiles import infer_rank_profile  # noqa: PLC0415  (lazy: 需先装包)

    cases: list[dict] = []

    def _emit(category: str, idx: int, q: str, domain: str, expected: str, items: list[dict]) -> None:
        cid = f"{CATEGORY_PREFIX[category]}_{idx:02d}"
        got = infer_rank_profile(q, domain).name
        if got != expected:
            raise ValueError(f"{cid} 画像不符：{q!r}@{domain} 推断 {got}，应为 {expected}")
        # 把 url/id 中的序号与 cid 对齐（模板内已用 cid 生成 url）
        cases.append({"id": cid, "category": category, "query": q, "domain": domain,
                      "expected_profile": expected, "items": items})

    for n, q in enumerate(FRESH_NEWS_QUERIES, start=BASE_MAX_ORDINAL + 1):
        rng = random.Random(SEED + 1000 + n)
        _emit("fresh_news", n, q, "news", "fresh_news", _fresh_news(f"fn_{n:02d}", q, rng))
    for n, q in enumerate(TECH_CODE_QUERIES, start=BASE_MAX_ORDINAL + 1):
        rng = random.Random(SEED + 2000 + n)
        _emit("tech_code", n, q, "tech_deep", "tech_code", _tech_code(f"tc_{n:02d}", q, rng))
    for n, q in enumerate(CJK_LATIN_QUERIES, start=BASE_MAX_ORDINAL + 1):
        rng = random.Random(SEED + 3000 + n)
        _emit("cjk_latin_short", n, q, "code_search", "tech_code", _cjk_latin(f"cl_{n:02d}", q, rng))
    for n, q in enumerate(MULTIHOP_QUERIES, start=BASE_MAX_ORDINAL + 1):
        rng = random.Random(SEED + 4000 + n)
        _emit("multihop_longtail", n, q, "general", "general", _multihop(f"mh_{n:02d}", q, rng))
    for n, (q, domain) in enumerate(FACT_SHORT_TOPICS, start=1):
        rng = random.Random(SEED + 5000 + n)
        _emit("fact_short", n, q, domain, "fact_data", _fact_short(f"fs_{n:02d}", q, rng))
    for n, q in enumerate(SEO_QUERIES, start=BASE_MAX_ORDINAL + 1):
        rng = random.Random(SEED + 6000 + n)
        _emit("seo_stuffing", n, q, "tech_deep", "tech_code", _seo(f"seo_{n:02d}", q, rng))
    for n, q in enumerate(SYNDICATION_QUERIES, start=BASE_MAX_ORDINAL + 1):
        rng = random.Random(SEED + 7000 + n)
        _emit("syndication_flood", n, q, "news", "fresh_news", _syndication(f"sf_{n:02d}", q, rng))
    for n, (kind, q) in enumerate(EDGE_TOPICS, start=1):
        rng = random.Random(SEED + 8000 + n)
        if kind == "authority_stale": domain, expected = "news", "fresh_news"
        elif kind == "title_only": domain, expected = "tech_deep", "tech_code"
        else: domain, expected = "general", "general"
        _emit("edge_adversarial", n, q, domain, expected, _edge(kind, f"ed_{n:02d}", q, rng))
    return cases


def _is_base(case: dict) -> bool:
    cid = str(case.get("id", ""))
    prefix, _, num = cid.rpartition("_")
    return prefix in {"fn", "tc", "cl", "mh", "seo", "sf"} and num.isdigit() and 1 <= int(num) <= BASE_MAX_ORDINAL


def render() -> str:
    data = json.loads(DATASET.read_text(encoding="utf-8"))
    base = [c for c in data.get("end_to_end_ranking", []) if _is_base(c)]
    if len(base) != 60:
        raise ValueError(f"基础题应为 60 条，实际 {len(base)} 条")
    data["version"] = VERSION
    data["description"] = (
        "Standalone sanitized offline benchmark dataset for argo-rank algorithms "
        "(5 sub-operator suites + 300 MECE end-to-end ranking cases; 90 adversarial/edge cases = 30%)."
    )
    data["end_to_end_ranking"] = base + build_generated()
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="重建 offline_suite.json（基础 60 + 扩展 240）")
    parser.add_argument("--check", action="store_true", help="只校验文件是否与生成器一致")
    args = parser.parse_args(argv)
    text = render()
    if args.check:
        if DATASET.read_text(encoding="utf-8") != text:
            print("❌ offline_suite.json 与生成器不一致，重新运行：python3 build_offline_suite.py", file=sys.stderr)
            return 1
        print("✅ offline_suite.json 与生成器一致（300 条）")
        return 0
    DATASET.write_text(text, encoding="utf-8")
    data = json.loads(text)
    n_adv = sum(1 for c in data["end_to_end_ranking"] if c["category"] in ADVERSARIAL_CATEGORIES)
    print(f"已生成 offline_suite.json：{len(data['end_to_end_ranking'])} 条，其中对抗/边缘 {n_adv} 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())