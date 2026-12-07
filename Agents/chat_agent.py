"""Chat agent (LangChain + Groq).

    result = run_chat(user_id, [{"role": "user", "content": "an upbeat workout playlist, no sad songs"}])

Returns a ChatResult with text for the chat bubble and song cards for the UI.
"""
import logging
import os
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv
from langchain.agents import create_agent
from langchain_groq import ChatGroq
from pydantic import BaseModel, Field

from .chat_reply_parser import parse_reply_text
from .chat_tools import ToolContext, build_tools

logger = logging.getLogger(__name__)
load_dotenv(Path(__file__).resolve().parents[1] / ".env")

SKILL_PATH = Path(__file__).with_name("chat_skill.md")
MAX_HISTORY_MESSAGES = 8      # keep the prompt (and token cost) from growing
MAX_AGENT_STEPS = 15          # hard cap on the tool loop


# ---------------------------------------------------------------------------
# What the API returns
# ---------------------------------------------------------------------------
class SongCard(BaseModel):
    id: str
    title: str
    artist: str
    mood: str | None = None
    image_url: str | None = None
    song_url: str | None = None
    file_type: str | None = None


class ChatResult(BaseModel):
    answer: str
    songs: list[SongCard] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Agent
# ---------------------------------------------------------------------------
@lru_cache(maxsize=1)
def load_skill() -> str:
    text = SKILL_PATH.read_text(encoding="utf-8")
    if text.startswith("---"):
        text = text.split("---", 2)[2]
    return text.strip()


def build_agent(ctx: ToolContext):
    model = ChatGroq(
        model=os.getenv("GROQ_MODEL", "openai/gpt-oss-120b"),
        api_key=os.environ["GROQ_KEY"],
        temperature=0.3,
        max_retries=2,
        reasoning_effort="low",   # check your langchain-groq version supports this
    )
    # No response_format: gpt-oss on Groq fails when asked to "call a tool" for
    # its final answer. The skill file asks for a plain JSON message instead,
    # and reply_parser.py reads it.
    return create_agent(
        model=model,
        tools=build_tools(ctx),
        system_prompt=load_skill(),
    )


def _clean_messages(messages: list[dict | BaseModel]) -> list[dict]:
    cleaned = []
    for message in messages:
        if isinstance(message, BaseModel):
            message = message.model_dump()
        if not isinstance(message, dict):
            continue

        role = message.get("role")
        content = message.get("content")
        if role in ("user", "assistant") and content:
            cleaned.append({"role": role, "content": str(content)[:2000]})

    return cleaned[-MAX_HISTORY_MESSAGES:]


def _message_text(message) -> str:
    content = getattr(message, "content", "")
    if isinstance(content, str):
        return content
    # some providers return a list of content blocks
    return "".join(
        block.get("text", "") if isinstance(block, dict) else str(block)
        for block in content
    )


def run_chat(user_id: str, messages: list[dict | BaseModel]) -> ChatResult:
    ctx = ToolContext(user_id)
    agent = build_agent(ctx)

    result = agent.invoke(
        {"messages": _clean_messages(messages)},
        config={"recursion_limit": MAX_AGENT_STEPS},
    )

    answer, refs = parse_reply_text(_message_text(result["messages"][-1]))

    # Never trust model output: resolve refs through the tool context only.
    songs = ctx.resolve(refs)
    if len(songs) != len(refs):
        logger.warning("Dropped unknown/duplicate refs from chat reply")

    cards = [
        SongCard(
            id=s["id"], title=s["title"], artist=s["artist"], mood=s["mood"],
            image_url=s["image_url"], song_url=s["song_url"], file_type=s["file_type"],
        )
        for s in songs
    ]
    return ChatResult(answer=answer, songs=cards)