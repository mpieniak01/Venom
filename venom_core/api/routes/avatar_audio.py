"""Operator-only local speech previews for the Avatar panel."""

import base64
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, StringConstraints

from venom_core.api.operator_origin import require_operator_origin
from venom_core.api.transport_access import (
    is_localhost_request,
    require_operator_request,
)
from venom_core.config import SETTINGS
from venom_core.services.avatar_speech import AvatarSpeech, AvatarSpeechUnavailable
from venom_core.utils.logger import get_logger

router = APIRouter(
    prefix="/api/v1/audio/avatar",
    tags=["avatar-audio"],
    dependencies=[Depends(require_operator_request)],
)
logger = get_logger(__name__)
speech = AvatarSpeech()


class AvatarSpeechRequest(BaseModel):
    text: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)
    ]


class JawCue(BaseModel):
    time_ms: float
    jaw: float


class AvatarSpeechResponse(BaseModel):
    audio_base64: str
    mime_type: Literal["audio/wav"] = "audio/wav"
    cues: list[JawCue]


@router.post(
    "/lip-sync",
    response_model=AvatarSpeechResponse,
    responses={
        503: {"description": "Local Piper speech or phoneme alignment unavailable"}
    },
)
def synthesize_avatar_speech(payload: AvatarSpeechRequest, request: Request):
    if is_localhost_request(request):
        require_operator_origin(request, "avatar_audio_origin_denied")
    try:
        audio, cues = speech.synthesize(
            Path(SETTINGS.AVATAR_PIPER_MODEL_PATH), payload.text
        )
    except AvatarSpeechUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Avatar Piper synthesis failed: {}", type(exc).__name__)
        raise HTTPException(
            503, "Nie udało się wygenerować lokalnego głosu Piper."
        ) from exc
    return {"audio_base64": base64.b64encode(audio).decode("ascii"), "cues": cues}
