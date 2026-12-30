# 20261230 查询操作符作用域：单一契约 + 能力表派生 + 入口归一 + 结果回显

## 背景与问题

把「site: 这类语法到底还有没有用」的判断落进 argo 时，实测暴露的不是一条
bug，而是四层各自为政（2026-12-30 审计，离线可复现）：

1. **能力不可见**：`compile_provider_params` 是「谁原生下推了什么」的唯一事实，
   但它藏在 if 链里；`docs/ENGINE_CAPABILITIES.md` 只有 as_of / 输入类型 / 效果层，
   没有操作符一节。选源（`site_scoped_engine`）、文档、schema 三处各自记一份。
2. **入口不归一**：`site: gov.cn`（冒号后带空格，Google 文档明说不生效）解析层
   直接放过，整条约束退化成检索词；`-site: spam.com` 更糟——退化成排除词
   `site:` 并记进 dropped。
3. **传播会丢**：深度研究 / 广泛研究在入口不解析操作符，english anchor 把
   `site:gov.cn` 当唯一检索词发出空查询，对比/问句拆分把 `site:` 整条丢掉，
   广泛研究的实体锚点被 `site` 污染（全部来源判离题），自定义轨道完全不继承。
4. **结果不回显**：跑完只看到 `site_filtered`，看不到「谁原生收住了约束、谁只是
   后置过滤」，也看不到被丢弃的非法操作符（只在 `--explain` 的 stderr 里）。

## 决策

1. **能力表是数据，不是注释**：`query_operators.OPERATOR_PUSHDOWN`（引擎 → 原生
   下推的操作符种类）为唯一真源；`tests/test_operator_contract.py` 与
   `compile_provider_params` 双向对拍——表里有而编译不产出、编译产出而表里没有，
   都会红。`docs/ENGINE_CAPABILITIES.md` 第五节由它派生（`gen_capability_matrix.py`）。
2. **入口归一**：`site:` / `-site:` 冒号后的空白在解析层吃掉（shift-left 的最左端），
   不允许一个空格把约束退化成检索词。
3. **入口解析一次，下游全部继承**：`resolve_query_scope` 在 deep_research /
   run_wide_research 入口解析；`serialize_query_operators` 是 parse 的逆，扩词、
   桥接、跨语言溯源、工作包、全部轨道（含自定义轨道、差异化重跑、补漏）用
   `attach_scope_to_items` 继承；子查询仍走 super_search 既有解析路径下推引擎，
   不新造参数面。主题词（build_plan / 改写 / 重排 / 缺口判定 / 实体锚点）不再被操作符污染。
4. **结果回显**：search 结果新增 `operators` 块（生效约束 + `stripped` +
   `invalid` + `pushed_down` + `post_filtered_only`）；研究/广泛研究输出 `query_scope`；
   `argo search --schema` 写明语法与硬软区别。
5. **备选链按能力补全**：`site_scoped_fallbacks` 除 spec 的 `site_filter` 外，
   也纳入能力表里声明 site 下推的引擎（byted / firecrawl），主源失败时不再退回
   不能下推站点的通用池。

## 后果与验证

- 收益：`site:` 类约束在整条链路上是硬约束；能力可查、可测、可回显；备选链覆盖
  从 9 个 spec 引擎扩到能力表里的 11 个（其中 keyless 可调度的 firecrawl 在
  测试环境也进链）。
- 权衡：能力表与编译器双向对拍意味着新增下推引擎必须同时改表与测试，多一步；
  这是刻意的——「声明了却没实现」比「没声明」更坏。
- 验证：`python3 tools/eval/scope_bench.py --json`（离线 A/B，旧 checkout 与新树
  各跑一遍）；`python3 -m pytest tests/test_operator_contract.py
  tests/test_research_query_scope.py`；`bash scripts/pre-commit`；`bash scripts/test-full`。
