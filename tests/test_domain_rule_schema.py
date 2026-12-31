#!/usr/bin/env python3
"""test_domain_rule_schema.py — 域规则的 schema 与精度机制门禁（纯本地）。

## 这道门禁在防什么

域规则是「一条正则悄悄吃掉一整类查询」的重灾区：命中的域会锁死整条引擎组合，
而多数垂直域的 combo 不含通用保底源，误命中时结果与查询无关且无从纠正。
历史上同一类事故在三种文字系统上各复发一次：

  - ASCII 子串：monet ⊂ monetary、hn ⊂ technique、VIN ⊂ Kevin（2026-09-19）
  - 整词多义：指南 ⊂ 编程指南、指数 ⊂ 指数函数（2026-09-19）
  - CJK 单字：산 ⊂ 산업、강 ⊂ 강아지、川 ⊂ 川菜、塔 ⊂ 塔罗牌（2026-09-21）

每次修完都「加了几条排除词」，但排除词的**写法和位置**没有约束，于是下一个人
又会把否决写成内联 `^(?!.*...)`、或者干脆不加。这道门禁把「怎么写」变成可检查
的契约：

| 检查 | 拦住什么 |
|------|----------|
| 字段白名单 | 往域上塞未声明的字段（route 会静默忽略） |
| 触发词条目形态 | `patterns` 里塞非字符串非 `{match, unless}` 的东西 |
| 禁止查询级内联否决 | 再手写 `^(?!.*...)`——它必须写成 `unless` |
| 全部正则可编译 | 写坏的正则被 route_domains 静默丢弃 → 该域永久失能 |
| `unless` 有反例 | 加了否决却没有任何查询验证它真的生效 |
| `intent_required` 名单最小 | 意图门被扩充 → 静默的能力回退（见 precision 测试） |
"""

from __future__ import annotations

import os
import re
import sys

import pytest

SCRIPT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from config import load_config  # noqa: E402
from route_domains import (  # noqa: E402
    _compile_domain_patterns,
    _pattern_entries,
    _split_pattern_entry,
)

DOMAINS = [d for d in (load_config(include_local=False).get("domains") or []) if isinstance(d, dict)]

# 域声明允许出现的字段。**新增字段必须同时改这里与 route_domains 的模块 docstring**，
# 否则字段会被静默忽略（读 config 的人以为它生效了）。
ALLOWED_FIELDS = frozenset({
    "name", "desc", "patterns", "intent_required", "priority", "intents",
    "zh_lang_gated", "pure_combo", "zh_filter_en_only",
    "engines_combo", "primary", "fallback", "parallel",
    "no_early_stop", "early_stop_min_results", "research_only",
    # search.py 的 `_domain_score_floors()` 消费：按域/源设相关性地板
    "score_floors",
})

# 「查询级内联否决」的形状：行首锚定 + 负向前瞻扫全文。这类写法必须写成 unless。
_INLINE_QUERY_VETO = re.compile(r"\^\(\?!")


def _entries_of(domain: dict) -> list:
    return _pattern_entries(domain)


def test_domain_fields_are_declared():
    unknown = {}
    for d in DOMAINS:
        extra = sorted(set(d) - ALLOWED_FIELDS)
        if extra:
            unknown[d.get("name", "?")] = extra
    assert not unknown, (
        "域上出现未声明字段（route_domains 不认识 → 静默无效）。"
        f"要么删掉，要么加进 ALLOWED_FIELDS 与模块 docstring：{unknown}")


def test_pattern_entries_have_known_shape():
    bad = []
    for d in DOMAINS:
        for p in _entries_of(d):
            if isinstance(p, str):
                continue
            if isinstance(p, dict) and set(p) <= {"match", "unless"} and p.get("match"):
                continue
            bad.append((d.get("name"), p))
    assert not bad, (
        "触发词条目只允许字符串或 {match, unless}（match 必填）："
        f"{bad}")


def test_no_inline_query_level_veto_in_patterns():
    """查询级否决必须写成 `unless`，不许手写 `^(?!.*...)`。

    内联写法把「否决」和「触发」压进同一条正则，读者无法一眼看出哪些词是配套的；
    更糟的是它只在**这一条**正则里生效，下次想给同域另一条触发词加同类约束时，
    很容易误以为是域级规则（2026-09-21 实测：把否决误挂到域级，3709 条查询里
    3 条漂移，其中「行政区划代码」是真地理查询被毙）。
    """
    offenders = []
    for d in DOMAINS:
        for p in _entries_of(d):
            src, _unless = _split_pattern_entry(p)
            if isinstance(src, str) and _INLINE_QUERY_VETO.search(src):
                offenders.append((d.get("name"), src[:80]))
    assert not offenders, (
        "patterns 里出现内联查询级否决 `^(?!.*...)`，请改写成 unless："
        f"{offenders}")


def test_every_rule_compiles_and_survives_compilation():
    """写坏的正则会被静默丢弃 → 该域永久失能。这里把静默变可见。

    同时对账条数：声明了几条触发词、几条 unless，就必须编译出几条。少一条说明
    有正则写坏或条目形态不对。
    """
    broken, mismatched = [], []
    for src, comp in zip(DOMAINS, _compile_domain_patterns(DOMAINS)):
        want = len(_entries_of(src))
        want_unless = sum(
            1 for p in _entries_of(src) if _split_pattern_entry(p)[1])
        rules = comp.get("_rules") or []
        got_unless = sum(1 for _m, u in rules if u is not None)
        if want != len(rules) or want_unless != got_unless:
            mismatched.append(
                f"{src.get('name')}: 声明 {want} 条触发词/{want_unless} 条 unless，"
                f"编译成功 {len(rules)}/{got_unless}")
        for p in _entries_of(src):
            match_src, unless_src = _split_pattern_entry(p)
            for label, s in (("match", match_src), ("unless", unless_src)):
                if not isinstance(s, str) or not s:
                    continue
                try:
                    re.compile(s)
                except re.error as e:
                    broken.append(f"{src.get('name')} {label}: {s[:60]} → {e}")
    assert not broken, f"域正则编译失败（该域已静默失能）：{broken}"
    assert not mismatched, f"有规则被静默丢弃：{mismatched}"


@pytest.mark.parametrize(
    "domain_name,query",
    [
        # 每条 unless 至少一条反例：否决必须真的能拦住它要拦的东西
        ("weather_query", "气候变化 极端天气 2026"),
        ("geo_places", "在哪里 查看 报错 日志"),
        ("geo_places", "图片 位置 居中 CSS"),
        # geo_places 疑问短语否决（2026-12-04）：`在哪` 是疑问代词，裸子串会
        # 吸进「在哪 + 名词」与「在哪 + 动词」两类疑问句。此前四轮补 unless
        # 补的都是语境词（软件/企业/图片/云），覆盖不了这个开放类。
        ("geo_places", "在哪方面 改进"),
        ("geo_places", "在哪些方面 体现"),
        ("geo_places", "在哪种情况下 需要 重启"),
        ("geo_places", "在哪个环节 出问题"),
        ("geo_places", "在哪买"),
        # entity_search / fact_check 的弱方位词条目（2026-12-04）
        ("entity_search", "总部在哪方面"),
        ("fact_check", "在哪里买"),
        # academic unless（2026-09-30）：裸 GPT/BERT 子串不再把产品语境抢进论文域
        ("academic", "chatgpt 使用技巧"),
        ("academic", "如何用 GPT 写周报"),
        # academic unless（2026-11-02）：求解释不是查论文
        ("academic", "Transformer 模型 原理"),
        # social unless（2026-11-02）：平台名 + 内容意图是找内容，不是舆情
        ("social", "小红书 露营 攻略"),
        # fund_query unless（2026-10-14）：法规/管理办法不进基金净值接口
        ("fund_query", "公募基金运作管理办法 修订 逐条解读"),
        # org_entity unless（2026-10-14）：岗位职责/求职不锁进 wikidata
        ("org_entity", "AI搜索产品经理 岗位要求 职责"),
        # fx_query unless（2026-10-16）：外汇储备是宏观存量概念，不进汇率牌价域
        ("fx_query", "外汇储备 最新 数据"),
        # cls_telegraph_search / em_news_search unless（2026-10-22）：两域 patterns
        # 都含快讯类词（前者「快讯/财经快讯」、后者「7x24/财经快讯」），与
        # jin10_flash 重叠——「金十」让位后落到 jin10_flash
        ("cls_telegraph_search", "金十 7x24 快讯"),
        ("em_news_search", "金十 7x24 快讯"),
        # legal unless（2026-10-22）：「裁判文书/判决书/裁定书」让位给 wenshu_query
        ("legal", "裁判文书 判决书"),
        # anime_encyclopedia unless（2026-10-23）：「型月」是 Type-Moon 专名，
        # 但裸子串会命中「大模型月报」
        ("anime_encyclopedia", "AI大模型月报 2026年8月 汇总 博客园"),
        # art_museum unless（2026-10-23）：「馆藏」在图书馆/电子书语境里
        # 不是博物馆意图
        ("art_museum", "图书馆 馆藏 电子全文 查询"),
        # chinese_tech_deep unless（2026-10-23）：统一社会信用代码是工商字段
        ("chinese_tech_deep", "统一社会信用代码 查询"),
        # code_search unless（2026-10-23）：同上，代码域不接工商登记字段
        ("code_search", "统一社会信用代码 查询"),
        # image_search unless（2026-10-23）：菜单栏图标排障不是找图
        ("image_search", "菜单栏图标不显示"),
        # company_search unless（2026-10-25）：办事指南形态（流程/怎么办）不是
        # 主体尽调查询，新词表（注销/开票/税号…）不得误吸
        ("company_search", "公司注销流程 怎么办"),
        # company_search 店铺/品牌授权核验词表 unless（2026-12-31）：新词表不得
        # 误吸开店运营教程与授权书办理指南——前者是 howto，后者是办事流程，
        # 都不是主体核验。触发词见 config.yaml company_search 的店铺两条。
        ("company_search", "旗舰店 运营方案 怎么写"),
        ("company_search", "品牌授权书 办理 流程 费用"),
        # org_entity 让位词（2026-12-31）：店铺/品牌授权核验让位 company_search
        # （本域 wikidata 组合对中文店铺主体全废）
        ("org_entity", "晨曦合成集团有限公司 天猫旗舰店 是不是品牌自营"),
        # fact_check 让位词（2026-12-31）：「这家店是谁的」问运营主体而非事实点查
        ("fact_check", "这家店是谁的 店铺 运营主体"),
        # social 让位词（2026-12-31）：口碑/差评/通病类不是社区舆情，归 shopping
        # （social 组合以英文社区为主，实测中文口碑查询只 1/5）；但社交平台/社区
        # 语境下的「口碑」（社区讨论/reddit/小红书）仍归 social（同日复核 c126ad6f）
        ("social", "空气炸锅 口碑 差评 通病"),
        # ── 2026-10-25 六族 MECE 扫描的新 unless 反例 ──
        # ai_model：综述语境让位学术/深潜域
        ("ai_model", "大模型 长上下文 综述"),
        # us_fundamentals：zh 财务词形让位 stock_query（A 股企业落美股 API 全废）
        ("us_fundamentals", "宁德时代 毛利率 现金流"),
        # stock_query：年报模板是 howto 不是行情
        ("stock_query", "年报 模板 怎么写"),
        # legal：求职语境不进民事实务词表
        ("legal", "AI搜索产品经理 岗位职责"),
        # medical：软件安装说明不是药品说明书
        ("medical", "软件 安装 说明书"),
        # code_search：药品语境的「用法」子串让位 medical
        ("code_search", "布洛芬 说明书 用法用量"),
        # academic：论文写作/评审 howto 不是找论文
        ("academic", "怎么写论文 查重 降重"),
        # global_event：产品/购物语境里的 election/foreign policy 不是新闻
        ("global_event", "foreign policy laptop review"),
        # video unless（2026-10-27）：短视频运营/变现是营销分析，不是找视频
        ("video", "短视频 运营 变现"),
        # protein_search / chem_search / medical unless（2026-10-29，issue #34.1）：
        # 蛋白/化合物/医疗词与市场规模/销售额/集采同现时，是医药商业问题而非生信/化学/临床库点查
        ("protein_search", "PD-1 抑制剂 2026 市场规模"),
        ("protein_search", "重组胶原蛋白 医美 市场规模"),
        ("chem_search", "ADC drug market size 2026"),
        ("medical", "创新药物 2026 市场规模"),
        # cn_encyclopedia / fact_check unless（2026-10-31 评测基线）：比较决策与
        # 获奖得主类查询的「…是什么」尾巴不得锁进点查域——百科摘要只有定义行
        # （实测 4-31 字），fact_check 对 zh 比较题只会给 wikipedia/byted。
        # 两域共用 @compare_or_award 宏（route_domains._UNLESS_MACROS）。
        ("cn_encyclopedia", "PostgreSQL 和 MySQL 在高并发写入场景下该怎么选？各自优劣是什么？"),
        ("cn_encyclopedia", "2026年诺贝尔物理学奖得主是谁？获奖理由是什么？"),
        # 多词拉丁专名（项目名/英文短语）不是百科词条：中文问句里夹着
        # 「Verovo roy-tong」「Proof Bundle」时让位 code_search（GitHub + 通用源）。
        # 实测被锁进百度百科后返回 UTMB 跑者与讣告。
        ("cn_encyclopedia", "Verovo roy-tong AI bill verification Proof Bundle 是什么项目，可信度如何"),
        ("fact_check", "公务员考试和国企校园招聘的主要区别是什么？"),
        ("fact_check", "2026年诺贝尔物理学奖得主是谁？获奖理由是什么？"),
        # sports_search / org_entity unless（2026-10-31 评测第二轮）：泛职位词
        # （主教练）遇上国家队语境不进体育域（combo 前两位 thesportsdb 空 +
        # jolpica 只有 F1，返回 F1 车手积分榜）；机构名遇上政策/实施语境不进
        # 实体查询域（wikidata/百科给机构条目，接不住「执行到哪一步」）
        ("sports_search", "中国男足国家队主教练现在是谁？"),
        ("org_entity", "欧盟 AI Act 目前执行到哪一步了？"),
        # chinese_general / english_tech / news_realtime unless（2026-11-04）：
        # 显式选择本地/免 key 通道的写法要让位 local_* 六域——它们排在 config
        # 末尾（idx 92-97），而域匹配先到先得，不加否决就被这些泛化域截走
        # （实测 6/6 local_* 域拿不到主位）。反例同时验证「否决生效」。
        ("chinese_general", "本地搜索 零成本 free search"),
        ("chinese_general", "百度 site:baidu.com 搜索"),
        ("english_tech", "wikipedia api 本地 查询"),
        ("news_realtime", "本地新闻 bing news"),
        # air_quality / citation_graph unless（2026-12-09）：产品与写作语境的
        # 子串不得吸进专用数据域
        ("air_quality", "空气净化器 怎么选"),
        ("citation_graph", "参考文献格式 怎么写"),
        ("social", "GitHub trending rust projects"),
        ("ml_models", "Diffusion model CFG guidance paper"),
        ("hk_filings", "腾讯控股港股今天多少钱"),
    ],
)
def test_unless_has_a_negative_case(domain_name, query):
    """`unless` 不是装饰：声明的每条否决都要有查询证明它生效。

    这里只覆盖「否决生效」的方向；「真查询不被误伤」的方向由
    tests/test_domain_pattern_precision.py 的 LEGITIMATE_ROUTES 双向锁。
    """
    from route_domains import match_domains
    hits = {d.get("name") for d in match_domains(query, max_n=3)}
    assert domain_name not in hits, (
        f"{query!r} 仍命中 {domain_name}——该域的 unless 没生效或已被删掉")


def test_unless_declared_domains_are_covered_by_negative_cases():
    """声明了 unless 的域，必须在上面的反例表里出现（新增域时别忘配反例）。"""
    covered = {"weather_query", "geo_places", "academic", "fund_query", "org_entity",
               "fx_query", "cls_telegraph_search", "em_news_search", "legal",
               "anime_encyclopedia", "art_museum", "chinese_tech_deep",
               "code_search", "image_search", "company_search", "ml_models",
               "ai_model", "us_fundamentals", "stock_query", "medical",
               "global_event", "video", "protein_search", "chem_search",
               "cn_encyclopedia", "fact_check", "sports_search", "social",
               # 2026-11-04：这三域为让位 local_* 通道域加了 @local_channel 否决
               "chinese_general", "english_tech", "news_realtime",
               # 2026-12-04：entity_search 的「总部在哪」挂 @question_direction
               "entity_search",
               # 2026-12-09：空气质量与引文域的 unless 反例
               "air_quality", "citation_graph", "hk_filings"}
    declared = {d.get("name") for d in DOMAINS
                if any(_split_pattern_entry(p)[1] for p in _entries_of(d))}
    missing = sorted(declared - covered)
    assert not missing, (
        f"这些域声明了 unless 但没有反例用例（加一条 query 到本文件的参数表）：{missing}")


# 含「疑问方位词」的触发词条目：`在哪/在哪儿/在哪里` 是疑问代词而非方位名词，
# 裸子串匹配会把「在哪方面」「在哪买」这类疑问短语吸进域。geo_places 的四轮
# 补词历史（软件→企业→图片→云）都是在同一条 unless 长字符串里加语境词，
# 覆盖不了「疑问短语」这个开放类——这是同一个结构问题的重复修补。
#
# 现收敛为 @question_direction 宏（route_domains._UNLESS_MACROS）+ 本名单：
# 新增含弱方位词的触发词条目，必须显式登记进本名单并挂宏，否则本文件红。
_WEAK_DIRECTION_MACRO = "@question_direction"
_WEAK_DIRECTION_RE = re.compile(r"在哪|在哪儿|在哪里")
_WEAK_DIRECTION_VETOES = {
    "geo_places",      # 在哪/在哪儿/在哪里/位于/位置
    "entity_search",   # 总部在哪
    "fact_check",      # 在哪里
}


def test_weak_direction_patterns_require_question_veto():
    """弱方位词条目必须显式登记，且该条目挂了 @question_direction。

    回退验证：把 geo_places 那条的 unless 改回单串（去掉宏）或把该域从
    _WEAK_DIRECTION_VETOES 删掉，本条挂。
    """
    seen = set()
    problems = []
    for d in DOMAINS:
        for p in _entries_of(d):
            match_src = _split_pattern_entry(p)[0]
            if not _WEAK_DIRECTION_RE.search(str(match_src)):
                continue
            name = str(d.get("name"))
            seen.add(name)
            if name not in _WEAK_DIRECTION_VETOES:
                problems.append(
                    f"{name}: 触发词含疑问方位词 {str(match_src)[:60]!r}，"
                    f"未登记进 _WEAK_DIRECTION_VETOES")
                continue
            raw = p.get("unless") if isinstance(p, dict) else None
            items = raw if isinstance(raw, list) else [raw]
            if not any(isinstance(x, str) and x == _WEAK_DIRECTION_MACRO
                       for x in items):
                problems.append(
                    f"{name}: 触发词含疑问方位词 {str(match_src)[:60]!r}，"
                    f"但该条目未挂 {_WEAK_DIRECTION_MACRO}")
    assert not problems, "弱方位词条目契约失效：\n  " + "\n  ".join(problems)
    assert seen == set(_WEAK_DIRECTION_VETOES), (
        "弱方位词登记名单与实际不符（新增或删除触发词时同步本名单）："
        f"未登记 {sorted(seen - set(_WEAK_DIRECTION_VETOES))}，"
        f"登记但已无触发词 {sorted(set(_WEAK_DIRECTION_VETOES) - seen)}")
