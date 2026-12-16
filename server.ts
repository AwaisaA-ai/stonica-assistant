import express from "express";
import path from "path";
import { createServer as createViteServer } from "vite";
import {
  store,
  getAllFacts,
  getSystemMetrics,
  TOOL_CATALOG,
  AVAILABLE_VOICES,
  VOICE_STYLES,
  EMOTION_PRESETS,
  nowStamp,
} from "./src/server/store.js";
import { fastIntentRoute } from "./src/server/tools.js";
import {
  runChatTurn,
  synthesizeSpeech,
  transcribeAudio,
  analyzeUploadedBinary,
} from "./src/server/gemini.js";

const app = express();
const PORT = Number(process.env.PORT) || 3000;

app.use(express.json({ limit: "15mb" }));

app.get("/api/health", (_req, res) => {
  res.json({ ok: true, assistant: store.config.assistantName });
});

app.get("/api/state", (_req, res) => {
  res.json({
    config: store.config,
    facts: getAllFacts(),
    notes: store.notes,
    reminders: store.reminders,
    crm: store.crm,
    tools: TOOL_CATALOG,
    metrics: getSystemMetrics(),
    options: {
      voices: AVAILABLE_VOICES,
      voiceStyles: Object.keys(VOICE_STYLES),
      emotions: Object.keys(EMOTION_PRESETS),
    },
    hasApiKey: Boolean(process.env.GEMINI_API_KEY),
  });
});

app.get("/api/metrics", (_req, res) => {
  res.json(getSystemMetrics());
});

app.post("/api/config", (req, res) => {
  const body = req.body || {};
  const allowed: Array<keyof typeof store.config> = [
    "userName",
    "voice",
    "voiceStyle",
    "emotion",
    "voiceTempo",
    "hudStyle",
    "uiColor",
    "themeName",
    "uiSoundsEnabled",
    "morningBriefEnabled",
    "voiceOutputEnabled",
    "pushToTalkEnabled",
    "wakeWordEnabled",
  ];
  for (const key of allowed) {
    if (body[key] !== undefined) {
      (store.config as any)[key] = body[key];
    }
  }
  res.json({ ok: true, config: store.config });
});

app.post("/api/chat", async (req, res) => {
  const message = String(req.body?.message || "").trim();
  if (!message) {
    return res.status(400).json({ error: "Empty message" });
  }

  // Try fast local intent router first (time, date)
  const fast = fastIntentRoute(message);
  if (fast) {
    return res.json({
      reply: fast.reply,
      toolLogs: fast.toolLogs,
      contentPanel: fast.contentPanel,
      config: store.config,
      facts: getAllFacts(),
      notes: store.notes,
      crm: store.crm,
    });
  }

  try {
    const result = await runChatTurn(message);
    return res.json({
      ...result,
      config: store.config,
      facts: getAllFacts(),
      notes: store.notes,
      reminders: store.reminders,
      crm: store.crm,
    });
  } catch (err: any) {
    const msg = err?.message || "Gemini request failed";
    console.error("[Stonica /api/chat]", msg);
    return res.status(500).json({ error: msg });
  }
});

app.post("/api/tts", async (req, res) => {
  const text = String(req.body?.text || "").trim();
  if (!text) return res.status(400).json({ error: "Missing text" });
  try {
    const audio = await synthesizeSpeech(text);
    if (!audio) return res.status(204).end();
    return res.json(audio);
  } catch (err: any) {
    console.warn("[Stonica /api/tts]", err?.message || err);
    return res.status(200).json({ audioBase64: null, error: err?.message });
  }
});

app.post("/api/transcribe", async (req, res) => {
  const data = String(req.body?.data || "");
  const mimeType = String(req.body?.mimeType || "audio/webm");
  if (!data) return res.status(400).json({ error: "Missing audio data" });
  try {
    const text = await transcribeAudio(data, mimeType);
    return res.json({ text });
  } catch (err: any) {
    console.error("[Stonica /api/transcribe]", err?.message || err);
    return res.status(500).json({ error: err?.message || "Transcription failed" });
  }
});

app.post("/api/upload", async (req, res) => {
  const filename = String(req.body?.filename || "file.txt");
  const mimeType = String(req.body?.mimeType || "text/plain");
  const base64Data = String(req.body?.data || "");
  const textContent = req.body?.textContent !== undefined ? String(req.body.textContent) : null;

  try {
    let extracted = textContent;
    if (extracted === null) {
      if (!base64Data) return res.status(400).json({ error: "No file content supplied." });
      extracted = await analyzeUploadedBinary(filename, mimeType, base64Data);
    }
    const clipped = (extracted || "").slice(0, 14000);
    const promptMsg =
      `[FILE_UPLOADED] name=${filename}\n` +
      `The file has already been read for you. Its extracted content is between the markers below.\n` +
      `<<<FILE_CONTENT\n${clipped}\nFILE_CONTENT>>>\n` +
      `Reply with one short line confirming you have the file and summarizing what it contains.`;

    const result = await runChatTurn(promptMsg);
    return res.json({
      ...result,
      extractedLength: clipped.length,
      config: store.config,
      facts: getAllFacts(),
      notes: store.notes,
      crm: store.crm,
    });
  } catch (err: any) {
    console.error("[Stonica /api/upload]", err?.message || err);
    return res.status(500).json({ error: err?.message || "File read failed" });
  }
});

app.post("/api/confirm", async (req, res) => {
  const accepted = Boolean(req.body?.accepted);
  const pending = store.pendingConfirm;
  store.pendingConfirm = null;
  if (!pending) {
    return res.json({ ok: true, message: "No pending confirmation." });
  }
  if (!accepted) {
    return res.json({ ok: true, status: "cancelled", message: `Cancelled '${pending.title}'.` });
  }
  if (pending.kind === "send_draft") {
    const draftId = Number(pending.payload.draft_id);
    const draft = store.crm.drafts.find((d) => d.id === draftId);
    if (draft) {
      draft.status = "sent";
      draft.sent = nowStamp();
      return res.json({
        ok: true,
        status: "done",
        message: `Draft #${draftId} approved and marked sent to ${draft.chat}.`,
        crm: store.crm,
      });
    }
  }
  return res.json({ ok: true, status: "done", message: `Confirmed '${pending.title}'.` });
});

app.delete("/api/memory/:category/:key", (req, res) => {
  const { category, key } = req.params;
  if (store.memory[category] && store.memory[category][key]) {
    delete store.memory[category][key];
    if (Object.keys(store.memory[category]).length === 0) {
      delete store.memory[category];
    }
  }
  res.json({ ok: true, facts: getAllFacts() });
});

app.delete("/api/notes/:id", (req, res) => {
  const id = Number(req.params.id);
  store.notes = store.notes.filter((n) => n.id !== id);
  res.json({ ok: true, notes: store.notes });
});

async function startServer() {
  if (process.env.NODE_ENV === "production") {
    const distDir = path.resolve(process.cwd(), "dist");
    app.use(express.static(distDir));
    app.use((_req, res) => {
      res.sendFile(path.join(distDir, "index.html"));
    });
  } else {
    const vite = await createViteServer({
      server: { middlewareMode: true },
      appType: "spa",
    });
    app.use(vite.middlewares);
  }

  app.listen(PORT, "0.0.0.0", () => {
    console.log(`[STONICA] Web HUD server listening on http://0.0.0.0:${PORT}`);
  });
}

startServer();
