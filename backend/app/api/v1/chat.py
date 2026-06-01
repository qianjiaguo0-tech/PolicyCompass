from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user
from app.models.chat import ChatMessage, ChatSession
from app.models.user import User
from app.schemas.common import ResponseModel
from app.services.policy_agent import run_policy_application_agent

router = APIRouter()


class ChatMessageRequest(BaseModel):
    session_id: str | None = None
    message: str = Field(..., min_length=1, max_length=2000)
    context: dict | None = None


@router.post("/message", response_model=ResponseModel)
async def send_message(
    body: ChatMessageRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await run_policy_application_agent(
        db,
        current_user=current_user,
        message=body.message.strip(),
        session_id=body.session_id,
        context=body.context,
    )
    return ResponseModel(data=result)


@router.get("/sessions", response_model=ResponseModel)
async def list_sessions(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(ChatSession)
        .where(ChatSession.user_id == current_user.id)
        .order_by(ChatSession.updated_at.desc())
        .limit(30)
    )
    sessions = result.scalars().all()
    return ResponseModel(
        data=[
            {
                "id": session.id,
                "title": session.title,
                "context": session.context,
                "created_at": session.created_at,
                "updated_at": session.updated_at,
            }
            for session in sessions
        ]
    )


@router.get("/sessions/{session_id}", response_model=ResponseModel)
async def get_session(
    session_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    session = (
        await db.execute(
            select(ChatSession).where(ChatSession.id == session_id, ChatSession.user_id == current_user.id)
        )
    ).scalar_one_or_none()
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")

    result = await db.execute(
        select(ChatMessage).where(ChatMessage.session_id == session_id).order_by(ChatMessage.created_at.asc())
    )
    messages = result.scalars().all()
    return ResponseModel(
        data={
            "session": {
                "id": session.id,
                "title": session.title,
                "context": session.context,
                "created_at": session.created_at,
                "updated_at": session.updated_at,
            },
            "messages": [
                {
                    "id": message.id,
                    "role": message.role,
                    "content": message.content,
                    "metadata": message.metadata_,
                    "created_at": message.created_at,
                }
                for message in messages
            ],
        }
    )
