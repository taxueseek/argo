# Argo v2.23.0

## English

- Fetch scores the full page, and industry research shares one offline report.
- **What's New**:
  - **Full-page fetch scoring, quarantined archives, and a shared delivery floor**: Long pages are scored from the full capture of that fetch. An 80-character delivery window previously dropped a passing page from 0.91 to 0.28 and marked it failed. Text placed past the delivery window is no longer stored in the text archive or returned by a later offset read; if the detector itself errors, the text is quarantined and marked failed instead of being returned as clean. A clean page of about 16,000 characters costs about 13.5 ms more to archive. MediaWiki edit controls no longer become section titles (checked with synthetic wiki HTML; a live wiki fetch failed). The fetch cache generation moves to v3, so previously clipped cached pages are fetched again. Positive `argo fetch --max-chars` values now deliver at least 500 characters, matching the tool-call floor. `0` still means no delivery cap. A real subprocess check covered 80, 500, and 0.
  - **Industry research on one preset, on the command line and in the DSH plugin**: `argo-wide-research --preset industry` runs the same four tracks in both places. A report missing a falsification or a stated quantitative basis caps its conclusion at medium. A complete report stays high. `--write-html` writes one offline page and escapes script tags. The plugin's tracks, warning ids, and page bytes match the command-line report.
  - **Shorter fast-mode tail wait, smaller YAML**: When fast mode is left on the default tail wait and `ARGO_STRAGGLER_GRACE_S` is unset, the wait after a deliverable result changes from 1.5 seconds to 0.5 seconds. auto and deep stay on 1.5 seconds. This is the scheduled wait, not a live before-and-after of result counts. `argo search --yaml` averaged 3604 bytes to 2713 bytes across 8 real queries (−24.7%). Results can carry a light source tier: primary, news, or community (30 of 40 results in that sample).
  - **Optional SubQ Snap evidence channel**: Semantic evidence can use SubQ Snap. The default remains gemini. Set the transport to `subq` and provide `ARGO_SUBQ_API_KEY`. On the recorded probe set, labels stayed close to the existing fallback, the strongest separation was 0.944 against 0.018, unrelated items scored 0.998, and single-item latency was 0.65–1.07 seconds. Output on that channel is not billed as chat. The classify transport needs a paid key. An anonymous call still returns HTTP 403, and it is not used unless you select it.
  - **Local outline uses a syntax tool only when a real call works**: Local code outline can expand by syntax, summarize a directory, and keep fenced Markdown intact. The syntax tool counts as available only after one real outline call returns a parseable line. A help screen that exits 0 is no longer enough.
  - **DSH follow-up, source checks, and quieter setup**: Follow-up history now carries the source the host expects, so replay no longer throws on a bare assistant turn (Issue #63). Blank history entries are dropped before the last six turns are kept, and a stream error keeps the model name instead of falling back to unknown. An older request can no longer clear the loading state of a newer one. Search-result, message, and host-slot boundaries are checked as contracts (300 A/B runs on the result shape). Public source canaries for Hacker News, Wikipedia, and Open Library passed 3/3. The layered schedule covers the 316-source set in tests. Paid-source live probes were not run. The release bad-case count includes only causes a code change can fix. Upstream network, quota, and rate limits are listed aside, and one engine keeps a single breaker snapshot per day. Missing PyYAML warns once per process and continues on the built-in defaults. The source-lifecycle command already prints JSON, and the switch that did not change that output is gone. Template runs stop at 120 seconds.
- **Key Improvements**:
  - Switch documentation lives in its own page, so the usage page is no longer the whole switch table.
  - Engine specs are read from the loaded configuration when the engine module is not already imported, so a failed import does not replace the engine list.
- **Breaking Changes**:
  - Fast mode's default tail wait is 0.5 seconds when you do not set `ARGO_STRAGGLER_GRACE_S`. auto and deep are unchanged.
  - `argo fetch --max-chars` with a positive number below 500 now returns 500 characters. `0` is unchanged.
  - Passing `--json` to the source-lifecycle command is now an unknown-argument error. The command's only output was already JSON.
  - Fetch caches written by the previous pipeline generation are discarded once and fetched again.

---

## 中文

**版本**：2.23.0
**定位**：抓取按全文评分并隔离窗口外注入，行业研究两端输出同一份离线报告，fast 档缩短尾等待。

### 这次更新有什么

- **抓取按全文评分，窗口外的注入进不了存档**：长文按同一次抓取的全文评分。交付窗口缩到 80 字时，合格页的分数会从 0.91 掉到 0.28 并被标成不合格，现在不会。放在交付窗口之后的注入不再写入正文存档，按偏移回读也读不到；检测器自己出错时改为隔离，不再把原文标成合格。约 1.6 万字的干净正文，写存档多约 13.5 毫秒。维基的编辑控件不再进小节标题（用合成维基页面核对；当时没能打开真实维基页）。抓取缓存代数升到 v3，以前按短窗口裁过的缓存会重新抓。`argo fetch --max-chars` 的正数最小交付 500 字，与工具调用的下限一致；`0` 仍表示不截断。80、500、0 三个值用真实子进程核对过。
- **行业研究在命令行和 DSH 插件上是同一套预设**：`argo-wide-research --preset industry` 两边都走四条轨道。缺证伪或没写清数量口径时，结论上限是 medium；写全则保持 high。`--write-html` 写出一份离线页面，并转义脚本标签。插件的轨道、警告编号和页面字节与命令行报告一致。
- **fast 档少等慢源，YAML 更短**：fast 档没单独设置 `ARGO_STRAGGLER_GRACE_S`、且仍是默认尾等待时，已经有可交付结果之后的等待从 1.5 秒改为 0.5 秒。auto 和 deep 仍是 1.5 秒。这是排期等待，不是一次线上搜索的条数对照。`argo search --yaml` 在 8 条真实查询上平均从 3604 字节降到 2713 字节（−24.7%），结果可以带上来源层级：primary、news、community（该样本 40 条里 30 条有层级）。
- **语义证据可以改走 SubQ Snap，默认不变**：默认仍是 gemini。把传输设为 `subq` 并提供 `ARGO_SUBQ_API_KEY` 后走 SubQ Snap。记录中的探针集上，标签与原有降级通道接近，区分度最好的一组是 0.944 对 0.018，无关条目 0.998，单条延迟 0.65–1.07 秒，这条通道的输出不按聊天计费。classify 传输需要付费密钥，匿名调用仍返回 HTTP 403，不显式选择就不会走。
- **本地大纲只在语法工具真能跑通时启用**：本地代码大纲可以按语法展开、给目录做摘要，并保持围栏里的 Markdown 不被拆开。语法工具要有一次真实大纲调用返回可解析的一行，才算可用。帮助信息退出码为 0 不再够用。
- **DSH 追问、源探测和更安静的启动**：追问历史会补上宿主要求的消息来源，裸的助手轮次不再让回放抛错（Issue #63）。空白历史会先去掉，再保留最近 6 轮；流式报错保留模型名，不再退成 unknown。旧请求的收尾不会清掉新搜索的加载状态。搜索结果、消息和宿主槽位的边界有契约测试（结果形状做了 300 次对照）。Hacker News、Wikipedia、Open Library 的公开源存活探测 3/3 通过。分层排期对 316 个源的覆盖有测试；付费源的真实联网探测这次没跑。发布用的坏例计数只统计改代码能修的根因，上游网络、配额和限流另列；同一引擎同一天的熔断快照只记一条。缺少 PyYAML 时同一次运行只提示一次，并继续用内置默认配置。源生命周期命令的输出本来就是 JSON，去掉了不改变输出的 `--json`。模板命令最多等 120 秒。

### 验证

- 全量 `pytest -q tests/` 退出码 0，墙钟 385 秒。当时行为提交是 `fbe232d`，版本声明已经是 2.23.0。
- 提交 `fbe232d` 时快门禁通过：110 条 Python 快门禁与 189 项 DSH 插件测试。
- 本版发版校验返回通过，覆盖 v2.22.0 之后 16 笔提交，文案泄露命中 0。fast 档尾等待的证据是排期测试里的墙钟，不是线上搜索的条数对照。
- 付费源真实联网、真实维基页和 Windows 真机没有跑。

### 兼容性

- fast 档的默认尾等待在未设置 `ARGO_STRAGGLER_GRACE_S` 时改为 0.5 秒。auto 与 deep 不变。
- `argo fetch --max-chars` 传入小于 500 的正数时，现在交付 500 字。`0` 的含义不变。
- 源生命周期命令再写 `--json` 会报未知参数。它的输出本来就是 JSON。
- 上一版抓取缓存会失效一次并重新抓取。
- 语义证据的默认通道仍是 gemini。`--agent`、`--json`、`--yaml`、`--envelope` 与既有子技能入口保持可用。

### 致谢

- Issue #63：DSH 追问回放缺少消息来源时会抛错，本版已补上回归。
