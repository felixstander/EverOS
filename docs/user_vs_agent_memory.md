# EverOS 中的 User Memory 与 Agent Memory

> 基于 EverOS 源码与文档整理，以**车险续保场景**为例说明两套记忆如何协同工作。

---

## 一、概念区分

EverOS 采用 **Dual-Track Memory（双轨记忆）**：同一轮对话/轨迹会被同时写入两条轨道，但用途、形态和读取方式不同。

| 维度 | User Memory（用户记忆） | Agent Memory（智能体记忆） |
|---|---|---|
| **Owner** | `user_id` | `agent_id` |
| **核心问题** | "这个用户是谁？他关心什么？" | "这个 Agent 遇到过什么情况？它学会了什么？" |
| **存储形态** | `episodes/`、`user.md`、`.atomic_facts/`、`.foresights/` | `.cases/`、`skills/skill_<name>/SKILL.md` |
| **写入时机** | 边界触发后立即同步写入 episode；其余由 OME 异步生成 | 仅当 `memorize.mode="agent"` 时启用，全部由 OME 异步生成 |
| **读取方式** | `search` 时 `user_id=xxx`，走 episode 层级召回 | `search` 时 `agent_id=xxx`，走 case/skill 召回 |
| **典型用途** | 个性化回复、长期用户画像、预测需求 | Agent 自我进化、技能沉淀、case-based reasoning |

源码定位：
- `docs/how-memory-works.md` 第 149–162 行
- `docs/architecture.md` 第 170–183 行
- `src/everos/memory/extract/pipeline/user_memory.py`
- `src/everos/memory/extract/pipeline/agent_memory.py`

---

## 二、各自存什么

### 2.1 User Memory 的四种内容

| 类型 | 文件 | 说明 |
|---|---|---|
| **Episode** | `users/<user_id>/episodes/episode-<date>.md` | 每日日志，记录用户当天与系统的对话/事件片段 |
| **Atomic Fact** | `users/<user_id>/.atomic_facts/atomic_fact-<date>.md` | 从 episode 抽出的原子事实（单句可检索） |
| **Foresight** | `users/<user_id>/.foresights/foresight-<date>.md` | 对用户下一步需求/行为的预测性记忆 |
| **Profile** | `users/<user_id>/user.md` | 用户画像，随时间聚合重写 |

User Memory 的回答永远是：**"关于这个用户，我们知道什么？"**

### 2.2 Agent Memory 的两种内容

| 类型 | 文件 | 说明 |
|---|---|---|
| **Agent Case** | `agents/<agent_id>/.cases/agent_case-<date>.md` | Agent 处理过的具体任务轨迹，可被复用 |
| **Agent Skill** | `agents/<agent_id>/skills/skill_<name>/SKILL.md` | 从多个 case 聚类提炼出的程序性知识 |

Agent Memory 的回答永远是：**"这个 Agent 之前怎么做过类似的事？"**

---

## 三、车险续保场景：一个活生生的例子

### 3.1 场景设定

- **用户**：张先生，车险 7 天后到期。
- **Agent**：`auto_renewal_agent`（车险续保自主规划 Agent）。
- **Agent 已沉淀的技能**：
  - `skill_quote` — 报价计算
  - `skill_negotiation` — 销售策略博弈
  - `skill_service_coupons` — 服务券推荐
  - `skill_discount_coupons` — 优惠券推荐

---

### 3.2 第一轮对话：用户初次咨询

**用户说**：
> "我的车险要到期了，帮我看看怎么续保便宜点。去年没出险，车是 2020 年的 Model 3。"

**系统调用 `/add`** 把这条消息加入 buffer。

随后 `/flush` 触发边界检测，产生一个 **MemCell**。此时：

#### User Memory 写入
- `users/zhangsan/episodes/episode-2026-06-13.md` 追加一条 entry：
  ```markdown
  <!-- entry:ep_20260613_00000001 -->
  用户张先生咨询车险续保，提到：
  - 车险 7 天后到期
  - 去年未出险
  - 车辆：2020 年 Model 3
  - 诉求：希望便宜点
  <!-- /entry:ep_20260613_00000001 -->
  ```

#### Agent Memory 写入（mode=agent 时）
- OME 异步生成：
  - `agents/auto_renewal_agent/.cases/agent_case-2026-06-13.md`：一次"报价咨询" case。

---

### 3.3 Agent 检索自身记忆做决策

Agent 收到任务后，通过 `/search` 查自己的 memory：

```json
{
  "agent_id": "auto_renewal_agent",
  "query": "2020 Model 3 未出险 续保报价",
  "method": "agentic",
  "top_k": 5
}
```

SearchManager 会同时召回：
- **agent_case**：过去处理过的类似报价请求
- **agent_skill**：`skill_quote`、`skill_negotiation` 等

源码定位：`src/everos/memory/search/manager.py` 第 5–6 行：
> `user` → `episodes` (+ `profiles` when `include_profile=true`)  
> `agent` → `agent_cases` + `agent_skills`

---

### 3.4 Agent 同时读取 User Memory 做个性化

Agent 也发现需要了解"张先生是谁"，于是再发一次 search：

```json
{
  "user_id": "zhangsan",
  "query": "车险预算 车型 出险记录",
  "method": "hybrid",
  "top_k": 5
}
```

SearchManager 召回：
- `users/zhangsan/episodes/episode-2026-06-13.md`
- 如果 OME 已经运行完，还会命中 `.atomic_facts/` 和 `user.md`

于是 Agent 知道：
- 张先生去年没出险 → 可享无赔优待
- 车型 2020 Model 3 → 报价模型直接匹配
- 他希望便宜 → 优先推荐优惠券/服务券组合

---

### 3.5 Agent 调用 Skill 生成回复

Agent 结合自身 memory 和 user memory，调用：

| Skill | 作用 | 输出 |
|---|---|---|
| `skill_quote` | 根据车型、出险记录算保费 | "交强险 950 + 商业险 3,200 = 4,150 元" |
| `skill_discount_coupons` | 匹配可用优惠券 | "本月续保可减 200 元" |
| `skill_service_coupons` | 匹配服务券 | "赠送 1 次保养 + 1 次洗车" |
| `skill_negotiation` | 销售策略博弈 | "如果用户嫌贵，先强调服务券价值，再提分期" |

Agent 最终回复：
> "张先生，按您 2020 年 Model 3、去年未出险计算，今年保费 4,150 元。用本月续保券可减 200，再送一次保养和洗车。您看是按这个方案出单，还是想再看看第三者保额调低一档？"

---

### 3.6 对话继续：新的 case 和 skill 进化

**用户回复**：
> "第三者调低到 100 万吧，再对比一下平安和人保。"

新的 MemCell 产生后：

#### User Memory
- `episode-2026-06-13.md` 追加第二条 entry：
  - 用户希望三者险降至 100 万
  - 希望对比平安、人保

#### Agent Memory
- 新的 `agent_case` 被写入："用户要求对比多家保险公司并下调三者险"
- OME 的 `trigger_skill_clustering` 发现这个 case 和之前多个"比价+调整保额"的 case 相似，于是更新或新建 skill：
  - `agents/auto_renewal_agent/skills/skill_compare_insurers/SKILL.md`

这个 skill 以后会被直接调用，无需重新从 case 推理。

源码定位：
- `src/everos/memory/strategies/extract_agent_case.py`
- `src/everos/memory/strategies/trigger_skill_clustering.py`
- `src/everos/memory/strategies/extract_agent_skill.py`

---

## 四、源码层面的对应关系

### 4.1 写入路径

```
POST /add  →  service.memorize.memorize()
                ↓
         service._boundary.prepare_cells()
                ↓
    ┌─────────────────────────┬─────────────────────────┐
    ▼                         ▼                         
 UserMemoryPipeline      AgentMemoryPipeline (mode=agent)
    ↓                         ↓
 EpisodeWriter         emit AgentPipelineStarted
    ↓                         ↓
 episode.md            OME → extract_agent_case
                       OME → trigger_skill_clustering
                       OME → extract_agent_skill
```

### 4.2 读取路径

`src/everos/memory/search/manager.py` 第 5–6 行：

```python
"""Hard partition by owner_type:
* user  → episodes (+ profiles when include_profile=true)
* agent → agent_cases + agent_skills
"""
```

`src/everos/service/search.py` 第 131–133 行：

```python
embedding=_get_embedding(),
reranker=_get_reranker(),
llm_client=_get_llm_client(),
```

搜索时按 `owner_type` 决定查哪张表，但 embedding/rerank/llm 客户端是共享的。

---

## 五、关键结论

1. **User Memory 是"人记住的事"**：围绕用户画像、历史对话、原子事实，支撑个性化。
2. **Agent Memory 是"Agent 学会的能"**：围绕 case 和 skill，支撑 Agent 自我进化与复用。
3. **两者不是替代关系，是协同关系**：
   - Agent 做决策时，既要用自己的 skill/case，也要读用户的 profile/episode。
   - 车险续保 Agent 能否给出好方案，取决于它有没有学会报价/博弈/券组合技能，以及是否记得这个用户的车型、预算、偏好。
4. **Agent Memory 默认不启用**：必须设置 `EVEROS_MEMORIZE__MODE=agent`，否则只有 User Memory pipeline 运行。

---

## 六、文件索引

| 主题 | 文件 |
|---|---|
| 双轨记忆设计 | `docs/how-memory-works.md` |
| 存储布局 | `docs/storage_layout.md` |
| 架构分层 | `docs/architecture.md` |
| User Memory 写入 | `src/everos/memory/extract/pipeline/user_memory.py` |
| Agent Memory 写入 | `src/everos/memory/extract/pipeline/agent_memory.py` |
| Agent Case 抽取 | `src/everos/memory/strategies/extract_agent_case.py` |
| Agent Skill 抽取 | `src/everos/memory/strategies/extract_agent_skill.py` |
| Skill 聚类触发 | `src/everos/memory/strategies/trigger_skill_clustering.py` |
| 搜索路由 | `src/everos/memory/search/manager.py` |
| 搜索服务组装 | `src/everos/service/search.py` |
