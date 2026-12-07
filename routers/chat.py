from fastapi import APIRouter, Depends
from fastapi.concurrency import run_in_threadpool
from langchain_protocol import Literal
from pydantic import BaseModel, Field
from Agents.chat_agent import ChatResult, run_chat
from repositories.songs_repo import SongsRepository
from core.deps import get_current_user_id
import logging

logger = logging.getLogger(__name__)

router = APIRouter()
repo = SongsRepository()

router = APIRouter(prefix="/chat", tags=["chat"])

class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=2000)


class ChatRequest(BaseModel):
    messages: list[ChatMessage] = Field(min_length=1, max_length=30)


@router.post("/", response_model=ChatResult)
async def chat(req: ChatRequest, user_id: str = Depends(get_current_user_id)):
    return await run_in_threadpool(run_chat, user_id, req.messages)