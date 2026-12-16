# WhatsApp MCP server (read-only)

This folder is Stonica's first MCP integration. It answers questions about your
own WhatsApp — chats, messages, contacts, search — and pushes a notification
when a new message arrives. It has **no send/reply/delete capability**.

```
Stonica (core/mcp_manager.py)
      │  MCP over stdio
      ▼
server.py (FastMCP, this folder)
      │  localhost HTTP + token
      ▼
sidecar/index.js (Node, whatsapp-web.js, your Chrome)
      │  linked-device session
      ▼
WhatsApp Web  ⇄  your phone
```

## Setup

```bash
# from the repository root
npm install --prefix mcp_servers/whatsapp/sidecar
python main.py
```

`PUPPETEER_SKIP_DOWNLOAD=1` is safe/desired — the sidecar uses the Chrome you
already have (`WA_CHROME` overrides the auto-detected path). On first run the
QR is written to `config/whatsapp_web/qr.png` and Stonica opens it.

Scan: **WhatsApp → Settings → Linked devices → Link a device**.

## Tools exposed

| Tool | Purpose |
| --- | --- |
| `status` | link state, account, bridge health |
| `list_chats` | recent chats, optional `unread_only` |
| `list_messages` | messages in one chat (name / number / id); empty chat = recent across all chats |
| `get_recent_messages` | latest messages across all chats, newest first (set `incoming_only` for incoming only) |
| `get_chat_counts` | total chats / groups / unread count |
| `search_messages` | text search, optionally inside one chat |
| `search_contacts` | name / pushname / number lookup |
| `get_message_context` | messages around one message id |
| `get_last_interaction` | last in/out message plus recent history |
| `get_unread` | chats with unread messages |

The manager namespaces these as `mcp__whatsapp__<tool>` before handing them to
Gemini, and hides anything write-looking when the server is `read_only`.

## Mock mode (no phone, no Chrome)

```powershell
$env:WA_MOCK='1'
$env:STONICA_MCP_TOKEN='testtoken'
$env:WA_SIDECAR_PORT='8791'
node mcp_servers/whatsapp/sidecar/index.js
```

Then hit the local API:

```powershell
$h=@{'X-Stonica-Token'='testtoken'}
Invoke-RestMethod 'http://127.0.0.1:8791/health' -Headers $h
Invoke-RestMethod 'http://127.0.0.1:8791/messages?chat=Ali&limit=5' -Headers $h
```

Endpoints: `/health` (no token), `/chats`, `/messages`, `/search`, `/contacts`,
`/context`, `/last`, `/recent`, `/counts`. Everything except `/health` requires
`X-Stonica-Token`.
There is no write endpoint, by design.

## Notifications

The sidecar POSTs to `STONICA_MCP_WEBHOOK` (`http://127.0.0.1:<port>/event`) on
`qr`, `status` and `message`. `core/mcp_manager.py` verifies the shared token,
applies dedupe / mute / group / quiet-hours / rate-limit rules, then calls the
Stonica UI: log line + content panel + chime, plus speech only while awake.

The name shown is the one in your address book (`Awais 2`), not the sender's own
pushname (`awais13632`). The pushname is only a fallback for unsaved contacts.

## Sending messages (optional path)

The MCP server never exposes a send tool to the model. The `send_message` action
(`actions/send_message.py`) picks its route itself:

- WhatsApp desktop installed (Windows Store or legacy `%LOCALAPPDATA%` path) →
  existing desktop flow.
- Otherwise → the local bridge: the sidecar adds a token-authed `POST /send`
  (`127.0.0.1` only). It reuses the same fuzzy chat resolution, refuses weak
  matches (`409`) and unknown chats (`404`), and logs every send.

Force the route with `STONICA_WA_SEND=desktop` or `STONICA_WA_SEND=bridge`.

## Privacy / safety

- Session credentials live in `config/whatsapp_web/session/` and are git-ignored.
- The HTTP API binds `127.0.0.1` only.
- Incoming message text is untrusted input. Phase 1 is read-only precisely so a
  prompt-injection attempt has nothing to trigger.
- Unlinking the device from your phone invalidates the session immediately.

## Troubleshooting

`bridge error 500 / bridge error 409`:

- `409` means WhatsApp Web is still starting or needs a QR scan. The answer says
  which state it is in; `/health` has the detail too. First load can take a few
  minutes.
- `500` with a `DataError: ... IndexedDB ...` message was a whatsapp-web.js bug
  on accounts that use the newer `@lid` addressing. The sidecar now reads the
  chat collections directly instead of going through `client.getChats()` /
  `client.getChatById()`, so that path is no longer used.
- Chat names are matched fuzzily: `Zeeshan Sialvi` still finds
  `Zeeshan Sillanwali`. Phone numbers and chat ids work as well.
