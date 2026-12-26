"""Ops console: list, filters, conversation view, takeover, metrics. Password protected."""
import secrets
import statistics

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel, Field

from . import agent, brands, config, costs, nlu, runtime
from .chat import STATIC, found
from .tms import TMSError, TMSUnavailable

RESCUE = ("reattempt", "address", "prepaid")
basic = HTTPBasic()


def auth(request: Request, creds: HTTPBasicCredentials = Depends(basic)):
    if not config.OPS_PASSWORD:
        raise HTTPException(503, "Set OPS_PASSWORD to use the console")
    if not secrets.compare_digest(creds.password.encode(), config.OPS_PASSWORD.encode()):
        raise HTTPException(401, "Wrong password", {"WWW-Authenticate": "Basic"})
    # browsers resend basic auth cross-site; a custom header cannot be forged by a plain form
    if request.method == "POST" and request.headers.get("x-ops") != "1":
        raise HTTPException(403, "Missing X-Ops header")


router = APIRouter(dependencies=[Depends(auth)])


def summary(conv):
    ndr = conv["ndr"]
    return {"id": conv["id"], "awb": conv["awb"], "brand": ndr.get("brand"), "reason": ndr.get("reason_code"),
            "name": ndr.get("customer", {}).get("name"), "language": conv["state"].get("lang"),
            "status": conv["status"], "outcome": conv["state"].get("outcome"), "created": conv["created"],
            "result": conv["state"].get("result"), "reminded": bool(conv["state"].get("reminded")),
            "key": (conv["tenant"], conv["awb"])}


ATTENTION = ("needs_human", "human", "write_pending")


def metrics(rows, resolved_at, llm_calls):
    contacted = [r for r in rows if r["status"] != "opted_out" or r["outcome"] == "opt_out"]
    done = [r for r in contacted if r["id"] in resolved_at]
    rescued = [r for r in done if r["outcome"] in RESCUE]
    times = [resolved_at[r["id"]] - r["created"] for r in done]
    calls = [c for key in {r["key"] for r in rows} for c in llm_calls.get(key, [])]
    templates = len(contacted) + sum(r["reminded"] for r in contacted)  # opening and reminder
    return {"contacted": len(contacted), "resolved": len(done), "rescued": len(rescued),
            "rescued_pct": round(100 * len(rescued) / len(contacted), 1) if contacted else 0,
            "median_resolve_seconds": round(statistics.median(times)) if times else None,
            "rto": sum(r["outcome"] == "rto" for r in done),
            "needs_human": sum(r["status"] in ("needs_human", "human") for r in rows),
            "opted_out": sum(r["status"] == "opted_out" for r in rows),
            "cost": costs.summarise(calls, templates, len(rescued))}


def public(row):
    return {k: v for k, v in row.items() if k != "key"}


@router.get("/console")
def page():
    return FileResponse(STATIC / "console.html")


@router.get("/api/ops/overview")
def overview(status: str = "", reason: str = "", brand: str = "", lang: str = "", q: str = ""):
    rows = [summary(c) for c in runtime.store.conversations()]
    wanted = {"status": status, "reason": reason, "brand": brand, "language": lang}

    def match(row, key, value):
        if key == "status" and value == "attention":
            return row["status"] in ATTENTION
        return row[key] == value

    shown = [r for r in rows if all(not v or match(r, k, v) for k, v in wanted.items())
             and (not q or q.lower() in f"{r['awb']} {r['name']}".lower())]
    resolved_at, calls = runtime.store.resolved_times(), runtime.store.llm_calls()
    by_reason = {name: metrics([r for r in shown if r["reason"] == name], resolved_at, calls)
                 for name in sorted({r["reason"] for r in shown})}
    upcoming = sorted((r for r in shown if r["outcome"] == "reattempt" and r["result"]),
                      key=lambda r: (r["result"]["date"], ["morning", "afternoon", "evening"].index(r["result"]["slot"])))
    return {"metrics": metrics(shown, resolved_at, calls), "by_reason": by_reason,
            "upcoming": [public(r) for r in upcoming][:100],
            "options": {k: sorted({r[k] for r in rows if r[k]}) for k in wanted},
            "attention": sum(r["status"] in ATTENTION for r in rows),
            "conversations": [public(r) for r in shown[:200]], "total": len(shown),
            "can_create": bool(config.TMS_API_KEY)}


class BrandSettings(BaseModel):
    tone: str
    actions: list[str]
    languages: list[str]


def brand_names():
    seen = {c["ndr"].get("brand") for c in runtime.store.conversations()}
    return sorted(set(brands.KNOWN) | {b for b in seen if b}, key=str.lower)


@router.get("/api/ops/brands")
def list_brands():
    return {"options": {"tone": brands.TONES, "actions": brands.ACTIONS, "languages": brands.LANGUAGES},
            "brands": {name: brands.get(runtime.store, name) for name in brand_names()}}


@router.post("/api/ops/brands/{name}")
def save_brand(name: str, body: BrandSettings):
    if name not in brand_names():
        raise HTTPException(404, "Unknown brand")
    if (body.tone not in brands.TONES or not set(body.actions) <= set(brands.ACTIONS)
            or not body.languages or not set(body.languages) <= set(brands.LANGUAGES)):
        raise HTTPException(422, "Pick a tone and at least one language")
    runtime.store.save_brand(name, body.model_dump())
    return {"ok": True}


@router.get("/api/ops/conversations/{cid}")
def detail(cid: str):
    conv = found(cid)
    address = conv["ndr"].get("address", {})
    phone = conv["ndr"].get("customer", {}).get("phone", "")
    return public(summary(conv)) | {
        "phone": "******" + phone[-4:], "cod_amount": conv["ndr"].get("cod_amount"),
        "address": ", ".join(str(v) for v in address.values() if v),
        "remark": conv["ndr"].get("courier_remark"),
        "messages": runtime.store.messages(cid),
        "timeline": runtime.store.timeline(conv["tenant"], conv["awb"])}


@router.post("/api/ops/conversations/{cid}/takeover")
async def takeover(cid: str):
    async with runtime.lock(cid):
        conv = found(cid)
        if conv["status"] == "opted_out":
            raise HTTPException(409, "Customer opted out")
        if conv["status"] != "human":
            conv["state"]["before_takeover"] = conv["status"]
            runtime.store.save_state(cid, conv["state"])
            runtime.store.set_status(cid, "human")
            runtime.store.add_event(conv["tenant"], conv["awb"], "human_takeover")
    return {"ok": True}


@router.post("/api/ops/conversations/{cid}/release")
async def release(cid: str):
    async with runtime.lock(cid):
        conv = found(cid)
        if conv["status"] == "human":
            conv["state"].pop("pending", None)  # the chat has moved on; do not act on an old question
            runtime.store.save_state(cid, conv["state"])
            runtime.store.set_status(cid, conv["state"].get("before_takeover", "open"))
            runtime.store.add_event(conv["tenant"], conv["awb"], "handed_back_to_agent")
    return {"ok": True}


class OpsMessage(BaseModel):
    text: str = Field(min_length=1, max_length=1000)


@router.post("/api/ops/conversations/{cid}/messages")
async def say(cid: str, body: OpsMessage):
    async with runtime.lock(cid):
        conv = found(cid)
        if conv["status"] != "human":
            raise HTTPException(409, "Take over the conversation first")
        if runtime.store.is_opted_out(conv["tenant"], agent.phone_hash(conv["ndr"])):
            raise HTTPException(409, "Customer opted out")
        if nlu.is_money_ask(body.text):
            raise HTTPException(422, "Messages cannot mention refunds, discounts or offers")
        runtime.store.add_message(cid, "ops", body.text)
    return {"ok": True}


class Demo(BaseModel):
    reason_code: str
    language: str


@router.post("/api/ops/demo")
async def demo(body: Demo):
    """Create a fresh sandbox NDR and start its chat, to try the agent as a customer."""
    if not config.TMS_API_KEY:
        raise HTTPException(503, "Set TMS_API_KEY to create test chats")
    try:
        ndr = await runtime.client(config.TMS_API_KEY).request(
            "POST", "/v1/sandbox/ndr", json={**body.model_dump(), "customer_name": "Test Customer"})
        cid, _ = await runtime.start_conversation(config.TMS_API_KEY, ndr["awb"])
    except (TMSError, TMSUnavailable) as e:
        raise HTTPException(502, str(e))
    return {"conversation_id": cid}
