"""Check the eval hooks on a running server against the real TMS sandbox.

python scripts/check_hooks.py https://your-app.onrender.com   
It makes a new sandbox tenant each run. The server has never seen that key, so a pass also proves
the server uses the key it is sent and not the one in its own settings.
"""
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import config  # noqa: E402


def check(name, ok, detail=""):
    print("PASS" if ok else "FAIL", name, "" if ok else detail)
    if not ok:
        sys.exit(1)


def tms(key, method, path, **kw):
    for _ in range(6):  # the sandbox fails at random
        r = httpx.request(method, config.TMS_BASE_URL + path, timeout=40,
                          headers={"Authorization": f"Bearer {key}"} if key else {}, **kw)
        if r.status_code < 500:
            break
    r.raise_for_status()
    return r.json()


def main(base):
    key = tms(None, "POST", "/v1/sandbox/tenants", json={"name": "hook-check"})["api_key"]
    awb = tms(key, "POST", "/v1/sandbox/ndr", json={"reason_code": "CUSTOMER_NOT_REACHABLE", "language": "en",
                                               "customer_name": "Hook Check"})["awb"]
    web = httpx.Client(base_url=base.rstrip("/"), timeout=180)
    r = web.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": key})
    check("hooks are switched on", r.status_code != 404, "404: set ENABLE_EVAL_HOOKS=true on the server")
    check("start returns 200", r.status_code == 200, f"{r.status_code} {r.text[:200]}")
    body = r.json()
    check("start shape", set(body) == {"conversation_id", "messages"}, body)
    check("opening message sent", bool(body["messages"]),
          "empty messages list")
    url = f"/api/eval/conversations/{body['conversation_id']}/messages"
    for text in ("day after tomorrow evening", "yes"):
        r = web.post(url, json={"text": text})
        check(f"'{text}' returns messages", r.status_code == 200 and set(r.json()) == {"messages"}
              and all(set(m) == {"text"} for m in r.json()["messages"]), f"{r.status_code} {r.text[:200]}")
    # read the TMS at once, with no waiting: the write must already be there
    shipment = tms(key, "GET", f"/v1/shipments/{awb}")
    booked = [e for e in shipment["timeline"] if e["event"] == "REATTEMPT_SCHEDULED"]
    check("re-attempt is in the TMS when the reply arrives", bool(shipment["next_attempt"]), shipment)
    check("booked exactly once", len(booked) == 1, booked)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000")
