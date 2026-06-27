# EverOS Memory `/add` 与 `/search` 后端对接说明

本文面向调用方说明 EverOS Memory 两个核心接口：

- `POST /api/v1/memory/add`
- `POST /api/v1/memory/search`

所有请求和响应均为 JSON。

## 通用说明

### Base URL

部署后按实际服务地址替换：

```text
http://<host>:<port>
```

例如：

```text
http://127.0.0.1:8000
```

### 认证

EverOS 本身**没有内置认证**。默认只监听 `127.0.0.1`（loopback），如果要把服务暴露到其它地址，需要先在外层自行放置网关/认证层。详见 `docs/api.md` 和 `SECURITY.md`。

### 响应格式

所有成功响应都包在统一 envelope 里：

```json
{
  "request_id": "<32位小写hex>",
  "data": { /* 接口相关数据 */ }
}
```

`request_id` 由服务端生成，用于日志/链路排查。

非 2xx 错误响应也使用统一格式：

```json
{
  "request_id": "<32位小写hex>",
  "error": {
    "code": "HTTP_ERROR",
    "message": "...",
    "timestamp": "2026-06-01T12:24:46+00:00",
    "path": "/api/v1/memory/search"
  }
}
```

### Scope 字段

`app_id` 和 `project_id` 用来隔离不同应用、不同项目的数据。

如果调用方不关心多应用/多项目隔离，可以统一传：

```json
{
  "app_id": "default",
  "project_id": "default"
}
```

格式要求：

| 字段 | 类型 | 必填 | 默认值 | 说明 |
|---|---|---|---|---|
| `app_id` | `string` | 否 | `"default"` | 应用隔离 ID |
| `project_id` | `string` | 否 | `"default"` | 项目隔离 ID |

约束：

- 长度：`1..128`
- 允许字符：`a-z A-Z 0-9 _ . -`
- 不能是 `"."` 或 `".."`

### 时间格式

- `/add` 请求里的 `messages[].timestamp` 必须是 **Unix epoch 毫秒**（ms）。
- `/search` 响应里的 `timestamp` 字段统一是带时区偏移的 **ISO-8601 字符串**。
- `/search` 的 `filters.timestamp` 过滤条件支持传毫秒整数或 ISO-8601 字符串。

## POST `/api/v1/memory/add`

### 作用

向某个会话追加消息。

`/add` 不一定每次都会立刻生成长期记忆。服务会先把消息放入当前 `session_id` 对应的 buffer 中，达到抽取条件后才会进行 memory extraction，然后写入 markdown，并异步进入检索索引。

### 请求地址

```text
POST /api/v1/memory/add
```

### Request Body

| 字段 | 类型 | 必填 | 默认值 | 说明 |
|---|---|---|---|---|
| `session_id` | `string` | 是 | 无 | 会话 ID。同一个会话持续使用同一个 `session_id` |
| `app_id` | `string` | 否 | `"default"` | 应用隔离 ID |
| `project_id` | `string` | 否 | `"default"` | 项目隔离 ID |
| `messages` | `MessageItem[]` | 是 | 无 | 本次追加的消息列表，按时间顺序传 |

约束：

- `session_id` 长度：`1..128`
- `messages` 数量：`1..500`
- 同一个 `(session_id, app_id, project_id)` 会共用同一个待抽取 buffer

### MessageItem

| 字段 | 类型 | 必填 | 默认值 | 说明 |
|---|---|---|---|---|
| `sender_id` | `string` | 是 | 无 | 消息发送者 ID，建议传稳定的业务用户 ID |
| `sender_name` | `string \| null` | 否 | `null` | 发送者展示名，用于 LLM 理解，不作为稳定索引主键 |
| `role` | `"user" \| "assistant" \| "tool"` | 是 | 无 | 消息角色 |
| `timestamp` | `integer` | 是 | 无 | Unix 时间戳，单位毫秒 |
| `content` | `string \| ContentItem[]` | 是 | 无 | 消息内容 |
| `tool_calls` | `ToolCall[] \| null` | 否 | `null` | assistant 发起的工具调用 |
| `tool_call_id` | `string \| null` | 否 | `null` | tool 消息对应的 tool call id |

#### `sender_id`

发送者的稳定唯一标识。

例如：

```json
"sender_id": "user_car_owner_001"
```

建议使用业务系统里的用户 ID，而不是昵称。

#### `sender_name`

发送者展示名，可选。

例如：

```json
"sender_name": "小保/王先生"
```

`sender_name` 可以帮助模型生成更自然的记忆描述，但不要依赖它做唯一标识。

#### `role`

可选值：

| 值 | 说明 |
|---|---|
| `"user"` | 用户消息 |
| `"assistant"` | AI/客服/助手消息 |
| `"tool"` | 工具调用返回消息 |

普通聊天场景通常只需要 `"user"` 和 `"assistant"`。

#### `timestamp`

消息发生时间，Unix epoch milliseconds。

示例：

```json
"timestamp": 1782367200000
```

注意：单位是毫秒，不是秒。

#### `content`

支持两种格式。

第一种：纯文本字符串。

```json
"content": "用户想续保车险，咨询报价和办理流程"
```

第二种：多模态数组。

```json
"content": [
  {
    "type": "text",
    "text": "这是用户上传的保单，请帮忙记录关键信息"
  },
  {
    "type": "pdf",
    "uri": "https://example.com/policy.pdf"
  }
]
```

普通后端对接建议先使用纯文本字符串。

### ContentItem

当 `content` 使用数组格式时，每一项为 `ContentItem`。

| 字段 | 类型 | 必填 | 默认值 | 说明 |
|---|---|---|---|---|
| `type` | `"text" \| "image" \| "audio" \| "doc" \| "pdf" \| "html" \| "email"` | 是 | 无 | 内容类型 |
| `text` | `string \| null` | 否 | `null` | 文本内容，通常仅 `type="text"` 时使用 |
| `uri` | `string \| null` | 否 | `null` | 文件 URL，例如 `https://...` 或服务端可访问的 `file://...` |
| `base64` | `string \| null` | 否 | `null` | 文件 base64 内容，不带 `data:` 前缀 |
| `ext` | `string \| null` | 否 | `null` | 文件扩展名提示，例如 `"pdf"`、`"png"` |
| `name` | `string \| null` | 否 | `null` | 文件名或展示名 |
| `extras` | `object \| null` | 否 | `null` | 扩展字段，EverOS 不强依赖 |

建议：

- 文本内容使用 `type="text"` + `text`。
- 大文件优先使用 `uri`。
- 不建议把大文件直接塞到 `base64`，因为会增大请求体和临时 buffer 存储。

非文本内容需要安装 `everos[multimodal]` 并配置多模态 LLM，否则可能返回 HTTP `415`。

### ToolCall

如果需要记录 assistant 的工具调用，可以传 `tool_calls`。

| 字段 | 类型 | 必填 | 默认值 | 说明 |
|---|---|---|---|---|
| `id` | `string` | 是 | 无 | 工具调用 ID |
| `type` | `string` | 否 | `"function"` | 工具调用类型，目前通常为 `"function"` |
| `function` | `ToolFunction` | 是 | 无 | 函数信息 |

### ToolFunction

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `name` | `string` | 是 | 函数名 |
| `arguments` | `string` | 是 | JSON 字符串，不是对象 |

示例：

```json
{
  "id": "call_001",
  "type": "function",
  "function": {
    "name": "query_policy",
    "arguments": "{\"policy_id\":\"P001\"}"
  }
}
```

### `/add` 请求示例

```bash
curl -X POST http://127.0.0.1:8000/api/v1/memory/add \
  -H 'Content-Type: application/json' \
  -d '{
    "session_id": "car_renewal_334d9946",
    "app_id": "car",
    "project_id": "renew",
    "messages": [
      {
        "sender_id": "user_car_owner_001",
        "sender_name": "小保/王先生",
        "role": "user",
        "timestamp": 1782367200000,
        "content": "我想续保车险，想了解一下今年的报价和办理流程"
      },
      {
        "sender_id": "agent_insurance_001",
        "sender_name": "车险助手",
        "role": "assistant",
        "timestamp": 1782367205000,
        "content": "好的，我可以帮您记录续保需求，并协助查询报价。"
      }
    ]
  }'
```

### `/add` 响应示例

```json
{
  "request_id": "ae78d3f689c941eea135893e702fd171",
  "data": {
    "message_count": 2,
    "status": "accumulated"
  }
}
```

### `/add` 响应字段

| 字段 | 类型 | 说明 |
|---|---|---|
| `request_id` | `string` | 本次请求 ID，用于日志排查 |
| `data.message_count` | `integer` | 本次成功接收的消息数量 |
| `data.status` | `"accumulated" \| "extracted"` | 本次消息是继续累计，还是已经触发记忆抽取 |

`data.status` 说明：

| 值 | 说明 |
|---|---|
| `"accumulated"` | 消息已进入 buffer，但还没有生成长期记忆 |
| `"extracted"` | 本次调用触发抽取，已生成 markdown 记忆 |

## POST `/api/v1/memory/search`

### 作用

从 EverOS Memory 中检索已有记忆。

`/search` 查询的是索引数据。新写入的 markdown 需要经过 cascade 索引同步后，才能稳定被 `/search` 检索到。

### 请求地址

```text
POST /api/v1/memory/search
```

### Request Body

| 字段 | 类型 | 必填 | 默认值 | 说明 |
|---|---|---|---|---|
| `user_id` | `string \| null` | 与 `agent_id` 二选一 | `null` | 查询用户记忆 |
| `agent_id` | `string \| null` | 与 `user_id` 二选一 | `null` | 查询 agent 记忆 |
| `app_id` | `string` | 否 | `"default"` | 应用隔离 ID |
| `project_id` | `string` | 否 | `"default"` | 项目隔离 ID |
| `query` | `string` | 是 | 无 | 检索问题或关键词 |
| `method` | `"keyword" \| "vector" \| "hybrid" \| "agentic"` | 否 | `"hybrid"` | 检索方式 |
| `top_k` | `integer` | 否 | `-1` | 返回数量控制 |
| `radius` | `number \| null` | 否 | `null` | 相似度过滤阈值，范围 `0.0..1.0` |
| `include_profile` | `boolean` | 否 | `false` | 查询用户记忆时是否附带用户画像 |
| `enable_llm_rerank` | `boolean` | 否 | `false` | 是否启用 LLM rerank |
| `filters` | `FilterNode \| null` | 否 | `null` | 过滤条件 |

额外约束：

- `user_id` 和 `agent_id` 必须传且只能传一个。
- `query` 长度至少为 1。
- `top_k` 只能是 `-1` 或 `1..100`。
- `radius` 如果传，必须在 `0.0..1.0`。
- 请求体不允许传未定义字段。

### `user_id` / `agent_id`

二选一。

查询用户记忆：

```json
{
  "user_id": "user_car_owner_001"
}
```

查询 agent 记忆：

```json
{
  "agent_id": "agent_insurance_001"
}
```

不能两个都传，也不能两个都不传。

### `query`

检索文本，可以是自然语言问题，也可以是关键词。

示例：

```json
"query": "用户之前咨询过哪些车险续保需求？"
```

### `method`

| 值 | 说明 | 建议场景 |
|---|---|---|
| `"hybrid"` | 混合检索，结合关键词和向量 | 默认推荐 |
| `"keyword"` | 关键词检索 | 明确查精确词、编号、名称 |
| `"vector"` | 向量语义检索 | 语义相似，但关键词不一定一致 |
| `"agentic"` | 更复杂的 agentic 检索 | 需要更强召回和推理时 |

默认使用 `"hybrid"`。

不同 `method` 对服务端组件的要求：

| method | 是否需要 embedding | 是否需要 rerank | 是否需要 LLM |
|---|---|---|---|
| `keyword` | 否 | 否 | 否 |
| `vector` | 是 | 否 | 否 |
| `hybrid` | 是 | 否（agent 查询 skill 时需要） | 仅 `enable_llm_rerank=true` 时需要 |
| `agentic` | 是 | 是 | 是 |

### `top_k`

控制返回数量。

| 值 | 说明 |
|---|---|
| `-1` | 使用服务端默认策略（内部有上限，episodes/facts 最多 100，agent cases/skills 最多 10） |
| `1..100` | 明确最多返回多少条 |

普通对接建议传具体数字，例如：

```json
"top_k": 5
```

### `radius`

余弦相似度过滤阈值，范围 `0.0..1.0`。

- 传得越高，结果越严格。
- 传 `null` 或不传时：
  - `top_k=-1` 默认使用 `0.5` 的相似度下限
  - `top_k>0` 不应用阈值

示例：

```json
"radius": 0.3
```

### `include_profile`

仅查询 `user_id` 时有意义。

如果为 `true`，响应中会尝试返回用户画像：

```json
"include_profile": true
```

### `enable_llm_rerank`

是否启用 LLM rerank。

普通检索建议先保持默认：

```json
"enable_llm_rerank": false
```

开启后可能增加一次 LLM 调用，延迟和成本更高。仅对 `method="hybrid"` 的 agent_case / agent_skill 融合生效。

### `filters`

可选过滤条件，使用递归 DSL。

最常见是按 `session_id` 查：

```json
"filters": {
  "session_id": "car_renewal_334d9946"
}
```

也可以使用 `AND` / `OR` 组合：

```json
"filters": {
  "AND": [
    { "session_id": "car_renewal_334d9946" },
    { "timestamp": { "gte": 1782367200000 } }
  ]
}
```

允许字段：

| 字段 | 类型 | 支持操作符 | 说明 |
|---|---|---|---|
| `session_id` | `string` | `eq` `ne` `gt` `gte` `lt` `lte` `in` | 按会话过滤 |
| `parent_type` | `string` | 同上 | 父类型，例如 `"memcell"` |
| `parent_id` | `string` | 同上 | 父 ID |
| `timestamp` | `ts` | 同上 | 时间戳，支持毫秒整数或 ISO-8601 字符串 |
| `sender_id` | `string` | `eq` `in` | 匹配 `sender_ids` 数组中的成员 |

保留字段（**不能**放在 `filters` 里，需在请求顶层传）：`owner_id` `owner_type` `app_id` `project_id`

非法字段或非法操作会返回 `422`。

### `/search` 用户记忆请求示例

```bash
curl -X POST http://127.0.0.1:8000/api/v1/memory/search \
  -H 'Content-Type: application/json' \
  -d '{
    "user_id": "user_car_owner_001",
    "app_id": "car",
    "project_id": "renew",
    "query": "用户之前有什么车险续保需求？",
    "method": "hybrid",
    "top_k": 5,
    "include_profile": true,
    "filters": { "session_id": "car_renewal_334d9946" }
  }'
```

### `/search` agent 记忆请求示例

```bash
curl -X POST http://127.0.0.1:8000/api/v1/memory/search \
  -H 'Content-Type: application/json' \
  -d '{
    "agent_id": "agent_insurance_001",
    "app_id": "car",
    "project_id": "renew",
    "query": "处理车险续保时有哪些有效话术和流程？",
    "method": "hybrid",
    "top_k": 5
  }'
```

### `/search` 响应结构

```json
{
  "request_id": "3a8ad3dcd2484fe4a05ccbd89d438704",
  "data": {
    "episodes": [],
    "profiles": [],
    "agent_cases": [],
    "agent_skills": [],
    "unprocessed_messages": []
  }
}
```

响应字段：

| 字段 | 类型 | 说明 |
|---|---|---|
| `request_id` | `string` | 本次请求 ID，用于日志排查 |
| `data.episodes` | `SearchEpisodeItem[]` | 用户记忆片段。请求传 `user_id` 时可能返回 |
| `data.profiles` | `SearchProfileItem[]` | 用户画像。`include_profile=true` 时可能返回 |
| `data.agent_cases` | `SearchAgentCaseItem[]` | Agent case。请求传 `agent_id` 时可能返回 |
| `data.agent_skills` | `SearchAgentSkillItem[]` | Agent skill。请求传 `agent_id` 时可能返回 |
| `data.unprocessed_messages` | `UnprocessedMessageDTO[]` | 尚未 flush/extract 的 buffer 消息，通常为空 |

所有数组字段都会存在；不适用或无结果时为空数组。

### SearchEpisodeItem

用户记忆片段。

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | `string` | 记忆 ID |
| `user_id` | `string \| null` | 用户 ID |
| `app_id` | `string` | 应用 ID |
| `project_id` | `string` | 项目 ID |
| `session_id` | `string` | 来源会话 ID |
| `timestamp` | `string` | ISO-8601 时间 |
| `sender_ids` | `string[]` | 参与该记忆的发送者 ID |
| `summary` | `string` | 简短摘要 |
| `subject` | `string` | 主题标题 |
| `episode` | `string` | 完整记忆内容 |
| `type` | `"Conversation"` | 当前固定为 `"Conversation"` |
| `score` | `number` | 检索得分 |
| `atomic_facts` | `SearchAtomicFactItem[]` | 该 episode 下命中的原子事实（仅 hybrid 路径可能填充） |

### SearchAtomicFactItem

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | `string` | 原子事实 ID |
| `content` | `string` | 原子事实内容 |
| `score` | `number` | 得分 |

### SearchProfileItem

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | `string` | profile ID |
| `user_id` | `string \| null` | 用户 ID |
| `app_id` | `string` | 应用 ID |
| `project_id` | `string` | 项目 ID |
| `profile_data` | `object` | 用户画像内容 |
| `score` | `number \| null` | 得分，直接获取画像时通常为 `null` |

### SearchAgentCaseItem

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | `string` | agent case ID |
| `agent_id` | `string` | agent ID |
| `app_id` | `string` | 应用 ID |
| `project_id` | `string` | 项目 ID |
| `session_id` | `string` | 来源会话 ID |
| `task_intent` | `string` | 任务意图 |
| `approach` | `string` | 处理方式 |
| `quality_score` | `number` | 质量分 |
| `key_insight` | `string \| null` | 关键洞察 |
| `timestamp` | `string` | ISO-8601 时间 |
| `score` | `number` | 检索得分 |

### SearchAgentSkillItem

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | `string` | agent skill ID |
| `agent_id` | `string` | agent ID |
| `app_id` | `string` | 应用 ID |
| `project_id` | `string` | 项目 ID |
| `name` | `string` | skill 名称 |
| `description` | `string` | skill 描述 |
| `content` | `string` | skill 详细内容 |
| `confidence` | `number` | 置信度 |
| `maturity_score` | `number` | 成熟度分数 |
| `source_case_ids` | `string[]` | 来源 case ID 列表 |
| `score` | `number` | 检索得分 |

### UnprocessedMessageDTO

尚未被抽取成记忆的 buffer 消息。

只有当 `/search.filters` 顶层直接传了 `session_id` 时，才可能返回。

例如：

```json
{
  "user_id": "user_car_owner_001",
  "query": "续保",
  "filters": {
    "session_id": "car_renewal_334d9946"
  }
}
```

字段：

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | `string` | 原始 message id |
| `app_id` | `string` | 应用 ID |
| `project_id` | `string` | 项目 ID |
| `session_id` | `string` | 会话 ID |
| `sender_id` | `string` | 发送者 ID |
| `sender_name` | `string \| null` | 发送者名称 |
| `role` | `"user" \| "assistant" \| "tool"` | 角色 |
| `content` | `string \| object[]` | 原始消息内容 |
| `timestamp` | `string` | ISO-8601 时间 |
| `tool_calls` | `object[] \| null` | 工具调用 |
| `tool_call_id` | `string \| null` | 工具调用 ID |

## 常见调用流程

### 写入并等待自然抽取

```text
后端多次调用 /memory/add
EverOS 判断达到边界
/add 返回 status = extracted
稍后 /search 可以检索到新记忆
```

### 会话结束时强制抽取

如果后端明确知道一次会话已经结束，可以在最后调用 `/memory/flush`。

虽然本文重点是 `/add` 和 `/search`，但对接时建议了解：

```text
POST /api/v1/memory/flush
```

请求体：

```json
{
  "session_id": "car_renewal_334d9946",
  "app_id": "car",
  "project_id": "renew"
}
```

这样可以把还在 buffer 中的消息尽快落到 markdown 记忆里。

## 对接建议

1. `session_id` 使用业务会话 ID，保持稳定。
2. `sender_id` 使用业务用户 ID，不要使用昵称。
3. 时间戳统一传毫秒。
4. 普通聊天内容先使用 `content: string`，不要一开始就接多模态。
5. `/add` 返回 `accumulated` 不代表失败，只是还没触发抽取。
6. `/add` 返回 `extracted` 后，`/search` 可能有短暂索引延迟。
7. `/search` 默认使用 `method: "hybrid"`。
8. 查询用户记忆传 `user_id`，查询 agent 经验传 `agent_id`，不要同时传。
9. 如需 OpenAPI 规范，用 `ENV=DEV everos server start` 启动后访问 `/openapi.json`。
