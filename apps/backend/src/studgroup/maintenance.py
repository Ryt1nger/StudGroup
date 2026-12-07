"""Owner-only service pause; existing sessions never bypass the server gate."""

from datetime import UTC, datetime
from uuid import uuid4

from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from studgroup.models import User, WebSession
from studgroup.security import token_hash

MESSAGE = (
    "Мы временно приостановили работу StudGroup. "
    "Как только сервис снова станет доступен, мы сообщим вам."
)


def is_owner(settings, telegram_id):
    return settings.bot_admin_user_id is not None and telegram_id == settings.bot_admin_user_id


def unavailable():
    return JSONResponse(
        {
            "error": {
                "code": "service_unavailable",
                "message": MESSAGE,
                "correlation_id": str(uuid4()),
                "retryable": False,
                "details": {"maintenance": True},
            }
        },
        status_code=503,
        headers={"Cache-Control": "no-store"},
    )


async def owner_session(request, settings):
    from studgroup.support_session import PREFIX, validate

    auth = request.headers.get("authorization", "")
    if not auth.startswith("Bearer ") or settings.bot_admin_user_id is None:
        return False
    token = auth[7:]
    async with AsyncSession(request.app.state.engine) as db:
        if token.startswith(PREFIX):
            return bool(await validate(db, settings, token))
        credential = await db.get(WebSession, token_hash(token))
        if credential is None:
            return False
        expiry = credential.expires_at
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=UTC)
        if expiry <= datetime.now(UTC):
            return False
        user = await db.get(User, credential.user_id)
        return user is not None and is_owner(settings, user.telegram_user_id)
