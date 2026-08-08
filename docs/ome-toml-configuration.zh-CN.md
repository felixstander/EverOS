# OME TOML 配置说明

`~/.everos/ome.toml` 是 OME（Offline Memory Engine）的策略配置文件，用来控制后台策略是否启用、失败重试、定时触发、计数触发等。

OME 负责执行用户记忆和代理人记忆的后台任务，例如：

- 抽取 atomic facts
- 抽取 foresight
- 触发 profile clustering
- 更新 user profile
- 执行 Reflection
- 抽取 agent case
- 聚类 agent skill
- 更新 agent skill

## 一、文件位置和加载方式

默认位置：

```text
~/.everos/ome.toml
```

它由 memory root 决定，代码里对应：

```text
MemoryRoot.default().ome_config
```

server 启动后会读取该文件，并且会监听变更。

修改 `ome.toml` 后通常会在约 2 秒内热加载，不需要重启 server。

## 二、重要行为

### 1. 当前文件如果全是注释，不会覆盖默认值

如果配置像这样：

```toml
# [strategies.extract_atomic_facts]
# enabled = true
```

那么它不会生效，只是模板说明。

实际生效的是代码里 `@offline_strategy(...)` 声明的默认值。

只有取消注释并写出配置，才会覆盖默认值：

```toml
[strategies.extract_atomic_facts]
enabled = false
```

### 2. 配置是 partial override

只需要写要覆盖的字段。

例如：

```toml
[strategies.reflect_episodes]
enabled = true
```

这里只覆盖 `enabled`，cron、max_retries 等继续使用代码默认值。

### 3. 配置项写错会报错

OME 配置模型禁止未知字段。

如果写了不存在的字段，例如：

```toml
[strategies.extract_atomic_facts]
enabeld = false
```

会触发 `StartupValidationError`，不会静默忽略。

## 三、通用配置字段

每个策略都可以通过 `[strategies.<name>]` 覆盖。

示例：

```toml
[strategies.extract_atomic_facts]
enabled = true
max_retries = 2

[strategies.reflect_episodes]
enabled = true
cron = "0 2 * * 1"
```

## 四、字段说明

| 字段 | 类型 | 作用 |
|---|---|---|
| `enabled` | `bool` | 是否启用该策略。`false` 表示完全不跑。 |
| `max_retries` | `int >= 0` | 策略失败后的最大重试次数。`0` 表示不重试。 |
| `cron` | `str` | Cron 表达式，只对 `Cron` 策略有效。 |
| `idle_seconds` | `int > 0` | 空闲多久后触发，只对 `Idle` 策略有效。 |
| `scan_interval_seconds` | `int > 0` | Idle 扫描间隔，必须小于等于 `idle_seconds / 2`。 |

## 五、gate 配置

部分策略可以使用 counter gate，也就是累计事件数量后再触发。

格式：

```toml
[strategies.some_strategy.gate]
threshold = 5
cooldown_seconds = 0
event_field = "owner_id"
```

| 字段 | 类型 | 作用 |
|---|---|---|
| `threshold` | `int > 0` | 累计多少个事件后放行一次。 |
| `cooldown_seconds` | `int >= 0` | 同一个 bucket 两次触发之间的冷却时间。 |
| `event_field` | `str` | 用事件里的哪个字段分桶，例如 `owner_id`、`agent_id`。 |

例子：

```toml
[strategies.trigger_profile_clustering.gate]
threshold = 5
event_field = "owner_id"
```

含义是：同一个 `owner_id` 每累计 5 个相关事件，触发一次策略。

## 六、User-memory pipeline

### `extract_atomic_facts`

作用：从 episode 中抽取 atomic facts。

这些 atomic facts 会写入 markdown，并由 cascade 索引进 LanceDB，用于细粒度事实召回。

触发事件：

```text
EpisodeExtracted
```

默认行为：

```text
enabled = true
max_retries = 2
trigger = Immediate
```

关闭示例：

```toml
[strategies.extract_atomic_facts]
enabled = false
```

建议：

- 如果需要 `/search` 返回 atomic facts，不要关闭。
- 如果只想保存粗粒度 episode，可以关闭以减少 LLM 调用。

### `extract_foresight`

作用：从 user memcell 中抽取 foresight，偏向未来意图、计划、预测性信息。

触发事件：

```text
UserPipelineStarted
```

默认行为：

```text
enabled = true
max_retries = 2
trigger = Immediate
```

关闭示例：

```toml
[strategies.extract_foresight]
enabled = false
```

建议：

- 这是较重的 LLM 调用。
- benchmark、评测或不使用 foresight 的场景可以关闭。

### `trigger_profile_clustering`

作用：在 episode 抽取后，触发用户 profile cluster 更新。

它会把新的 episode 合并进用户画像相关的 cluster，后续驱动 profile 更新。

触发事件：

```text
EpisodeExtracted
```

默认行为：

```text
enabled = true
max_retries = 2
trigger = Immediate
```

示例：

```toml
[strategies.trigger_profile_clustering]
enabled = true
```

### `extract_user_profile`

作用：根据 profile cluster 更新用户画像 `user.md`。

触发事件：

```text
ProfileClusterUpdated
```

默认行为：

```text
enabled = true
max_retries = 2
trigger = Immediate
```

关闭示例：

```toml
[strategies.extract_user_profile]
enabled = false
```

建议：

- 如果业务需要 `/search include_profile=true` 返回画像，建议开启。
- 如果评测只关注 episode / atomic facts，可以关闭以减少 LLM 成本。

## 七、Reflection

### `reflect_episodes`

作用：离线整理、合并、压缩长期 episode 记忆。

Reflection 会把碎片化 episode 合并成更完整的长期记忆，并标记旧 episode 被新 episode 替代。

默认行为：

```text
enabled = false
trigger = Cron("0 2 * * 1")
max_retries = 1
```

默认 cron：

```toml
cron = "0 2 * * 1"
```

含义：每周一凌晨 2 点执行。

开启示例：

```toml
[strategies.reflect_episodes]
enabled = true
cron = "0 2 * * 1"
```

注意：

- Reflection 是 lossy LLM re-merge。
- 不建议频繁执行。
- 一般最多每周一次。
- 过于频繁可能损伤细节，导致旧事实被过度压缩。

## 八、Agent-memory pipeline

### `extract_agent_case`

作用：从 agent memcell 中抽取 agent case。

agent case 用于记录代理人的任务、做法、上下文、结果等经验案例。

触发事件：

```text
AgentPipelineStarted
```

默认行为：

```text
enabled = true
max_retries = 2
trigger = Immediate
```

关闭示例：

```toml
[strategies.extract_agent_case]
enabled = false
```

### `trigger_skill_clustering`

作用：agent case 抽取后，触发 skill cluster 更新。

它会把相似的 agent case 聚合成技能簇，为后续 agent skill 抽取做准备。

触发事件：

```text
AgentCaseExtracted
```

默认行为：

```text
enabled = true
max_retries = 2
trigger = Immediate
```

关闭示例：

```toml
[strategies.trigger_skill_clustering]
enabled = false
```

### `extract_agent_skill`

作用：根据 skill cluster 抽取或更新 agent skill。

agent skill 是代理人的可复用能力记忆，例如某类任务的处理方法、工具使用模式、质量判断标准等。

触发事件：

```text
SkillClusterUpdated
```

默认行为：

```text
enabled = true
max_retries = 3
trigger = Immediate
```

关闭示例：

```toml
[strategies.extract_agent_skill]
enabled = false
```

## 九、常用配置组合

### 1. 降低 LLM 成本

```toml
[strategies.extract_foresight]
enabled = false

[strategies.extract_user_profile]
enabled = false

[strategies.reflect_episodes]
enabled = false
```

保留 episode 和 atomic facts，但关闭更重的 foresight、profile、reflection。

### 2. 只保留 episode，不抽 atomic facts

```toml
[strategies.extract_atomic_facts]
enabled = false

[strategies.extract_foresight]
enabled = false

[strategies.extract_user_profile]
enabled = false
```

适合只想验证 episode 抽取，不关心细粒度事实召回的场景。

### 3. 开启长期记忆整理

```toml
[strategies.reflect_episodes]
enabled = true
cron = "0 2 * * 1"
```

建议低频执行，例如每周一次。

### 4. 关闭 agent 自学习

```toml
[strategies.extract_agent_case]
enabled = false

[strategies.trigger_skill_clustering]
enabled = false

[strategies.extract_agent_skill]
enabled = false
```

适合只做 user memory，不需要 agent case / skill 的部署。

## 十、策略列表汇总

| 策略名 | 默认启用 | 触发方式 | 触发事件 | 默认重试 | 作用 |
|---|---:|---|---|---:|---|
| `extract_atomic_facts` | 是 | Immediate | `EpisodeExtracted` | 2 | 抽取原子事实 |
| `extract_foresight` | 是 | Immediate | `UserPipelineStarted` | 2 | 抽取预测性/未来意图记忆 |
| `trigger_profile_clustering` | 是 | Immediate | `EpisodeExtracted` | 2 | 触发用户画像聚类 |
| `extract_user_profile` | 是 | Immediate | `ProfileClusterUpdated` | 2 | 更新用户画像 |
| `reflect_episodes` | 否 | Cron | `CronTick` | 1 | 离线合并长期 episode |
| `extract_agent_case` | 是 | Immediate | `AgentPipelineStarted` | 2 | 抽取 agent case |
| `trigger_skill_clustering` | 是 | Immediate | `AgentCaseExtracted` | 2 | 触发 agent skill 聚类 |
| `extract_agent_skill` | 是 | Immediate | `SkillClusterUpdated` | 3 | 更新 agent skill |

## 十一、排查建议

如果你发现某类记忆没有生成，可以按以下顺序排查：

1. `ome.toml` 里对应策略是否被设置为 `enabled = false`
2. 对应上游事件是否产生，例如 `EpisodeExtracted`
3. OME 日志里是否有该策略的运行记录
4. 失败后是否已超过 `max_retries`
5. markdown 是否生成
6. cascade 是否已把 markdown 同步到 `.index/lancedb`

如果你刚改了 `ome.toml`：

```text
等待约 2 秒
观察 server 日志是否热加载
再重新触发 /add 或对应事件
```

## 十二、一句话总结

`ome.toml` 是 EverOS 后台记忆策略的开关和调度表：

- 想减少成本：关闭 foresight、profile、reflection
- 想保留细粒度召回：保留 atomic facts
- 想启用长期记忆合并：打开 reflection，但低频运行
- 想关闭 agent 自学习：关闭 agent case / skill 三个策略
