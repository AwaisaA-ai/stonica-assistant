# Stonica

A local, voice-first personal assistant for the desktop. It listens, talks,
sees the screen and camera, keeps long-term memory, runs tools on your machine,
builds and tests small projects, and keeps a small business CRM.

The interface is a PyQt6 HUD: a live audio waveform, a lip-synced face, metric
bars, an activity log and a content panel for long answers. Everything runs on
your machine; the only network calls are to Google's Gemini API and the sites a
tool explicitly opens.

---

## What it can do

**Voice & presence**
- Gemini Live conversation with microphone streaming and spoken replies
- Three voice options, two types: **Zephyr** (female, light and airy) or
  **Kore** (female, deeper and fuller) with the warm companion persona, automatic
  emotion and mood mirroring; **Puck** (male, plain)
- Female voice has a Close Friend / Girlfriend relationship mode, mirrors your
  language (Roman Urdu/Hinglish/English) and switches mood with yours
- Push-to-talk hotkey and an optional wake word (openWakeWord's pretrained
  "Hey Jarvis" model - the only phrase that ships with the package)
- Lip-sync driven by the real audio envelope
- Briefing on launch, quiet hours, and a lock screen on startup

**Memory**
- Long-term JSON memory with categories, search and prompt budgeting
- Saved notes (`save_note`, `list_notes`, `delete_note`)
- Conversation log searchable across sessions
- "Second Brain" for durable beliefs, preferences and decisions
- Undo stack for reversible file and settings changes

**Computer control**
- Open apps, type, click, scroll, drag, hotkeys, window control
- Settings: volume, brightness, Wi-Fi, Bluetooth
- Screenshots, screen reading and camera snapshots
- Screen text actions: find or click a visible word or button by name (Windows
  OCR, works without installing Tesseract)
- File manager: search, read, write, move, copy, rename, delete (Trash)
- Document reading: PDF, DOC/DOCX, PPT/PPTX, XLS/XLSX, TXT/code, images, ZIP
- File upload panel reads the file automatically and sends the content to the
  live session; the × button detaches it again
- System monitor: CPU, RAM, disk, battery, network, GPU

**Web & projects**
- Grounded web search (news, research, price, compare)
- Browser control drives your visible Chrome window directly: navigate,
  search, YouTube, tabs, scroll, type, click by visible text, screenshot
- Optional DOM-level browser automation (Playwright MCP, opt-in) in your own
  Chrome: snapshot/find, click/fill/select by element ref, forms - with an
  allowlist; copy page text to the clipboard for Notepad etc.
- Staged project workflow: `project_plan → project_build → run_tests →
  project_fix → project_verify`
- Website builder: plans pages, sections, a design system and real copy, then
  builds responsive accessible HTML/CSS/JS following the web design skill
- Visual website preview: serves the site locally and screenshots every page
  at desktop and mobile widths, flagging overflow and console errors
- Single-file code helper and screen-error debugging

**Business layer**
- Local SQLite CRM: clients, notes, quotes, projects, follow-ups, drafts
- WhatsApp inbox reading and summaries (read-only)
- Draft → approve → send flow; nothing is sent without explicit confirmation
- CRM export to Excel
- Email through the official Gmail API

**Extensibility**
- Auto-discovered actions and plugins
- MCP servers, including the read-only WhatsApp bridge
- Themes, HUD styles, custom accent colours

---

## Requirements

- Python 3.10+ (tested on 3.12)
- Windows 10/11 is the primary target; macOS and Linux mostly work
- A Gemini API key with Live model access
- A microphone and speakers

Optional extras: a webcam for camera vision, Node.js for the WhatsApp sidecar,
Tesseract for clicking links by visible text.

---

## Install

No virtual environment is required — Stonica runs on the Python already
installed on the machine. That keeps the folder portable: nothing inside it
points at a particular Windows user, drive letter or `.venv` path.

Windows (double-click, or from a terminal):

```bat
setup.bat        :: installs the Python + Node dependencies
run.bat          :: starts Stonica
```

Any OS, from a terminal:

```bash
cd stonica-assistant
python -m pip install -r requirements.txt
python main.py
```

Optional: if you prefer an isolated install you may still create a venv and
install into it — the code does not depend on one.

On first launch the setup overlay asks for your Gemini API key, your name, the
assistant name and the microphone/speaker. The key is stored locally in
`config/api_keys.json`; it is never sent anywhere except to Google.

The WhatsApp sidecar needs Node.js and runs once per machine:
`cd mcp_servers/whatsapp/sidecar && npm install`. `setup.bat` does this for
you when Node is present.

### Moving to another PC

Copy the project folder, then run `setup.bat` and `run.bat`. Nothing in the
code or config is tied to a Windows user, drive letter or install path.

Do not copy `config/whatsapp_web/` — the WhatsApp login (Chrome profile) is
DPAPI-encrypted per Windows user and will not open under a different account.
That folder is recreated automatically and a fresh QR is shown; the sidecar
also detects an unreadable profile and clears it on its own.

If a dependency is missing at runtime, Stonica says which one and the feature
that needs it stays unavailable — it does not crash the whole app.

---

## Talking to it

Examples that exercise the tool layer:

- "Screen dekho aur batao error kya hai"
- "Chrome me YouTube kholo aur lo-fi chalao"
- "Aaj ka weather Lahore"
- "Ali ko WhatsApp pe message bhejo: kal milte hain"
- "Mere projects dikhao" / "Ali ka CRM record kholo"
- "Ek portfolio website banao with dark theme"
- "Is project ke tests chalao aur fix karo"
- "Yaad rakho ke mujhe subah 7 baje uthna hai"

Replies are written in Roman script by default; the prompt enforces that.

---

## Configuration

All settings live in `config/`:

| File | Contents |
| --- | --- |
| `api_keys.json` | Gemini key, assistant name, voice, relationship mode, theme, devices, tuning |
| `mcp_servers.json` | MCP server entries and tokens |
| `gmail_credentials.json` | Google OAuth client (you provide) |
| `gmail_token.json` | Refreshed Gmail token (created automatically) |
| `safety.json` | Writable / read-only / ask-first folder scopes |
| `security.json` | Lock-screen hash and policy |

Everything in `config/` is ignored by git. Back up that folder to keep your
setup.

Data lives under `data/` (CRM, bots, reminders, monitor topics) and `memory/`
(long-term memory, notes, conversation log). Deleting those folders resets the
assistant's memory without touching settings.

---

## The HUD

- **Reactor (default)** — concentric segmented rings, a rotating text ring, a
  live tick ring and a centre readout (`CORE LOAD 00/99` + state)
- **Waveform** — live mic level and output level
- **Avatar** — optional face mesh style (`core`) with viseme-driven mouth movement
- **Cursor reticle** - a light dotted ring and crosshair follows the pointer and
  brightens over clickable widgets
- **Command field** - hover shows a faint dotted frame; focusing the input (the
  blinking caret) animates a bright dotted border around it
- **Toolkit** — a live tool count in the header and left rail; `TOOLKIT` opens a
  searchable catalogue of every capability (core, actions, plugins and MCP
  bridges) grouped by area
- **Metrics** — CPU, RAM, network and GPU bars
- **Activity log** — what was heard, said and executed
- **Content panel** — long answers, plans, audits, test output
- **Overlays** — setup, customise, memory, audio devices, plugins

Keyboard: push-to-talk uses the configured hotkey (default `Ctrl+Space`).
`Esc` closes an overlay. The footer shows the current state and model.

---

## Tools

Actions are plain modules in `actions/`. Each one exposes:

```python
TOOL = {
    "name": "tool_name",
    "description": "when the model should call this",
    "parameters": {"type": "OBJECT", "properties": {...}, "required": [...]},
    "handler": callable,
}
```

The loader imports every module, skips anything without a valid `TOOL`, and
dispatches `handler(parameters=..., player=..., session_memory=...)`.

Current action set: app launch, browser, web search, weather, system monitor,
screen/camera vision, screenshot diff, computer control and settings, file
manager and reader, reminders, messaging, Gmail, conversation recall, Second
Brain, bots, code helper, dev agent, the five project stages, test runner, API
verification, website audit and preview, proactive suggestions, background
monitor, game updater, flight finder, safety scopes, business/CRM tools and
WhatsApp tools.

Core tools handled inline in `main.py`: `save_memory`, `save_note`,
`list_notes`, `delete_note`, `recall_memory`, `undo`, `screen_process`,
`close_camera`, `system_status`, `manage_monitor`, `shutdown_stonica`.

### Browser automation

`browser_control` is the single entry point for browser work and has two modes.

**Normal mode (default).** `browser_control` drives the visible Chrome/Edge
window directly: `navigate`/`new_tab`/`search`/`youtube` open the site, and
`scroll`/`type`/`click`/`screenshot`/tab actions act on that same window, so
what Stonica does is always what you see. An already-open site (YouTube,
ChatGPT, DeepSeek) is reused instead of duplicated: `youtube` searches inside
the existing YouTube tab, `navigate` switches to the matching tab, and only a
site that is not open gets a new tab. `type` accepts `submit=true` to press
Enter, `click` opens a video/link by its visible title (Chrome find bar, with
an OCR fallback for wrapped titles), and `copy`/`page_text` first click the
page body to focus it, then send Ctrl+A and Ctrl+C - so the copied text is the
page text, ready to paste into Notepad. `computer_control` is for other apps
(Notepad, Explorer), not web pages.

**Playwright mode (opt-in).** Install the bundled Playwright MCP server when
you want DOM-level automation. In this mode `browser_control` and the
`mcp__playwright__browser_*` tools act on the Playwright-controlled tab in your
own Chrome profile, so existing logins already work:

- Every `browser_control` action is Playwright-backed: navigate, new_tab,
  search, youtube, tabs, `scroll`, `type` (finds the editable input itself;
  `submit=true` presses Enter), `click` by visible text, `screenshot`, `back`,
  `forward`, `refresh`, `page_text` (read visible page text) and `copy`
  (copies the page text to the clipboard, ready to paste into Notepad).
  Typing, scrolling or screenshots therefore never go to a different OS window.
- For exact DOM work use `browser_snapshot` first; when a snapshot is truncated
  or the input is missing, `browser_find` (text or regex) returns the element's
  `ref`, which is passed to `browser_type` / `browser_click` /
  `browser_select_option` / `browser_fill_form`. A chat send is
  `browser_type(..., submit=true)` or clicking Send / pressing Enter, verified
  with another snapshot.
- While a browser window is in front, `computer_control` type/click/scroll/key
  is forwarded to the Playwright page; for other apps it stays normal
  keyboard/mouse control.
- A site already open in a Playwright tab is reused instead of duplicated
  (including redirect aliases such as `chat.openai.com`/`chatgpt.com` and
  same-site pages), and the session caps at eight Playwright tabs. Playwright
  controls its own tab in the "Stonica" group; `list_tabs` / `switch_tab` /
  `close_tab` apply to those tabs, and a close returns the fresh tab list so
  stale numbers are not reused. If a snapshot shows `about:blank`, the fix is
  `browser_control(action=navigate, url=...)`, not switching Chrome tabs.

Snapshot and `browser_find` results get a larger budget than other tool output
(32k/16k) and, if a huge page must still be shortened, keep both the head and
the tail of the accessibility tree - the main chat content and input box live
at the end, so they are no longer cut off.

Setup (only when you enable Playwright mode - it is off by default):

1. Install the [Playwright Extension](https://chromewebstore.google.com/detail/playwright-extension/mmlmfjhmonkocbjadbfplnigmagldckm)
   in Chrome and set `"enabled": true` under the `playwright` entry in
   `config/mcp_servers.json`.
2. Start Stonica. Stonica finds the Chrome/Edge profile that actually has the
   extension (the last-used profile, e.g. `Profile 5`, not only `Default`) and
   passes `--profile-dir-name` to the server, so the "Playwright Extension not
   found" error does not appear on multi-profile browsers.
3. The first browser action opens a connect page - approve it and pick the tabs
   (or a tab group) it may control. To skip that prompt on every restart, open
   the extension's **Manage clients** page in Chrome, copy the
   `PLAYWRIGHT_MCP_EXTENSION_TOKEN=...` line and put it under `env` of the
   `playwright` entry in `config/mcp_servers.json` (that file is local and
   gitignored).
4. The server runs as the `playwright` entry in `config/mcp_servers.json`
   (`--extension --browser chrome`), with a narrow allowlist: snapshot, find,
   click, type, fill form, select option, press key, hover, tabs, navigate,
   screenshot, wait. Code execution, cookie/storage writes, uploads and browser
   close are not exposed. `browser_control` uses an internal fixed
   `browser_evaluate` helper only for scrolling and reading page text.

It confirms before submitting a form, sending a message or buying anything
unless the user already explicitly asked for that action.

---

## Plugins

Drop a file into `plugins/` (copy `_template.py`). It needs a `PLUGIN` dict and
a `run(parameters, player=None, session_memory=None)` function. It is discovered
at startup and can be enabled or disabled in Settings → Plugins.

Skills are Markdown instructions in `skills/<name>/SKILL.md`. The web design
skill (`skills/web_design/`) is embedded automatically into every website
plan and build prompt, so generated sites follow its art direction, functional
completeness and QA checklist.

---

## WhatsApp

`mcp_servers/whatsapp/` exposes a read-only MCP server (chats, messages,
contacts, search) backed by a local Node sidecar that keeps the linked WhatsApp
Web session. See its README for setup and the tool list.

Sending is separate and always confirmed on the HUD: `send_message` resolves
the contact in WhatsApp Web and sends through the sidecar (falling back to the
desktop app), and `business_draft` → user approval → `business_send_draft`
keeps the two-step safety boundary.

---

## Gmail

Stonica uses Google's official Gmail API. No password is stored. See
`GMAIL_SETUP.md` for the one-time OAuth steps; then save the downloaded client
file as `config/gmail_credentials.json`.

---

## Security

- Optional lock screen on startup, unlocked with your password (stored as a
  salted hash, never in plain text)
- Folder safety scopes: writable, read-only, ask-first
- Destructive actions ask for confirmation; `undo` reverses file and settings
  changes it recorded
- Shell commands, sent messages and deleted files are never silently re-run
- API keys and tokens stay inside `config/` and are git-ignored

---

## Project layout

```
Stonica/
├─ main.py                 the live session, tools and controller
├─ ui.py                   PyQt6 HUD, overlays and palette
├─ core/                   audio, Gemini, memory, safety, CRM, MCP, avatar
├─ actions/                one module per tool (auto-discovered)
├─ memory/                 config manager, long-term memory, notes
├─ plugins/                drop-in plugins + template
├─ skills/                 Markdown skill instructions and design tokens
├─ mcp_servers/whatsapp/   read-only WhatsApp MCP server
├─ config/                 keys and settings (git-ignored)
├─ data/                   CRM, bots, reminders, monitor topics
└─ logs/                   runtime logs
```

---

## Troubleshooting

**No sound / mic not working** — Settings → Audio, pick a different device.
The first entry is not always the right one.

**The microphone will not open** — Stonica tries every Windows audio API
(MME, DirectSound, WASAPI, WDM-KS), the device's native sample rate and its
native channel count, and resamples to 16 kHz itself. If every combination
fails, another app is holding the mic or Windows mic access is blocked: close
Zoom/Teams/browser calls, check Settings > Privacy & security > Microphone, and
retry (Stonica keeps retrying without dropping the session).

**Live connection drops** — Stonica retries and falls back through the model
ladder. If every model is cooling down it uses a one-shot REST reply and says so
in the log.

**A tool says a package is missing** — install exactly the package it names and
restart. Features are isolated so the rest keeps working.

**The wake word never fires** — install `openwakeword` from Settings > Wake word
setup. The install runs in the background (progress appears in ACTIVITY), so the
window stays responsive while pip and the models download. Or use the
push-to-talk hotkey.

**WhatsApp tools are empty** — the sidecar is not running or not linked. Check
`config/whatsapp_web/sidecar.log`, scan the QR from `config/whatsapp_web/qr.png`
if shown, and make sure Node.js is installed. If reads suddenly fail with
"detached Frame", Stonica reloads or restarts the sidecar by itself on the next
call.

---

## Notes on licensing

This project was rebuilt from scratch. It contains no copied third-party source
files, no bundled browser/session data and no license or copyright notices from
other projects. The Python packages it depends on keep their own licenses, which
are installed with them by `pip`. If you redistribute this project, add your own
license file if you want one — nothing in the code assumes a particular license.
