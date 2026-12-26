# Argo 引擎能力支持矩阵（自动生成）

> 本文件由 `scripts/gen_capability_matrix.py` 从 `engines/specs/*.yaml` 生成，**勿手改**。
> 改声明后重新生成：`python3 scripts/gen_capability_matrix.py`；过期会被 `tests/test_capability_matrix.py` 拦下。

## 一、时间点检索（`--as-of`）

默认所有引擎只接受文本查询、不支持 `--as-of`；传入 `--as-of` 时必须显式指定下表中的引擎，
其它引擎会直接报错（不会静默忽略时间点）。

| 引擎 | 支持 as_of | 必须带 as_of | 状态 | 需自备密钥 | 说明 |
|---|---|---|---|---|---|
| `epochal_time_portal` | 是 | 是 | 已停用 | EPOCHAL_API_KEY | Epochal Time Portal（按 --as-of 时刻检索历史网页快照；需 EPOCHAL_API_KEY） |

共 1 个引擎声明支持 `--as-of`。

## 二、非纯文本输入（图片输入）

未列出的引擎默认 `input_kinds = [text]`（query 为关键词）。

| 引擎 | 输入类型 | 状态 | 需自备密钥 | 说明 |
|---|---|---|---|---|
| `animetrace` | image_url, image_local | 显式专用 | — | AnimeTrace 动漫角色识别（query 为图片 URL 或本地图片路径，免 key，给作品名与角色名，按 IP 限频） |
| `byted_global_visual` | image_url, image_local | 需密钥 + 显式专用 | ARGO_BYTED_API_KEY / ARGO_WEB_SEARCH_API_KEY / WEB_SEARCH_API_KEY | 豆包搜索 Global 图搜图（SearchType=visual；query 为图片 URL 或本地图片路径，返回相似商品/图片页与结果图） |
| `deepseek_visual` | image_url, image_local | 需密钥 + 显式专用 | DEEPSEEK_API_KEY | DeepSeek 官方以图搜图（type=image_to_image，支持公网 URL/本地 Base64、region 区域裁剪与辅助文本检索） |
| `google_lens` | image_url, image_local | 需密钥 + 显式专用 | ARGO_SERPAPI_API_KEY | Google Lens 通用视觉反查（query 为公网图片 URL 或本地图片路径，本地图经 SerpAPI Image API 上传，付费档 250 次/月免费额度，回精确匹配/视觉相似/相关网页三档）；cost_per_call ¥0.11 按 Developer 计划 $75/5000 次折算，仅面板估算，不代表实扣 |
| `saucenao` | image_url, image_local | 需密钥 + 显式专用 | ARGO_SAUCENAO_API_KEY | SauceNAO 二次元图源反查（query 为图片 URL 或本地图片路径，免费 key 150 次/日，给相似度与 Pixiv 等出处页） |
| `tracemoe` | image_url | 显式专用 | — | trace.moe 动画场景识别（query 为图片 URL，免 key，给作品名+集数+时间点，按出口 IP 限频） |

## 三、停用引擎与原因

| 引擎 | 原因 |
|---|---|
| `epochal_free` | 本机实测 403 url_not_allowed：Epochal 仅限美国地区访问，待地区限制放开后再启用 |
| `epochal_time_portal` | 未完成真实联网验收（本机缺 EPOCHAL_API_KEY）；补 key 验收后启用 |
| `realtime_index` | 运行时按 realtime-index CLI 是否存在翻转（config._validate_engine_paths）；未安装 CLI 时等效停用，装好后无需改代码自动启用 |

统计：共 324 个引擎声明；支持 as_of 1 个；非纯文本输入 6 个；停用 3 个。
