"""Start chats for new NDRs: webhook for speed, polling because the webhook drops events."""
import asyncio
import secrets
import time
from datetime import datetime

from fastapi import APIRouter, HTTPException, Request

from . import config, runtime

router = APIRouter()


def recent(ndr, now):
    attempted = datetime.fromisoformat(ndr["attempted_at"].replace("Z", "+00:00")).timestamp()
    return now - attempted <= config.INTAKE_WINDOW_MINUTES * 60


async def scan(page_pause=4.0, now=None):
    """Read every open NDR and start chats for recent ones we have not seen. Returns how many."""
    now = now or time.time()
    tms, tenant = runtime.client(config.TMS_API_KEY), runtime.tenant_of(config.TMS_API_KEY)
    fresh, page = [], 1
    while page:
        body = await tms.request("GET", "/v1/ndr", params={"status": "open", "page": page, "per_page": 50})
        fresh += [n for n in body["data"] if recent(n, now)
                  and not runtime.store.conversation_for_ndr(tenant, n["awb"], n["ndr_id"])]
        page = body.get("next_page")
        if page:
            await asyncio.sleep(page_pause)  # leave most of the rate limit for live chats
    for ndr in fresh[:config.INTAKE_MAX]:
        await runtime.start_conversation(config.TMS_API_KEY, ndr["awb"], once=True)
    return len(fresh[:config.INTAKE_MAX])


async def poller():
    while True:
        try:
            await scan()
        except Exception as e:
            print("poll failed:", type(e).__name__)
        await asyncio.sleep(config.POLL_SECONDS)


@router.post("/api/webhooks/tms/{secret}")
async def webhook(secret: str, request: Request):
    """The payload is only a hint: the NDR is always re-read from the TMS."""
    if not (config.WEBHOOK_SECRET and config.TMS_API_KEY
            and secrets.compare_digest(secret.encode(), config.WEBHOOK_SECRET.encode())):
        raise HTTPException(404)
    try:
        body = await request.json()
        awb = body.get("awb") or (body.get("data") or body.get("ndr"))["awb"]
    except (ValueError, KeyError, TypeError, AttributeError):
        raise HTTPException(400, "No awb in payload")
    task = asyncio.create_task(runtime.start_conversation(config.TMS_API_KEY, str(awb), once=True))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return {"ok": True}


_tasks = set()
