# Architecture

One Python (FastAPI) process with a SQLite database. The pages are plain HTML and JavaScript with no build step.

## Diagram

```mermaid
flowchart TD
    TMS[(TMS sandbox)]
    Customer([Customer chat page])
    Ops([Ops console])
    Grader([Eval test hooks])

    subgraph App[FastAPI app, one worker]
        Intake[intake: webhook and poller]
        Runtime[runtime: start chat, deliver message, background retry, reminders]
        Agent[agent: conversation flow]
        NLU[nlu: rules]
        LLM[llm: intent only]
        Write[writeback: exactly-once writes]
        Client[tms: rate limit and retries]
        DB[(SQLite)]
    end

    Models[[Gemini, then Groq]]

    TMS -- webhook --> Intake
    Intake --> Runtime
    Customer --> Runtime
    Grader --> Runtime
    Ops -- takeover, settings --> DB
    Runtime --> Agent
    Agent --> NLU
    Agent -- only if rules are unsure, masked --> LLM
    LLM --> Models
    Agent -- after the customer says yes --> Write
    Write --> Client
    Client <--> TMS
    Runtime --> DB
    Write --> DB
```

## One message, start to finish

1. The message is saved. If the customer opted out, or a person has taken over, the agent stays silent (STOP still works).
2. Rules read the intent, date, time and address. If they are unsure and the text is not address-like, it is masked and a model labels the intent.
3. The agent answers with a fixed template and asks the customer to confirm any change.
4. On "yes", the write is recorded, the shipment is read, and the change is sent with a fixed key.
5. The reply goes out after the TMS answers. If it stays down, the write is kept as pending and retried.

## Data model

```mermaid
erDiagram
    conversations ||--o{ messages : has
    conversations ||--o{ writes : creates
    conversations ||--o| resolved : "finished as"
```

| Table | Columns | Purpose |
|---|---|---|
| `conversations` | `id`, `awb`, `tenant`, `api_key`, `ndr`, `state`, `status`, `created` | One chat per failed delivery. `ndr` and `state` are JSON |
| `messages` | `id`, `conversation_id`, `sender`, `text`, `at` | Sender is customer, agent or ops |
| `writes` | `key`, `tenant`, `awb`, `conversation_id`, `action`, `params`, `status`, `response`, `at` | Outbox. `key` is the idempotency key; status is pending, done or rejected |
| `events` | `id`, `tenant`, `awb`, `kind`, `detail`, `at` | Timeline per shipment, including model token use |
| `optouts` | `tenant`, `phone_hash` | Who must not be messaged. Only a hash of the phone |
| `brands` | `name`, `settings` | Tone, allowed actions, languages |
| `resolved` | `conversation_id`, `at` | Time to resolve |

`tenant` is a hash of the TMS key, so data from different keys does not mix.

Conversation status: `open`, `resolved`, `write_pending`, `needs_human`, `human`, `closed`, `opted_out`.

## Trade-offs

| Choice | Why | Cost |
|---|---|---|
| Fixed templates, model only labels intent | No invented promises, cheap, testable | Sounds stiff; unusual phrasing is asked again |
| Rules first, model second | Fast, private, works with no model | Rules need upkeep in four languages |
| Confirm before each write (except STOP) | Fewer wrong bookings | One extra message |
| Read the shipment around writes | Never double books | Uses more of the 30 requests a minute |
| SQLite | Nothing to set up | Wiped when the free host restarts. Use Postgres in production |
| One process | Rate limit and locks can live in memory | Cannot run several copies without a shared store |
| Polling as well as webhook | The webhook drops events | Up to 10 minutes' delay if an event is lost |
| One shared ops password | Simple for a pilot | No per-person accounts or audit of who did what |
