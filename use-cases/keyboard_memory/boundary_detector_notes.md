# LLM Boundary Detector 和 is_final 说明

这份文档说明 EverOS 记忆写入时，`/memory/add`、`/memory/flush`、LLM boundary detector 和 `is_final` 之间的关系。

## 结论

在当前实现里，只要 `/memory/add` 进来的内容能进入 boundary 阶段，并且服务端配置了可用的 LLM client，通常每一次 `/add` 都会调用一次大模型做 boundary 判断。

如果后面再调用 `/flush`，`/flush` 也会再触发一次 boundary 判断，并且会把当前 session buffer 里剩余的消息强制封成一个可抽取的 MemCell。

## `/add` 和 `/flush` 的区别

`/memory/add` 是增量写入接口。

代码路径：

```text
src/everos/entrypoints/api/routes/memorize.py
```

`/add` 调用：

```python
result = await memorize(req.model_dump())
```

这里没有显式传 `is_final`，所以默认是：

```python
is_final=False
```

`/memory/flush` 是强制收尾接口。

`/flush` 调用：

```python
result = await memorize(
    {
        "session_id": req.session_id,
        "app_id": req.app_id,
        "project_id": req.project_id,
        "messages": [],
    },
    is_final=True,
)
```

所以：

| 接口 | is_final | 行为 |
| --- | --- | --- |
| `/memory/add` | `False` | 增量写入，最后一段可以继续留在 buffer |
| `/memory/flush` | `True` | 强制收尾，把剩余 tail 也封成 MemCell |

## Boundary 阶段做了什么

Boundary 阶段会先把当前请求的新消息和之前没处理完的 buffer 合并：

```text
buffered + fresh -> merged
```

然后调用 everalgo：

```python
detect_boundaries(
    chat_msgs,
    llm=llm_client,
    prompt=prompt,
    is_final=is_final,
    hard_token_limit=hard_token_limit,
    hard_msg_limit=hard_msg_limit,
)
```

LLM boundary detector 的任务是判断：

1. 哪些消息已经可以闭合成一个记忆片段 `MemCell`
2. 哪些消息还应该继续留在 buffer，等待后续消息

模型会被要求输出类似这样的 JSON：

```json
{
  "reasoning": "Messages 1-4 are one complete topic, message 5 starts another topic.",
  "boundaries": [4],
  "should_wait": false
}
```

其中：

- `boundaries: [4]` 表示第 4 条消息后切一刀。
- `boundaries: []` 表示模型认为当前没有自然切分点。
- `should_wait` 目前会被解析，但当前切分逻辑实际主要使用 `boundaries` 和 `is_final`。

## `is_final` 怎么影响结果

everalgo 返回两个东西：

```python
DetectionResult(cells=[...], tail=[...])
```

含义是：

- `cells`：已经闭合、可以继续做 episode/profile/atomic fact 抽取的记忆片段。
- `tail`：暂时不能确定是否结束的尾部消息，需要继续留在 buffer。

当 `is_final=False` 时：

```python
tail = tail_msgs
```

最后一段消息会被保留为 tail，不会立刻抽取。

当 `is_final=True` 时：

```python
if is_final and tail_msgs:
    cells.append(_make_cell(tail_msgs))
    tail = []
```

也就是说，`/flush` 会把剩下的 tail 强制封成一个 cell，并且保证 `tail` 为空。

## 每次都会调用大模型吗

通常会，但不是绝对。

会调用大模型的常见情况：

- `/add` 请求里有有效消息
- 合并后的消息里包含 `role=user`
- 服务端配置了可用的 LLM client
- 当前 memorize mode 是 `chat` 或 `agent`

不会调用或可能不会调用的情况：

1. `messages` 为空，并且不是 `/flush`

   这种情况会直接跳过。

2. 合并后的消息里没有 `role=user`，并且 `is_final=False`

   比如只有 assistant/tool 消息，会先进入 buffer，等待后续 user 消息。

3. 没有配置可用的 LLM client

   系统会把消息放回 buffer，并记录 `memorize_no_llm_client`。

4. hard limit 先触发强制切分

   如果消息数量或 token 数超过限制，会先强制切一部分，再对剩下的内容调用 LLM。

## hard_msg_limit 和 hard_token_limit

`hard_msg_limit` 和 `hard_token_limit` 是强制切分上限，不是自然切分规则。

当前 chat boundary 逻辑里：

```python
if total_tokens < hard_token_limit and total_msgs < hard_msg_limit:
    break
```

只要消息数或 token 数达到上限，就会进入 force split。

`hard_msg_limit=5` 的意思不是“满 5 条就一定抽 episode”，而是：

- 当 buffer 合并后的消息数量达到或超过 5 条时，会先强制切掉前面一段。
- 切分点一般是 `hard_msg_limit - 1`，也就是最多先切前 4 条。
- 剩下的消息还会继续交给 LLM boundary 判断。

## 对一轮一轮 add 的影响

如果脚本是一轮一轮调用 `/add`，并且每一轮使用同一个 `session_id`，那么服务端会按这个 `session_id` 持续维护 buffer。

如果每轮只调 `/add`：

- LLM boundary 可能认为当前对话还没结束。
- 接口可能返回 `accumulated`。
- episode 不一定会马上生成。
- 后续 `/get` 或 `/search` 可能暂时查不到刚刚写入的 episode。

如果每轮 `/add` 后再调用 `/flush`：

- 当前 buffer 会被强制封口。
- episode 更容易立即生成。
- 更适合“每一轮独立形成记忆”的测试或演示场景。

## 建议

如果目标是模拟真实连续聊天，可以只调用 `/add`，让 boundary detector 自己判断什么时候切分。

如果目标是让每一轮数据都立即生成 episode，建议每轮 `/add` 后，对同一个 `session_id` 调一次 `/flush`。

例如：

```text
POST /api/v1/memory/add
POST /api/v1/memory/flush
```

代理人记忆和客户记忆如果使用不同 `session_id`，需要分别 flush。

