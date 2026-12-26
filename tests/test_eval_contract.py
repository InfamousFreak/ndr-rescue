"""The graders' test hooks, exactly as the brief words them."""
import httpx
import pytest
from fastapi.testclient import TestClient

from app import agent, config, main, runtime
from app.store import Store
from tests.fake_tms import FakeTMS, make_client

START, KEY = "/api/eval/conversations", "tms_testkey"
NDR = {"ndr_id": "N1", "awb": "A1", "reason_code": "CUSTOMER_NOT_REACHABLE", "brand": "Plum", "cod_amount": 500,
       "customer": {"name": "Asha Rao", "phone": "9000000001"}, "address": {"city": "Mumbai"}}


class Fake(FakeTMS):
    def handle(self, req):
        if req.headers["Authorization"] != f"Bearer {KEY}":
            return httpx.Response(401, json={"error": {"code": "UNAUTHORIZED"}})
        if req.url.path == "/v1/ndr":
            return httpx.Response(200, json={"data": [NDR] if req.url.params["awb"] == "A1" else []})
        return super().handle(req)


@pytest.fixture
def fake(monkeypatch):
    tms = Fake()
    monkeypatch.setattr(runtime, "store", Store(":memory:"))
    monkeypatch.setattr(runtime, "_locks", {})
    monkeypatch.setattr(runtime, "_clients", {})
    monkeypatch.setattr(runtime, "client", lambda key: make_client_for(tms, key))
    monkeypatch.setattr(config, "EVAL_HOOKS", True)
    monkeypatch.setattr(config, "GEMINI_API_KEY", "")
    monkeypatch.setattr(config, "GROQ_API_KEY", "")
    return tms


def make_client_for(tms, key):
    client = make_client(tms)
    client.http.headers["Authorization"] = f"Bearer {key}"
    return client


web = TestClient(main.app, raise_server_exceptions=False)


def start(**change):
    return web.post(START, json={"awb": "A1", "tms_api_key": KEY} | change)


def send(cid, text):
    return web.post(f"{START}/{cid}/messages", json={"text": text})


def assert_messages(body):
    assert all(set(m) == {"text"} and isinstance(m["text"], str) and m["text"] for m in body["messages"])


def test_start_returns_exactly_the_contract(fake):
    r = start()
    assert r.status_code == 200 and set(r.json()) == {"conversation_id", "messages"}
    assert isinstance(r.json()["conversation_id"], str) and r.json()["messages"]
    assert_messages(r.json())


def test_message_returns_exactly_the_contract(fake):
    r = send(start().json()["conversation_id"], "today evening")
    assert r.status_code == 200 and set(r.json()) == {"messages"}
    assert_messages(r.json())


@pytest.mark.parametrize("faults", [[], ["lost"], ["500", "500"], ["500", "lost"]])
def test_write_is_finished_once_before_the_reply(fake, faults):
    cid = start().json()["conversation_id"]
    send(cid, "today evening")
    fake.faults = list(faults)
    r = send(cid, "yes")
    assert r.status_code == 200
    assert len(fake.writes) == 1 and fake.shipment["next_attempt"]["slot"] == "evening"
    assert runtime.store.pending_writes() == []


@pytest.mark.parametrize("value,on", [("1", True), ("true", True), ("TRUE", True), ("yes", True),
                                      ("0", False), ("false", False), ("", False)])
@pytest.mark.parametrize("name", ["EVAL_HOOKS", "ENABLE_EVAL_HOOKS"])
def test_env_flag(monkeypatch, name, value, on):
    for other in ("EVAL_HOOKS", "ENABLE_EVAL_HOOKS"):
        monkeypatch.delenv(other, raising=False)
    monkeypatch.setenv(name, value)
    assert config.eval_hooks_enabled() is on


@pytest.mark.parametrize("path,body", [(START, {"awb": "A1", "tms_api_key": KEY}), (START, {}),
                                       (f"{START}/abc/messages", {"text": "hi"}), (f"{START}/abc/messages", {})])
def test_hooks_are_invisible_when_off(fake, monkeypatch, path, body):
    monkeypatch.setattr(config, "EVAL_HOOKS", False)
    assert web.post(path, json=body).status_code == 404


@pytest.mark.parametrize("change,status", [
    ({"tms_api_key": "tms_wrong"}, 401),
    ({"tms_api_key": "bad\nheader: x"}, 422),
    ({"tms_api_key": "क" * 5}, 422),
    ({"tms_api_key": ""}, 422),
    ({"awb": "../v1/sandbox/tenants"}, 422),
    ({"awb": "A1?x=1"}, 422),
    ({"awb": "NOPE"}, 404),
])
def test_start_rejects_bad_input(fake, change, status):
    assert start(**change).status_code == status


def test_messages_rejects_bad_input(fake):
    cid = start().json()["conversation_id"]
    assert send("unknown", "hi").status_code == 404
    assert send(cid, "").status_code == 422
    assert send(cid, "x" * 5000).status_code == 422
