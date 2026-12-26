"""In-memory TMS with fault injection, mirroring the sandbox's observed behaviour."""
import json

import httpx

from app.tms import RateLimiter, TMSClient


class FakeTMS:
    def __init__(self):
        self.shipment = {"awb": "A1", "status": "NDR", "payment_mode": "COD", "next_attempt": None,
                         "address": {}, "opted_out": False}
        self.writes, self.keys, self.faults = [], {}, []

    def handle(self, req):
        if req.method == "GET":
            return httpx.Response(200, json=self.shipment)
        fault = self.faults.pop(0) if self.faults else None
        if fault == "500":            # failed before applying
            return httpx.Response(500)
        key = req.headers.get("Idempotency-Key")
        if key not in self.keys:
            action = req.url.path.rsplit("/", 1)[1]
            body = json.loads(req.content or b"{}")
            self.writes.append((action, body))
            if action == "reattempt":
                self.shipment |= {"status": "REATTEMPT_SCHEDULED", "next_attempt": body}
            elif action == "opt-out":
                self.shipment["opted_out"] = True
            self.keys[key] = dict(self.shipment)
        if fault == "lost":           # applied, but the response never arrives
            raise httpx.ReadTimeout("lost", request=req)
        return httpx.Response(200, json=self.keys[key])


async def no_sleep(_):
    pass


def make_client(fake, **kw):
    return TMSClient("http://tms", "k", transport=httpx.MockTransport(fake.handle),
                     limiter=RateLimiter(limit=1000), sleep=no_sleep, **kw)
