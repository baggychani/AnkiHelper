"""Local API for encrypted Azure Speech settings, supported voices and an explicit sample."""

from __future__ import annotations

import base64
import json
from typing import Callable, TypeVar

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, StrictInt

from . import azure_speech

router = APIRouter(prefix="/api/speech")
T = TypeVar("T")


def _checked(operation: Callable[..., T], *args) -> T:
    try:
        return operation(*args)
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc)) from None


@router.get("/settings")
def settings() -> dict:
    return _checked(azure_speech.settings)


@router.put("/settings")
async def save_settings(request: Request) -> dict:
    # FastAPI's default validation error includes the offending input, including credentials.
    try:
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > 4096:
                raise ValueError
            data.extend(chunk)
        values = json.loads(data)
        if not isinstance(values, dict) or values.keys() != {"key", "region"}:
            raise ValueError
    except (ValueError, RecursionError):
        raise HTTPException(400, detail="Azure Speech 키와 리소스 지역을 입력하세요.") from None
    return _checked(azure_speech.save_settings, values["region"], values["key"])


@router.delete("/settings")
def clear_settings() -> dict:
    return _checked(azure_speech.clear_settings)


@router.get("/voices")
def voices() -> list[dict[str, str]]:
    return _checked(azure_speech.voices)


class Preview(BaseModel):
    text: str
    voice: str
    rate: StrictInt = 0


@router.post("/preview")
def preview(payload: Preview) -> dict:
    if len(payload.text) > azure_speech.MAX_PREVIEW:
        raise HTTPException(400, detail=f"미리 듣기는 {azure_speech.MAX_PREVIEW}자까지 가능합니다.")
    audio = _checked(azure_speech.synthesize, payload.text, payload.voice, payload.rate)
    return {"audio": base64.b64encode(audio).decode("ascii")}
