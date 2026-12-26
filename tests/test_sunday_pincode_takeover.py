"""Sunday and IST dates, unserviceable pincodes, and the human takeover lock."""
import asyncio
from datetime import date, datetime, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from app import agent, config, llm, main, runtime, writeback
from app.store import Store
from app.tms import RateLimiter, TMSClient
from tests.fake_tms import FakeTMS, no_sleep

SUNDAY = date(2026, 12, 27)
OPS = {"auth": ("ops", "pw"), "headers": {"X-Ops": "1"}}


class Shop(FakeTMS):
    """FakeTMS plus the NDR and pincode endpoints."""
    def __init__(self):
        super().__init__()
        self.log, self.pincode_down = [], False

    def handle(self, req):
        path = req.url.path
        self.log.append(f"{req.method} {path}")
        if path == "/v1/ndr":
            return httpx.Response(200, json={"data": [{
                "ndr_id": "N1", "awb": "A1", "reason_code": "ADDRESS_ISSUE", "brand": "Plum", "cod_amount": 500,
                "customer": {"name": "Asha Rao", "phone": "9000000001"},
                "address": {"line1": "old", "city": "Mumbai", "pincode": "400013"}}]})
        if path.startswith("/v1/pincodes/"):
            if self.pincode_down:
                return httpx.Response(500)
            return httpx.Response(200, json={"valid": True, "serviceable": path.endswith("400013")})
        return super().handle(req)

    def posts(self):
        return [c for c in self.log if c.startswith("POST")]


@pytest.fixture
def shop(monkeypatch):
    tms = Shop()

    def build(base_url, api_key):
        return TMSClient("http://tms", api_key, transport=httpx.MockTransport(tms.handle), sleep=no_sleep,
                         limiter=RateLimiter(limit=1000))

    monkeypatch.setattr(runtime, "TMSClient", build)
    monkeypatch.setattr(runtime, "store", Store(":memory:"))
    monkeypatch.setattr(runtime, "_clients", {})
    monkeypatch.setattr(runtime, "_locks", {})
    monkeypatch.setattr(writeback, "_locks", type(writeback._locks)(asyncio.Lock))
    monkeypatch.setattr(config, "EVAL_HOOKS", True)
    monkeypatch.setattr(config, "OPS_PASSWORD", "pw")
    monkeypatch.setattr(config, "GEMINI_API_KEY", "")
    monkeypatch.setattr(config, "GROQ_API_KEY", "")
    monkeypatch.setattr(agent, "today", lambda: SUNDAY)
    return tms


web = TestClient(main.app)


def start():
    return web.post("/api/eval/conversations", json={"awb": "A1", "tms_api_key": "tms_k"}).json()["conversation_id"]


def send(cid, text):
    r = web.post(f"/api/eval/conversations/{cid}/messages", json={"text": text})
    return " ".join(m["text"] for m in r.json()["messages"])


def test_today_is_the_indian_date_not_the_utc_date(monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):  # Saturday 20:00 UTC is already Sunday in India
            return datetime(2026, 12, 26, 20, 0, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(agent, "datetime", Clock)
    assert agent.today() == SUNDAY


@pytest.mark.parametrize("text", ["deliver today evening", "deliver this Sunday evening", "sunday evening",
                                  "aaj shaam ko", "इस रविवार शाम", "இன்று மாலை"])
def test_sunday_is_moved_to_monday(shop, text):
    cid = start()
    assert "28/12" in send(cid, text)
    send(cid, "yes")
    assert shop.shipment["next_attempt"] == {"date": "2026-12-28", "slot": "evening"}


@pytest.mark.parametrize("text", ["deliver today", "deliver this Sunday"])
def test_sunday_without_a_time_says_so_and_offers_monday(shop, text):
    cid = start()
    reply = send(cid, text)
    assert "not deliver on Sunday" in reply and "28/12" in reply and not shop.posts()
    assert "28/12" in send(cid, "morning")


@pytest.mark.parametrize("text", ["next Sunday evening", "thursday evening", "saturday evening"])
def test_days_outside_the_window_are_refused_with_the_open_days(shop, text):
    reply = send(start(), text)
    assert "28/12, 29/12, 30/12" in reply and not shop.posts()


def test_sunday_named_on_thursday_cannot_stretch_to_a_fourth_day(shop, monkeypatch):
    monkeypatch.setattr(agent, "today", lambda: date(2026, 12, 31))  # Sunday +3, so Monday would be +4
    reply = send(start(), "sunday evening")
    assert "31/12, 01/01, 02/01" in reply and "04/01" not in reply


def test_yes_after_the_day_has_passed_books_nothing(shop, monkeypatch):
    cid = start()
    send(cid, "tomorrow evening")
    monkeypatch.setattr(agent, "today", lambda: date(2026, 12, 29))
    send(cid, "yes")
    assert not shop.posts()


@pytest.mark.parametrize("pincode", ["751025", "999999", "100000", "12345"])
def test_unserviceable_pincode_is_told_and_never_written(shop, pincode):
    cid = start()
    reply = send(cid, f"Flat 302, MG Road, {pincode}")
    assert "does not deliver" in reply and pincode in reply
    send(cid, "yes")
    assert not shop.posts()
    if len(pincode) == 6:
        assert f"GET /v1/pincodes/{pincode}" in shop.log


def test_failed_pincode_check_writes_nothing(shop):
    cid = start()
    shop.pincode_down = True
    assert "could not check" in send(cid, "Flat 302, MG Road, 400013")
    send(cid, "yes")
    assert not shop.posts()


def test_takeover_silences_the_agent(shop, monkeypatch):
    cid = start()
    send(cid, "tomorrow evening")  # a confirmation is waiting
    assert web.post(f"/api/ops/conversations/{cid}/takeover", **OPS).status_code == 200

    async def no_model(*args):
        raise AssertionError("the model must not be called during a takeover")

    monkeypatch.setattr(llm, "classify", no_model)
    before = len(shop.log)
    for text in ("yes", "come on tuesday evening", "cancel the order", "Flat 302, 400013", "hmm what"):
        assert send(cid, text) == ""
    assert len(shop.log) == before
    assert [m["text"] for m in runtime.store.messages(cid) if m["sender"] == "customer"][-1] == "hmm what"

    web.post(f"/api/ops/conversations/{cid}/release", **OPS)
    send(cid, "yes")  # the old question was dropped on hand back
    assert not shop.posts()


def test_stop_still_works_during_takeover(shop):
    cid = start()
    web.post(f"/api/ops/conversations/{cid}/takeover", **OPS)
    send(cid, "STOP")
    assert shop.posts() == ["POST /v1/shipments/A1/opt-out"]


def test_takeover_holds_back_a_pending_write_until_handed_back(shop):
    cid = start()
    send(cid, "tomorrow evening")
    shop.faults = ["500"] * 5
    send(cid, "yes")
    web.post(f"/api/ops/conversations/{cid}/takeover", **OPS)
    write = runtime.store.pending_writes()[0]
    before = len(shop.log)
    asyncio.run(runtime.retry_write(write))
    assert len(shop.log) == before and not shop.writes
    web.post(f"/api/ops/conversations/{cid}/release", **OPS)
    asyncio.run(runtime.retry_write(write))
    assert len(shop.writes) == 1
