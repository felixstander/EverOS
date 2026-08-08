# Keyboard Memory Use Case

这个目录演示同一段“代理人咨询机器人”的输入如何写入两份 user 记忆：

- `source_conversation.json`：唯一业务数据源，`agent_id`、`agent_name`、`customer_id`、`customer_name` 和 `session_id`、`app_id`、`project_id` 在同一层级。
- `post_keyboard_memory.py`：读取唯一 JSON，按轮拼出 `/api/v1/memory/add` 入参。轮与轮之间顺序执行；同一轮内代理人和客户两次请求用 `httpx.AsyncClient` + `asyncio.gather` 并发调用。

每一轮脚本都会生成两份请求：

- 代理人记忆：owner 是代理人李明，本轮保留 `role=user` 和 `role=assistant`，用来抽取代理人的客户群、问法、销售偏好和咨询习惯。
- 客户记忆：owner 是客户赵晓峰，本轮只保留 `role=user` 的客户相关事实，用来抽取客户家庭结构、健康情况、预算偏好和产品咨询需求。

运行：

```bash
export EVEROS_BASE_URL=http://127.0.0.1:8000/api/v1
python use-cases/keyboard_memory/post_keyboard_memory.py
```

只查看脚本拼出来的两份 `/add` 入参：

```bash
python use-cases/keyboard_memory/post_keyboard_memory.py --dry-run
```

如果需要模拟更慢的键盘输入节奏，可以在轮与轮之间加等待：

```bash
python use-cases/keyboard_memory/post_keyboard_memory.py --sleep-seconds 0.5
```

当前 `/add` 通过 `messages[].sender_id` 决定写入哪个 user 记忆，所以同一段业务场景需要拆成两次请求。

导出原始对话和两条记忆时间线到 xlsx：

```bash
python use-cases/keyboard_memory/export_memory_workbook.py
```

默认会读取 `source_conversation.json`，并调用 `/api/v1/memory/get` 查询代理人李明和客户赵晓峰的 `episode`，输出到：

```text
use-cases/keyboard_memory/outputs/keyboard_memory_timeline.xlsx
```
