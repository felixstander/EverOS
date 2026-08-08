# 保险记忆压测

这个用例用于压测 EverOS 在保险代理人场景下的记忆写入和召回性能：

- `POST /api/v1/memory/add`：写入多个客户的保险需求对话。
- `POST /api/v1/memory/search`：按客户问题召回对应记忆。
- Excel 输出：记录接口平均耗时、原始请求明细，以及可选的服务端链路耗时日志。

## 运行方式

如果需要统计 LLM、Embedding、LanceDB、搜索链路等服务端分段耗时，先用 JSON 日志启动 EverOS：

```bash
EVEROS_LOG_FORMAT=json everos server 2>&1 | tee /tmp/everos-loadtest.log
```

然后另开一个终端运行压测：

```bash
python use-cases/insurance_memory_loadtest/run_loadtest.py \
  --base-url http://127.0.0.1:8000/api/v1 \
  --log-file /tmp/everos-loadtest.log
```

默认输出目录是：

```text
use-cases/insurance_memory_loadtest/out/
```

输出文件：

- `requests.jsonl`：每一行是一条 `/add`、`/flush` 或 `/search` 请求结果。
- `insurance_memory_loadtest.xlsx`：压测结果 Excel，包含汇总、请求明细、按请求聚合的链路耗时、链路阶段汇总、原始链路事件、召回题集和错误明细。

## 重要说明

脚本默认会在 `/memory/add` 全部完成后，对相关 `session_id` 调一次 `/memory/flush`，再等待一小段时间，让 cascade / index 有时间完成落盘和索引更新，然后再跑 `/memory/search`。

`/flush` 的耗时会单独统计，不会混入 `/add` 平均耗时。如果只想做纯 `/add` + `/search` 压测，可以加：

```bash
--no-flush
```

默认数据集使用同一个 `session_id`，模拟“同一个代理人在同一个内部咨询会话里，连续咨询多个客户”的真实场景。EverOS 对同一个 `session_id` 的并发 `/add` 会有 session lock，因此这个模式也会测到同会话锁竞争。

如果你想更偏向测试服务整体并行写入能力，可以切到每个客户一个 session：

```bash
python use-cases/insurance_memory_loadtest/run_loadtest.py \
  --session-mode per_customer
```

`--log-file` 指向 EverOS 服务端日志文件。如果不传 `--log-file`，Excel 仍然会记录 `/add` 和 `/search` 的 HTTP 耗时、状态码、召回数量等信息，但 LLM、Embedding、写入索引、读取向量库等链路拆分耗时会为空。
