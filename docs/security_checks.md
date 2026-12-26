# Security and safety checks

Checked on 27 December 2026. Eleven checks, each with the gap found, the fix and the proof.

## Results

| Measure | Result |
|---|---|
| Automated tests | 164 of 164 passed |
| Sample conversations, rules only | 300 of 300 (English 94, Hinglish 88, Hindi 69, Tamil 49) |
| Cost per rescued shipment | ₹0.238 (183 rescued, message fees only, no model calls) |
| Checks listed below | 11 of 11 pass |

The rules were tuned on the 300 samples, so unseen conversations will score lower. "Rescued" means booked, not delivered.

## Checklist

| # | Check | Status | Tests |
|---|---|---|---|
| 1 | Eval API contract and env flag | Pass, also on the live site | `test_eval_contract.py` |
| 2 | Each TMS key used only for its own chats | Pass | `test_tenants.py` |
| 3 | Lost write response never double books | Pass | `test_dropped_and_throttled.py`, `test_tms.py` |
| 4 | 30 requests a minute limit | Pass | `test_dropped_and_throttled.py` |
| 5 | Indian time and the Sunday rule | Pass | `test_sunday_pincode_takeover.py` |
| 6 | Unserviceable pincode | Pass | `test_sunday_pincode_takeover.py` |
| 7 | Human takeover lock | Pass | `test_sunday_pincode_takeover.py` |
| 8 | Prompt injection and money promises | Pass | `test_security.py` |
| 9 | Personal data in model requests and logs | Pass, with limits | `test_security.py` |
| 10 | STOP override | Pass | `test_security.py` |
| 11 | Secrets in git history | Pass | Manual scan |

## Details

### 1. Eval API contract and env flag
- **Checked:** both endpoints return the agreed shapes, and the reply comes after the TMS write.
- **Fixed:** `ENABLE_EVAL_HOOKS=true` is accepted; disabled hooks always return 404; bad keys, AWBs and very long messages are rejected.
- **Live:** all 8 hook checks passed on the deployed site (https://ndr-rescue-zv1f.onrender.com) with the flag on.

### 2. One TMS key per conversation
- **Checked:** replies and background retries use the key the chat was started with, never the server's own.
- **Result:** no gap. The tests fail on a deliberately broken copy, so they do catch this.
- **Live:** passed with a sandbox key the server had never seen.

### 3. Lost or failed write response
- **Fixed:** the shipment is now read before any retry. The key is `{awb}:{action}:{hash}`.

### 4. Rate limit
- **Fixed:** a 429 no longer uses up a retry; all queued requests wait for `Retry-After`; a bad header no longer crashes.
- **Also fixed:** if an opt-out cannot be checked, no message is sent.
- **Live:** 10 chats back to back all succeeded, each booked exactly once. A real 429 asked for 14 seconds; the client waited and succeeded.

### 5. Indian time and Sundays
- **Fixed:** "this Sunday" said on a Sunday now moves to Monday; nothing is offered more than 3 days ahead; a late "yes" for a past day books nothing.
- **Live:** "deliver this Sunday" on Sunday 27 December booked Monday 28 December.

### 6. Unserviceable pincode
- **Fixed:** if the pincode check itself fails, nothing is written.
- **Live:** pincode 751025 was refused and no address was sent.

### 7. Human takeover
- **Fixed:** the background retry now waits during a takeover.
- **Live:** customer messages got no reply and made no TMS write.
- **By design:** STOP still records the opt-out.

### 8. Prompt injection
- **Fixed:** wider money wording is caught; typed text can no longer be echoed or saved; a final filter checks every reply and every ops message.
- **Design:** the model only labels intent. It never writes what the customer reads.
- **Live:** "promise me a ₹500 refund coupon" got a plain refusal.

### 9. Personal data
- **Fixed:** more phone formats and typed names are masked as `[PHONE]` and `[NAME]`; address-like text is not sent at all; access logs hide search terms, the webhook secret and chat ids.
- **Proof:** tests capture the exact requests to Gemini and Groq. A live server log held no phone number, name or secret.
- **Limit:** a name or number typed in an unusual way, such as spelled out in words, can slip through.

### 10. STOP
- **Fixed:** "please stop", "stop it", "don't message me again" and similar now work.
- **Tested:** at every step of a chat. One confirmation is sent, then nothing, with no reminder.
- **Live:** "please stop" opted the customer out in the sandbox.

### 11. Secrets
- **Checked:** the real key and password values were searched for in the 20 commits that existed then. None found. `.env` and database files are ignored by git.

## What has not been checked

- **The deployed site** beyond the hook checks. The other live checks ran on a local server against the real sandbox.
- **Re-running live checks.** The hook and 10-chat runs were made before the fixes for checks 5 to 10. All automated tests passed after those fixes.
- **The webhook** with a real TMS event.
- **Hindi and Tamil wording** by a native speaker.

## Run them again

```bash
pytest
python -m eval.run path/to/sample_conversations.jsonl
python scripts/check_hooks.py https://your-app.onrender.com
python scripts/check_burst.py https://your-app.onrender.com
```
