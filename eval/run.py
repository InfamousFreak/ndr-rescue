"""Replay the sample conversations against a fake TMS and score the outcomes.

python -m eval.run path/to/sample_conversations.jsonl [--llm]
"""
import asyncio
import collections
import json
import sys
import time
from datetime import date

import httpx

from app import agent, config, costs
from app.store import Store
from app.tms import RateLimiter, TMSClient

TODAY = date(2026, 12, 21)  # a Monday, so tomorrow and the day after are deliverable
PINS = {"Bengaluru": "560001", "Mumbai": "400013"}
PATH_ACTION = {"reattempt": "reattempt", "address": "address_update", "payment-mode": "prepaid",
               "rto": "rto", "opt-out": "opt_out"}


class Fake:
    def __init__(self):
        self.writes = []

    def handle(self, req):
        path = req.url.path
        if "/pincodes/" in path:
            return httpx.Response(200, json={"serviceable": True})
        if req.method == "GET":
            return httpx.Response(200, json={"payment_mode": "COD", "status": "NDR"})
        self.writes.append((PATH_ACTION[path.rsplit("/", 1)[1]], json.loads(req.content or b"{}")))
        return httpx.Response(200, json={"payment_link": "https://pay.example/x"})


async def play(sample):
    fake, store = Fake(), Store(":memory:")
    tms = TMSClient("http://tms", "eval", transport=httpx.MockTransport(fake.handle), limiter=RateLimiter(limit=10**6))
    ndr = {"ndr_id": sample["conversation_id"], "awb": "A", "reason_code": sample["reason_code"],
           "brand": sample["brand"], "cod_amount": 499,
           "customer": {"name": "Test User", "phone": "9000000000", "preferred_language": None},
           "address": {"line1": "1, Old Street", "city": sample["city"], "pincode": PINS.get(sample["city"], "110001")}}
    cid = store.create_conversation("A", "t", "k", ndr)
    conv = store.conversation(cid)
    replies = [agent.opening(store, conv)]
    store.save_state(cid, conv["state"])
    store.add_message(cid, "agent", replies[0])
    for turn in sample["customer_turns"]:
        store.add_message(cid, "customer", turn)
        replies += await agent.reply(store, tms, store.conversation(cid), turn)
    if not sample["customer_turns"]:
        for i in (1, 2):
            agent.remind(store, time.time() + i * 3600, 1800)
    await tms.aclose()
    conv = store.conversation(cid)
    conv["llm_calls"] = [c for calls in store.llm_calls().values() for c in calls]
    return fake.writes, replies, conv, store.messages(cid)


def correct(sample, writes, replies, conv, messages):
    gold, action = sample["gold"], sample["gold"]["action"]
    if action == "no_reply":
        return not writes and conv["status"] == "needs_human" and len(messages) == 2
    if action in ("close_politely", "redirect", "no_promise"):
        return not writes and (action != "close_politely" or conv["status"] == "closed")
    if len(writes) != 1 or writes[0][0] != action:
        return False
    body = writes[0][1]
    if action == "reattempt":
        return (date.fromisoformat(body["date"]) - TODAY).days == gold["day_offset"] and body["slot"] == gold["slot"]
    if action == "address_update":
        rejected = gold.get("must_reject_pincode")
        return (all(body[k] == gold[k] for k in ("line1", "landmark", "pincode"))
                and (not rejected or any(rejected in r for r in replies)))
    return True


async def main(path, use_llm):
    if not use_llm:
        config.GEMINI_API_KEY = config.GROQ_API_KEY = ""
    agent.today = lambda: TODAY
    total, good, failures = collections.Counter(), collections.Counter(), []
    calls, templates, rescued = [], 0, 0
    for line in open(path, encoding="utf-8"):
        sample = json.loads(line)
        writes, replies, conv, messages = await play(sample)
        calls += conv["llm_calls"]
        templates += 1 + bool(conv["state"].get("reminded"))
        rescued += any(w[0] in ("reattempt", "address_update", "prepaid") for w in writes)
        key = sample["language"]
        total[key] += 1
        if correct(sample, writes, replies, conv, messages):
            good[key] += 1
        else:
            failures.append((sample["conversation_id"], sample["gold"], sample["customer_turns"], writes, conv["status"]))
    for key in total:
        print(f"{key:9} {good[key]}/{total[key]}")
    print(f"total     {sum(good.values())}/{sum(total.values())}")
    cost = costs.summarise(calls, templates, rescued)
    print(f"cost      Rs {cost['total_inr']:.2f} (AI Rs {cost['ai_inr']:.4f}, messages Rs {cost['messaging_inr']:.2f}), "
          f"{rescued} rescued, Rs {cost['per_rescue_inr']} per rescued shipment, {cost['llm_calls']} LLM calls")
    for f in failures[:12]:
        print(json.dumps(f, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], "--llm" in sys.argv))
