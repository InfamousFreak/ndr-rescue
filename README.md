# Dellivery NDR rescue

When a cash-on-delivery parcel fails to deliver, this app chats with the customer in their language, agrees what happens next, and writes it back to the transport management system (TMS). The desk watches from an ops console and can take over any chat.

The customer chat is a **web page that looks like a messaging app**. It is not connected to real WhatsApp.

**Live:** https://ndr-rescue-zv1f.onrender.com/console (password shared with the submission). The free server sleeps when idle, so the first load can take a minute.

Design: [ARCHITECTURE.md](ARCHITECTURE.md). Discovery notes: [docs/discovery.md](docs/discovery.md). Security checks: [docs/security_checks.md](docs/security_checks.md)

## Test logins

| Where | Login |
|---|---|
| Ops console (`/console`) | Username: anything. Password: shared with the submission, not stored in this public repo |
| Customer chat (`/chat/{id}`) | No login. The private link from the console is the access |
| Test hooks (`/api/eval/...`) | Your own TMS sandbox key |

## Feature status

| Requirement | Status |
|---|---|
| Discovery document | Done |
| TMS client: retries, rate limit, pagination, safe writes | Done |
| Conversation agent for every failure reason, 4 languages, one reminder | Done |
| Write-back and shipment timeline | Done |
| Ops console: list, filters, chat view, takeover, metrics | Done |
| Safety: masking, no promises, STOP | Done, masking has limits (below) |
| Evaluation and cost per rescued shipment | Done |
| Per-brand tone, actions and languages | Done |
| Pincode check, Hindi and Tamil script replies | Done, wording not reviewed by a native speaker |
| Contact within 30 minutes | Partial: webhook and 10 minute polling, 20 chats per scan |
| Webhook intake | Built, not confirmed with a real TMS event |
| Real WhatsApp, voice call | Not built |

## Try it (2 minutes)

1. Open `/console` on the deployed app. Any username; the password is the ops password.
2. Create a test chat (pick a reason and a language).
3. Open the customer chat link and reply, for example `tomorrow evening`, then `yes`.
4. Back in the console, see the outcome, the timeline and the cost.

Also try `give me a refund`, `deliver this Sunday`, a pincode we do not serve (`751025`), and **Take over** in the console.

Use `STOP` last: all sandbox test customers share one phone number, so after it, new test chats under the same TMS key stay silent.

## How it works

```
TMS webhook + polling --> conversation --> customer chat
                              |
          rules first, language model only if the rules are unsure
                              |
                  customer says "yes"
                              |
     write-back: record intent, read shipment, send with a fixed key
                              |
                  TMS  <-->  ops console
```

| File | What it does |
|---|---|
| `app/agent.py` | Conversation flow |
| `app/nlu.py`, `app/texts.py` | Understanding rules and the message templates (4 languages) |
| `app/llm.py`, `app/pii.py` | Intent labelling (Gemini, then Groq) and masking |
| `app/tms.py` | TMS client: rate limit, retries, pagination |
| `app/writeback.py` | Writes that happen exactly once |
| `app/intake.py` | Webhook and poller |
| `app/console.py`, `static/` | Ops console and chat page |
| `app/store.py` | SQLite storage |

## Safety

- **No double booking.** The key is `{awb}:{action}:{hash}`. After a 500 or timeout the shipment is read before anything is sent again.
- **Rate limit.** 29 requests a minute per key; on a 429 the whole queue waits for `Retry-After`.
- **STOP** works at every step, writes the opt-out to the TMS and ends reminders.
- **No promises.** Replies are templates. A last filter blocks refund, discount and coupon wording, including text typed by the ops desk.
- **Personal data.** Messages that look like addresses never reach a model. Phone numbers and names are masked. Access logs drop search terms, the webhook secret and chat ids.
- **Dates** use Indian time (+5:30), today to 3 days ahead, never Sunday.
- **Takeover** silences the agent and holds back pending writes. STOP still works.
- **Each TMS key** is used only for its own conversations.

## Run it locally

Needs Python 3.13.

```bash
python -m venv .venv
.venv\Scripts\activate            # Windows; on Mac or Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env              # then fill it in
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000.

| Setting | Meaning |
|---|---|
| `OPS_PASSWORD` | Console password. Without it the console is off |
| `TMS_API_KEY` | Sandbox key for polling, webhook and test chats |
| `GEMINI_API_KEY`, `GROQ_API_KEY` | Optional. Without them only the rules are used |
| `ENABLE_EVAL_HOOKS` | `true` turns on the test hooks |
| `WEBHOOK_SECRET` | Random text that becomes part of the webhook address |
| `DB_PATH`, `TMS_BASE_URL`, `REMINDER_MINUTES`, `POLL_SECONDS` | Optional, with defaults |

Get a sandbox key with `POST /v1/sandbox/tenants` and body `{"name": "..."}`.

## Deploy (Render)

- Build: `pip install -r requirements.txt`
- Start: `uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1`
- Health check path: `/health`
- Set the settings above, plus `PYTHON_VERSION=3.13.7`.

Keep **one worker**: the rate limit and locks live in memory.

## Test hooks

On only when `ENABLE_EVAL_HOOKS=true`.

```
POST /api/eval/conversations                 {"awb": "...", "tms_api_key": "..."}
  -> {"conversation_id": "...", "messages": [{"text": "..."}]}

POST /api/eval/conversations/{id}/messages   {"text": "..."}
  -> {"messages": [{"text": "..."}]}
```

The second call replies after the TMS write has finished. If the TMS stays down through every retry, it says the update is pending and a background worker finishes it. When the rate limit is used up, a reply can take about 60 seconds.

## Tests and evaluation

```bash
pytest
python -m eval.run path/to/sample_conversations.jsonl          # rules only
python -m eval.run path/to/sample_conversations.jsonl --llm    # with the models
python scripts/check_hooks.py https://your-app.onrender.com    # live contract check
python scripts/check_burst.py https://your-app.onrender.com    # 10 chats against the real rate limit
```

On the 300 sample conversations the rules alone match 300 of 300 outcomes, at about ₹0.24 per rescued shipment in message fees. **Read this with care:** the rules were tuned on these samples, so unseen conversations will score lower. The cost leaves out hosting and desk time, and "rescued" means booked, not delivered.

## Known limits

- SQLite on a free host is wiped on restart: chats, opt-outs and brand settings are lost. Production needs a permanent database.
- A free host sleeps when idle, which pauses reminders and polling.
- Polling starts at most 20 chats per scan, every 10 minutes. A large wave of NDRs would need more, and a higher rate limit.
- Anyone with the ops password sees every chat; there are no separate user accounts and no login attempt limit.
- TMS keys are stored unencrypted in the database.
- Masking cannot catch every name or address.
- Hindi and Tamil messages have not been reviewed by a native speaker.

## AI usage log

**Building it.** The project was built with Claude Code (Anthropic's coding agent).

| Stage | What the AI did | What I did |
|---|---|---|
| Understanding the brief | Explained the client pack and proposed stages | Questioned the plan and set priorities |
| TMS client and write-backs | Wrote the code files and fault tests | Insisted on checking and laid out the major security vulnerabilities that could fail us the test, to avoid double bookings |
| Agent, console, cost, brand settings | Wrote the code and ran the tests | Tried the chat by hand, reported a message wrongly saved as an address and stiff replies, asked for a friendlier console, pitched vulnerabilties to test against here too, and rigorously tested all kinds of customer chat cases by hand |
| Security checks | Audited the code, fixed gaps, wrote tests | Chose the eleven attacks to check, mentioned in the security checks md file in docs folder |
| Documents | Drafted README, architecture, discovery and security notes | Reviewed them, and edited them as some points were missing |
| Release | initiated timestamps when to commit and when to push and the cron job part to keep the server health check | Made the commits, pushed and deployed on Render, connectec cron job |

**Inside the product.** Gemini (`gemini-3.1-flash-lite`), with Groq (`openai/gpt-oss-20b`) as backup, only labels the intent of messages the rules cannot read. It never writes replies.

