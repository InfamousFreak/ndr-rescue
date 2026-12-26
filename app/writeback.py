"""Idempotent write-backs.

Order of play for every write:
  1. Derive a key from the decision itself, so a retry always reuses it.
  2. Record the intent in the outbox before sending anything.
  3. Read the shipment: if it already shows the result, do not send.
  4. Send with the key. After a 5xx or timeout, read the shipment before sending again
     (same key), and stop if the write already landed.
  5. If still unsure, read the shipment again; otherwise leave it pending for the worker.
"""
import asyncio
import hashlib
import json
from collections import defaultdict

from .tms import TMSError, TMSUnavailable

PATHS = {"reattempt": "reattempt", "address": "address", "prepaid": "payment-mode",
         "rto": "rto", "opt_out": "opt-out"}

_locks = defaultdict(asyncio.Lock)  # one write at a time per shipment


def applied(action, params, shipment):
    """Does the shipment already show the result of this write?"""
    if action == "reattempt":
        nxt = shipment.get("next_attempt") or {}
        return nxt.get("date") == params["date"] and nxt.get("slot") == params["slot"]
    if action == "address":
        addr = shipment.get("address") or {}
        return all(addr.get(k) == v for k, v in params.items())
    if action == "prepaid":
        return str(shipment.get("payment_mode", "")).startswith("PREPAID")
    if action == "rto":
        return shipment.get("status") == "RTO_CONFIRMED"
    if action == "opt_out":
        return bool(shipment.get("opted_out"))
    raise ValueError(action)


def idempotency_key(tenant, awb, ndr_id, action, params, revision):
    """{awb}:{action}:{hash}: the same decision always gives the same key."""
    raw = json.dumps([tenant, awb, ndr_id, action, params, revision], sort_keys=True)
    return f"{awb}:{action}:{hashlib.sha256(raw.encode()).hexdigest()[:32]}"


async def execute(store, tms, conv, action, params):
    """Returns {"status": "done"|"pending"|"rejected", "shipment": ..., "code": ...}."""
    tenant, awb = conv["tenant"], conv["awb"]
    canonical = json.dumps(params, sort_keys=True)
    async with _locks[(tenant, awb)]:
        last = store.latest_write(tenant, awb, action)
        if last and last["params"] == canonical and last["status"] != "rejected":
            key = last["key"]
            if last["status"] == "done":
                return {"status": "done", "shipment": json.loads(last["response"])}
        else:
            # revision lets A -> B -> A send A again instead of replaying the first A
            revision = store.count_writes(tenant, awb, action)
            key = idempotency_key(tenant, awb, conv["ndr"]["ndr_id"], action, params, revision)
            store.save_write(key, tenant, awb, conv["id"], action, canonical)
        return await send(store, tms, tenant, awb, key, action, params)


async def send(store, tms, tenant, awb, key, action, params):
    def done(shipment, how):
        store.finish_write(key, "done", shipment)
        store.add_event(tenant, awb, f"tms_{action}", how)
        return {"status": "done", "shipment": shipment}

    async def check():
        try:
            shipment = await tms.shipment(awb, attempts=2)  # short: these eat the rate limit
        except (TMSUnavailable, TMSError):
            return None
        return shipment if applied(action, params, shipment) else None

    if shipment := await check():
        return done(shipment, "already applied")
    try:
        body = params if action != "opt_out" else {}
        landed = []

        async def verify():
            if shipment := await check():
                landed.append(shipment)
            return shipment

        result = await tms.request("POST", f"/v1/shipments/{awb}/{PATHS[action]}", json=body, key=key, verify=verify)
        return done(result, "confirmed by read" if landed else "written")
    except TMSError as e:
        store.finish_write(key, "rejected")
        store.add_event(tenant, awb, f"tms_{action}_rejected", e.code)
        return {"status": "rejected", "code": e.code}
    except TMSUnavailable:
        if shipment := await check():
            return done(shipment, "confirmed by read")
        store.add_event(tenant, awb, f"tms_{action}_pending")
        return {"status": "pending"}
