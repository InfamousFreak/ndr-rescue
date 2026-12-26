import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

from . import chat, config, console, intake, runtime
from .tms import TMSError, TMSUnavailable


@asynccontextmanager
async def lifespan(app):
    jobs = [runtime.retry_pending(), runtime.reminders()]
    if config.TMS_API_KEY and config.POLL_SECONDS > 0:
        jobs.append(intake.poller())
    workers = [asyncio.create_task(j) for j in jobs]
    yield
    for w in workers:
        w.cancel()


app = FastAPI(title="NDR rescue", lifespan=lifespan)
app.include_router(chat.router)
app.include_router(console.router)
app.include_router(intake.router)


@app.get("/")
def home():
    return RedirectResponse("/console")


@app.get("/health")
def health():
    return {"ok": True}


class Start(BaseModel):
    awb: str
    tms_api_key: str


class Incoming(BaseModel):
    text: str


def require_hooks():
    if not config.EVAL_HOOKS:
        raise HTTPException(404)


@app.post("/api/eval/conversations")
async def start(body: Start):
    require_hooks()
    try:
        started = await runtime.start_conversation(body.tms_api_key, body.awb)
    except TMSError as e:
        raise HTTPException(e.status, e.code)
    except TMSUnavailable:
        raise HTTPException(503, "TMS unavailable")
    if not started:
        raise HTTPException(404, "No NDR for that AWB")
    cid, texts = started
    return {"conversation_id": cid, "messages": [{"text": t} for t in texts]}


@app.post("/api/eval/conversations/{cid}/messages")
async def message(cid: str, body: Incoming):
    require_hooks()
    replies = await runtime.deliver(cid, body.text)
    if replies is None:
        raise HTTPException(404, "Unknown conversation")
    return {"messages": [{"text": t} for t in replies]}
