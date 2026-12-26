"""Customer side. The unguessable conversation id is the access token, like a personal link."""
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import runtime

router = APIRouter()
STATIC = Path(__file__).resolve().parent.parent / "static"


class Incoming(BaseModel):
    text: str = Field(min_length=1, max_length=1000)


def found(cid):
    conv = runtime.store.conversation(cid)
    if not conv:
        raise HTTPException(404, "Unknown conversation")
    return conv


@router.get("/chat/{cid}")
def page(cid: str):
    found(cid)
    return FileResponse(STATIC / "chat.html")


@router.get("/api/chat/{cid}")
def history(cid: str):
    conv = found(cid)
    return {"brand": conv["ndr"].get("brand", ""), "messages": runtime.store.messages(cid)}


@router.post("/api/chat/{cid}")
async def send(cid: str, body: Incoming):
    found(cid)
    return {"messages": await runtime.deliver(cid, body.text)}
