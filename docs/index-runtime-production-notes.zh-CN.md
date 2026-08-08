# EverOS `.index`、同步、检索性能与多实例部署说明

## `.index` 的作用是什么

`.index` 是 EverOS 的本地检索索引和运行时状态目录。可以把它理解成：

```text
markdown 记忆文件 = 原始档案
.index           = 数据库、搜索引擎索引和运行状态
```

它通常位于：

```text
~/.everos/.index/
```

如果配置了其他 memory root，例如容器里的 `/app`，则会位于：

```text
/app/.index/
```

常见结构如下：

```text
.index/
├── sqlite/
│   ├── system.db
│   ├── ome.db
│   └── ome.aps.db
└── lancedb/
    ├── episode.lance
    ├── atomic_fact.lance
    ├── user_profile.lance
    ├── knowledge_topic.lance
    └── ...
```

`sqlite/` 主要保存系统运行状态，例如 cascade 队列、任务状态、OME 调度状态。

`lancedb/` 主要保存检索索引，例如 episode、atomic fact、profile、knowledge topic 的向量索引和全文索引。

对应关系可以理解为：

```text
users/.../*.md        = 用户记忆源文件
knowledge/.../*.md    = 知识源文件
.index/sqlite         = 系统状态、队列、调度
.index/lancedb        = 检索索引，可从 markdown 重建
```

因此：

- `/search` 主要读取 `.index/lancedb`
- `/get` 很多时候读取 `.index/lancedb`
- cascade sync 会把 markdown 同步进 `.index`
- OME runtime / scheduler 会写 `.index/sqlite/ome.db` 和 `.index/sqlite/ome.aps.db`
- markdown 文件才是大部分记忆内容的源数据

## 删除 `.index` 会发生什么

如果删除 `.index`：

- markdown 记忆文件不会自动消失
- 搜索索引和运行状态会消失
- `/search` 可能暂时查不到数据
- OME 调度状态和 cascade 队列状态会重建
- 如果重建时权限不正确，可能出现 `attempt to write a readonly database`
- 如果服务运行中删除 `.index` 或只删除了一部分，可能出现 LanceDB 索引残缺，例如 `tokens.lance not found`

一般不建议手动删除整个 `.index`。

如果只是 LanceDB 搜索索引损坏，更推荐只删：

```bash
rm -rf ~/.everos/.index/lancedb
```

然后重启服务并同步：

```bash
uv run everos cascade sync
```

如果 memory root 是 `/app`，则对应路径为：

```bash
rm -rf /app/.index/lancedb
```

## 删除某个用户的 markdown，需要删 `.index` 吗

不需要。

如果只是删除某个 user 的 markdown 文件，正常做法是执行：

```bash
uv run everos cascade sync
```

`cascade sync` 的作用是：把 markdown 文件系统中的变化同步到 `.index`。

它会处理：

- 新增 `.md`：解析并写入 LanceDB / SQLite 索引
- 修改 `.md`：重新解析并更新索引
- 删除 `.md`：从 `.index` 中删除对应记录
- 失败任务：重新 drain 队列，让索引追上源文件状态

关系如下：

```text
markdown 文件 = 源数据
.index       = 搜索 / 查询用的索引和状态
cascade sync = 把源数据变更同步进索引
```

如果删除某个用户目录后不执行 `cascade sync`，`.index/lancedb` 里可能还残留旧记录，`/search` 仍然可能搜到旧记忆。

如果只删除了某个具体 markdown 文件，可以指定路径：

```bash
uv run everos cascade sync ~/.everos/insurance/renew/users/customer_xxx/episodes/episode-2026-07-01.md
```

如果删除的是整个用户目录，更稳妥的是直接全量同步：

```bash
uv run everos cascade sync
```

因为目录已经不存在时，指定已删除目录未必能 force-enqueue 到具体文件。

## 常见错误与恢复

### `attempt to write a readonly database`

典型错误：

```text
sqlite3.OperationalError: attempt to write a readonly database
[SQL: INSERT INTO apscheduler_jobs ...]
```

这通常不是 SQL 语句的问题，而是 APScheduler 想写它自己的 SQLite jobstore，但当前进程没有写权限。

相关路径通常是：

```text
<memory-root>/.index/sqlite/ome.aps.db
```

排查命令：

```bash
ls -ld ~/.everos ~/.everos/.index ~/.everos/.index/sqlite
ls -al ~/.everos/.index/sqlite
```

修复权限：

```bash
mkdir -p ~/.everos/.index/sqlite
chmod -R u+rwX ~/.everos/.index
```

如果是在容器中，且 memory root 是 `/app`：

```bash
mkdir -p /app/.index/sqlite
chmod -R u+rwX /app/.index
```

如果文件是其他用户创建的，例如之前用 root 跑过服务，需修正 owner：

```bash
chown -R $(whoami) ~/.everos/.index
chmod -R u+rwX ~/.everos/.index
```

### `tokens.lance not found`

典型日志：

```text
Cannot open index on column 'content_tokens'
Object at location .../_indices/.../tokens.lance not found
Skipping index merge for this column.
```

这表示 LanceDB 表还在，但某些索引文件缺失。常见原因：

- 服务运行时删除了 `.index`
- 只删除了 `.index/lancedb` 的一部分
- 重建索引时被中断
- 索引文件和 LanceDB manifest 状态不一致

恢复方式：

1. 停掉 EverOS server

2. 删除整个 LanceDB 索引目录，不要只删 `_indices`

```bash
rm -rf ~/.everos/.index/lancedb
```

如果 memory root 是 `/app`：

```bash
rm -rf /app/.index/lancedb
```

3. 确保 `.index` 权限正常

```bash
mkdir -p ~/.everos/.index/sqlite
chmod -R u+rwX ~/.everos/.index
```

4. 重启 server

```bash
uv run everos server start
```

5. 重新同步 markdown 到索引

```bash
uv run everos cascade sync
```

注意：不要在 server 运行时删除 `.index`。SQLite 和 LanceDB 连接还开着时删除索引目录，容易产生半新半旧的索引状态。

## `/search` 的性能瓶颈在哪里

当前 EverOS 的 `/search` 性能瓶颈主要不取决于 markdown 文件数量，而取决于 `.index/lancedb` 中的行数、索引健康程度、请求方法和 `top_k`。

尤其要关注：

```text
episode 行数
atomic_fact 行数
单个 owner 的数据量
全库数据量
是否使用 hybrid / agentic
是否启用 rerank
```

一个 episode 通常会产生多条 atomic fact：

```text
1 万 episode  ≈ 20-30 万 atomic_fact
10 万 episode ≈ 200-300 万 atomic_fact
```

用户记忆默认 `hybrid` 搜索大致会做：

```text
episode BM25 recall
+ episode vector recall
+ atomic_fact MaxSim recall
+ fact eviction / episode shaping
```

默认向量策略 `maxsim_atomic` 会先从 atomic_fact 拉候选：

```text
fact_limit = top_k * 20，上限 2000
```

因此实际性能要重点看 atomic_fact 表规模。

经验判断：

```text
单用户 1k-1w episodes：通常压力不大
单用户 1w-5w episodes：一般仍可用，但需要观察延迟和索引文件数
单用户 10w episodes 以上：需要压测，atomic_fact 可能已到几百万行
全库 100w atomic facts：LanceDB 正常应可承载，但 owner filter 必须有效
全库 1000w atomic facts：当前单机本地 LanceDB 方案会开始明显吃力
```

当前代码中的保护包括：

```text
top_k 最大 100
top_k = -1 时默认 cap 100
maxsim atomic fact pool 上限 2000
LanceDB index cache 默认 16MB，用于降低 FD 压力
```

但这些保护不等于无限扩展。

比较稳妥的生产建议：

```text
单用户记忆：尽量控制在 1w-5w episodes 以内
单用户 atomic_fact：尽量控制在 50w-150w 以内
全库 atomic_fact：百万级可以先用，千万级需要压测和分区规划
```

## 保险代理人场景下的搜索分区建议

保险代理人场景里，不建议把所有客户记忆都塞到一个 user_id 下。

更推荐按客户作为 owner：

```json
{
  "user_id": "customer_sunshuai_001",
  "app_id": "insurance",
  "project_id": "renew",
  "query": "孙帅爸妈买保险有哪些限制",
  "method": "hybrid",
  "top_k": 10
}
```

这样每次搜索都有强过滤：

```text
owner_id + app_id + project_id
```

即使全库数据很大，单次查询也只落在某个客户或某个业务空间内，性能和召回准确度都会更稳定。

## 多生产实例应该怎么部署

多生产实例要区分两种模式。

### 多实例共享同一个 memory root / `.index`

不建议。

EverOS 当前更偏单实例本地索引架构：

```text
markdown 源文件
+.index/sqlite
+.index/lancedb
```

SQLite、LanceDB、cascade watcher / sync、OME scheduler 都更适合一个进程拥有写入权。

多个生产实例同时写同一个 `.index`，容易出现：

```text
SQLite readonly / locked
LanceDB index 文件残缺
tokens.lance not found
cascade 队列状态错乱
OME scheduler 重复执行
```

也就是说，前面提到的 readonly database、tokens.lance missing 等问题，在多实例共享 `.index` 时会更容易出现。

### 多实例各自拥有自己的 memory root / `.index`

这是更推荐的方式。

例如：

```text
实例 A: /data/everos-a/.index
实例 B: /data/everos-b/.index
实例 C: /data/everos-c/.index
```

这种模式下，每个实例都是独立记忆库。适合按租户、用户、业务线分片：

```text
客户 1-10000     -> 实例 A
客户 10001-20000 -> 实例 B
客户 20001-30000 -> 实例 C
```

外面加一层路由，根据 `user_id`、`customer_id` 或 `tenant_id` 固定打到同一个实例。

推荐结构：

```text
API Gateway / Router
        |
        |-- tenant/user shard A -> EverOS A -> memory_root A
        |-- tenant/user shard B -> EverOS B -> memory_root B
        |-- tenant/user shard C -> EverOS C -> memory_root C
```

核心原则是：同一个 shard 内部保持单写者，避免多个进程同时修改同一个 `.index`。

## 高可用和读写分离

如果要做高可用，同一个 shard 可以设计为：

```text
1 个 writer 实例
N 个 read-only search 实例
```

但当前代码没有严格区分 read-only LanceDB / SQLite 模式，也没有内建分布式锁，因此不建议直接让多个副本读写同一个目录。

更实际的方式是：

```text
主实例负责 /add、cascade sync、OME
只读副本通过定时快照复制 .everos 或 .index/lancedb
/search 打到副本
```

这需要额外运维策略，并且要确保只读副本不会同时写 `.index`。

## 推荐演进路径

小规模生产：

```text
单实例 + 本地磁盘 + 定期备份
```

中规模：

```text
按 customer_id / tenant_id 分片
多实例各自独立 memory root
```

高可用：

```text
每个 shard 单 writer
读副本通过快照或对象存储同步
避免共享写 .index
```

更大规模：

```text
拆分 markdown 源数据、任务队列、向量检索、全文检索为外部服务
```

对于保险代理人场景，推荐：

```text
按 app_id + project_id + customer_id 做路由分片
同一个 customer_id 永远进入同一个 EverOS 实例
不要多个实例共享同一个 .index
```

这样 `/search` 的性能、数据一致性和故障恢复都会更可控。
