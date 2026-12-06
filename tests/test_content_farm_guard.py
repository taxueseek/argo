#!/usr/bin/env python3
"""test_content_farm_guard.py — 内容农场判定的正反例（2026-10-23 接线标定）。

## 治什么

`is_content_farm` 2026-10-23 写进 serp_guard 后一度是**死代码**（只被
`is_unusable_url` / `filter_content_farms` 调用，而这两个函数全仓零调用），
直到接线进 `search_pipeline` 的 SERP 过滤才真正生效。

接线前用 5 条正例 + 4 条边界标定，修掉两处判据错误：

  1. **误杀正常文档**：旧判据 `hit_conn >= 4`（序数连接词 ≥4 就判农场）会把
     正常的安装指南判成农场——「首先下载/其次解压/然后运行/接下来配置/
     最后重启」正好 5 个。现在要求同时出现 ≥1 个 AI 套话。
  2. **漏召虚假实测**：旧判据要求标题里「自费 N 元实测」后面跟「最新」，
     而真实的虚假实测标题（「自费5000元实测10款耳机」）不带「最新」。

本文件锁住这两处修正和「真农场能拦、正常内容不误杀」的双向边界。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from serp_guard import is_content_farm, is_unusable_row, is_unusable_url  # noqa: E402

# 流水线稿：序数连接词 + AI 套话同时出现
FARM_CONNECTORS = (
    "https://example-farm.com/a",
    "2026年蓝牙耳机推荐",
    "首先,我们要看音质。其次,降噪很重要。然后,续航也不能忽视。接下来,价格要合理。"
    "最后,总结一下。业内人士表示,消费者认为,数据显示,有望成为爆款。",
)

# 虚假实测：标题带「自费 N 元实测」，且不带「最新」
FARM_FAKE_TEST = (
    "https://spam.example.com/b",
    "自费5000元实测10款耳机",
    "自费5000元实测,看完你就懂了。建议收藏。全解析。必看。",
)

# 正常技术长文
NORMAL_TECH = (
    "https://react.dev/learn",
    "React Hooks 入门",
    "Hooks 让你在不编写 class 的情况下使用 state 以及其他的 React 特性。"
    "useState 返回一个状态值和更新它的函数。",
)

# 正常新闻
NORMAL_NEWS = (
    "https://news.example.com/c",
    "北京长亭科技增资至3.4亿",
    "天眼查App显示,近日北京长亭科技有限公司发生工商变更,注册资本由5000万增至3.4亿。",
)

# 边界：正常安装指南，含 5 个序数连接词但没有 AI 套话——旧判据的误杀点
NORMAL_GUIDE = (
    "https://docs.example.com/d",
    "安装指南",
    "首先下载安装包。其次解压到目标目录。然后运行安装脚本。接下来配置环境变量。最后重启服务。",
)


def test_pipeline_farm_is_flagged():
    assert is_content_farm(*FARM_CONNECTORS) is True


def test_fake_testimony_is_flagged_without_latest_word():
    """「自费 N 元实测」不要求带「最新」——旧判据的漏召点。"""
    assert is_content_farm(*FARM_FAKE_TEST) is True


def test_normal_tech_article_not_flagged():
    assert is_content_farm(*NORMAL_TECH) is False


def test_normal_news_not_flagged():
    assert is_content_farm(*NORMAL_NEWS) is False


def test_normal_guide_with_ordinal_connectors_not_flagged():
    """含 5 个序数连接词的正常文档不得被判农场——旧判据的误杀点。"""
    assert is_content_farm(*NORMAL_GUIDE) is False


def test_unusable_url_covers_both_serp_and_farm():
    """接线用的是 is_unusable_url：SERP 壳与内容农场都要被它拦下。"""
    assert is_unusable_url("https://www.baidu.com/link?url=abc") is True
    assert is_unusable_url(*FARM_CONNECTORS) is True
    assert is_unusable_url(*NORMAL_GUIDE) is False


# ── 引擎显式标注豁免（url_resolved，2026-11-17）──────────────────────────────

def _wechat_row(url: str, **extra) -> dict:
    return {"title": "公众号文章标题", "url": url,
            "snippet": "正文摘要", "source": "wechat_sogou", **extra}


def test_explicit_unresolved_intermediate_link_is_kept():
    """引擎标注 url_resolved=False 的搜狗中间链不得当 SERP 吞掉。

    外部报告（2026-11-16）：--mode fast 下 wechat_sogou 返回 10 条全部带
    weixin.sogou.com/weixin 中间链，被本闸整批吞掉——count=0、errors 为空、
    漏斗 deduped 10 → filtered 0，唯一线索是漏斗差值。fast 档该引擎由此
    必然 0 结果。引擎已显式声明「这是文章条目、URL 是跳转链」，形状判据
    无法区分它与真搜索结果页，只有声明能区分。
    """
    row = _wechat_row("https://weixin.sogou.com/weixin?type=2&query=x&link=abc",
                      url_resolved=False)
    assert is_unusable_row(row) is False


def test_explicit_resolved_row_is_kept():
    """解析成功的行（真实 mp.weixin.qq.com 链接）本就不撞判据，锁住不回归。"""
    row = _wechat_row("https://mp.weixin.qq.com/s/abc", url_resolved=True)
    assert is_unusable_row(row) is False


def test_unmarked_sogou_search_page_still_swallowed():
    """未标注的野生搜狗链照吞——豁免只认显式声明，不放宽形状判据。"""
    assert is_unusable_row(
        _wechat_row("https://weixin.sogou.com/weixin?type=2&query=x")) is True
    assert is_unusable_url(
        "https://weixin.sogou.com/weixin?type=2&query=x") is True


def test_explicit_marked_farm_still_swallowed():
    """显式标注豁免只跳过 SERP/跳转判据：农场判据恒走。"""
    row = {"title": FARM_CONNECTORS[1], "url": FARM_CONNECTORS[0],
           "snippet": FARM_CONNECTORS[2], "source": "x",
           "url_resolved": False}
    assert is_unusable_row(row) is True


def test_escape_hatch_disables_farm_detection(monkeypatch):
    """ARGO_SERP_GUARD=0 时整体关闭（与 SERP 守卫共用同一个逃生门）。"""
    monkeypatch.setenv("ARGO_SERP_GUARD", "0")
    assert is_content_farm(*FARM_CONNECTORS) is False


def test_pipeline_imports_the_wired_entry():
    """接线回归：search_pipeline 必须 import is_unusable_row（条目级闸，含农场判定）。

    这条钉的是「实现好了但没接线」这个形态——2026-10-23 之前
    is_unusable_url 全仓零调用，判定写好了也等于没写。
    2026-10-28 升级为 is_unusable_row：issue #29 口径 B（url_kind: none 只豁免
    空 url 判壳页），农场判定不豁免。
    """
    sp_src = (SCRIPTS / "search_pipeline.py").read_text(encoding="utf-8")
    ps_src = (SCRIPTS / "pipeline_stages.py").read_text(encoding="utf-8")
    assert "run_serp_and_dedupe" in sp_src and "is_unusable_row" in ps_src, \
        "search_pipeline / pipeline_stages 未接线条目级内容农场过滤"
    assert "is_serp_or_jump_url as _is_serp" not in (sp_src + ps_src), \
        "仍在使用只管 SERP 的旧入口，内容农场判定被绕过"
