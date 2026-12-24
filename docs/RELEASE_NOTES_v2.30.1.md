# Argo v2.30.1

## English

- **What's New**:
  - **DSH 0.4.0-alpha.1 compatibility**: Adapted the DSH plugin for colon/dot service keys and clean cache teardown on unload, and updated the compatibility ledger alongside full DSH test and `checkJs` CI checks.
  - **Offline report HTML upgrade**: Refined offline research report layouts with subtractive typography and local image inlining, paired with visual report guidelines.
  - **Linux CI gate before tagging**: Release tagging now verifies the target commit has a green Linux CI run before creating the tag.
- **Key Improvements**:
  - **End-to-end fetch budget enforcement**: Propagated the total wall-clock budget through HTTP, browser/cloud lanes, PDF/paper dispatch, WeChat multi-level fallback (including Sogou fallback and exhausted-budget short-circuiting), and early-exit video/specialized channels. Fixed a splitting regression where early-exit timeouts could be clipped to `1.0s` under real monotonic clocks, and preserved URL optimization for the main fallback chain.
  - **No false success on empty bodies**: Unified empty-body checks across video, Zhihu answer, and specialized URL early-exit paths so zero-content responses always return explicit failure instead of masquerading as success.
  - **Safer circuit breaking & health attribution**: Oversized queries and local budget exhaustion no longer trip circuit breakers, write negative cache entries, or penalize healthy engines.
  - **Chinese & mixed math normalization**: Fixed function-argument parenthesis wrapping (e.g. `log2加log2` now evaluates to `0.602` instead of `0.362`), added tens/hundreds readings and colloquial operator cleanup, rejected invalid zero-tens tokens (e.g. `一百零十`), supported `一百十`, and enabled mixed ASCII-operator expressions like `ln2+ln3等于多少`.
  - **Routing & multi-language weather accuracy**: Routed Japanese and other non-Chinese weather queries to global weather sources while keeping Chinese queries on domestic leads; tightened pure-numeric, fake identifier, quantifier-vs-weather, and single-paragraph multi-condition long-query guards; improved coverage-reason transparency and funnel monotonicity.
  - **CLI encoding & cross-platform reliability**: Unified UTF-8 pipe handling and argument parsing order across `quota` and sibling CLIs under GBK pipes (`--help` now prints help cleanly instead of being parsed as an engine name); fixed Linux YAML fast-loader parity (including weather `unless` block formatting and bare-tab/surrogate cases) and local-seek exact rerank parity.
- **Breaking Changes**: None. Existing defaults and CLI/MCP contracts remain compatible.
- **Acknowledgments**: Thanks to @OMSociety for reporting Issues #94 (GBK pipe encoding and `--help` argument parsing in `quota`) and #95 (fetch wall-clock budget enforcement), @antonio-amore-akiki (referenced context PR #59 on research timeout reporting), and @Claude Code (co-authored commit assistance).

---

## 中文

**版本**：2.30.1
**定位**：抓取总预算全链路贯穿与早退回归修复、空正文假成功与误熔断收口、中文/混合算式与多语天气精度升级、DSH `0.4.0-alpha.1` 适配及跨平台 CI 加固。

### 这次更新有什么

- **抓取总预算全链路贯穿与早退回归修复**：将总墙钟预算贯穿 HTTP、浏览器/云渲染车道、PDF/论文分发、微信公众号三级降级（含搜狗兜底预算控制与上游耗尽短路）以及视频/专用 URL 前置通道；修复拆分重构时前置超时在真实单调时钟下被静默截断为 `1.0s` 的回归（实测恢复 `12.0s`），并保留主链 URL 规整结果。
- **空正文假成功收口**：视频页、知乎回答与专用 URL 分发三条早退统一纳入空正文失败守卫，杜绝零正文响应冒充成功。
- **查询超长与本机预算耗尽不再误熔断健康引擎**：本机调度预算耗尽与查询超长仅保留自明归因诊断，不再触发熔断、写入负缓存或降权健康源；同步收口浏览器紧预算穿透与任务空间收尾。
- **中文与混合算式归一精度升级**：修复函数参数括号错配导致的静默错值（如「log2加log2」实测由 `0.362` 修正为 `0.602`）；补齐十位/百位复合读法与口语补语清理；拒识「一百零十」等非法系数以免静默错值，支持「一百十」；兼容「ln2+ln3等于多少」等中英混合算式。
- **路由与多语天气精度加固**：日语及其他外语天气查询统一由全球源领队，中文天气保持国内源不变；收口纯数字空返、伪造试验号冒充、量词误判天气域与单段多条件长查询守卫；补齐覆盖结论原因码与漏斗阶段单调性。
- **DSH `0.4.0-alpha.1` 适配与离线研报升级**：适配冒号/点号服务键与卸载缓存清理，补齐 CI 全量插件测试与 `checkJs` 检查；升级离线 HTML 减法排版与本地图片内联。
- **跨平台编码、YAML 与发版门禁**：统一 `quota` 等 CLI 在 GBK 管道下的 UTF-8 编码与参数解析顺序（`--help` 不再被误判为引擎名）；修复 Linux 下 YAML 快路严格对拍（含天气规则写法）与本机检索子进程精确重排差异；发版切 tag 前强制校验目标提交的 Linux CI 全绿。

### 验证

- 目标测试与门禁：定向测试 177/177 通过（覆盖预算、早退超时、空正文守卫、中文/混合算式、天气路由、模块体积与静默吞错门禁）；`pre-commit` 快门禁 8 片并行全绿，322 个引擎派生件一致性校验通过。
- 修复前后对拍：真实单调时钟下前置超时 `1.0s → 12.0s`；「log2加log2」`0.362 → 0.602`；「一百零十加一」拒识不再返回 `101.0`；「ln2+ln3等于多少」精确求值误差 `0.0`。
- 发版检查：将在 `publish` 阶段自动执行全量预检、打标、推仓、CI 等待与发包核验。

### 兼容性

- 无破坏性变更；既有默认开关、CLI 命令与 MCP 工具契约保持向后兼容。
- 外部贡献致谢：感谢 @OMSociety 反馈 Issue #94（GBK 管道编码与 `--help` 参数解析）与 Issue #95（抓取总预算贯穿），感谢 @antonio-amore-akiki（PR #59 研究超时呈现关联参考），感谢 @Claude Code 协助协同提交。
