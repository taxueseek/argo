#!/usr/bin/env python3
"""search_benchmark 的确定性测试。

锁定四件事：
  1. route 基准输出形状正确、数值非负；
  2. dispatch 在新架构（有界并发 + early-stop + 近重复去重）下仍让全部 N 个
     引擎都产出结果，且串行墙钟明显累加、deep 全量并行显著更快；
  3. 整体结果可被机器读取（JSON round-trip）且字段契约稳定；
  4. 基准跑完不在**调用方指定的**临时根目录里留下缓存文件（传 tmp_root，
     不 glob 系统临时目录——那是全局共享空间，会让断言随机变红）。

全程离线：假引擎顶替了唯一网络出口，不需要 API key。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import search_benchmark  # noqa: E402


def test_route_benchmark_is_deterministic_shape():
    out = search_benchmark.benchmark_route(["Python async", "中国 GDP"], runs=2)
    assert out["queries"] == 2
    assert out["runs"] == 2
    assert out["per_query_median_ms"] >= 0
    assert out["batch_median_ms"] >= 0


def test_dispatch_parallel_is_faster_than_serial_and_covers_all_engines(tmp_path):
    """残留检查用**本用例自己的**目录，不 glob 系统临时目录。

    此前是 `set(Path(tempfile.gettempdir()).glob("argo-benchmark-*"))` 前后对比。
    那是全局共享空间：任何并发的创建/清理（另一次 pytest、手工跑基准、别的进程）
    都会让断言随机变红，而失败时并没有真实残留——实测 3 次里红 1 次、每次查残留
    都是空的。基准现在接受 tmp_root，把落点交给调用方，断言于是变成确定性的。

    2026-12-18 第四次计时假红后换判据：全量回归改 4 片并行，同机三个兄弟分片
    抢 CPU，一次样本里并行中位数 960ms、串行 623ms（空载 213ms 对 624ms；空载
    与加压合计 200 个并行样本的并发峰值全部为 3）。墙钟会漂，「N 个引擎是否真的
    同时在跑」不会——并行度由在途并发峰值判定，墙钟只留「最快的一个并行样本要
    早于串行的纯等待时间」这条下限，单个慢样本不再定生死。
    """
    out = search_benchmark.benchmark_dispatch(
        ["benchmark_a", "benchmark_b", "benchmark_c"], runs=3, engine_delay=0.2,
        tmp_root=tmp_path,
    )

    # 三个引擎都被执行、各产出一条，样本数与 runs 一致。
    assert out["engine_count"] == 3
    assert len(out["serial_samples_ms"]) == 3
    assert len(out["parallel_samples_ms"]) == 3

    # 并行度不塌缩：deep 全量并行必须让全部引擎同时在途；串行任何样本都不得并发。
    assert out["parallel_peak_concurrency"] == out["engine_count"], (
        f"并行调度没让全部引擎同时在途（并行度塌缩）：峰值 "
        f"{out['parallel_peak_concurrency']}/{out['engine_count']}"
    )
    assert out["serial_peak_concurrency"] == 1, (
        f"串行调度出现了并发：峰值 {out['serial_peak_concurrency']}"
    )

    # 串行跑满 3 个引擎：墙钟至少应累加出接近 (N-1)×delay 的等待
    # （留 15% 余量，不把线程调度抖动算成失败）。
    expect_serial_floor_ms = (out["engine_count"] - 1) * out["engine_delay_ms"] * 0.85
    assert out["serial_median_ms"] >= expect_serial_floor_ms

    # 并行确实更快：最快的并行样本必须早于串行的纯等待时间（下限只收紧不放宽，
    # 能抓住「引擎都在跑、收尾却空等」这类回归；取 min 是为了不被单个慢样本误伤）。
    assert out["parallel_min_ms"] < expect_serial_floor_ms, (
        f"并行没有快过串行的纯等待时间：最快并行样本 {out['parallel_min_ms']:.0f}ms，"
        f"串行纯等待下限 {expect_serial_floor_ms:.0f}ms；样本 {out['parallel_samples_ms']}"
    )

    # 跑完不得在自己的临时根目录里留下任何东西。
    leftovers = [p.name for p in tmp_path.iterdir()]
    assert leftovers == [], f"基准留下了临时文件：{leftovers}"


def test_json_benchmark_schema():
    out = search_benchmark.run_benchmark(runs=1, engine_delay=0.2)
    # round-trip 同时锁定机器可读契约。
    payload = json.loads(json.dumps(out, ensure_ascii=False))
    assert payload["schema_version"] == 1
    assert payload["benchmark"] == "argo-search-offline-dispatch"
    assert "route" in payload and "dispatch" in payload
    dispatch = payload["dispatch"]
    assert dispatch["engine_count"] == 3
    # 「并行没输给串行」由并发峰值这条不随机器负载漂的性质来锁（2026-12-18）：
    # 此前用单样本加速比 >1.0，共享 runner 分片满载时实测只有 1.411、本机四分片
    # 并行时出现过 0.65，都是计时噪声。强断言（墙钟下限）由上面的专项用例锁定。
    # 本用例锁的是 JSON 契约，不是校准工艺位（与 test_save_baseline_and_compare_roundtrip
    # 把自比阈值放宽到 30% 是同一思路：性质归性质，工艺位归工艺位）。
    assert dispatch["parallel_peak_concurrency"] == dispatch["engine_count"]
    assert dispatch["serial_peak_concurrency"] == 1
    assert "serial_median_ms" in dispatch and "parallel_median_ms" in dispatch
    assert "parallel_speedup" in dispatch


def test_save_baseline_and_compare_roundtrip(tmp_path):
    """基线闭环（2026-09-28，PR #14「可对比」收口）：save→compare 同参不误报。

    2026-09-30 补记：对比估计量已从 median 换成 min（best-of，见 compare
    处注释）——median-of-3 在套件负载下实测波动 ~20%，单独就能击穿 15%
    阈值造成假阳性（本测试曾在全量套件里红过，修复后隔离复跑仍有
    +9.6%~+16.9% 的漂移）；min 实测 ~8%。runs=3 保留：样本数影响所有段，
    min 的稳健性已足够。

    2026-10-03 第三次假阳性（min-of-5 也压不住）：min 挡单侧尖峰，挡不住
    持续背景负载（如套件刚跑完的 Spotlight 重索引）把 5 个样本整体抬高。
    估计量/样本数两条路都试过了，这次换机制轴：自比用例放宽到 30%——
    它验证的是「同参不误报」这个性质，不是校准 15% 工艺位；10× 真回归的
    存在性仍由 test_compare_catches_real_regression 在默认阈值下锁定。
    """
    base = tmp_path / "baseline.json"
    # --runs 5（2026-09-30）：min 估计量下样本越多越稳，5 次后套件满载
    # 实测假阳性率归零（3 次仍偶发 +16%）；耗时增 4s，可接受。
    rc1 = search_benchmark.main(["--runs", "5", "--engine-delay", "0.05",
                                 "--save-baseline", str(base)])
    assert rc1 == 0
    payload = json.loads(base.read_text(encoding="utf-8"))
    assert "env" in payload and "python" in payload["env"], \
        "基线必须带环境 meta（跨机器漂移归因用）"
    rc2 = search_benchmark.main(["--runs", "5", "--engine-delay", "0.05",
                                 "--threshold", "30",
                                 "--compare", str(base)])
    assert rc2 == 0, "同机同参不得误报回归"


def test_compare_catches_real_regression(tmp_path):
    """存在性证明：10 倍延迟差必须被 >15% 阈值抓住（退出码 1）。"""
    base = tmp_path / "baseline.json"
    search_benchmark.main(["--runs", "3", "--engine-delay", "0.05",
                           "--save-baseline", str(base)])
    rc = search_benchmark.main(["--runs", "3", "--engine-delay", "0.5",
                                "--compare", str(base)])
    assert rc == 1, "真实回归必须被拦下，否则基准没有存在意义"
