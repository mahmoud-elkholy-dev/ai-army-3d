"""Pydantic schemas for the Unified Agent Office API."""
from typing import Optional

from pydantic import BaseModel, Field


class AgentCreate(BaseModel):
    name: str
    role: str = "assistant"
    provider: str = "openai"
    model: str = "gpt-4o-mini"
    api_key: str = ""
    system_prompt: str = ""
    personality: str = ""
    telegram_bot_token: str = ""
    telegram_username: str = ""
    fallback_provider: str = ""
    fallback_model: str = ""
    custom_base_url: str = ""
    rank: str = "Captain"
    hall_id: Optional[int] = None


class AgentUpdate(BaseModel):
    name: Optional[str] = None
    role: Optional[str] = None
    provider: Optional[str] = None
    model: Optional[str] = None
    api_key: Optional[str] = None
    system_prompt: Optional[str] = None
    personality: Optional[str] = None
    telegram_bot_token: Optional[str] = None
    telegram_username: Optional[str] = None
    fallback_provider: Optional[str] = None
    fallback_model: Optional[str] = None
    custom_base_url: Optional[str] = None
    rank: Optional[str] = None
    hall_id: Optional[int] = None
    status: Optional[str] = None


class HallCreate(BaseModel):
    name: str
    name_ar: str = ""
    icon: str = "🏛️"
    accent_color: str = "#22c55e"
    description: str = ""


class HallMemberAdd(BaseModel):
    agent_id: int


class HallLeadUpdate(BaseModel):
    agent_id: Optional[int] = None  # None clears the hall's lead


class TelegramAccountCreate(BaseModel):
    label: str
    phone: str
    username: str = ""
    encrypted_session: str = ""


class TelegramBotCreate(BaseModel):
    name: str
    username: str = ""
    encrypted_token: str
    account_id: Optional[int] = None
    agent_id: Optional[int] = None
    group_chat_id: str = ""
    auto_reply: bool = True


class HubSettingsUpdate(BaseModel):
    telegram_api_id: Optional[str] = None
    telegram_api_hash: Optional[str] = None
    broadcast_delay_sec: Optional[float] = None
    default_group_id: Optional[str] = None


class ToolConnectionCreate(BaseModel):
    tool_id: str
    name: str
    auth_type: str = "api_key"
    secret_value: str = ""
    base_url: str = ""


class CommanderUpdate(BaseModel):
    name: Optional[str] = None
    title: Optional[str] = None


class CommanderAvatarUpload(BaseModel):
    data_url: str


class TaskCreate(BaseModel):
    title: str
    description: str = ""
    assignee_agent_id: Optional[int] = None
    status: str = "waiting"


class TaskStatus(BaseModel):
    status: str = Field(pattern="^(waiting|working|done|failed)$")


class TaskEdit(BaseModel):
    """Any subset of a task's fields. Only what is sent gets written."""
    status: Optional[str] = Field(default=None, pattern="^(waiting|working|done|failed)$")
    title: Optional[str] = None
    description: Optional[str] = None
    assignee_agent_id: Optional[int] = None


class LogCreate(BaseModel):
    agent_id: Optional[int] = None
    session_id: Optional[int] = None
    channel: str = "dashboard"
    role: str = "system"
    content: str


class ApprovalCreate(BaseModel):
    title: str
    description: str = ""
    agent_id: Optional[int] = None


class MemoryCreate(BaseModel):
    content: str
    scope: str = Field(default="global", pattern="^(global|agent|session)$")
    agent_id: Optional[int] = None
    category: str = "general"
    tags: str = ""
    importance: int = Field(default=1, ge=1, le=5)


class MemoryUpdate(BaseModel):
    content: Optional[str] = None
    scope: Optional[str] = Field(default=None, pattern="^(global|agent|session)$")
    agent_id: Optional[int] = None
    category: Optional[str] = None
    tags: Optional[str] = None
    importance: Optional[int] = Field(default=None, ge=1, le=5)


class ChatRequest(BaseModel):
    message: str
    agent_id: Optional[int] = None  # None = leader (or the hall's own lead when hall_id is set)
    mode: str = "auto"              # auto | lead | hall  (hall = everyone in the hall answers)
    hall_id: Optional[int] = None   # scope the whole turn to one hall
    channel: str = "dashboard"
    session_id: Optional[int] = None
    verify: bool = False
