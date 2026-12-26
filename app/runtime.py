"""Shared state and the two things every entry point does: start a chat, deliver a message."""
import asyncio
import hashlib
import json
import time

from . import agent, config, writeback
from .store import Store
from .tms import TMSClient, TMSError, TMSUnavailable

store = Store(config.DB_PATH)
_clients: dict[str, TMSClient] = {}
_locks: dict[str, asyncio.Lock] = {}


def client(api_key):
    if api_key not in _clients:
        _clients[api_key] = TMSClient(config.TMS_BASE_URL, api_key)
    return _clients[api_key]


def lock(name):
    return _locks.setdefault(name, asyncio.Lock())


def tenant_of(api_key):
    return hashlib.sha256(api_key.encode()).hexdigest()[:16]


async def start_conversation(api_key, awb, *, once=False):
    """Returns (conversation_id, messages), or None if there is no NDR for the AWB.

    once=True skips an NDR that already has a conversation (polling and webhooks).
    """
    tms, tenant = client(api_key), tenant_of(api_key)
    async with lock(f"start:{tenant}:{awb}"):
        ndr = await tms.ndr_by_awb(awb)
        if not ndr:
            return None
        if once and (cid := store.conversation_for_ndr(tenant, awb, ndr["ndr_id"])):
            return cid, []
        opted_out = store.is_opted_out(tenant, agent.phone_hash(ndr))
        if not opted_out:
            try:
                opted_out = (await tms.shipment(awb)).get("opted_out", False)
            except TMSError:
                pass  # TMSUnavailable is left to fail: never message someone we could not check
        cid = store.create_conversation(awb, tenant, api_key, ndr)
        if opted_out:
            store.set_status(cid, "opted_out")
            store.add_event(tenant, awb, "not_contacted", "opted out")
            return cid, []
        conv = store.conversation(cid)
        text = agent.opening(store, conv)
        store.save_state(cid, conv["state"])
        store.add_message(cid, "agent", text)
        store.add_event(tenant, awb, "conversation_started", ndr["reason_code"])
        return cid, [text]


async def deliver(cid, text):
    """One customer message in, the agent's replies out. None if the conversation is unknown."""
    async with lock(cid):
        conv = store.conversation(cid)
        if not conv:
            return None
        store.add_message(cid, "customer", text)
        replies = await agent.reply(store, client(conv["api_key"]), conv, text)
        for r in replies:
            store.add_message(cid, "agent", r)
        return replies


async def retry_pending(interval=30):
    """Finish writes that were still uncertain, reusing their original keys."""
    while True:
        await asyncio.sleep(interval)
        for w in store.pending_writes():
            try:
                await retry_write(w)
            except Exception as e:  # keep the worker alive
                print("retry_pending failed:", type(e).__name__)


async def retry_write(w):
    async with lock(w["conversation_id"]):  # so a takeover cannot slip in halfway
        conv = store.conversation(w["conversation_id"])
        if conv["status"] == "human" and w["action"] != "opt_out":
            return  # a person has the chat; this waits until it is handed back
        result = await writeback.send(store, client(w["api_key"]), w["tenant"], w["awb"], w["key"],
                                      w["action"], json.loads(w["params"]))
        if conv["status"] == "write_pending" and result["status"] != "pending":
            done = result["status"] == "done"
            store.set_status(conv["id"], "resolved" if done else "needs_human")
            if done:
                store.mark_resolved(conv["id"])


async def reminders(interval=30):
    while True:
        await asyncio.sleep(interval)
        try:
            agent.remind(store, time.time(), config.REMINDER_MINUTES * 60)
        except Exception as e:
            print("reminders failed:", type(e).__name__)
