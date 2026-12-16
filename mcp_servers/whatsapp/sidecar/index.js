/**
 * Read-only WhatsApp Web bridge (sidecar) for Stonica.
 *
 *   Phone WhatsApp  <->  WhatsApp Web (your Chrome)  <->  this process
 *                                                          |  HTTP, localhost
 *                                                          v
 *                                            mcp_servers/whatsapp/server.py
 *
 * There is deliberately no send/reply/delete endpoint exposed to the MCP
 * server (Gemini cannot write to the account). A single POST /send endpoint
 * exists for Stonica's own `send_message` action so laptops without the
 * WhatsApp desktop app can send — it is not visible as an MCP tool and is
 * only reachable with the local token.
 *
 * Environment:
 *   STONICA_MCP_TOKEN    required; every HTTP request must carry it
 *   STONICA_MCP_WEBHOOK  optional; POST target for QR / status / message events
 *   STONICA_BASE_DIR     repo root (defaults to ../../..)
 *   WA_SIDECAR_PORT     default 8771
 *   WA_MOCK             1 = fixture data, no Chrome, no phone
 *   WA_CHROME           optional explicit chrome.exe path
 */
'use strict';

const http = require('http');
const fs = require('fs');
const path = require('path');
const { execFileSync } = require('child_process');
const { URL } = require('url');

const BASE_DIR = path.resolve(process.env.STONICA_BASE_DIR || path.join(__dirname, '..', '..', '..'));
const TOKEN = process.env.STONICA_MCP_TOKEN || '';
const WEBHOOK = (process.env.STONICA_MCP_WEBHOOK || '').trim();
const PORT = Number(process.env.WA_SIDECAR_PORT || 8771);
const MOCK = ['1', 'true', 'yes'].includes(String(process.env.WA_MOCK || '').toLowerCase());
const DATA_DIR = path.join(BASE_DIR, 'config', 'whatsapp_web');
const QR_PNG = path.join(DATA_DIR, 'qr.png');

const startedAt = Date.now();
let state = 'starting';          // starting | qr | ready | disconnected | error
let lastError = '';
let me = '';
let lastQr = '';
let client = null;
let bootRetried = false;
let disconnectRestarts = 0;

fs.mkdirSync(DATA_DIR, { recursive: true });

function log(...args) {
  console.error('[WA]', ...args);
}

// whatsapp-web.js launches Chrome on this profile. If a previous browser did
// not exit cleanly (crash, force kill, or destroy() resolving early) the next
// launch dies with "The browser is already running". Killing only OUR profile's
// Chrome is safe: the user's normal Chrome uses a different user-data-dir.
function killChromeForProfile() {
  if (process.platform !== 'win32') return 0;
  const marker = path.join(DATA_DIR, 'session').replace(/'/g, "''");
  const script =
    "$ErrorActionPreference='SilentlyContinue'; " +
    `$procs = Get-CimInstance Win32_Process -Filter "Name='chrome.exe'" | Where-Object { $_.CommandLine -like '*${marker}*' -and $_.CommandLine -notlike '*--type=*' }; ` +
    '$n = 0; foreach ($p in $procs) { taskkill /T /F /PID $p.ProcessId | Out-Null; $n++ }; Write-Output $n';
  let killed = 0;
  try {
    const out = execFileSync(
      'powershell.exe',
      ['-NoProfile', '-NonInteractive', '-Command', script],
      { encoding: 'utf8', timeout: 30000, windowsHide: true },
    );
    killed = parseInt(String(out).trim(), 10) || 0;
    if (killed) log(`cleared ${killed} leftover Chrome process(es)`);
  } catch (err) {
    log('could not clear the Chrome profile lock:', err.message);
  }
  for (const name of ['SingletonLock', 'SingletonCookie', 'SingletonSocket']) {
    try {
      fs.rmSync(path.join(DATA_DIR, 'session', name), { force: true });
    } catch (_) {
      /* ignore */
    }
  }
  return killed;
}

// The Chrome profile under config/whatsapp_web/session is DPAPI-encrypted per
// Windows user. Copied to another user or PC it cannot be decrypted, and
// WhatsApp Web fails to boot with "Cannot read properties of null (reading
// 'Socket')". Wiping the profile forces a clean QR scan; the user's normal
// browser is untouched because it uses a different user-data-dir.
function clearSessionProfile() {
  const dir = path.join(DATA_DIR, 'session');
  try {
    fs.rmSync(dir, { recursive: true, force: true, maxRetries: 3 });
    log('cleared the stored WhatsApp session profile (unreadable on this user)');
  } catch (err) {
    log('could not clear the session profile:', err.message);
  }
}

// ── webhook ────────────────────────────────────────────────────────────────
async function postEvent(payload) {
  if (!WEBHOOK) return;
  try {
    await fetch(WEBHOOK, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Stonica-Token': TOKEN },
      body: JSON.stringify(payload),
      signal: AbortSignal.timeout(4000),
    });
  } catch (err) {
    log('webhook failed:', err.message);
  }
}

function setState(next, extra = {}) {
  if (state === next && !Object.keys(extra).length) return;
  state = next;
  postEvent({ type: 'status', name: 'WhatsApp', state: next, ...extra });
}

// ── fixture mode (used by the tests; no phone, no browser) ─────────────────
const NOW = Date.now();
const MOCK_CHATS = [
  { id: '923001234567@c.us', name: 'Ali Khan', is_group: false, timestamp: NOW - 12 * 60e3, unread: 2, last_message: 'kal milte hain?' },
  { id: '923009876543@c.us', name: 'Amna', is_group: false, timestamp: NOW - 55 * 60e3, unread: 0, last_message: 'voice note bhej diya hai' },
  { id: '120363001122334455@g.us', name: 'Family', is_group: true, timestamp: NOW - 3 * 3600e3, unread: 6, last_message: 'Sab theek?' },
  { id: '923005551234@c.us', name: 'Boss', is_group: false, timestamp: NOW - 26 * 3600e3, unread: 1, last_message: 'report bhej do' },
];
const MOCK_MESSAGES = {
  '923001234567@c.us': [
    { body: 'assalam o alaikum', fromMe: false, timestamp: NOW - 40 * 60e3 },
    { body: 'report ready hai?', fromMe: false, timestamp: NOW - 20 * 60e3 },
    { body: 'haan, 5 minute mein bhejta hoon', fromMe: true, timestamp: NOW - 15 * 60e3 },
    { body: 'kal milte hain?', fromMe: false, timestamp: NOW - 12 * 60e3 },
  ],
  '923009876543@c.us': [
    { body: 'invoice bhej diya hai', fromMe: false, timestamp: NOW - 80 * 60e3 },
    { body: 'voice note bhej diya hai', fromMe: false, timestamp: NOW - 55 * 60e3 },
  ],
  '120363001122334455@g.us': [
    { body: 'Ammi: khana kha liya?', fromMe: false, timestamp: NOW - 4 * 3600e3, author: '923001112223@c.us' },
    { body: 'Sab theek?', fromMe: false, timestamp: NOW - 3 * 3600e3, author: '923001112223@c.us' },
  ],
  '923005551234@c.us': [
    { body: 'report bhej do', fromMe: false, timestamp: NOW - 26 * 3600e3 },
  ],
};

function mockMessages(chatId, limit) {
  const raw = MOCK_MESSAGES[chatId] || [];
  const chat = MOCK_CHATS.find((c) => c.id === chatId) || {};
  return raw.map((m, i) => ({
    id: `mock_${chatId}_${i}`,
    body: m.body,
    timestamp: m.timestamp,
    from_me: !!m.fromMe,
    sender: m.fromMe ? 'Me' : (m.author ? `+${String(m.author).split('@')[0]}` : (chat.name || '')),
    chat_id: chatId,
    chat_name: chat.name || chatId,
    is_group: chatId.endsWith('@g.us'),
    type: 'chat',
    is_unread: false,
  })).slice(-limit);
}

// ── WhatsApp client ────────────────────────────────────────────────────────
function chromePath() {
  if (process.env.WA_CHROME && fs.existsSync(process.env.WA_CHROME)) return process.env.WA_CHROME;
  const candidates = [
    'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
    'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe',
    'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
    'C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe',
    '/usr/bin/google-chrome',
    '/usr/bin/chromium',
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  ];
  return candidates.find((p) => fs.existsSync(p)) || undefined;
}

async function startClient() {
  let Client, LocalAuth, QRCode;
  try {
    ({ Client, LocalAuth } = require('whatsapp-web.js'));
    QRCode = require('qrcode');
  } catch (err) {
    state = 'error';
    lastError = 'dependencies missing — run npm install in mcp_servers/whatsapp/sidecar';
    log(lastError);
    await postEvent({ type: 'status', name: 'WhatsApp', state: 'error', error: lastError });
    return;
  }

  const executablePath = chromePath();
  if (!executablePath) {
    state = 'error';
    lastError = 'No Chrome/Edge found. Install Chrome or set WA_CHROME.';
    log(lastError);
    await postEvent({ type: 'status', name: 'WhatsApp', state: 'error', error: lastError });
    return;
  }

  client = new Client({
    // dataPath only: LocalAuth appends "session", giving
    // config/whatsapp_web/session — the folder .gitignore already protects.
    authStrategy: new LocalAuth({ dataPath: DATA_DIR }),
    puppeteer: {
      headless: true,
      executablePath,
      args: [
        '--no-sandbox',
        '--disable-setuid-sandbox',
        '--disable-gpu',
        '--disable-dev-shm-usage',
        '--no-first-run',
        '--no-default-browser-check',
      ],
    },
    webVersionCache: { type: 'none' },
  });

  client.on('qr', async (qr) => {
    if (qr === lastQr) return;
    lastQr = qr;
    try {
      await QRCode.toFile(QR_PNG, qr, { width: 360, margin: 2 });
      log('QR saved to', QR_PNG);
      await postEvent({ type: 'qr', path: QR_PNG });
    } catch (err) {
      log('could not write QR:', err.message);
    }
    setState('qr');
  });

  client.on('authenticated', () => {
    log('authenticated');
    try { if (fs.existsSync(QR_PNG)) fs.unlinkSync(QR_PNG); } catch (_) {}
    setState('loading');
  });

  client.on('ready', async () => {
    me = (client.info && client.info.wid && client.info.wid.user) || '';
    bootRetried = false;
    disconnectRestarts = 0;
    log('ready as', me);
    try { if (fs.existsSync(QR_PNG)) fs.unlinkSync(QR_PNG); } catch (_) {}
    setState('ready', { me });
  });

  client.on('auth_failure', async (msg) => {
    lastError = String(msg || 'authentication failed');
    log('auth failure:', lastError);
    setState('disconnected', { error: lastError });
  });

  client.on('disconnected', async (reason) => {
    lastError = `disconnected: ${reason}`;
    log(lastError);
    setState('disconnected', { error: lastError });
    if (MOCK || restarting || disconnectRestarts >= 3) return;
    disconnectRestarts += 1;
    const delay = 3000 * disconnectRestarts;
    log(`restarting in ${delay} ms (attempt ${disconnectRestarts})`);
    setTimeout(() => {
      restartClient().catch((err) => log('restart failed:', err.message));
    }, delay);
  });

  client.on('message', async (msg) => {
    try {
      const remote = String((msg.id && msg.id.remote) || '');
      if (!remote || remote === 'status@broadcast') return;
      // Resolve the saved address-book name. The raw event only carries
      // notifyName (the sender's own pushname), which is why notifications
      // used to say "awais13632" instead of "Awais 2".
      let info = null;
      try {
        info = await pageEval(realNameInfo, remote);
      } catch (err) {
        log('name lookup failed (notification continues):', err.message);
      }
      if (!info || (!info.name && !info.pushname)) {
        try {
          const chat = await msg.getChat();
          if (chat) {
            info = info || {};
            info.name = info.name || chat.name || '';
            info.isGroup = !!(info.isGroup || chat.isGroup);
          }
        } catch (err) {
          log('getChat failed (notification continues):', err.message);
        }
      }
      const isGroup = !!(info && info.isGroup) || remote.endsWith('@g.us');
      const raw = msg._data || {};
      const pushname = String((info && info.pushname) || raw.notifyName || raw.pushname || '');
      const phone = remote.endsWith('@c.us') ? `+${remote.split('@')[0]}` : '';
      const chatName = (info && info.name) || '';
      let sender;
      if (msg.fromMe) sender = 'Me';
      else if (isGroup) sender = pushname || phone || 'Member';
      else sender = chatName || pushname || phone || remote;
      await postEvent({
        type: 'message',
        id: msg.id && msg.id._serialized,
        chat_id: remote,
        chat_name: chatName || pushname || phone || remote,
        sender,
        sender_name: isGroup ? sender : (chatName || pushname || phone || remote),
        username: pushname,
        is_saved: !!(info && info.isSaved),
        from_me: !!msg.fromMe,
        is_group: isGroup,
        is_status: false,
        body: String(msg.body || '').slice(0, 500),
        msg_type: msg.type,
        timestamp: (msg.timestamp || 0) * 1000,
      });
    } catch (err) {
      log('message event failed:', err.message);
    }
  });

  client.on('loading_screen', (percent, message) => {
    log(`loading ${percent}% ${message || ''}`.trim());
  });

  client.on('change_state', (s) => log('state change:', s));

  log('starting WhatsApp Web…');
  client.initialize().catch(async (err) => {
    const message = String((err && err.message) || err);
    const corruptProfile =
      /Cannot read propert(?:y|ies) of (?:null|undefined)|reading ['"]Socket['"]/i.test(
        message,
      );
    const transient =
      corruptProfile ||
      /already running|Navigating frame was detached|detached|Target closed|Session closed/i.test(
        message,
      );
    if (!bootRetried && transient) {
      bootRetried = true;
      log(`startup failed (${message}) - clearing the browser and retrying`);
      killChromeForProfile();
      if (corruptProfile) clearSessionProfile();
      await new Promise((r) => setTimeout(r, 2000));
      client = null;
      await startClient();
      return;
    }
    lastError = message;
    state = 'error';
    log('initialize failed:', message);
    postEvent({ type: 'status', name: 'WhatsApp', state: 'error', error: lastError });
  });
}

// ── read helpers ───────────────────────────────────────────────────────────
// whatsapp-web.js's client.getChats()/getChatById() go through
// window.WWebJS.getChatModel(), which reads chat.lastReceivedKey via
// IndexedDB. On accounts using the new LID addressing (@lid) that read throws
// "No key or key range specified", which made EVERY chat call fail with an
// opaque error. The page functions below read the same collections directly
// and never touch that code path. Each chat/message is wrapped in its own
// try/catch, so one odd entry cannot sink the whole response.

// A hung page.evaluate() used to hang the whole HTTP endpoint (the caller
// only saw a timeout 90s later). Race every evaluate against a guard so a
// busy/sleeping WhatsApp tab fails fast with a readable error instead.
const PAGE_EVAL_TIMEOUT_MS = 30000;

function withTimeout(promise, ms, message) {
  let timer;
  const guard = new Promise((_, reject) => {
    timer = setTimeout(() => reject(new Error(message)), ms);
    if (timer.unref) timer.unref();
  });
  return Promise.race([promise, guard]).finally(() => clearTimeout(timer));
}

// WhatsApp Web reloads itself after linking/updating, and puppeteer's cached
// page/frame can be left detached. Always work from the live page object so a
// reload does not poison every later call.
async function livePage() {
  if (!client) return null;
  let browser = client.pupBrowser || null;
  if (!browser && client.pupPage && typeof client.pupPage.browser === 'function') {
    try {
      browser = client.pupPage.browser();
    } catch (_) {
      browser = null;
    }
  }
  if (!browser) return null;
  if (typeof browser.isConnected === 'function' && !browser.isConnected()) {
    // The browser process died; the cached page objects are stale.
    return null;
  }
  let pages = [];
  try {
    pages = await Promise.resolve(browser.pages());
  } catch (err) {
    // The browser connection is gone (crashed or was killed).
    return null;
  }
  const open = (pages || []).filter((p) => p && !p.isClosed());
  const wa = open.find((p) => String(p.url()).includes('web.whatsapp.com'));
  const page = wa || open.find((p) => !String(p.url()).startsWith('devtools://')) || null;
  if (page) client.pupPage = page;
  return page;
}

async function waitForWhatsApp(page, timeout = 45000) {
  try {
    await page.waitForFunction(
      () => {
        try {
          return !!(window.WWebJS && window.require && window.require('WAWebCollections'));
        } catch (e) {
          return false;
        }
      },
      { timeout, polling: 500 },
    );
    return true;
  } catch (_) {
    return false;
  }
}

let restarting = null;

// A full client restart is the last resort when WhatsApp Web's page cannot be
// recovered; the linked session lives on disk, so nothing needs re-scanning.
async function restartClient() {
  if (MOCK) return;
  if (restarting) return restarting;
  restarting = (async () => {
    log('restarting WhatsApp client');
    setState('starting');
    let browserPid = null;
    try {
      const proc =
        client && client.pupBrowser && client.pupBrowser.process
          ? client.pupBrowser.process()
          : null;
      browserPid = proc ? proc.pid : null;
    } catch (_) {
      browserPid = null;
    }
    try {
      if (client) {
        await withTimeout(Promise.resolve(client.destroy()), 20000, 'client destroy timed out');
      }
    } catch (err) {
      log('client destroy failed:', err.message);
    }
    // destroy() can resolve before Chrome has exited, and then the relaunch
    // fails with "browser is already running".
    if (browserPid) {
      try {
        execFileSync('taskkill', ['/T', '/F', '/PID', String(browserPid)], {
          stdio: 'ignore',
          windowsHide: true,
        });
      } catch (_) {
        /* already gone */
      }
    }
    killChromeForProfile();
    client = null;
    await new Promise((r) => setTimeout(r, 1800));
    await startClient();
  })().finally(() => {
    restarting = null;
  });
  return restarting;
}

async function pageEval(fn, ...args) {
  if (MOCK) return null;
  let lastErr = new Error(`WhatsApp client is not running (${state})`);
  let sawDetached = false;
  for (let attempt = 0; attempt < 4; attempt++) {
    let page = null;
    try {
      page = await livePage();
    } catch (err) {
      lastErr = err;
    }
    if (page) {
      try {
        return await withTimeout(
          Promise.resolve(page.evaluate(fn, ...args)),
          PAGE_EVAL_TIMEOUT_MS,
          'WhatsApp page did not respond in time (busy)',
        );
      } catch (err) {
        lastErr = err;
        const msg = String((err && err.message) || err);
        const transient =
          /Execution context was destroyed|Cannot read properties of undefined|detached Frame|Target closed|Session closed|frame was detached|Navigating frame|Protocol error|Node with given id|context was destroyed/i.test(
            msg,
          );
        if (!transient) throw err;
        sawDetached = true;
        log(`page detached (attempt ${attempt + 1}) - recovering`);
        if (attempt >= 1) {
          try {
            await withTimeout(
              Promise.resolve(page.reload({ waitUntil: 'domcontentloaded', timeout: 25000 })),
              30000,
              'page reload timed out',
            );
          } catch (reloadErr) {
            log('page reload failed:', reloadErr.message);
          }
          await new Promise((r) => setTimeout(r, 2000));
          await waitForWhatsApp(page, 45000);
        }
      }
    }
    await new Promise((r) => setTimeout(r, 1000 + attempt * 1000));
  }
  if (sawDetached) {
    // Heal in the background: the next request gets a fresh WhatsApp page.
    restartClient().catch((err) => log('restart failed:', err.message));
  }
  throw lastErr;
}

function realListChats(limit) {
  const chats = window.require('WAWebCollections').Chat.getModelsArray();
  const rows = [];
  for (const chat of chats) {
    try {
      const id = (chat.id && chat.id._serialized) || String(chat.id || '');
      if (!id || id === '0@c.us' || id === 'status@broadcast') continue;
      let preview = '';
      try {
        const arr = chat.msgs && chat.msgs.getModelsArray ? chat.msgs.getModelsArray() : null;
        const lm = arr && arr.length ? arr[arr.length - 1] : null;
        if (lm) {
          preview = String(lm.body || lm.caption || (lm.type ? '[' + lm.type + ']' : ''))
            .replace(/\s+/g, ' ')
            .slice(0, 120);
        }
      } catch (e) {
        preview = '';
      }
      rows.push({
        id,
        name: String(chat.name || chat.formattedTitle || (chat.contact && (chat.contact.name || chat.contact.pushname)) || ''),
        isGroup: !!(chat.groupMetadata || (chat.id && chat.id.server === 'g.us')),
        t: Number(chat.t || 0),
        unread: Number(chat.unreadCount || 0),
        preview,
      });
    } catch (e) {
      /* skip this chat only */
    }
  }
  rows.sort((a, b) => b.t - a.t);
  return rows.slice(0, Math.max(1, Math.min(limit || 20, 80)));
}

function realResolveChat(needle) {
  const C = window.require('WAWebCollections');
  const chats = C.Chat.getModelsArray();
  const raw = String(needle || '').trim();
  const digits = raw.replace(/\D/g, '');
  const norm = (s) =>
    String(s || '')
      .toLowerCase()
      .replace(/[^a-z0-9\u0600-\u06ff]+/g, ' ')
      .trim();
  const target = norm(raw);
  const lev = (a, b) => {
    const m = a.length;
    const n = b.length;
    if (!m) return n;
    if (!n) return m;
    let prev = Array.from({ length: n + 1 }, (_, j) => j);
    for (let i = 1; i <= m; i++) {
      const cur = [i];
      for (let j = 1; j <= n; j++) {
        cur[j] = Math.min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
      }
      prev = cur;
    }
    return prev[n];
  };

  // Candidates: existing chats first (so a send continues the same thread),
  // then named address-book contacts (a saved contact may have no chat yet).
  const candidates = [];
  for (const chat of chats) {
    try {
      const id = (chat.id && chat.id._serialized) || String(chat.id || '');
      if (!id) continue;
      const name = String(chat.name || chat.formattedTitle || (chat.contact && (chat.contact.name || chat.contact.pushname)) || '');
      candidates.push({
        id,
        name,
        isGroup: !!(chat.groupMetadata || (chat.id && chat.id.server === 'g.us')),
      });
    } catch (e) {
      /* skip this chat only */
    }
  }
  for (const contact of C.Contact.getModelsArray()) {
    try {
      const cid = contact.id || {};
      const id = String(cid._serialized || '');
      if (!/@(c\.us|lid)$/.test(id)) continue;
      const name = String(contact.name || contact.pushname || '').trim();
      if (!name) continue; // nameless @lid ghost rows are not sendable contacts
      candidates.push({ id, name, isGroup: false });
    } catch (e) {
      /* skip this contact only */
    }
  }

  let best = null;
  for (const cand of candidates) {
    const id = cand.id;
    const name = String(cand.name || '');
    const n = norm(name);
    let score = 0;
    if (raw && (id.toLowerCase() === raw.toLowerCase() || id.toLowerCase().includes(raw.toLowerCase()))) score = 1;
    else if (digits.length >= 7 && id.replace(/\D/g, '').includes(digits)) score = 0.98;
    else if (n && target) {
      if (n === target) score = 1;
      else if (n.includes(target) || target.includes(n)) score = 0.9;
      else {
        const sim = 1 - lev(n, target) / Math.max(n.length, target.length);
        score = sim >= 0.5 ? sim : 0;
      }
    }
    if (score > 0 && (!best || score > best.score)) {
      best = { id, name, isGroup: !!cand.isGroup, score };
    }
  }
  return best;
}

// Resolve a chat id to the name the user actually gave it in their address
// book. WhatsApp's own event payload uses notifyName (the sender's pushname,
// e.g. "awais13632"), which is NOT what the user saved. Reading the chat /
// contact collections gives the saved name ("Awais 2").
function realNameInfo(chatId) {
  const C = window.require('WAWebCollections');
  const info = {
    id: String(chatId || ''),
    name: '',
    pushname: '',
    isGroup: /@g\.us$/.test(String(chatId || '')),
    isSaved: false,
  };
  const remember = (name, pushname, saved) => {
    if (name && !info.name) info.name = String(name);
    if (pushname && !info.pushname) info.pushname = String(pushname);
    if (saved) info.isSaved = true;
  };
  try {
    const wid = window.require('WAWebWidFactory').createWid(chatId);
    const chat = C.Chat.get(wid);
    if (chat) {
      remember(
        chat.name || chat.formattedTitle || '',
        chat.contact && chat.contact.pushname,
        chat.contact && chat.contact.isMyContact,
      );
      info.isGroup = info.isGroup || !!chat.groupMetadata;
    }
  } catch (e) {
    /* ignore */
  }
  if (!info.name || !info.pushname) {
    try {
      for (const contact of C.Contact.getModelsArray()) {
        let sid = '';
        try {
          sid = (contact.id && contact.id._serialized) || '';
        } catch (e) {
          sid = '';
        }
        if (sid && sid === String(chatId)) {
          remember(contact.name, contact.pushname, contact.isMyContact);
          break;
        }
      }
    } catch (e) {
      /* ignore */
    }
  }
  return info;
}

// Latest messages across all chats, newest first. Only each chat's newest few
// messages are considered, which is enough to answer "what came in recently?"
// without scanning the whole account.
function realRecent(limit) {
  const C = window.require('WAWebCollections');
  const SKIP_TYPES = new Set([
    'e2e_notification', 'notification_template', 'gp2', 'protocol', 'keep_in_chat',
  ]);
  const chats = C.Chat.getModelsArray();
  const all = [];
  const perChat = 3;
  for (const chat of chats) {
    try {
      const id = (chat.id && chat.id._serialized) || String(chat.id || '');
      if (!id || id === '0@c.us' || id === 'status@broadcast') continue;
      const chatName = String(chat.name || chat.formattedTitle || '') || id;
      const isGroup = !!(chat.groupMetadata || (chat.id && chat.id.server === 'g.us'));
      const arr = chat.msgs && chat.msgs.getModelsArray ? chat.msgs.getModelsArray() : [];
      for (const m of arr.slice(-perChat)) {
        try {
          if (m.isNotification || SKIP_TYPES.has(String(m.type || ''))) continue;
          const idObj = m.id;
          const fromMe = !!(idObj && idObj.fromMe);
          const authorId = (m.author && m.author._serialized) || (m.from && m.from._serialized) || '';
          const notify = String(m.notifyName || '').trim();
          let sender = 'Me';
          if (!fromMe) {
            if (isGroup) sender = notify || (authorId.endsWith('@c.us') ? '+' + authorId.split('@')[0] : '') || 'Member';
            else sender = chatName || notify || (authorId.endsWith('@c.us') ? '+' + authorId.split('@')[0] : '') || 'Contact';
          }
          all.push({
            id: (idObj && idObj._serialized) || String(idObj || ''),
            body: String(m.body || m.caption || ''),
            timestamp: Number(m.t || 0) * 1000,
            from_me: fromMe,
            sender,
            chat_id: id,
            chat_name: chatName,
            is_group: isGroup,
            type: m.type || 'chat',
            is_unread: false,
          });
        } catch (e) {
          /* skip this message */
        }
      }
    } catch (e) {
      /* skip this chat */
    }
  }
  all.sort((a, b) => b.timestamp - a.timestamp);
  return all.slice(0, Math.max(1, Math.min(limit || 10, 50)));
}

// client.getContacts() goes through window.WWebJS.getContacts(), which hangs
// forever on LID accounts (same family of bug as getChats()). Reading the
// contact collection directly is instant and never blocks the HTTP endpoint.
function realContacts() {
  const C = window.require('WAWebCollections');
  const rows = [];
  for (const contact of C.Contact.getModelsArray()) {
    try {
      const id = contact.id || {};
      const serialized = String(id._serialized || '');
      if (!/@(c\.us|lid)$/.test(serialized)) continue;
      const number = String(id.user || '');
      if (number.length < 7) continue;
      rows.push({
        name: contact.name || '',
        pushname: contact.pushname || '',
        number,
        saved: !!contact.isMyContact,
        lid: serialized.endsWith('@lid'),
        id: serialized,
      });
    } catch (e) {
      /* skip this contact only */
    }
  }
  return rows;
}

function realCounts() {
  const C = window.require('WAWebCollections');
  let total = 0, personal = 0, groups = 0, unread = 0;
  for (const chat of C.Chat.getModelsArray()) {
    try {
      const id = (chat.id && chat.id._serialized) || '';
      if (!id || id === '0@c.us' || id === 'status@broadcast') continue;
      total++;
      const isGroup = !!(chat.groupMetadata || (chat.id && chat.id.server === 'g.us'));
      if (isGroup) groups++; else personal++;
      if (Number(chat.unreadCount || 0) > 0) unread++;
    } catch (e) {
      /* skip */
    }
  }
  return { total, personal, groups, unread };
}

// The raw Contact collection holds every identity WhatsApp has ever seen
// (~12k on a normal account, mostly @lid ghost rows with no name). Those are
// not contacts the user can message. A human contact list is: every one-to-one
// chat plus named address-book contacts. Dedupe by phone number / LID id.
function realContactList() {
  const C = window.require('WAWebCollections');
  const map = new Map();
  const add = (row) => {
    const name = String(row.name || '').trim();
    const pushname = String(row.pushname || '').trim();
    if (!name && !pushname) return; // ghost LID row: no human label
    const digits = String(row.number || '').replace(/\D/g, '');
    if (digits.length < 7) return;
    // WhatsApp stores the same person twice: once under a @lid identity and
    // once under the real phone (@c.us). Merge them by their visible name so
    // "22 Awais" becomes the real handful of people.
    const label = String(name || pushname)
      .toLowerCase()
      .replace(/[^a-z0-9\u0600-\u06ff]+/g, ' ')
      .trim();
    const key = label
      ? 'n:' + label
      : row.lid
        ? 'l:' + digits
        : 'p:' + digits.slice(-10);
    const current = map.get(key);
    const candidate = { ...row, name, pushname };
    if (!current) {
      map.set(key, candidate);
    } else if (current.lid && !candidate.lid) {
      // Prefer the dialable phone row when both identities exist.
      map.set(key, candidate);
    }
  };
  for (const chat of C.Chat.getModelsArray()) {
    try {
      const id = chat.id || {};
      const serialized = String(id._serialized || '');
      if (!/@(c\.us|lid)$/.test(serialized)) continue;
      const contact = chat.contact || {};
      add({
        name: String(chat.name || chat.formattedTitle || contact.name || '').trim(),
        pushname: String(contact.pushname || '').trim(),
        number: String(id.user || ''),
        saved: !!contact.isMyContact,
        lid: serialized.endsWith('@lid'),
        id: serialized,
        chat: true,
      });
    } catch (e) {
      /* skip this chat only */
    }
  }
  for (const contact of C.Contact.getModelsArray()) {
    try {
      const id = contact.id || {};
      const serialized = String(id._serialized || '');
      if (!/@(c\.us|lid)$/.test(serialized)) continue;
      add({
        name: String(contact.name || '').trim(),
        pushname: String(contact.pushname || '').trim(),
        number: String(id.user || ''),
        saved: !!contact.isMyContact,
        lid: serialized.endsWith('@lid'),
        id: serialized,
      });
    } catch (e) {
      /* skip this contact only */
    }
  }
  const rows = [...map.values()];
  rows.sort((a, b) =>
    String(a.name || a.pushname || '').localeCompare(
      String(b.name || b.pushname || ''),
      undefined,
      { sensitivity: 'base' },
    ),
  );
  return rows;
}

async function realMessages(chatId, limit, cutoffMs) {
  const chat = window.require('WAWebCollections').Chat.get(
    window.require('WAWebWidFactory').createWid(chatId),
  );
  if (!chat) return { error: 'chat not found' };
  const filter = (m) => !m.isNotification;
  let msgs = chat.msgs && chat.msgs.getModelsArray ? chat.msgs.getModelsArray().filter(filter) : [];
  let guard = 0;
  while (msgs.length < limit && guard++ < 12) {
    const more = await window.require('WAWebChatLoadMessages').loadEarlierMsgs({ chat });
    if (!more || !more.length) break;
    msgs = [...more.filter(filter), ...msgs];
  }
  msgs.sort((a, b) => (a.t || 0) - (b.t || 0));
  if (cutoffMs) msgs = msgs.filter((m) => (m.t || 0) * 1000 >= cutoffMs);
  msgs = msgs.slice(-limit);

  const chatName = String(chat.name || chat.formattedTitle || '') || chatId;
  const isGroup = !!(chat.groupMetadata || (chat.id && chat.id.server === 'g.us'));
  const row = (m) => {
    const idObj = m.id;
    const id = (idObj && idObj._serialized) || String(idObj || '');
    const fromMe = !!(idObj && idObj.fromMe);
    const authorId = (m.author && m.author._serialized) || (m.from && m.from._serialized) || '';
    let sender = 'Me';
    if (!fromMe) {
      const notify = String(m.notifyName || '').trim();
      if (isGroup) {
        sender = notify || (authorId.endsWith('@c.us') ? '+' + authorId.split('@')[0] : '') || 'Member';
      } else {
        // One-to-one: always the name the user saved, never the pushname.
        sender = chatName || notify || (authorId.endsWith('@c.us') ? '+' + authorId.split('@')[0] : '') || 'Contact';
      }
    }
    return {
      id,
      body: String(m.body || m.caption || ''),
      timestamp: Number(m.t || 0) * 1000,
      from_me: fromMe,
      sender,
      chat_id: chatId,
      chat_name: chatName,
      is_group: isGroup,
      type: m.type || 'chat',
      is_unread: false,
    };
  };
  return { chat: { id: chatId, name: chatName, isGroup }, rows: msgs.map(row) };
}

async function realSearch(query, chatId, limit) {
  const C = window.require('WAWebCollections');
  const result = await C.Msg.search(query, undefined, limit, chatId || undefined);
  const chats = C.Chat.getModelsArray();
  const byId = new Map();
  for (const chat of chats) {
    try {
      byId.set(chat.id._serialized, chat);
    } catch (e) {
      /* ignore */
    }
  }
  const rows = [];
  for (const m of result.messages || []) {
    try {
      const remote = String((m.id && m.id.remote) || '');
      const chat = byId.get(remote);
      const chatName = String((chat && (chat.name || chat.formattedTitle)) || remote);
      const isGroup = !!(chat && (chat.groupMetadata || (chat.id && chat.id.server === 'g.us')));
      const idObj = m.id;
      const fromMe = !!(idObj && idObj.fromMe);
      const authorId = (m.author && m.author._serialized) || (m.from && m.from._serialized) || '';
      let sender = 'Me';
      if (!fromMe) {
        const notify = String(m.notifyName || '').trim();
        if (isGroup) {
          sender = notify || (authorId.endsWith('@c.us') ? '+' + authorId.split('@')[0] : '') || 'Member';
        } else {
          sender = chatName || notify || (authorId.endsWith('@c.us') ? '+' + authorId.split('@')[0] : '') || 'Contact';
        }
      }
      rows.push({
        id: (idObj && idObj._serialized) || String(idObj || ''),
        body: String(m.body || m.caption || ''),
        timestamp: Number(m.t || 0) * 1000,
        from_me: fromMe,
        sender,
        chat_id: remote,
        chat_name: chatName,
        is_group: isGroup,
        type: m.type || 'chat',
        is_unread: false,
      });
    } catch (e) {
      /* skip this hit only */
    }
  }
  return rows;
}

function readBody(req, limit) {
  return new Promise((resolve, reject) => {
    let size = 0;
    const chunks = [];
    req.on('data', (chunk) => {
      size += chunk.length;
      if (size > limit) {
        reject(new Error('request body too large'));
        req.destroy();
        return;
      }
      chunks.push(chunk);
    });
    req.on('end', () => resolve(Buffer.concat(chunks).toString('utf8')));
    req.on('error', reject);
  });
}

async function sendText(chatId, message) {
  if (MOCK) return { mock: true };
  if (!client) throw new Error('WhatsApp client is not running');
  // Same hang-risk as pageEval(): never let one send block the bridge.
  await withTimeout(
    Promise.resolve(client.sendMessage(chatId, String(message))),
    40000,
    'WhatsApp send did not respond in time (busy)',
  );
  return { ok: true };
}

function mockChatRows(limit, unreadOnly) {
  return MOCK_CHATS.filter((c) => !unreadOnly || c.unread > 0)
    .slice(0, limit)
    .map((c) => ({
      id: c.id,
      name: c.name,
      is_group: !!c.is_group,
      timestamp: c.timestamp,
      unread: c.unread,
      last_message: c.last_message,
    }));
}

function mockResolveChat(needle) {
  if (!needle) return MOCK_CHATS[0];
  const n = String(needle).toLowerCase();
  const digits = n.replace(/\D/g, '');
  const byDigits = () => {
    if (digits.length < 7) return null;
    return MOCK_CHATS.find((c) => String(c.id).replace(/\D/g, '').includes(digits));
  };
  return (
    MOCK_CHATS.find((c) => String(c.id).toLowerCase() === n) ||
    MOCK_CHATS.find((c) => c.name.toLowerCase().includes(n)) ||
    byDigits() ||
    null
  );
}

// Shape both backends into the same JSON so server.py stays simple.
async function listChats(limit, unreadOnly) {
  if (MOCK) return mockChatRows(limit, unreadOnly);
  const rows = await pageEval(realListChats, limit);
  const out = rows.map((r) => ({
    id: r.id,
    name: r.name,
    is_group: !!r.isGroup,
    timestamp: Number(r.t || 0) * 1000,
    unread: Number(r.unread || 0),
    last_message: String(r.preview || ''),
  }));
  return unreadOnly ? out.filter((c) => c.unread > 0) : out;
}

async function resolveTarget(needle) {
  if (MOCK) return mockResolveChat(needle);
  const target = await pageEval(realResolveChat, String(needle || ''));
  return target && target.id ? target : null;
}

async function messagesOf(chatId, limit, days) {
  if (MOCK) {
    const rows = mockMessages(chatId, Math.max(limit, 1)).slice(-limit);
    const chat = mockResolveChat(chatId);
    return { chat_name: (chat && chat.name) || chatId, messages: rows };
  }
  const cutoff = days > 0 ? Date.now() - days * 86400e3 : 0;
  const payload = await pageEval(realMessages, chatId, limit, cutoff);
  if (!payload) return { chat_name: chatId, messages: [] };
  if (payload.error) throw new Error(payload.error);
  return {
    chat_name: (payload.chat && payload.chat.name) || chatId,
    messages: payload.rows || [],
  };
}


// ── HTTP API ───────────────────────────────────────────────────────────────
function json(res, code, payload) {
  const body = Buffer.from(JSON.stringify(payload), 'utf8');
  res.writeHead(code, { 'Content-Type': 'application/json; charset=utf-8', 'Content-Length': body.length });
  res.end(body);
}

function authed(req) {
  const token = req.headers['x-stonica-token'] || '';
  return Boolean(TOKEN) && token === TOKEN;
}

async function handle(req, res) {
  const url = new URL(req.url, `http://127.0.0.1:${PORT}`);
  const route = url.pathname.replace(/\/+$/, '') || '/';

  if (route === '/health') {
    let pageState = MOCK ? 'mock' : 'missing';
    if (!MOCK) {
      try {
        const page = await livePage();
        if (page) pageState = page.isClosed() ? 'closed' : 'open';
      } catch (_) {
        pageState = 'unknown';
      }
      // The browser can die without whatsapp-web.js noticing (no
      // "disconnected" event). Heal it from the health check.
      if (pageState !== 'open' && state === 'ready' && !restarting) {
        restartClient().catch((err) => log('restart failed:', err.message));
      }
    }
    return json(res, 200, {
      ok: true,
      state: MOCK ? 'ready' : state,
      me: MOCK ? '923001234567' : me,
      mock: MOCK,
      page: pageState,
      since: new Date(startedAt).toISOString(),
      last_error: lastError,
    });
  }

  if (!authed(req)) return json(res, 403, { error: 'forbidden' });
  if (MOCK && state !== 'ready') state = 'ready';
  if (!MOCK && state !== 'ready' && route !== '/send') {
    return json(res, 409, { error: `WhatsApp is not ready yet (${state})`, state });
  }

  let body = null;
  if (route === '/send') {
    if (req.method !== 'POST') return json(res, 405, { error: 'POST only' });
    try {
      body = await readBody(req, 65536);
    } catch (err) {
      return json(res, 413, { error: String((err && err.message) || err) });
    }
    if (!MOCK && state !== 'ready') {
      return json(res, 409, { error: `WhatsApp is not ready yet (${state})`, state });
    }
  }

  try {
    if (route === '/send') {
      let payload = {};
      try { payload = JSON.parse(body || '{}'); } catch (e) {
        return json(res, 400, { error: 'invalid JSON body' });
      }
      const chat = String(payload.chat || '').trim();
      const message = String(payload.message ?? payload.text ?? '');
      if (!chat || !message) return json(res, 400, { error: 'chat and message required' });
      const target = await resolveTarget(chat);
      if (!target) return json(res, 404, { error: `chat not found: ${chat}` });
      if (!MOCK) {
        // Sending has real consequences — do not accept a weak guess.
        const score = Number(target.score);
        if (!Number.isFinite(score) || score < 0.75) {
          return json(res, 409, {
            error: `no confident match for "${chat}" (best: "${target.name || ''}", score ${Number.isFinite(score) ? score.toFixed(2) : '0'}) — confirm the recipient first`,
            best: target.name || null,
          });
        }
      }
      await sendText(target.id, message);
      log('send accepted ->', target.name || chat, '| id:', target.id);
      return json(res, 200, { ok: true, to: target.name || chat, chat_id: target.id });
    }

    if (route === '/chats') {
      const limit = Math.max(1, Math.min(Number(url.searchParams.get('limit') || 15), 50));
      const unreadOnly = url.searchParams.get('unread_only') === '1';
      return json(res, 200, { chats: await listChats(limit, unreadOnly) });
    }

    if (route === '/messages') {
      const limit = Math.max(1, Math.min(Number(url.searchParams.get('limit') || 20), 100));
      const days = Math.max(0, Number(url.searchParams.get('days') || 0));
      const chat = await resolveTarget(url.searchParams.get('chat'));
      if (!chat) return json(res, 404, { error: 'chat not found' });
      const payload = await messagesOf(chat.id, limit, days);
      return json(res, 200, { chat_name: payload.chat_name, messages: payload.messages });
    }

    if (route === '/search') {
      const q = String(url.searchParams.get('q') || '').trim();
      if (!q) return json(res, 400, { error: 'q required' });
      const limit = Math.max(1, Math.min(Number(url.searchParams.get('limit') || 20), 50));
      if (MOCK) {
        const hits = [];
        for (const chat of MOCK_CHATS) {
          for (const msg of mockMessages(chat.id, 50)) {
            if (msg.body.toLowerCase().includes(q.toLowerCase())) hits.push(msg);
          }
        }
        return json(res, 200, { messages: hits.slice(-limit).reverse() });
      }
      const chatParam = url.searchParams.get('chat');
      let scopeId = null;
      if (chatParam) {
        const chat = await resolveTarget(chatParam);
        if (chat) scopeId = chat.id;
      }
      try {
        const rows = await pageEval(realSearch, q, scopeId, limit);
        return json(res, 200, { messages: rows.slice(0, limit) });
      } catch (err) {
        // WhatsApp's own search can be flaky on LID accounts. Do not fail the
        // whole call: report an empty result plus a note the model can relay.
        log('search failed:', err.message);
        return json(res, 200, { messages: [], note: `search unavailable: ${err.message}` });
      }
    }

    if (route === '/counts') {
      let counts;
      let contacts = [];
      if (MOCK) {
        const total = MOCK_CHATS.length;
        const groups = MOCK_CHATS.filter((c) => c.is_group).length;
        const unread = MOCK_CHATS.filter((c) => c.unread > 0).length;
        counts = { total, personal: total - groups, groups, unread };
        contacts = MOCK_CHATS.filter((c) => !c.is_group).map((c) => ({ saved: true }));
      } else {
        counts = await pageEval(realCounts);
        // Contact totals live next to chat totals so one lookup answers both
        // "kitne chats" and "kitne contacts" without a second round trip.
        try {
          contacts = await pageEval(realContactList);
        } catch (e) {
          contacts = [];
        }
      }
      return json(res, 200, {
        ...counts,
        contacts: contacts.length,
        contacts_saved: contacts.filter((c) => !!c.saved).length,
      });
    }

    if (route === '/recent') {
      const limit = Math.max(1, Math.min(Number(url.searchParams.get('limit') || 10), 50));
      const incoming = url.searchParams.get('incoming') === '1';
      if (MOCK) {
        const all = [];
        for (const c of MOCK_CHATS) all.push(...mockMessages(c.id, 10));
        all.sort((a, b) => b.timestamp - a.timestamp);
        return json(res, 200, { messages: all.slice(0, limit) });
      }
      const rows = await pageEval(realRecent, limit);
      return json(res, 200, {
        messages: (incoming ? rows.filter((m) => !m.from_me) : rows).slice(0, limit),
      });
    }

    if (route === '/contacts') {
      const q = String(url.searchParams.get('q') || '').trim().toLowerCase();
      const savedOnly = url.searchParams.get('saved') === '1';
      const limit = Math.max(1, Math.min(Number(url.searchParams.get('limit') || 15), 5000));
      let contacts;
      if (MOCK) {
        contacts = MOCK_CHATS.filter((c) => !c.is_group).map((c) => ({
          name: c.name, pushname: c.name, number: String(c.id).split('@')[0], saved: true, lid: false,
        }));
      } else {
        // Named chats + named address-book contacts only. The raw collection
        // has thousands of nameless @lid rows that are not real contacts.
        contacts = await pageEval(realContactList);
      }
      const allTotal = contacts.length;
      if (savedOnly) {
        contacts = contacts.filter((c) => !!c.saved);
      }
      const total = contacts.length;
      const savedCount = contacts.filter((c) => !!c.saved).length;
      if (q) {
        contacts = contacts.filter((c) =>
          String(c.name || '').toLowerCase().includes(q)
          || String(c.pushname || '').toLowerCase().includes(q)
          || String(c.number).includes(q));
      }
      contacts.sort((a, b) => Number(b.saved) - Number(a.saved));
      return json(res, 200, {
        contacts: contacts.slice(0, limit),
        total,
        matches: contacts.length,
        saved: savedCount,
        all: allTotal,
      });
    }

    // Explicit contact save. Never called automatically by /send — the Python
    // side puts this behind the HUD confirmation gate.
    if (route === '/contact/save') {
      if (req.method !== 'POST') return json(res, 405, { error: 'POST only' });
      try {
        body = await readBody(req, 65536);
      } catch (err) {
        return json(res, 413, { error: String((err && err.message) || err) });
      }
      let payload = {};
      try { payload = JSON.parse(body || '{}'); } catch (e) {
        return json(res, 400, { error: 'invalid JSON body' });
      }
      const number = String(payload.number || '').replace(/\D/g, '');
      const first = String(payload.first_name || '').trim();
      const last = String(payload.last_name || '').trim();
      if (number.length < 7) {
        return json(res, 400, { error: 'valid phone number with country code required' });
      }
      if (!first) return json(res, 400, { error: 'contact name required' });
      if (MOCK) return json(res, 200, { ok: true, mock: true, number, name: first });
      try {
        await withTimeout(
          Promise.resolve(client.saveOrEditAddressbookContact(number, first, last, false)),
          20000,
          'WhatsApp contact save did not respond in time (busy)',
        );
        log('contact saved ->', first, number);
        return json(res, 200, {
          ok: true,
          number,
          name: `${first}${last ? ' ' + last : ''}`,
        });
      } catch (err) {
        return json(res, 500, { error: String((err && err.message) || err) });
      }
    }

    if (route === '/context') {
      const messageId = String(url.searchParams.get('message_id') || '');
      const radius = Math.max(1, Math.min(Number(url.searchParams.get('radius') || 3), 10));
      const chat = await resolveTarget(url.searchParams.get('chat'));
      if (!chat) return json(res, 404, { error: 'chat not found' });
      const payload = await messagesOf(chat.id, radius * 2 + 60, 0);
      const all = payload.messages;
      const idx = all.findIndex((m) => m.id === messageId);
      if (idx < 0) return json(res, 200, { chat_name: payload.chat_name, messages: [] });
      return json(res, 200, {
        chat_name: payload.chat_name,
        messages: all.slice(Math.max(0, idx - radius), idx + radius + 1),
      });
    }

    if (route === '/last') {
      const limit = Math.max(1, Math.min(Number(url.searchParams.get('limit') || 20), 50));
      const chat = await resolveTarget(url.searchParams.get('contact'));
      if (!chat) return json(res, 404, { error: 'chat not found' });
      const payload = await messagesOf(chat.id, limit, 0);
      return json(res, 200, { chat_name: payload.chat_name, messages: payload.messages });
    }

    return json(res, 404, { error: 'not found' });
  } catch (err) {
    log('request failed:', err && (err.stack || err.message));
    return json(res, 500, { error: String((err && err.message) || err) });
  }
}

const server = http.createServer((req, res) => {
  handle(req, res).catch((err) => json(res, 500, { error: err.message }));
});

server.on('error', (err) => {
  log('HTTP server error:', err.message);
  process.exit(1);
});

server.listen(PORT, '127.0.0.1', () => {
  log(`local WhatsApp bridge on http://127.0.0.1:${PORT}${MOCK ? ' (mock)' : ''}`);
  if (MOCK) {
    state = 'ready';
    me = '923001234567';
    postEvent({ type: 'status', name: 'WhatsApp', state: 'ready', mock: true });
  } else {
    postEvent({ type: 'status', name: 'WhatsApp', state: 'starting' });
    startClient();
  }
});

function shutdown() {
  log('shutting down');
  try { if (client) client.destroy(); } catch (_) {}
  server.close(() => process.exit(0));
  setTimeout(() => process.exit(0), 3000).unref();
}

process.on('SIGINT', shutdown);
process.on('SIGTERM', shutdown);
process.on('unhandledRejection', (err) => log('unhandled rejection:', err && err.message));
