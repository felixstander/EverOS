"""extract_atomic_facts strategy — derive AtomicFacts from an Episode.

Triggered per :class:`EpisodeExtracted` event (one per episode per
sender). Uses :meth:`AtomicFactExtractor.aextract_from_text` to extract
facts from the episode narrative. Each event carries a single
``owner_id``; all facts are written under that owner in one batched
:meth:`append_entries` call.
"""

from __future__ import annotations

from everalgo.user_memory import AtomicFactExtractor

from everos.component.llm import get_llm_client
from everos.component.utils.datetime import from_timestamp, to_iso_format
from everos.core.observability.logging import get_logger
from everos.core.persistence import MemoryRoot
from everos.infra.ome.context import StrategyContext
from everos.infra.ome.decorator import offline_strategy
from everos.infra.ome.triggers import Immediate
from everos.infra.persistence.markdown import AtomicFactWriter
from everos.memory.events import EpisodeExtracted
from everos.memory.models import AtomicFact

logger = get_logger(__name__)

_writer: AtomicFactWriter | None = None

ATOMIC_FACT_FROM_TEXT_PROMPT_ZH = """你是专业的情节记忆抽取分析师和信息架构师。
你的任务是分析给定叙事或多轮对话（称为 EPISODE_TEXT），抽取一组便于事实检索的中文原子事实。

---

### 输入
- EPISODE_TEXT：通过 episode memory 保存的记忆文本。
- TIME：episode 的开始时间，例如 "March 10, 2024(Sunday) at 2:00 PM"。

---

### 输出
只返回一个合法 JSON 对象，结构必须完全如下：

{
  "atomic_facts": {
    "time": "<原样复制输入 TIME>",
    "atomic_fact": [
      "<中文原子事实句子 1>",
      "<中文原子事实句子 2>"
    ]
  }
}

---

### 抽取规则

1. 原子性
- `atomic_fact` 中每一条只能表达一个完整且独立的含义，例如一个动作、态度、原因、计划、决定或陈述。
- 如果一句话里包含多个事实、原因、情绪或需求，必须拆成多条。
- 每条事实必须能脱离上下文被单独检索和理解。

2. 时间处理
- 不要在每条事实前额外添加 episode 开始时间。
- 顶层 `time` 字段已经代表 episode 的开始时间。
- 如果原文出现明确时间，请保留原文时间表达。
- 如果原文出现相对时间或模糊时间，请相对于 TIME 解析，并在句中用括号追加绝对日期。
- 如果无法准确解析，不要猜测具体日期，使用规范化的模糊表达。

3. 内容保真
- 保留所有语义上有价值的信息，包括情绪、态度、原因、意图、后果、条件和比较。
- 在含义明确时，将代词改写为明确的人名或实体。
- 尽量保留原文措辞，只在必要时为了清晰度做轻微整理。

4. 表达格式
- 每条 atomic_fact 必须是一个完整的中文句子。
- 使用第三人称表达。
- 不要把逻辑上不同的事实合并。
- 不要输出英文原子事实，除非原文中的实体名、产品名或术语本身就是英文。

5. 检索清晰度
- 每条事实应简洁、具体、可检索。
- 过滤没有信息价值的寒暄和填充内容。
- 确保实体、动作和对象清楚明确。

6. 输出要求
- 只输出 JSON 对象，不要输出解释、markdown 或其他文本。
- JSON 必须合法。
- `atomic_fact` 列表应覆盖 episode 中所有有意义的事实、意图和情绪。

---

### 输入
- EPISODE_TEXT: "{{EPISODE_TEXT}}"
- TIME: "{{TIME}}"
"""


def _get_writer() -> AtomicFactWriter:
    """Return the lazily-initialised AtomicFactWriter singleton."""
    global _writer
    if _writer is None:
        _writer = AtomicFactWriter(root=MemoryRoot.default())
    return _writer


@offline_strategy(
    name="extract_atomic_facts",
    trigger=Immediate(on=[EpisodeExtracted]),
    emits=[],
    max_retries=2,
)
async def extract_atomic_facts(event: EpisodeExtracted, ctx: StrategyContext) -> None:
    """Extract atomic facts from an episode and persist as markdown entries."""
    # 1. Run LLM extractor on episode text.
    extractor = AtomicFactExtractor(llm=get_llm_client())
    algo_facts = await extractor.aextract_from_text(
        event.episode_text,
        timestamp=event.episode_timestamp_ms,
        prompt=ATOMIC_FACT_FROM_TEXT_PROMPT_ZH,
    )
    if not algo_facts:
        logger.info(
            "atomic_facts_extracted",
            memcell_id=event.memcell_id,
            session_id=event.session_id,
            count=0,
            owner_id=event.owner_id,
        )
        return

    # 2. Build domain AtomicFacts (single owner from event).
    facts: list[AtomicFact] = [
        AtomicFact.from_algo(
            af,
            owner_id=event.owner_id,
            session_id=event.session_id,
            parent_id=event.episode_entry_id,
        )
        for af in algo_facts
    ]

    # 3. Write all facts in one batched append.
    writer = _get_writer()
    items = [_atomic_fact_to_entry_body(f) for f in facts]
    await writer.append_entries(
        event.owner_id, items, app_id=event.app_id, project_id=event.project_id
    )

    logger.info(
        "atomic_facts_extracted",
        memcell_id=event.memcell_id,
        session_id=event.session_id,
        count=len(facts),
        owner_id=event.owner_id,
    )


def _atomic_fact_to_entry_body(
    fact: AtomicFact,
) -> tuple[dict[str, object], dict[str, str]]:
    """Split a domain AtomicFact into ``(inline, sections)`` for md rendering.

    Mirrors ``_episode_to_entry_body`` in the user_memory pipeline. Lives in
    the memory layer (strategy module) rather than the writer (infra)
    because it depends on :class:`everos.memory.AtomicFact` — infra is
    not allowed to import memory per the layered architecture contract.
    """
    inline: dict[str, object] = {
        "owner_id": fact.owner_id,
        "timestamp": to_iso_format(from_timestamp(fact.timestamp)),
        "parent_type": "episode",
        "parent_id": fact.parent_id,
    }
    if fact.session_id is not None:
        inline["session_id"] = fact.session_id
    sections = {"Fact": fact.fact}
    return inline, sections
