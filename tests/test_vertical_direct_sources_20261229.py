#!/usr/bin/env python3
"""三域免密钥官方直连源（AniList / ChEMBL / NHTSA 召回）单元测试（离线，mock 网络）。

覆盖 2026-12-29 三域补源：
  - anilist：GraphQL 解析、中文别名回填（修双语相关度断层）、空查询返回空
  - chembl：声明式 spec 过契约 lint、字段映射出结构化药物信息
  - nhtsa_recalls：查询解析（英/中/噪声/缺字段不猜）、官方召回记录映射
"""
from __future__ import annotations

import io
import json
import sys
from pathlib import Path
from typing import Any

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import engines_base  # noqa: E402
import engines_builders_batch9 as B9  # noqa: E402
import engines_builders_media as BM  # noqa: E402
from yaml_load import load as yaml_load  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


class _Resp:
    def __init__(self, payload: Any):
        self._raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


_ANILIST_PAYLOAD = {
    "data": {
        "Page": {
            "media": [
                {
                    "id": 16498,
                    "title": {"romaji": "Shingeki no Kyojin", "english": "Attack on Titan", "native": "進撃の巨人"},
                    "synonyms": ["SnK", "AoT", "进击的巨人"],
                    "siteUrl": "https://anilist.co/anime/16498",
                    "episodes": 25,
                    "averageScore": 85,
                    "description": "Several hundred years ago, humans were nearly exterminated by titans.",
                    "startDate": {"year": 2013},
                    "coverImage": {"medium": "https://s4.anilist.co/file/anilistcdn/cover.jpg"},
                    "format": "TV",
                    "status": "FINISHED",
                }
            ]
        }
    }
}


def test_anilist_maps_structured_fields_and_chinese_synonym(monkeypatch):
    monkeypatch.setattr(BM, "http_open", lambda req, timeout=None, engine="": _Resp(_ANILIST_PAYLOAD))
    eng = BM._build_anilist_engine({"_name": "anilist", "timeout": 5})
    rows = eng("进击的巨人 动漫", 3)
    assert len(rows) == 1
    row = rows[0]
    assert "进击的巨人" in row["title"] and "Attack on Titan" in row["title"]
    assert row["url"] == "https://anilist.co/anime/16498"
    assert "25 集" in row["snippet"] and "评分 85" in row["snippet"] and "2013" in row["snippet"]
    assert row["image_url"].startswith("https://")
    assert row["source"] == "anilist"


def test_anilist_empty_query_returns_empty():
    eng = BM._build_anilist_engine({"_name": "anilist", "timeout": 5})
    assert eng("   ", 3) == []


def test_chembl_spec_passes_contract_lint_and_maps_fields(monkeypatch):
    from lint_spec_contracts import lint_specs, load_specs
    violations = lint_specs(load_specs())
    assert violations == []
    spec = yaml_load(str(ROOT / "engines" / "specs" / "chembl.yaml"))
    spec["_name"] = "chembl"
    payload = {
        "molecules": [
            {
                "molecule_chembl_id": "CHEMBL25",
                "pref_name": "ASPIRIN",
                "molecule_type": "Small molecule",
                "max_phase": "4.0",
                "first_approval": 1950,
            }
        ]
    }
    monkeypatch.setattr(engines_base, "_http_get_raw", lambda *a, **k: json.dumps(payload))
    eng = engines_base._build_http_engine(spec)
    rows = eng("aspirin", 3)
    assert len(rows) == 1
    assert rows[0]["title"] == "ASPIRIN"
    assert "CHEMBL25" in rows[0]["url"]
    assert "最大临床阶段 4.0" in rows[0]["snippet"]


def test_nhtsa_query_parse_english_and_chinese(monkeypatch):
    monkeypatch.setattr(B9, "_vpic_make_names", lambda *a, **k: ["TOYOTA", "HONDA"])
    assert B9._parse_vehicle_query("Toyota Camry 2024 召回", 5, "nhtsa_recalls") == ("2024", "TOYOTA", "Camry")
    assert B9._parse_vehicle_query("丰田凯美瑞 2024 召回", 5, "nhtsa_recalls") == ("2024", "TOYOTA", "camry")
    assert B9._parse_vehicle_query("本田雅阁 2023 召回", 5, "nhtsa_recalls") == ("2023", "HONDA", "accord")
    assert B9._parse_vehicle_query("汽车 召回", 5, "nhtsa_recalls") == ("", "", "")
    assert B9._parse_vehicle_query("苹果 召回", 5, "nhtsa_recalls") == ("", "", "")


def test_nhtsa_recalls_maps_official_records(monkeypatch):
    monkeypatch.setattr(B9, "_vpic_make_names", lambda *a, **k: ["TOYOTA"])
    payload = {
        "Count": 1,
        "results": [
            {
                "NHTSACampaignNumber": "24V128000",
                "Component": "SEATS",
                "Summary": "Seat bracket may be insufficiently welded.",
                "Consequence": "Increased risk of injury.",
                "Remedy": "Dealers will replace the seat-back frame.",
                "ReportReceivedDate": "22/02/2024",
            }
        ],
    }
    monkeypatch.setattr(B9, "_json", lambda *a, **k: payload)
    eng = B9._build_nhtsa_recalls_engine({"_name": "nhtsa_recalls", "timeout": 5})
    rows = eng("Toyota Camry 2024 召回", 3)
    assert len(rows) == 1
    row = rows[0]
    assert "24V128000" in row["title"] and "SEATS" in row["title"]
    assert row["url"] == "https://www.nhtsa.gov/recalls?nhtsaId=24V128000"
    assert row["published_at"] == "2024-02-22"
    assert "seat-back frame" in row["snippet"]


def test_nhtsa_recalls_skips_unparseable_query(monkeypatch):
    monkeypatch.setattr(B9, "_vpic_make_names", lambda *a, **k: ["TOYOTA"])
    called = {"n": 0}
    def _fail(*a, **k):
        called["n"] += 1
        raise AssertionError("不应发起请求")
    monkeypatch.setattr(B9, "_json", _fail)
    eng = B9._build_nhtsa_recalls_engine({"_name": "nhtsa_recalls", "timeout": 5})
    assert eng("汽车 召回", 3) == []
    assert called["n"] == 0
