# NAS 部署下 `.index` 与索引重建说明

本文说明 EverOS 在容器/NAS 部署时，`.index` 目录的作用、清空后的影响、
`/add` 与 `/search` 是否还能正常工作，以及索引什么时候会重新生成。

## 推荐目录布局

生产环境如果把 memory root 挂到 NAS/NFS，建议不要把 `.index` 也放在 NAS 上。

推荐：

```text
/app/.everos              # NAS：真实 markdown 记忆内容
/app/everos-index         # 本地盘/块存储：SQLite、LanceDB、运行态索引
```

对应环境变量：

```bash
EVEROS_MEMORY__ROOT=/app/.everos
EVEROS_MEMORY__INDEX_ROOT=/app/everos-index
```

Docker 挂载示例：

```bash
-v /nas/everos:/app/.everos
-v everos-index:/app/everos-index
```

这样做的目的：

- markdown 作为真实记忆内容，可以放 NAS 上共享和持久化。
- `.index` 里的 SQLite/LanceDB 频繁读写，放本地盘更安全。
- 避免 NAS/NFS 的文件锁、原子写、缓存一致性问题导致 SQLite 或 LanceDB 损坏。

## `.index` 里存了什么

`.index` 是系统运行态和检索索引目录，不是原始记忆内容本身。

主要包括：

```text
.index/
  sqlite/
    system.db       # md_change_state 队列、unprocessed_buffer 等系统状态
    ome.db          # OME 运行状态
    ome.aps.db      # OME 调度器状态
  lancedb/
    ...             # LanceDB 表、向量索引、BM25/FTS 索引
```

其中：

- markdown 是 source of truth。
- LanceDB/SQLite 里的检索索引可以从 markdown 重新生成。
- `/add` 未 flush 的 buffer 在 SQLite 中，不在 markdown 中。

## `.index` 被清空后会怎样

如果 `.index` 被清空，但 markdown 还在 NAS 上：

```text
以前已经落到 markdown 的记忆：还在
检索索引：丢了，需要重新生成
运行态队列/OME 状态：丢了，会重新初始化
未 flush 的 /add buffer：会丢
```

所以最关键的判断是：

- 已经 `/flush` 并生成 markdown 的记忆不会丢。
- 只 `/add` 到 buffer、还没 `/flush` 的内容会丢。

## `/add` 还能正常工作吗

可以。

`.index` 清空后，服务启动时会重新创建需要的目录和 SQLite 表。
之后 `/add` 仍然可以继续接收消息。

但要注意：

- `/add` 返回 `accumulated` 时，消息只在 `unprocessed_buffer` 中。
- `unprocessed_buffer` 位于 `.index/sqlite/system.db`。
- 如果此时 `.index` 被删除或容器重建且本地索引卷丢失，这批尚未 flush 的消息会丢。

因此生产上如果希望消息尽快持久化为 markdown，需要在会话结束或关键节点调用
`/memory/flush`。

## `/search` 还能搜到以前记忆吗

可以，但不一定是立刻。

`/search` 读的是 LanceDB，不是直接 grep markdown。`.index/lancedb` 被清空后，
旧 markdown 虽然还在，但需要 cascade 把 markdown 扫描并写回 LanceDB，之后才能被
`/search` 检索到。

因此：

```text
刚启动：旧记忆可能搜不到
cascade 扫描并处理完成后：旧记忆可以重新被搜索到
```

如果需要启动后尽快可搜，建议在服务启动后执行一次：

```bash
everos cascade sync
```

或者等待 server 自带的 cascade scanner 周期性扫描完成。

## 什么时候会重新生成索引

这里要区分两种“重建”。

### 1. 从 markdown 补回 LanceDB 数据

这是 `.index` 被清空后最关心的恢复动作。

触发方式包括：

1. **服务启动后 cascade scanner 周期扫描**

   `everos server start` 启动后，cascade 会启动 scanner 和 worker。
   scanner 会周期性遍历 `EVEROS_MEMORY__ROOT` 下的 markdown 文件。

   默认扫描间隔在代码里是 30 秒。

   scanner 发现 markdown 在当前 `.index/sqlite/md_change_state` 中没有记录，
   或者 mtime 发生变化，就会写入待处理队列。

   worker 随后消费队列，把 markdown 内容解析、embedding，并 upsert 到 LanceDB。

2. **文件被创建或修改**

   服务运行时，如果 markdown 文件被新增、修改或删除，文件 watcher 会把变化写入
   `md_change_state` 队列。

   worker 消费后会更新 LanceDB。

   如果 NAS/NFS 上 watcher 事件不可靠，周期 scanner 仍然会兜底。

3. **手动执行 `everos cascade sync`**

   这个命令会执行一次：

   ```text
   scan_once -> drain_until_empty
   ```

   也就是先扫描 markdown，再把队列处理完。

   这是启动后主动补索引的推荐方式。

4. **手动指定 path 强制入队**

   可以对某个 markdown 文件强制重新入队：

   ```bash
   everos cascade sync path/to/file.md
   ```

   适合修复单个文件或者确认某个文件需要重新索引的场景。

### 2. LanceDB 内部索引 drop/create rebuild

这是 LanceDB 表内部的索引维护，不等同于“从 markdown 恢复所有记忆”。

worker 启动后会有一个 rebuild loop：

- 第一次 worker 启动时会对每个 kind 执行一次。
- 后续按内部间隔周期性执行。
- 它会对 LanceDB 里的索引做 drop/create，用于控制 FTS/vector index 的碎片和累积。

这个动作的前提是 LanceDB 表里已经有数据。它主要是维护 LanceDB 内部索引结构，
不是从 markdown 扫描旧记忆的入口。

## 清空 `.index` 后的启动建议

如果 `.index` 已经清空或损坏，建议流程：

1. 停止服务。
2. 确认 markdown 目录还在 NAS 上。
3. 确认 `.index` 使用本地目录，例如：

   ```bash
   EVEROS_MEMORY__ROOT=/app/.everos
   EVEROS_MEMORY__INDEX_ROOT=/app/everos-index
   ```

4. 启动服务。
5. 执行或等待索引恢复：

   ```bash
   everos cascade sync
   ```

6. 查看队列状态：

   ```bash
   everos cascade status
   ```

7. 队列处理完成后再开放 `/search`。

## 多实例部署注意事项

如果多个容器实例共享同一个 NAS markdown root，但每个实例有自己的本地 `.index`：

- 已落 markdown 的记忆最终一致。
- 每个实例的搜索索引各自维护，可能存在短暂不同步。
- 某个实例刚启动或刚清空 `.index` 时，需要自己扫描并重建 LanceDB。

如果多个实例同时写同一个用户的记忆，还需要注意写入竞争。

更稳的方式：

- 同一用户使用 sticky session 路由到同一个实例。
- 或者只允许一个 writer 写 memory root。
- 或者引入外部队列/锁来串行化写入。

## 结论

`.index` 可以清空并重建，但它不是完全无影响的缓存。

安全的是：

- 已经写入 markdown 的记忆。
- 可以从 markdown 重新补回的 LanceDB 检索数据。

会丢的是：

- 尚未 `/flush` 的 `/add` buffer。
- OME 的历史运行状态、调度状态。
- 当前 `.index` 中还没来得及落回 markdown 的运行态信息。

因此生产建议是：

```text
markdown 放 NAS
.index 放本地盘/块存储
启动后执行 cascade sync 或等待 scanner 补索引
对外提供 /search 前确认 cascade 队列已处理完成
```
