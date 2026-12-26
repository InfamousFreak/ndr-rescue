"""Ten chats back to back against a running server and the real sandbox (takes a few minutes).

python scripts/check_burst.py https://your-app.onrender.com
Before starting, it uses up the key's 30 requests itself, to try to make the server meet a real 429.
"""
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scripts.check_hooks import check, tms  # noqa: E402
from app import config  # noqa: E402


def paced(key, method, path, **kw):
    time.sleep(2.2)  # the script's own setup and checks stay under the limit
    return tms(key, method, path, **kw)


def main(base):
    key = tms(None, "POST", "/v1/sandbox/tenants", json={"name": "burst-check"})["api_key"]
    print("creating 10 test shipments...")
    awbs = [paced(key, "POST", "/v1/sandbox/ndr", json={
        "reason_code": "CUSTOMER_NOT_REACHABLE", "language": "en", "customer_name": "Burst Check"})["awb"]
        for _ in range(10)]
    codes = [httpx.get(f"{config.TMS_BASE_URL}/v1/shipments/{awbs[0]}", timeout=40,
                       headers={"Authorization": f"Bearer {key}"}).status_code for _ in range(35)]
    print(f"used up the budget: {codes.count(429)} of 35 direct reads got 429")
    web = httpx.Client(base_url=base.rstrip("/"), timeout=300)
    began, chats = time.time(), []
    for n, awb in enumerate(awbs, 1):
        r = web.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": key})
        check(f"start {n}/10 ({time.time() - began:.0f}s)", r.status_code == 200 and r.json()["messages"],
              f"{r.status_code} {r.text[:200]}")
        chats.append(r.json()["conversation_id"])
    for n, cid in enumerate(chats, 1):
        for text in ("day after tomorrow evening", "yes"):
            r = web.post(f"/api/eval/conversations/{cid}/messages", json={"text": text})
            check(f"chat {n} '{text}' ({time.time() - began:.0f}s)", r.status_code == 200,
                  f"{r.status_code} {r.text[:200]}")
    print("waiting a minute, then reading every shipment...")
    time.sleep(61)
    for n, awb in enumerate(awbs, 1):
        timeline = paced(key, "GET", f"/v1/shipments/{awb}")["timeline"]
        booked = [e for e in timeline if e["event"] == "REATTEMPT_SCHEDULED"]
        check(f"shipment {n} booked exactly once", len(booked) == 1, booked)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000")
