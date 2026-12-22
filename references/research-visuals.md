# Argo 研报视觉化伴生规范（Research Visuals）

本规范是 `argo-wide-research` 与 `references/research-protocol.md` 的下游可选呈现协议：只在取证与门禁完成后执行，将已核验的 `dossier` 和账本 `[S#]` 转为减法风格图表与离线单文件图文报告。

## 一、证据前置门禁（画图先过账）

1. **克制数量**：纯文本请求输出 **0 图**；文字主导题 **0 至 2 图**；数据、结构或对比密集题 **2 至 4 组**不同视觉类型。能用原生表格说清的不转图。
2. **与 `quality_gate_results` 联动**：
   - `conclusion_cap == "low"` 或对应维度 `NOT_COVERED` 时，**禁止绘制定量结论图与趋势图**，仅允许画机制、流程或待证结构示意图并显式标注缺口。
   - `conclusion_cap == "medium"` 且涉及数字（如触发 `numeric_needs_numverify` 或 `syndication_inflated_consensus`）时，图注必须标注口径与单源或待复核状态。
   - 图内每一个数据点、正负号、量级单位都必须可回溯至已入账的 `[S#]` 或 `[R#]`（`recomputed_values`），严禁补插未核实的中间年份或外推值。

## 二、视觉分流路由（按信息形态选型）

| 信息形态 | 首选渲染路径 | 硬性约束 |
|---|---|---|
| **表格与规格矩阵** | 原生 Markdown 与 HTML 表格 | 永不转 PNG；离线 HTML 自动启用 `tabular-nums` 对齐 |
| **统计图表、时间轴与架构流程** | 独立 HTML + 内联 SVG（零外链、禁用 matplotlib），Chrome Headless 2x 截图输出 PNG | 无生图模型或无密钥时的默认全能路径；`--window-size=960,640 --force-device-scale-factor=2 --hide-scrollbars` |
| **硬件剖视、结构解剖与空间示意** | 透明底 RGBA PNG（主体无字）放纯白 HTML 画布 + 留白区细引线 HTML 标签 | **严禁在不透明光栅图上直接盖字**；无透明生图能力时降级回纯 HTML 与 SVG 示意图 |
| **地理分布与自然或科学示意** | 透明或白底插图，或先用 HTML 与 SVG 锚定比例再图生图精修 | 保持原始地名、单位与方向逐字一致；无法核实时改用表格或文字 |

Chrome Headless 2x 截图命令模板：

```bash
google-chrome --headless=new --disable-gpu --no-sandbox \
  --force-device-scale-factor=2 --window-size=960,640 \
  --hide-scrollbars --screenshot=visuals/01_<slug>.png \
  "file://<abs-path-to-01_slug.html>"
```

（macOS 可用 `/Applications/Google Chrome.app/Contents/MacOS/Google Chrome` 或 Playwright 截图等效替代。）

## 三、减法视觉工艺（Subtractive Craft）

- **统一画布**：底色默认纯白 `#FFFFFF`，与 `wide_research_presets.render_html_report()` 输出的纯白离线报告无缝融合；主墨 `#111111`、次级文字 `#575B5F`、细分割线 `#D8DCE0`、单一克制强调色 `#1D4ED8`（多序列数据最多加第二种区分色）。
- **清除装饰噪音**：禁用卡片外框、阴影、渐变、装饰徽章、分类胶囊、全大写眉标、图号（如 `Figure 1`）与画布内来源脚注；用留白和 `1px` 细线分组。
- **字与数字纪律**：最多 1 句陈述式主标题（句首大小写），无衬线字体加 `font-variant-numeric: tabular-nums`；数据点、柱顶与折线末端直接标注，原始数值配倍数，多指标优先对齐小倍数图而非双纵轴；不重复相邻表格已完整列出的数字。

## 四、渲染后核验与单文件交付

1. **产物布局**：源码（`visuals/01_<slug>.html`）与终稿（`visuals/01_<slug>.png` 或 `.svg`）统一放在报告同目录的 `visuals/` 子目录下，且只使用相对路径（`wide_research_presets.py` 会拦截绝对路径与 `..` 目录穿越）。
2. **视觉自检门禁**：生成后必须逐张检查终稿图像，核对拼写、箭头方向、坐标刻度、正负号、单位与正文及账本 `[S#]` 完全一致。发现错误修一次；仍不通过则降级回纯 HTML 与 SVG，或直接删除该图改用原生表格。
3. **嵌入与单文件内联**：在定稿 Markdown 中按如下格式嵌入（图片行紧跟斜体来源行）：

```markdown
![核心结论式标题](visuals/01_trend.png)
*Sources: [S1], [S2]*
```

执行 `wide_research.py merge ... --write-html` 时，`persist_html_report()` 会自动把同目录下白名单图片（`.png`、`.jpg`、`.webp`、`.gif`、`.svg`）转成 base64 `data:` URI 内联进 `report.html`（SVG 经 `<img>` 沙盒加载防脚本注入），交付纯离线单文件研报。
