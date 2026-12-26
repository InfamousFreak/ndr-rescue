import asyncio

from app import writeback
from app.store import Store
from app.tms import RateLimiter
from tests.fake_tms import FakeTMS, make_client

SLOT = {"date": "2026-12-28", "slot": "morning"}
EVENING = {"date": "2026-12-28", "slot": "evening"}


def setup(faults=(), **kw):
    fake, store = FakeTMS(), Store(":memory:")
    fake.faults = list(faults)
    cid = store.create_conversation("A1", "t", "k", {"ndr_id": "N1"})
    return fake, store, store.conversation(cid), make_client(fake, **kw)


def run(store, tms, conv, params=SLOT):
    return asyncio.run(writeback.execute(store, tms, conv, "reattempt", params))


def test_lost_response_books_once():
    fake, store, conv, tms = setup(["lost"])
    assert run(store, tms, conv)["status"] == "done"
    assert len(fake.writes) == 1


def test_500_then_success():
    fake, store, conv, tms = setup(["500", "500"])
    assert run(store, tms, conv)["status"] == "done"
    assert len(fake.writes) == 1


def test_every_response_lost_is_confirmed_by_read():
    fake, store, conv, tms = setup(["lost"] * 5)
    assert run(store, tms, conv)["status"] == "done"
    assert len(fake.writes) == 1


def test_outage_stays_pending_then_reuses_key():
    fake, store, conv, tms = setup(["500"] * 2, attempts=2)
    assert run(store, tms, conv)["status"] == "pending"
    key = store.pending_writes()[0]["key"]
    assert run(store, tms, conv)["status"] == "done"
    assert list(fake.keys) == [key]
    assert len(fake.writes) == 1


def test_repeat_request_is_not_resent():
    fake, store, conv, tms = setup()
    run(store, tms, conv)
    run(store, tms, conv)
    assert len(fake.writes) == 1


def test_changing_back_to_first_slot_is_sent_again():
    fake, store, conv, tms = setup()
    for params in (SLOT, EVENING, SLOT):
        run(store, tms, conv, params)
    assert fake.shipment["next_attempt"] == SLOT
    assert len(fake.writes) == 3


def test_concurrent_duplicates_book_once():
    fake, store, conv, tms = setup()

    async def both():
        await asyncio.gather(*(writeback.execute(store, tms, conv, "reattempt", SLOT) for _ in range(3)))

    asyncio.run(both())
    assert len(fake.writes) == 1


def test_rate_limiter_waits_for_the_window():
    now = [0.0]

    async def sleep(s):
        now[0] += s

    limiter = RateLimiter(limit=2, window=60, clock=lambda: now[0], sleep=sleep)

    async def three():
        for _ in range(3):
            await limiter.acquire()

    asyncio.run(three())
    assert now[0] == 60
