# EverOS 中 Reranker 模型的使用方式

> 基于 EverOS 源码整理，说明 reranker 在搜索流程中的位置、触发条件与配置方法。

---

## 一、Reranker 在 EverOS 中的定位

EverOS 的搜索流程大致分为两个阶段：

1. **Recall（召回）**：从 LanceDB 中通过 BM25 / 向量 ANN / 标量过滤快速取回候选。
2. **Rerank（重排）**：用更精确的 cross-encoder 或 LLM 对候选重新打分排序。

Reranker 属于第二阶段，用于在召回池里挑出真正相关的 top-K。

源码定位：`src/everos/memory/search/__init__.py` 注释
> "All fusion / rerank / agentic algorithms are owned here."

---

## 二、Reranker 在哪些地方被用到

### 2.1 搜索方法层面的使用

| 搜索方法 | 是否用 reranker | 说明 |
|---------|---------------|------|
| `KEYWORD` | ❌ 不用 | 纯 BM25，无向量无重排 |
| `VECTOR` | ❌ 不用 | 纯向量 ANN，无重排 |
| `HYBRID` + `user_id` | ❌ 不用 reranker | episode 层级路径自带 fact eviction |
| `HYBRID` + `agent_id` + `enable_llm_rerank=false` | ✅ **必须用 cross-encoder reranker** | agent_case / agent_skill 走 fusion → rerank |
| `HYBRID` + `agent_id` + `enable_llm_rerank=true` | ❌ 不用 reranker | 用 LLM 做 Phase-5 rerank |
| `AGENTIC` | ✅ **必须用 cross-encoder reranker** | 内部有独立的 cross-encoder rerank 循环 |

源码定位：`src/everos/memory/search/manager.py` 第 14–18 行：

```python
"""HYBRID defaults to no LLM rerank — the response comes back
straight after the four-layer hierarchy pipeline (RRF → MaxSim →
RRF merge → single-pass fact eviction). enable_llm_rerank is
ignored for the hierarchy path. AGENTIC keeps its own
internal cross-encoder rerank loop; the flag is ignored there.
"""
```

---

## 三、Reranker 的调用链

### 3.1 服务端组装

`src/everos/service/search.py` 第 75–95 行：

```python
def _get_reranker() -> RerankProvider | None:
    cfg = load_settings().rerank
    if not cfg.model or not cfg.base_url:
        logger.warning(
            "rerank_not_configured",
            hint="set [rerank] model / base_url to enable agentic search",
        )
        _reranker = None
    else:
        _reranker = build_rerank_provider(cfg)
        logger.info("search_rerank_built", model=cfg.model, provider=cfg.provider)
    _rerank_resolved = True
    return _reranker
```

然后注入 `SearchManager`：

```python
_manager = SearchManager(
    ...,
    embedding=_get_embedding(),
    reranker=_get_reranker(),
    llm_client=_get_llm_client(),
)
```

### 3.2 SearchManager 中的使用

`src/everos/memory/search/manager.py` 第 137–147 行：

```python
self._reranker = reranker
```

搜索时按 `owner_type` 分发：

```python
# manager.py 第 5-6 行
"""Hard partition by owner_type:
* user  → episodes (+ profiles when include_profile=true)
* agent → agent_cases + agent_skills
"""
```

---

## 四、三种具体的 reranker 使用场景

### 4.1 Agentic 搜索（必须用 reranker）

源码：`src/everos/memory/search/agentic.py`

Agentic 搜索全程依赖 reranker：

```python
rerank_fn = build_rerank_fn(
    reranker, text_field="episode", instruction=_RERANK_INSTRUCTION
)
```

流程：
1. 多路召回 episodes
2. 用 cross-encoder reranker 对召回结果重排
3. 返回 top-K

守卫代码：`manager.py` 第 671–676 行

```python
if method == SearchMethod.AGENTIC:
    if self._reranker is None:
        raise RuntimeError(
            "method='agentic' requires a rerank provider; "
            "configure [rerank] in settings"
        )
```

### 4.2 Agent 的 Hybrid 搜索（默认用 reranker）

源码：`src/everos/memory/search/skill_hybrid.py`

当 `owner_type="agent"`、`method="hybrid"`、`enable_llm_rerank=false` 时：

```python
reranked = await _cross_encoder_rerank(query, fused, reranker, top_k)
```

流程：
1. 稀疏 + 密集召回 agent_case / agent_skill
2. RRF 融合
3. cross-encoder reranker 重排
4. 截取 top_k

守卫代码：`manager.py` 第 660–669 行

```python
if (
    method == SearchMethod.HYBRID
    and req.owner_type == "agent"
    and not req.enable_llm_rerank
    and self._reranker is None
):
    raise RuntimeError(
        "owner_type='agent' with method='hybrid' requires a rerank "
        "provider (skill cross-encoder lane); configure [rerank] in "
        "settings, or set enable_llm_rerank=true to use the LLM lane"
    )
```

### 4.3 LLM Rerank（不用 reranker，用 LLM 替代）

当 `enable_llm_rerank=true` 时，走 LLM Phase-5 rerank：

`manager.py` 第 698–703 行：

```python
def _effective_llm_rerank(req: SearchRequest) -> bool:
    return req.method == SearchMethod.HYBRID and req.enable_llm_rerank
```

这种场景下不需要配置 `[rerank]`，但需要配置 `[llm]`。

---

## 五、Reranker 的 Provider 实现

EverOS 内置两种 reranker provider：

### 5.1 DeepInfra Provider

源码：`src/everos/component/rerank/deepinfra_provider.py`

调用方式：

```python
POST {base_url}/{model}
Authorization: Bearer {api_key}
Content-Type: application/json

{
    "queries": ["<query>"],
    "documents": ["<doc 1>", "<doc 2>", ...]
}
```

适用于 DeepInfra 推理 API，内部对 Qwen3-Reranker 做了 prompt 模板适配。

### 5.2 vLLM Provider

源码：`src/everos/component/rerank/vllm_provider.py`

调用方式：

```python
POST {base_url}/rerank
Authorization: Bearer {api_key}  # 可选
Content-Type: application/json

{
    "model": "<model>",
    "query": "<query>",
    "documents": ["<doc 1>", "<doc 2>", ...]
}
```

适用于自托管 vLLM 或 OpenAI-compatible rerank 服务。

---

## 六、如何配置 Reranker

在 `.env` 或 `~/.everos/config.toml` 中：

### DeepInfra 示例

```bash
EVEROS_RERANK__PROVIDER=deepinfra
EVEROS_RERANK__MODEL=Qwen/Qwen3-Reranker-4B
EVEROS_RERANK__API_KEY=your_key
EVEROS_RERANK__BASE_URL=https://api.deepinfra.com/v1/inference
```

### vLLM 自托管示例

```bash
EVEROS_RERANK__PROVIDER=vllm
EVEROS_RERANK__MODEL=Qwen/Qwen3-Reranker-4B
EVEROS_RERANK__API_KEY=your_key_or_empty
EVEROS_RERANK__BASE_URL=http://localhost:8000/v1
```

---

## 七、触发 Reranker 的 API 示例

### 7.1 Agentic 搜索（必须配 reranker）

```bash
curl -X POST http://127.0.0.1:8000/api/v1/memory/search \
  -H 'Content-Type: application/json' \
  -d '{
    "agent_id": "auto_renewal_agent",
    "query": "2020 Model 3 未出险 续保报价",
    "method": "agentic",
    "top_k": 5
  }'
```

未配置 reranker 时返回：

```json
{"detail": "method='agentic' requires a rerank provider; configure [rerank] in settings"}
```

### 7.2 Agent 的 Hybrid 搜索（默认用 reranker）

```bash
curl -X POST http://127.0.0.1:8000/api/v1/memory/search \
  -H 'Content-Type: application/json' \
  -d '{
    "agent_id": "auto_renewal_agent",
    "query": "报价 优惠",
    "method": "hybrid",
    "top_k": 5
  }'
```

未配置 reranker 时返回：

```json
{"detail": "owner_type='agent' with method='hybrid' requires a rerank provider (skill cross-encoder lane)"}
```

### 7.3 用 LLM rerank 绕过 reranker

```bash
curl -X POST http://127.0.0.1:8000/api/v1/memory/search \
  -H 'Content-Type: application/json' \
  -d '{
    "agent_id": "auto_renewal_agent",
    "query": "报价 优惠",
    "method": "hybrid",
    "enable_llm_rerank": true,
    "top_k": 5
  }'
```

---

## 八、User Memory 搜索为什么不用 Reranker

当 `owner_type="user"` 时，HYBRID 默认走 episode 层级路径：

```
RRF → MaxSim → RRF merge → single-pass fact eviction
```

这条路径在 episode → atomic_fact 层级已经做了相关性过滤，所以不再引入 reranker。

源码入口：`manager.py` 第 290–305 行：

```python
if fusion_mode == "hierarchy":
    return await hierarchy_retrieve_episodes(
        req.query,
        sparse=sparse,
        dense=dense,
        query_vector=query_vector,
        fact_recaller=self._fact,
        episode_recaller=self._ep,
        where=where,
        top_k=top_k,
    )
```

下面拆解这四层分别做了什么。

### 8.1 Layer 1：RRF 融合 episode 候选

输入：
- `sparse`：BM25 召回的 episode 候选
- `dense`：向量 ANN 召回的 episode 候选

操作：`everalgo.rank.fusion.rrf(sparse, dense)`

RRF（Reciprocal Rank Fusion）公式：

```
score = Σ 1 / (k + rank_i)
```

其中 `k` 通常取 60。一个 episode 在两条路上的排名越靠前，融合分越高。

作用：把 keyword 和 semantic 两路召回结果合并成一个统一的 episode 候选池。

源码：`src/everos/memory/search/hierarchy.py` 第 73–74 行。

### 8.2 Layer 2：MaxSim 原子事实重打分

问题：
- 长 episode 的 mean-pooled 向量可能稀释某个具体话题的语义信号。
- 用户 query 真正匹配的是 episode 里的一句话或一个事实，而不是整段对话。

解决：
- 用 query vector 到 `atomic_fact` 表做一次 ANN 召回。
- 每个 atomic_fact 都有 `parent_id` 指向其所属 episode 的 `memcell_id`。
- 对每个 episode，取与其相关的最高 atomic_fact 得分，作为该 episode 的新分数。

```
episode_score = max(fact_score for fact in facts_of_this_episode)
```

默认召回 200 个 atomic facts（`fact_child_candidates=200`），然后 max-pool。

源码：`src/everos/memory/search/hierarchy.py` 第 175–221 行。

### 8.3 Layer 3：RRF 再次融合

输入：
- Layer 1 的 episode RRF 结果
- Layer 2 的 MaxSim 结果

操作：再次 `rrf(layer1, layer2)`，然后截取 `top_k`。

作用：
- 让 "BM25 + ANN" 和 "细粒度事实匹配" 两条路径互相补充。
- 避免单一召回路径漏掉关键 episode。

源码：`src/everos/memory/search/hierarchy.py` 第 87 行。

### 8.4 Layer 4：single-pass fact eviction（事实驱逐/替换）

核心思想：

> 如果一个 atomic fact 比它所属的 episode 更相关，就返回这个 fact，而不是整个 episode。

流程：

1. 对 Layer 3 的每个 episode 候选，预拉取它的 atomic facts（`per_episode=max(top_k * 2, 20)`）。
2. 比较 `best_fact.score` 与 `episode.score`：
   - 如果 `best_fact.score > episode.score`：返回该 fact，标记 `item_type='atomic_fact'`，并记录其 `parent_episode_id`
   - 否则：返回 episode，标记 `item_type='episode'`

源码：`src/everos/memory/search/hierarchy.py` 第 93–110 行、第 113–169 行。

示例：

假设 query 是 **"去年我的车险出过险吗"**，系统召回了一个 2024 年 8 月的 episode，分数 0.72。该 episode 里有一个 atomic_fact 是 **"2024-08-15 用户报告左前保险杠刮擦，已报案理赔"**，分数 0.91。

因为 `0.91 > 0.72`，eviction 阶段会返回这个 atomic_fact，而不是整个 episode。

### 8.5 为什么这条路径不用 reranker

| 能力 | 层级路径是否具备 |
|-----|----------------|
| 多路融合 | ✅ Layer 1 RRF |
| 细粒度语义 | ✅ Layer 2 MaxSim |
| 去重互补 | ✅ Layer 3 RRF |
| 精确到事实 | ✅ Layer 4 eviction |
| 跨 encoder 精排 | ❌ 不需要，因为已经在 atomic_fact 级别做了 ANN 匹配 |

这条路径本质上用 ** episodic hierarchy + atomic_fact ANN** 替代了 cross-encoder reranker。atomic_fact 是预先提取好的、短而聚焦的语义单元，它的 embedding 匹配已经比整段 episode 更精确。

---

## 九、总结

| 场景 | Reranker 是否必需 | 配置 |
|-----|-----------------|------|
| 搜 user memory | ❌ 不用 | 无需 `[rerank]` |
| 搜 agent memory + hybrid（默认） | ✅ 必需 | 必须配 `[rerank]` |
| 搜 agent memory + hybrid + `enable_llm_rerank=true` | ❌ 用 LLM 代替 | 配 `[llm]` 即可 |
| 搜 agent memory + agentic | ✅ 必需 | 必须配 `[rerank]` |

Reranker 在 EverOS 中主要用于 **Agent Memory 的精确检索**，帮助 Agent 从大量 cases / skills 中找到最相关的那几个。

---

## 十、源码索引

| 主题 | 文件 |
|---|---|
| Reranker provider 协议 | `src/everos/component/rerank/protocol.py` |
| DeepInfra reranker | `src/everos/component/rerank/deepinfra_provider.py` |
| vLLM reranker | `src/everos/component/rerank/vllm_provider.py` |
| Reranker factory | `src/everos/component/rerank/factory.py` |
| 搜索服务组装 reranker | `src/everos/service/search.py` |
| 搜索方法分发与守卫 | `src/everos/memory/search/manager.py` |
| Agentic rerank 实现 | `src/everos/memory/search/agentic.py` |
| Agentic agent rerank | `src/everos/memory/search/agentic_agent.py` |
| Skill hybrid rerank | `src/everos/memory/search/skill_hybrid.py` |
| Rerank fn factory | `src/everos/memory/search/callbacks.py` |
| Search DTO | `src/everos/memory/search/dto.py` |
