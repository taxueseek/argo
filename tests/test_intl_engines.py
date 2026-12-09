#!/usr/bin/env python3
"""多语言与开放数据引擎测试（离线 mock 解析 + 注册一致性）。

覆盖 13 个新引擎：gov_policy / qiita / fr_opendata（config 驱动）
+ cnii / ndl / kor_law / hatena_bookmark / dnb / doaj / europeana /
hal / eu_opendata / open_meteo（builder 驱动）。

运行：
  cd ~/.agents/skills/argo
  python3 -m pytest tests/test_intl_engines.py -v
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

SKILL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL_DIR / "scripts"))

import engines_builders_intl as intl  # noqa: E402
import engines_builders_weather as weather  # noqa: E402


def _mk(spec=None):
    return intl  # 占位


class _BuilderCase(unittest.TestCase):
    """builder 引擎：mock _http_json/_http_text 验证解析。"""

    def run_case(self, builder, payload, query="q", n=3, expect_min=1,
                 http_json=None, http_text=None):
        engine = builder({"timeout": 8})
        with patch.object(intl, "_http_json", return_value=http_json or payload) as mj, \
             patch.object(intl, "_http_text", return_value=http_text or payload):
            res = engine(query, n)
        return res


class _SpecCase(unittest.TestCase):
    """声明式源：走 _parse_http_payload 验证 spec 的 output_map 与拼接模板。

    2026-11-10 起 doaj / europeana / hal / eu_opendata / tatoeba / figshare
    的专用 builder 已归一为 type: http + output_map（见各自 spec）。这些用例
    锁住归一后的等价契约——原 builder 拼接的字段（作者/日期/摘要、provider、
    许可/DOI）必须仍在，否则归一就是信息降级。
    """

    def parse(self, name, payload, spec):
        import engines_base
        return engines_base._parse_http_payload(
            json.dumps(payload), "json", name, 5, spec["output_map"], spec)


class TestCnii(_SpecCase):
    # 2026-11-10：cnii 的专用 builder 已归一为 type: http + output_map
    # （见 engines/specs/cnii.yaml）。锁住归一后的等价契约。
    SPEC = {
        "engine_id": "cnii", "format": "json",
        "output_map": {
            "items": "items",
            "item_title": "title",
            "item_url": "link.@id",
            "item_summary_template": (
                "{dc:creator.0} · {dc:creator.1} · {dc:creator.2} · "
                "{prism:publicationDate} · {description}"),
            "item_published_at": "prism:publicationDate",
        },
    }

    def test_parse(self):
        payload = {"items": [
            {"title": "Deep learning in visual computing", "@id": "https://cir.nii.ac.jp/crid/1",
             "link": {"@id": "https://cir.nii.ac.jp/crid/1"},
             "dc:creator": ["Ugail, H."], "prism:publicationDate": "2024",
             "description": "A book on deep learning."},
            {"title": "Second paper", "link": {"@id": "https://cir.nii.ac.jp/crid/2"}},
        ]}
        res = self.parse("cnii", payload, self.SPEC)
        self.assertEqual(len(res), 2)
        self.assertEqual(res[0]["title"], "Deep learning in visual computing")
        self.assertEqual(res[0]["url"], "https://cir.nii.ac.jp/crid/1")
        self.assertIn("Ugail", res[0]["snippet"])

    def test_network_error(self):
        """非 JSON 响应（网络层失败）→ 空结果，不抛。"""
        import engines_base
        res = engines_base._parse_http_payload(
            "<html>gateway error</html>", "json", "cnii", 5,
            self.SPEC["output_map"], {"engine_id": "cnii", "format": "json",
                                      "output_map": self.SPEC["output_map"]})
        self.assertEqual(res, [])


class TestNdl(_BuilderCase):
    XML = """<?xml version="1.0"?>
<rss xmlns:dc="http://purl.org/dc/elements/1.1/">
<channel><item>
<title>本1</title><link>https://ndlsearch.ndl.go.jp/books/1</link>
<dc:description>著者：山田</dc:description>
</item><item>
<title>本2</title><link>https://ndlsearch.ndl.go.jp/books/2</link>
</item></channel></rss>"""

    def test_parse(self):
        res = self.run_case(intl._build_ndl_engine, self.XML)
        self.assertEqual(len(res), 2)
        self.assertEqual(res[0]["title"], "本1")
        self.assertEqual(res[0]["url"], "https://ndlsearch.ndl.go.jp/books/1")
        self.assertIn("山田", res[0]["snippet"])


class TestKorLaw(_BuilderCase):
    XML = """<?xml version="1.0"?>
<PrecSearch><totalCnt>100</totalCnt>
<prec id="1"><사건명><![CDATA[계약 위반 사건]]></사건명>
<사건번호>대법원-2026-두-1</사건번호><선고일자>2026.01.01</선고일자>
<판례상세링크>/DRF/lawService.do?OC=test&amp;target=prec&amp;ID=1</판례상세링크></prec>
</PrecSearch>"""

    def test_parse(self):
        res = self.run_case(intl._build_kor_law_engine, self.XML)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["title"], "계약 위반 사건")
        self.assertTrue(res[0]["url"].startswith("https://law.go.kr/"))
        self.assertIn("대법원", res[0]["snippet"])

    def test_empty_xml(self):
        res = self.run_case(intl._build_kor_law_engine, "<?xml version='1.0'?><x/>")
        self.assertEqual(res, [])


class TestHatena(_BuilderCase):
    XML = """<?xml version="1.0"?>
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
 xmlns="http://purl.org/rss/1.0/" xmlns:dc="http://purl.org/dc/elements/1.1/">
<item rdf:about="https://a.example/1">
<title>Post A</title><link>https://a.example/1</link>
<dc:date>2026-08-10T08:00:00Z</dc:date>
</item></rdf:RDF>"""

    def test_parse(self):
        res = self.run_case(intl._build_hatena_bookmark_engine, self.XML)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["title"], "Post A")
        self.assertIn("2026-08-10", res[0]["snippet"])


class TestDnb(_BuilderCase):
    XML = """<?xml version="1.0"?>
<searchRetrieveResponse xmlns="http://www.loc.gov/zing/srw/">
<numberOfRecords>1000</numberOfRecords>
<records><record><recordData>
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
 xmlns:dc="http://purl.org/dc/elements/1.1/">
<dc:title>Wissenschaft und Technik</dc:title>
<dc:identifier>https://d-nb.info/12345</dc:identifier>
</rdf:RDF>
</recordData></record></records>
</searchRetrieveResponse>"""

    def test_parse(self):
        res = self.run_case(intl._build_dnb_engine, self.XML)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["title"], "Wissenschaft und Technik")
        self.assertIn("d-nb.info", res[0]["url"])


class TestDoaj(_SpecCase):
    SPEC = {
        "engine_id": "doaj", "format": "json",
        "output_map": {
            "items": "results",
            "item_title": "bibjson.title",
            "item_url": "bibjson.link.0.url",
            "item_summary_template": (
                "{bibjson.author.0.name} · {bibjson.author.1.name} · "
                "{bibjson.author.2.name} · {bibjson.year} · "
                "{bibjson.journal.title} · {bibjson.abstract}"),
        },
    }

    def test_parse(self):
        payload = {"total": 10, "results": [
            {"bibjson": {"title": "Paper One",
                         "link": [{"url": "https://ieeexplore.ieee.org/document/1", "type": "fulltext"}],
                         "author": [{"name": "A. Smith"}], "year": 2024,
                         "abstract": "Abstract text here."}},
        ]}
        res = self.parse("doaj", payload, self.SPEC)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["title"], "Paper One")
        self.assertEqual(res[0]["url"], "https://ieeexplore.ieee.org/document/1")
        self.assertIn("A. Smith", res[0]["snippet"])

    def test_empty(self):
        res = self.parse("doaj", {"total": 0, "results": []}, self.SPEC)
        self.assertEqual(res, [])


class TestEuropeana(_SpecCase):
    SPEC = {
        "engine_id": "europeana", "format": "json",
        "output_map": {
            "items": "items",
            "item_url": "link",
            "item_title": "title",
            "item_title_template": "{title.en}",
            "item_summary_template": "provider: {dataProvider.0}",
        },
    }

    def test_parse_title_list(self):
        payload = {"totalResults": 5, "items": [
            {"title": ["Mona Lisa", "Mona Lisa"], "link": "https://api.europeana.eu/record/1",
             "dataProvider": ["The Louvre"]},
        ]}
        res = self.parse("europeana", payload, self.SPEC)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["title"], "Mona Lisa")
        self.assertIn("Louvre", res[0]["snippet"])

    def test_parse_title_dict(self):
        """多语言 title 走模板（en 优先），不能落空。"""
        payload = {"items": [
            {"title": {"fr": "Titre Francais", "en": "English Title"},
             "guid": "https://www.europeana.eu/item/123",
             "description": {"en": "English description content"}},
        ]}
        res = self.parse("europeana", payload, self.SPEC)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["title"], "English Title")


class TestHal(_SpecCase):
    SPEC = {
        "engine_id": "hal", "format": "json",
        "output_map": {
            "items": "response.docs",
            "item_title": "title_s",
            "item_url": "uri_s",
            "item_summary_template": (
                "{authFullName_s.0} · {authFullName_s.1} · "
                "{authFullName_s.2} · {producedDate_s} · {abstract_s}"),
            "item_published_at": "producedDate_s",
        },
    }

    def test_parse(self):
        payload = {"response": {"numFound": 5, "docs": [
            {"title_s": ["Titre de l'article"], "uri_s": "https://hal.science/hal-1",
             "authFullName_s": ["Jean Dupont"], "producedDate_s": "2024-01-01"},
        ]}}
        res = self.parse("hal", payload, self.SPEC)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["title"], "Titre de l'article")
        self.assertIn("Jean Dupont", res[0]["snippet"])


class TestEuOpendata(_SpecCase):
    SPEC = {
        "engine_id": "eu_opendata", "format": "json",
        "output_map": {
            "items": "result.results",
            "item_title_template": "{title.en}",
            "item_url_template": "{landing_page.0.resource}",
        },
    }

    def test_parse(self):
        payload = {"result": {"count": 10, "results": [
            {"title": {"en": "Climate Data", "fr": "Données climat"},
             "landing_page": [{"resource": "https://data.bs.ch/explore/dataset/1"}]},
        ]}}
        res = self.parse("eu_opendata", payload, self.SPEC)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["title"], "Climate Data")
        self.assertEqual(res[0]["url"], "https://data.bs.ch/explore/dataset/1")


class TestOpenMeteo(_BuilderCase):
    """Open-Meteo 构建器测试。

    构建器已拆到 engines_builders_weather（2026-11-11），网络层走该模块的
    `_FETCH` 绑定，故本类的桩打在 weather 模块上（见各用例的
    patch.object(weather, "_http_json")）。
    """


    def test_parse(self):
        def fake_json(url, timeout, engine=""):
            if "geocoding" in url:
                return {"results": [{"name": "Tokyo", "country": "Japan",
                                     "latitude": 35.68, "longitude": 139.69}]}
            return {"current_weather": {"temperature": 23.3, "windspeed": 4.0,
                                        "weathercode": 3}}
        engine = intl._build_open_meteo_engine({"timeout": 8})
        with patch.object(weather, "_http_json", side_effect=fake_json):
            res = engine("Tokyo", 3)
        self.assertEqual(len(res), 1)
        self.assertIn("Tokyo", res[0]["title"])
        self.assertIn("23.3", res[0]["snippet"])

    def test_geocode_empty(self):
        engine = intl._build_open_meteo_engine({"timeout": 8})
        with patch.object(weather, "_http_json",
                          return_value={"generationtime_ms": 0.05}):
            res = engine("q", 3)
        self.assertEqual(res, [])

    def test_forecast_span_parsing(self):
        """跨度词 → forecast_days；无跨度回落默认，超窗口夹紧。"""
        self.assertEqual(intl._forecast_span("北京未来3天天气"), 3)
        self.assertEqual(intl._forecast_span("上海接下来5天"), 5)
        self.assertEqual(intl._forecast_span("广州7天预报"), 7)
        self.assertEqual(intl._forecast_span("北京天气"), 3)   # 默认
        self.assertEqual(intl._forecast_span("北京30天天气"), 16)  # 夹紧
        self.assertEqual(intl._forecast_span("北京0天天气"), 3)    # 非法回落

    def test_span_stripped_before_geocode(self):
        # 跨度词含数字，「未来3天」不先摘会让地名变成「北京未来3天」→ 零候选
        self.assertEqual(intl._geo_core("北京未来3天天气"), "北京")
        self.assertEqual(intl._geo_core("上海接下来5天"), "上海")

    def test_daily_forecast_expanded_to_rows(self):
        """逐日预报按日展开成多条，含气温区间与降雨概率。"""
        def fake_json(url, timeout, engine=""):
            if "geocoding" in url:
                return {"results": [{"name": "北京", "country": "中国",
                                     "latitude": 39.9, "longitude": 116.4}]}
            return {
                "current_weather": {"temperature": 12.0, "windspeed": 3.0,
                                    "weathercode": 1, "time": "2026-11-11T10:00"},
                "daily": {
                    "time": ["2026-11-11", "2026-11-12", "2026-11-13"],
                    "temperature_2m_max": [15.0, 16.0, 14.0],
                    "temperature_2m_min": [5.0, 6.0, 4.0],
                    "precipitation_probability_max": [10, 80, 0],
                },
            }
        engine = intl._build_open_meteo_engine({"timeout": 8})
        with patch.object(weather, "_http_json", side_effect=fake_json):
            res = engine("北京未来3天天气", 5)
        # 1 条当前 + 3 条逐日
        self.assertEqual(len(res), 4)
        self.assertIn("当前", res[0]["title"])
        self.assertIn("12.0", res[0]["snippet"])
        # 逐日行带日期与气温区间
        daily = [r for r in res if "预报" in r["title"]]
        self.assertEqual(len(daily), 3)
        self.assertIn("2026-11-12", daily[1]["title"])
        self.assertIn("6.0°C~16.0°C", daily[1]["snippet"])
        self.assertIn("降雨概率 80%", daily[1]["snippet"])
        # 分数严格递减（同一 place 内当前 > 逐日）
        scores = [r["score"] for r in res]
        self.assertTrue(all(scores[i] > scores[i + 1] for i in range(len(scores) - 1)),
                        scores)

    def test_daily_arrays_length_mismatch_safe(self):
        """列式数组长度不齐时以最短为准，不 IndexError、不错位。"""
        def fake_json(url, timeout, engine=""):
            if "geocoding" in url:
                return {"results": [{"name": "东京", "country": "日本",
                                     "latitude": 35.68, "longitude": 139.69}]}
            return {
                "current_weather": {"temperature": 20.0, "windspeed": 2.0,
                                    "weathercode": 0, "time": "2026-11-11T10:00"},
                "daily": {"time": ["2026-11-11", "2026-11-12"],
                          "temperature_2m_max": [22.0],      # 少一天
                          "temperature_2m_min": [10.0, 11.0],
                          "precipitation_probability_max": []},
            }
        engine = intl._build_open_meteo_engine({"timeout": 8})
        with patch.object(weather, "_http_json", side_effect=fake_json):
            res = engine("东京天气", 3)
        self.assertEqual(len(res), 2)  # 当前 + 1 天（tmax 只有 1 个）
        self.assertIn("2026-11-11", res[1]["title"])
        self.assertNotIn("降雨概率", res[1]["snippet"])  # 空数组不写概率

    def test_geo_core_strips_colloquial_time_words(self):
        # 完整天气问句先剥时间/疑问词再 geocode：「今日北京天气」直接拼 name=
        # 会让上游 0 候选、引擎静默返回空（实测）。坐标串不碰。
        self.assertEqual(intl._geo_core("今日北京天气"), "北京")
        self.assertEqual(intl._geo_core("明日上海天气"), "上海")
        self.assertEqual(intl._geo_core("北京"), "北京")
        self.assertEqual(intl._geo_core("31.23,121.47"), "31.23,121.47")

    def test_geo_core_strips_english_weather_words(self):
        """回退测试：英文天气问句必须清洗成纯地名再 geocode。

        Open-Meteo 官方文档的 name 只吃「Location name or postal code」，
        实测 "New York weather" / "weather in Tokyo" / "temperature in Paris"
        全部 0 候选（2026-11-12 六种写法复测）。旧正则只有中文噪声词，
        把旧实现放回来本用例必须挂；同时锁住含 in 的真实地名不被误剥。
        """
        self.assertEqual(intl._geo_core("New York weather"), "New York")
        self.assertEqual(intl._geo_core("Shanghai weather"), "Shanghai")
        self.assertEqual(intl._geo_core("weather in Tokyo"), "Tokyo")
        self.assertEqual(intl._geo_core("temperature in Paris"), "Paris")
        self.assertEqual(intl._geo_core("weather Tokyo"), "Tokyo")
        self.assertEqual(intl._geo_core("New York City weather"), "New York City")
        # 含 in 的地名与中文/坐标/日文原样不受影响
        self.assertEqual(intl._geo_core("Innsbruck"), "Innsbruck")
        self.assertEqual(intl._geo_core("Virginia"), "Virginia")
        self.assertEqual(intl._geo_core("The Hague"), "The Hague")
        self.assertEqual(intl._geo_core("北京未来3天天气"), "北京")
        self.assertEqual(intl._geo_core("31.23,121.47"), "31.23,121.47")
        self.assertEqual(intl._geo_core("東京の天気"), "東京の天気")

    def test_full_sentence_query_reaches_geocode_cleaned(self):
        # 问句「今日北京天气」最终送进 geocoding 的 name= 应是「北京」
        seen_url = {}
        def fake_json(url, timeout, engine=""):
            if "geocoding" in url:
                seen_url["u"] = url
                return {"results": [{"name": "北京", "country": "中国",
                                     "latitude": 39.9, "longitude": 116.4}]}
            return {"current_weather": {"temperature": 27.3, "windspeed": 2.0,
                                        "weathercode": 3}}
        engine = intl._build_open_meteo_engine({"timeout": 8})
        with patch.object(weather, "_http_json", side_effect=fake_json):
            res = engine("今日北京天气", 3)
        self.assertIn("name=%E5%8C%97%E4%BA%AC", seen_url["u"],
                      "geocode 的 name= 应是剥过时间词的地名")
        self.assertGreaterEqual(len(res), 1)


    def test_forecast_uses_auto_timezone_and_respects_n(self):
        """逐日预报必须用坐标时区（timezone=auto），并按调用方 n 截断。"""
        seen = {}

        def fake_json(url, timeout, engine=""):
            if "geocoding" in url:
                return {"results": [{"name": "纽约", "country": "美国",
                                     "latitude": 40.71, "longitude": -74.01}]}
            seen["url"] = url
            return {
                "current_weather": {"temperature": 12.0, "windspeed": 3.0,
                                    "weathercode": 1, "time": "2026-11-11T10:00"},
                "daily": {
                    "time": ["2026-11-11", "2026-11-12", "2026-11-13"],
                    "temperature_2m_max": [17.0, 15.0, 8.0],
                    "temperature_2m_min": [8.0, 7.0, 4.0],
                    "precipitation_probability_max": [0, 0, 0],
                },
            }

        engine = intl._build_open_meteo_engine({"timeout": 8})
        with patch.object(weather, "_http_json", side_effect=fake_json):
            res = engine("纽约未来3天天气", 2)

        self.assertIn("timezone=auto", seen["url"])
        self.assertNotIn("Asia%2FShanghai", seen["url"])
        self.assertEqual(len(res), 2, res)


class TestConfigDrivenEngines(unittest.TestCase):
    """config 驱动引擎（type: http + output_map）：构建并解析样例响应。"""

    def setUp(self):
        sys.path.insert(0, str(SKILL_DIR / "scripts"))
        import engines
        self.reg = engines.get_registry()

    def _call_with_response(self, name, payload):
        import json as _json
        import io
        class R:
            def __init__(self, data):
                self._data = data
                self.headers = {}
            def read(self):
                return self._data
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False
        with patch("urllib.request.urlopen", return_value=R(_json.dumps(payload).encode())):
            return self.reg[name]("q", 3)

    def test_gov_policy(self):
        payload = {"code": 200, "searchVO": {"totalCount": 737, "listVO": [
            {"title": "国务院关于印发文件的通知", "url": "https://www.gov.cn/zhengce/1",
             "summary": "摘要", "pubtimeStr": "2026.07.23"},
        ]}}
        res = self._call_with_response("gov_policy", payload)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["title"], "国务院关于印发文件的通知")
        self.assertEqual(res[0]["published_at"], "2026.07.23")

    def test_qiita(self):
        payload = [{"title": "Python入門", "url": "https://qiita.com/x/1",
                    "body": "本文", "likes_count": 10}]
        res = self._call_with_response("qiita", payload)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["title"], "Python入門")

    def test_fr_opendata(self):
        payload = {"data": [{"title": "Budget Climat", "description": "desc",
                             "id": "67e1", "url": ""}]}
        res = self._call_with_response("fr_opendata", payload)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["title"], "Budget Climat")
        self.assertIn("67e1", res[0]["url"])

    def test_all_registered(self):
        # europeana 已禁用（官方 demo key api2demo 失效 401，见 config.yaml note）
        for name in ("gov_policy", "qiita", "fr_opendata", "cnii", "ndl",
                     "kor_law", "hatena_bookmark", "dnb", "doaj",
                     "hal", "eu_opendata", "open_meteo"):
            self.assertIn(name, self.reg, f"{name} 未注册")


class TestSearchMySite(_BuilderCase):
    HTML = """<html><body>
<div class="search-result sms-b-72">
<h2 class="sms-result-title"><a href="https://blog.example.com/post/1" class="result-title">
<span class="result-title-txt">My Self Hosted Email Setup</span></a></h2>
<p><a href="https://blog.example.com/post/1" class="result-link">https://blog.example.com/post/1</a></p>
</div>
</body></html>"""

    def test_parse(self):
        res = self.run_case(intl._build_searchmysite_engine, self.HTML)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["title"], "My Self Hosted Email Setup")
        self.assertEqual(res[0]["url"], "https://blog.example.com/post/1")

    def test_empty(self):
        res = self.run_case(intl._build_searchmysite_engine, "<html></html>")
        self.assertEqual(res, [])


class TestLieu(_BuilderCase):
    HTML = """<html><body>
<ul><li class="result"><a href="https://q.pfiffer.org/resume">q.pfiffer.org/resume</a></li>
<li class="entry"><a href="https://flower.codes/category/web">flower.codes</a></li></ul>
</body></html>"""

    def test_parse(self):
        res = self.run_case(intl._build_lieu_engine, self.HTML)
        self.assertEqual(len(res), 2)
        self.assertEqual(res[0]["url"], "https://q.pfiffer.org/resume")


class TestOpenSky(_BuilderCase):
    def test_parse(self):
        payload = {"states": [
            ["87455c", "ANA270 ", "Japan", 1786365374, 1786365374, 139.78, 35.56,
             None, True, 7.72, 67.5, None, None, None, "4653", False, 0],
        ]}
        res = self.run_case(intl._build_opensky_engine, payload, query="东京航班")
        self.assertEqual(len(res), 1)
        self.assertIn("ANA270", res[0]["title"])
        self.assertIn("Japan", res[0]["title"])

    def test_no_known_city(self):
        res = self.run_case(intl._build_opensky_engine, {"states": []}, query="xyzabc")
        self.assertEqual(res, [])


class TestElectricityMaps(_BuilderCase):
    def test_parse(self):
        payload = {"FR": {"zoneName": "France", "countryCode": "FR",
                          "isCommerciallyAvailable": True, "tier": "TIER_A"},
                   "JP": {"zoneName": "Japan", "countryCode": "JP"}}
        res = self.run_case(intl._build_electricity_maps_engine, payload, query="france")
        self.assertEqual(len(res), 1)
        self.assertIn("France", res[0]["title"])

    def test_no_match(self):
        res = self.run_case(intl._build_electricity_maps_engine, {"FR": {"zoneName": "France"}},
                            query="zzzz")
        self.assertEqual(res, [])


class TestUsda(_SpecCase):
    # 2026-11-10：usda 的专用 builder 已归一为 type: http + output_map
    # （见 engines/specs/usda.yaml）。锁住归一后的等价契约。
    SPEC = {
        "engine_id": "usda", "format": "json",
        "output_map": {
            "items": "foods",
            "item_title": "description",
            "item_summary_template": "{foodCategory} · {brandOwner} · FDC {fdcId}",
            "item_url_template": "https://fdc.nal.usda.gov/food-details/{fdcId}/nutrients",
        },
    }

    def test_parse(self):
        payload = {"totalHits": 25685, "foods": [
            {"description": "APPLE, RAW", "fdcId": 45400,
             "foodCategory": "Fruits", "brandOwner": "Generic"},
        ]}
        res = self.parse("usda", payload, self.SPEC)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["title"], "APPLE, RAW")
        self.assertIn("45400", res[0]["url"])
        self.assertIn("FDC 45400", res[0]["snippet"])


class TestTatoeba(_SpecCase):
    SPEC = {
        "engine_id": "tatoeba", "format": "json",
        "output_map": {
            "items": "results",
            "item_title": "text",
            "item_summary": "lang",
            "item_summary_template": (
                "{translations.0.0.text} ⇄ {translations.0.1.text} ⇄ "
                "{translations.1.0.text} ⇄ {translations.1.1.text} ⇄ "
                "{translations.2.0.text} ⇄ {translations.2.1.text}"),
            "url_template": "https://tatoeba.org/en/sentences/show/{id}",
        },
    }

    def test_parse_list_results(self):
        payload = {"paging": {}, "results": [
            {"id": 14006447, "text": "Hello world!", "lang": "eng",
             "translations": [[{"id": 1, "text": "你好，世界！", "lang": "cmn"}]]},
        ]}
        res = self.parse("tatoeba", payload, self.SPEC)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["title"], "Hello world!")
        self.assertIn("你好", res[0]["snippet"])

    def test_no_translation_falls_back_to_lang(self):
        """无译文时模板落空，必须回落到 item_summary（lang），不得输出空 snippet。"""
        payload = {"results": [{"id": 1, "text": "Hi", "lang": "eng", "translations": []}]}
        res = self.parse("tatoeba", payload, self.SPEC)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["snippet"], "eng")


class TestFigshare(_SpecCase):
    SPEC = {
        "engine_id": "figshare", "format": "json",
        "output_map": {
            "items": ".",
            "item_title": "title",
            "item_url": "url_public_html",
            "item_summary_template": "DOI: {doi}",
        },
    }

    def test_parse(self):
        payload = [{"id": 33197788, "title": "Sinefungin synthesis",
                    "doi": "10.1021/jacs.6c10565.s001",
                    "url_public_html": "https://figshare.com/articles/dataset/1",
                    "url_public_api": "https://api.figshare.com/v2/articles/33197788"}]
        res = self.parse("figshare", payload, self.SPEC)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["title"], "Sinefungin synthesis")
        self.assertIn("figshare", res[0]["url"])
        self.assertIn("10.1021", res[0]["snippet"])


class TestTencentKline(_BuilderCase):
    def test_parse(self):
        def fake_json(url, timeout):
            if "smartbox" in url:
                return None  # 走 _resolve 的 urlopen 路径（下面 mock）
            return {"code": 0, "data": {"sh600519": {"qfqday": [
                ["2026-08-06", "1310.000", "1308.550", "1314.400", "1300.010", "25463"],
                ["2026-08-07", "1308.660", "1309.220", "1315.280", "1301.000", "24976"],
            ]}}}
        engine = intl._build_tencent_kline_engine({"timeout": 8})
        import urllib.request as _ur

        class R:
            def __init__(self, b): self._b = b
            def read(self): return self._b
            def __enter__(self): return self
            def __exit__(self, *a): return False

        def fake_open(req, timeout=8):
            u = req.full_url if hasattr(req, 'full_url') else str(req)
            if "smartbox" in u:
                return R('v_hint="sh~600519~贵州茅台~600519~gp~A股~贵州茅台~GP-A"'.encode("gbk"))
            return R(json.dumps(fake_json(u, timeout)).encode())

        real_open = _ur.urlopen
        _ur.urlopen = fake_open
        try:
            with patch.object(intl, "_http_json", side_effect=lambda u, t, engine="": fake_json(u, t)):
                res = engine("贵州茅台 k线", 2)
        finally:
            _ur.urlopen = real_open
        self.assertEqual(len(res), 2)
        self.assertIn("1310.000", res[0]["snippet"])


class TestQqMusic(_BuilderCase):
    def test_parse(self):
        payload = {"code": 0, "data": {"song": {"list": [
            {"songname": "搁浅", "songmid": "003X", "albumname": "七里香",
             "singer": [{"name": "周杰伦"}]},
        ]}}}
        engine = intl._build_qq_music_engine({"timeout": 8})
        import urllib.request as _ur

        class R:
            def __init__(self, b): self._b = b
            def read(self): return self._b
            def __enter__(self): return self
            def __exit__(self, *a): return False

        def fake_open(req, timeout=8):
            return R(json.dumps(payload).encode())

        real_open = _ur.urlopen
        _ur.urlopen = fake_open
        try:
            res = engine("周杰伦", 3)
        finally:
            _ur.urlopen = real_open
        self.assertEqual(len(res), 1)
        self.assertIn("搁浅", res[0]["title"])
        self.assertIn("周杰伦", res[0]["title"])
        self.assertIn("003X", res[0]["url"])


class TestNewEnginesRegistered(unittest.TestCase):
    def test_all_registered(self):
        import engines
        reg = engines.get_registry()
        for name in ("searchmysite", "lieu", "opensky", "electricity_maps",
                     "usda", "tatoeba", "figshare", "tencent_kline", "qq_music",
                     "open_meteo_aq", "opencitations"):
            self.assertIn(name, reg, f"{name} 未注册")


class TestAirQuality(_BuilderCase):
    def test_place_and_measures(self):
        def fake_json(url, timeout, engine=""):
            if "geocoding" in url:
                self.assertIn("%E5%8C%97%E4%BA%AC", url)
                self.assertNotIn("%E7%A9%BA%E6%B0%94", url)
                return {"results": [{"name": "北京", "country": "中国",
                                     "latitude": 39.9, "longitude": 116.4}]}
            return {"current": {"time": "2026-12-09T08:00", "pm2_5": 35.2,
                                "pm10": 50, "us_aqi": 100, "european_aqi": 80}}
        engine = intl._build_open_meteo_aq_engine({"timeout": 8, "_name": "open_meteo_aq"})
        with patch.object(weather, "_http_json", side_effect=fake_json):
            res = engine("北京空气质量", 3)
        self.assertEqual(len(res), 1)
        self.assertIn("空气质量", res[0]["title"])
        self.assertIn("PM2.5 35.2", res[0]["snippet"])
        self.assertIn("美国 AQI 100", res[0]["snippet"])
        self.assertEqual(res[0]["source"], "open_meteo_aq")


class TestCitationGraph(unittest.TestCase):
    def test_lists_titles_when_openalex_is_down(self):
        import engines_builders_science as science

        def fake_json(url, timeout, engine=""):
            if "citation-count" in url:
                return [{"count": "12"}]
            if "/references/" in url:
                return [{"cited": "10.1000/ref.1", "creation": "2020-01-01", "citing": "10.1038/nature12373"}]
            if "/citations/" in url:
                return [{"citing": "10.1000/cite.1", "cited": "10.1038/nature12373", "creation": "2024-05-01"}]
            if "openalex" in url:
                raise RuntimeError("429")
            if "crossref" in url:
                return {"message": {"items": [
                    {"DOI": "10.1000/cite.1", "title": ["Citing Paper"]},
                    {"DOI": "10.1000/ref.1", "title": ["Referenced Paper"]},
                ]}}
            raise AssertionError(url)
        engine = science._build_opencitations_engine({"timeout": 8, "_name": "opencitations"})
        with patch.object(science, "_http_json", side_effect=fake_json):
            res = engine("10.1038/nature12373 被谁引用", 5)
        titles = [row["title"] for row in res]
        self.assertEqual(titles[0], "10.1038/nature12373 被引 12 次")
        self.assertTrue(any("施引 · Citing Paper" in title for title in titles))
        self.assertTrue(any("参考文献 · Referenced Paper" in title for title in titles))
        self.assertTrue(all(row["url"].startswith("https://doi.org/") for row in res))

    def test_default_five_keeps_both_sides(self):
        import engines_builders_science as science

        def fake_json(url, timeout, engine=""):
            if "citation-count" in url:
                return [{"count": "20"}]
            if "/references/" in url:
                return [{"cited": f"10.1000/ref.{i}", "creation": f"2020-01-0{i}"} for i in range(1, 7)]
            if "/citations/" in url:
                return [{"citing": f"10.1000/cite.{i}", "creation": f"2024-01-0{i}"} for i in range(1, 7)]
            return {}
        engine = science._build_opencitations_engine({"timeout": 8, "_name": "opencitations"})
        with patch.object(science, "_http_json", side_effect=fake_json):
            res = engine("10.1038/nature12373 被谁引用", 5)
        titles = [row["title"] for row in res]
        self.assertLessEqual(len(res), 5)
        self.assertTrue(any(title.startswith("施引 ·") for title in titles))
        self.assertTrue(any(title.startswith("参考文献 ·") for title in titles))
        with patch.object(science, "_http_json", side_effect=fake_json):
            wide = engine("10.1038/nature12373 被谁引用", 10)
        wide_titles = [row["title"] for row in wide]
        self.assertLessEqual(len(wide), 5)
        self.assertIn("被引 20 次", wide_titles[0])
        self.assertTrue(any(title.startswith("参考文献 ·") for title in wide_titles))

    def test_routes(self):
        from route import route_query
        air = route_query("北京空气质量", mode="fast", depth="fast")
        self.assertEqual(air["domain"], "air_quality")
        self.assertEqual(air["engines"][0], "open_meteo_aq")
        weather = route_query("北京天气", mode="fast", depth="fast")
        self.assertEqual(weather["domain"], "weather_query")
        self.assertNotEqual(weather["engines"][0], "open_meteo_aq")
        cite = route_query("10.1038/nature12373 被谁引用", mode="fast", depth="fast")
        self.assertEqual(cite["domain"], "citation_graph")
        self.assertEqual(cite["engines"][0], "opencitations")
        paper = route_query("空气质量 论文", mode="fast", depth="fast")
        self.assertNotEqual(paper["domain"], "air_quality")

    def test_titles_raced_does_not_block_on_hung_peer(self):
        import time
        import engines_builders_science as science

        def slow_openalex(dois, timeout, engine):
            time.sleep(2.5)
            return {}

        def fast_crossref(dois, timeout, engine):
            return {"10.1000/a": "Fast Crossref Title"}

        t0 = time.monotonic()
        with patch.object(science, "_titles_openalex", side_effect=slow_openalex), \
             patch.object(science, "_titles_crossref", side_effect=fast_crossref):
            titles = science._titles_raced(["10.1000/a"], timeout=0.9, engine="opencitations")
        elapsed = time.monotonic() - t0
        self.assertEqual(titles, {"10.1000/a": "Fast Crossref Title"})
        self.assertLess(elapsed, 1.8, f"_titles_raced blocked for {elapsed:.2f}s waiting for hung peer")


if __name__ == "__main__":
    unittest.main()
