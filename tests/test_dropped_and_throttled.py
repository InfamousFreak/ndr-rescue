"""Dropped write responses, and a burst of chats against the 30 requests a minute limit."""
import asyncio
import re
from email.utils import formatdate

import httpx
import pytest
from fastapi.testclient import TestClient

from app import config, main, runtime, writeback
from app.store import Store
from app.tms import RateLimiter, TMSClient, TMSUnavailable
from tests.fake_tms import FakeTMS, make_client, no_sleep

SLOT = {"date": "2026-12-29", "slot": "evening"}


class Logged(FakeTMS):
    def __init__(self):
        super().__init__()
        self.log, self.sent_keys = [], []

    def handle(self, req):
        self.log.append(req.method)
        if req.method == "POST":
            self.sent_keys.append(req.headers.get("Idempotency-Key"))
        return super().handle(req)


def write(faults):
    fake, store = Logged(), Store(":memory:")
    fake.faults = list(faults)
    cid = store.create_conversation("A1", "t", "k", {"ndr_id": "N1"})
    result = asyncio.run(writeback.execute(store, make_client(fake), store.conversation(cid), "reattempt", SLOT))
    return fake, result


@pytest.mark.parametrize("fault", ["lost", "500"])
def test_shipment_is_read_before_any_retry(fault):
    fake, result = write([fault])
    assert result["status"] == "done" and len(fake.writes) == 1
    first = fake.log.index("POST")
    assert fake.log[first + 1] == "GET"
    # lost = applied but no reply, so the read must stop a second POST
    assert fake.log.count("POST") == (1 if fault == "lost" else 2)


def test_key_is_awb_action_hash_and_stays_the_same():
    first, second = write([])[0], write(["500", "500"])[0]
    assert re.fullmatch(r"A1:reattempt:[0-9a-f]{32}", first.sent_keys[0])
    assert set(second.sent_keys) == set(first.sent_keys)


class Limited:
    """Many shipments behind one key that allows 30 requests a minute, on a fake clock."""
    def __init__(self):
        self.now, self.hits, self.rejected, self.shipments = 0.0, [], 0, {}

    async def sleep(self, seconds):
        self.now += seconds

    def handle(self, req):
        self.hits = [t for t in self.hits if self.now - t < 60]
        if len(self.hits) >= 30:
            self.rejected += 1
            return httpx.Response(429, headers={"Retry-After": str(int(61 - (self.now - self.hits[0])))})
        self.hits.append(self.now)
        if req.url.path == "/v1/ndr":
            awb = req.url.params["awb"]
            return httpx.Response(200, json={"data": [{
                "ndr_id": "N" + awb, "awb": awb, "reason_code": "CUSTOMER_NOT_REACHABLE", "brand": "Plum",
                "cod_amount": 500, "customer": {"name": "Asha Rao", "phone": "9" + awb},
                "address": {"city": "Mumbai"}}]})
        awb = req.url.path.split("/")[3]
        return self.shipments.setdefault(awb, FakeTMS()).handle(req)


@pytest.fixture
def limited(monkeypatch):
    tms = Limited()
    limiter = RateLimiter(clock=lambda: tms.now, sleep=tms.sleep)  # the real default limit

    def build(base_url, api_key):
        return TMSClient("http://tms", api_key, transport=httpx.MockTransport(tms.handle),
                         limiter=limiter, sleep=no_sleep)

    monkeypatch.setattr(runtime, "TMSClient", build)
    monkeypatch.setattr(runtime, "store", Store(":memory:"))
    monkeypatch.setattr(runtime, "_clients", {})
    monkeypatch.setattr(runtime, "_locks", {})
    monkeypatch.setattr(writeback, "_locks", type(writeback._locks)(asyncio.Lock))
    monkeypatch.setattr(config, "EVAL_HOOKS", True)
    monkeypatch.setattr(config, "GEMINI_API_KEY", "")
    monkeypatch.setattr(config, "GROQ_API_KEY", "")
    return tms


def ten_chats(tms):
    web = TestClient(main.app)
    for n in range(10):
        start = web.post("/api/eval/conversations", json={"awb": f"90000000{n}", "tms_api_key": "tms_k"})
        assert start.status_code == 200 and start.json()["messages"], start.text
        for text in ("day after tomorrow evening", "yes"):
            url = f"/api/eval/conversations/{start.json()['conversation_id']}/messages"
            assert web.post(url, json={"text": text}).status_code == 200
    assert [len(s.writes) for s in tms.shipments.values()] == [1] * 10


def test_ten_chats_back_to_back_never_hit_the_limit(limited):
    ten_chats(limited)
    assert limited.rejected == 0 and limited.now >= 60  # it queued instead


def test_ten_chats_survive_someone_else_using_up_the_budget(limited):
    limited.hits = [0.0] * 30
    ten_chats(limited)
    assert limited.rejected == 1  # one 429, then everything waited for Retry-After


@pytest.mark.parametrize("header", ["2", formatdate(usegmt=True), "soon", None])
def test_many_429s_do_not_use_up_the_attempts(header):
    now, replies = [0.0], [429] * 8 + [200]

    async def sleep(seconds):
        now[0] += seconds

    def handle(req):
        status = replies.pop(0)
        return httpx.Response(status, json={}, headers={"Retry-After": header} if header else {})

    tms = TMSClient("http://tms", "k", transport=httpx.MockTransport(handle), sleep=no_sleep, attempts=2,
                    limiter=RateLimiter(clock=lambda: now[0], sleep=sleep))
    assert asyncio.run(tms.shipment("A1")) == {} and now[0] >= 8


def test_gives_up_cleanly_if_throttled_forever():
    now = [0.0]

    async def sleep(seconds):
        now[0] += seconds

    tms = TMSClient("http://tms", "k", sleep=no_sleep, limiter=RateLimiter(clock=lambda: now[0], sleep=sleep),
                    transport=httpx.MockTransport(lambda r: httpx.Response(429, headers={"Retry-After": "60"})))
    with pytest.raises(TMSUnavailable):
        asyncio.run(tms.shipment("A1"))
    assert now[0] <= 180
