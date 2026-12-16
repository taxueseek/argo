# Argo 边界契约

本目录存放跨模块、跨宿主与跨语言边界的唯一契约源。

- `search-outcome.schema.json`：引擎与搜索交付的 `items / errors / warnings` 分离契约。
- `dsh-message.schema.json`：DSH `user / assistant` 消息与 `MessageSource` 契约。
- `host-slots.json`：Argo DSH 插件使用的宿主槽位、kind、option 与支持版本。
- `dsh-capabilities.json`：DSH 设置面板可露出开关的唯一真源；`scripts/sync_backends.py` 从它生成 `packages/dsh-plugin/dsh/specs.js` 与 `client.js` 的开关清单。

运行时实现：

- Python：`scripts/search_outcome.py`
- DSH 插件：`packages/dsh-plugin/dsh/message-contract.js`
- 能力清单生成：`scripts/sync_backends.py`；引擎五态视图：`scripts/capability_ledger.py`

新增契约字段时，先改本目录，再同步运行时校验与回归测试。
