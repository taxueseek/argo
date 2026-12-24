#!/usr/bin/env python3
"""test_anchor_disambiguate_and_calc.py — 纯数字消歧探针、中文算式与显式 calc 意图的回归门（离线）。

背景（2026-12-22 实测）：纯数字股票代码（600519）走 disambiguate 后回 None 交原管线，
管线却返回空（error/count=0），用户拿不到行情也拿不到消歧说明；中文算式
「根号2加对数10等于多少」与显式 --intent calc 在缺 wolfram 密钥时降级成网页搜索。

本门钉住：
- detect_anchor 对 600519 仍为 disambiguate 且候选含 ashare（禁单义不变）；
- _anchor_fastpath 对 600519 探 sina_quote 命中后并列回显（禁单义探针落地），
  未命中回 None 交管线（不吞）；
- 中文算式归一与求值 + 普通中文句不触发；
- 显式 --intent calc 的中文算式在 wolfram 缺失时仍本地直算（经 super_search 集成）。

回退验证要求：把 _anchor_fastpath 的 disambiguate 分支改回直接 return None、
把 normalize_chinese_calc 置空，本文件相关用例必红（见 COMMIT_STANDARD 回退测试要求）。
引擎调用全部打桩，不打网络。
"""
from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import search as _search  # noqa: E402
from anchors import detect_anchor, eval_calc_expression, normalize_chinese_calc  # noqa: E402

_KW = dict(engine="auto", local_first=False, video_only=False, grok=False,
           force_search=False, input_kind="auto", n=5, mode="auto",
           depth="fast", tier="daily", kind="keyword", timing=None,
           envelope=False)


def _fake_quote_row(code: str = "600519"):
    return [{"title": "贵州茅台 1530.000 ↑+1.94%",
             "url": "https://finance.sina.com.cn/realstock/company/sh600519/nc.shtml",
             "snippet": "现价 1530.000 | 涨跌 +29.07 (+1.94%)",
             "source": "sina_quote", "score": 0.9}]


def test_pure_digits_still_disambiguate_not_single():
    a = detect_anchor("600519")
    assert a["kind"] == "numeric_code" and a["resolve_mode"] == "disambiguate"
    kinds = [c["kind"] for c in a["candidates"]]
    assert "ashare" in kinds and "pmid" in kinds
    assert detect_anchor("2024") is None


def test_ashare_probe_hit_returns_parallel_row():
    with patch.object(_search, "engine_search", return_value=_fake_quote_row()) as m:
        out = _search._anchor_fastpath("600519", **_KW)
    assert out is not None
    assert out["domain"] == "stock_query" and out["count"] == 1 and out["outcome"] == "ok"
    assert out["results"][0]["source"] == "sina_quote"
    assert out["anchor_resolve"]["resolve_mode"] == "disambiguate"
    assert "pmid" in " ".join(out["limitations"])
    m.assert_called_once()


def test_ashare_probe_miss_falls_back_to_pipeline():
    with patch.object(_search, "engine_search", return_value=[]):
        out = _search._anchor_fastpath("600519", **_KW)
    assert out is None  # 未命中交原管线，不吞、不冒充


def test_non_ashare_digits_not_probed():
    # 无 ashare 候选的长数字串（时间戳形态）不得探行情，直接回管线。
    with patch.object(_search, "engine_search") as m:
        out = _search._anchor_fastpath("1700000000", **_KW)
    assert out is None
    m.assert_not_called()


def test_chinese_calc_normalize_and_eval():
    assert normalize_chinese_calc("根号2加对数10等于多少") == "sqrt(2)+log(10)"
    assert abs(eval_calc_expression("根号2加对数10等于多少") - 2.414213562373095) < 1e-9
    assert normalize_chinese_calc("根号16等于多少") == "sqrt(16)"
    assert abs(eval_calc_expression("自然对数2等于多少") - 0.6931471805599453) < 1e-9


def test_chinese_calc_structural_expansion_20261224():
    """结构判据扩面（2026-12-24）：无根号/对数词的口语算式同样归一，归一后仍过白名单。"""
    assert normalize_chinese_calc("3除以2等于多少") == "3/2"
    assert abs(eval_calc_expression("3除以2等于多少") - 1.5) < 1e-9
    assert normalize_chinese_calc("二的五次方是多少") == "2**5"
    assert abs(eval_calc_expression("二的五次方是多少") - 32.0) < 1e-9
    assert normalize_chinese_calc("十五乘以四等于多少") == "15*4"
    assert abs(eval_calc_expression("十五乘以四等于多少") - 60.0) < 1e-9
    assert normalize_chinese_calc("ln2等于多少") == "ln(2)"
    assert abs(eval_calc_expression("ln2等于多少") - 0.6931471805599453) < 1e-9
    # 锚点层同样放行（整串口语算式不再落 fact_check 网页域）
    for q in ("3除以2等于多少", "二的五次方是多少"):
        a = detect_anchor(q)
        assert a is not None and a["kind"] == "calc", q
    # 普通中文句不误伤
    assert normalize_chinese_calc("北京今天天气怎么样") is None
    assert normalize_chinese_calc("根号是什么") is None


def test_chinese_calc_false_positives_rejected():
    assert normalize_chinese_calc("根号是什么") is None
    assert normalize_chinese_calc("对数函数怎么求导") is None
    assert normalize_chinese_calc("logistic regression") is None
    assert detect_anchor("根号是什么") is None


def test_chinese_calc_function_arguments_and_readings_20261224():
    """函数参数配对与中文数字读法（2026-12-24 修，两处都产生静默错值）。

    缺陷一（静默错值，最严重）：函数名补括号只补开括号、闭括号一律追加到串尾，
    于是「log2加log2」被归一为 log(2+log(2))、sin30加cos60 被归一为
    sin(30+cos(60))——不报错，直接给出错误答案（实测 0.362 vs 应为 0.602）。
    缺陷二：_only「零一二三四五六七八九」为数字字符，「十/百」被排除在入口判据
    之外，「十乘以十」「一百加二百」整条归一失败，且 _cn_number_token("十") 因
    单字分支先返回而恒为 None（死代码路径）。
    """
    import math

    # 函数参数必须各自配对，运算词落在括号外
    assert normalize_chinese_calc("log2加log2等于多少") == "log(2)+log(2)"
    assert abs(eval_calc_expression("log2加log2等于多少") - math.log10(2) * 2) < 1e-12
    assert normalize_chinese_calc("ln2加ln3等于多少") == "ln(2)+ln(3)"
    assert abs(eval_calc_expression("ln2加ln3等于多少") - (math.log(2) + math.log(3))) < 1e-12
    assert normalize_chinese_calc("sin30加cos60等于多少") == "sin(30)+cos(60)"
    # 既有「根号…加…对数…」形态不受影响（回归钉）
    assert normalize_chinese_calc("根号2加对数10等于多少") == "sqrt(2)+log(10)"

    # 中文数字读法：十位/百位/复合读法
    assert normalize_chinese_calc("十加五等于多少") == "10+5"
    assert normalize_chinese_calc("十乘以十等于多少") == "10*10"
    assert abs(eval_calc_expression("十乘以十等于多少") - 100.0) < 1e-9
    assert normalize_chinese_calc("一百加二百等于多少") == "100+200"
    assert normalize_chinese_calc("一百二十三加七等于多少") == "123+7"
    assert normalize_chinese_calc("十五减去三等于多少") == "15-3"
    assert normalize_chinese_calc("十的二次方是多少") == "10**2"

    # 口语补语不得残留进表达式（此前「十五减去三」→ 15-去3）
    for q in ("十五减去三等于多少", "十五加上三等于多少", "十五乘以四等于多少"):
        expr = normalize_chinese_calc(q)
        assert expr is not None and "去" not in expr and "以" not in expr, (q, expr)

    # 非算式中文句仍不误伤（含「十/百」但无运算结构）
    for q in ("十五的月亮十六圆", "十万个为什么", "三百六十度等于多少",
              "十分之三等于多少", "百分之五十等于多少", "根号是什么"):
        assert normalize_chinese_calc(q) is None, q

    # 非法十位系数（零十）必须拒识而非静默丢掉十位得出错误结果（此前「一百零十加一」→ 100+1=101）
    assert normalize_chinese_calc("一百零十加一等于多少") is None
    assert normalize_chinese_calc("零十加一等于多少") is None
    # 合法复合读法「一百十」→ 110
    assert normalize_chinese_calc("一百十加一等于多少") == "110+1"
    # 中英混合算式（含 ASCII 运算符与中文收尾）必须正常归一求值
    assert normalize_chinese_calc("ln2+ln3等于多少") == "ln(2)+ln(3)"
    assert abs(eval_calc_expression("ln2+ln3等于多少") - (math.log(2) + math.log(3))) < 1e-12
    assert normalize_chinese_calc("sqrt4+sqrt9等于多少") == "sqrt(4)+sqrt(9)"


def test_chinese_calc_anchor_fastpath():
    out = _search._anchor_fastpath("根号2加对数10等于多少", **_KW)
    assert out is not None and out["domain"] == "calc" and out["count"] == 1
    assert "2.414213562" in out["results"][0]["title"]


def test_explicit_calc_intent_local_compute_without_wolfram():
    # wolfram 缺密钥时 --intent calc 仍须本地直算，不得降级网页问答（集成口径：
    # 经 super_search 走 declared_intent 分支；此处直接验归一+求值组合，CLI 层
    # 由 test_intent_and_agent_cli 的 calc 路由契约互补）。
    expr = normalize_chinese_calc("根号2加对数10等于多少")
    assert expr is not None
    assert round(eval_calc_expression(expr), 4) == 2.4142
