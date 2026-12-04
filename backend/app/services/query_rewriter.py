"""Follow-up question rewriting using recent conversation history."""

import asyncio
import re

from app.models.conversation import Message
from app.services.llm import LLMError, LLMProvider

_FOLLOWUP_CUE_RE = re.compile(
    r"\b(it|its|this|that|these|those|they|them|their|he|she|his|her|above|previous|more|also)\b",
    re.IGNORECASE,
)

REWRITE_SYSTEM_PROMPT = (
    "You rewrite follow-up questions into standalone search queries.\n"
    "Given the recent conversation history and the user's latest question, "
    "rewrite the latest question so it is completely self-contained and includes "
    "any referenced entities, topics, or pronouns resolved from the history.\n"
    "If the latest question is already standalone, return it unchanged.\n"
    "Return ONLY the rewritten question, with no explanation or quotes."
)


async def rewrite_followup_question(
    question: str,
    recent_messages: list[Message],
    llm_provider: LLMProvider,
) -> str:
    """Rewrite a follow-up question into a standalone query for vector retrieval.

    Skips the extra LLM call if there is no prior history or if the question is
    already self-contained, keeping total answer latency well under 30 seconds.
    """
    cleaned = question.strip()
    if not recent_messages:
        return cleaned

    # Fast path: skip LLM rewrite when question is long and has no follow-up pronouns/cues
    words = cleaned.split()
    if len(words) > 6 and not _FOLLOWUP_CUE_RE.search(cleaned):
        return cleaned

    history_lines: list[str] = []
    for msg in recent_messages[-4:]:
        role_label = "User" if msg.role == "user" else "Assistant"
        history_lines.append(f"{role_label}: {msg.content[:300]}")

    user_prompt = (
        "Conversation History:\n"
        + "\n".join(history_lines)
        + f"\n\nLatest Question: {cleaned}\n\nStandalone Question:"
    )

    try:
        rewritten = await asyncio.wait_for(
            llm_provider.generate(REWRITE_SYSTEM_PROMPT, user_prompt),
            timeout=8.0,
        )
        rewritten = rewritten.strip()
        return rewritten if rewritten else cleaned
    except (LLMError, TimeoutError):
        return cleaned
