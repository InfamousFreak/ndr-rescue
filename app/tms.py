"""TMS API client: rate limiting, retries with backoff, pagination."""
import asyncio
import random
import time
from collections import deque
from email.utils import parsedate_to_datetime

import httpx


class TMSError(Exception):
    """The TMS refused the request (4xx). Retrying will not help."""
    def __init__(self, status, code, message):
        super().__init__(f"{status} {code}: {message}")
        self.status, self.code, self.message = status, code, message


class TMSUnavailable(Exception):
    """Retries exhausted. For a write, the outcome is unknown."""


MAX_THROTTLE = 180.0  # longest one request will sit out 429s before giving up


def retry_after(response, default=5.0):
    """Seconds to wait. The header may be a number of seconds or an HTTP date."""
    value = response.headers.get("Retry-After", "")
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        return max(0.0, parsedate_to_datetime(value).timestamp() - time.time())
    except (TypeError, ValueError):
        return default


class RateLimiter:
    """Sliding window. Stays under the TMS limit of 30 requests per minute per key."""
    def __init__(self, limit=29, window=60.0, clock=time.monotonic, sleep=asyncio.sleep):
        self.limit, self.window, self.clock, self.sleep = limit, window, clock, sleep
        self.sent = deque()
        self.lock = asyncio.Lock()
        self.blocked_until = float("-inf")

    def pause(self, seconds):
        """The TMS said 429: hold every queued request, not only the one that was told."""
        self.blocked_until = max(self.blocked_until, self.clock() + seconds)

    async def acquire(self):
        async with self.lock:
            while True:
                now = self.clock()
                if now < self.blocked_until:
                    await self.sleep(self.blocked_until - now)
                    continue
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

    async def request(self, method, path, *, json=None, params=None, key=None, verify=None, attempts=None):
        """verify: for writes, run after a 5xx or timeout and before sending again.
        If it returns something, the write already landed and nothing more is sent.
        A 429 means the request was not processed, so it does not use up an attempt.
        """
        headers = {"Idempotency-Key": key} if key else {}
        attempts = attempts or self.attempts
        last, failures, throttled = "no attempt made", 0, 0.0
        while failures < attempts:
            await self.limiter.acquire()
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
                    wait = max(1.0, retry_after(r))
                    throttled += wait
                    if throttled > MAX_THROTTLE:
                        last = "429"
                        break
                    self.limiter.pause(wait)
                    continue
                elif r.status_code >= 500:
                    last = str(r.status_code)
                else:
                    try:
                        err = r.json()["error"]
                    except (ValueError, KeyError, TypeError):
                        err = {}
                    raise TMSError(r.status_code, err.get("code", ""), err.get("message", ""))
            failures += 1
            if failures < attempts:
                await self.sleep(min(8.0, 0.5 * 2 ** (failures - 1)) + random.uniform(0, 0.25))
                if verify and (found := await verify()):
                    return found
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

    async def shipment(self, awb, attempts=None):
        return await self.request("GET", f"/v1/shipments/{awb}", attempts=attempts)

    async def pincode(self, pincode):
        return await self.request("GET", f"/v1/pincodes/{pincode}")
