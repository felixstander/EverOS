# Memory Search 召回方式说明

本文整理 `POST /api/v1/memory/search` 的几种召回方式，以及一条 query 从请求进入系统后，如何匹配到最终记忆。

适用代码位置：

- API 入口：`src/everos/entrypoints/api/routes/search.py`
- 搜索编排：`src/everos/memory/search/manager.py`
- user episode hierarchy：`src/everos/memory/search/hierarchy.py`
- episode recaller：`src/everos/memory/search/recall/episode.py`
- atomic fact recaller：`src/everos/memory/search/recall/atomic_fact.py`
- agentic episode search：`src/everos/memory/search/agentic.py`
- agentic agent search：`src/everos/memory/search/agentic_agent.py`

## 一、请求先分两类 owner

`/search` 要求 `user_id` 和 `agent_id` 二选一。

```json
{
  "user_id": "customer_sunshuai_001",
  "app_id": "insurance",
  "project_id": "renew",
  "query": "孙帅妈妈有什么疾病",
  "method": "hybrid"
}
```

如果传 `user_id`，搜索 user memory：

- `episodes`
- `profiles`，仅 `include_profile=true` 时返回
- `unprocessed_messages`，仅按 session filter 查询

如果传 `agent_id`，搜索 agent memory：

- `agent_cases`
- `agent_skills`
- `unprocessed_messages`

所有搜索都会先编译 LanceDB `where` 条件，锁定：

```text
owner_id
owner_type
app_id
project_id
filters
```

因此搜索不会跨用户、跨 app、跨 project。

## 二、method 总览

| method | 核心含义 | 是否需要 embedding | 是否需要 reranker | 是否需要 LLM | 适合场景 |
|---|---|---:|---:|---:|---|
| `keyword` | 只走 BM25 关键词匹配 | 否 | 否 | 否 | 精确词、编号、金额、明确术语 |
| `vector` | 只走向量语义召回 | 是 | 否 | 否 | 问法和记忆措辞不一致，但语义接近 |
| `hybrid` | BM25 + vector + 融合 | 是 | user episode 不需要；agent skill 默认需要 | 仅 agent hybrid 且 `enable_llm_rerank=true` 时需要 | 默认推荐，兼顾关键词和语义 |
| `agentic` | 多轮检索、rerank、LLM 判断与 query 改写 | 是 | 是 | 是 | 高成本高质量搜索，适合复杂问题 |

## 三、`keyword`

`keyword` 是纯关键词召回。

对 user episode 来说，它查的是 LanceDB `episode` 表里的：

```text
episode_tokens
```

`episode_tokens` 来自 episode 的 `Content` 正文分词。

注意：`subject` 和 `summary` 不参与 episode 的 BM25 搜索。

流程：

```text
query
-> tokenizer 分词
-> 构造 OR-mode BM25 query
-> LanceDB nearest_to_text
-> 返回 episode candidates
```

优点：

- 不需要 embedding 模型。
- 对精确词强，比如产品名、金额、病名、订单号。

缺点：

- 同义词不一定匹配，比如 `妈妈` 和 `母亲`、`疾病` 和 `糖尿病`。
- query 中的泛词可能带偏结果。

## 四、`vector`

`vector` 是纯向量语义召回。

对 user episode 来说，它匹配的是：

```text
embed(query)
vs
embed(episode Content)
```

episode 的向量是在 cascade 写入 LanceDB 时生成的：

```python
text = Content
vector = embed(text)
```

也就是说：

- `episode` / `Content`：参与 dense vector
- `episode` / `Content`：参与 BM25 token
- `summary`：只用于展示，不参与 episode dense
- `subject`：只用于展示，不参与 episode dense

流程：

```text
query
-> embedding 模型生成 query_vector
-> LanceDB episode vector ANN
-> 返回语义相似的 episodes
```

优点：

- 对语义近似的问法更稳定。
- 当 episode 正文里包含完整语义时，通常很直接。

缺点：

- 对具体词、数字、实体可能不如 BM25 稳。
- 长 episode 的单个向量可能被多主题内容稀释。

示例：

```text
query: 孙帅妈妈有什么疾病
episode Content: 孙帅的母亲患有糖尿病，空腹血糖约为7点多。
```

即使 `妈妈` 和 `母亲` 字面不同，vector 也可能召回正确 episode。

## 五、user memory 的 `hybrid`

对 `user_id + method=hybrid`，当前路径是 episode hierarchy。

整体流程：

```text
query
-> embed(query) 一次，得到 query_vector
-> Layer 1: episode BM25 + episode vector
-> Layer 2: atomic_fact vector MaxSim，反推 episode
-> Layer 3: Layer 1 和 Layer 2 再 RRF 融合
-> Layer 4: 对入围 episodes 下的 atomic facts 做向量排序和 fact eviction
-> 返回 episodes，部分 episode 可能带 atomic_facts
```

### Layer 1：episode 级 RRF

并行做两路召回：

```text
episode sparse: query -> episode_tokens BM25
episode dense:  query_vector -> episode vector ANN
```

然后用 RRF 融合。

RRF 只看排名，不直接比较 BM25 分数和向量分数。

公式：

```text
score = Σ 1 / (k + rank_i)
```

默认 `k=60`。

如果某个 episode 在 sparse 和 dense 两路里都排名靠前，它会更占优势。

### Layer 2：atomic_fact dense MaxSim

Layer 2 的目标不是直接返回 atomic fact，而是通过 atomic fact 找到更相关的父 episode。

当前逻辑：

```text
query_vector
-> 在当前 owner/app/project 范围内查 atomic_fact vector ANN
-> 默认取 200 条 atomic fact candidates
-> 根据 atomic_fact.parent_id 反查 episode.entry_id
-> 得到 fact-parent episodes
```

这里不是只查 Layer 1 召回到的 episode 的 facts，而是在当前用户空间内查 atomic fact 表。

注意：当前 user hybrid 的 Layer 2 是 atomic_fact dense，不是 atomic_fact BM25。

### Layer 3：再次 RRF

把两组 episode 结果融合：

```text
Layer 1: episode sparse+dense 融合结果
Layer 2: atomic_fact dense 反推出来的 episode 结果
```

再做一次 RRF，然后截取 `top_k`。

作用：

- episode 整体相关可以进来。
- 长 episode 中某个 atomic fact 特别相关，也可以把父 episode 拉进来。

### Layer 4：fact eviction

Layer 4 只处理 Layer 3 已经入围的 episodes。

流程：

```text
入围 episodes
-> 收集每个 episode 的 entry_id / parent_id
-> 在这些 parent_id 范围内查 atomic_fact
-> 用 query_vector 对这些 facts 做向量排序
-> 如果 best fact 比 parent episode 更相关，就把 fact 挂到返回结果里
```

如果 fact 赢了，返回结果里会看到：

```json
"atomic_facts": [
  {
    "content": "孙帅的母亲患有糖尿病，空腹血糖约为7点多。",
    "score": 0.79
  }
]
```

如果 fact 没赢：

```json
"atomic_facts": []
```

Layer 4 不会让完全没入围 Layer 3 的 episode 新出现。它只是在入围 episode 里决定是否展示更细的 atomic fact。

### user hybrid 的调用成本

对一次 user hybrid 查询：

```text
embedding 计算：1 次
episode BM25：1 次
episode vector ANN：1 次
atomic_fact vector ANN：1 次，Layer 2
episode fetch by entry_id：1 次，Layer 2 parent fetch
atomic_fact vector ANN with parent filter：1 次，Layer 4
```

所以它比 `vector` 更重。

## 六、agent memory 的 `hybrid`

如果传 `agent_id`，`hybrid` 不走 user episode hierarchy，而是分别查：

```text
agent_case
agent_skill
```

### agent_case

`agent_case` 走 sparse + dense，然后用 everalgo rank 融合。

BM25 字段：

```text
task_intent_tokens
approach_tokens
```

Dense 字段：

```text
agent_case vector
```

### agent_skill

`agent_skill` 走自定义 skill hybrid：

```text
sparse + dense
-> RRF
-> cross-encoder rerank
-> 可选验证
```

所以 `agent_id + hybrid` 默认需要 rerank provider，除非启用 `enable_llm_rerank=true` 走 LLM lane。

## 七、`agentic`

`agentic` 是更重的检索方式，当前要求：

```text
embedding provider
rerank provider
LLM client
```

缺任何一个都会报错。

### user episode agentic

对 user episode，agentic 大致是：

```text
query
-> atomic_fact dense MaxSim
-> atomic_fact sparse MaxSim
-> dense+sparse hybrid RRF
-> cluster scoped retrieval
-> cross-encoder rerank
-> LLM sufficiency check
-> 如果不足，LLM 生成 multi-query
-> round2 再检索
-> 融合最终结果
```

它会用：

- atomic fact dense
- atomic fact sparse
- cluster
- cross-encoder reranker
- LLM query refinement

适合复杂问题，但延迟和成本更高。

### agent case / skill agentic

对 agent memory，agentic 简化一些：

```text
query
-> case/skill dense recall
-> case/skill sparse recall
-> hybrid RRF
-> cross-encoder rerank
-> LLM sufficiency check
-> 可能生成 multi-query 再查
-> 返回结果
```

它不走 user episode 的 cluster + atomic_fact MaxSim。

## 八、为什么有时 `vector` 比 `hybrid` 更准

例如：

```text
query: 孙帅妈妈有什么疾病
正确事实: 孙帅的母亲患有糖尿病，空腹血糖约为7点多。
```

`vector` 可能直接命中正确 episode，因为：

```text
embed("孙帅妈妈有什么疾病")
vs
embed("孙帅的母亲患有糖尿病...")
```

语义很接近。

但 `hybrid` 可能被带偏，因为：

1. BM25 不知道 `妈妈 == 母亲`。
2. BM25 不知道 `疾病 == 糖尿病`。
3. query 里的泛词 `疾病` 可能命中其他 episode，例如“孙帅对轻微疾病并不担心”。
4. hybrid 的 RRF 看排名，不会让 vector 高分结果天然保底第一。
5. Layer 4 的 atomic fact 展示依赖 fact vector 相似度，不是问答级判断。

因此某些“亲属称谓 + 疾病询问”的场景，`vector` 可能比当前 `hybrid` 更稳定。

## 九、使用建议

| 查询类型 | 推荐 method | 原因 |
|---|---|---|
| 精确编号、金额、产品名、明确疾病名 | `keyword` 或 `hybrid` | BM25 对精确词强 |
| 问法和记忆措辞不同，但语义接近 | `vector` | 避免同义词不匹配 |
| 普通用户记忆检索 | `hybrid` | 覆盖率较好，默认选择 |
| 长 episode 中查具体细节 | `hybrid` | atomic_fact dense 可把父 episode 拉上来 |
| 复杂、多跳、需要 query 改写的问题 | `agentic` | rerank + LLM multi-query 更强 |
| 低延迟、低成本线上链路 | `keyword` / `vector` / `hybrid` | 不触发 LLM agentic loop |

## 十、快速对比

| 方法 | 查什么表 | 是否查 atomic_fact | 是否返回 atomic_facts | 主要风险 |
|---|---|---:|---:|---|
| `keyword` user | `episode` | 否 | 否 | 同义词不匹配 |
| `vector` user | `episode` | 默认否 | 否 | 长文本向量被稀释 |
| `hybrid` user | `episode` + `atomic_fact` | 是，dense | 可能 | RRF / fact dense 可能被泛语义带偏 |
| `agentic` user | `atomic_fact` + `episode` + cluster | 是，dense + sparse | 返回 episodes | 成本高、依赖 LLM/rerank |
| `hybrid` agent | `agent_case` + `agent_skill` | 否 | 否 | skill 路径依赖 reranker |
| `agentic` agent | `agent_case` 或 `agent_skill` | 否 | 否 | 成本高、依赖 LLM/rerank |

## 十一、结论

当前 `/search` 不是一个单一搜索算法，而是按 owner 和 method 分成多条路径：

```text
user + keyword -> episode BM25
user + vector  -> episode vector
user + hybrid  -> episode BM25/vector + atomic_fact dense hierarchy
user + agentic -> atomic_fact MaxSim + cluster + rerank + LLM

agent + keyword/vector/hybrid/agentic -> agent_case / agent_skill 各自路径
```

如果排查召回问题，建议先分别跑：

```text
method=keyword
method=vector
method=hybrid
```

看是哪一路把结果带偏。若 `vector` 能召回而 `hybrid` 不能，通常说明 episode dense 本身没问题，问题更可能出在 BM25/RRF/atomic_fact hierarchy 的融合排序上。
