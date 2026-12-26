import asyncio
import logging
import re
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from . import chat, config, console, intake, runtime
from .tms import TMSError, TMSUnavailable


class Redact(logging.Filter):
    """Access logs: no query strings (console search has names), webhook secret or full chat ids."""
    def filter(self, record):
        if isinstance(record.args, tuple) and len(record.args) == 5:
            client, method, path, version, status = record.args
            path = re.sub(r"(/webhooks/tms/)[^/]+", r"\1***", path.split("?")[0])
            path = re.sub(r"([0-9a-f]{6})[0-9a-f]{26}", r"\1***", path)
            record.args = (client, method, path, version, status)
        return True


logging.getLogger("uvicorn.access").addFilter(Redact())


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
    awb: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")  # goes into a TMS URL path
    tms_api_key: str = Field(pattern=r"^[!-~]{1,200}$")  # goes into an HTTP header


class Incoming(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


def require_hooks():
    if not config.EVAL_HOOKS:
        raise HTTPException(404)


@app.post("/api/eval/conversations", dependencies=[Depends(require_hooks)])
async def start(body: Start):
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


@app.post("/api/eval/conversations/{cid}/messages", dependencies=[Depends(require_hooks)])
async def message(cid: str, body: Incoming):
    replies = await runtime.deliver(cid, body.text)
    if replies is None:
        raise HTTPException(404, "Unknown conversation")
    return {"messages": [{"text": t} for t in replies]}
