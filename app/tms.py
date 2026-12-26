"""TMS API client: rate limiting, retries with backoff, pagination."""
import asyncio
import random
import time
from collections import deque

import httpx


class TMSError(Exception):
    """The TMS refused the request (4xx). Retrying will not help."""
    def __init__(self, status, code, message):
        super().__init__(f"{status} {code}: {message}")
        self.status, self.code, self.message = status, code, message


class TMSUnavailable(Exception):
    """Retries exhausted. For a write, the outcome is unknown."""


class RateLimiter:
    """Sliding window. Stays under the TMS limit of 30 requests per minute per key."""
    def __init__(self, limit=29, window=60.0, clock=time.monotonic, sleep=asyncio.sleep):
        self.limit, self.window, self.clock, self.sleep = limit, window, clock, sleep
        self.sent = deque()
        self.lock = asyncio.Lock()

    async def acquire(self):
        async with self.lock:
            while True:
                now = self.clock()
                while self.sent and now - self.sent[0] >= self.window:
                    self.sent.popleft()
                if len(self.sent) < self.limit:
                    self.sent.append(now)
                    return
                await self.sleep(self.window - (now - self.sent[0]))


_limiters: dict[str, RateLimiter] = {}  # one per API key, shared by all clients


class TMSClient:
    def __init__(self, base_url, api_key, *, transport=None, limiter=None,
                 sleep=asyncio.sleep, attempts=5, timeout=15.0):
        self.sleep, self.attempts = sleep, attempts
        self.limiter = limiter or _limiters.setdefault(api_key, RateLimiter())
        self.http = httpx.AsyncClient(
            base_url=base_url, transport=transport, timeout=timeout,
            headers={"Authorization": f"Bearer {api_key}"})

    async def aclose(self):
        await self.http.aclose()

    async def request(self, method, path, *, json=None, params=None, key=None):
        headers = {"Idempotency-Key": key} if key else {}
        last = "no attempt made"
        for attempt in range(self.attempts):
            await self.limiter.acquire()
            wait = min(8.0, 0.5 * 2 ** attempt) + random.uniform(0, 0.25)
            try:
                r = await self.http.request(method, path, json=json, params=params, headers=headers)
            except httpx.TransportError as e:  # includes timeouts and dropped responses
                last = type(e).__name__
            else:
                if r.status_code < 400:
                    try:
                        return r.json()
                    except ValueError:
                        last = "unreadable response"
                elif r.status_code == 429:
                    last, wait = "429", float(r.headers.get("Retry-After", wait))
                elif r.status_code >= 500:
                    last = str(r.status_code)
                else:
                    try:
                        err = r.json()["error"]
                    except (ValueError, KeyError, TypeError):
                        err = {}
                    raise TMSError(r.status_code, err.get("code", ""), err.get("message", ""))
            if attempt + 1 < self.attempts:
                await self.sleep(wait)
        raise TMSUnavailable(f"{method} {path}: {last}")

    async def ndr_by_awb(self, awb):
        data = (await self.request("GET", "/v1/ndr", params={"awb": awb}))["data"]
        return data[0] if data else None

    async def iter_ndrs(self, status="open", per_page=50):
        page = 1
        while page:
            body = await self.request("GET", "/v1/ndr", params={"status": status, "page": page, "per_page": per_page})
            for item in body["data"]:
                yield item
            page = body.get("next_page")

    async def shipment(self, awb):
        return await self.request("GET", f"/v1/shipments/{awb}")

    async def pincode(self, pincode):
        return await self.request("GET", f"/v1/pincodes/{pincode}")
