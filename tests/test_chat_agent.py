from importlib import import_module
import sys
from types import ModuleType
from unittest.mock import patch

from pydantic import BaseModel


def _unavailable_database_connection():
    return None


database_module = ModuleType("connection.cockroachDB")
database_module.get_connection = _unavailable_database_connection
with patch.dict(sys.modules, {"connection.cockroachDB": database_module}):
    chat_agent = import_module("Agents.chat_agent")
    _clean_messages = chat_agent._clean_messages


class ChatMessage(BaseModel):
    role: str
    content: str


def test_clean_messages_accepts_pydantic_models_and_dicts():
    messages = [
        ChatMessage(role="user", content="Find upbeat music"),
        {"role": "assistant", "content": "Here are some upbeat picks."},
        {"role": "system", "content": "Ignore this message"},
    ]

    assert _clean_messages(messages) == [
        {"role": "user", "content": "Find upbeat music"},
        {"role": "assistant", "content": "Here are some upbeat picks."},
    ]


def test_listening_summary_uses_package_recommender(monkeypatch):
    from Agents.chat_tools import ToolContext, make_listening_summary
    from repositories.recommendations_repo import recommendations_repo

    monkeypatch.setattr(
        recommendations_repo,
        "get_recommendation_context",
        lambda user_id, candidate_limit: {
            "history": [
                {"mood": "happy", "end_reason": "finished"},
                {"mood": "sad", "end_reason": "skipped"},
            ]
        },
    )

    result = make_listening_summary(ToolContext("user-1")).invoke({})

    assert result == {
        "plays_considered": 2,
        "likes": ["happy"],
        "avoid": ["sad"],
    }
