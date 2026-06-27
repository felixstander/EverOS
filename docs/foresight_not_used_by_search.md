# EverOS 中 Foresight 的当前状态：被抽取但未被 Search 使用

> 基于 EverOS 源码整理，说明 foresight 从提取到索引的完整流程，以及 `/search` 为什么目前没有消费它。

---

## 一、Foresight 是什么

Foresight 是 EverOS 中的**预测性记忆**（predictive memory）。

它表示从对话中推导出的、对用户**未来需求或行为**的预测，例如：

- "用户下周可能要续保车险"
- "用户可能在 3 天内需要发票"
- "用户月底可能要查询理赔进度"

每条 foresight 包含：

| 字段 | 含义 |
|-----|------|
| `foresight` | 预测文本本身 |
| `evidence` | 支持该预测的证据摘录 |
| `start_time` / `end_time` | 预测时间窗口 |
| `duration_days` | 持续天数 |
| `owner_id` | 所属用户 ID |
| `parent_id` | 来源 memcell ID |

存储位置（隐藏目录）：

```
~/.everos/<app>/<project>/users/<user_id>/.foresights/foresight-<YYYY-MM-DD>.md
```

---

## 二、Foresight 的生命周期

### 2.1 提取阶段

源码：`src/everos/memory/strategies/extract_foresight.py`

- 这是一个 OME（Offline Memory Engine）离线策略
- 触发事件：`UserPipelineStarted`
- 当 user memory pipeline 启动时，OME 异步执行 `extract_foresight`
- 对每个 `role=user` 的 sender，调用：

```python
algo_foresights = await extractor.aextract(memcell, sender_id=sid)
```

- 将算法返回的 foresight 转换为领域对象 `Foresight`

流程：

```
/add → user_memory pipeline → UserPipelineStarted 事件
                              ↓
                    OME: extract_foresight 策略
                              ↓
                    ForesightExtractor.aextract()
                              ↓
                    生成 Foresight 领域对象
```

### 2.2 Markdown 写入阶段

源码：`src/everos/infra/persistence/markdown/writers/foresight_writer.py`

- 使用 `ForesightWriter`，继承 `BaseDailyWriter`
- 按日期分文件：`foresight-<YYYY-MM-DD>.md`
- 每个条目包含 inline 元数据和 sections：

```markdown
## fs_20260614_0001

- owner_id: user_001
- session_id: session_abc
- timestamp: 2026-06-14T10:00:00+08:00
- parent_type: memcell
- parent_id: mc_xxx
- start_time: 2026-06-20T00:00:00+08:00
- end_time: 2026-06-27T00:00:00+08:00
- duration_days: 7

### Foresight

用户可能在下周联系续保车险。

### Evidence

用户在对话中提到 "我的车险 6 月底到期"。
```

### 2.3 LanceDB 索引阶段

源码：
- `src/everos/infra/persistence/lancedb/tables/foresight.py`
- `src/everos/memory/cascade/handlers/foresight.py`

文件写入后，cascade 监听器自动同步到 LanceDB 的 `foresight` 表。

`foresight` 表关键字段：

| 字段 | 说明 |
|-----|------|
| `id` | `<owner_id_>_<entry_id>` |
| `entry_id` | `fs_<YYYYMMDD>_<NNNN>` |
| `owner_id` / `owner_type` | 用户归属 |
| `session_id` | 来源会话 |
| `foresight` | 原始文本 |
| `foresight_tokens` | 用于 BM25 的分词文本 |
| `evidence` / `evidence_tokens` | 证据原文 / 分词 |
| `start_time` / `end_time` | 时间窗口 |
| `duration_days` | 持续天数 |
| `parent_type` / `parent_id` | 来源 memcell |
| `vector` | 1024 维向量，仅对 `foresight` 文本嵌入 |
| `md_path` / `content_sha256` | 来源文件与变更校验 |

BM25 索引建立在 `foresight_tokens` 和 `evidence_tokens` 两列上。

---

## 三、结论：/search 目前不查 foresight

### 3.1 SearchManager 没有 ForesightRecaller

源码：`src/everos/service/search.py:121-134`

```python
_manager = SearchManager(
    episode_recaller=EpisodeRecaller(deps),
    atomic_fact_recaller=AtomicFactRecaller(deps),
    agent_case_recaller=AgentCaseRecaller(deps),
    agent_skill_recaller=AgentSkillRecaller(deps),
    profile_recaller=ProfileRecaller(),
    embedding=_get_embedding(),
    reranker=_get_reranker(),
    llm_client=_get_llm_client(),
)
```

当前只有 5 个 recaller：

- `EpisodeRecaller`
- `AtomicFactRecaller`
- `AgentCaseRecaller`
- `AgentSkillRecaller`
- `ProfileRecaller`

**没有 `ForesightRecaller`。**

### 3.2 所有搜索方法都不涉及 foresight

源码：`src/everos/memory/search/manager.py`

| 搜索方法 | 查询对象 |
|---------|---------|
| `KEYWORD` | episode / agent_case / agent_skill |
| `VECTOR` | episode / agent_case / agent_skill |
| `HYBRID` | episode（+ atomic_fact）/ agent_case + agent_skill |
| `AGENTIC` | episode（reranker 路径） |

在 `src/everos/memory/search/` 整个目录下搜索 `foresight`：

```bash
grep -ri foresight src/everos/memory/search/
```

**没有任何匹配。**

### 3.3 响应 DTO 没有 foresight 字段

源码：`src/everos/memory/search/dto.py`

```python
class SearchData(BaseModel):
    episodes: list[SearchEpisodeItem]
    profiles: list[SearchProfileItem]
    agent_cases: list[SearchAgentCaseItem]
    agent_skills: list[SearchAgentSkillItem]
    unprocessed_messages: list[UnprocessedMessageDTO]
```

没有 `foresights` 字段，所以即使查到了也无法返回。

---

## 四、Foresight 当前到底在干嘛

```
/add
  │
  ▼
user_memory pipeline
  │
  ├── 写 episodes/*.md
  │
  └── 触发 UserPipelineStarted 事件
        │
        ▼
  OME extract_foresight 策略（异步）
        │
        ▼
  写 users/<u>/.foresights/foresight-<date>.md
        │
        ▼
  cascade 监听器
        │
        ▼
  索引到 LanceDB foresight 表
        │
        ▼
  （到这里就停了，等待被消费）
```

所以 foresight 目前的状态是：

| 能力 | 状态 |
|-----|------|
| 提取 | ✅ 已实现 |
| 写入 Markdown | ✅ 已实现 |
| 向量 + BM25 索引 | ✅ 已实现 |
| `/search` 查询 | ❌ 未实现 |
| 返回给客户端 | ❌ 未实现 |

---

## 五、为什么还没被 search 使用

从架构设计文档来看，foresight 属于 "self-evolving memory" 的一部分，是框架内部的预测性记忆。

当前 `/search` 公开的语义范围是：

- **user memory**: episodes（对话） + profiles（用户画像）
- **agent memory**: agent_cases（案例） + agent_skills（技能）

foresight 的消费场景（比如在用户搜索时推荐相关预测、在 agent 规划时参考未来需求）可能是后续 milestone 才会接入的功能。

---

## 六、如果要让 search 用上 foresight

需要修改这些部分：

### 6.1 新增 `ForesightRecaller`

文件：`src/everos/memory/search/recall/foresight.py`

实现：
- `sparse_recall(query, where, limit)` → 查 `foresight_tokens` / `evidence_tokens` 的 BM25
- `dense_recall(vector, where, limit)` → 查 `vector` 列的 ANN
- `fetch_by_parent_ids(...)` → 可选

### 6.2 扩展搜索请求 DTO

文件：`src/everos/memory/search/dto.py`

```python
class SearchRequest(BaseModel):
    ...
    include_foresight: bool = False
```

默认 `False`，避免破坏现有行为。

### 6.3 扩展响应 DTO

```python
class SearchForesightItem(BaseModel):
    id: str
    user_id: str
    app_id: str
    project_id: str
    session_id: str
    foresight: str
    evidence: str | None
    start_time: datetime | None
    end_time: datetime | None
    duration_days: int | None
    score: float

class SearchData(BaseModel):
    ...
    foresights: list[SearchForesightItem] = Field(default_factory=list)
```

### 6.4 在 SearchManager 中分发

文件：`src/everos/memory/search/manager.py`

对 `owner_type="user"` 且 `include_foresight=true` 的请求：

```python
episodes, profiles, foresights, unprocessed = await asyncio.gather(
    self._search_episodes(req, where),
    self._fetch_profile(req),
    self._search_foresights(req, where),
    self._load_unprocessed(req),
)
```

### 6.5 在 service/search.py 注入 recaller

```python
from everos.memory.search.recall import ForesightRecaller

_manager = SearchManager(
    ...
    foresight_recaller=ForesightRecaller(deps),
    ...
)
```

---

## 七、源码索引

| 主题 | 文件 |
|---|---|
| Foresight 提取策略 | `src/everos/memory/strategies/extract_foresight.py` |
| Foresight 领域模型 | `src/everos/memory/models.py` |
| Foresight Markdown 写入 | `src/everos/infra/persistence/markdown/writers/foresight_writer.py` |
| Foresight frontmatter | `src/everos/infra/persistence/markdown/mds/foresight.py` |
| LanceDB foresight 表 | `src/everos/infra/persistence/lancedb/tables/foresight.py` |
| Cascade 同步 handler | `src/everos/memory/cascade/handlers/foresight.py` |
| LanceDB foresight repo | `src/everos/infra/persistence/lancedb/repos/foresight.py` |
| 搜索服务组装 | `src/everos/service/search.py` |
| 搜索方法分发 | `src/everos/memory/search/manager.py` |
| 搜索请求/响应 DTO | `src/everos/memory/search/dto.py` |
| 已有 recallers | `src/everos/memory/search/recall/` |

---

## 八、一句话总结

> Foresight 在 EverOS 中**已经被抽取、写入 Markdown、索引到 LanceDB**，但当前版本的 `/search` 接口**还没有实现对它的查询和返回**。它目前是沉睡的预测性记忆，等待后续搜索路径接入。
