# Prompt 动态配置接口说明

这份文档说明 EverOS 当前新增的 prompt slot 动态配置接口，以及为什么使用 `PUT` 更新 prompt。

## 使用场景

当你想调整 episode 抽取 prompt，尤其是代理人视角 prompt 时，不需要每次修改源码里的 yaml 文件。

可以通过接口把 prompt 写入当前 EverOS root 下：

```text
~/.everos/prompt_slots/<slot_name>.yaml
```

例如：

```text
~/.everos/prompt_slots/episode_extract_agent.yaml
```

写入后，服务会刷新内存里的 prompt 缓存。后续新的 `/memory/add` 或 `/memory/flush` 会使用新的 prompt。

注意：已经生成的 episode 不会自动重抽。

## Prompt Slot 名称

当前相关 slot：

| slot_name | 作用 |
| --- | --- |
| `episode_extract` | 普通用户/客户 episode 抽取 prompt |
| `episode_extract_agent` | 代理人 owner 的 episode 抽取 prompt |
| `boundary_detection` | LLM boundary detector prompt |

其中 `episode_extract_agent` 会在 `sender_id` 以 `agent_` 开头时优先使用。

## 接口列表

### 1. 列出 Prompt Slots

```bash
curl --location 'http://127.0.0.1:8000/api/v1/prompts/slots'
```

返回示例：

```json
{
  "request_id": "xxx",
  "data": [
    "boundary_detection",
    "episode_extract",
    "episode_extract_agent"
  ]
}
```

### 2. 获取当前生效 Prompt Slot

```bash
curl --location 'http://127.0.0.1:8000/api/v1/prompts/slots/episode_extract_agent'
```

返回示例：

```json
{
  "request_id": "xxx",
  "data": {
    "name": "episode_extract_agent",
    "enabled": true,
    "template": "完整 prompt 内容...",
    "source": "effective"
  }
}
```

### 3. 创建或覆盖 Prompt Slot

```bash
curl --location --request PUT 'http://127.0.0.1:8000/api/v1/prompts/slots/episode_extract_agent' \
  --header 'Content-Type: application/json' \
  --data '{
    "enabled": true,
    "template": "这里放你的完整 prompt"
  }'
```

返回示例：

```json
{
  "request_id": "xxx",
  "data": {
    "name": "episode_extract_agent",
    "enabled": true,
    "template": "这里放你的完整 prompt",
    "source": "runtime"
  }
}
```

## PUT 和 POST 的区别

这里使用 `PUT`，是因为 prompt slot 是一个有固定名字的资源。

例如：

```text
/api/v1/prompts/slots/episode_extract_agent
```

这个 URL 明确表示 `episode_extract_agent` 这个 prompt slot。

`PUT` 的语义是：

```text
把这个固定资源设置成请求体里的内容。
```

所以同一个 URL、同一个 body 调用多次，最终结果应该一样。

这叫幂等。

## 为什么不是 POST

`POST` 更常用于：

- 创建一个由服务端分配 id 的新资源
- 提交一次动作
- 触发一个非幂等操作

例如：

```text
POST /api/v1/prompts/slots
```

可以理解为“帮我创建一个新的 prompt slot”，slot 名可能由服务端决定。

但当前接口是：

```text
PUT /api/v1/prompts/slots/{name}
```

slot 名已经在 URL 里指定了，所以用 `PUT` 更符合 REST 语义。

## 可以用 POST 吗

技术上可以。

可以额外加一个兼容接口：

```text
POST /api/v1/prompts/slots/{name}
```

内部逻辑和 `PUT` 一样，都是创建或覆盖该 prompt slot。

但从接口语义上看，`PUT` 更准确。

当前暂时不加 `POST` 兼容接口，避免同一个能力暴露两套语义。

## Prompt 模板可用变量

`episode_extract_agent` 会传给 `EpisodeExtractor.aextract(..., sender_id=agent_id)`。

因此 prompt 模板里可以使用这些变量：

| 变量 | 含义 |
| --- | --- |
| `{user_name}` | 当前 episode owner 的名称，例如代理人名称 |
| `{conversation_start_time}` | 当前 memcell 的开始时间 |
| `{conversation}` | 当前 memcell 渲染后的对话内容 |
| `{custom_instructions}` | everalgo 默认或调用方传入的额外指令 |

示例片段：

```text
你是一名保险代理人工作记忆整理专家。

记忆所属代理人：{user_name}
对话开始时间：{conversation_start_time}

对话内容：
{conversation}

请使用“你”作为主语，整理这次代理人的工作记忆。
```

## 代理人 Prompt 的设计重点

代理人记忆是给代理人本人看的，所以应该使用“你”的视角。

推荐表达：

```text
你咨询了客户孙帅关于其父母及对象的保险方案。
```

不推荐表达：

```text
小新咨询父母及孙帅对象保险方案。
```

原因是：

- 小新是代理人，不是客户。
- 父母、对象、儿子、女儿、小孩等家庭关系通常属于客户。
- prompt 需要明确要求模型区分代理人、客户、客户家属和 assistant。

## 修改后是否需要重启

如果服务已经包含 `/api/v1/prompts` 路由，那么通过 `PUT` 更新 prompt 后，不需要重启。

如果你是在代码新增该接口之后第一次使用，则需要重启 `everos server start`，因为 FastAPI 路由是在服务启动时注册的。

## 对已有记忆的影响

动态更新 prompt 只影响之后的新抽取。

不会自动修改已经写入 markdown 或索引里的 episode。

如果要让旧数据使用新 prompt，需要重新写入原始对话，或删除旧 episode 后重新跑 `/add` / `/flush`。

