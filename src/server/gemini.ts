import { GoogleGenAI } from "@google/genai";
import { store, VOICE_STYLES, EMOTION_PRESETS, nowStamp } from "./store.js";
import {
  buildSystemPrompt,
  GEMINI_FUNCTION_TOOLS,
  executeTool,
  type ToolExecutionContext,
} from "./tools.js";

function getClient() {
  const apiKey = process.env.GEMINI_API_KEY;
  if (!apiKey) {
    throw new Error("GEMINI_API_KEY is not configured in environment secrets.");
  }
  return new GoogleGenAI({
    apiKey,
    httpOptions: { headers: { "User-Agent": "aistudio-build" } },
  });
}

function getAudioClient() {
  const apiKey = process.env.GEMINI_API_KEY;
  if (!apiKey) {
    throw new Error("GEMINI_API_KEY is not configured in environment secrets.");
  }
  return new GoogleGenAI({
    apiKey,
    apiVersion: "v1beta",
    httpOptions: { headers: { "User-Agent": "aistudio-build" } },
  });
}

const TTS_VOICE_ALLOWLIST = new Set(["Puck", "Charon", "Kore", "Fenrir", "Zephyr", "Aoede"]);

function extractSources(interaction: any): Array<{ url: string; title?: string }> {
  const sources: Array<{ url: string; title?: string }> = [];
  for (const step of interaction?.steps ?? []) {
    if (step.type === "model_output") {
      for (const block of step.content ?? []) {
        if (block.type === "text") {
          for (const ann of block.annotations ?? []) {
            if (ann.type === "url_citation" && ann.url) {
              sources.push({ url: ann.url, title: ann.title });
            }
          }
        }
      }
    }
  }
  return sources;
}

export async function runChatTurn(userMessage: string) {
  const ai = getClient();
  const ctx: ToolExecutionContext = { toolLogs: [] };

  store.conversation.push({
    role: "user",
    text: userMessage,
    timestamp: nowStamp(),
  });

  const systemInstruction = buildSystemPrompt();

  let interaction: any;
  try {
    interaction = await ai.interactions.create({
      model: "gemini-4-hydrogen",
      input: userMessage,
      system_instruction: systemInstruction,
      tools: GEMINI_FUNCTION_TOOLS as any,
      ...(store.lastInteractionId ? { previous_interaction_id: store.lastInteractionId } : {}),
    });
  } catch (err: any) {
    // If previous_interaction_id expired, retry statelessly
    if (store.lastInteractionId) {
      store.lastInteractionId = undefined;
      interaction = await ai.interactions.create({
        model: "gemini-4-hydrogen",
        input: userMessage,
        system_instruction: systemInstruction,
        tools: GEMINI_FUNCTION_TOOLS as any,
      });
    } else {
      throw err;
    }
  }

  let loops = 0;
  while (loops < 5) {
    loops += 1;
    const functionCalls = (interaction.steps ?? []).filter(
      (step: any) => step.type === "function_call"
    );
    if (!functionCalls.length) break;

    const resultSteps = functionCalls.map((call: any) => {
      const result = executeTool(call.name, call.arguments || {}, ctx);
      return {
        type: "function_result" as const,
        call_id: call.id,
        name: call.name,
        result: JSON.stringify({ output: result }),
      };
    });

    interaction = await ai.interactions.create({
      model: "gemini-4-hydrogen",
      previous_interaction_id: interaction.id,
      input: resultSteps as any,
      system_instruction: systemInstruction,
      tools: GEMINI_FUNCTION_TOOLS as any,
    });
  }

  if (interaction?.id) {
    store.lastInteractionId = interaction.id;
  }

  const reply = (interaction?.output_text || "").trim() || "Done.";
  const sources = extractSources(interaction);

  store.conversation.push({
    role: "model",
    text: reply,
    timestamp: nowStamp(),
  });

  if (sources.length && !ctx.contentPanel) {
    ctx.contentPanel = {
      title: "WEB SOURCES",
      text: sources.map((s) => `${s.title ? s.title + " — " : ""}${s.url}`).join("\n"),
    };
  }

  return {
    reply,
    toolLogs: ctx.toolLogs,
    contentPanel: ctx.contentPanel,
    confirmRequest: ctx.confirmRequest,
    statePatch: ctx.statePatch,
    sources,
  };
}

export async function synthesizeSpeech(text: string): Promise<{ audioBase64: string; mimeType: string } | null> {
  const clean = (text || "").trim();
  if (!clean) return null;

  const audioAi = getAudioClient();
  const chosenVoice = TTS_VOICE_ALLOWLIST.has(store.config.voice) ? store.config.voice : "Kore";

  const styleHints: string[] = [];
  if (VOICE_STYLES[store.config.voiceStyle]) {
    styleHints.push(VOICE_STYLES[store.config.voiceStyle]);
  }
  if (store.config.emotion !== "auto" && EMOTION_PRESETS[store.config.emotion]) {
    styleHints.push(EMOTION_PRESETS[store.config.emotion]);
  }

  const inputBlocks: any[] = [
    {
      type: "text",
      text: clean.slice(0, 1200),
      ...(styleHints.length
        ? {
            annotations: [
              {
                type: "speech_metadata",
                style: styleHints.join(" ").slice(0, 300),
              },
            ],
          }
        : {}),
    },
  ];

  const interaction: any = await audioAi.interactions.create({
    model: "gemini-3.8-flash-lite-tts",
    input: inputBlocks,
    response_format: { type: "audio" },
    generation_config: {
      speech_config: [
        {
          language: "en-US",
          voice: chosenVoice,
        },
      ],
    },
    store: false,
  });

  const audio = interaction?.output_audio;
  if (!audio?.data) return null;
  return {
    audioBase64: audio.data,
    mimeType: audio.mime_type || "audio/wav",
  };
}

export async function transcribeAudio(base64Data: string, mimeType: string): Promise<string> {
  const audioAi = getAudioClient();
  const interaction: any = await audioAi.interactions.create({
    model: "gemini-3.5-transcribe",
    input: [
      {
        type: "audio",
        data: base64Data,
        mime_type: mimeType || "audio/webm",
      },
      {
        type: "text",
        text: "Transcribe this speech accurately in Latin/Roman script.",
      },
    ],
    store: false,
  });
  return (interaction?.output_text || "").trim();
}

export async function analyzeUploadedBinary(
  filename: string,
  mimeType: string,
  base64Data: string
): Promise<string> {
  const ai = getClient();
  const isImage = mimeType.startsWith("image/");
  const block = isImage
    ? { type: "image" as const, mime_type: mimeType, data: base64Data }
    : { type: "document" as const, mime_type: mimeType || "application/pdf", data: base64Data };

  const interaction: any = await ai.interactions.create({
    model: "gemini-4-hydrogen",
    input: [
      block,
      {
        type: "text",
        text: `Extract and summarize the key content of uploaded file '${filename}' in plain Latin script.`,
      },
    ],
    store: false,
  });
  return (interaction?.output_text || "").trim();
}
