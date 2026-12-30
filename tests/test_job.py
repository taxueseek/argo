#!/usr/bin/env python3
"""job.py 求职搜索测试：地区展开、三级判定、白名单校验、时效标记。

单元测试无网络依赖；live 集成测试在 API key 存在时执行（用于回归「精确率」
声明，避免 SKILL.md 中的实测数据不可复现）。
"""
import os
import sys
from datetime import date, timedelta

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "scripts"))
import job  # noqa: E402


# ── 地区展开 ────────────────────────────────────────────────────────────

class TestRegionWords:
    def test_district_expansion(self):
        """昆山（县级市）→ 昆山 + 苏州 + 江苏。"""
        w = job.region_words("昆山")
        assert "昆山" in w and "苏州" in w and "江苏" in w

    def test_city_expansion(self):
        """成都（地级市）→ 含各区县。"""
        w = job.region_words("成都")
        assert "成都" in w and "武侯" in w and "四川" in w

    def test_province_expansion(self):
        """四川（省）→ 覆盖各地市。"""
        w = job.region_words("四川")
        assert "四川" in w and "成都" in w

    def test_overseas_country(self):
        """新加坡 → 中英文展开。"""
        w = job.region_words("新加坡")
        assert "新加坡" in w and "Singapore" in w

    def test_overseas_city(self):
        """Tokyo → 东京 + 日本。"""
        w = job.region_words("Tokyo")
        assert "Tokyo" in w and "日本" in w

    def test_single_char_filtered(self):
        """单字词过滤（避免「东」误判其他地名）。"""
        assert all(len(x) >= 2 for x in job.region_words("昆山"))


class TestIsOverseas:
    def test_country(self):
        assert job.is_overseas("新加坡") is True
        assert job.is_overseas("日本") is True

    def test_domestic(self):
        assert job.is_overseas("昆山") is False
        assert job.is_overseas("苏州") is False


# ── 三级判定 ────────────────────────────────────────────────────────────

class TestJudge:
    WORDS = ["昆山", "苏州", "江苏"]

    def test_title_hit_l1(self):
        item = {"title": "工艺工程师-昆山沪光汽车电器招聘", "url": "https://www.zhipin.com/job_detail/x", "snippet": ""}
        assert job.judge(item, self.WORDS)[0] == 1

    def test_gov_source_l2(self):
        """政府源：无标题命中时给 L2 而非剔除。"""
        item = {"title": "工艺工程师-职位详细", "url": "https://hrss.suzhou.gov.cn/szxyyc/job/show-1.html", "snippet": ""}
        assert job.judge(item, self.WORDS)[0] == 2

    def test_gov_source_title_l1(self):
        item = {"title": "昆山招聘-苏州人社局", "url": "https://hrss.suzhou.gov.cn/job/1.html", "snippet": ""}
        assert job.judge(item, self.WORDS)[0] == 1

    def test_snippet_head_l2(self):
        """摘要头部命中（职位信息块）→ L2 保留。"""
        item = {"title": "工艺工程师", "url": "https://www.zhipin.com/job_detail/x",
                "snippet": "20-25K 工艺工程师 昆山 3-5年 本科 电路设计"}
        assert job.judge(item, self.WORDS)[0] == 2

    def test_snippet_tail_l3_strict_dropped(self):
        """公司简介/福利文本含地区词（v1 假阳性场景）→ L3，严格模式剔除。"""
        item = {"title": "工艺工程师", "url": "https://www.zhipin.com/job_detail/x",
                "snippet": "五险一金 节日福利 带薪年假 弹性工作 团队建设 定期体检 员工培训 "
                            "包吃包住 补充医疗保险 绩效奖金 年终奖 交通补贴 住房补贴 通讯补贴 "
                            "加班补助 高温补贴 采暖补贴 餐饮补贴 全勤奖 工龄奖 季度奖 半年奖 "
                            "十三薪 十四薪 员工旅游 生日福利 节日礼品 免费班车 免费食堂 免费停车。"
                            "公司是昆山半导体行业协会会长单位，总部位于上海。"}
        level, _ = job.judge(item, self.WORDS)
        assert level == 3

    def test_no_hit_l0(self):
        item = {"title": "工艺工程师", "url": "https://www.zhipin.com/job_detail/x",
                "snippet": "负责新产品导入，工艺优化。"}
        assert job.judge(item, self.WORDS)[0] == 0

    def test_no_city_all_l1(self):
        """无 --city 时全部 L1。"""
        item = {"title": "anything", "url": "https://x.com/1", "snippet": ""}
        assert job.judge(item, [])[0] == 1


# ── 白名单后置校验 ─────────────────────────────────────────────────────

class TestNorm:
    def test_core_platform(self):
        r = job._norm({"title": "t", "url": "https://www.zhipin.com/job_detail/x", "snippet": ""})
        assert r is not None and r["platform"] == "BOSS直聘"

    def test_extra_domain(self):
        r = job._norm({"title": "t", "url": "https://www.jobcn.com/job/1", "snippet": ""})
        assert r is not None and r["platform"] == "卓博人才网"

    def test_yingjiesheng_domain(self):
        """应届生求职网（校园招聘）白名单。"""
        r = job._norm({"title": "t", "url": "https://m.yingjiesheng.com/jobdetail/170536434", "snippet": ""})
        assert r is not None and r["platform"] == "应届生求职网"

    def test_gov_domain_in_whitelist(self):
        """白名单内政府域 → 具体标签优先。"""
        r = job._norm({"title": "t", "url": "https://hrss.suzhou.gov.cn/job/1", "snippet": ""})
        assert r is not None and r["platform"] == "苏州人社局"

    def test_gov_domain_generic(self):
        """白名单外政府域 → 通用人社局标签。"""
        r = job._norm({"title": "t", "url": "https://hrss.guangzhou.gov.cn/job/1", "snippet": ""})
        assert r is not None and r["platform"] == "人社局/政府"

    def test_free_domain(self):
        r = job._norm({"title": "t", "url": "https://remotive.com/remote-jobs/sales/1", "snippet": ""})
        assert r is not None and r["platform"] == "Remotive"

    def test_ashby_domain(self):
        r = job._norm({"title": "t", "url": "https://jobs.ashbyhq.com/notion/abc123", "snippet": ""})
        assert r is not None and r["platform"] == "Ashby"

    def test_unknown_domain_dropped(self):
        """非白名单 URL（v1 byted site: 混入场景）→ 剔除。"""
        assert job._norm({"title": "t", "url": "https://m.qcc.com/jobdetail/1", "snippet": ""}) is None
        assert job._norm({"title": "t", "url": "https://jy.scu.edu.cn/job/1", "snippet": ""}) is None

    def test_remoteok_uppercase_domain(self):
        """remoteOK.com 大写域名（实测）大小写不敏感匹配。"""
        r = job._norm({"title": "t", "url": "https://remoteOK.com/remote-jobs/x", "snippet": ""})
        assert r is not None and r["platform"] == "RemoteOK"

    def test_trusted_skips_whitelist(self):
        """trusted 直连源（SimplifyJobs/JobSpy/mcp-jobs）跳过白名单校验。"""
        r = job._norm({"title": "t", "url": "https://job-boards.greenhouse.io/captivation/jobs/1",
                       "snippet": "", "trusted": True, "_platform": "SimplifyJobs"})
        assert r is not None and r["platform"] == "SimplifyJobs"

    def test_new_domains_2026(self):
        """v4 新白名单：军队人才网/教育部公招/人社部（实测可达）。"""
        for url, label in [
                ("https://81rc.81.cn/job/1", "军队人才网"),
                ("https://jybzp.chsi.com.cn/zp/1", "教育部直属单位公招"),
                ("https://www.mohrss.gov.cn/x/1", "人社部事业单位招聘")]:
            r = job._norm({"title": "t", "url": url, "snippet": ""})
            assert r is not None and r["platform"] == label

    def test_date_extracted(self):
        r = job._norm({"title": "t", "url": "https://www.zhipin.com/job_detail/x",
                       "snippet": "发布时间：2026-08-01 岗位职责"})
        assert r["date"] == "2026-08-01"


# ── 时效 ────────────────────────────────────────────────────────────────

class TestFreshness:
    def test_extract_date_field(self):
        assert job.extract_date({"date": "2026-08-06"}) == "2026-08-06"
        assert job.extract_date({"publishedDate": "2026-08-06T07:15:58Z"}) == "2026-08-06"

    def test_extract_date_snippet(self):
        assert job.extract_date({"snippet": "更新时间 2026-7-1 电子工程师"}) == "2026-07-01"

    def test_no_date(self):
        assert job.extract_date({"snippet": "无日期"}) == ""

    def test_ts2date(self):
        """unix 时间戳 → 日期；非时间戳原样截断。"""
        assert job._ts2date("1750000000") == "2025-06-15"
        assert job._ts2date("not-a-ts") == "not-a-ts"

    def test_stale(self):
        assert job.is_stale("2020-01-01") is True
        assert job.is_stale("2026-08-01") is False
        assert job.is_stale("") is False


# ── SimplifyJobs 解析（v4 聚合源）───────────────────────────────────────

class TestSimplify:
    ROW = ('<tr><td>Company A</td><td><a href="https://x.com/job/1">Engineer Role</a></td>'
           '<td>Remote</td><td><a href="https://x.com/job/1">Apply</a></td><td>Sep 01, 2025</td></tr>')

    def test_row_parse(self):
        row = job._simplify_row(job._SIMPLIFY_TD.findall(self.ROW))
        assert row is not None
        assert row["company"] == "Company A"
        assert row["url"] == "https://x.com/job/1"
        assert row["date"] == "2025-09-01"

    def test_relative_date(self):
        assert job._simplify_date("0d") == date.today().isoformat()
        assert job._simplify_date("30d") == (date.today() - timedelta(days=30)).isoformat()

    def test_empty_row_skipped(self):
        assert job._simplify_row([]) is None
        assert job._simplify_row(["-", "-", "-", "-", "-"]) is None


# ── 结构化字段 ─────────────────────────────────────────────────────────

class TestParseFields:
    def test_salary_edu_exp_from_snippet(self):
        item = {"title": "电子工程师招聘_深圳某公司招聘",
                "snippet": "20-25K 电子工程师 深圳 5-10年 本科 电路设计"}
        f = job.parse_fields(item)
        assert f["salary"] == "20-25K"
        assert f["education"] == "本科"
        assert f["experience"] == "5-10年"

    def test_company_from_title(self):
        f = job.parse_fields({"title": "工艺工程师招聘_立臻科技(昆山)有限公司招聘"})
        assert "立臻科技" in f.get("company", "")

    def test_year_not_experience(self):
        """20xx 年份不误判为经验。"""
        f = job.parse_fields({"title": "x", "snippet": "发布时间 2004 年 岗位职责"})
        assert "experience" not in f

    def test_empty(self):
        assert job.parse_fields({"title": "普通标题", "snippet": ""}) == {}


# ── 指纹去重 ────────────────────────────────────────────────────────────

class TestFingerprint:
    def test_salary_normalized(self):
        a = {"title": "工艺工程师9000-14000元/月", "fields": {}, "url": "x"}
        b = {"title": "工艺工程师", "fields": {}, "url": "y"}
        assert job.fingerprint(a) == job.fingerprint(b)

    def test_cross_url_same_job(self):
        a = {"title": "工艺工程师- 昆山沪光汽车电器招聘", "url": "https://www.zhipin.com/a",
             "fields": {"company": "昆山沪光汽车电器"}}
        b = {"title": "工艺工程师- 昆山沪光汽车电器招聘", "url": "https://m.zhipin.com/b",
             "fields": {"company": "昆山沪光汽车电器"}}
        assert job.fingerprint(a) == job.fingerprint(b)


# ── 快照（watch 增量）───────────────────────────────────────────────────

class TestSnapshot:
    def test_roundtrip(self, tmp_path, monkeypatch):
        monkeypatch.setattr(job, "JOBS_DIR", str(tmp_path))
        p = job.snapshot_path("工艺工程师", "昆山")
        job.save_snapshot(p, {"query": "q", "jobs": [{"fingerprint": "f1"}]})
        d = job.load_snapshot(p)
        assert d["jobs"][0]["fingerprint"] == "f1"

    def test_snapshot_path_stable(self):
        assert job.snapshot_path("a", "b") == job.snapshot_path("a", "b")

    def test_load_missing(self):
        assert job.load_snapshot("/nonexistent/x.json") is None


# ── 已知不可用源的分流（2026-09-16：skipped/errors 分账 + 配额状态机接线）──
#
# 这段逻辑专门处理「源这会儿用不了」与「本次调用失败」的区分：bocha 欠费时
# 它曾每次都真发请求、把 403 当硬错误写进 errors，调用方据此判成整体失败，
# 而实际上另外十来家源都正常返回。回归点有三：
#   1. 出发前已知不可用（配额耗尽/熔断打开）→ skipped，不进 errors，不真发请求；
#   2. 只有「源端明说配额耗尽」才交给配额状态机——403 反爬/429 限流/401 失凭
#      各有归属（熔断器自愈），误标的代价是按月级排除且 route 用同一状态筛
#      combo，30 天少一个源；
#   3. 熔断 half_open 保留探测资格（与 route._filter_breaker_blocked 同语义），
#      探测态若被当死源跳过，半开态没有终结者，永不收敛。


class _FakeQuotaManager:
    def __init__(self, hard_down=False):
        self._hard_down = hard_down
        self.marked = []

    def is_hard_down(self, name):
        return self._hard_down

    def mark_remote_exhausted(self, name, reason="", category=None):
        self.marked.append((name, reason))


class _FakeBreaker:
    def __init__(self, state="closed", cooldown_remain=0):
        self._state = state
        self._cooldown = cooldown_remain

    def status(self, name):
        return {"state": self._state, "cooldown_remain": self._cooldown}


def _patch_states(monkeypatch, hard_down=False, breaker=None):
    """把配额/熔断两处状态源换成假实现；默认全部放行（closed + 不欠费）。"""
    import quota
    import circuit_breaker
    qm = _FakeQuotaManager(hard_down=hard_down)
    bk = breaker or _FakeBreaker()
    monkeypatch.setattr(quota, "get_quota_manager", lambda: qm)
    monkeypatch.setattr(circuit_breaker, "get_breaker", lambda: bk)
    return qm


class TestBackendDown:
    """_backend_down：出发前的可用性判据，六态逐一锁定。"""

    def test_quota_hard_down_skips(self, monkeypatch):
        _patch_states(monkeypatch, hard_down=True)
        assert job._backend_down("bocha") is True

    def test_breaker_disabled_skips(self, monkeypatch):
        _patch_states(monkeypatch, breaker=_FakeBreaker(state="disabled"))
        assert job._backend_down("bocha") is True

    def test_breaker_open_with_cooldown_skips(self, monkeypatch):
        _patch_states(monkeypatch, breaker=_FakeBreaker(state="open", cooldown_remain=30))
        assert job._backend_down("bocha") is True

    def test_breaker_open_cooldown_expired_runs(self, monkeypatch):
        """冷却已过：允许再试一次，跳过会把自愈通道一并堵死。"""
        _patch_states(monkeypatch, breaker=_FakeBreaker(state="open", cooldown_remain=0))
        assert job._backend_down("bocha") is False

    def test_breaker_half_open_keeps_probe_eligibility(self, monkeypatch):
        """half_open 是探测态，不是死态——跳过它探测就永不收敛。"""
        _patch_states(monkeypatch, breaker=_FakeBreaker(state="half_open", cooldown_remain=99))
        assert job._backend_down("bocha") is False

    def test_breaker_unavailable_fails_open(self, monkeypatch):
        """状态层读不到时不设卡：少跑一个源比全量误跳过代价小。"""
        _patch_states(monkeypatch)  # 配额层照常放行，隔离真实状态对断言的干扰
        import circuit_breaker
        def _boom():
            raise RuntimeError("state dir missing")
        monkeypatch.setattr(circuit_breaker, "get_breaker", _boom)
        assert job._backend_down("bocha") is False


class TestQuotaExhaustedClassification:
    """_is_quota_exhausted：只认配额耗尽，泛化的 403/429/401 不接手。"""

    def test_real_quota_message_hits(self):
        assert job._is_quota_exhausted(
            RuntimeError("403 You do not have enough money or package quota")) is True

    def test_cloudflare_block_is_not_quota(self):
        """同是 403：Cloudflare 拦截与欠费不同因。误标代价=月级少一个源。"""
        assert job._is_quota_exhausted(
            RuntimeError("403 Sorry, you have been blocked")) is False

    def test_rate_limit_is_not_quota(self):
        assert job._is_quota_exhausted(RuntimeError("429 Too Many Requests")) is False

    def test_auth_failure_is_not_quota(self):
        assert job._is_quota_exhausted(RuntimeError("401 Unauthorized")) is False


class TestMarkSourceDown:
    def test_marks_with_truncated_reason(self, monkeypatch):
        qm = _patch_states(monkeypatch)
        job._mark_source_down("bocha", "x" * 500)
        assert qm.marked and qm.marked[0][0] == "bocha"
        assert len(qm.marked[0][1]) == 160  # reason 截断，防长错误体进状态文件

    def test_state_failure_swallowed(self, monkeypatch):
        """记账失败不得反噬主流程：搜索结果比状态簿记重要。"""
        import quota
        def _boom():
            raise RuntimeError("state dir missing")
        monkeypatch.setattr(quota, "get_quota_manager", _boom)
        job._mark_source_down("bocha", "detail")  # 不抛即通过


class TestSearchSkippedSemantics:
    """search() 集成：跳过与失败分账，调用方能分清「没岗位」与「源挂了」。

    search() 的 engine 参数不切逗号（all/free/单名三态），多后端场景用
    engine="all" + 补丁 DEFAULT_ENGINES 表达。
    """

    @staticmethod
    def _ok_backend(query, num):
        return [{"title": "岗位", "url": "https://www.zhipin.com/job_detail/abc.html",
                 "snippet": "职责", "publish_date": "2026-09-01"}]

    def test_down_backend_reported_in_skipped_not_errors(self, monkeypatch):
        _patch_states(monkeypatch)
        monkeypatch.setattr(job, "DEFAULT_ENGINES", ["bad", "good"])
        monkeypatch.setattr(job, "ALL_BACKENDS",
                            {"bad": self._ok_backend, "good": self._ok_backend})
        monkeypatch.setattr(job, "_backend_down", lambda name: name == "bad")
        r = job.search("电商运营", engine="all", num=2)
        assert r["skipped"] == ["bad"]
        assert r["errors"] == []
        assert r["total"] >= 1

    def test_quota_exhausted_failure_not_in_errors(self, monkeypatch):
        """真欠费：标记状态机、不写 errors——它不是本次失败，是周期内不可用。"""
        qm = _patch_states(monkeypatch)

        def dead(query, num):
            raise RuntimeError("You do not have enough money or package quota")

        monkeypatch.setattr(job, "DEFAULT_ENGINES", ["dead", "alive"])
        monkeypatch.setattr(job, "ALL_BACKENDS",
                            {"dead": dead, "alive": self._ok_backend})
        r = job.search("电商运营", engine="all", num=2)
        assert [m[0] for m in qm.marked] == ["dead"]
        assert r["errors"] == []
        assert r["total"] >= 1

    def test_regular_failure_still_lands_in_errors(self, monkeypatch):
        """普通失败（如反爬）如实进 errors：调用方必须看得见。"""
        _patch_states(monkeypatch)

        def blocked(query, num):
            raise RuntimeError("403 Sorry, you have been blocked")

        monkeypatch.setattr(job, "DEFAULT_ENGINES", ["flaky"])
        monkeypatch.setattr(job, "ALL_BACKENDS", {"flaky": blocked})
        r = job.search("电商运营", engine="all", num=2)
        assert r["errors"] and "blocked" in r["errors"][0]
        assert r["skipped"] == []


class TestPlanBUpgrades:
    """方案 B 三项融合能力回归：官方一手源 + 交叉验证 + 学历过滤 + 国际去噪 + 后端账本 + 隐私抓取。"""

    def test_tencent_official_fallback_keyword_and_fields(self, monkeypatch):
        """组合词查空时自动剥离职位后缀退化为核心词（如 AI工程师 → AI），并带官方预设字段。"""
        calls = []

        def fake_post(url, body, headers=None, timeout=10):
            calls.append(body["keyword"])
            if body["keyword"] == "AI工程师":
                return {"status": 0, "data": {"positionList": []}}
            return {"status": 0, "data": {"positionList": [{
                "postId": "1282707398326592512",
                "positionTitle": "AI全栈工程师",
                "workCities": "深圳 上海",
                "bgs": "CSIG WXG",
                "projectName": "应届毕业生",
            }]}}

        monkeypatch.setattr(job, "_post", fake_post)
        rows = job._search_tencent("AI工程师 上海", 5)
        assert calls == ["AI工程师", "AI"]
        assert len(rows) == 1
        assert rows[0]["official"] is True
        assert rows[0]["trusted"] is True
        assert rows[0]["_platform"] == "腾讯校招(官方)"
        assert rows[0]["_preset_fields"] == {"company": "腾讯", "department": "CSIG WXG", "project": "应届毕业生"}

    def test_cross_source_dedupe_and_official_priority(self, monkeypatch):
        """同指纹跨多源命中时累加 source_count/sources，官方源优先胜出并保留结构化字段。"""
        _patch_states(monkeypatch)

        def s1(q, n):
            return [{"title": "AI全栈工程师", "company": "腾讯", "url": "https://www.zhipin.com/job/1.html",
                     "snippet": "上海 25-35K 本科"}]

        def s2(q, n):
            return [{"title": "AI全栈工程师", "url": "https://join.qq.com/post_detail.html?postid=1",
                     "snippet": "上海 | 应届毕业生", "trusted": True, "official": True,
                     "_platform": "腾讯校招(官方)", "_preset_fields": {"company": "腾讯"}}]

        monkeypatch.setattr(job, "DEFAULT_ENGINES", ["s1", "s2"])
        monkeypatch.setattr(job, "ALL_BACKENDS", {"s1": s1, "s2": s2})
        r = job.search("AI全栈工程师", city="上海", engine="all", num=5)
        assert r["total"] == 1
        top = r["results"][0]
        assert top["official_confirmed"] is True
        assert top["source_count"] == 2
        assert set(top["sources"]) == {"BOSS直聘", "腾讯校招(官方)"}
        assert top["fields"].get("company") == "腾讯"
        assert top["fields"].get("salary") == "25-35K"

    def test_edu_hard_filter_and_counter(self, monkeypatch):
        """--edu 大专 必须过滤明确要求本科/硕士的岗位，保留大专/学历不限/未提学历岗位。"""
        _patch_states(monkeypatch)

        def fake_src(q, n):
            return [
                {"title": "AI工程师A", "url": "https://www.zhipin.com/job/1.html", "snippet": "上海 本科及以上"},
                {"title": "AI工程师B", "url": "https://www.zhipin.com/job/2.html", "snippet": "上海 硕士学历"},
                {"title": "AI工程师C", "url": "https://www.zhipin.com/job/3.html", "snippet": "上海 大专及以上"},
                {"title": "AI工程师D", "url": "https://www.zhipin.com/job/4.html", "snippet": "上海 学历不限 本科优先"},
            ]

        monkeypatch.setattr(job, "DEFAULT_ENGINES", ["fake"])
        monkeypatch.setattr(job, "ALL_BACKENDS", {"fake": fake_src})
        r = job.search("AI工程师", city="上海", engine="all", edu="大专", loose=True)
        titles = [x["title"] for x in r["results"]]
        assert r["dropped_edu"] == 2
        assert set(titles) == {"AI工程师C", "AI工程师D"}

    def test_broad_free_backend_irrelevant_filter_adversarial(self, monkeypatch):
        """对抗反例：宽泛国际源搜 'AI Engineer' 时，含 'ai' 子串的 'Detail/Payments/Creative' 必须剔除。"""
        _patch_states(monkeypatch)

        def fake_jobicy(q, n):
            return [
                {"title": "Creative Operations Manager", "url": "https://jobicy.com/jobs/1", "snippet": "USA detail oriented"},
                {"title": "Payments Specialist", "url": "https://jobicy.com/jobs/2", "snippet": "maintain daily ops"},
                {"title": "Senior AI Engineer", "url": "https://jobicy.com/jobs/3", "snippet": "Remote LLM"},
            ]

        monkeypatch.setattr(job, "FREE_BACKENDS", {"jobicy": fake_jobicy})
        monkeypatch.setattr(job, "ALL_BACKENDS", {"jobicy": fake_jobicy})
        r = job.search("AI Engineer", engine="free", loose=True)
        assert r["dropped_irrelevant"] == 2
        assert [x["title"] for x in r["results"]] == ["Senior AI Engineer"]

    def test_backend_stats_and_monid_not_in_default(self, monkeypatch):
        """backend_stats 完整记录状态/耗时/条数/成本层级；monid 绝不进默认与免费引擎池。"""
        assert "monid" not in job.DEFAULT_ENGINES
        assert "monid" not in job.FREE_BACKENDS
        assert "monid" in job.SLOW_BACKENDS
        assert job._BACKEND_COST_TIER["monid"] == "paid"
        assert job._BACKEND_COST_TIER["tencent"] == "free"

        _patch_states(monkeypatch)
        monkeypatch.setattr(job, "DEFAULT_ENGINES", ["ok_src", "empty_src"])
        monkeypatch.setattr(job, "ALL_BACKENDS", {
            "ok_src": lambda q, n: [{"title": "测试岗", "url": "https://www.zhipin.com/job/9.html", "snippet": "上海"}],
            "empty_src": lambda q, n: [],
        })
        r = job.search("测试", city="上海", engine="all", loose=True)
        bs = r["backend_stats"]
        assert bs["ok_src"]["status"] == "ok" and bs["ok_src"]["raw_count"] == 1
        assert bs["empty_src"]["status"] == "empty" and bs["empty_src"]["raw_count"] == 0
        assert isinstance(bs["ok_src"]["elapsed_ms"], int)

    def test_fetch_v3_local_only_blocks_third_party_lanes(self, monkeypatch):
        """fetch_v3(local_only=True) 在本地 HTTP 失败时硬阻断所有第三方云端代理，不向外发请求。"""
        import fetch_v3 as fv3

        called_third_party = []
        monkeypatch.setattr(fv3, "_http_fetch", lambda *a, **kw: {
            "url": a[0], "title": "", "content": "", "html": "", "length": 0,
            "success": False, "error": "http fail", "fetch_method": "http",
        })
        monkeypatch.setattr(fv3, "_mobile_http_fetch", lambda *a, **kw: {
            "url": a[0], "title": "", "content": "", "html": "", "length": 0,
            "success": False, "error": "mobile fail", "fetch_method": "http_mobile",
        })
        monkeypatch.setattr(fv3, "_tls_spoof_fetch", lambda *a, **kw: {
            "url": a[0], "title": "", "content": "", "html": "", "length": 0,
            "success": False, "error": "tls fail", "fetch_method": "tls_spoof",
        })
        monkeypatch.setattr(fv3, "_wayback_fetch", lambda *a, **kw: (called_third_party.append("wayback"), {"success": False})[1])
        monkeypatch.setattr(fv3, "_parallel_mcp_fetch", lambda *a, **kw: (called_third_party.append("parallel"), {"success": False})[1])
        monkeypatch.setattr(fv3._fetch_jina, "fetch", lambda *a, **kw: (called_third_party.append("jina"), {"success": False})[1])
        monkeypatch.setattr(fv3._fetch_firecrawl, "fetch", lambda *a, **kw: (called_third_party.append("firecrawl"), {"success": False})[1])
        monkeypatch.setattr(fv3, "_md_variant_enabled", lambda: False)
        monkeypatch.setattr(fv3, "try_early_fetch", lambda *a, **kw: None, raising=False)

        r = fv3.fetch_v3("https://example.org/private-doc", use_browser_fallback=False, skip_cache=True, local_only=True)
        assert called_third_party == []
        assert r["local_only"] is True
        assert "jina" in r["blocked_third_party_lanes"] and "wayback" in r["blocked_third_party_lanes"]

    def test_ts2date_milliseconds_and_core_keywords(self):
        """13 位毫秒级时间戳与 10 位秒级时间戳均能正确转日期；核心词退化含同义词。"""
        assert job._ts2date(1775533679766) == "2026-04-07"
        assert job._ts2date("1750000000") == "2025-06-15"
        assert job._core_keywords("AI工程师 上海") == ["AI工程师", "AI", "大模型"]
        role, cwords = job._split_query_city("AI工程师 上海")
        assert role == "AI工程师" and "上海" in cwords

    def test_five_new_official_backends_parse_and_city_priority(self, monkeypatch):
        """离线验证 5 家新增国内官方源 JSON 解析、字段提取与目标城市优先前置。"""
        monkeypatch.setattr(job, "_get", lambda url, timeout=10: {
            "Data": {"Posts": [
                {"PostURL": "http://careers.tencent.com/jobdesc.html?postId=1", "RecruitPostName": "AI Infra",
                 "LocationName": "北京", "BGName": "IEG", "RequireWorkYearsName": "3年以上", "LastUpdateTime": "2026年12月14日", "Responsibility": "开发"},
                {"PostURL": "http://careers.tencent.com/jobdesc.html?postId=2", "RecruitPostName": "AI Agent",
                 "LocationName": "上海", "BGName": "WXG", "RequireWorkYearsName": "1年以上", "LastUpdateTime": "2026年12月20日", "Responsibility": "研发"},
            ]}
        })
        ts_rows = job._search_tencent_social("AI工程师 上海", 5)
        assert ts_rows[0]["location"] == "上海" and ts_rows[0]["url"].startswith("https://")
        assert ts_rows[0]["official"] is True and ts_rows[0]["_platform"] == "腾讯社招(官方)"

        def fake_post(url, body, headers=None, timeout=10):
            if "hr.163.com" in url:
                return {"data": {"list": [{"id": 11, "name": "AI研发", "workPlaceNameList": ["上海市"], "reqEducationName": "不限", "reqWorkYearsName": "3-5年", "productName": "网易游戏", "firstDepName": "技术中心", "requirement": "熟悉Python", "updateTime": 1775533679766}]}}
            if "xiaohongshu.com" in url:
                return {"data": {"list": [{"positionId": 22, "positionName": "AI应用", "workplace": "上海市", "publishTime": "2026-12-22", "qualification": "本科及以上", "jobType": "后端"}]}}
            if "meituan.com" in url:
                return {"data": {"list": [{"jobUnionId": "33", "name": "AI安全", "cityList": [{"name": "上海市"}], "refreshTime": 1775533679766, "jobRequirement": "本科及以上", "jobFamily": "技术类"}]}}
            if "bytedance.com" in url:
                return {"data": {"job_post_list": [{"id": "44", "title": "AI效能", "city_info": {"name": "上海"}, "job_category": {"name": "研发"}, "requirement": "硕士优先", "publish_time": 1775533679766}]}}
            return {}

        monkeypatch.setattr(job, "_post", fake_post)
        ne = job._search_netease("AI 上海", 5)[0]
        xhs = job._search_xiaohongshu("AI 上海", 5)[0]
        mt = job._search_meituan("AI 上海", 5)[0]
        bd = job._search_bytedance("AI 上海", 5)[0]
        assert ne["_platform"] == "网易(官方)" and ne["_preset_fields"]["education"] == "学历不限" and ne["date"] == "2026-04-07"
        assert xhs["_platform"] == "小红书(官方)" and xhs["url"].endswith("/22") and xhs["date"] == "2026-12-22"
        assert mt["_platform"] == "美团(官方)" and "jobUnionId=33" in mt["url"]
        assert bd["_platform"] == "字节跳动(官方)" and bd["url"].endswith("/44/detail")

    def test_official_location_l1_and_sort_l0_last_and_freshness(self):
        """官方源 location 命中目标城市判 L1；sort_jobs 确保 L1 > L2 > L0 且同级优先官方/精确标题/近期。"""
        lvl, reason = job.judge({"title": "AI安全专家", "url": "https://zhaopin.meituan.com/1", "snippet": "", "official": True, "location": "上海市"}, ["上海"])
        assert lvl == 1 and reason == "官方地点命中"
        today = date.today().isoformat()
        old = (date.today() - timedelta(days=120)).isoformat()
        ranked = job.sort_jobs([
            {"title": "无关标题", "hit_level": 0, "stale": False, "official_confirmed": True, "date": today, "source_count": 3},
            {"title": "AI工程师", "hit_level": 1, "stale": False, "official_confirmed": False, "date": today, "source_count": 1},
            {"title": "AI安全专家", "hit_level": 1, "stale": False, "official_confirmed": True, "date": old, "source_count": 1},
            {"title": "AI工程师", "hit_level": 1, "stale": False, "official_confirmed": True, "date": today, "source_count": 1},
        ], query="AI工程师")
        assert [x["hit_level"] for x in ranked] == [1, 1, 1, 0]
        assert ranked[0]["official_confirmed"] is True and ranked[0]["title"] == "AI工程师" and ranked[0]["date"] == today
        import job_overseas
        assert "anthropic" in job_overseas.GREENHOUSE_BOARDS and "cohere" in job_overseas.ASHBY_BOARDS and "palantir" in job_overseas.LEVER_BOARDS

    def test_global_small_town_gate_and_jsonld_and_adaptive_skip(self, monkeypatch):
        """全球小地方与普通行业：主流/政府招聘域放行、JSON-LD 通用解析、海外与非科技自适应跳过。"""
        # 1. 全球小城镇识别（含未进 countries.json 的纯英文小镇）
        assert job.is_overseas("Kelowna") is True
        assert job.is_overseas("义乌") is False
        # 2. 全球主流与政府招聘域放行，同时不误放企查查/无关站
        assert job._norm({"title": "Nurse", "url": "https://jobs.tewhatuora.govt.nz/jobtools/1", "snippet": ""})["platform"] == "人社局/政府"
        assert job._norm({"title": "Nurse", "url": "https://www.seek.co.nz/job/93394124", "snippet": ""})["platform"] == "Seek NZ"
        assert job._norm({"title": "Elektriker", "url": "https://www.stepstone.de/jobs/1", "snippet": ""})["platform"] == "StepStone"
        assert job._norm({"title": "x", "url": "https://m.qcc.com/jobdetail/1", "snippet": ""}) is None
        # 3. Schema.org JobPosting JSON-LD 通用解析（含 @graph 嵌套）
        html = '''<html><head><script type="application/ld+json">
        {"@graph":[{"@type":"Organization","name":"Ignore"},{"@type":"JobPosting",
        "hiringOrganization":{"name":"Canterbury Hospital"},
        "baseSalary":{"currency":"NZD","value":{"minValue":75000,"maxValue":95000,"unitText":"YEAR"}},
        "jobLocation":{"address":{"addressLocality":"Christchurch","addressCountry":"NZ"}},
        "datePosted":"2026-12-20","validThrough":"2027-01-31","employmentType":"FULL_TIME"}]}
        </script></head></html>'''
        parsed = job.parse_jsonld_job(html)
        assert parsed["company"] == "Canterbury Hospital"
        assert parsed["salary"] == "NZD75000-95000/YEAR"
        assert parsed["location"] == "Christchurch, NZ"
        assert parsed["valid_through"] == "2027-01-31"
        # 4. 非科技行业自动跳过国内大厂官方源并在 backend_stats 自明记录
        _patch_states(monkeypatch)
        called = []
        monkeypatch.setattr(job, "DEFAULT_ENGINES", ["exa", "tencent"])
        monkeypatch.setattr(job, "ALL_BACKENDS", {
            "exa": lambda q, n: (called.append("exa"), [{"title": "义乌电工", "url": "https://www.yupao.com/zhaogong/1.html", "snippet": "义乌"}])[1],
            "tencent": lambda q, n: (called.append("tencent"), [])[1],
        })
        r = job.search("电工", city="义乌", engine="all", num=3)
        assert called == ["exa"]
        assert r["backend_stats"]["tencent"]["status"] == "skipped"
        assert r["backend_stats"]["tencent"]["reason"] == "non_tech_role"

    def test_general_direct_sources_cn_and_global(self, monkeypatch):
        """离线回归 8 个通用全行业与国家级免密钥直连源（job_general.py）。"""
        import job_general

        def fake_get(url, headers=None, timeout=10):
            if "ncss.cn" in url:
                return '{"data":{"list":[{"jobId":"J1","jobName":"电工","recName":"某新能源厂","areaCodeName":"义乌","lowMonthPay":5,"highMonthPay":8,"degreeName":"专科及以上","updateDate":1775533679766}]}}'
            if "eleduck.com" in url:
                return '{"posts":[{"id":"E1","title":"远程AI开发","summary":"支持全职远程","published_at":"2026-12-28T10:00:00+08:00","closed":false,"deleted":false},{"id":"E2","title":"已关闭岗位","summary":"AI","closed":true,"deleted":false}]}'
            if "hn.algolia.com" in url:
                return '{"hits":[{"objectID":"123","title":"Acme (YC S25) Is Hiring AI Engineer","url":"https://ycombinator.com/jobs/1","created_at":"2026-12-25T00:00:00Z"}]}'
            if "workingnomads.com" in url:
                return '[{"url":"https://workingnomads.com/1","title":"AI Engineer","company_name":"NomadCo","tags":"python,ai","location":"Global","pub_date":"2026-12-21T10:00:00Z"}]'
            if "weworkremotely.com" in url:
                return '<rss><channel><item><title>AI Engineer</title><link>https://weworkremotely.com/1</link><region>Anywhere</region><category>Programming</category><skills>AI</skills><pubDate>Mon, 28 Dec 2026 12:00:00 +0000</pubDate></item></channel></rss>'
            if "jobs.nhs.uk" in url:
                return '<nhsJobs><vacancyDetails><title>Clinical Nurse</title><url>https://beta.jobs.nhs.uk/1</url><employer>Barts NHS</employer><salary>£50000</salary><closeDate>2027-01-10</closeDate><postDate>2026-12-23T10:00:00</postDate></vacancyDetails></nhsJobs>'
            if "jobtechdev.se" in url:
                return '{"hits":[{"headline":"School Nurse","webpage_url":"https://arbetsformedlingen.se/1","employer":{"name":"Stockholm School"},"workplace_address":{"municipality":"Stockholm"},"application_deadline":"2027-01-09T23:59:59","publication_date":"2026-12-20T00:00:00"}]}'
            return "{}"

        monkeypatch.setattr(job_general, "_get_raw", fake_get)
        monkeypatch.setattr(job_general, "_post_json", lambda url, body, headers=None, timeout=10: {
            "data": {"list": [{"job_id": "G1", "job_name": "电气工程师", "company_name": "国家电投", "district_list": [{"area_cn": "上海"}], "min_wage": 15000, "max_wage": 25000, "wage_unit_cn": "元/月", "education_cn": "本科", "experience_cn": "3-5年", "update_time": "2026-12-20"}]}
        })

        ncss = job._search_ncss_24365("电工 义乌", 5)[0]
        gp = job._search_iguopin("电工 上海", 5)[0]
        ed = job._search_eleduck("AI 上海", 5)
        hn = job_general.search_hn_yc("AI", 5)[0]
        wn = job_general.search_workingnomads("AI", 5)[0]
        wwr = job_general.search_weworkremotely("AI", 5)[0]
        nhs = job_general.search_nhs_uk("Nurse London", 5)[0]
        se = job_general.search_sweden_jobtech("Nurse Stockholm", 5)[0]

        assert ncss["_platform"] == "新职业24365(官方)" and ncss["_preset_fields"]["salary"] == "5-8K" and ncss["official"] is True
        assert gp["_platform"] == "国聘(官方)" and gp["_preset_fields"]["company"] == "国家电投" and gp["_preset_fields"]["salary"] == "15000-25000元/月"
        assert len(ed) == 1 and ed[0]["_platform"] == "电鸭(远程)"  # 已关闭帖子被剔除
        assert hn["_platform"] == "YC/HN" and hn["date"] == "2026-12-25"
        assert wn["_platform"] == "WorkingNomads" and wn["_preset_fields"]["company"] == "NomadCo"
        assert wwr["_platform"] == "WeWorkRemotely" and wwr["date"] == "2026-12-28"
        assert nhs["_platform"] == "NHS UK(官方)" and nhs["_preset_fields"]["valid_through"] == "2027-01-10" and "London" in nhs["location"]
        assert se["_platform"] == "JobTech SE(官方)" and se["location"] == "Stockholm" and se["_preset_fields"]["valid_through"] == "2027-01-09"


class TestNewDirectAndGeneralFreeSources:
    """P0/P1 新增源：Workable / Jobspresso / Wellfound / 中国公共招聘网 + 免 key 通用搜索后端 + SEO 噪音过滤。"""

    def test_direct_sources_parse(self, monkeypatch):
        import html
        import json
        import job_general

        def fake_get(url, headers=None, timeout=10):
            if "jobs.workable.com" in url:
                return json.dumps({"jobs": [{"title": "Backend Python Developer", "url": "https://jobs.workable.com/view/x", "company": {"title": "Acme"}, "locations": ["Berlin, Germany"], "created": "2026-12-28T06:09:49.824Z", "socialSharingDescription": "Build APIs"}]})
            if "jobspresso.co" in url:
                return '<rss><channel><item><title>Senior Python Engineer</title><link>https://jobspresso.co/job/1/</link><dc:creator xmlns:dc="http://purl.org/dc/elements/1.1/"><![CDATA[Acme<br>⚲&nbsp;Remote]]></dc:creator><pubDate>Mon, 28 Dec 2026 20:16:09 +0000</pubDate><description><![CDATA[<p>Build things</p>]]></description></item></channel></rss>'
            if "wellfound.com" in url:
                state = {"props": {"pageProps": {"apolloState": {
                    "JobListing:1": {"__typename": "JobListing", "id": "1", "slug": "founding-engineer", "title": "Founding Engineer", "locationNames": ["Remote"], "remote": True, "compensation": "$150k", "startup": {"__ref": "Startup:9"}},
                    "Startup:9": {"__typename": "Startup", "id": "9", "name": "Acme", "slug": "acme"},
                }}}}
                return '<script id="__NEXT_DATA__" type="application/json">' + json.dumps(state) + "</script>"
            if "job.mohrss.gov.cn" in url:
                rows = [{"aca112": "软件开发工程师", "acb200": 71901944, "aab004": "扬州万方科技", "acb202": "江苏省扬州市", "acb22a": "负责后端开发 " * 40, "acb241": 14167, "acb242": 14167}]
                return '<input type="hidden" value="' + html.escape(json.dumps(rows)) + '"/>'
            return "{}"

        monkeypatch.setattr(job_general, "_get_raw", fake_get)
        wk = job_general.search_workable("python", 5)[0]
        js = job_general.search_jobspresso("python", 5)[0]
        wf = job_general.search_wellfound("engineer", 5)[0]
        cj = job_general.search_chinajob("python", 5)[0]
        assert wk["_platform"] == "Workable" and wk["_preset_fields"]["company"] == "Acme" and wk["date"] == "2026-12-28"
        assert js["_platform"] == "Jobspresso" and js["_preset_fields"]["company"] == "Acme" and js["date"] == "2026-12-28"
        assert wf["_platform"] == "Wellfound" and wf["url"] == "https://wellfound.com/jobs/1-founding-engineer" and wf["_preset_fields"]["company"] == "Acme"
        assert cj["_platform"] == "中国公共招聘网(官方)" and cj["official"] is True and cj["_preset_fields"]["salary"] == "14167元以上/月"

    def test_general_free_backend_site_scoped(self, monkeypatch):
        """免 key 通用搜索后端：每个平台一次 site 下推查询，站外结果被后置过滤剔除。"""
        import engines

        calls = []

        def fake_search(query, engine, n=5, timeout=8, depth="fast", mode="fast", **kwargs):
            calls.append((engine, kwargs.get("operators")))
            site = (kwargs.get("operators") or {}).get("sites", [""])[0]
            return [
                {"title": "命中岗位", "url": f"https://{site}/job/1.html", "snippet": "上海"},
                {"title": "站外噪音", "url": "https://example.com/x", "snippet": ""},
            ]

        monkeypatch.setattr(engines, "search", fake_search)
        rows = job._search_general_free("keenable_free", "python 上海", 5)
        assert len(rows) == len(job._PLATFORM_SITE_TARGETS)
        assert all(r["url"].startswith("https://") and "example.com" not in r["url"] for r in rows)
        assert all(op and op.get("sites") for _, op in calls)
        assert {op["sites"][0] for _, op in calls} == set(job._PLATFORM_SITE_TARGETS)
        # 能锁详情页路径的平台锁到路径前缀，上游只回岗位详情页
        assert "liepin.com/job" in job._PLATFORM_SITE_TARGETS and "zhaopin.com/jobdetail" in job._PLATFORM_SITE_TARGETS

    def test_seo_noise_urls_filtered(self, monkeypatch):
        """SEO 聚合页 / 公司页 / 城市站首页不是岗位详情，必须剔除并计入 dropped_noise。"""
        _patch_states(monkeypatch)

        def fake(q, n):
            return [
                {"title": "成都Python招聘-职场文库", "url": "https://wenku.51job.com/chengdu_jobs/202612/Python/", "snippet": "成都"},
                {"title": "成都Python开发工程师", "url": "https://jobs.51job.com/chengdu/174565603.html", "snippet": "成都 15-20K"},
                {"title": "BOSS公司页", "url": "https://m.zhipin.com/companys/abc.html", "snippet": "成都"},
                {"title": "BOSS岗位", "url": "https://www.zhipin.com/job_detail/abc.html", "snippet": "成都 Python 15-20K"},
            ]

        monkeypatch.setattr(job, "DEFAULT_ENGINES", ["fake"])
        monkeypatch.setattr(job, "ALL_BACKENDS", {"fake": fake})
        r = job.search("python", city="成都", engine="all", loose=True)
        assert r["dropped_noise"] == 2
        assert {x["url"] for x in r["results"]} == {"https://jobs.51job.com/chengdu/174565603.html", "https://www.zhipin.com/job_detail/abc.html"}


class TestNationalDirectSources:
    """EURES / 挪威 NAV / 瑞士 job-room / 新加坡 MyCareersFuture：解析、过滤、按城市启用。"""

    def test_parse_translate_and_drop_unfiltered(self, monkeypatch):
        import json
        import job_general

        seen = {}

        def fake_get(url, headers=None, timeout=10):
            seen["get"] = url
            return json.dumps({"hits": {"hits": [
                {"_source": {"title": "Nurse OSLO", "uuid": "u1", "published": "2026-12-08T00:00:00+01:00", "employer": {"name": "Oslo Hospital"}, "locationList": [{"city": "OSLO", "municipal": "OSLO"}], "properties": {"applicationdue": "2027-01-15"}}},
                {"_source": {"title": "Nurse Bergen", "uuid": "u2", "published": "2026-12-01", "employer": {"name": "Bergen Hospital"}, "locationList": [{"city": "BERGEN", "municipal": "BERGEN"}]}},
            ]}})

        def fake_post(url, body, headers=None, timeout=10):
            seen.setdefault("post", []).append((url, body))
            if "eures" in url:
                return {"jvs": [
                    {"id": "abc 42", "title": "<b>Nurse</b>", "description": "<p>Ward</p>", "creationDate": 1767225600000, "locationMap": {"NL": ["NL326"]}, "positionScheduleCodes": ["fulltime"], "employer": {"name": "Amsterdam Care"}},
                    {"id": "de1", "title": "Nurse Berlin", "locationMap": {"DE": ["DE300"]}, "creationDate": 1767225600000},
                ]}
            if "job-room" in url:
                return [{"jobAdvertisement": {"id": "ch1", "publication": {"startDate": "2026-12-08", "endDate": "2027-02-05"}, "jobContent": {"externalUrl": "https://example.ch/jobs/1", "company": {"name": "Hirslanden AG"}, "location": {"city": "Glattpark", "cantonCode": "ZH"}, "jobDescriptions": [{"title": "Study <em>Nurse</em>"}]}}}, {"jobAdvertisement": {"id": "ch2", "jobContent": {"location": {"city": "Bern", "cantonCode": "BE"}, "jobDescriptions": [{"title": "Nurse Bern"}], "company": {"name": "Other"}}}}]
            if "mycareersfuture" in url:
                return {"results": [
                    {"title": "Staff Nurse", "metadata": {"jobDetailsUrl": "https://www.mycareersfuture.gov.sg/job/1", "newPostingDate": "2026-12-25", "isHideSalary": False}, "postedCompany": {"name": "Orange Valley"}, "salary": {"minimum": 2800, "maximum": 5000, "type": {"salaryType": "Monthly"}}, "address": {"district": "D01"}},
                    {"title": "Hidden Pay Nurse", "metadata": {"jobDetailsUrl": "https://www.mycareersfuture.gov.sg/job/2", "newPostingDate": "2026-12-20", "isHideSalary": True}, "postedCompany": {"name": "Quiet Co"}, "salary": {"minimum": 1, "maximum": 2, "type": "Monthly"}},
                    {"title": "Accountant", "metadata": {"jobDetailsUrl": "https://www.mycareersfuture.gov.sg/job/3", "newPostingDate": "2026-12-20"}, "postedCompany": {"name": "No"}},
                ]}
            return {}

        monkeypatch.setattr(job_general, "_get_raw", fake_get)
        monkeypatch.setattr(job_general, "_post_json", fake_post)

        assert job_general.search_nav_no("Oslo", 3) == []
        nav = job_general.search_nav_no("护士 奥斯陆", 3)
        assert len(nav) == 1
        assert nav[0]["_platform"] == "NAV NO(官方)" and nav[0]["official"] is True
        assert nav[0]["_preset_fields"]["company"] == "Oslo Hospital"
        assert nav[0]["_preset_fields"]["valid_through"] == "2027-01-15"
        assert nav[0]["date"] == "2026-12-08" and "奥斯陆" in nav[0]["location"] and "OSLO" in nav[0]["location"]
        assert nav[0]["url"] == "https://arbeidsplassen.nav.no/stillinger/stilling/u1"
        assert "q=nurse" in seen["get"] and "municipal=OSLO" in seen["get"]

        eu = job_general.search_eures("护士 阿姆斯特丹", 3)
        assert len(eu) == 1
        assert eu[0]["_platform"] == "EURES(官方)" and eu[0]["_preset_fields"]["company"] == "Amsterdam Care"
        assert eu[0]["title"] == "Nurse" and eu[0]["date"] == "2026-01-01"
        assert "荷兰" in eu[0]["location"] and "NL326" in eu[0]["location"]
        assert eu[0]["url"] == "https://europa.eu/eures/portal/jv-se/jv-details/abc%2042"
        ebody = [body for url, body in seen["post"] if "eures" in url][0]
        assert ebody["keywords"] == [{"keyword": "nurse", "specificSearchCode": "EVERYWHERE"}]
        assert ebody["locationCodes"] == ["NL"]

        ch = job_general.search_jobroom_ch("nurse Zurich", 3)
        assert len(ch) == 1
        assert ch[0]["title"] == "Study Nurse" and ch[0]["_preset_fields"]["company"] == "Hirslanden AG"
        assert ch[0]["_preset_fields"]["valid_through"] == "2027-02-05" and ch[0]["date"] == "2026-12-08"
        assert ch[0]["url"] == "https://example.ch/jobs/1" and "苏黎世" in ch[0]["location"]
        cbody = [body for url, body in seen["post"] if "job-room" in url][0]
        assert cbody == {"keywords": ["nurse"], "cantonCodes": ["ZH"]}

        sg = job_general.search_mcf_sg("护士 新加坡", 3)
        assert [row["title"] for row in sg] == ["Staff Nurse", "Hidden Pay Nurse"]
        assert sg[0]["_preset_fields"]["salary"] == "SGD 2800-5000 Monthly"
        assert sg[0]["_preset_fields"]["company"] == "Orange Valley" and sg[0]["date"] == "2026-12-25"
        assert "新加坡" in sg[0]["location"] and "salary" not in sg[1]["_preset_fields"]
        sbody = [body for url, body in seen["post"] if "mycareersfuture" in url][0]
        assert sbody == {"search": "nurse", "page": 0}

    def test_city_gate_does_not_double_fire(self, monkeypatch):
        names = ("nav_no", "jobroom_ch", "mcf_sg", "eures", "nhs_uk", "sweden_jobtech")
        monkeypatch.setattr(job, "DEFAULT_ENGINES", [])
        monkeypatch.setattr(job, "FREE_BACKENDS", {})
        monkeypatch.setattr(job, "ALL_BACKENDS", {name: (lambda q, n: []) for name in names})
        assert job.search("nurse", city="Oslo", num=1)["backends"] == ["nav_no"]
        assert job.search("nurse", city="苏黎世", num=1)["backends"] == ["jobroom_ch"]
        assert job.search("nurse", city="新加坡", num=1)["backends"] == ["mcf_sg"]
        assert job.search("nurse", city="Amsterdam", num=1)["backends"] == ["eures"]
        assert job.search("nurse", city="Stockholm", num=1)["backends"] == ["sweden_jobtech"]
        assert job.search("nurse", city="London", num=1)["backends"] == ["nhs_uk"]
        assert job.search("护士", city="上海", num=1)["backends"] == []


class TestOverseasRegionAliases:
    """海外中文城市名：地区词必须带英文别名，否则英文结果全被 judge 判 L0。"""

    def test_chinese_city_has_english_alias(self):
        assert "London" in job.region_words("伦敦") and "英国" in job.region_words("伦敦")
        assert "Tokyo" in job.region_words("东京")
        assert "New York" in job.region_words("纽约")
        assert "Sydney" in job.region_words("悉尼")

    def test_ascii_word_boundary_in_judge(self):
        """ASCII 地区词按词边界匹配：usa 不命中 usage，但命中 New York, USA。"""
        assert job.judge({"title": "Usage analytics engineer", "url": "https://example.com/1", "snippet": ""}, ["usa"])[0] == 0
        assert job.judge({"title": "Accountant - New York, USA", "url": "https://example.com/1", "snippet": ""}, ["usa"])[0] == 1

    def test_overseas_loose_whitelist(self):
        """海外宽松白名单：招聘语义 URL 放行，社交/UGC/博客与无招聘语义的 URL 拒绝。"""
        ok = job._norm_overseas({"title": "Accountant", "url": "https://www.roberthalf.com/us/en/jobs/new-york/accounting", "snippet": ""})
        assert ok is not None and ok["platform"] == "www.roberthalf.com"
        assert job._norm_overseas({"title": "x", "url": "https://www.instagram.com/reel/abc", "snippet": ""}) is None
        assert job._norm_overseas({"title": "x", "url": "https://example.com/about", "snippet": ""}) is None

    def test_himalayas_guid_url_and_greenhouse_trusted(self, monkeypatch):
        """Himalayas 字段改名（url→guid/applicationLink）；Greenhouse 自定义招聘域名结果不再被白名单误杀。"""
        monkeypatch.setattr(job, "_get", lambda url, timeout=20: {"jobs": [{"title": "Nurse", "guid": "https://himalayas.app/companies/x/jobs/nurse", "applicationLink": "https://himalayas.app/companies/x/jobs/nurse?utm_source=api", "locationRestrictions": ["United Kingdom"], "pubDate": 1798506704, "excerpt": "desc", "companyName": "Acme"}]})
        rows = job._search_himalayas("nurse", 5)
        assert rows[0]["url"] == "https://himalayas.app/companies/x/jobs/nurse"
        assert rows[0]["location"] == "United Kingdom"
        assert rows[0]["date"] == "2026-12-29"
        gh = job._norm({"title": "Engineer", "url": "https://careers.godaddy/jobs?gh_jid=1", "snippet": "", "trusted": True, "_platform": "Greenhouse"})
        assert gh is not None and gh["platform"] == "Greenhouse"

    def test_bilingual_relevance_and_overseas_non_tech_skip_and_auth_breaker(self, monkeypatch):
        """双语相关度/标题评分、海外非科技跳过远程 IT 尾延迟、403 鉴权失败喂入熔断器与 route_context 自明性。"""
        assert job._query_relevant({"title": "Registered Nurse - London", "snippet": "NHS"}, "护士") is True
        assert job._query_relevant({"title": "Senior Accountant", "snippet": "NY"}, "会计") is True
        assert job._query_relevant({"title": "Truck Driver", "snippet": "NY"}, "护士") is False
        assert job._title_match_score({"title": "Registered Nurse"}, "护士") == 1

        _patch_states(monkeypatch)
        called = []
        monkeypatch.setattr(job, "DEFAULT_ENGINES", ["exa"])
        monkeypatch.setattr(job, "FREE_BACKENDS", {"remoteok": lambda q, n: (called.append("remoteok"), [])[1]})
        monkeypatch.setattr(job, "ALL_BACKENDS", {
            "exa": lambda q, n, overseas=False: (called.append("exa"), [{"title": "Registered Nurse", "url": "https://www.seek.co.nz/job/1", "snippet": "Christchurch"}])[1],
            "remoteok": lambda q, n: (called.append("remoteok"), [])[1],
        })
        r = job.search("护士", city="Christchurch", engine="all", num=3)
        assert called == ["exa"]
        assert r["backend_stats"]["remoteok"]["status"] == "skipped"
        assert r["backend_stats"]["remoteok"]["reason"] == "non_tech_role"
        assert r["route_context"] == {"overseas": True, "non_tech": True, "remote_query": False}

        recorded = []

        class _FakeBreaker:
            def record_failure(self, name, kind=""):
                recorded.append((name, kind))

        import circuit_breaker
        monkeypatch.setattr(circuit_breaker, "get_breaker", lambda: _FakeBreaker())
        job._record_auth_failure("bocha", RuntimeError("HTTP Error 403: Forbidden"))
        job._record_auth_failure("other", RuntimeError("Connection reset"))
        assert recorded == [("bocha", job.engine_states.BREAKER_KIND_ERROR)]


class TestOverseasEmployerDomainPush:
    """海外大厂与通用岗位：把约束下推给上游（雇主域 / location 参数 / 正文），而不是在下游筛聚合索引页。"""

    def test_exa_and_tavily_overseas_constrain_to_employer_domains(self, monkeypatch):
        import job_overseas
        seen = []

        def fake_post(url, body, headers=None, timeout=20):
            seen.append((url, body))
            return {"results": []}

        monkeypatch.setattr(job, "_post", fake_post)
        job._search_exa("software engineer 伦敦", 3, overseas=True)
        job._search_tavily("software engineer 伦敦", 3, overseas=True)
        job._search_exa("工艺工程师 成都", 3, overseas=False)
        job._search_tavily("工艺工程师 成都", 3, overseas=False)
        exa_o, tav_o, exa_d, tav_d = [b for _, b in seen]
        assert exa_o["includeDomains"] == job_overseas.EMPLOYER_DOMAINS
        assert tav_o["include_domains"] == job_overseas.EMPLOYER_DOMAINS
        assert exa_d["includeDomains"] == job.DOMAINS and tav_d["include_domains"] == job.DOMAINS
        assert exa_o["contents"] == {"text": {"maxCharacters": 400}}  # 无正文则地点证据为空
        # 雇主直招域：ATS 与大厂官网，不含聚合索引站
        assert "greenhouse.io" in job_overseas.EMPLOYER_DOMAINS
        assert not any(h in job_overseas.EMPLOYER_DOMAINS for h in ("linkedin.com", "indeed.com", "reed.co.uk"))

    def test_overseas_engine_results_trust_upstream_region(self, monkeypatch):
        """城市已下推给 exa/tavily：标题无地名时按「上游地区约束」保留；国内查询不放宽。"""
        _patch_states(monkeypatch)
        monkeypatch.setattr(job, "DEFAULT_ENGINES", ["exa"])
        monkeypatch.setattr(job, "FREE_BACKENDS", {})
        monkeypatch.setattr(job, "ALL_BACKENDS", {"exa": lambda q, n, overseas=False: [
            {"title": "Warehouse Supervisor at Incora", "url": "https://incora.wd5.myworkdayjobs.com/en-US/Incora/job/Warehouse-Supervisor_JR107", "snippet": ""},
        ]})
        r = job.search("warehouse supervisor", city="多伦多", engine="all", num=3)
        assert r["total"] == 1 and r["results"][0]["hit_level"] == 2
        assert r["results"][0]["hit_reason"] == "上游地区约束" and r["results"][0]["region_scoped"] is True

        monkeypatch.setattr(job, "ALL_BACKENDS", {"exa": lambda q, n, overseas=False: [
            {"title": "Warehouse Supervisor", "url": "https://www.zhipin.com/job_detail/abc.html", "snippet": ""},
        ]})
        assert job.search("仓库主管", city="成都", engine="all", num=3)["total"] == 0

    def test_workable_location_pushed_upstream(self, monkeypatch):
        import json
        import job_general
        import job_overseas
        assert job_overseas.english_place("伦敦") == "London" and job_overseas.english_place("英国") == "United Kingdom"
        assert job_overseas.english_place("成都") == ""
        seen = {}

        def fake_get(url, headers=None, timeout=10):
            seen["url"] = url
            return json.dumps({"jobs": []})

        monkeypatch.setattr(job_general, "_get_raw", fake_get)
        job._search_workable("software engineer 伦敦", 5)
        assert "query=software%20engineer&" in seen["url"] and "location=London" in seen["url"]
        job._search_workable("accountant", 5)
        assert "location=" not in seen["url"]

    def test_overseas_index_pages_filtered_as_noise(self, monkeypatch):
        _patch_states(monkeypatch)
        monkeypatch.setattr(job, "DEFAULT_ENGINES", ["exa"])
        monkeypatch.setattr(job, "FREE_BACKENDS", {})
        monkeypatch.setattr(job, "ALL_BACKENDS", {"exa": lambda q, n, overseas=False: [
            {"title": "Search Jobs - 英国 - Apple", "url": "https://jobs.apple.com/zh-cn/search?location=united-kingdom-GBR", "snippet": "London"},
            {"title": "Design Jobs in Japan | Jobs by Workable", "url": "https://jobs.workable.com/search/japan/design-jobs", "snippet": "London"},
            {"title": "Current job openings - The Balmoral", "url": "https://thebalmoral.teamtailor.com/jobs", "snippet": "Edinburgh"},
            {"title": "Chef de Partie, Edinburgh", "url": "https://thebalmoral.teamtailor.com/jobs/123-chef", "snippet": "Edinburgh"},
        ]})
        r = job.search("chef", city="伦敦", engine="all", num=3)
        assert r["dropped_noise"] == 3
        assert [x["url"] for x in r["results"]] == ["https://thebalmoral.teamtailor.com/jobs/123-chef"]


class TestRound2ShiftLeft:
    """第二轮：国内通用源按详情页路径下推 site、海外城市查询跳过全球远程岗源、ATS 看板按城市预筛。"""

    def test_domestic_index_pages_filtered_as_noise(self, monkeypatch):
        _patch_states(monkeypatch)
        monkeypatch.setattr(job, "DEFAULT_ENGINES", ["keenable_free"])
        monkeypatch.setattr(job, "ALL_BACKENDS", {"keenable_free": lambda q, n: [
            {"title": "北京会计招聘网", "url": "https://caiwukuaiji.51job.com/beijing/zhulikjshi", "snippet": "北京"},
            {"title": "会计招聘 2026年北京会计招聘信息", "url": "https://www.zhaopin.com/sou/jl530/kw9SD8N8", "snippet": "北京"},
            {"title": "会计招聘", "url": "https://jobs.zhaopin.com/CC185072820J40832383316.htm", "snippet": "北京 会计"},
        ]})
        r = job.search("会计", city="北京", engine="all", num=3)
        assert r["dropped_noise"] == 2
        assert [x["url"] for x in r["results"]] == ["https://jobs.zhaopin.com/CC185072820J40832383316.htm"]

    def test_city_query_skips_remote_only_boards(self, monkeypatch):
        _patch_states(monkeypatch)
        called = []
        monkeypatch.setattr(job, "DEFAULT_ENGINES", ["exa"])
        monkeypatch.setattr(job, "FREE_BACKENDS", {"remotive": lambda q, n: (called.append("remotive"), [])[1]})
        monkeypatch.setattr(job, "ALL_BACKENDS", {
            "exa": lambda q, n, overseas=False: [{"title": "Software Engineer - Sydney", "url": "https://jobs.ashbyhq.com/x/1", "snippet": "Sydney"}],
            "remotive": lambda q, n: (called.append("remotive"), [])[1],
        })
        r = job.search("software engineer", city="悉尼", engine="all", num=3)
        assert r["backend_stats"]["remotive"]["reason"] == "city_query_remote_board"
        assert called == [] and r["route_context"]["remote_query"] is False
        r2 = job.search("remote software engineer", city="悉尼", engine="all", num=3)
        assert r2["route_context"]["remote_query"] is True and called == ["remotive"]

    def test_ats_board_match_requires_city(self):
        import job_overseas
        tokens, places = job_overseas._board_terms("software engineer", ["英国", "伦敦", "London"])
        assert tokens == ["software", "engineer"] and places == ["london"]
        assert job_overseas._board_match("Full Stack Engineer, Money Movement", "London", tokens, places) is True
        assert job_overseas._board_match("Full Stack Engineer, Money Movement", "New York, NY", tokens, places) is False
        assert job_overseas._board_match("Accountant", "London", tokens, places) is False
        t2, p2 = job_overseas._board_terms("nurse", [])
        assert p2 == [] and job_overseas._board_match("Staff Nurse", "Dublin", t2, p2) is True


# ── live 集成（有 key 时执行，回归精确率声明）──────────────────────────

def _has_keys():
    return all(os.environ.get(k) for k in
               ("EXA_API_KEY", "TAVILY_API_KEY", "WEB_SEARCH_API_KEY",
                "BOCHA_API_KEY", "OCTEN_API_KEY"))


@pytest.mark.skipif(not _has_keys(), reason="需要 API key")
class TestLivePrecision:
    """三城市严格模式：L1/L2 占比 ≥ 90%，L3 必须为 0（严格模式已剔除）。"""

    CASES = [("工艺工程师", "昆山"), ("焊工", "上海"), ("会计", "新加坡")]

    @pytest.mark.parametrize("query,city", CASES)
    def test_precision(self, query, city):
        import json
        import subprocess
        script = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))),
                              "scripts", "job.py")
        out = subprocess.run([sys.executable, script, query, "--city", city, "--json"],
                             capture_output=True, text=True, timeout=180)
        d = json.loads(out.stdout)
        # 允许外部源偶发 5xx（如 himalayas 服务端故障），其余错误不可接受
        hard_errors = [e for e in d["errors"] if "HTTP Error 5" not in e]
        assert hard_errors == [], f"后端错误: {d['errors']}"
        assert d["total"] > 0, f"{city} 无结果"
        l1l2 = sum(1 for r in d["results"] if r["hit_level"] in (1, 2))
        assert l1l2 / d["total"] >= 0.9, f"{city} L1/L2 占比不足"
        assert all(r["hit_level"] in (1, 2) for r in d["results"]), f"{city} 有 L3 混入"


class TestJobLocationEvidenceAndCityPushdown:
    """海外地区证据与约束下推：location 字段不能被忽略，region_scoped 也不能盖过明确异地 location。"""

    def test_judge_uses_structured_location_and_does_not_trust_mismatched_location(self):
        words = job.region_words("柏林")
        lvl, _reason = job.judge({"title": "Backend Engineer", "url": "https://x.com/job/1", "snippet": "Build systems.", "location": "Berlin, Germany"}, words)
        assert lvl == 2, "结构化 location 命中目标城市必须判 L2 以上"

        bad_lvl, _ = job.judge({"title": "Software Engineer - New York", "url": "https://x.greenhouse.io/job/1", "snippet": "", "location": "New York, NY", "region_scoped": True}, job.region_words("多伦多"))
        assert bad_lvl == 0

        ok_lvl, ok_reason = job.judge({"title": "Warehouse Supervisor", "url": "https://x.myworkdayjobs.com/job/1", "snippet": "", "region_scoped": True}, job.region_words("多伦多"))
        assert ok_lvl == 2 and ok_reason == "上游地区约束"

    def test_arbeitnow_not_skipped_for_overseas_city_query(self, monkeypatch):
        import job_overseas
        assert "arbeitnow" not in job_overseas.REMOTE_ONLY_BACKENDS
        monkeypatch.setattr(job, "DEFAULT_ENGINES", ["arbeitnow"])
        monkeypatch.setattr(job, "FREE_BACKENDS", {})
        monkeypatch.setattr(job, "ALL_BACKENDS", {"arbeitnow": lambda q, n: [
            {"title": "Backend Engineer", "url": "https://www.arbeitnow.com/jobs/backend-berlin", "snippet": "Berlin", "location": "Berlin"},
        ]})
        out = job.search("backend engineer", city="柏林", engine="all", num=5)
        assert "arbeitnow" not in (out.get("skipped") or [])
        assert out.get("backend_stats", {}).get("arbeitnow", {}).get("reason") != "city_query_remote_board"
        assert out["total"] >= 1

    def test_workable_multiword_english_city_location_pushdown(self, monkeypatch):
        import json
        import job_general
        seen = []

        def fake_get(url, headers=None, timeout=10):
            seen.append(url)
            return json.dumps({"jobs": []})

        monkeypatch.setattr(job_general, "_get_raw", fake_get)
        job._search_workable("software engineer New York", 5)
        job._search_workable("backend engineer San Francisco", 5)
        assert "query=software%20engineer&" in seen[0] and "location=New%20York" in seen[0], seen[0]
        assert "query=backend%20engineer&" in seen[1] and "location=San%20Francisco" in seen[1], seen[1]
