import asyncio

import pytest
from fastapi.testclient import TestClient

from app import config, intake, main, runtime
from app.store import Store
from tests.fake_tms import make_client

OPS = ("ops", "pw")
NDR = {"ndr_id": "N1", "awb": "A1", "reason_code": "CUSTOMER_NOT_REACHABLE", "brand": "Plum", "cod_amount": 500,
       "attempted_at": "2026-12-26T10:00:00.000Z",
       "customer": {"name": "Asha Rao", "phone": "9000000001"}, "address": {"city": "Mumbai"}}


class Fake:
    def __init__(self):
        from tests.fake_tms import FakeTMS
        self.inner = FakeTMS()

    def handle(self, req):
        import httpx
        if req.url.path == "/v1/ndr":
            return httpx.Response(200, json={"data": [NDR], "next_page": None})
        return self.inner.handle(req)


@pytest.fixture
def web(monkeypatch):
    monkeypatch.setattr(runtime, "store", Store(":memory:"))
    monkeypatch.setattr(runtime, "_clients", {"key": make_client(Fake())})
    monkeypatch.setattr(runtime, "_locks", {})
    monkeypatch.setattr(config, "OPS_PASSWORD", "pw")
    monkeypatch.setattr(config, "EVAL_HOOKS", True)
    monkeypatch.setattr(config, "TMS_API_KEY", "key")
    return TestClient(main.app)


def start(web):
    return web.post("/api/eval/conversations", json={"awb": "A1", "tms_api_key": "key"}).json()["conversation_id"]


def test_console_needs_the_password(web):
    assert web.get("/api/ops/overview").status_code == 401
    assert web.get("/api/ops/overview", auth=("ops", "no")).status_code == 401
    assert web.get("/api/ops/overview", auth=OPS).status_code == 200


def test_takeover_silences_the_agent_but_not_stop(web):
    cid = start(web)
    base = f"/api/ops/conversations/{cid}"
    assert web.post(base + "/takeover", auth=OPS).status_code == 403  # no X-Ops header
    web.post(base + "/takeover", auth=OPS, headers={"X-Ops": "1"}, json={})
    assert web.post(f"/api/chat/{cid}", json={"text": "tomorrow evening"}).json() == {"messages": []}
    web.post(base + "/messages", auth=OPS, headers={"X-Ops": "1"}, json={"text": "Priya here"})
    assert web.get(f"/api/chat/{cid}").json()["messages"][-1]["sender"] == "ops"
    assert web.post(f"/api/chat/{cid}", json={"text": "STOP"}).json()["messages"]


def test_resolved_chat_counts_as_rescued(web):
    cid = start(web)
    for text in ("today evening", "yes"):
        web.post(f"/api/chat/{cid}", json={"text": text})
    data = web.get("/api/ops/overview", auth=OPS).json()
    assert data["metrics"]["rescued"] == 1 and data["metrics"]["rescued_pct"] == 100.0
    assert "api_key" not in web.get(f"/api/ops/conversations/{cid}", auth=OPS).json()


def test_polling_starts_each_ndr_once(web):
    now = 1798279500  # minutes after attempted_at
    assert asyncio.run(intake.scan(page_pause=0, now=now)) == 1
    assert asyncio.run(intake.scan(page_pause=0, now=now)) == 0


OPS_POST = {"auth": OPS, "headers": {"X-Ops": "1"}}


def settings(web, **change):
    body = {"tone": "formal", "actions": ["reattempt", "address", "prepaid", "rto"], "languages": ["en"]} | change
    return web.post("/api/ops/brands/Plum", json=body, **OPS_POST)


def test_cost_per_rescue_and_upcoming_delivery(web):
    cid = start(web)
    for text in ("today evening", "yes"):
        web.post(f"/api/chat/{cid}", json={"text": text})
    data = web.get("/api/ops/overview", auth=OPS).json()
    cost = data["metrics"]["cost"]
    assert cost["templates"] == 1 and cost["per_rescue_inr"] == 0.136
    assert data["upcoming"][0]["result"]["slot"] in ("morning", "afternoon", "evening")


def test_brand_rule_hands_a_blocked_action_to_ops(web):
    assert settings(web, actions=["reattempt"]).status_code == 200
    cid = start(web)
    web.post(f"/api/chat/{cid}", json={"text": "I never ordered this"})
    assert runtime.store.conversation(cid)["status"] == "needs_human"
    assert web.get("/api/ops/overview?status=attention", auth=OPS).json()["total"] == 1


def test_brand_tone_and_language(web):
    settings(web, tone="friendly", languages=["hi"])
    text = runtime.store.messages(start(web))[0]["text"]
    assert text.startswith("हेलो")


def test_brand_settings_are_validated(web):
    assert settings(web, languages=[]).status_code == 422
    assert settings(web, actions=["refund"]).status_code == 422
