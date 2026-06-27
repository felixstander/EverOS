# EverOS `user.md` 生命周期说明

## 1. 创建条件

`user.md` 是 EverOS 的**用户画像文件**，只有在以下全部条件满足时才会被创建：

1. **LLM 已正确配置** — 能够完成边界检测和 episode 提取。
2. **Embedding 已正确配置** — `trigger_profile_clustering` 策略需要对 episode 文本做向量化聚类。
3. **OME（Offline Memory Engine）已启动**，并且注册了以下两个策略：
   - `trigger_profile_clustering`
   - `extract_user_profile`
4. 用户产生了至少一个 **memcell**，并且被成功提取出 episode。
5. 该用户此前**没有** `user.md` 文件。

### 创建流程

```
memcell
  → UserMemoryPipeline 提取 episode
  → emit EpisodeExtracted
  → trigger_profile_clustering（使用 embedding 对 episode 向量化并聚类）
  → emit ProfileClusterUpdated
  → extract_user_profile（使用 LLM 合成用户画像）
  → ProfileWriter 写入 users/<user_id>/user.md
```

---

## 2. 更新条件

当用户**已经有 user.md**，并且产生新的 memcell 时，如果新 cluster 的 `last_ts` 大于现有 profile 的 `profile_timestamp_ms`，就会触发更新：

1. `extract_user_profile` 读取旧的 profile。
2. 把新的 memcells 一起喂给 `ProfileExtractor`。
3. LLM 合并/更新用户画像。
4. `ProfileWriter.write()` **整文件覆盖**写入新的 `user.md`。

> 注意：`user.md` 不是追加写入，而是每次重新生成整个文件。

---

## 3. 使用方式

### 3.1 Cascade 同步到 LanceDB

`user.md` 变更后，cascade 的 `UserProfileHandler` 会解析该文件，并将其同步到 LanceDB 的 `user_profile` 表。因此，API 查询时实际读取的是 LanceDB，而不是直接读取 md 文件。

### 3.2 Search API

```http
POST /api/v1/memory/search
Content-Type: application/json

{
  "user_id": "user_car_owner_001",
  "app_id": "car",
  "project_id": "renew",
  "query": "健康险",
  "include_profile": true
}
```

当 `include_profile` 设置为 `true` 时，返回结果会带上该用户的 profile 信息。

### 3.3 Get API

```http
POST /api/v1/memory/get
Content-Type: application/json

{
  "user_id": "user_car_owner_001",
  "app_id": "car",
  "project_id": "renew",
  "memory_type": "profile"
}
```

直接返回用户的 profile。

### 3.4 文件路径

对于 `app_id=car`、`project_id=renew` 的数据，文件路径为：

```
~/.everos/car/renew/users/user_car_owner_001/user.md
```


---

## 4. 关键代码位置

| 功能 | 文件路径 |
|------|---------|
| 用户画像提取策略 | `src/everos/memory/strategies/extract_user_profile.py` |
| 聚类触发策略 | `src/everos/memory/strategies/trigger_profile_clustering.py` |
| Profile 写入器 | `src/everos/infra/persistence/markdown/writers/profile_writer.py` |
| Profile 前端模型 | `src/everos/infra/persistence/markdown/mds/profile.py` |
| Cascade 同步处理器 | `src/everos/memory/cascade/handlers/user_profile.py` |
| Search profile 召回 | `src/everos/memory/search/recall/profile.py` |
| Get profile 接口 | `src/everos/memory/get/manager.py` |
| Embedding 访问器 | `src/everos/component/embedding/accessor.py` |
