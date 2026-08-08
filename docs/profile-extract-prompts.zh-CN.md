# Profile Extract Prompt 配置说明

本文说明 `profile_extract_init` 和 `profile_extract_update` 两类 prompt 的作用、触发时机、接口配置方式，以及在“代理人代客户咨询”场景下如何避免客户画像误归因。

## 一、为什么需要自定义 profile prompt

在保险代理人场景里，经常会出现这种数据形态：

```text
代理人小美在内部咨询机器人里问：
孙帅爸爸高血压，妈妈糖尿病，如果老人买不了百万医疗，怎么给客户解释？
```

这句话的真实含义是：

```text
代理人正在替客户孙帅咨询其父母的保险配置问题。
```

但如果把这句话直接归到 `customer_sunshuai_001` 名下，profile extractor 可能误判：

```text
孙帅是一名保险销售或咨询专业人士。
```

原因是文本里出现了：

```text
客户
健康告知
条款
怎么解释
怎么沟通
```

这些词在代理人语境里正常，但不应归因给客户本人。

因此客户画像 prompt 需要明确告诉模型：

- 只抽取客户本人和家庭成员的信息
- 不要把代理人话术、销售动作、核保操作归因给客户
- 不要因为出现保险行业术语就判断客户是保险从业者

## 二、两个 prompt 的区别

Profile 抽取有两种模式：

```text
INIT   ：没有旧 profile 时，首次生成完整画像
UPDATE ：已有旧 profile 时，对旧画像执行增删改操作
```

对应两个 prompt target：

```text
profile_extract_init
profile_extract_update
```

## 三、触发时机

### `profile_extract_init`

当用户还没有 profile 文件时触发。

判断条件：

```text
users/<user_id>/user.md 不存在
```

代码语义：

```python
old_profile is None
```

调用方式：

```python
ProfileExtractor.aextract(
    memcells,
    sender_id=user_id,
    old_profile=None,
    prompt=profile_extract_init_prompt,
)
```

INIT prompt 的任务是从一批 memcells 里直接生成完整 profile。

输出结构通常是：

```json
{
  "explicit_info": [],
  "implicit_traits": []
}
```

### `profile_extract_update`

当用户已经有 profile 文件时触发。

判断条件：

```text
users/<user_id>/user.md 已存在
```

代码语义：

```python
old_profile is not None
```

调用方式：

```python
ProfileExtractor.aextract(
    memcells,
    sender_id=user_id,
    old_profile=old_profile,
    prompt=profile_extract_update_prompt,
)
```

UPDATE prompt 的任务不是重新生成完整 profile，而是输出操作列表：

```json
{
  "operations": [
    {
      "action": "add",
      "type": "explicit_info",
      "data": {}
    },
    {
      "action": "update",
      "type": "implicit_traits",
      "index": 1,
      "data": {}
    },
    {
      "action": "delete",
      "type": "explicit_info",
      "index": 2,
      "reason": "..."
    }
  ],
  "update_note": "..."
}
```

然后 everalgo 根据 operations 更新旧 profile：

```text
current_profile + operations -> merged_profile
```

不会再调用另一个 prompt 来抽取画像。

## 四、执行顺序

两者不是一次都跑。

顺序关系是：

```text
第一次没有旧画像 -> profile_extract_init
之后已有旧画像 -> profile_extract_update
```

也就是说：

```text
INIT 先，UPDATE 后
```

但每次 profile 抽取只会走其中一个。

## 五、为什么 update 也必须写归因规则

只在 INIT prompt 里写规则不够。

原因：

1. 后续大多数画像更新都会走 `profile_extract_update`
2. UPDATE 会看到新的 conversations，仍可能把代理人转述误归因给客户
3. UPDATE 会看到 current_profile，如果旧 profile 里已有错误项，必须能输出 delete 或 update 纠正

因此 `profile_extract_update` 里也要写：

```text
不要把代理人、坐席、顾问、内部咨询机器人的行为、职业身份、话术需求归因给客户本人。
```

并额外加：

```text
如果 current_profile 中已有这类误归因信息，应输出 delete 删除，或 update 修正为客户真实事实。
```

## 六、模板变量

### INIT 可用变量

`profile_extract_init` 可使用：

```text
{conversation_text}
```

它表示用于初始化画像的一组对话记录。

### UPDATE 可用变量

`profile_extract_update` 可使用：

```text
{current_profile}
{conversations}
```

含义：

- `{current_profile}`：已有画像，带 index
- `{conversations}`：本次用于更新画像的新对话记录

注意：INIT 和 UPDATE 的变量不一样，不建议只写一份完全相同的 prompt。

## 七、接口配置方式

prompt slot 通过：

```http
PUT /api/v1/prompts/slots/{slot_name}
```

prompt rule 通过：

```http
PUT /api/v1/prompts/rules/{rule_id}
```

当前支持的 profile target：

```text
profile_extract
profile_extract_init
profile_extract_update
```

匹配优先级：

1. 先按 rule 匹配具体 target，例如 `profile_extract_init`
2. 如果匹配到 slot，就加载该 slot
3. 如果没有匹配到具体 slot，尝试加载同名默认 slot
4. 最后 fallback 到 `profile_extract`
5. 如果都没有，使用 everalgo 默认 prompt

## 八、客户 INIT prompt 配置示例

创建 slot：

```bash
curl --location --request PUT 'http://127.0.0.1:8000/api/v1/prompts/slots/profile_extract_init_insurance_renew_customer' \
  --header 'Content-Type: application/json' \
  --data '{
    "enabled": true,
    "template": "**语言规则**：你必须使用与输入对话相同的语言输出。如果输入是中文，所有输出必须是中文。\\n\\n你是客户画像抽取专家。你的任务是从对话记录中抽取客户本人及其家庭成员的画像信息。\\n\\n重要背景：这些对话可能来自保险代理人/顾问代客户向内部机器人咨询。对话里出现的“客户”“健康告知”“条款”“怎么解释”“怎么沟通”“怎么问”“怎么给客户说”等表达，通常属于代理人的咨询语境，不代表客户本人是保险从业者。\\n\\n归因规则：只抽取客户本人及其家庭成员的事实、偏好、预算、健康情况、保险需求、决策习惯。不要把代理人、坐席、顾问、内部咨询机器人、AI 助手的职业身份、话术需求、销售动作、核保操作归因给客户本人。除非文本明确说客户本人从事保险销售/咨询/代理人工作，否则不要推断客户是保险从业者。家庭成员信息要明确归属，例如“客户的母亲患有糖尿病”，不要写成“客户患有糖尿病”。\\n\\n输入对话：\\n{conversation_text}\\n\\n只返回 ProfileExtractor 要求的 JSON。"
  }'
```

创建 rule：

```bash
curl --location --request PUT 'http://127.0.0.1:8000/api/v1/prompts/rules/profile_customer_renew_init' \
  --header 'Content-Type: application/json' \
  --data '{
    "enabled": true,
    "priority": 100,
    "target": "profile_extract_init",
    "slot": "profile_extract_init_insurance_renew_customer",
    "match": {
      "role": "customer",
      "app_id": "insurance",
      "project_id": "renew"
    }
  }'
```

## 九、客户 UPDATE prompt 配置示例

创建 slot：

```bash
curl --location --request PUT 'http://127.0.0.1:8000/api/v1/prompts/slots/profile_extract_update_insurance_renew_customer' \
  --header 'Content-Type: application/json' \
  --data '{
    "enabled": true,
    "template": "**语言规则**：你必须使用与输入对话相同的语言输出。如果输入是中文，所有输出必须是中文。\\n\\n你是客户画像更新专家。你的任务是根据新的对话记录，对已有客户画像执行 add、update、delete 或 none 操作。\\n\\n当前客户画像：\\n{current_profile}\\n\\n新的对话记录：\\n{conversations}\\n\\n重要背景：这些对话可能来自保险代理人/顾问代客户向内部机器人咨询。对话里出现的“客户”“健康告知”“条款”“怎么解释”“怎么沟通”“怎么问”“怎么给客户说”等表达，通常属于代理人的咨询语境，不代表客户本人是保险从业者。\\n\\n归因规则：只更新客户本人及其家庭成员的事实、偏好、预算、健康情况、保险需求、决策习惯。不要把代理人、坐席、顾问、内部咨询机器人、AI 助手的职业身份、话术需求、销售动作、核保操作归因给客户本人。如果 current_profile 中已有这类误归因信息，应输出 delete 删除，或 update 修正为客户真实事实。除非文本明确说客户本人从事保险销售/咨询/代理人工作，否则不要新增或保留“客户是保险从业者”这类画像。\\n\\n只返回 ProfileExtractor 要求的 JSON operations。"
  }'
```

创建 rule：

```bash
curl --location --request PUT 'http://127.0.0.1:8000/api/v1/prompts/rules/profile_customer_renew_update' \
  --header 'Content-Type: application/json' \
  --data '{
    "enabled": true,
    "priority": 100,
    "target": "profile_extract_update",
    "slot": "profile_extract_update_insurance_renew_customer",
    "match": {
      "role": "customer",
      "app_id": "insurance",
      "project_id": "renew"
    }
  }'
```

## 十、role 是怎么来的

当前 profile prompt 解析时会根据 `owner_id` 推导 role：

```text
customer_* -> customer
agent_*    -> agent
其他       -> user
```

因此客户画像规则可以用：

```json
{
  "match": {
    "role": "customer",
    "app_id": "insurance",
    "project_id": "renew"
  }
}
```

## 十一、修改 prompt 后怎么生效

代码接入 `profile_extract_init/update` 后需要重启 server。

重启后，prompt slot 和 prompt rule 可以通过接口动态修改。

注意：修改 prompt 不会自动修复已生成的旧 profile。

如果旧 profile 已经有误归因内容，有两种方式：

1. 删除或手工修改 `users/<user_id>/user.md` 后重新生成
2. 通过 `profile_extract_update` prompt 要求模型对误归因条目输出 delete/update

## 十二、排查建议

如果配置后没有生效：

1. `GET /api/v1/prompts/rules` 查看 rule 是否存在
2. `GET /api/v1/prompts/slots/{slot_name}` 查看 slot 是否 enabled
3. 确认 `match.app_id` 和 `match.project_id` 与 `/add` 数据一致
4. 确认客户 id 以 `customer_` 开头，否则不会匹配 `role=customer`
5. 确认 server 已重启，以加载 profile prompt 接入代码
6. 重新触发 profile 抽取

## 十三、一句话总结

```text
profile_extract_init 负责首次建档。
profile_extract_update 负责已有画像后的增删改。
两者都需要写防误归因规则；update 还要负责清理旧画像中的错误归因。
```
