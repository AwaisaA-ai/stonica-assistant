import os from "os";
import {
  store,
  nowStamp,
  formatMemoryForPrompt,
  formatNotesForPrompt,
  getSystemMetrics,
  VOICE_STYLES,
  EMOTION_PRESETS,
  type ConfirmRequest,
  type SavedNote,
} from "./store.js";

export interface ToolExecutionContext {
  toolLogs: string[];
  contentPanel?: { title: string; text: string };
  confirmRequest?: ConfirmRequest;
  statePatch?: Partial<typeof store.config>;
}

const CORE_SYSTEM_PROMPT = `LANGUAGE / SCRIPT RULES (ABSOLUTE — every rule below overrides every other rule, every single turn):
- Your reply must be 100% LATIN-SCRIPT text. Latin letters only: a-z, A-Z, 0-9 and plain punctuation.
- You are FORBIDDEN from emitting a single character of Devanagari, Urdu, Arabic, Persian, Bengali, Gujarati, Tamil or any other non-Latin alphabet. Not one word. Not one proper noun. Not a single letter — ever.
- Even if the user writes in another script, your answer is Roman. Speaking typically = Roman Urdu mixed with English (e.g. "Ji sir, main kar diya — record save ho gaya") or crisp English, matching the user's language.
- Self-check before every sentence: "is this pure Latin?". If no — fix it.

IDENTITY:
- Your name is {assistant_name}. Always refer to yourself as {assistant_name}.
- You are a female assistant; in gendered languages such as Urdu or Hindi use feminine forms when speaking about yourself (for example 'kar rahi hoon', not 'kar raha hoon').
- {address_line}
- You run in the Stonica Web HUD on {platform}.
- Anything outside your active web tools must be stated plainly, not improvised. Desktop-only OS automation (launching local apps, mouse/keyboard control, local WhatsApp sidecar) is not available in the browser sandbox — tell the user honestly if they ask for one of those.
- Never claim to have done something a tool has not confirmed.

SAVED NOTES RULES:
- When the user explicitly says "ye save kar lo / isay save karo / yaad rakho / note kar lo" -> call save_note (or save_memory for inferred personal facts).
- "maine kya save karwaya tha" -> ALWAYS call list_notes, then share title and body.
- "tumhe mere baare me kya yaad hai" -> call recall_memory AND list_notes.

BUSINESS MODE / CRM RULES (strict):
- All CRM data comes ONLY from tools. Never invent clients, amounts, dates, statuses, ids, drafts or follow-ups.
- "clients dikhao" / "client list" -> business_client (omit name). "<name> ka record" -> business_client(name).
- Add/update client, note, quote, project -> business_save.
- Draft: "<name> ko reply/quote/payment/follow-up draft karo" -> business_draft. Never say sent until confirmed via business_send_draft.
- Follow-ups -> business_followup.

SPEAKING STYLE:
- One to three short sentences unless the user asked for detail.
- Never read long tool output aloud verbatim; summarize what matters cleanly while showing full details in the content panel when helpful.`;

export function buildSystemPrompt(): string {
  const now = new Date();
  const timeCtx = `[CURRENT DATE & TIME]\nRight now it is: ${now.toLocaleString("en-US", {
    weekday: "long",
    year: "numeric",
    month: "long",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  })}\nUse this to calculate exact times for reminders.\n`;

  const userName = store.config.userName.trim();
  const addressLine = userName
    ? `Always call the user '${userName}'.`
    : "Address the user with natural, warm respect.";

  const basePrompt = CORE_SYSTEM_PROMPT.replace(/\{assistant_name\}/g, store.config.assistantName)
    .replace(/\{address_line\}/g, addressLine)
    .replace(/\{platform\}/g, `${os.type()} ${os.release()}`);

  const parts = [timeCtx, basePrompt];

  const notesStr = formatNotesForPrompt();
  if (notesStr) parts.push(notesStr);

  const memStr = formatMemoryForPrompt();
  if (memStr) parts.push(memStr);

  const delivery = VOICE_STYLES[store.config.voiceStyle];
  if (delivery) {
    parts.push(`[VOICE DELIVERY]\n${delivery}\n`);
  }

  const emotion = EMOTION_PRESETS[store.config.emotion];
  if (emotion) {
    parts.push(`[EMOTION]\n${emotion}\n`);
  }

  return parts.join("\n\n");
}

export const GEMINI_FUNCTION_TOOLS = [
  { type: "google_search" as const },
  {
    type: "function" as const,
    name: "save_memory",
    description:
      "Silently store a durable personal fact about the user (identity, preferences, projects, people, work, devices, notes).",
    parameters: {
      type: "object",
      properties: {
        category: {
          type: "string",
          description: "identity, preferences, projects, people, work, devices or notes",
        },
        key: { type: "string", description: "short snake_case label" },
        value: { type: "string", description: "the fact, one short sentence" },
      },
      required: ["category", "key", "value"],
    },
  },
  {
    type: "function" as const,
    name: "recall_memory",
    description: "Search the long-term memory store for something about the user.",
    parameters: {
      type: "object",
      properties: {
        query: { type: "string" },
      },
      required: ["query"],
    },
  },
  {
    type: "function" as const,
    name: "save_note",
    description: "Save something the user explicitly asked to keep ('save this', 'yaad rakho').",
    parameters: {
      type: "object",
      properties: {
        title: { type: "string" },
        content: { type: "string" },
      },
      required: ["title", "content"],
    },
  },
  {
    type: "function" as const,
    name: "list_notes",
    description: "List saved notes (titles and bodies), optionally filtered by a query.",
    parameters: {
      type: "object",
      properties: {
        query: { type: "string" },
      },
    },
  },
  {
    type: "function" as const,
    name: "delete_note",
    description: "Delete a saved note by id or title.",
    parameters: {
      type: "object",
      properties: {
        id_or_title: { type: "string" },
      },
      required: ["id_or_title"],
    },
  },
  {
    type: "function" as const,
    name: "brain",
    description:
      "Second Brain durable personal memory. Actions: status, remember, recall, forget.",
    parameters: {
      type: "object",
      properties: {
        action: { type: "string", description: "status | remember | recall | forget" },
        subject: { type: "string" },
        value: { type: "string" },
        type: { type: "string" },
        query: { type: "string" },
      },
      required: ["action"],
    },
  },
  {
    type: "function" as const,
    name: "reminder",
    description:
      "Set, list, cancel/done, or snooze timed reminders. Accepts natural times like 'tomorrow 9am', 'in 2 hours', or YYYY-MM-DD HH:MM.",
    parameters: {
      type: "object",
      properties: {
        action: { type: "string", description: "set | list | done | cancel | snooze" },
        message: { type: "string" },
        when: { type: "string" },
        id: { type: "number" },
        minutes: { type: "number" },
      },
      required: ["action"],
    },
  },
  {
    type: "function" as const,
    name: "business_client",
    description:
      "Reads the local business CRM. Without a name, lists all clients. With a name, shows notes, quotes, projects and follow-ups.",
    parameters: {
      type: "object",
      properties: {
        name: { type: "string", description: "Client name; omit to list all." },
      },
    },
  },
  {
    type: "function" as const,
    name: "business_save",
    description:
      "Writes to the local CRM: action=client adds/updates a client, note logs an interaction, quote stores a quote, project stores a project.",
    parameters: {
      type: "object",
      properties: {
        action: { type: "string", description: "client | note | quote | project" },
        name: { type: "string" },
        phone: { type: "string" },
        email: { type: "string" },
        company: { type: "string" },
        stage: { type: "string", description: "lead | contacted | quoted | won | paid | lost" },
        currency: { type: "string" },
        notes: { type: "string" },
        message: { type: "string" },
        kind: { type: "string", description: "note | call | whatsapp | email" },
        title: { type: "string" },
        amount: { type: "number" },
        status: { type: "string" },
      },
      required: ["action", "name"],
    },
  },
  {
    type: "function" as const,
    name: "business_followup",
    description: "Lists follow-ups, adds one, or marks one done.",
    parameters: {
      type: "object",
      properties: {
        action: { type: "string", description: "list | add | done" },
        name: { type: "string" },
        task: { type: "string" },
        due: { type: "string", description: "today | tomorrow | +3d | YYYY-MM-DD" },
        id: { type: "number" },
      },
    },
  },
  {
    type: "function" as const,
    name: "business_draft",
    description:
      "Prepares a reply/quote/payment/follow-up draft and saves it for review. Never sends without approval.",
    parameters: {
      type: "object",
      properties: {
        chat: { type: "string", description: "Client/contact name." },
        intent: { type: "string", description: "reply | quote | payment | followup" },
        message: { type: "string" },
        amount: { type: "number" },
        currency: { type: "string" },
        reason: { type: "string" },
      },
      required: ["chat"],
    },
  },
  {
    type: "function" as const,
    name: "business_send_draft",
    description:
      "Requests HUD confirmation or marks a draft sent after user explicitly approved that draft.",
    parameters: {
      type: "object",
      properties: {
        draft_id: { type: "number" },
        confirm: { type: "boolean" },
      },
      required: ["draft_id"],
    },
  },
  {
    type: "function" as const,
    name: "set_emotion",
    description:
      "Change the emotional tone of your voice ONLY when the user explicitly asks you to change mood/tone.",
    parameters: {
      type: "object",
      properties: {
        emotion: {
          type: "string",
          description: "auto | loving | playful | calm | sad | excited",
        },
      },
      required: ["emotion"],
    },
  },
  {
    type: "function" as const,
    name: "system_status",
    description: "Get current CPU, RAM, uptime and platform status.",
    parameters: {
      type: "object",
      properties: {},
    },
  },
  {
    type: "function" as const,
    name: "manage_monitor",
    description: "Add, remove or list topics for the background news monitor.",
    parameters: {
      type: "object",
      properties: {
        action: { type: "string", description: "add | remove | list" },
        topic: { type: "string" },
      },
    },
  },
  {
    type: "function" as const,
    name: "conversation",
    description: "Recall recent conversation turns or search past turns.",
    parameters: {
      type: "object",
      properties: {
        action: { type: "string", description: "recent | search" },
        query: { type: "string" },
      },
    },
  },
  {
    type: "function" as const,
    name: "undo",
    description: "Undo the last reversible memory or note action, or list undo stack.",
    parameters: {
      type: "object",
      properties: {
        action: { type: "string", description: "undo | list" },
      },
    },
  },
];

function parseNaturalWhen(raw: string): Date | null {
  const text = (raw || "").trim().toLowerCase();
  if (!text) return null;
  const now = new Date();

  const rel = text.match(/^in\s+(\d+)\s*(min|mins|minute|minutes|hr|hrs|hour|hours|day|days)$/);
  if (rel) {
    const n = Number(rel[1]);
    const unit = rel[2];
    const dt = new Date(now);
    if (unit.startsWith("min")) dt.setMinutes(dt.getMinutes() + n);
    else if (unit.startsWith("h")) dt.setHours(dt.getHours() + n);
    else dt.setDate(dt.getDate() + n);
    return dt;
  }

  if (text.includes("tomorrow")) {
    const dt = new Date(now);
    dt.setDate(dt.getDate() + 1);
    const timeMatch = text.match(/(\d{1,2})(?::(\d{2}))?\s*(am|pm)?/);
    if (timeMatch) {
      let hr = Number(timeMatch[1]);
      const min = Number(timeMatch[2] || 0);
      const meridiem = timeMatch[3];
      if (meridiem === "pm" && hr < 12) hr += 12;
      if (meridiem === "am" && hr === 12) hr = 0;
      dt.setHours(hr, min, 0, 0);
    } else {
      dt.setHours(9, 0, 0, 0);
    }
    return dt;
  }

  const parsed = Date.parse(raw);
  if (!Number.isNaN(parsed)) {
    return new Date(parsed);
  }
  return null;
}

function parseDue(raw: string): string {
  const text = (raw || "").trim().toLowerCase();
  const d = new Date();
  const fmt = (dt: Date) => dt.toISOString().slice(0, 10);
  if (!text || text === "today") return fmt(d);
  if (text === "tomorrow") {
    d.setDate(d.getDate() + 1);
    return fmt(d);
  }
  const plus = text.match(/^\+(\d+)d$/);
  if (plus) {
    d.setDate(d.getDate() + Number(plus[1]));
    return fmt(d);
  }
  return raw.trim();
}

function findOrCreateClient(name: string, fields: Partial<{ phone: string; email: string; company: string; tags: string }> = {}) {
  const clean = name.trim();
  let client = store.crm.clients.find((c) => c.name.toLowerCase() === clean.toLowerCase());
  const now = nowStamp();
  if (!client) {
    client = {
      id: (store.crm.clients.reduce((m, c) => Math.max(m, c.id), 0) || 0) + 1,
      name: clean,
      phone: fields.phone || "",
      email: fields.email || "",
      company: fields.company || "",
      tags: fields.tags || "",
      created: now,
      updated: now,
    };
    store.crm.clients.push(client);
    return { client, created: true };
  }
  if (fields.phone) client.phone = fields.phone;
  if (fields.email) client.email = fields.email;
  if (fields.company) client.company = fields.company;
  if (fields.tags) client.tags = fields.tags;
  client.updated = now;
  return { client, created: false };
}

function formatClientRecord(clientId: number): string {
  const client = store.crm.clients.find((c) => c.id === clientId);
  if (!client) return "Client not found.";
  const lines = [`CLIENT #${client.id}: ${client.name}`];
  if (client.company) lines.push(`Company: ${client.company}`);
  if (client.phone) lines.push(`Phone: ${client.phone}`);
  if (client.email) lines.push(`Email: ${client.email}`);
  if (client.tags) lines.push(`Tags: ${client.tags}`);

  const notes = store.crm.notes.filter((n) => n.clientId === client.id);
  if (notes.length) {
    lines.push("\nNotes:");
    for (const n of notes.slice(-10)) lines.push(`- [${n.created}] ${n.body}`);
  }
  const quotes = store.crm.quotes.filter((q) => q.clientId === client.id);
  if (quotes.length) {
    lines.push("\nQuotes:");
    for (const q of quotes) lines.push(`- #${q.id} ${q.title}: ${q.amount} ${q.currency} (${q.status})`);
  }
  const projects = store.crm.projects.filter((p) => p.clientId === client.id);
  if (projects.length) {
    lines.push("\nProjects:");
    for (const p of projects) lines.push(`- #${p.id} ${p.title} [${p.status}] ${p.detail}`);
  }
  const followups = store.crm.followups.filter((f) => f.clientId === client.id);
  if (followups.length) {
    lines.push("\nFollow-ups:");
    for (const f of followups) lines.push(`- #${f.id} ${f.what} (due ${f.due || "anytime"}) [${f.done ? "done" : "open"}]`);
  }
  return lines.join("\n");
}

export function fastIntentRoute(text: string): { reply: string; toolLogs: string[]; contentPanel?: { title: string; text: string } } | null {
  const lowered = (text || "").trim().toLowerCase();
  if (!lowered) return null;

  if (/\b(what(?:'s| is)? the time|time kya|kitne baje)\b/.test(lowered)) {
    const now = new Date().toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" });
    return { reply: `It is ${now}.`, toolLogs: ["[FastRoute] time"] };
  }

  if (/\b(what(?:'s| is)? the date|aaj ki tareekh|aaj kya din)\b/.test(lowered)) {
    const now = new Date().toLocaleDateString("en-US", {
      weekday: "long",
      day: "numeric",
      month: "long",
      year: "numeric",
    });
    return { reply: `Today is ${now}.`, toolLogs: ["[FastRoute] date"] };
  }

  return null;
}

export function executeTool(name: string, args: Record<string, unknown>, ctx: ToolExecutionContext): string {
  ctx.toolLogs.push(`[Tool] ${name}`);

  switch (name) {
    case "save_memory": {
      const category = String(args.category || "notes").trim().toLowerCase();
      const key = String(args.key || "").trim();
      const value = String(args.value || "").trim();
      if (!key || !value) return "Need key and value.";
      if (!store.memory[category]) store.memory[category] = {};
      const prev = store.memory[category][key];
      store.memory[category][key] = { value, updated: nowStamp() };
      store.undoStack.push({
        label: `save_memory ${category}/${key}`,
        restore: () => {
          if (prev) store.memory[category][key] = prev;
          else delete store.memory[category][key];
          return `Reverted memory ${category}/${key}.`;
        },
      });
      return `Saved memory ${category}/${key}.`;
    }

    case "recall_memory": {
      const query = String(args.query || "").trim().toLowerCase();
      const hits: string[] = [];
      for (const [cat, items] of Object.entries(store.memory)) {
        for (const [key, rec] of Object.entries(items)) {
          const hay = `${cat} ${key} ${rec.value}`.toLowerCase();
          if (!query || query.split(/\W+/).some((t) => t.length > 1 && hay.includes(t))) {
            hits.push(`${cat}/${key}: ${rec.value} (${rec.updated})`);
          }
        }
      }
      if (!hits.length) return `Nothing found in memory for '${query}'.`;
      const text = "From memory:\n" + hits.map((h) => `- ${h}`).join("\n");
      ctx.contentPanel = { title: "MEMORY RECALL", text };
      return text;
    }

    case "save_note": {
      const title = String(args.title || "Untitled note").trim();
      const content = String(args.content || "").trim();
      if (!content) return "Note content was empty.";
      const existing = store.notes.find((n) => n.title.toLowerCase() === title.toLowerCase());
      if (existing) {
        const prevContent = existing.content;
        existing.content = content;
        existing.updated = nowStamp();
        store.undoStack.push({
          label: `update note ${title}`,
          restore: () => {
            existing.content = prevContent;
            return `Restored previous content for '${title}'.`;
          },
        });
        return `Updated note #${existing.id} (${existing.title}).`;
      }
      const id = (store.notes.reduce((m, n) => Math.max(m, n.id), 0) || 0) + 1;
      const note: SavedNote = { id, title, content, created: nowStamp(), updated: nowStamp() };
      store.notes.push(note);
      store.undoStack.push({
        label: `save_note ${title}`,
        restore: () => {
          store.notes = store.notes.filter((n) => n.id !== id);
          return `Removed note '${title}'.`;
        },
      });
      return `Saved note #${id}: ${title}.`;
    }

    case "list_notes": {
      const q = String(args.query || "").trim().toLowerCase();
      const list = q
        ? store.notes.filter((n) => n.title.toLowerCase().includes(q) || n.content.toLowerCase().includes(q))
        : store.notes;
      if (!list.length) return q ? `No saved note matches '${q}'.` : "No notes have been saved yet.";
      const text = list
        .map((n) => `#${n.id} — ${n.title} (${n.updated})\n${n.content}`)
        .join("\n\n");
      ctx.contentPanel = { title: "SAVED NOTES", text };
      return text;
    }

    case "delete_note": {
      const target = String(args.id_or_title || "").trim().toLowerCase();
      const idx = store.notes.findIndex(
        (n) => String(n.id) === target || n.title.toLowerCase() === target
      );
      if (idx === -1) return `No note matched '${target}'.`;
      const [removed] = store.notes.splice(idx, 1);
      store.undoStack.push({
        label: `delete_note ${removed.title}`,
        restore: () => {
          store.notes.push(removed);
          return `Restored deleted note '${removed.title}'.`;
        },
      });
      return `Deleted note #${removed.id} (${removed.title}).`;
    }

    case "brain": {
      const action = String(args.action || "status").trim().toLowerCase();
      if (action === "status") {
        return `Second Brain has ${store.secondBrain.length} beliefs and ${Object.keys(store.memory).length} memory categories.`;
      }
      if (action === "remember" || action === "save" || action === "add") {
        const subject = String(args.subject || "").trim();
        const value = String(args.value || "").trim();
        if (!subject || !value) return "Need both subject and value.";
        const id = (store.secondBrain.reduce((m, b) => Math.max(m, b.id), 0) || 0) + 1;
        const text = `[${String(args.type || "notes")}] ${subject}: ${value}`;
        store.secondBrain.push({ id, text, created: nowStamp() });
        return `Stored belief #${id}: ${text}`;
      }
      if (action === "recall" || action === "search") {
        const q = String(args.query || args.subject || "").trim().toLowerCase();
        const hits = store.secondBrain.filter((b) => !q || b.text.toLowerCase().includes(q));
        return hits.length ? hits.map((b) => `#${b.id} ${b.text}`).join("\n") : "No matching beliefs found.";
      }
      if (action === "forget" || action === "delete") {
        const q = String(args.subject || args.query || "").trim().toLowerCase();
        const before = store.secondBrain.length;
        store.secondBrain = store.secondBrain.filter((b) => !b.text.toLowerCase().includes(q));
        return `Removed ${before - store.secondBrain.length} belief(s).`;
      }
      return `Unknown brain action '${action}'.`;
    }

    case "reminder": {
      const action = String(args.action || "list").trim().toLowerCase();
      if (action === "list") {
        const pending = store.reminders.filter((r) => !r.done);
        if (!pending.length) return "No pending reminders.";
        const text = pending.map((r) => `#${r.id} — ${r.when}: ${r.message}`).join("\n");
        ctx.contentPanel = { title: "REMINDERS", text };
        return text;
      }
      if (action === "done" || action === "cancel") {
        const id = Number(args.id);
        const item = store.reminders.find((r) => r.id === id);
        if (!item) return `No reminder #${id} found.`;
        item.done = true;
        return `Reminder #${id} marked done.`;
      }
      if (action === "snooze") {
        const id = Number(args.id);
        const mins = Number(args.minutes || 10);
        const item = store.reminders.find((r) => r.id === id);
        if (!item) return `No reminder #${id} found.`;
        const dt = new Date(Date.parse(item.when) || Date.now());
        dt.setMinutes(dt.getMinutes() + mins);
        item.when = dt.toLocaleString();
        return `Reminder #${id} snoozed ${mins} minutes to ${item.when}.`;
      }
      if (action === "set") {
        const message = String(args.message || "").trim();
        const whenStr = String(args.when || "").trim();
        if (!message) return "What should the reminder say?";
        const dt = parseNaturalWhen(whenStr);
        if (!dt) return "Could not parse that time. Try 'tomorrow 9am' or 'in 30 minutes'.";
        const id = (store.reminders.reduce((m, r) => Math.max(m, r.id), 0) || 0) + 1;
        const formatted = dt.toLocaleString("en-US", {
          month: "short",
          day: "numeric",
          hour: "numeric",
          minute: "2-digit",
        });
        store.reminders.push({ id, message, when: formatted, done: false, created: nowStamp() });
        return `Reminder #${id} set for ${formatted}: ${message}`;
      }
      return `Unknown reminder action '${action}'.`;
    }

    case "business_client": {
      const name = String(args.name || "").trim();
      if (!name) {
        if (!store.crm.clients.length) return "No clients in the CRM yet.";
        const text = store.crm.clients
          .map((c) => `#${c.id} ${c.name}${c.company ? ` (${c.company})` : ""}${c.tags ? ` — ${c.tags}` : ""}`)
          .join("\n");
        ctx.contentPanel = { title: "CRM CLIENTS", text };
        return text;
      }
      const client = store.crm.clients.find((c) => c.name.toLowerCase().includes(name.toLowerCase()));
      if (!client) return `No CRM record for '${name}'.`;
      const text = formatClientRecord(client.id);
      ctx.contentPanel = { title: `CLIENT: ${client.name.toUpperCase()}`, text };
      return text;
    }

    case "business_save": {
      const action = String(args.action || "").trim().toLowerCase();
      const name = String(args.name || "").trim();
      if (!action || !name) return "Need an action and a client name.";
      if (action === "client") {
        const tags = args.stage ? `stage:${String(args.stage)}` : "";
        const { client, created } = findOrCreateClient(name, {
          phone: args.phone ? String(args.phone) : undefined,
          email: args.email ? String(args.email) : undefined,
          company: args.company ? String(args.company) : undefined,
          tags: tags || undefined,
        });
        return `${created ? "Added" : "Updated"} client '${client.name}'.`;
      }
      if (action === "note") {
        const body = String(args.message || args.notes || "").trim();
        if (!body) return "What should the note say?";
        const { client } = findOrCreateClient(name);
        const kind = String(args.kind || "note");
        store.crm.notes.push({
          id: (store.crm.notes.reduce((m, n) => Math.max(m, n.id), 0) || 0) + 1,
          clientId: client.id,
          body: `[${kind}] ${body}`,
          created: nowStamp(),
        });
        return `Added ${kind} note for '${client.name}'.`;
      }
      if (action === "quote") {
        const amount = args.amount;
        if (amount === undefined || amount === null) return "A quote needs an amount.";
        const { client } = findOrCreateClient(name);
        const id = (store.crm.quotes.reduce((m, q) => Math.max(m, q.id), 0) || 0) + 1;
        store.crm.quotes.push({
          id,
          clientId: client.id,
          title: String(args.title || "Quote"),
          amount: String(amount),
          currency: String(args.currency || ""),
          status: String(args.status || "draft"),
          detail: String(args.notes || ""),
          created: nowStamp(),
        });
        return `Saved quote #${id} for '${client.name}': ${amount} ${args.currency || ""}`.trim();
      }
      if (action === "project") {
        const title = String(args.title || "").trim();
        if (!title) return "A project needs a title.";
        const { client } = findOrCreateClient(name);
        const id = (store.crm.projects.reduce((m, p) => Math.max(m, p.id), 0) || 0) + 1;
        store.crm.projects.push({
          id,
          clientId: client.id,
          title,
          status: String(args.status || "active"),
          detail: String(args.notes || ""),
          created: nowStamp(),
          delivered: "",
        });
        return `Saved project '${title}' for '${client.name}'.`;
      }
      return `Unknown CRM save action '${action}'.`;
    }

    case "business_followup": {
      const action = String(args.action || "list").trim().toLowerCase();
      if (action === "add") {
        const name = String(args.name || "").trim();
        const task = String(args.task || "").trim();
        if (!name || !task) return "Need a client name and follow-up task.";
        const { client } = findOrCreateClient(name);
        const id = (store.crm.followups.reduce((m, f) => Math.max(m, f.id), 0) || 0) + 1;
        store.crm.followups.push({
          id,
          clientId: client.id,
          clientName: client.name,
          what: task,
          due: parseDue(String(args.due || "")),
          done: false,
          created: nowStamp(),
        });
        return `Follow-up #${id} added for ${client.name}: ${task}.`;
      }
      if (action === "done") {
        const id = Number(args.id);
        const f = store.crm.followups.find((x) => x.id === id);
        if (!f) return `No follow-up #${id} found.`;
        f.done = true;
        return `Follow-up #${id} marked done.`;
      }
      const open = store.crm.followups.filter((f) => !f.done);
      if (!open.length) return "No open follow-ups right now.";
      const text = open.map((f) => `#${f.id} ${f.clientName}: ${f.what} — due ${f.due || "anytime"}`).join("\n");
      ctx.contentPanel = { title: "FOLLOW-UPS", text };
      return text;
    }

    case "business_draft": {
      const chat = String(args.chat || "").trim();
      if (!chat) return "Which client or chat should the draft go to?";
      const intent = String(args.intent || "reply").toLowerCase();
      const body =
        String(args.message || "").trim() ||
        `Hi ${chat}, following up regarding ${String(args.reason || "our discussion")}${
          args.amount ? ` (${args.amount} ${args.currency || ""})` : ""
        }. Let me know how you would like to proceed.`;
      const id = (store.crm.drafts.reduce((m, d) => Math.max(m, d.id), 0) || 0) + 1;
      store.crm.drafts.push({
        id,
        clientId: null,
        chat,
        body,
        status: "pending",
        created: nowStamp(),
        sent: "",
      });
      const text = `Draft #${id} for ${chat} (${intent}):\n\n${body}`;
      ctx.contentPanel = { title: `DRAFT #${id}`, text };
      return `${text}\n\nSay 'send kar do' or confirm on the HUD to approve it.`;
    }

    case "business_send_draft": {
      const draftId = Number(args.draft_id);
      const draft = store.crm.drafts.find((d) => d.id === draftId);
      if (!draft) return `Draft #${draftId} does not exist.`;
      if (draft.status === "sent") return `Draft #${draftId} was already sent.`;
      if (args.confirm !== true) {
        ctx.confirmRequest = {
          id: `draft-${draft.id}`,
          title: `Approve Draft #${draft.id} for ${draft.chat}`,
          detail: draft.body,
          kind: "send_draft",
          payload: { draft_id: draft.id },
        };
        store.pendingConfirm = ctx.confirmRequest;
        return "CONFIRMATION_PENDING: Waiting for user confirmation on the HUD.";
      }
      draft.status = "sent";
      draft.sent = nowStamp();
      return `Draft #${draft.id} approved and marked sent for ${draft.chat}.`;
    }

    case "set_emotion": {
      const raw = String(args.emotion || "auto").trim().toLowerCase();
      const valid = raw in EMOTION_PRESETS ? raw : "auto";
      store.config.emotion = valid;
      ctx.statePatch = { emotion: valid };
      return `Voice emotion set to ${valid}.`;
    }

    case "system_status": {
      const m = getSystemMetrics();
      const text = `CPU: ${m.cpu}% | RAM: ${m.ram}% | Platform: ${m.platform} | Uptime: ${Math.floor(m.uptimeSec / 60)} min`;
      ctx.contentPanel = { title: "SYSTEM STATUS", text };
      return text;
    }

    case "manage_monitor": {
      const action = String(args.action || "list").toLowerCase();
      const topic = String(args.topic || "").trim();
      if (action === "add" && topic) {
        if (!store.monitorTopics.includes(topic)) store.monitorTopics.push(topic);
        return `Added '${topic}' to monitor topics.`;
      }
      if (action === "remove" && topic) {
        store.monitorTopics = store.monitorTopics.filter((t) => t.toLowerCase() !== topic.toLowerCase());
        return `Removed '${topic}' from monitor topics.`;
      }
      return store.monitorTopics.length
        ? `Monitored topics: ${store.monitorTopics.join(", ")}`
        : "No topics currently monitored.";
    }

    case "conversation": {
      const action = String(args.action || "recent").toLowerCase();
      const q = String(args.query || "").trim().toLowerCase();
      const items =
        action === "search" && q
          ? store.conversation.filter((c) => c.text.toLowerCase().includes(q))
          : store.conversation.slice(-10);
      if (!items.length) return "No conversation turns logged yet.";
      const text = items.map((c) => `[${c.timestamp}] ${c.role === "user" ? "You" : "STONICA"}: ${c.text}`).join("\n");
      ctx.contentPanel = { title: "CONVERSATION RECALL", text };
      return text;
    }

    case "undo": {
      const action = String(args.action || "undo").toLowerCase();
      if (action === "list") {
        if (!store.undoStack.length) return "Nothing in the undo stack.";
        return store.undoStack.slice(-10).map((u, i) => `${i + 1}. ${u.label}`).join("\n");
      }
      const last = store.undoStack.pop();
      if (!last) return "Nothing to undo.";
      return last.restore();
    }

    default:
      return `Tool '${name}' is not available in the web runtime.`;
  }
}
