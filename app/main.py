import asyncio
import hashlib
import json
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from . import agent, config, writeback
from .store import Store
from .tms import TMSClient, TMSError, TMSUnavailable

store = Store(config.DB_PATH)
_clients: dict[str, TMSClient] = {}
_conv_locks: dict[str, asyncio.Lock] = {}


def client(api_key):
    if api_key not in _clients:
        _clients[api_key] = TMSClient(config.TMS_BASE_URL, api_key)
    return _clients[api_key]


async def retry_pending(interval=30):
    """Finish writes that were still uncertain, reusing their original keys."""
    while True:
        await asyncio.sleep(interval)
        for w in store.pending_writes():
            try:
                await writeback.send(store, client(w["api_key"]), w["tenant"], w["awb"], w["key"],
                                     w["action"], json.loads(w["params"]))
            except Exception as e:  # keep the worker alive
                print("retry_pending failed:", type(e).__name__)


async def reminders(interval=30):
    while True:
        await asyncio.sleep(interval)
        try:
            agent.remind(store, time.time(), config.REMINDER_MINUTES * 60)
        except Exception as e:
            print("reminders failed:", type(e).__name__)


@asynccontextmanager
async def lifespan(app):
    workers = [asyncio.create_task(retry_pending()), asyncio.create_task(reminders())]
    yield
    for w in workers:
        w.cancel()


app = FastAPI(title="NDR rescue", lifespan=lifespan)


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
        ndr = await client(body.tms_api_key).ndr_by_awb(body.awb)
    except TMSError as e:
        raise HTTPException(e.status, e.code)
    except TMSUnavailable:
        raise HTTPException(503, "TMS unavailable")
    if not ndr:
        raise HTTPException(404, "No NDR for that AWB")
    tenant = hashlib.sha256(body.tms_api_key.encode()).hexdigest()[:16]
    opted_out = store.is_opted_out(tenant, agent.phone_hash(ndr))
    if not opted_out:
        try:
            opted_out = (await client(body.tms_api_key).shipment(body.awb)).get("opted_out", False)
        except (TMSError, TMSUnavailable):
            pass
    cid = store.create_conversation(body.awb, tenant, body.tms_api_key, ndr)
    if opted_out:
        store.set_status(cid, "opted_out")
        store.add_event(tenant, body.awb, "not_contacted", "opted out")
        return {"conversation_id": cid, "messages": []}
    conv = store.conversation(cid)
    text = agent.opening(conv)
    store.save_state(cid, conv["state"])
    store.add_message(cid, "agent", text)
    store.add_event(tenant, body.awb, "conversation_started", ndr["reason_code"])
    return {"conversation_id": cid, "messages": [{"text": text}]}


@app.post("/api/eval/conversations/{cid}/messages")
async def message(cid: str, body: Incoming):
    require_hooks()
    async with _conv_locks.setdefault(cid, asyncio.Lock()):
        conv = store.conversation(cid)
        if not conv:
            raise HTTPException(404, "Unknown conversation")
        store.add_message(cid, "customer", body.text)
        replies = await agent.reply(store, client(conv["api_key"]), conv, body.text)
        for text in replies:
            store.add_message(cid, "agent", text)
        return {"messages": [{"text": t} for t in replies]}
