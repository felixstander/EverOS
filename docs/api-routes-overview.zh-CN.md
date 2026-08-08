# EverOS API Routes 脚本说明

本文档整理 `src/everos/entrypoints/api/routes/` 目录下每个脚本的职责、接口输入格式和输出格式。这里的 route 文件基本都遵循“薄适配层”模式：FastAPI 负责参数校验和 HTTP 封装，真正的业务逻辑下沉到 `everos.service`、`everos.memory`、`everos.component` 等模块。

## 文件总览

| 文件 | 作用 | 主要路由 |
| --- | --- | --- |
| `__init__.py` | route 包说明，无业务接口 | 无 |
| `health.py` | 服务存活检查 | `GET /health` |
| `metrics.py` | Prometheus 指标导出 | `GET /metrics` |
| `memorize.py` | 记忆写入与强制抽取 | `POST /api/v1/memory/add`、`POST /api/v1/memory/flush` |
| `search.py` | 记忆检索 | `POST /api/v1/memory/search` |
| `get.py` | 记忆分页获取 | `POST /api/v1/memory/get` |
| `knowledge.py` | Knowledge 文档、主题、分析报告和检索接口 | `/api/v1/knowledge/*` |
| `prompts.py` | 运行时 prompt slot 和匹配规则管理 | `/api/v1/prompts/*` |
| `ome.py` | 手动触发 OME 策略 | `POST /api/v1/ome/trigger` |

## 通用响应结构

多数业务接口会返回 envelope：

```json
{
  "request_id": "string",
  "data": {}
}
```

其中 `request_id` 来自请求头或服务端生成，用于日志链路追踪。少数接口例外：

- `GET /health` 直接返回 `{"status": "ok"}`。
- `GET /metrics` 返回 Prometheus exposition 文本。
- `DELETE /api/v1/knowledge/documents/{doc_id}` 在没有删除任何 topic 时可能返回 HTTP 204 空响应。

## `__init__.py`

这个文件只说明 `routes` 包的约定：每个 route module 暴露一个名为 `router` 的 `APIRouter`，由 `everos.entrypoints.api.app.create_app` 统一注册。

输入：无。

输出：无。

## `health.py`

### 作用

提供服务存活检查，通常用于容器探针、负载均衡健康检查或本地启动验证。

### `GET /health`

输入：无 query、无 body。

输出：

```json
{
  "status": "ok"
}
```

## `metrics.py`

### 作用

导出当前进程的 Prometheus 指标。

### `GET /metrics`

输入：无 query、无 body。

输出：

- Content-Type: `text/plain; version=0.0.4; charset=utf-8`
- Body 是 Prometheus exposition format 文本，不是 JSON。

示例形态：

```text
# HELP ...
# TYPE ...
...
```

## `memorize.py`

### 作用

负责记忆写入链路：

- `/add`：追加一批消息到 session，必要时触发 boundary detection、episode/profile/agent memory 抽取。
- `/flush`：对指定 session 强制收尾，要求系统尝试把当前缓冲区抽成记忆。

接口前缀：`/api/v1/memory`

### 公共输入模型

#### `PathSafeId`

`session_id`、`app_id`、`project_id` 等路径安全 ID 使用该约束：

- 允许：字母、数字、`_`、`.`、`@`、`+`、`-`
- 不允许：`"."`、`".."`

#### `MessageItemDTO`

```json
{
  "sender_id": "string",
  "sender_name": "string | null",
  "role": "user | assistant | tool",
  "timestamp": 1782785700000,
  "content": "string 或 ContentItemDTO[]",
  "tool_calls": [],
  "tool_call_id": "string | null"
}
```

`timestamp` 是毫秒时间戳。`content` 可以是纯文本，也可以是多模态 item 列表；如果当前环境不支持多模态解析，非文本内容会返回 415。

#### `ContentItemDTO`

```json
{
  "type": "text | image | audio | doc | pdf | html | email",
  "text": "string | null",
  "uri": "string | null",
  "base64": "string | null",
  "ext": "string | null",
  "name": "string | null",
  "extras": {}
}
```

### `POST /api/v1/memory/add`

输入：

```json
{
  "session_id": "keyboard_memory_sunshuai_20260630_customer",
  "app_id": "insurance",
  "project_id": "renew",
  "messages": [
    {
      "sender_id": "customer_sunshuai_001",
      "sender_name": "孙帅",
      "role": "user",
      "timestamp": 1782785700000,
      "content": "孙帅问他妈妈糖尿病还能不能买百万医疗险。"
    }
  ]
}
```

约束：

- `messages` 数量：1 到 500。
- `role` 只能是 `user`、`assistant`、`tool`。
- `app_id`、`project_id` 默认是 `default`。

输出：

```json
{
  "request_id": "string",
  "data": {
    "message_count": 1,
    "status": "accumulated | extracted"
  }
}
```

字段说明：

- `message_count`：本次接收的消息数量。
- `status=accumulated`：消息进入 session buffer，但暂未抽取成长期记忆。
- `status=extracted`：本次触发了记忆抽取并写入存储。

#### `/add` 什么时候会抽取 episode

`/add` 不等于“每次请求都立刻生成可搜索 episode”。它会先把本次新消息和同一个 `session_id` 之前留在 buffer 里的尾巴合并，然后运行 boundary detection，判断当前内容里是否已经形成一个或多个完整的记忆片段（memcell）。

如果 boundary detection 判断这段内容已经足够完整，`/add` 会切出 `cells`，后续进入 episode 抽取、Markdown 写入、cascade 解析、Embedding 和 LanceDB 索引链路。此时接口通常返回：

```json
{
  "data": {
    "status": "extracted"
  }
}
```

如果 boundary detection 判断这段内容还没形成完整片段，系统会把它继续放在 unprocessed buffer 里，等待后续 `/add` 或 `/flush` 再处理。此时接口通常返回：

```json
{
  "data": {
    "status": "accumulated"
  }
}
```

例如，下面这类信息比较完整，可能在 `/add` 后直接触发抽取：

```text
客户是回族人，36 岁，想买健康险，有轻度脂肪肝，预算一年 3000 内。
```

而下面这类信息可能会继续累积在 buffer 中：

```text
客户想看看保险。
还有一个客户，情况我等会儿发你。
```

因此，`/add` 后不用 `/flush` 也可能自动抽取 episode；是否抽取取决于 boundary detection 对当前 session 内容完整性的判断，以及模型/规则是否能切出有效 memcell。

#### `/flush` 和 `/add` 的关系

`/flush` 不是直接把原文写进搜索索引，也不是直接生成 episode。它复用 `/add` 后面的 memorize 链路，只是用空消息触发当前 `session_id` 的最终收口判断，相当于告诉系统：

```text
这个 session 当前先到这里了，不要继续等下一轮，尽量把 buffer 里的尾巴切出来。
```

如果 buffer 里的内容能够形成有效 memcell，`/flush` 会触发后续 episode 抽取、Markdown 写入、cascade / index 更新，并返回 `extracted`。如果 buffer 为空，或者内容太弱、没有足够可抽取的信息，`/flush` 可能返回 `no_extraction`。它不能凭空造出有价值的记忆，只是强制对“还在等后文的尾巴”做一次最终判断。

### `POST /api/v1/memory/flush`

输入：

```json
{
  "session_id": "keyboard_memory_sunshuai_20260630_customer",
  "app_id": "insurance",
  "project_id": "renew"
}
```

输出：

```json
{
  "request_id": "string",
  "data": {
    "status": "extracted | no_extraction"
  }
}
```

字段说明：

- `extracted`：flush 后抽出了记忆。
- `no_extraction`：没有足够内容或模型判断无需抽取。

## `search.py`

### 作用

负责记忆召回检索。它根据 `user_id` 或 `agent_id` 判断 owner 类型，然后调用搜索服务。

接口前缀：`/api/v1/memory`

### `POST /api/v1/memory/search`

输入：

```json
{
  "user_id": "customer_sunshuai_001",
  "agent_id": null,
  "app_id": "insurance",
  "project_id": "renew",
  "query": "孙帅妈妈有什么疾病",
  "method": "hybrid",
  "top_k": 5,
  "radius": null,
  "min_score": null,
  "include_profile": true,
  "enable_llm_rerank": false,
  "filters": null
}
```

约束：

- `user_id` 和 `agent_id` 必须二选一，不能同时为空，也不能同时填写。
- `method` 可选：`keyword`、`vector`、`hybrid`、`agentic`。
- `top_k` 可为 `-1` 或 `1..100`；`-1` 表示使用服务默认值。
- `radius`、`min_score` 范围是 `0..1`。
- `filters` 是开放式过滤 DSL；格式错误时返回 422。

输出：

```json
{
  "request_id": "string",
  "data": {
    "episodes": [],
    "profiles": [],
    "agent_cases": [],
    "agent_skills": [],
    "unprocessed_messages": []
  }
}
```

#### `episodes[]`

```json
{
  "id": "customer_sunshuai_001_ep_20260702_00000007",
  "user_id": "customer_sunshuai_001",
  "app_id": "insurance",
  "project_id": "renew",
  "session_id": "keyboard_memory_sunshuai_20260630_customer",
  "timestamp": "2026-06-30T10:25:32+08:00",
  "sender_ids": ["customer_sunshuai_001"],
  "summary": "片段总结",
  "subject": "片段主题",
  "episode": "完整 episode 文本",
  "type": "Conversation",
  "score": 0.83,
  "atomic_facts": [
    {
      "id": "customer_sunshuai_001_af_20260702_00000047",
      "content": "孙帅的母亲患有糖尿病，空腹血糖约为7点多。",
      "score": 0.91
    }
  ]
}
```

#### `profiles[]`

```json
{
  "id": "customer_sunshuai_001",
  "user_id": "customer_sunshuai_001",
  "app_id": "insurance",
  "project_id": "renew",
  "profile_data": {},
  "score": 0.72
}
```

#### `agent_cases[]`

```json
{
  "id": "case_id",
  "agent_id": "agent_xiaomei_001",
  "app_id": "insurance",
  "project_id": "renew",
  "session_id": "session_id",
  "task_intent": "任务意图",
  "approach": "处理方法",
  "quality_score": 0.8,
  "key_insight": "关键洞察",
  "timestamp": "2026-06-30T10:25:32+08:00",
  "score": 0.78
}
```

#### `agent_skills[]`

```json
{
  "id": "skill_id",
  "agent_id": "agent_xiaomei_001",
  "app_id": "insurance",
  "project_id": "renew",
  "name": "技能名",
  "description": "技能描述",
  "content": "技能内容",
  "confidence": 0.8,
  "maturity_score": 0.7,
  "source_case_ids": ["case_id"],
  "score": 0.75
}
```

#### `unprocessed_messages[]`

返回尚未被抽取成长记忆的消息，字段包括 `id`、`app_id`、`project_id`、`session_id`、`sender_id`、`sender_name`、`role`、`content`、`timestamp`、`tool_calls`、`tool_call_id`。

## `get.py`

### 作用

分页读取已经存储的记忆。和 `/search` 不同，`/get` 不做语义召回，而是按 owner、memory_type、分页、排序和过滤条件列出数据。

接口前缀：`/api/v1/memory`

### `POST /api/v1/memory/get`

输入：

```json
{
  "user_id": "customer_sunshuai_001",
  "agent_id": null,
  "app_id": "insurance",
  "project_id": "renew",
  "memory_type": "episode",
  "page": 1,
  "page_size": 100,
  "sort_by": "timestamp",
  "sort_order": "asc",
  "filters": null
}
```

约束：

- `user_id` 和 `agent_id` 必须二选一。
- `user_id` 只能查询 `episode`、`profile`。
- `agent_id` 只能查询 `agent_case`、`agent_skill`。
- `memory_type` 可选：`episode`、`profile`、`agent_case`、`agent_skill`。
- `page >= 1`，`page_size` 范围是 `1..100`。
- `sort_by` 可选：`timestamp`、`updated_at`。
- `sort_order` 可选：`asc`、`desc`。

输出：

```json
{
  "request_id": "string",
  "data": {
    "episodes": [],
    "profiles": [],
    "agent_cases": [],
    "agent_skills": [],
    "total_count": 0,
    "count": 0
  }
}
```

各数组 item 的字段和 `/search` 基本一致，但不包含 `score`。`episodes` 也不包含 `atomic_facts`，因为 `/get` 是列表读取，不是事实级召回。

## `knowledge.py`

### 作用

管理 Knowledge 知识库。它覆盖文档上传、结构化交易分析入库、文档替换、删除、列表、详情、topic 详情、知识检索和分类列表。

接口前缀：`/api/v1/knowledge`

### `POST /api/v1/knowledge/documents`

上传一个新知识文档。请求类型是 `multipart/form-data`。

输入字段：

| 字段 | 位置 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- | --- |
| `file` | form file | UploadFile | 是 | 原始文档文件 |
| `title` | form | string | 是 | 文档标题 |
| `source_type` | form | string | 否 | 来源类型 |
| `category_id` | form | string | 否 | 分类 ID |
| `app_id` | form | PathSafeId | 否 | 默认 `default` |
| `project_id` | form | PathSafeId | 否 | 默认 `default` |

输出：

```json
{
  "request_id": "string",
  "data": {
    "doc_id": "d_abcdef123456",
    "category_id": "transaction_success",
    "topic_count": 3,
    "source_name": "file.md",
    "md_path": "knowledge/.../index.md",
    "original_file_path": "knowledge/.../original/file.md"
  }
}
```

### `POST /api/v1/knowledge/analysis`

把结构化交易分析结果存成 Knowledge 文档。

输入：

```json
{
  "case_id": "success_deal_001",
  "outcome": "success",
  "summary": "成交原因总结",
  "title": "成功成交分析",
  "doc_id": null,
  "category_id": "transaction_success",
  "source_name": "success_deal_conversation.txt",
  "source_type": "deal_analysis",
  "customer_profile": {},
  "deal_factors": [
    {
      "factor": "明确预算",
      "evidence": "客户主动说明可接受首期支出。",
      "impact": "降低方案推进阻力。"
    }
  ],
  "failure_factors": [],
  "turning_points": [
    {
      "event": "客户确认预算",
      "reason": "预算明确后可以收敛方案。",
      "time": "2026-06-30 10:30:00"
    }
  ],
  "best_practices": ["先确认客户核心顾虑。"],
  "evidence_quotes": [
    {
      "text": "我就想先知道首笔要花多少钱。",
      "speaker": "客户",
      "time": "2026-06-30 10:30:00",
      "channel": "phone"
    }
  ],
  "raw_transcript_summary": null,
  "content_labels": ["family:parents"],
  "analysis_report_markdown": "## 分析报告\n...",
  "app_id": "insurance",
  "project_id": "renew"
}
```

输出同 `POST /documents`，返回创建后的 `doc_id`、分类、topic 数和路径信息。

### `PUT /api/v1/knowledge/documents/{doc_id}`

替换已有知识文档。请求类型是 `multipart/form-data`。

路径参数：

- `doc_id`：格式 `d_<12到32位小写十六进制>`。

输入字段同 `POST /documents`，但会覆盖指定 `doc_id` 的文档内容。

输出同 `POST /documents`。

### `DELETE /api/v1/knowledge/documents/{doc_id}`

删除一个知识文档及其 topics。

输入：

| 字段 | 位置 | 类型 | 默认 |
| --- | --- | --- | --- |
| `doc_id` | path | string | 必填 |
| `app_id` | query | PathSafeId | `default` |
| `project_id` | query | PathSafeId | `default` |

输出：

```json
{
  "request_id": "string",
  "data": {
    "doc_id": "d_abcdef123456",
    "deleted_topics": 3
  }
}
```

如果没有删除任何 topic，返回 HTTP 204。

### `GET /api/v1/knowledge/documents`

分页列出知识文档。

输入 query：

| 字段 | 类型 | 默认 | 说明 |
| --- | --- | --- | --- |
| `app_id` | PathSafeId | `default` | 应用 ID |
| `project_id` | PathSafeId | `default` | 项目 ID |
| `category_id` | string | null | 分类过滤 |
| `page` | int | 1 | 页码，>= 1 |
| `page_size` | int | 20 | 每页数量，1..100 |
| `sort_by` | `created_at | updated_at | title` | `created_at` | 排序字段 |
| `sort_order` | `asc | desc` | `desc` | 排序方向 |

输出：

```json
{
  "request_id": "string",
  "data": {
    "documents": [
      {
        "doc_id": "d_abcdef123456",
        "category_id": "transaction_success",
        "title": "成功成交分析",
        "topic_count": 3,
        "created_at": "2026-07-04T12:00:00+08:00"
      }
    ],
    "total": 1,
    "page": 1,
    "page_size": 20
  }
}
```

### `GET /api/v1/knowledge/documents/{doc_id}`

获取单个文档详情和 topic 列表。

输入 query：

- `app_id`：默认 `default`
- `project_id`：默认 `default`

输出：

```json
{
  "request_id": "string",
  "data": {
    "doc_id": "d_abcdef123456",
    "category_id": "transaction_success",
    "title": "成功成交分析",
    "summary": "文档摘要",
    "source_name": "success_deal_conversation.txt",
    "source_type": "deal_analysis",
    "original_file_path": null,
    "topics": [
      {
        "topic_id": "d_abcdef123456_1",
        "topic_name": "成交关键因素",
        "topic_path": "成交关键因素",
        "depth": 1,
        "summary": "topic 摘要"
      }
    ],
    "created_at": "2026-07-04T12:00:00+08:00",
    "updated_at": "2026-07-04T12:00:00+08:00"
  }
}
```

### `GET /api/v1/knowledge/topics/{topic_id}`

获取单个 topic 的完整内容。

路径参数：

- `topic_id`：格式 `{doc_id}_{数字}`，例如 `d_abcdef123456_1`。

输入 query：

- `app_id`：默认 `default`
- `project_id`：默认 `default`

输出：

```json
{
  "request_id": "string",
  "data": {
    "topic_id": "d_abcdef123456_1",
    "doc_id": "d_abcdef123456",
    "category_id": "transaction_success",
    "topic_name": "成交关键因素",
    "topic_path": "成交关键因素",
    "depth": 1,
    "summary": "topic 摘要",
    "content": "topic markdown 内容",
    "content_labels": ["family:parents"],
    "parent_topic_id": null,
    "children_topic_ids": [],
    "created_at": "2026-07-04T12:00:00+08:00",
    "updated_at": "2026-07-04T12:00:00+08:00"
  }
}
```

### `POST /api/v1/knowledge/search`

检索 Knowledge topic。

输入：

```json
{
  "query": "成交失败的关键原因",
  "method": "hybrid",
  "top_k": 10,
  "score_threshold": null,
  "include_content": false,
  "app_id": "insurance",
  "project_id": "renew"
}
```

约束：

- `query` 长度：1 到 2000。
- `method` 可选：`keyword`、`vector`、`hybrid`。
- `top_k` 范围：1 到 100。

输出：

```json
{
  "request_id": "string",
  "data": {
    "hits": [
      {
        "topic_id": "d_abcdef123456_1",
        "category_id": "transaction_failure",
        "topic_name": "失败原因",
        "topic_path": "失败原因",
        "depth": 1,
        "summary": "topic 摘要",
        "content": null,
        "score": 0.82,
        "retrieval_method": "hybrid",
        "source": "success_deal_conversation.txt",
        "document": {
          "doc_id": "d_abcdef123456",
          "title": "失败交易分析",
          "summary": "文档摘要"
        }
      }
    ],
    "total": 1,
    "took_ms": 12.3
  }
}
```

`include_content=false` 时，`content` 通常为空；设为 true 时会返回 topic 正文。

### `GET /api/v1/knowledge/categories`

获取知识库分类列表。

输入 query：

- `app_id`：默认 `default`
- `project_id`：默认 `default`

输出：

```json
{
  "request_id": "string",
  "data": {
    "categories": [
      {
        "category_id": "transaction_success",
        "description": "成功交易分析",
        "document_count": 12
      }
    ]
  }
}
```

### `PATCH /api/v1/knowledge/documents/{doc_id}`

更新文档可变元数据，目前支持 `title` 和 `category_id`。

输入：

```json
{
  "title": "新的标题",
  "category_id": "transaction_success",
  "app_id": "insurance",
  "project_id": "renew"
}
```

输出：

```json
{
  "request_id": "string",
  "data": {
    "doc_id": "d_abcdef123456",
    "updated_fields": ["title", "category_id"],
    "updated_at": "2026-07-04T12:00:00+08:00"
  }
}
```

## `prompts.py`

### 作用

管理运行时 prompt：

- `slots`：存具体 prompt 模板。
- `rules`：定义在什么 app/project/sender_id_prefix/sender_id 下使用哪个 prompt slot。

接口前缀：`/api/v1/prompts`

当前支持的 `target`：

| target | 作用 | 典型使用场景 |
| --- | --- | --- |
| `boundary_detection` | 控制一批 session 消息如何切分成 MemCell，也就是决定哪些消息应该形成一个可抽取的记忆片段。 | 按业务对象拆 episode，例如保险场景按“本人/孩子/父母/配偶/全家方案”拆。 |
| `episode_extract` | 控制 MemCell 如何抽成 episode，包括 `subject`、`summary`、`episode` 等字段的表达视角和内容颗粒度。 | 代理人视角用“你咨询了客户...”，客户视角用“客户孙帅...”等。 |
| `profile_extract_init` | 控制第一次生成用户画像时怎么从 episode/cluster 中抽取画像。 | 用户还没有 `user.md`，需要创建 `summary`、`explicit_info`、`implicit_traits`。 |
| `profile_extract_update` | 控制已有画像如何根据新信息做增量更新、合并、修正或删除。 | 用户已有 profile，需要避免重复、修正旧画像、保留证据。 |
| `profile_extract` | 兼容旧逻辑的通用兜底画像 prompt。 | 未命中 init/update 专用 prompt，或旧代码仍调用统一画像抽取入口时使用。 |

### prompt 配置落盘位置

Prompt 配置有两层：

| 类型 | 目录 | 说明 |
| --- | --- | --- |
| 内置 prompt slot | `src/everos/config/prompt_slots/` | 随代码发布的默认配置。 |
| 运行时 prompt slot | `<memory_root>/prompt_slots/` | 通过 `PUT /api/v1/prompts/slots/{name}` 写入，优先级高于内置 slot。 |
| 运行时 prompt rule | `<memory_root>/prompt_rules/` | 通过 `PUT /api/v1/prompts/rules/{rule_id}` 写入。 |

`<memory_root>` 是 `MemoryRoot.default().root`，通常由 `EVEROS_MEMORY__ROOT` / `EVEROS_ROOT` / `~/.everos` 决定。比如 memory root 是 `/app/.everos` 时：

```text
/app/.everos/prompt_slots/episode_extract_insurance_renew_agent.yaml
/app/.everos/prompt_rules/insurance_renew_agent_episode_extract.yaml
```

slot 文件内容大致是：

```yaml
enabled: true
template: "完整 prompt 模板"
```

rule 文件内容大致是：

```yaml
enabled: true
priority: 100
target: episode_extract
slot: episode_extract_insurance_renew_agent
match:
  app_id: insurance
  project_id: renew
  sender_id_prefix: agent_
```

### slot 和 rule 命名建议

`PUT /api/v1/prompts/slots/{name}` 的 `{name}` 和 `PUT /api/v1/prompts/rules/{rule_id}` 的 `{rule_id}` 没有强制绑定关系。真正的绑定发生在 rule body 的 `slot` 字段：

```json
{
  "target": "boundary_detection",
  "slot": "boundary_detection_insurance_renew_customer",
  "match": {
    "app_id": "insurance",
    "project_id": "renew",
    "sender_id_prefix": "customer_"
  }
}
```

为了后续维护清楚，建议统一使用下面的命名格式。

#### slot name

推荐格式：

```text
{target}_{app_id}_{project_id}_{owner_prefix_name}
```

示例：

| slot name | 含义 |
| --- | --- |
| `boundary_detection_insurance_renew_customer` | `insurance/renew` 下客户视角的 boundary prompt |
| `boundary_detection_insurance_renew_agent` | `insurance/renew` 下代理人视角的 boundary prompt |
| `episode_extract_insurance_renew_customer` | `insurance/renew` 下客户视角的 episode 抽取 prompt |
| `episode_extract_insurance_renew_agent` | `insurance/renew` 下代理人视角的 episode 抽取 prompt |
| `profile_extract_init_insurance_renew_customer` | `insurance/renew` 下客户画像首次生成 prompt |
| `profile_extract_update_insurance_renew_customer` | `insurance/renew` 下客户画像增量更新 prompt |

如果后续需要再区分渠道，可以把渠道加在最后：

```text
{target}_{app_id}_{project_id}_{owner_prefix_name}_{channel}
```

例如：`episode_extract_insurance_renew_customer_wechat`。

注意：当前代码还没有把 `channel` 加入 rule 匹配条件。也就是说，`_wechat` 可以先作为命名规范使用，但不会因为名字里带 `_wechat` 自动生效。要让渠道真正参与匹配，需要后续把 `/add` 入参或消息 metadata 中的 channel 传到 prompt resolver，并在 `PromptRuleMatch` / `resolve_slot(...)` / `_rule_matches(...)` 中增加 `channel` 字段。

#### rule_id

推荐格式：

```text
{app_id}_{project_id}_{owner_prefix_name}_{target}
```

示例：

| rule_id | 建议绑定的 slot |
| --- | --- |
| `insurance_renew_customer_boundary_detection` | `boundary_detection_insurance_renew_customer` |
| `insurance_renew_agent_boundary_detection` | `boundary_detection_insurance_renew_agent` |
| `insurance_renew_customer_episode_extract` | `episode_extract_insurance_renew_customer` |
| `insurance_renew_agent_episode_extract` | `episode_extract_insurance_renew_agent` |
| `insurance_renew_customer_profile_extract_init` | `profile_extract_init_insurance_renew_customer` |
| `insurance_renew_customer_profile_extract_update` | `profile_extract_update_insurance_renew_customer` |

这样做的好处是：

- slot 名直接表达“这份 prompt 是给哪个阶段、哪个业务空间、哪个角色用的”。
- rule_id 名直接表达“这条匹配规则在什么业务空间、什么 owner 前缀、什么阶段生效”。
- 即使一个 slot 被多个 rule 复用，也能从 rule body 的 `slot` 字段看出真实绑定关系。

注意：`name` 和 `rule_id` 只允许字母、数字、`_`、`.`、`-`，不要用 `/`、空格、中文或冒号。

### rule 匹配机制

`episode_extract_insurance_renew_agent` 和 `episode_extract_insurance_renew_customer` 这种后缀只是命名习惯，本身不会自动生效。真正让它们生效的是 `prompt_rules` 的匹配机制。

匹配入口是 `PromptLoader.resolve_slot(...)`。它会：

1. 读取 `<memory_root>/prompt_rules/` 下所有 rule。
2. 过滤 `enabled=false` 的 rule。
3. 只保留 `rule.target == 当前调用 target` 的 rule。
4. 按 `priority` 降序排序；同优先级按 `rule_id` 升序排序。
5. 逐条检查 `match` 字段，第一条完全匹配的 rule 胜出。
6. 用胜出 rule 的 `slot` 字段去读取 `<memory_root>/prompt_slots/{slot}.yaml`。
7. 如果 slot 存在、`enabled=true` 且 `template` 非空，就把该 prompt 传给对应 extractor。

当前 `match` 支持这些字段：

| match 字段 | 匹配含义 |
| --- | --- |
| `target` | 不在 `match` 内，而是 rule 顶层字段；决定这条 rule 作用于哪个 prompt 阶段。 |
| `app_id` | 请求所属 app。 |
| `project_id` | 请求所属 project。 |
| `sender_id` | 可选的精确匹配条件，用于只给某一个 sender/owner 使用特定 prompt。 |
| `sender_id_prefix` | 可选的原始字符串前缀匹配条件，例如 `agent_`、`customer_`。 |

这些字段是“写了才匹配”的关系：如果某个字段没有写，就不限制该字段；如果写了，就必须完全符合。

`priority` 用于解决“多条 rule 都能匹配”时谁先胜出。系统会按 `priority` 从高到低排序；同优先级时按 `rule_id` 字符串升序排序；排序后第一条匹配成功的 rule 生效。

例如这条 rule 的含义是：当当前阶段是 `episode_extract`，请求是 `insurance/renew`，且当前 episode owner 的 `sender_id` 以 `agent_` 开头时，使用 `episode_extract_insurance_renew_agent` 这个 slot。

```json
{
  "enabled": true,
  "priority": 100,
  "target": "episode_extract",
  "slot": "episode_extract_insurance_renew_agent",
  "match": {
    "app_id": "insurance",
    "project_id": "renew",
    "sender_id_prefix": "agent_"
  }
}
```

如果有更细粒度需求，可以加 `sender_id`：

```json
{
  "enabled": true,
  "priority": 200,
  "target": "episode_extract",
  "slot": "episode_extract_insurance_renew_xiaomei",
  "match": {
    "app_id": "insurance",
    "project_id": "renew",
    "sender_id": "agent_xiaomei_001"
  }
}
```

这条因为 `priority=200`，会比上面的通用 agent rule 先匹配。

#### 各阶段传入哪些匹配字段

Episode 抽取时，`UserMemoryPipeline` 会对每个 `sender_id` 分别调用 episode extractor。调用前会用 `target="episode_extract"`、`app_id`、`project_id`、`sender_id` 去匹配 rule。比如要让代理人和客户使用不同 prompt，需要两条 rule：

```json
{
  "enabled": true,
  "priority": 100,
  "target": "episode_extract",
  "slot": "episode_extract_insurance_renew_agent",
  "match": {
    "app_id": "insurance",
    "project_id": "renew",
    "sender_id_prefix": "agent_"
  }
}
```

```json
{
  "enabled": true,
  "priority": 100,
  "target": "episode_extract",
  "slot": "episode_extract_insurance_renew_customer",
  "match": {
    "app_id": "insurance",
    "project_id": "renew",
    "sender_id_prefix": "customer_"
  }
}
```

Boundary detection 会从当前待切分消息里找 `role=user` 的 `sender_id`。如果这一批待切分消息里只有一个唯一的 user sender_id，就把这个 `sender_id` 传给 rule matcher；如果混有多个 user sender_id，就不传 `sender_id`，只能命中不限制 `sender_id` / `sender_id_prefix` 的 rule。

Profile 抽取会把 profile owner id 作为 `sender_id` 传给 rule matcher，因此可以用 `sender_id_prefix="customer_"` 或精确 `sender_id="customer_sunshuai_001"` 来区分客户画像 prompt。

#### `/add` 到 prompt 匹配的链路

`POST /api/v1/memory/add` 本身不直接选择 prompt。它只接收入参、校验消息、写入记忆流水线。真正的 prompt 匹配发生在 `/add` 后续的抽取阶段里。

`/add` 请求中会影响 prompt 匹配的字段主要是：

```json
{
  "app_id": "insurance",
  "project_id": "renew",
  "messages": [
    {
      "sender_id": "customer_sunshuai_001",
      "role": "user",
      "content": "孙帅问他妈妈有什么病"
    }
  ]
}
```

其中：

- `app_id` 会传给 rule matcher。
- `project_id` 会传给 rule matcher。
- `messages[].sender_id` 会在后续 boundary / episode / profile 阶段作为 `sender_id` 或 owner id 传给 rule matcher。
- `messages[].role` 是对话消息角色，主要用于判断这条消息是否是 user 发言；它不再用于 prompt rule 的 `match`。
- `sender_name` 和中文姓名不参与 prompt rule 匹配。

整体链路如下：

```text
/add 请求
  -> memorize route 校验 DTO
  -> service.memorize 写入/合并 session buffer
  -> boundary_detection 选择 prompt
  -> episode_extract 选择 prompt
  -> OME profile_extract_init / profile_extract_update 选择 prompt
```

##### boundary_detection 阶段

Boundary 阶段会从当前待切分消息里找 `role=user` 的 `sender_id`。

如果这一批待切分消息里只有一个唯一 user sender：

```text
customer_sunshuai_001
```

就会调用类似：

```python
resolve_slot(
    target="boundary_detection",
    sender_id="customer_sunshuai_001",
    app_id="insurance",
    project_id="renew",
)
```

因此可以命中：

```json
{
  "enabled": true,
  "priority": 100,
  "target": "boundary_detection",
  "slot": "boundary_detection_insurance_renew_customer",
  "match": {
    "app_id": "insurance",
    "project_id": "renew",
    "sender_id_prefix": "customer_"
  }
}
```

如果当前 buffer 里混有多个不同 user sender，例如同时有 `agent_xiaomei_001` 和 `customer_sunshuai_001`，boundary 阶段不会传具体 `sender_id`，只能命中不限制 `sender_id` / `sender_id_prefix` 的 rule。

##### episode_extract 阶段

Boundary 切出 MemCell 后，episode extract 会对每个 user sender 单独抽取。比如同一段对话可以分别为代理人和客户生成不同 owner 视角的 episode。

如果当前 owner sender 是：

```text
agent_xiaomei_001
```

会调用类似：

```python
resolve_slot(
    target="episode_extract",
    sender_id="agent_xiaomei_001",
    app_id="insurance",
    project_id="renew",
)
```

可以命中：

```json
{
  "enabled": true,
  "priority": 100,
  "target": "episode_extract",
  "slot": "episode_extract_insurance_renew_agent",
  "match": {
    "app_id": "insurance",
    "project_id": "renew",
    "sender_id_prefix": "agent_"
  }
}
```

如果当前 owner sender 是：

```text
customer_sunshuai_001
```

会调用类似：

```python
resolve_slot(
    target="episode_extract",
    sender_id="customer_sunshuai_001",
    app_id="insurance",
    project_id="renew",
)
```

可以命中：

```json
{
  "enabled": true,
  "priority": 100,
  "target": "episode_extract",
  "slot": "episode_extract_insurance_renew_customer",
  "match": {
    "app_id": "insurance",
    "project_id": "renew",
    "sender_id_prefix": "customer_"
  }
}
```

##### profile_extract_init / profile_extract_update 阶段

Profile 抽取不是 `/add` 同步直接完成的，而是后续 OME 策略触发：

```text
EpisodeExtracted
  -> trigger_profile_clustering
  -> ProfileClusterUpdated
  -> extract_user_profile
```

当 profile owner 是：

```text
customer_sunshuai_001
```

如果用户还没有 profile，会调用：

```python
resolve_slot(
    target="profile_extract_init",
    sender_id="customer_sunshuai_001",
    app_id="insurance",
    project_id="renew",
)
```

如果用户已有 profile，会调用：

```python
resolve_slot(
    target="profile_extract_update",
    sender_id="customer_sunshuai_001",
    app_id="insurance",
    project_id="renew",
)
```

所以客户 profile prompt 可以配置成：

```json
{
  "enabled": true,
  "priority": 100,
  "target": "profile_extract_init",
  "slot": "profile_extract_init_insurance_renew_customer",
  "match": {
    "app_id": "insurance",
    "project_id": "renew",
    "sender_id_prefix": "customer_"
  }
}
```

以及：

```json
{
  "enabled": true,
  "priority": 100,
  "target": "profile_extract_update",
  "slot": "profile_extract_update_insurance_renew_customer",
  "match": {
    "app_id": "insurance",
    "project_id": "renew",
    "sender_id_prefix": "customer_"
  }
}
```

#### channel 现在是否参与匹配

当前代码还没有把 `channel` 加入 `match`。所以 `episode_extract_insurance_renew_customer_wechat` 这种 slot 名可以先作为命名规范，但不会因为名字里带 `_wechat` 自动生效。

要让渠道真的参与匹配，需要后续增加三处：

1. `/add` 入参或消息 metadata 中携带 `channel`。
2. `PromptRuleMatch` 增加 `channel` 字段。
3. 调用 `resolve_slot(...)` 时传入 `channel`，并在 `_rule_matches(...)` 中比较。

### prompt 示例

下面示例都是放到 `PUT /api/v1/prompts/slots/{name}` 的 `template` 字段里。JSON 里的大括号建议转义成 `{{` 和 `}}`，避免和 prompt 占位符混淆。

#### boundary_detection

作用：决定当前一批消息应该切成哪些 MemCell。

常用占位符：

- `{messages}`：按顺序渲染后的消息列表。
- `{token_count}`：当前消息 token 数。

示例：

```text
你是一名情景记忆边界检测专家。你的任务是把连续对话切分成适合长期记忆、事实检索和后续召回的独立片段。

语言要求：
- 如果输入是中文，reasoning 必须用中文。
- 最终只返回 JSON，不要输出 markdown 或解释。

核心原则：
- 默认保持相关内容在一起。
- 当内容涉及不同业务对象、不同家庭成员、不同任务目标时，优先切分。
- 每个 MemCell 应围绕一个清晰、可独立召回的主题。
- 不要为了减少 episode 数量而把不同家庭成员的保险事实混在一起。

输入消息：
{messages}

当前 token 数：{token_count}

输出 JSON：
{{
  "reasoning": "解释为什么这样切分",
  "boundaries": [2, 5],
  "should_wait": false
}}
```

#### episode_extract

作用：把一个 MemCell 抽成 episode，输出 `title`、`summary`、`content`。

常用占位符：

- `{user_name}`：当前 episode owner 的展示名。
- `{conversation_start_time}`：对话开始时间。
- `{conversation}`：MemCell 对话内容。
- `{custom_instructions}`：调用方传入的自定义指令。

代理人视角示例：

```text
你是一名保险代理人工作记忆整理专家。请把以下对话整理成一条面向代理人本人查看的情景记忆。

记忆所属代理人：{user_name}
对话开始时间：{conversation_start_time}

对话内容：
{conversation}

自定义指令：
{custom_instructions}

视角要求：
- `{user_name}` 是正在使用应用的保险代理人，输出是给他本人看的。
- title、summary、content 必须用“你”指代 `{user_name}`。
- 客户家属默认属于客户，不属于代理人；除非原文明确说明是代理人自己的家人。
- assistant 的回复是系统给你的建议，不是你自己说的话。

请只返回 JSON：
{{
  "title": "用“你”描述本次代理人工作事项",
  "summary": "30-80 个词，说明客户、需求对象、核心险种/核保点和下一步",
  "content": "用“你”作为主语，按时间顺序整理客户需求、家属信息、系统建议和后续动作"
}}
```

客户视角示例：

```text
你是一名客户保险需求记忆整理专家。请把以下对话整理成一条关于客户本人的情景记忆。

客户名称：{user_name}
对话开始时间：{conversation_start_time}

对话内容：
{conversation}

自定义指令：
{custom_instructions}

要求：
- 只记录客户及其家庭成员的保险需求、健康情况、预算、偏好、顾虑和产品咨询情况。
- 不要把代理人的职业身份、系统建议或销售动作写成客户画像。
- 如果客户询问父母、对象、孩子的保险需求，必须明确家庭成员归属。
- 删除寒暄和无业务价值内容。

请只返回 JSON：
{{
  "title": "客户本次保险咨询主题",
  "summary": "客户本次咨询的对象、险种、健康/预算/偏好重点",
  "content": "第三人称记录客户及其家庭成员的具体保险需求和事实"
}}
```

#### profile_extract_init

作用：用户还没有 `user.md` 时，首次生成 profile。

常用占位符：

- `{conversation_text}`：用于生成画像的对话集合。

示例：

```text
你是一名客户画像分析师。请只根据下面的对话，为当前用户生成第一版客户画像。

重要规则：
- 只抽取当前用户自己的事实、家庭情况、保险需求、健康信息、预算、偏好和沟通风格。
- 不要把代理人身份、系统建议、assistant 回复写成用户画像。
- 如果对话里用户在询问父母、对象、孩子，必须明确这些人是用户的家庭成员。
- 输出必须是中文 JSON，不要输出 markdown。

对话：
{conversation_text}

输出 JSON：
{{
  "explicit_info": [
    {{
      "category": "家庭结构",
      "description": "用户有一个3岁的儿子。",
      "evidence": "对话中用户咨询其3岁儿子的健康险。"
    }}
  ],
  "implicit_traits": [
    {{
      "trait": "预算敏感",
      "description": "用户倾向于先控制首期支出。",
      "basis": "用户多次询问首笔支出和后续补购节奏。",
      "evidence": "对话中用户要求方案展示首笔支出金额。"
    }}
  ]
}}
```

#### profile_extract_update

作用：用户已有 `user.md` 时，根据新对话增量更新、合并、修正或删除 profile。

常用占位符：

- `{current_profile}`：已有画像，带索引。
- `{conversations}`：新对话记录。

示例：

```text
你是一名客户画像更新专家。请根据新对话判断是否需要更新当前用户画像。

当前用户画像：
{current_profile}

新对话：
{conversations}

操作规则：
- `add`：新事实或新特征不在当前画像中。
- `update`：已有画像需要补充、修正或合并。
- `delete`：旧画像被明确否定、过期或不再有价值。
- `none`：新对话没有可用于画像的信息。
- 不要把代理人身份、assistant 建议、产品推荐话术写成客户画像。
- 如果已有相似信息，优先 update，不要重复 add。

输出 JSON：
{{
  "operations": [
    {{
      "action": "add",
      "section": "explicit_info",
      "item": {{
        "category": "健康情况",
        "description": "用户的母亲患有糖尿病，空腹血糖约为7点多。",
        "evidence": "新对话中用户说明其母亲糖尿病情况。"
      }}
    }}
  ]
}}
```

### `GET /api/v1/prompts/slots`

列出内置和用户运行时配置的 prompt slot 名称。

输入：无。

输出：

```json
{
  "request_id": "string",
  "data": [
    "episode_extract",
    "boundary_detection_insurance_renew_customer"
  ]
}
```

### `GET /api/v1/prompts/slots/{name}`

读取一个 prompt slot 的最终生效配置。

输入：

- `name`：只允许字母、数字、`_`、`.`、`-`。

输出：

```json
{
  "request_id": "string",
  "data": {
    "name": "boundary_detection_insurance_renew_customer",
    "enabled": true,
    "template": "完整 prompt 模板",
    "source": "effective"
  }
}
```

### `PUT /api/v1/prompts/slots/{name}`

创建或替换运行时 prompt slot。写入 EverOS root 下的 prompt slot 配置，并刷新运行时 loader。

输入：

```json
{
  "enabled": true,
  "template": "完整 prompt 模板，支持对应业务使用的占位符"
}
```

输出：

```json
{
  "request_id": "string",
  "data": {
    "name": "boundary_detection_insurance_renew_customer",
    "enabled": true,
    "template": "完整 prompt 模板",
    "source": "runtime"
  }
}
```

### `GET /api/v1/prompts/rules`

列出运行时 prompt 匹配规则。返回时按 `priority` 降序、`id` 升序排序。

输入：无。

输出：

```json
{
  "request_id": "string",
  "data": [
    {
      "id": "insurance_renew_customer_boundary",
      "enabled": true,
      "priority": 100,
      "target": "boundary_detection",
      "slot": "boundary_detection_insurance_renew_customer",
      "match": {
        "sender_id_prefix": "customer_",
        "sender_id": null,
        "app_id": "insurance",
        "project_id": "renew"
      }
    }
  ]
}
```

### `PUT /api/v1/prompts/rules/{rule_id}`

创建或替换 prompt 匹配规则。

输入：

```json
{
  "enabled": true,
  "priority": 100,
  "target": "boundary_detection",
  "slot": "boundary_detection_insurance_renew_customer",
  "match": {
    "app_id": "insurance",
    "project_id": "renew",
    "sender_id": null,
    "sender_id_prefix": "customer_"
  }
}
```

字段说明：

- `rule_id`：规则 ID，只允许字母、数字、`_`、`.`、`-`。
- `priority`：优先级，数字越大越优先。
- `target`：规则作用于哪个抽取阶段。
- `slot`：命中的 prompt slot 名称。
- `match`：匹配条件，当前支持 `sender_id_prefix`、`sender_id`、`app_id`、`project_id`。

输出：

```json
{
  "request_id": "string",
  "data": {
    "id": "insurance_renew_customer_boundary",
    "enabled": true,
    "priority": 100,
    "target": "boundary_detection",
    "slot": "boundary_detection_insurance_renew_customer",
    "match": {
      "sender_id_prefix": "customer_",
      "sender_id": null,
      "app_id": "insurance",
      "project_id": "renew"
    }
  }
}
```

### `DELETE /api/v1/prompts/rules/{rule_id}`

删除运行时 prompt 匹配规则。

输入：

- `rule_id`：规则 ID。

输出：

```json
{
  "request_id": "string",
  "data": {
    "id": "insurance_renew_customer_boundary",
    "deleted": true
  }
}
```

如果规则不存在，返回 404。

## `ome.py`

### 作用

手动触发一个已经注册的 OME strategy，并等待执行结束。适合调试 OME runtime 或手动跑某个策略。

接口前缀：`/api/v1/ome`

### 当前注册的 OME strategy

OME strategy 的注册入口在 `everos.service.memorize._get_engine()`。当前注册了 8 个 strategy：

| strategy name | 默认开关 | 触发方式 | 输入事件 | 输出事件 | 作用 |
| --- | --- | --- | --- | --- | --- |
| `extract_atomic_facts` | 开启 | Immediate | `EpisodeExtracted` | 无 | 对每个 episode 抽取 atomic facts，并写入用户事实记忆。 |
| `extract_foresight` | 开启 | Immediate | `UserPipelineStarted` | 无 | 从用户 MemCell 中抽取面向未来的 foresight 记忆。 |
| `trigger_profile_clustering` | 开启 | Immediate | `EpisodeExtracted` | `ProfileClusterUpdated` | 将新 episode 按用户、app、project 做聚类，为画像更新准备 cluster。只处理 `source == "pipeline"` 的 episode。 |
| `extract_user_profile` | 开启 | Immediate | `ProfileClusterUpdated` | 无 | 根据用户记忆 cluster 初始化或更新 user profile。 |
| `reflect_episodes` | 关闭 | Cron | `CronTick` | `EpisodeExtracted` | 周期性做 episode 反思和整合，默认 cron 是每周一 02:00。 |
| `extract_agent_case` | 开启 | Immediate | `AgentPipelineStarted` | `AgentCaseExtracted` | 从 agent MemCell 中抽取 agent case，作为代理人经验案例。 |
| `trigger_skill_clustering` | 开启 | Immediate | `AgentCaseExtracted` | `SkillClusterUpdated` | 把 agent case 聚类，形成后续技能沉淀的候选 cluster。 |
| `extract_agent_skill` | 开启 | Immediate | `SkillClusterUpdated` | 无 | 根据 agent case cluster 抽取或更新 agent skill。 |

说明：

- “默认开关”指代码 decorator 中的默认值；`~/.everos/ome.toml` 可以覆盖。
- `reflect_episodes` 代码默认关闭，需要在 `~/.everos/ome.toml` 中显式开启。
- `~/.everos/ome.toml` 支持热加载，修改 `enabled`、`cron`、`max_retries`、`gate` 等配置通常不需要重启服务。
- `/api/v1/ome/trigger` 的 `name` 字段必须填写上表里的 strategy name。

### `POST /api/v1/ome/trigger`

输入：

```json
{
  "name": "strategy_name",
  "timeout": 120.0,
  "force": false
}
```

字段说明：

- `name`：要触发的 OME strategy 名称。
- `timeout`：等待 strategy idle 的秒数，默认 120。
- `force`：是否强制触发，默认 false。

输出：

```json
{
  "status": "ok | timeout",
  "name": "strategy_name"
}
```

错误：

- strategy 不存在时返回 404。
