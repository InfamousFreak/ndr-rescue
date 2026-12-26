"""Every TMS call for a conversation must use the key that conversation was started with."""
import asyncio

import httpx
import pytest
from fastapi.testclient import TestClient

from app import config, main, runtime
from app.store import Store
from app.tms import RateLimiter, TMSClient
from tests.fake_tms import FakeTMS, no_sleep

START = "/api/eval/conversations"
ENV_KEY, KEY_A, KEY_B = "tms_from_env", "tms_grader_a", "tms_grader_b"
# same AWB, NDR id and phone in every tenant, so only the key can tell them apart
NDR = {"ndr_id": "N1", "awb": "A1", "reason_code": "CUSTOMER_NOT_REACHABLE", "brand": "Plum", "cod_amount": 500,
       "customer": {"name": "Asha Rao", "phone": "9000000001"}, "address": {"city": "Mumbai"}}


class Tenant(FakeTMS):
    def __init__(self):
        super().__init__()
        self.calls = 0

    def handle(self, req):
        self.calls += 1
        if req.url.path == "/v1/ndr":
            return httpx.Response(200, json={"data": [NDR]})
        return super().handle(req)


@pytest.fixture
def tenants(monkeypatch):
    by_key = {k: Tenant() for k in (ENV_KEY, KEY_A, KEY_B)}

    def route(req):
        return by_key[req.headers["Authorization"].removeprefix("Bearer ")].handle(req)

    def build(base_url, api_key):  # the real client and runtime.client, only the network is fake
        return TMSClient("http://tms", api_key, transport=httpx.MockTransport(route),
                         limiter=RateLimiter(limit=1000), sleep=no_sleep)

    monkeypatch.setattr(runtime, "TMSClient", build)
    monkeypatch.setattr(runtime, "store", Store(":memory:"))
    monkeypatch.setattr(runtime, "_clients", {})
    monkeypatch.setattr(runtime, "_locks", {})
    monkeypatch.setattr(config, "TMS_API_KEY", ENV_KEY)
    monkeypatch.setattr(config, "EVAL_HOOKS", True)
    monkeypatch.setattr(config, "GEMINI_API_KEY", "")
    monkeypatch.setattr(config, "GROQ_API_KEY", "")
    return by_key


web = TestClient(main.app)


def start(key):
    return web.post(START, json={"awb": "A1", "tms_api_key": key}).json()


def send(cid, text):
    return web.post(f"{START}/{cid}/messages", json={"text": text}).json()


def test_interleaved_chats_write_only_to_their_own_tenant(tenants):
    a, b = start(KEY_A)["conversation_id"], start(KEY_B)["conversation_id"]
    send(a, "today evening")
    send(b, "today afternoon")
    send(b, "yes")
    send(a, "yes")
    assert tenants[KEY_A].shipment["next_attempt"]["slot"] == "evening"
    assert tenants[KEY_B].shipment["next_attempt"]["slot"] == "afternoon"
    assert len(tenants[KEY_A].writes) == len(tenants[KEY_B].writes) == 1
    assert tenants[ENV_KEY].calls == 0


def test_background_retry_uses_the_conversations_key(tenants):
    cid = start(KEY_A)["conversation_id"]
    send(cid, "today evening")
    tenants[KEY_A].faults = ["500"] * 5  # every attempt fails, so the write is left pending
    send(cid, "yes")
    assert runtime.store.pending_writes() and not tenants[KEY_A].writes

    async def run_worker_briefly():
        worker = asyncio.create_task(runtime.retry_pending(interval=0.01))
        await asyncio.sleep(0.2)
        worker.cancel()

    asyncio.run(run_worker_briefly())
    assert runtime.store.pending_writes() == [] and len(tenants[KEY_A].writes) == 1
    assert tenants[KEY_B].calls == tenants[ENV_KEY].calls == 0


def test_stop_opts_out_only_in_that_tenant(tenants):
    send(start(KEY_A)["conversation_id"], "STOP")
    assert tenants[KEY_A].shipment["opted_out"]
    assert not tenants[KEY_B].shipment["opted_out"]
    assert start(KEY_A)["messages"] == []
    assert start(KEY_B)["messages"]
    assert tenants[ENV_KEY].calls == 0
