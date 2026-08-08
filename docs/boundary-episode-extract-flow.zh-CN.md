# Boundary 与 Episode Extract 流程说明

## boundary 和 episode extract 是什么关系

`boundary detection` 和 `episode extract` 是上下游关系。

整体链路如下：

```text
原始 messages
   ↓
boundary detection
   ↓
MemCell
   ↓
episode extract
   ↓
Episode markdown
   ↓
cascade sync
   ↓
.index / search
```

一句话概括：

```text
boundary 决定粒度
episode extract 决定表达
```

## boundary detection 做什么

boundary detection 决定连续对话应该怎么切块。

例如输入消息是：

```text
1. 孙帅问儿子健康险
2. AI 回答少儿医疗险
3. 孙帅补充孩子预算
4. AI 回答预算方案
5. 孙帅又问爸妈保险
6. AI 回答老人投保
```

理想 boundary 应该切成：

```text
MemCell A: 1-4，儿子健康险 + 预算
MemCell B: 5-6，父母保险 + 慢病
```

如果 boundary 没切好，可能变成：

```text
MemCell A: 1-6，儿子 + 父母 + 预算
```

后续 episode extract 拿到的输入就已经过大，容易生成“大包大揽”的 episode。

## episode extract 做什么

episode extract 拿 boundary 切出来的一个 `MemCell`，总结成一个 episode。

例如：

```text
MemCell A
   ↓
subject: 孙帅咨询儿子健康险与预算
summary: ...
episode: ...
```

episode extract 通常不会再重新切块。它主要做：

```text
主题提炼
摘要生成
完整片段叙述
视角转换
```

因此，如果 boundary 已经把“儿子 + 父母”放进同一个 MemCell，episode extract 看到的输入就是一个包含多个家庭成员的上下文，它很可能生成：

```text
孙帅咨询3岁儿子及62岁父母的健康险方案与预算
```

这不是 episode extract 单独造成的，而是上游 boundary 粒度已经过粗。

## `/add` 的实际处理链路

`/add` 并不是每次只处理当前请求里的 messages，它会结合 buffer 一起处理。

流程如下：

```text
POST /api/v1/memory/add
   ↓
ingest.process
   ↓
prepare_cells
   ↓
读取 unprocessed_buffer
   ↓
merged = buffered + fresh messages
   ↓
boundary detector
   ↓
cells + tail
   ↓
UserMemoryPipeline.run
   ↓
EpisodeExtractor.aextract(cell)
   ↓
写 users/{user_id}/episodes/episode-YYYY-MM-DD.md
   ↓
OME 异步抽 atomic facts / profile / foresight
   ↓
cascade 把 markdown 同步进 LanceDB
```

相关代码位置：

```text
src/everos/service/_boundary.py
src/everos/memory/extract/pipeline/user_memory.py
```

## 为什么前后 boundary 输入会重叠

这是 boundary 的 buffer / tail 机制导致的。

每次 `/add` 时，EverOS 会把：

```text
上次没被确认切出去的 tail
+
本次新进来的 messages
=
merged
```

再送给 boundary detection。

所以你会看到“前一次输入里的内容”出现在“后一次 boundary 输入”里。

这是流式切分的正常现象。它的目的不是每次独立处理当前输入，而是避免过早切分。

## `boundaries` 的含义

如果模型输出：

```json
{
  "boundaries": [2],
  "should_wait": false
}
```

在输入为：

```text
[1] 全家方案优先级
[2] 转发给家人的版本
[3] 小孩重疾险
[4] 小孩低配版预算
```

的情况下，纯 boundary 语义是：

```text
[1]-[2] 是一个完整 MemCell
[3]-[4] 是 boundary 之后的内容
```

也就是说，`boundaries: [2]` 表示“在第 2 条消息之后切分”。

但这不代表 `[3]-[4]` 已经立刻写成 episode。它们可能作为 tail 留到下一轮，再和后续消息一起判断。

## 为什么 `[3]` 没了但 `[4]` 还在

如果 `[3]` 和 `[4]` 是同一主题，例如：

```text
[3] 孙帅问小孩重疾险是不是一定要买终身
[4] 孙帅说可以接受先做低配版
```

理论上它们应该一起留在 tail，或者一起被消费成下一个 MemCell。

如果后续输入里只剩 `[4]`，这确实不符合业务直觉。

常见可能性有两个。

### 可能性一：中间还有一次 boundary 调用消费了 `[3]`

如果截图不是严格相邻的两次 boundary 调用，可能发生过：

```text
第 N 次：
[1][2][3][4] -> boundaries=[2]

第 N+1 次：
merged = [3][4] + 新消息
模型判断 [3] 可以单独形成 cell
[4] 继续等待后续

第 N+2 次：
输入里只剩 [4] + 新消息
```

这种情况下 `[3]` 不是丢了，而是已经被消费成 cell。

### 可能性二：tail 映射过于依赖 tail 长度

当前 EverOS 保存 tail 的逻辑在：

```text
src/everos/service/_boundary.py
```

核心逻辑是：

```python
def _slice_tail(
    merged: list[CanonicalMessage],
    tail: list[ConversationItem],
) -> list[CanonicalMessage]:
    n = len(tail)
    if n == 0:
        return []
    return merged[-n:]
```

也就是说，EverOS 没有按 message id 精确匹配 tail，而是相信 everalgo 返回的 `tail` 一定是 `merged` 最后的连续 N 条，然后直接取：

```text
merged[-len(tail):]
```

如果 everalgo 返回的 `tail` 只有 1 条，EverOS 就只保留最后一条，也就是 `[4]`。

这会导致：

```text
[3] 和 [4] 明明是一组
但 everalgo / wrapper 认为 tail_count=1
EverOS 于是只保留 merged[-1] = [4]
[3] 被当成已经消费过的 cell 内容
```

所以排查时不能只看模型的 `boundaries`，还要看最终解析后的：

```text
cells
tail
tail_count
```

## 为什么一轮一轮 `/add` 不等于一轮一轮生成 episode

即使脚本是一轮一轮调用 `/add`，也不代表每一轮都会生成一个 episode。

原因是 `/add` 会先进入 boundary 流式切分：

```text
当前请求 messages
   ↓
和 buffer 合并
   ↓
boundary 判断是否形成完整 MemCell
```

如果 boundary 认为还需要等待后续上下文，就会把消息留在 `unprocessed_buffer`。

因此，可能出现：

```text
第 1 轮 add：只进 buffer，不生成 episode
第 2 轮 add：buffer + 新消息一起生成 episode
第 3 轮 add：部分生成 episode，部分继续留作 tail
```

这就是为什么一轮一轮 post，不一定得到一轮一轮 episode。

## 如何确认某条消息到底去哪了

### 1. 看 boundary 日志

当前已增加两类日志：

```text
boundary_detection_model_output
episode_extract_model_output
```

重点看：

```text
boundary_detection_model_output
```

里面会有：

```json
{
  "cell_count": 2,
  "tail_count": 1
}
```

如果输入是 `[1][2][3][4]`，但日志显示：

```json
"tail_count": 1
```

就说明只有最后一条消息被保留为 tail。

### 2. 查 unprocessed buffer

可以通过 `/search` 带 session filter 查看当前未处理消息：

```bash
curl --location 'http://127.0.0.1:8000/api/v1/memory/search' \
  --header 'Content-Type: application/json' \
  --data '{
    "user_id": "customer_sunshuai_001",
    "app_id": "insurance",
    "project_id": "renew",
    "query": "测试",
    "method": "hybrid",
    "top_k": 1,
    "filters": {
      "session_id": "keyboard_memory_sunshuai_20260630_xiaomei_customer"
    }
  }'
```

看返回里的：

```json
"unprocessed_messages": [...]
```

如果 `[3]` 不在 buffer，说明它已经被 boundary 消费，或者发生了异常。

### 3. 在 markdown 中搜消息内容

例如：

```bash
rg "小孩重疾险|现阶段保费不能太高|以后长大" \
  ~/.everos/insurance/renew/users/customer_sunshuai_001
```

如果搜得到，说明消息已经落成记忆。

如果 buffer 里没有，markdown 里也没有，才需要进一步排查是否存在消息丢失。

## 当前需要重点观察的日志

现在排查 boundary 粒度问题时，最有价值的是：

```text
boundary_detection_model_output
```

但目前它主要打印：

```text
result
cell_count
tail_count
```

如果要更清楚地确认 `[3]` 去了哪里，建议进一步增强日志，打印每个 cell 和 tail 的 message id / content 摘要。

理想日志结构类似：

```json
{
  "cells": [
    {
      "message_ids": ["msg_1", "msg_2"],
      "preview": ["全家方案优先级", "转发给家人的版本"]
    },
    {
      "message_ids": ["msg_3"],
      "preview": ["小孩重疾险是不是一定要买终身"]
    }
  ],
  "tail": {
    "message_ids": ["msg_4"],
    "preview": ["可以接受先做低配版"]
  }
}
```

这样就能直接判断：

```text
[3] 是被消费成 cell
还是被错误丢掉
还是仍然在 tail 中
```

## 对保险家庭成员场景的建议

如果目标是按家庭成员切 episode，应优先约束 boundary prompt。

推荐原则：

```text
儿子 / 女儿 / 小孩 -> 单独 episode
父亲 / 母亲 / 爸妈 / 老人 -> 单独 episode
对象 / 配偶 / 妻子 / 丈夫 -> 单独 episode
本人健康状况 -> 单独 episode
全家方案 / 优先级 / 首笔支出 / 后续补购 -> 单独 episode
```

对 prompt 来说，建议把“优先切分”改成更硬的规则：

```text
当消息从“孩子/儿子/女儿”切换到“父母/爸妈/爸爸/妈妈”时，必须在切换前一条消息后设置 boundary。
当消息从具体家庭成员切换到“全家方案/优先级/预算节奏”时，必须切分。
当同一家庭成员的连续追问出现时，不要拆成 cell + tail。
```

但也要注意：

```text
boundary prompt 控制切块
episode extract prompt 控制表达
search 召回质量还受 atomic fact、tokenizer、embedding、rerank 影响
```

因此如果搜索问题是：

```text
孙帅妈妈有什么病
```

而事实写的是：

```text
孙帅的母亲患有糖尿病
```

还需要考虑：

```text
妈妈 -> 母亲
有什么病 -> 患有什么疾病 / 健康状况 / 慢性病
```

这属于 query rewrite / synonym expansion，不是 boundary 单独能解决的问题。
