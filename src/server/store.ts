import os from "os";

export interface MemoryRecord {
  value: string;
  updated: string;
}

export interface SavedNote {
  id: number;
  title: string;
  content: string;
  created: string;
  updated: string;
}

export interface ReminderItem {
  id: number;
  message: string;
  when: string;
  done: boolean;
  created: string;
}

export interface CrmClient {
  id: number;
  name: string;
  phone: string;
  email: string;
  company: string;
  tags: string;
  created: string;
  updated: string;
}

export interface CrmNote {
  id: number;
  clientId: number;
  body: string;
  created: string;
}

export interface CrmQuote {
  id: number;
  clientId: number;
  title: string;
  amount: string;
  currency: string;
  status: string;
  detail: string;
  created: string;
}

export interface CrmProject {
  id: number;
  clientId: number;
  title: string;
  status: string;
  detail: string;
  created: string;
  delivered: string;
}

export interface CrmFollowup {
  id: number;
  clientId: number;
  clientName: string;
  what: string;
  due: string;
  done: boolean;
  created: string;
}

export interface CrmDraft {
  id: number;
  clientId: number | null;
  chat: string;
  body: string;
  status: "pending" | "sent";
  created: string;
  sent: string;
}

export interface StonicaConfig {
  assistantName: string;
  userName: string;
  voice: string;
  voiceStyle: string;
  emotion: string;
  voiceTempo: number;
  hudStyle: "reactor" | "core" | "orb" | "harmonic";
  uiColor: string;
  themeName: string;
  uiSoundsEnabled: boolean;
  morningBriefEnabled: boolean;
  voiceOutputEnabled: boolean;
  pushToTalkEnabled: boolean;
  wakeWordEnabled: boolean;
}

export interface ConfirmRequest {
  id: string;
  title: string;
  detail: string;
  kind: "send_draft" | "send_message";
  payload: Record<string, unknown>;
}

export interface ToolCatalogEntry {
  name: string;
  description: string;
  valid: boolean;
  kind: "core" | "action" | "web";
  group: string;
}

export const AVAILABLE_VOICES = [
  "Kore",
  "Aoede",
  "Charon",
  "Puck",
  "Fenrir",
  "Zephyr",
  "Leda",
  "Orus",
];

export const VOICE_STYLES: Record<string, string> = {
  default: "",
  soft: "Speak softly and gently in a calm, low, warm voice. Keep the volume gentle, the delivery smooth, never sharp, clipped or rushed.",
  romantic:
    "Speak very slowly and very softly — like a quiet romantic conversation late at night. Use a low, tender, slightly breathy voice with a soft smile in the tone. Short, intimate sentences, one thought at a time.",
  calm: "Speak in a calm, even, unhurried voice with steady pacing and quiet confidence. No exclamations, no sharp rises.",
  energetic:
    "Speak with bright, upbeat energy and a lively pace, but stay clear.",
};

export const EMOTION_PRESETS: Record<string, string> = {
  auto: "Match the user's emotional temperature. Mirror their mood with warmth: gentle when they sound low, light and playful when they joke, steady and clear when it is serious.",
  loving:
    "Sound loving and tender, like someone who genuinely cares about the person in front of them. Warm, affectionate, close; a soft smile in the voice.",
  playful:
    "Sound playful and teasing: a light smile in the voice, quick warm energy. Flirty but respectful, never silly or loud.",
  calm: "Sound calm and reassuring: steady, low, unhurried. Comforting rather than cheerful.",
  sad: "Sound subdued and gentle, a little quiet and slower, sympathetic and soft. Never cheerful in a sad moment.",
  excited:
    "Sound genuinely excited and delighted: brighter tone, a little more energy and sparkle, like good news just landed.",
};

export function nowStamp(): string {
  const d = new Date();
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export const store = {
  config: {
    assistantName: "STONICA",
    userName: "",
    voice: "Kore",
    voiceStyle: "default",
    emotion: "auto",
    voiceTempo: 1.0,
    hudStyle: "reactor",
    uiColor: "#e5b654",
    themeName: "EMBER",
    uiSoundsEnabled: true,
    morningBriefEnabled: true,
    voiceOutputEnabled: true,
    pushToTalkEnabled: false,
    wakeWordEnabled: false,
  } as StonicaConfig,

  memory: {} as Record<string, Record<string, MemoryRecord>>,
  notes: [] as SavedNote[],
  reminders: [] as ReminderItem[],
  secondBrain: [] as Array<{ id: number; text: string; created: string }>,
  conversation: [] as Array<{ role: "user" | "model"; text: string; timestamp: string }>,
  undoStack: [] as Array<{ label: string; restore: () => string }>,
  monitorTopics: [] as string[],
  pendingConfirm: null as ConfirmRequest | null,
  lastInteractionId: undefined as string | undefined,

  crm: {
    clients: [] as CrmClient[],
    notes: [] as CrmNote[],
    quotes: [] as CrmQuote[],
    projects: [] as CrmProject[],
    followups: [] as CrmFollowup[],
    drafts: [] as CrmDraft[],
  },
};

export function formatMemoryForPrompt(): string {
  const categories = Object.keys(store.memory);
  if (categories.length === 0) return "";
  const lines = ["[WHAT YOU REMEMBER ABOUT THE USER]"];
  for (const cat of categories.sort()) {
    const items = store.memory[cat];
    const keys = Object.keys(items || {});
    if (!keys.length) continue;
    lines.push(`\n${cat[0].toUpperCase() + cat.slice(1)}:`);
    for (const k of keys) {
      lines.push(`- ${k}: ${items[k].value}`);
    }
  }
  return lines.join("\n") + "\n";
}

export function formatNotesForPrompt(): string {
  if (!store.notes.length) return "";
  const lines = ["[SAVED NOTES — titles only; call list_notes for a body]"];
  for (const note of store.notes.slice(-30)) {
    lines.push(`- #${note.id}: ${note.title}`);
  }
  return lines.join("\n") + "\n";
}

export function getAllFacts() {
  const out: Array<{ category: string; key: string; value: string; updated: string }> = [];
  for (const [category, items] of Object.entries(store.memory)) {
    for (const [key, record] of Object.entries(items)) {
      out.push({
        category,
        key,
        value: record.value,
        updated: record.updated,
      });
    }
  }
  return out;
}

export function getSystemMetrics() {
  const cpus = os.cpus();
  let totalIdle = 0;
  let totalTick = 0;
  for (const cpu of cpus) {
    for (const type of Object.keys(cpu.times) as Array<keyof typeof cpu.times>) {
      totalTick += cpu.times[type];
    }
    totalIdle += cpu.times.idle;
  }
  const loadAvg = os.loadavg()[0] || 0;
  const cpuPct = cpus.length > 0 ? Math.min(99, Math.max(4, Math.round((loadAvg / cpus.length) * 100) || Math.round((1 - totalIdle / Math.max(1, totalTick)) * 100))) : 12;
  const totalMem = os.totalmem();
  const freeMem = os.freemem();
  const ramPct = Math.round(((totalMem - freeMem) / totalMem) * 100);

  return {
    cpu: Number.isFinite(cpuPct) ? cpuPct : 14,
    ram: Number.isFinite(ramPct) ? ramPct : 42,
    gpu: 0,
    temp: 0,
    platform: `${os.type()} ${os.release()}`,
    uptimeSec: Math.round(os.uptime()),
  };
}

export const TOOL_CATALOG: ToolCatalogEntry[] = [
  // CORE MEMORY
  { name: "save_memory", description: "Store a durable personal fact about the user.", valid: true, kind: "core", group: "CORE MEMORY" },
  { name: "save_note", description: "Save an explicit user note with title and body.", valid: true, kind: "core", group: "CORE MEMORY" },
  { name: "list_notes", description: "List saved notes, optionally filtered by query.", valid: true, kind: "core", group: "CORE MEMORY" },
  { name: "delete_note", description: "Delete a saved note by id or title.", valid: true, kind: "core", group: "CORE MEMORY" },
  { name: "recall_memory", description: "Search long-term memory for stored facts.", valid: true, kind: "core", group: "CORE MEMORY" },
  { name: "brain", description: "Second Brain durable belief store (remember, recall, forget, status).", valid: true, kind: "action", group: "CORE MEMORY" },
  { name: "conversation", description: "Recall recent conversation history across turns.", valid: true, kind: "action", group: "CORE MEMORY" },
  { name: "undo", description: "Undo the last reversible memory or CRM action.", valid: true, kind: "core", group: "CORE MEMORY" },

  // WEB & RESEARCH
  { name: "web_search", description: "Live grounded web search via Google Search.", valid: true, kind: "web", group: "WEB & RESEARCH" },
  { name: "manage_monitor", description: "Add, remove or list topics for the news monitor.", valid: true, kind: "core", group: "WEB & RESEARCH" },

  // FILES & CODE
  { name: "file_reader", description: "Read and summarize uploaded TXT, code, CSV, JSON, PDF or image files.", valid: true, kind: "action", group: "FILES & CODE" },

  // VISION & SCREEN
  { name: "system_status", description: "Current server CPU, RAM, uptime and platform metrics.", valid: true, kind: "core", group: "VISION & SCREEN" },
  { name: "look_at_screen", description: "Desktop screen OCR capture (unavailable in browser sandbox).", valid: false, kind: "action", group: "VISION & SCREEN" },

  // COMMUNICATION
  { name: "reminder", description: "Set, list, cancel or snooze timed reminders.", valid: true, kind: "action", group: "COMMUNICATION" },
  { name: "set_emotion", description: "Change emotional tone of Stonica's voice (auto, loving, playful, calm, sad, excited).", valid: true, kind: "core", group: "COMMUNICATION" },
  { name: "send_message", description: "Prepare WhatsApp message with HUD confirmation gate.", valid: false, kind: "action", group: "COMMUNICATION" },
  { name: "gmail", description: "Gmail OAuth integration (desktop-only in this migration).", valid: false, kind: "action", group: "COMMUNICATION" },

  // BUSINESS / CRM
  { name: "business_client", description: "Read local CRM client list or individual client record.", valid: true, kind: "action", group: "BUSINESS / CRM" },
  { name: "business_save", description: "Save or update CRM clients, notes, quotes and projects.", valid: true, kind: "action", group: "BUSINESS / CRM" },
  { name: "business_followup", description: "Manage CRM client follow-ups (list, add, done).", valid: true, kind: "action", group: "BUSINESS / CRM" },
  { name: "business_draft", description: "Prepare a client reply, quote or follow-up draft for review.", valid: true, kind: "action", group: "BUSINESS / CRM" },
  { name: "business_send_draft", description: "Approve and mark a CRM draft as sent after confirmation.", valid: true, kind: "action", group: "BUSINESS / CRM" },

  // COMPUTER & SYSTEM
  { name: "open_app", description: "Launch local desktop applications (desktop-only).", valid: false, kind: "action", group: "COMPUTER & SYSTEM" },
  { name: "computer_control", description: "Mouse/keyboard automation (desktop-only).", valid: false, kind: "action", group: "COMPUTER & SYSTEM" },
];
