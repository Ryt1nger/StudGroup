"""Empty mount retained because the protected application factory imports router.

The retired WebApp wizard registers no handlers. Telegram admission and the
university account checks live outside this module.
"""

from fastapi import APIRouter

router = APIRouter()
