# TODO — Going live with real sends

Last updated: 2026-08-23

## Current state (working)

- API runs in **mock mode** (`MOCK_MODE=true`): full flow simulated, nothing real is sent.
- `POST /notify` multi-channel fan-out, `GET /requests/{request_id}`, legacy `POST /send` — all tested.
- Start server: `./start_server.sh` · Docs: http://127.0.0.1:8000/docs

## Azure setup checklist (one-time)

All inside the Azure portal, under your **Communication Services** resource:

- [ ] 1. Copy the connection string
      `Communication Services resource -> Keys -> Connection string`
      -> paste into `.env` as `AZURE_COMMUNICATION_CONNECTION_STRING`
      (currently still the `endpoint=endpoint=` placeholder)

- [ ] 2. Buy an SMS-enabled phone number
      `resource -> Phone numbers -> Buy` (E.164 format, ~$1–2/month)
      -> `.env`: `AZURE_SMS_FROM`
      NOTE: verify Azure can deliver SMS **to Indian numbers** for your number
      type first; India may require DLT/sender-ID registration.

- [ ] 3. Connect an email domain + create a sender
      `resource -> Email -> Connect domain` (free Azure-managed domain works,
      e.g. gives `DoNotReply@xxxx.azurecomm.net`; gmail will NOT work)
      -> `.env`: `AZURE_EMAIL_FROM`

- [ ] 4. WhatsApp channel
      `AZURE_WHATSAPP_CHANNEL_ID` already filled in — confirm the channel shows
      as Connected under `Advanced Messaging`.
      In Meta Business manager: connect WhatsApp Business account, and get the
      template `interview_confirmation` (and any others used in /notify)
      **approved by Meta** before real sends.
      Rule: first message to any contact must be a template; free text only
      works within a 24h session window.

- [ ] 5. Switch modes
      `.env`: `MOCK_MODE=false`

## Verify after going live

```bash
./start_server.sh                      # restart so new .env loads
curl http://127.0.0.1:8000/health     # must show "mock_mode":false

# send one real message per channel, then check status
venv/bin/python notification_cli.py send sms   <your_number>     "real test"
venv/bin/python notification_cli.py send email <your_email>      "real test"
venv/bin/python notification_cli.py status <message_id>
```

## Notes

- Real sends settle at status `sent`; `delivered` needs provider webhooks (future work).
- Email attachments are downloaded from their URL at send time (max 10 MB) — URLs must be publicly reachable.
- If something fails, message status becomes `failed` with the reason in the `error` field (`GET /status/{id}` or `GET /requests/{request_id}`).
