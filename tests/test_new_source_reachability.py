#!/usr/bin/env python3
"""test_new_source_reachability.py — 新专源「声明即可达」检查（2026-09-13 新增）。

## 守的是什么缺陷

批次九新增 25 个免密钥源，全部通过收录检查（health+quality pass）、
`--engine` 显式调用也能出结果，但**日常自动路由里永远轮不到它们**：

  - `combo_budget` 在 auto/balanced 只留 3 个引擎、fast 只留 2 个；
  - 新源声明在 combo 后排（位次 3~6），截断时被整段裁掉。

实测（加检查前的真实输出）：
  「海洋物种观测」→ combo=[gbif, wikipedia]（obis/worms 不在）
  「电视剧 元数据」→ combo=[imdb, douban_movie]（tvmaze 不在）
  「音乐 艺人」   → combo=[itunes, musicbrainz]（deezer/listenbrainz 不在）

这与批次九已修的「准入粘滞 bug」是**同一症状、不同成因**：引擎装好了、
没坏、也没被拉黑，只是路由根本没带上它。任一检查只看单层（health/quality/
blocked）时，这类「跨层结论不一致」不会被发现。

## 判据

对每个「声明了待接入新专源」的域，检查该源落在**本模式预算之内**
（即它确实会参与自动路由）。同时检查既有源不被挤掉——这是用 must_keep
顶位的反例（实测会把 douban_movie/musicbrainz 挤出，属净回归）。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

# 域 → 该域声明待接入的新专源。
# **唯一来源**：直接读 route._VERTICAL_NEW_SOURCE，不再在测试里复制一份。
# 复制版是本检查最大的漏洞——测试锁的是自己抄的表，生产表改了它不知道。
# 旧版更用 `assert f'"{domain}"' in inspect.getsource(route)` 冒充一致性校验：
# 那只是子串匹配，把表整段删掉也能通过（域名字还在注释里）。
def _new_sources() -> dict[str, tuple[str, ...]]:
    import route
    return {k: tuple(v) for k, v in route._VERTICAL_NEW_SOURCE.items()}


# 模块级展开（parametrize 需在收集期取值），来源仍是 route 的来源
NEW_SOURCES: dict[str, tuple[str, ...]] = _new_sources()


def _cfg():
    return yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))


def _domain_combo(name: str) -> list[str]:
    for d in _cfg().get("domains") or []:
        if isinstance(d, dict) and d.get("name") == name:
            return list(d.get("engines_combo") or [])
    return []


def _enabled(name: str) -> set[str]:
    """该域 combo 内 enabled 且非 research_only 的引擎（日常可用集）。"""
    from engine_policy import get_engine_tier
    return {e for e in _domain_combo(name) if get_engine_tier(e) != "research_only"}


@pytest.fixture(scope="module")
def new_sources():
    """模块级 NEW_SOURCES 的镜像，便于检查来源未被清空。"""
    return _new_sources()


class TestNewSourcesReachable:
    """每个新专源必须落在**默认模式**（auto/balanced）的预算内。

    为什么只锁 auto/balanced、不强求 fast：
    fast 的契约是低延迟（`_apply_intent_parallelism` 在该模式下强制串行），
    而 medical/film_search/book_search 的新源声明在位次 6 —— 要塞进 fast 的
    预算 2 需要 4 个加槽，等于把 fast 变成 6 引擎串行，直接违背模式意图。
    故 fast 下允许新源缺席（用户显式要快就给快），
    但**默认模式必须可达**，否则等于「装了没通电」。
    下面另有 test_fast_mode_not_bloated 锁定 fast 不被加槽拖爆。
    """

    @pytest.mark.parametrize("domain", sorted(NEW_SOURCES))
    @pytest.mark.parametrize("mode,depth", [("auto", "balanced"), ("deep", "deep")])
    def test_new_source_within_budget(self, domain, mode, depth):
        from engine_policy import filter_combo_by_policy
        # 注意：这里的 combo 用**声明顺序**，与 route 的加槽额度同计算方式
        # （额度按声明位次算，见 route._apply_policy_with_new_source_slots）。
        # 旧版写成 `if e in _enabled(domain) or True`——`or True` 让 enabled
        # 过滤彻底失效，于是「引擎未启用/已下线」这类问题在本检查下不可见。
        combo = [e for e in _domain_combo(domain) if e in _enabled(domain)]
        # 复刻 route 的加槽计算方式
        pending = [e for e in NEW_SOURCES[domain] if e in combo]
        assert pending, f"{domain} 的声明新源不在 combo 中：{NEW_SOURCES[domain]}"
        from engine_policy import combo_budget
        base = combo_budget(mode=mode, depth=depth, context="search") or len(combo)
        deepest = max(combo.index(e) + 1 for e in pending)
        # 与 route 同计算方式：fast/budget 或 depth=fast 上限 2（串行，加槽直接乘延迟），
        # 其余 4（并行，加槽不显著拖慢）
        cap = 2 if (mode in ("fast", "budget") or depth == "fast") else 4
        extra = min(max(deepest - base, 0), cap)
        kept = filter_combo_by_policy(combo, mode=mode, depth=depth,
                                      context="search", budget_extra=extra)
        for e in pending:
            assert e in kept, (
                f"{domain}/{mode}/{depth}：新专源 {e} 未落在预算内"
                f"（combo={combo} 位次={combo.index(e)} budget={base}+{extra} "
                f"kept={kept}）——引擎装了但路由不带它"
            )


class TestExistingSourcesNotEvicted:
    """加槽必须是「扩容」而非「顶位」：既有可用源不得被挤掉。"""

    @pytest.mark.parametrize("domain", sorted(NEW_SOURCES))
    def test_no_existing_source_lost(self, domain):
        from engine_policy import combo_budget, filter_combo_by_policy
        combo = _domain_combo(domain)
        base = combo_budget(mode="auto", depth="balanced", context="search")
        before = filter_combo_by_policy(combo, mode="auto", depth="balanced",
                                        context="search")
        pending = [e for e in NEW_SOURCES[domain] if e in combo]
        deepest = max(combo.index(e) + 1 for e in pending)
        extra = min(max(deepest - base, 0), 4)
        after = filter_combo_by_policy(combo, mode="auto", depth="balanced",
                                       context="search", budget_extra=extra)
        lost = [e for e in before if e not in after]
        assert not lost, (
            f"{domain}：加槽后既有源被挤掉 {lost}——"
            f"应扩容（extra）而非用 must_keep 顶位"
        )


class TestVerticalKeepMapConsistency:
    """route 的加槽表与 config 声明必须一致（防手改漂移）。"""

    def test_declared_sources_exist_in_config(self):
        for domain, engs in NEW_SOURCES.items():
            combo = _domain_combo(domain)
            assert combo, f"{domain} 在 config 中不存在"
            for e in engs:
                assert e in combo, f"{domain} 声明新源 {e}，但不在其 combo 中"

    def test_route_table_is_the_single_source(self, new_sources):
        """本文件的判据必须来自 route 的来源，且来源非空。

        旧版用 `inspect.getsource(route)` 子串检查冒充一致性校验：把
        `_VERTICAL_NEW_SOURCE` 整段删掉，只要域名字还出现在注释里就照样通过。
        现在直接读来源对象，删表即失败。
        """
        assert new_sources, "route._VERTICAL_NEW_SOURCE 为空——加槽机制被移除"
        assert set(new_sources) == set(NEW_SOURCES)


class TestProbeActuallyRoutesToNewSource:
    """路由级探针：声明了新专源的域，用典型查询真的要把该源选出来。

    注意边界：本类只验证「查询 → 域 → combo」这一段，不发起网络请求，也不
    验证上游可达与解析。新源的网络可达性靠 `engine_validate --stage health`
    与 live 探针，别把这里的绿色当成「源一定能出结果」。

    上面的 test_new_source_within_budget 只在**策略函数**层面复刻计算方式，它
    无法发现「域根本没被任何 pattern 选中」（kor_law 的实例：引擎声明齐全、
    能 --engine 单跑，但没有任何 pattern 能把查询送进它所在的域，于是永远
    --engine 才可达）。这一层补的正是「路由真跑一遍」。
    """

    PROBES = {
        "species_search": ("海洋物种",),
        "medical": ("疫情 暴发",),
        "book_search": ("德语 图书 联合目录",),
        "film_search": ("意大利 电视剧",),
        "sports_search": ("F1 积分榜", "德甲 赛程"),
        "org_entity": ("研究机构 标识",),
        "media_search": ("独立音乐 艺人",),
        # 2026-09-16：五个免密钥国内源的端到端探针
        "hot_trending": ("微博热搜", "抖音热榜"),
        "cn_tech_community": ("技术博客",),
        "financial_news": ("财经",),
        "weather_query": ("上海天气",),
        # 2026-09-17：国际新闻实时流 + 声明核验两个新域的端到端探针。
        # 2026-11-11：三家 RSS 改归 world_news 后是**语言绑定族**——中文查询
        # 会按语言互斥把只声明 en 的源全部摘掉，退到通用兜底（设计如此，
        # 见 _filter_lang_bound_family），所以探针改用英文问法。判定点是
        # 「域选对了、源在 combo 里、语言匹配时真的被选中」。
        "intl_news_flash": ("world news today",),
        "claim_check": ("疫苗谣言 是不是真的",),
        # 2026-09-19：academic 域接入 local_pubmed（修复）+ core（新增）。
        # 探针须落在 academic 且能选出新源——auto/balanced 档实测为
        # [arxiv, openreview, biorxiv, local_pubmed, core]。
        # 注意别用中医/生物词：CRISPR、基因编辑等会被 protein_search 域
        # 先截走（那里有 uniprot/pubchem），探针就测不到本域的接线了。
        "academic": ("machine learning survey", "文献综述 论文"),
        # 2026-09-21：soil_agri 接入 openfoodfacts（食品成分库，补 usda 的
        # 单一国别）。探针须落在本域，所以用「土壤/农业」词——用「食品」
        # 命不中本域 patterns（域只声明了土壤/农业两组）。
        "soil_agri": ("土壤属性", "农业 作物"),
        # 2026-10-26：skill_search 接入 explainx + skills.sh（都带安装量口径）。
        # 探针用英文技能词——「技能 市场 目录」这类纯中文词会被 TF-IDF 拉去
        # chinese_general（实测），而 dsh_plugin_search 只认 dsh/deepseek
        # harness + 插件，故英文词能稳定落在本域并选出新源。
        "skill_search": ("agent skills", "claude skills 市场"),
        # 2026-11-10（76c00df）：dataset_search 接入 kaggle（免认证数据集库，
        # 补 datacite/zenodo 的「可直接下载」层）。探针用「数据集」——本域
        # patterns 的中文主词，稳定落域并选出新源。
        "dataset_search": ("数据集 下载", "climate dataset"),
        # 2026-11-11：hf_datasets 接入 dataset_search（位次 4）。探针沿用
        # 「数据集 下载」与加一条 HF 专名问法——两条都要选出 hf_datasets。
        "package_search": ("maven central guava", "Newtonsoft.Json nuget"),
        # 2026-11-10（d00df55）：semantic_discovery 接入 mojeek + mwmbl
        # （独立索引，补 exa/anysearch 的大厂依赖）。探针用「有哪些值得关注」
        # ——本域中文主词，英文「find me」类同义。
        "semantic_discovery": ("有哪些值得关注 行业格局", "find me emerging tools"),
        # 2026-11-11：cisa_alerts 接入 security_search（位次 4，加槽扩容）。
        # 探针用中文自然语言漏洞问法——本域 patterns 的主入口，nvd 会在语言
        # 降级里让位，cisa_alerts 不受影响，正好验证「加了槽真的被选中」。
        "security_search": ("log4j 漏洞 影响", "CVE-2024-38077 漏洞"),
        # 2026-11-11：eng_blogs 接入 english_tech（位次 3）。探针用本域新补的
        # 英文架构博客 pattern，稳定落域并选出聚合源。
        "english_tech": ("engineering blog architecture",),
        # 2026-12-11（8b84c78）：x_nitter 接入 social（位次 7，加槽扩容）。
        # 探针用本域 pattern 主词「社区讨论」，稳定落域；平台原生信号会先选
        # fxtwitter，这里只验证加槽把 x_nitter 带进组合。
        "social": ("社区讨论 口碑",),
        # 2026-12-29：三域免密钥官方直连源补位
        "anime_encyclopedia": ("进击的巨人 动漫", "鬼灭之刃 动漫"),
        "chem_search": ("aspirin 分子式", "阿司匹林 分子式"),
        "vehicle_data": ("Toyota Camry 2024 召回", "丰田凯美瑞 2024 召回"),
        # 2026-12-29：wechat_search 接入公众号文章直连（site 下推 + 元数据富化）
        "wechat_search": ("公众号 大模型", "微信公众号 固态电池"),
    }

    @pytest.fixture(autouse=True)
    def _ignore_local_admission(self, monkeypatch):
        """路由探针只看「查询 → 域 → combo」这一段；本机准入黑名单（某次探活
        失败留下的 blocked）不该让这道门变红。准入本身由 engine_admission 的
        用例覆盖。"""
        import engine_admission
        monkeypatch.setattr(engine_admission, "is_blocked", lambda *a, **k: False)

    @pytest.mark.parametrize("domain", sorted(NEW_SOURCES))
    def test_probe_lands_in_domain_and_selects_new_source(self, domain):
        import route
        probes = self.PROBES.get(domain)
        assert probes, f"{domain} 没有登记端到端探针——新增域必须补一条"
        for q in probes:
            d = route.route_query(q, mode="auto", depth="balanced")
            chosen = list(d.get("engines") or [])
            want = [e for e in NEW_SOURCES[domain] if e in _domain_combo(domain)]
            hit = [e for e in want if e in chosen]
            assert hit, (
                f"查询「{q}」未选中 {domain} 的新专源 {want}："
                f"实际域={d.get('domain')} 引擎={chosen} "
                f"reason={d.get('reason')}——引擎装了但路由不带它"
            )


class TestFastModeNotBloated:
    """fast 模式不得因加槽而膨胀（保障模式契约：低延迟）。"""

    @pytest.mark.parametrize("domain", sorted(NEW_SOURCES))
    def test_fast_combo_stays_small(self, domain):
        from engine_policy import combo_budget, filter_combo_by_policy
        combo = _domain_combo(domain)
        base = combo_budget(mode="fast", depth="fast", context="search")
        pending = [e for e in NEW_SOURCES[domain] if e in combo]
        deepest = max(combo.index(e) + 1 for e in pending)
        cap = 2  # fast 档上限
        extra = min(max(deepest - base, 0), cap)
        kept = filter_combo_by_policy(combo, mode="fast", depth="fast",
                                      context="search", budget_extra=extra)
        assert len(kept) <= base + 2, (
            f"{domain}: fast 模式 combo 被加槽撑到 {len(kept)} 个 "
            f"（base={base}+extra={extra}）——fast 契约是低延迟，串行下会拖慢"
        )


# ── 全仓「位置性休眠」台账（防循环信任）────────────────────────────────────────
# 上面所有判据都以 route._VERTICAL_NEW_SOURCE 为唯一来源——这有个盲区：
# 表里漏掉的源，检查连「该查它」都不知道（jikan/listenbrainz 实测漏网：
# auto 预算 3、声明位次 4/5、不在加槽表 → 日常路由永不可达，而本文件当时
# 全绿）。本节把「哪些引擎落在它出现的每一个域的预算外」变成显式台账：
# 新增休眠引擎必须自觉登记（接线或写明原因），接线后休眠解除必须撤账。
# ── 全仓「位置性休眠」台账（防循环信任）────────────────────────────────────────
# 2026-11-10：台账真源与盘点判定迁回生产侧 scripts/dormant_ledger.py（单一真源，
# sync_backends.check() 与本文件双消费）——此前判定只在全量 pytest 红，接引擎或
# 调域 combo 的人不跑全量就看不见。本节只保留对断言与文案。
from dormant_ledger import (  # noqa: E402
    DORMANT_ALLOWLIST as _DORMANT_ALLOWLIST,
    dormant_engines as _dormant_engines,
)


class TestDormantEngineLedger:
    """休眠引擎集合必须与台账严格相等（防「装了没通电」静默增长）。"""

    def test_dormant_matches_ledger(self):
        dormant = _dormant_engines()
        unknown = sorted(set(dormant) - set(_DORMANT_ALLOWLIST))
        stale = sorted(set(_DORMANT_ALLOWLIST) - set(dormant))
        assert not unknown, (
            "新增位置性休眠引擎未登记台账：" + ", ".join(unknown) + "；明细："
            + "; ".join(f"{e}@{dormant[e]}" for e in unknown)
            + "。要么接进 route._VERTICAL_NEW_SOURCE，"
            "要么在 _DORMANT_ALLOWLIST 写明原因"
        )
        assert not stale, (
            "台账过期（这些引擎已不休眠，请从 _DORMANT_ALLOWLIST 撤账）："
            + ", ".join(stale)
        )

    def test_ledger_entries_have_reasons(self):
        for e, reason in _DORMANT_ALLOWLIST.items():
            assert reason and reason.strip(), f"台账条目 {e} 缺原因说明"


class TestSqueezedNewSourceStillPinned:
    """新源「还在 combo 里、只是被自适应重排挤出预算窗口」也必须保底。

    2026-09-16 wallstreetcn 实测（route_policy._apply_policy_with_new_source_slots
    docstring 记载）：声明位次 3 = auto/balanced 预算 3，被重排挤到 eastmoney
    之后而落选。旧条件 `e not in engines_combo and e not in keep` 对「没被摘掉、
    只是排到窗口外」的源不触发补回，而声明位次恰等于预算时 extra 也是 0——
    两处保护同时失效，源被预算静默截断。该行为变更随 v2.16.0 发布提交
    （0647a33）入库但发布说明未提及，本用例把它钉成显式契约。
    回退验证：把 route_policy.py 的 live 过滤条件改回
    `e not in engines_combo and e not in keep`，本测试必挂。
    """

    def test_squeezed_but_present_new_source_is_pinned(self):
        from route_policy import _apply_policy_with_new_source_slots

        domain = {
            "name": "financial_news",
            "engines_combo": ["wallstreetcn", "eastmoney", "jin10_flash", "cls_telegraph"],
        }
        # 自适应重排后的 combo：wallstreetcn 仍在其中，只是被挤到预算窗口之外
        combo = ["eastmoney", "jin10_flash", "cls_telegraph", "wallstreetcn"]
        out = _apply_policy_with_new_source_slots(
            domain, combo, mode="auto", depth="balanced", context="search", enabled=None)
        assert "wallstreetcn" in out, (
            f"被重排挤出窗口的新专源必须被 must_keep 保底，实际 {out}")
        # 保底不得把既有源挤出窗口外（腾位只发生在预算内）
        assert "eastmoney" in out, f"既有主源不得被保底逻辑挤掉，实际 {out}"

    def test_missing_new_source_still_pinned(self):
        """反例对照：新源被前置裁剪整个摘掉时，旧逻辑本就补回——修复不得回退此能力。"""
        from route_policy import _apply_policy_with_new_source_slots

        domain = {
            "name": "financial_news",
            "engines_combo": ["wallstreetcn", "eastmoney", "jin10_flash", "cls_telegraph"],
        }
        combo = ["eastmoney", "jin10_flash", "cls_telegraph"]  # wallstreetcn 被族去重摘掉
        out = _apply_policy_with_new_source_slots(
            domain, combo, mode="auto", depth="balanced", context="search", enabled=None)
        assert "wallstreetcn" in out, (
            f"被摘掉的新专源必须补回（v2.16.0 前既有能力），实际 {out}")
