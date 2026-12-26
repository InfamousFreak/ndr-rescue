import asyncio
import time
from datetime import date

import pytest

from app import agent, llm, nlu, pii
from app.store import Store
from tests.fake_tms import FakeTMS, make_client

SATURDAY = date(2026, 12, 26)


@pytest.fixture(autouse=True)
def fixed(monkeypatch):
    monkeypatch.setattr(agent, "today", lambda: SATURDAY)
    monkeypatch.setattr(llm.config, "GEMINI_API_KEY", "")
    monkeypatch.setattr(llm.config, "GROQ_API_KEY", "")


def start(reason="CUSTOMER_NOT_REACHABLE"):
    fake, store = FakeTMS(), Store(":memory:")
    ndr = {"ndr_id": "N1", "reason_code": reason, "brand": "Plum", "cod_amount": 500,
           "customer": {"name": "Asha Rao", "phone": "9000000001"},
           "address": {"line1": "1, Old Street", "city": "Mumbai", "pincode": "400013"}}
    cid = store.create_conversation("A1", "t", "k", ndr)
    store.add_message(cid, "agent", "hi")
    return fake, store, cid, make_client(fake)


def chat(store, tms, cid, *turns):
    async def go():
        return [await agent.reply(store, tms, store.conversation(cid), t) for t in turns]

    return asyncio.run(go())


def test_nothing_is_written_before_yes():
    fake, store, cid, tms = start()
    chat(store, tms, cid, "today evening")
    assert fake.writes == []
    chat(store, tms, cid, "yes")
    assert fake.writes == [("reattempt", {"date": "2026-12-26", "slot": "evening"})]


def test_sunday_offers_monday():
    fake, store, cid, tms = start()
    out = chat(store, tms, cid, "tomorrow morning")
    assert "Sunday" in out[0][0]
    chat(store, tms, cid, "yes")
    assert fake.writes[0][1]["date"] == "2026-12-28"


def test_stop_is_remembered_across_chats():
    fake, store, cid, tms = start()
    chat(store, tms, cid, "STOP")
    other = store.create_conversation("A2", "t", "k", store.conversation(cid)["ndr"])
    assert chat(store, tms, other, "hello") == [[]]


def test_reminder_once_then_ops():
    _, store, cid, _ = start()
    for i in (1, 2, 3):
        agent.remind(store, time.time() + i * 3600, 1800)
    assert len(store.messages(cid)) == 2
    assert store.conversation(cid)["status"] == "needs_human"


def test_address_never_reaches_the_llm(monkeypatch):
    async def boom(*_):
        raise AssertionError("address sent to LLM")

    monkeypatch.setattr(llm, "classify", boom)
    _, store, cid, tms = start("ADDRESS_ISSUE")
    chat(store, tms, cid, "behind the temple, Gandhi Nagar main road")


def test_masking():
    ndr = {"customer": {"name": "Asha Rao"}, "address": {"line1": "1, Old Street", "city": "Mumbai"}}
    out = pii.mask("Asha here, 98765 43210, 1, Old Street Mumbai 400013", ndr)
    assert not any(x in out for x in ("Asha", "43210", "Old Street", "Mumbai", "400013"))


def test_chatty_reschedule_is_not_read_as_an_address():
    fake, store, cid, tms = start()
    out = chat(store, tms, cid, "Sorry I was not at my house. Is it alright if you come today at 6pm", "yes")
    assert "pincode" not in out[0][0].lower()
    assert fake.writes == [("reattempt", {"date": "2026-12-26", "slot": "evening"})]


@pytest.mark.parametrize("text,line1", [
    ("Flat 302, Shanti Apartments", "Flat 302, Shanti Apartments"),
    ("My address is House no. 14, 2nd Cross", "House no. 14, 2nd Cross"),
    ("12, MG Road", "12, MG Road"),
    ("I will be at my house after 6 pm", None),
    ("not at the shop till 5, sorry", None)])
def test_house_number_detection(text, line1):
    assert nlu.parse_address(text).get("line1") == line1
