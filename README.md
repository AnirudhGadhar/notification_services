# Notification Service

A minimal, CLI-only REST API for sending notifications over **WhatsApp**,
**SMS**, and **Email**, and tracking their delivery status. No UI —
everything is driven from the terminal with `curl` (or any HTTP client).

## Project structure

```
notification-service/
├── app/
│   ├── main.py                       # FastAPI app, startup, global error handler
│   ├── settings.py                   # Settings loaded from .env
│   ├── database.py                   # SQLite message store (queued/sent/delivered/failed)
│   ├── models.py                     # Pydantic request/response models
│   ├── contact_validation.py         # Contact (phone/email) format validation
│   ├── providers/
│   │   ├── base.py                   # NotificationProvider interface + exceptions
│   │   ├── azure_common.py           # Shared ACS connection + phone normalization helpers
│   │   ├── azure_whatsapp.py         # Azure ACS WhatsApp: free text + template messages
│   │   ├── azure_sms.py              # Azure ACS SMS
│   │   ├── azure_email.py            # Azure ACS Email (HTML, cc/bcc, replyTo, attachments)
│   │   └── factory.py                # channel -> provider lookup
│   ├── services/
│   │   └── delivery_service.py       # Orchestrates send + status updates
│   └── routers/
│       └── notifications.py          # POST /send, POST /notify, GET /status/{id}, GET /requests/{id}
├── notification_cli.py               # Python CLI client (interactive menu + one-shot commands)
├── .env                              # Create it yourself; fill in credentials (see Configuration below)
├── requirements.txt
├── cli.sh                            # Bash CLI client (auto-starts the server)
├── start_server.sh
└── README.md
```

## Setup

```bash
# 1. Create and activate a virtual environment
python3 -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Configure environment
# Create a .env file in the project root and fill in your credentials
# (every supported key is listed in the Configuration table below).

# Leave MOCK_MODE=true to test the whole flow with zero credentials -
# every request below works in mock mode.

# 4. Run the API
./start_server.sh
# Equivalent: venv/bin/uvicorn app.main:app --reload --reload-dir app --host 127.0.0.1 --port 8000
```

> **WSL / Windows-drive note:** if you run this from a `/mnt/c/...` path (a
> 9p mount), `uvicorn --reload` can crash with
> `_rust_notify.WatchfilesRustInternalError: Cannot allocate memory (os error 12)`.
> `start_server.sh` handles this by watching only `app/` and forcing a polling file
> watcher (`WATCHFILES_FORCE_POLLING=true`) on WSL. Do not run the bare
> `uvicorn ... --reload` command shown in older versions of this file from
> `/mnt/c`.

The API is now at `http://127.0.0.1:8000`. Interactive docs (Swagger UI) are
available at `http://127.0.0.1:8000/docs` if you want to explore it in a
browser, but every operation below works purely from the command line.

## Configuration (`.env`)

| Variable | Purpose |
|---|---|
| `MOCK_MODE` | `true` = simulate sends, no credentials needed (default). `false` = use real providers below. |
| `DATABASE_PATH` | SQLite file used to track message status. |
| `AUTH_ENABLED` | `true` = every request (except `/health`, docs) must send header `X-API-Key`. Default `false`. |
| `AUTH_API_KEY` | The shared secret clients must present as `X-API-Key` when auth is enabled. |
| `AZURE_COMMUNICATION_CONNECTION_STRING` | **One connection string covers all 3 channels.** Azure portal → Communication Services → your resource → Keys. Alias: `COMMUNICATION_SERVICES_CONNECTION_STRING`. |
| `AZURE_DEFAULT_COUNTRY_CODE` | Added to phone numbers that have no country code (default `91`). |
| `AZURE_SMS_FROM` | Your SMS-enabled ACS phone number (E.164), e.g. `+919812345678`. |
| `AZURE_EMAIL_FROM` | Sender verified in Azure Email Communication Service, e.g. `DoNotReply@yourdomain.com`. |
| `AZURE_WHATSAPP_CHANNEL_ID` | WhatsApp channel registration ID (Azure portal → Advanced Messaging). Alias: `WHATSAPP_CHANNEL_ID`. |
| `WHATSAPP_FROM` | WhatsApp business number linked to the channel (E.164, informational/logging only). |
| `WHATSAPP_TEMPLATE_NAME` | Approved default template. When set, every WhatsApp send **without** an explicit template goes through it (required for first messages to new contacts). |
| `WHATSAPP_TEMPLATE_LANGUAGE` | Locale of the default template, e.g. `en` or `en_US` (default `en`). Must match the approved template exactly. |
| `TEMPLATES_DIR` | Directory holding HTML email templates as `<dir>/email/<name>.html` (default `templates`). Missing file → built-in layout. |
| `EMAIL_TEMPLATE_NAME` | Which email template to use (default `default`). Templates may contain `{{subject}}` / `{{body}}` placeholders; content is HTML-escaped. |

All three channels (WhatsApp, SMS, Email) run on **Azure Communication
Services** with a single connection string. WhatsApp needs a connected
WhatsApp Business account + Meta-approved template for first-time contacts;
free text only works inside a 24h session window (a WhatsApp rule, not Azure).

> Environment variables always override `.env` values — e.g.
> `MOCK_MODE=true ./start_server.sh` runs a safe simulation session even when
> the file says `MOCK_MODE=false`.

## API

### Command-line interface (recommended)

Start the server once (`./start_server.sh`), then use `./cli.sh` from a second
terminal exactly like any Linux command:

```bash
# Interactive mode - it asks you for every parameter, no typing needed
./cli.sh

# One-shot commands
./cli.sh send whatsapp 919812345678 "Hello from the notification service"
./cli.sh send sms     919812345678 "Your OTP is 482913"
./cli.sh send email    someone@example.com "Your order has shipped"
./cli.sh status 147fc2d8-5fa9-4ec4-a64a-94b1eff15518

# Verbose - show the full API response (disable with -v omitted)
./cli.sh -v status 147fc2d8-5fa9-4ec4-a64a-94b1eff15518
```

The server auto-starts if it isn't already running, so you can just run
`./cli.sh` on its own.

**Python CLI (same thing, Python style):**

```bash
python3 notification_cli.py                       # interactive menu
python3 notification_cli.py send sms 9887270348 "Hello"
python3 notification_cli.py status <message_id>
```

`send` replies with the `message_id` immediately (status `queued`), then the
message is delivered in the background. `status` reports whether it was
`DELIVERED` or `FAILED` (with the reason), plus which provider handled it.

### 1. `POST /notify` — multi-channel fan-out

One call fans an event out to any combination of channels. Each delivery is
tracked independently under one `request_id`.

```bash
curl -X POST http://127.0.0.1:8000/notify \
  -H "Content-Type: application/json" \
  -d '{
        "request_id": "req_9f8a3b2c",
        "event_type": "interview_confirmation",
        "ref": "7f21ab9c-44e0-4d2a-9b13-af220e116e01",
        "data": { "candidate": "Rahul", "role": "Software Engineer" },
        "deliveries": [
          {
            "channel": "whatsapp",
            "payload": {
              "recipient": "+919887654321",
              "template": {
                "id": "interview_confirmation",
                "language": "en",
                "params": { "candidate_name": "Rahul", "date": "25 Aug 2026" }
              }
            }
          },
          {
            "channel": "sms",
            "payload": {
              "recipient": "+919887654321",
              "message": "Hi Rahul, your interview is confirmed for 25 Aug 2026 at 10:30 AM IST."
            }
          },
          {
            "channel": "email",
            "payload": {
              "recipient": "candidate@example.com",
              "subject": "Interview Confirmation - Software Engineer",
              "message": "Hi Rahul,\n\nYour interview has been confirmed.",
              "html": "<html><body><p>Your interview is <strong>confirmed</strong>.</p></body></html>",
              "cc": ["hr@example.com"],
              "bcc": ["admin@example.com"],
              "replyTo": "recruitment@tribera.ai",
              "attachments": [
                { "name": "Interview_Guide.pdf", "url": "https://example.com/files/interview-guide.pdf", "type": "application/pdf" }
              ]
            }
          }
        ]
      }'
```

**Response — `202 Accepted`** (`request_id` is auto-generated if omitted):

```json
{
  "request_id": "req_9f8a3b2c",
  "event_type": "interview_confirmation",
  "ref": "7f21ab9c-44e0-4d2a-9b13-af220e116e01",
  "status": "queued",
  "deliveries": [
    { "message_id": "...", "channel": "whatsapp", "recipient": "+919887654321", "status": "queued" },
    { "message_id": "...", "channel": "sms",      "recipient": "+919887654321", "status": "queued" },
    { "message_id": "...", "channel": "email",    "recipient": "candidate@example.com", "status": "queued" }
  ]
}
```

Per-channel payload rules:

| Channel | Required | Optional |
|---|---|---|
| `whatsapp` | `recipient`, `template.id`, `template.language` | `template.params` (named template parameters) |
| `sms` | `recipient`, `message` | — |
| `email` | `recipient`, `subject`, `message` or `html` | `template`, `vars`, `cc`, `bcc`, `replyTo`, `attachments[{name,url,type}]` |

Notes:

- WhatsApp free-text is not allowed outside a 24h session window, so the
  fan-out API sends **template** messages; params fill the template's named
  placeholders. Real mode requires an approved Meta template.
- Email attachments are downloaded from their `url` and inlined (max 10 MB)
  when sending for real; in mock mode they are not fetched.
- `event_type` and `data` are stored as context and returned by
  `GET /requests/{request_id}`.

### Email templates

Emails can be rendered from any HTML template stored in
`templates/email/<name>.html`. Pick one per request with `"template"` and fill
its `{{placeholders}}` via `"vars"` (values are HTML-escaped):

```json
{
  "channel": "email",
  "payload": {
    "recipient": "cand@example.com",
    "subject": "Interview confirmed",
    "message": "Please be on time.",
    "template": "interview_confirmation",
    "vars": { "candidate_name": "Rahul", "role": "SWE", "date": "25 Aug", "time": "10:30 AM", "location": "Meet" }
  }
}
```

- Omitting `template` uses `EMAIL_TEMPLATE_NAME` from `.env` (default `default`);
  a missing file falls back to the built-in layout. Explicit `"html"` overrides
  everything.
- `{{subject}}` and `{{body}}` (the plain-text `message`) are always injected;
  any other placeholder comes from `vars`.
- Bundled templates (staffing/recruiting set): `interview_confirmation`,
  `interview_reminder`, `application_received`, `offer_announced`,
  `rejection`, `onboarding_welcome`, `document_request`, `job_opportunity`
  (outreach), and e-commerce `order_shipped` (`customer_name`, `order_id`,
  `status`, `eta`, `tracking_url`, `carrier`, `tracking_number`,
  `items_summary`, `shipping_address`, `body`). Emails sent without an
  explicit template use the built-in layout. Run
  `python3 notification_cli.py templates` for each template's exact
  placeholders. Unfilled placeholders render as blank.
- Add your own by dropping an `.html` file into `templates/email/` — list them
  all (with placeholders) via `python3 notification_cli.py templates`.
- The same fields work on the legacy `POST /send` body for email sends
  (`template`, `subject`, `vars`).
- **CLI data entry:** when you send an email with a template from the CLI
  (interactive menu or one-shot `send email ... <template>` in a terminal), it
  prompts you for a value for every placeholder that template defines — blank
  entries are simply left empty in the rendered email. Run
  `python3 notification_cli.py templates` to see each template's fields first.

### Sending from a Google Sheet

For link-shared sheets, the CLI can pull a row and email it through a template —
column names are matched to placeholders automatically:

```bash
python3 notification_cli.py sheet interview_confirmation \
    "https://docs.google.com/spreadsheets/d/<ID>/edit|interview_confirmation" \
    candidate_email=dilip@example.com
```

- The sheet must be shared as **Anyone with the link: Viewer** (the CLI reads
  only the CSV export, so huge sheets are fine — it downloads once and filters
  locally).
- Append `|<TabName>` to the URL/ID to pick a tab (case-insensitive). If the
  tab does not exist, the CLI aborts and lists the available tabs instead of
  silently reading the first one.
- `candidate_email=...` picks the row; pass an optional 4th argument to use a
  different column for the recipient if no `email`-like column exists.
- Header names are normalized (`Candidate Email` → `candidate_email`); extra
  columns that match template placeholders fill themselves, the rest are ignored.
- A column named `subject` becomes the email subject. Before queueing, the CLI
  prints everything it is about to send and asks for confirmation.

#### Named sheets: billing vs interview data

Keep each data set in its own tab/sheet and give every source a name in `.env`
instead of pasting URLs every time:

```bash
SHEET_BILLING=<spreadsheet-url-or-id>|Billing
SHEET_INTERVIEW=<spreadsheet-url-or-id>|Interviews
```

Then use them by name:

```bash
python3 notification_cli.py sheets                      # list configured sheets
python3 notification_cli.py sheet order_shipped billing customer_email=dilip@example.com
python3 notification_cli.py sheet interview_confirmation interview candidate_email=dilip@example.com
```

- Names are case-insensitive; anything that is not a configured name is treated
  as a raw URL/ID, so both styles keep working.
- An explicit `|TabName` on the command overrides the tab saved in `.env`.
- In the interactive menu the configured sheets are listed as a numbered picker;
  when the template name contains a sheet's name (`interview_confirmation` →
  `interview`) that sheet is pre-selected — just press Enter.

### 2. `GET /requests/{request_id}` — fan-out status

Returns the request plus the live status of every delivery in it:

```bash
curl http://127.0.0.1:8000/requests/req_9f8a3b2c
```

```json
{
  "request_id": "req_9f8a3b2c",
  "event_type": "interview_confirmation",
  "ref": "7f21ab9c-44e0-4d2a-9b13-af220e116e01",
  "data": { "candidate": "Rahul", "role": "Software Engineer" },
  "created_at": "...",
  "updated_at": "...",
  "deliveries": [
    {
      "message_id": "...",
      "channel": "sms",
      "contact": "+919887654321",
      "status": "delivered",
      "provider": "azure_sms",
      "error": null,
      "created_at": "...",
      "updated_at": "..."
    }
  ]
}
```

Individual deliveries also work with the existing single-message lookup:
`GET /status/{message_id}`.

### Legacy single-message API

### 3. `POST /send`

Queues a message for delivery and returns immediately with a `message_id`.

**Request body**

| Field | Type | Notes |
|---|---|---|
| `channel` | string | `whatsapp`, `sms`, or `email` |
| `contact` | string | E.164 phone number for whatsapp/sms (e.g. `+14155551234`), email address for email |
| `message` | string | 1–4096 characters |

**cURL — WhatsApp**

```bash
curl -X POST http://127.0.0.1:8000/send \
  -H "Content-Type: application/json" \
  -d '{
        "channel": "whatsapp",
        "contact": "+14155551234",
        "message": "Hello from the notification service!"
      }'
```

**cURL — SMS**

```bash
curl -X POST http://127.0.0.1:8000/send \
  -H "Content-Type: application/json" \
  -d '{
        "channel": "sms",
        "contact": "+14155551234",
        "message": "Your OTP is 482913"
      }'
```

**cURL — Email**

```bash
curl -X POST http://127.0.0.1:8000/send \
  -H "Content-Type: application/json" \
  -d '{
        "channel": "email",
        "contact": "someone@example.com",
        "message": "Your order has shipped."
      }'
```

**Windows CMD** (escape quotes, keep JSON on one line):

```cmd
curl -X POST http://127.0.0.1:8000/send -H "Content-Type: application/json" -d "{\"channel\": \"sms\", \"contact\": \"+14155551234\", \"message\": \"Hello!\"}"
```

**Response — `202 Accepted`**

```json
{
  "message_id": "b6f1c2a4-3e9d-4b7a-9c1e-2f6a8d0b7e11",
  "status": "queued"
}
```

**Validation error — `400 Bad Request`** (e.g. malformed phone number/email)

```json
{ "detail": "'not-a-number' is not a valid phone number for sms. Use E.164 format, e.g. +14155551234." }
```

### 4. `GET /status/{message_id}`

Returns the current delivery status for a message.

```bash
curl http://127.0.0.1:8000/status/b6f1c2a4-3e9d-4b7a-9c1e-2f6a8d0b7e11
```

**Response — `200 OK`**

```json
{
  "message_id": "b6f1c2a4-3e9d-4b7a-9c1e-2f6a8d0b7e11",
  "channel": "sms",
  "contact": "+14155551234",
  "status": "delivered",
  "provider": "azure_sms",
  "provider_message_id": "mock-4f9a2c7e1d3b",
  "error": null,
  "created_at": "2026-08-19T10:15:00.123456+00:00",
  "updated_at": "2026-08-19T10:15:01.654321+00:00"
}
```

**Not found — `404 Not Found`**

```json
{ "detail": "No message found with id 'unknown-id'" }
```

**Failed send example** (e.g. provider not configured):

```json
{
  "message_id": "...",
  "status": "failed",
  "error": "WhatsApp provider is not configured. Set AZURE_WHATSAPP_CHANNEL_ID in .env."
}
```

## End-to-end CLI test

```bash
# 1. Send a message and capture its ID
MSG_ID=$(./cli.sh send email test@example.com "Hi there" | grep "Message id" | awk '{print $3}')

echo "Queued message: $MSG_ID"

# 2. Check delivery status (wait ~2s for mock mode to mark it delivered)
sleep 2
./cli.sh status $MSG_ID
```

## Status lifecycle

```
queued -> sent -> delivered      (happy path)
queued -> failed                 (validation error, missing credentials, or provider/API error)
```

- `queued`: message accepted and persisted, provider call not yet made.
- `sent`: provider (Azure Communication Services) accepted the message.
- `delivered`: confirmed delivery. In `MOCK_MODE`, this is simulated ~1.5s
  after `sent` so you can observe the full lifecycle without real
  credentials. With real providers, wiring up `delivered` requires the
  provider's delivery-receipt webhook (e.g. Azure webhooks), which
  is a natural next step but outside this service's scope — real sends will
  settle at `sent`.
- `failed`: includes an `error` field with the reason (invalid contact,
  missing provider credentials, network/API error).

## Error handling summary

- **Request validation** (missing/invalid fields, bad channel/contact format) → `400` with a descriptive `detail`.
- **Unknown message ID** → `404`.
- **Provider/config errors** (missing credentials, API/network failure) → message status becomes `failed` with the reason recorded in `error`; the `POST /send` call itself still returns `202` immediately since sending happens asynchronously.
- **Unexpected server errors** → `500` with a generic message (details are logged server-side, not leaked to the client).
