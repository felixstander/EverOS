# /memory/add 与 /memory/flush 流程说明

本文说明 `/memory/add` 和 `/memory/flush` 的作用、抽取条件，以及 `/add`
没有抽取时消息存在哪里。

## /memory/add 做什么

`/memory/add` 用来追加消息，并尝试把消息切成 memory cell，然后写入本地
markdown。

主流程：

1. 接收请求中的 `messages`。
2. 将消息归一化为内部 `CanonicalMessage`。
3. 读取当前 `session_id/app_id/project_id` 下已有的待处理 buffer。
4. 将旧 buffer 和新消息合并、去重、按时间排序。
5. 调用 boundary detector 判断是否可以切出 memory cell。
6. 如果切不出 cell，返回 `status=accumulated`，消息继续留在 buffer。
7. 如果切出 cell：
   - 写入 `memcell` sqlite 记录。
   - 跑 user memory pipeline。
   - 抽取 episode。
   - 写本地 markdown。
   - 在 `agent` mode 下，还会触发 agent pipeline 和 OME 后台任务。

本地 episode markdown 的路径格式：

```text
<memory-root>/<app_id>/<project_id>/users/<sender_id>/episodes/episode-YYYY-MM-DD.md
```

其中 `<memory-root>` 来自配置 `memory.root`，也可以通过环境变量覆盖：

```env
EVEROS_MEMORY__ROOT=/path/to/memory-root
```

## /memory/flush 做什么

`/memory/flush` 不接收新消息。它会读取当前
`session_id/app_id/project_id` 下还在 buffer 里的消息，并以
`is_final=True` 的方式送入 boundary detector。

它的语义是：

> 这段会话到这里结束了，不要再等后续消息，尽量把当前 buffer 抽取落盘。

典型使用场景：

1. `/memory/add` 返回 `status=accumulated`。
2. 你希望立刻验证本地 markdown 是否能生成。
3. 调用 `/memory/flush` 强制收尾。

示例流程：

```text
POST /memory/add    -> status=accumulated
POST /memory/flush  -> status=extracted
```

如果 `/memory/add` 已经返回 `status=extracted`，通常不需要再调用
`/memory/flush`。

## /flush 的硬性条件

`/flush` 并不是简单地“无条件写 markdown”。它仍然需要满足一些条件。

### 1. buffer 里必须有待处理消息

`/flush` 传入的是空消息列表：

```python
messages = []
```

它会从 sqlite 表 `unprocessed_buffer` 中读取之前 `/add` 累积下来的消息。

如果 buffer 为空，则不会抽取，返回 `no_extraction`。

### 2. 必须有可用 LLM

boundary detection 和 episode extraction 都依赖 LLM。

如果 LLM client 没有配置好，消息会继续留在 buffer 中，不会写 markdown。

### 3. boundary detector 必须返回 cells

即使是 `/flush`，代码仍然会调用 boundary detector：

```python
cells, tail = await _detect(..., is_final=True)
```

如果 `cells` 为空，说明算法仍然没有切出 memory cell，系统会把消息继续写回
buffer。

`is_final=True` 会提示算法“当前会话已经结束”，但它不是手写 if 强制落盘。

### 4. cell 中必须能找到 user sender

用户 markdown 是按 user sender fan-out 写入的。

User pipeline 中会判断：

```python
user_senders = _unique_user_senders(cell)
if not user_senders:
    continue
```

也就是说，如果 cell 里没有 `role="user"` 的消息，或者 user 消息没有有效
`sender_id`，就不会生成对应用户的 episode markdown。

## /add 没抽取时消息存在哪里

当 `/memory/add` 返回 `status=accumulated` 时，消息不会写入 markdown，而是
存在 sqlite 的 `unprocessed_buffer` 表中。

数据库路径：

```text
<memory-root>/.index/sqlite/system.db
```

表名：

```text
unprocessed_buffer
```

这个表的含义是：

> 尚未被 memory cell 消费的消息。

主要字段包括：

```text
message_id
app_id
project_id
session_id
track
sender_id
sender_name
role
timestamp
content_items_json
text
tool_calls_json
tool_call_id
```

每次 `/memory/add` 都会：

1. 读取已有 buffer。
2. 合并新消息。
3. 去重。
4. 按时间排序。
5. 如果未抽取，则整体写回 `unprocessed_buffer`。

如果抽取成功：

1. 已抽取的部分会写入 `memcell`。
2. 剩余未处理的尾巴 `tail` 会继续留在 `unprocessed_buffer`。

## hard_token_limit 与 hard_msg_limit

配置位置：

```toml
[boundary_detection]
hard_token_limit = 65536
hard_msg_limit = 500
```

对应环境变量：

```env
EVEROS_BOUNDARY_DETECTION__HARD_TOKEN_LIMIT=65536
EVEROS_BOUNDARY_DETECTION__HARD_MSG_LIMIT=500
```

这两个配置不是“达到数量才抽取”的阈值，而是 boundary detection 的保护上限。

- `hard_msg_limit`：一次 boundary detection 最多处理多少条消息。
- `hard_token_limit`：一次 boundary detection 最多处理多少 token。

当前实现里：

- `mode="chat"` 时，这两个配置会传给 `everalgo.boundary.detect_boundaries()`。
- `mode="agent"` 时，当前 `AgentBoundaryDetector` 不暴露这两个参数，所以使用
  everalgo 内部默认值。

如果想切到 chat mode：

```env
EVEROS_MEMORIZE__MODE=chat
```

切换后需要重启服务。

## 常见排查清单

如果 `/memory/add` 后没有生成 markdown，可以依次检查：

1. `/memory/add` 返回的是 `accumulated` 还是 `extracted`。
2. 是否调用了 `/memory/flush`。
3. 请求中是否有 `role="user"` 的消息。
4. user 消息是否有有效的 `sender_id`。
5. LLM 配置是否可用。
6. `EVEROS_MEMORY__ROOT` 是否指向你正在查看的目录。
7. `app_id/project_id/session_id` 是否和 `/add`、`/flush` 使用的一致。
8. 当前 `EVEROS_MEMORIZE__MODE` 是 `chat` 还是 `agent`，切换后是否重启了服务。
