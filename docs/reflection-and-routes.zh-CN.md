# OME、Knowledge 与 Reflection 使用说明

本文说明 EverOS 1.1.0 中 `ome.py`、`knowledge.py` 两个 API route 的职责，
以及 Reflection 如何运行、如何手动触发、如何配置为每天一次。

## Route 职责

### `src/everos/entrypoints/api/routes/ome.py`

`ome.py` 是 OME 离线任务系统的手动触发入口。它只暴露一个接口：

```http
POST /api/v1/ome/trigger
```

请求示例：

```json
{
  "name": "reflect_episodes",
  "timeout": 120,
  "force": true
}
```

字段含义：

| 字段 | 含义 |
|---|---|
| `name` | 要触发的 OME strategy 名称，例如 `reflect_episodes` |
| `timeout` | 等待任务完成的最长秒数 |
| `force` | 是否忽略 strategy 的 `enabled=false` 配置，强制手动运行 |

成功完成时返回：

```json
{
  "status": "ok",
  "name": "reflect_episodes"
}
```

如果任务没有在 `timeout` 内完成，返回：

```json
{
  "status": "timeout",
  "name": "reflect_episodes"
}
```

如果 strategy 不存在，返回 404。

因此，`ome.py` 不是 Reflection 专属接口，而是一个通用的 OME 运维/调试入口。
Reflection 只是其中一个可被触发的 strategy。

### `src/everos/entrypoints/api/routes/knowledge.py`

`knowledge.py` 是 Knowledge Base 的 HTTP 门面，负责文档知识库的上传、管理和搜索。
它遵循 thin-adapter 模式：route 层只做请求校验、调用 service、包装响应；核心业务逻辑在
`everos.service.knowledge` 中。

主要接口：

| 接口 | 用途 |
|---|---|
| `POST /api/v1/knowledge/documents` | 上传新文档，解析文件，调用 LLM extractor 抽取 topic tree |
| `PUT /api/v1/knowledge/documents/{doc_id}` | 替换已有文档，失败时回滚 |
| `PATCH /api/v1/knowledge/documents/{doc_id}` | 修改标题、分类等 metadata |
| `DELETE /api/v1/knowledge/documents/{doc_id}` | 删除文档和相关 topics |
| `GET /api/v1/knowledge/documents` | 分页列出文档 |
| `GET /api/v1/knowledge/documents/{doc_id}` | 查看文档详情和 topic 列表 |
| `GET /api/v1/knowledge/topics/{topic_id}` | 查看单个 topic 的完整内容 |
| `POST /api/v1/knowledge/search` | 搜索知识库 topic |
| `GET /api/v1/knowledge/categories` | 查看 taxonomy 分类 |

Knowledge Base 的存储结构是：

```text
Category -> Document -> Topic
```

上传文档后，EverOS 会把文档转换成 Markdown 目录：

```text
knowledge/
└── Technology/
    └── Q1_Report_d_a1b2c3d4e5f6/
        ├── index.md
        ├── 1_Performance.md
        ├── 2_Costs.md
        └── _original/
            └── report.pdf
```

其中：

| 文件 | 作用 |
|---|---|
| `index.md` | 文档 metadata 和整体摘要 |
| `N_Topic.md` | 每个 topic 的摘要、标签和正文 |
| `_original/` | 原始上传文件 |

Markdown 是 source of truth；SQLite 和 LanceDB 是可重建索引。

## Reflection 如何体现

Reflection 没有独立的 `/reflection` API。

它在代码里是一个 OME strategy，名称是：

```text
reflect_episodes
```

这个 strategy 定义在：

```text
src/everos/memory/strategies/reflect_episodes.py
```

并在 OME engine 初始化时注册：

```python
engine.register(reflect_episodes)
```

因此 Reflection 的正常运行方式是后台自动运行，而不是用户每次通过接口调用。
接口层只通过 `POST /api/v1/ome/trigger` 提供手动触发能力，主要用于测试、调试和立即运行。

## Reflection 做什么

Reflection 会把同一主题下分散在多个 conversations 中的 Episodes 合并成一条更完整的时间线叙事。

例如原始记忆中有三条碎片：

```text
8 月：Andrew 还没有宠物。
9 月：Andrew 领养了一只狗 Toby。
10 月：Andrew 又领养了一只狗 Buddy。
```

Reflection 后会生成一条新的 merged Episode：

```text
Andrew initially had no pets. He later adopted a dog named Toby, and then
adopted another dog named Buddy. He currently has two dogs.
```

旧 Episodes 不会被硬删除，而是软归档。默认搜索会避开旧碎片，优先返回合并后的完整叙事。

Reflection 的流程是：

```text
Select -> Merge -> Re-extract -> Deprecate
```

| 步骤 | 含义 |
|---|---|
| Select | 选择值得合并的 clusters |
| Merge | 按时间顺序交给 LLM 合并，保留事实，解决冲突，保留最新状态 |
| Re-extract | 把合并后的叙事写回 Markdown，并重新抽取派生事实 |
| Deprecate | 给被替代的旧 Episodes 和 atomic facts 打软归档标记 |

## 开启 Reflection

Reflection 默认关闭。要开启它，在 `<root>/ome.toml` 中添加：

```toml
[strategies.reflect_episodes]
enabled = true
```

默认 schedule 是每周一 02:00。

如果要改运行时间，可以设置 `cron`：

```toml
[strategies.reflect_episodes]
enabled = true
cron = "0 3 * * 0"
```

上面表示每周日 03:00 运行。

`ome.toml` 支持热加载，通常不用重启服务。

## 改成每天一次

可以改成每天一次：

```toml
[strategies.reflect_episodes]
enabled = true
cron = "0 2 * * *"
```

这表示每天凌晨 02:00 运行一次。

但要注意：项目文档建议 Reflection 最多每周一次。原因是 Reflection 是一次 lossy LLM merge，
每次都会把旧碎片压缩成新的叙事；如果运行过于频繁，可能让细节逐渐减少，甚至让叙事变粗。

推荐取舍：

| 场景 | 建议频率 |
|---|---|
| 普通个人长期记忆 | 每周一次 |
| 记忆变化较快，但仍希望稳妥 | 每 3 天一次 |
| 高频变化、能接受轻微信息损耗 | 每天一次 |

每 3 天一次示例：

```toml
[strategies.reflect_episodes]
enabled = true
cron = "0 2 */3 * *"
```

## 手动触发 Reflection

用于测试或立即运行：

```bash
curl -X POST http://localhost:8000/api/v1/ome/trigger \
  -H "Content-Type: application/json" \
  -d '{"name": "reflect_episodes", "timeout": 120, "force": true}'
```

如果成功：

```json
{
  "status": "ok",
  "name": "reflect_episodes"
}
```

如果超时：

```json
{
  "status": "timeout",
  "name": "reflect_episodes"
}
```

## 使用示例

假设同一个用户在不同会话中逐步更新了自己的宠物情况。

第一次对话：

```bash
curl -X POST http://localhost:8000/api/v1/memory/add \
  -H "Content-Type: application/json" \
  -d '{
    "session_id": "s1",
    "sender_id": "u_andrew",
    "messages": [
      {"role": "user", "content": "I do not have any pets right now."}
    ]
  }'
```

第二次对话：

```bash
curl -X POST http://localhost:8000/api/v1/memory/add \
  -H "Content-Type: application/json" \
  -d '{
    "session_id": "s2",
    "sender_id": "u_andrew",
    "messages": [
      {"role": "user", "content": "I adopted a dog named Toby."}
    ]
  }'
```

第三次对话：

```bash
curl -X POST http://localhost:8000/api/v1/memory/add \
  -H "Content-Type: application/json" \
  -d '{
    "session_id": "s3",
    "sender_id": "u_andrew",
    "messages": [
      {"role": "user", "content": "I adopted another dog, Buddy."}
    ]
  }'
```

手动触发 Reflection：

```bash
curl -X POST http://localhost:8000/api/v1/ome/trigger \
  -H "Content-Type: application/json" \
  -d '{"name": "reflect_episodes", "timeout": 120, "force": true}'
```

之后搜索：

```bash
curl -X POST http://localhost:8000/api/v1/memory/search \
  -H "Content-Type: application/json" \
  -d '{"query": "how many pets does Andrew have", "top_k": 5}'
```

理想情况下，搜索结果会命中合并后的完整叙事，而不是多条分散的旧片段。

## 好处

Reflection 的主要价值是减少长期记忆碎片化。

长期对话里，同一个事实可能被多次补充、纠正或更新。如果只保留原始 Episodes，检索时可能同时召回旧状态和新状态，导致回答不稳定。

Reflection 会把相关 Episodes 合并成一条时间线，保留最新状态，并软归档旧片段。这样做的好处是：

| 好处 | 说明 |
|---|---|
| 更少噪音 | 搜索结果不再堆满重复碎片 |
| 更准的当前状态 | 冲突信息以最新状态为准 |
| 更好的长期可读性 | 记忆从零散片段变成完整叙事 |
| 可追溯 | 旧 Episodes 不删除，只是软归档 |
| 不阻塞在线对话 | Reflection 离线运行，不在用户请求链路上 |

需要接受的代价是：合并是有损的，少量细节可能被省略。因此不要过于频繁地运行。
