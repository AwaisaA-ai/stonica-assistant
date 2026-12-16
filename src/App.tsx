import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { CursorReticle } from "./components/CursorReticle";
import { FileDropZone } from "./components/FileDropZone";
import { HudCanvas, type HudState } from "./components/HudCanvas";
import {
  ConfirmBanner,
  CrmOverlay,
  CustomiseOverlay,
  MemoryOverlay,
  ToolsOverlay,
  type AppConfig,
  type CrmData,
  type MemoryFact,
  type SavedNote,
  type ToolItem,
} from "./components/Overlays";
import { applyCssPalette, derivePalette, rgba, UI_THEMES } from "./lib/palette";
import {
  playClick,
  playError,
  playHover,
  playNotification,
  playPanelOpen,
  playSuccess,
  setUiSoundsEnabled,
} from "./lib/sounds";
import { VisemeStream } from "./lib/viseme";

interface LogEntry {
  id: number;
  text: string;
}

interface SystemMetrics {
  cpu: number;
  ram: number;
  gpu: number;
  temp: number;
}

type ActiveOverlay = null | "customize" | "memory" | "tools" | "crm";

const DEFAULT_CONFIG: AppConfig = {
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
};

const PREFS_KEY = "stonica_web_prefs_v1";

function loadLocalPrefs(): Partial<AppConfig> {
  try {
    const raw = localStorage.getItem(PREFS_KEY);
    return raw ? JSON.parse(raw) : {};
  } catch {
    return {};
  }
}

function saveLocalPrefs(cfg: AppConfig) {
  try {
    localStorage.setItem(PREFS_KEY, JSON.stringify(cfg));
  } catch {
    // ignore storage quota errors
  }
}

export function App() {
  const [config, setConfig] = useState<AppConfig>(() => ({
    ...DEFAULT_CONFIG,
    ...loadLocalPrefs(),
  }));
  const [hudState, setHudState] = useState<HudState>("IDLE");
  const [muted, setMuted] = useState(false);
  const [audioLevel, setAudioLevel] = useState(0);
  const [clock, setClock] = useState("");
  const [metrics, setMetrics] = useState<SystemMetrics>({ cpu: 12, ram: 38, gpu: 0, temp: 0 });
  const [logs, setLogs] = useState<LogEntry[]>([]);
  const [inputText, setInputText] = useState("");
  const [contentPanel, setContentPanel] = useState<{ title: string; text: string } | null>(null);
  const [glanceSeq, setGlanceSeq] = useState(0);

  const [tools, setTools] = useState<ToolItem[]>([]);
  const [facts, setFacts] = useState<MemoryFact[]>([]);
  const [notes, setNotes] = useState<SavedNote[]>([]);
  const [crm, setCrm] = useState<CrmData>({
    clients: [],
    quotes: [],
    projects: [],
    followups: [],
    drafts: [],
  });
  const [options, setOptions] = useState({
    voices: ["Kore", "Aoede", "Charon", "Puck", "Fenrir", "Zephyr", "Leda", "Orus"],
    voiceStyles: ["default", "soft", "romantic", "calm", "energetic"],
    emotions: ["auto", "loving", "playful", "calm", "sad", "excited"],
  });

  const [overlay, setOverlay] = useState<ActiveOverlay>(null);
  const [settingsMenuOpen, setSettingsMenuOpen] = useState(false);
  const [confirmBanner, setConfirmBanner] = useState<{ title: string; detail: string } | null>(null);

  // File upload state
  const [fileState, setFileState] = useState({ filename: "", reading: false, error: "" });

  // Mic / speech state
  const [micRecording, setMicRecording] = useState(false);

  const visemesRef = useRef(new VisemeStream());
  const logCounterRef = useRef(1);
  const logEndRef = useRef<HTMLDivElement | null>(null);
  const audioCtxRef = useRef<AudioContext | null>(null);
  const activeSourceRef = useRef<AudioBufferSourceNode | null>(null);
  const animMeterRef = useRef<number>(0);
  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const micStreamRef = useRef<MediaStream | null>(null);
  const pttActiveRef = useRef(false);
  const briefFiredRef = useRef(false);

  const palette = useMemo(() => derivePalette(config.uiColor), [config.uiColor]);

  useEffect(() => {
    applyCssPalette(palette);
  }, [palette]);

  useEffect(() => {
    setUiSoundsEnabled(config.uiSoundsEnabled);
  }, [config.uiSoundsEnabled]);

  const writeLog = useCallback((text: string) => {
    const clean = (text || "").trim();
    if (!clean) return;
    setLogs((prev) => [...prev.slice(-300), { id: logCounterRef.current++, text: clean }]);
  }, []);

  useEffect(() => {
    logEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [logs]);

  // Clock & system metrics tick
  useEffect(() => {
    const updateClock = () => {
      const d = new Date();
      const day = d.toLocaleDateString("en-US", { weekday: "short" }).toUpperCase();
      const dd = String(d.getDate()).padStart(2, "0");
      const mon = d.toLocaleDateString("en-US", { month: "short" }).toUpperCase();
      const hh = String(d.getHours()).padStart(2, "0");
      const mm = String(d.getMinutes()).padStart(2, "0");
      const ss = String(d.getSeconds()).padStart(2, "0");
      setClock(`${day} ${dd} ${mon}  ${hh}:${mm}:${ss}`);
    };
    updateClock();
    const clockTimer = setInterval(updateClock, 1000);

    const fetchMetrics = async () => {
      try {
        const res = await fetch("/api/metrics");
        if (res.ok) {
          const data = await res.json();
          setMetrics(data);
        }
      } catch {
        // ignore transient errors
      }
    };
    const metricTimer = setInterval(fetchMetrics, 2500);
    return () => {
      clearInterval(clockTimer);
      clearInterval(metricTimer);
    };
  }, []);

  const stopSpeech = useCallback(() => {
    if (animMeterRef.current) {
      cancelAnimationFrame(animMeterRef.current);
      animMeterRef.current = 0;
    }
    if (activeSourceRef.current) {
      try {
        activeSourceRef.current.stop();
      } catch {
        // ignore
      }
      activeSourceRef.current = null;
    }
    visemesRef.current.reset();
    setAudioLevel(0);
    setHudState(muted ? "MUTED" : "IDLE");
  }, [muted]);

  const speakText = useCallback(
    async (text: string, tempo: number, voiceOut: boolean) => {
      if (!voiceOut || !text.trim()) return;
      try {
        const res = await fetch("/api/tts", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ text }),
        });
        if (!res.ok || res.status === 204) return;
        const data = await res.json();
        if (!data?.audioBase64) return;

        stopSpeech();
        const binary = atob(data.audioBase64);
        const bytes = new Uint8Array(binary.length);
        for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);

        const AudioContextCtor = window.AudioContext || (window as any).webkitAudioContext;
        if (!audioCtxRef.current) {
          audioCtxRef.current = new AudioContextCtor();
        }
        const ctx = audioCtxRef.current;
        if (ctx.state === "suspended") await ctx.resume();

        const decoded = await ctx.decodeAudioData(bytes.buffer.slice(0));
        const source = ctx.createBufferSource();
        source.buffer = decoded;
        source.playbackRate.value = Math.max(0.7, Math.min(1.0, tempo || 1.0));

        const analyser = ctx.createAnalyser();
        analyser.fftSize = 256;
        source.connect(analyser);
        analyser.connect(ctx.destination);

        activeSourceRef.current = source;
        visemesRef.current.reset();
        visemesRef.current.feedText(text);
        setHudState("SPEAKING");

        const freqData = new Uint8Array(analyser.frequencyBinCount);
        const pump = () => {
          if (activeSourceRef.current !== source) return;
          analyser.getByteTimeDomainData(freqData);
          let sum = 0;
          for (let i = 0; i < freqData.length; i++) {
            const v = (freqData[i] - 128) / 128;
            sum += v * v;
          }
          const rms = Math.min(1, Math.sqrt(sum / freqData.length) * 3.8);
          setAudioLevel(rms);
          animMeterRef.current = requestAnimationFrame(pump);
        };
        animMeterRef.current = requestAnimationFrame(pump);

        source.onended = () => {
          if (activeSourceRef.current === source) {
            stopSpeech();
          }
        };
        source.start();
      } catch {
        setHudState(muted ? "MUTED" : "IDLE");
      }
    },
    [muted, stopSpeech]
  );

  const sendCommand = useCallback(
    async (text: string, silentUserLog = false) => {
      const clean = (text || "").trim();
      if (!clean) return;
      if (!silentUserLog) {
        writeLog(`You: ${clean}`);
      }
      setHudState("THINKING");
      try {
        const res = await fetch("/api/chat", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ message: clean }),
        });
        const data = await res.json();
        if (!res.ok) {
          playError();
          writeLog(`SYS: ${data?.error || "Request failed."}`);
          setHudState(muted ? "MUTED" : "IDLE");
          return;
        }
        for (const tlog of data.toolLogs || []) {
          writeLog(tlog);
        }
        if (data.contentPanel) {
          setContentPanel(data.contentPanel);
          setGlanceSeq((s) => s + 1);
        }
        if (data.confirmRequest) {
          playNotification();
          setConfirmBanner({
            title: data.confirmRequest.title,
            detail: data.confirmRequest.detail,
          });
        }
        if (data.config) setConfig((prev) => ({ ...prev, ...data.config }));
        if (data.facts) setFacts(data.facts);
        if (data.notes) setNotes(data.notes);
        if (data.crm) setCrm(data.crm);

        const reply = String(data.reply || "").trim();
        if (reply) {
          writeLog(`${config.assistantName}: ${reply}`);
          await speakText(reply, config.voiceTempo, config.voiceOutputEnabled);
        } else {
          setHudState(muted ? "MUTED" : "IDLE");
        }
      } catch (err: any) {
        playError();
        writeLog(`SYS: ${err?.message || "Connection error."}`);
        setHudState(muted ? "MUTED" : "IDLE");
      }
    },
    [config.assistantName, config.voiceOutputEnabled, config.voiceTempo, muted, speakText, writeLog]
  );

  // Initial state load + sync local preferences to server
  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const local = loadLocalPrefs();
        if (Object.keys(local).length > 0) {
          await fetch("/api/config", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(local),
          });
        }
        const res = await fetch("/api/state");
        if (!res.ok || !active) return;
        const data = await res.json();
        if (data.config) setConfig(data.config);
        if (data.tools) setTools(data.tools);
        if (data.facts) setFacts(data.facts);
        if (data.notes) setNotes(data.notes);
        if (data.crm) setCrm(data.crm);
        if (data.metrics) setMetrics(data.metrics);
        if (data.options) setOptions(data.options);

        writeLog(`SYS: ${data.config?.assistantName || "STONICA"} HUD online.`);
        if (!data.hasApiKey) {
          writeLog("SYS: GEMINI_API_KEY is not set in environment secrets.");
        } else if (data.config?.morningBriefEnabled && !briefFiredRef.current) {
          briefFiredRef.current = true;
          sendCommand("Give me a brief 2-sentence online greeting and ask how you can help today.", true);
        }
      } catch {
        writeLog("SYS: Failed to reach Stonica backend.");
      }
    })();
    return () => {
      active = false;
    };
  }, [sendCommand, writeLog]);

  const updateConfig = useCallback(async (patch: Partial<AppConfig>) => {
    setConfig((prev) => {
      const next = { ...prev, ...patch };
      saveLocalPrefs(next);
      return next;
    });
    try {
      await fetch("/api/config", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(patch),
      });
    } catch {
      // ignore
    }
  }, []);

  const cycleTheme = useCallback(() => {
    const idx = UI_THEMES.findIndex((t) => t.name === config.themeName);
    const next = UI_THEMES[(idx + 1) % UI_THEMES.length];
    updateConfig({ uiColor: next.accent, themeName: next.name });
    writeLog(`SYS: Theme ${next.name}.`);
  }, [config.themeName, updateConfig, writeLog]);

  const toggleMute = useCallback(() => {
    setMuted((prev) => {
      const next = !prev;
      setHudState(next ? "MUTED" : "IDLE");
      writeLog(next ? "SYS: Microphone muted." : "SYS: Microphone live.");
      return next;
    });
  }, [writeLog]);

  const startMicCapture = useCallback(async () => {
    if (muted || micRecording) return;
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      micStreamRef.current = stream;
      const mimeType = MediaRecorder.isTypeSupported("audio/webm") ? "audio/webm" : "";
      const recorder = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream);
      const chunks: BlobPart[] = [];
      recorder.ondataavailable = (e) => {
        if (e.data.size > 0) chunks.push(e.data);
      };
      recorder.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop());
        micStreamRef.current = null;
        setMicRecording(false);
        setAudioLevel(0);
        const blob = new Blob(chunks, { type: recorder.mimeType || "audio/webm" });
        if (blob.size < 500) {
          setHudState(muted ? "MUTED" : "IDLE");
          return;
        }
        setHudState("THINKING");
        writeLog("SYS: Transcribing voice…");
        const reader = new FileReader();
        reader.onloadend = async () => {
          const dataUrl = String(reader.result || "");
          const base64 = dataUrl.split(",")[1] || "";
          try {
            const res = await fetch("/api/transcribe", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ data: base64, mimeType: blob.type || "audio/webm" }),
            });
            const out = await res.json();
            if (out?.text) {
              await sendCommand(out.text);
            } else {
              writeLog("SYS: Could not hear speech clearly.");
              setHudState(muted ? "MUTED" : "IDLE");
            }
          } catch {
            writeLog("SYS: Voice transcription failed.");
            setHudState(muted ? "MUTED" : "IDLE");
          }
        };
        reader.readAsDataURL(blob);
      };
      mediaRecorderRef.current = recorder;
      recorder.start();
      setMicRecording(true);
      setHudState("LISTENING");
      setAudioLevel(0.45);
    } catch {
      playError();
      writeLog("SYS: Microphone permission denied or unavailable.");
      setHudState(muted ? "MUTED" : "IDLE");
    }
  }, [micRecording, muted, sendCommand, writeLog]);

  const stopMicCapture = useCallback(() => {
    if (mediaRecorderRef.current && mediaRecorderRef.current.state !== "inactive") {
      mediaRecorderRef.current.stop();
    }
  }, []);

  // Keyboard shortcuts: Esc, Ctrl+M, Ctrl+Space PTT
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setOverlay(null);
        setSettingsMenuOpen(false);
      } else if (e.ctrlKey && e.key.toLowerCase() === "m") {
        e.preventDefault();
        toggleMute();
      } else if (e.ctrlKey && e.code === "Space" && !e.repeat) {
        e.preventDefault();
        if (!pttActiveRef.current) {
          pttActiveRef.current = true;
          startMicCapture();
        }
      }
    };
    const onKeyUp = (e: KeyboardEvent) => {
      if (pttActiveRef.current && (e.code === "Space" || !e.ctrlKey)) {
        pttActiveRef.current = false;
        stopMicCapture();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    window.addEventListener("keyup", onKeyUp);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("keyup", onKeyUp);
    };
  }, [startMicCapture, stopMicCapture, toggleMute]);

  const handleFileSelected = async (file: File) => {
    setFileState({ filename: file.name, reading: true, error: "" });
    writeLog(`FILE: reading ${file.name}…`);
    try {
      const isTextLike =
        file.type.startsWith("text/") ||
        /\.(txt|md|py|js|ts|tsx|jsx|json|csv|html|css|log|xml|yaml|yml|sql)$/i.test(file.name);

      let payload: Record<string, string> = {
        filename: file.name,
        mimeType: file.type || "application/octet-stream",
      };

      if (isTextLike) {
        payload.textContent = await file.text();
      } else {
        const buf = await file.arrayBuffer();
        const bytes = new Uint8Array(buf);
        let bin = "";
        for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
        payload.data = btoa(bin);
      }

      setHudState("THINKING");
      const res = await fetch("/api/upload", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (!res.ok) {
        playError();
        setFileState({ filename: file.name, reading: false, error: data.error || "failed" });
        writeLog(`FILE: could not read ${file.name} — ${data.error || "failed"}`);
        setHudState(muted ? "MUTED" : "IDLE");
        return;
      }
      playSuccess();
      setFileState({ filename: file.name, reading: false, error: "" });
      writeLog(`FILE: attached ${file.name} (${data.extractedLength ?? 0} chars)`);
      if (data.contentPanel) setContentPanel(data.contentPanel);
      if (data.reply) {
        writeLog(`${config.assistantName}: ${data.reply}`);
        await speakText(data.reply, config.voiceTempo, config.voiceOutputEnabled);
      } else {
        setHudState(muted ? "MUTED" : "IDLE");
      }
    } catch (err: any) {
      playError();
      setFileState({ filename: file.name, reading: false, error: err?.message || "read error" });
      writeLog(`FILE: failed — ${err?.message || "read error"}`);
      setHudState(muted ? "MUTED" : "IDLE");
    }
  };

  const handleConfirmAnswer = async (accepted: boolean) => {
    setConfirmBanner(null);
    try {
      const res = await fetch("/api/confirm", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ accepted }),
      });
      const data = await res.json();
      if (data.crm) setCrm(data.crm);
      if (data.message) {
        writeLog(`SYS: ${data.message}`);
      }
    } catch {
      writeLog("SYS: Confirmation request failed.");
    }
  };

  const openOverlay = (next: ActiveOverlay) => {
    playPanelOpen();
    setSettingsMenuOpen(false);
    setOverlay(next);
  };

  const stateWordMap: Record<HudState, string> = {
    IDLE: "STANDBY",
    LISTENING: "LISTENING",
    THINKING: "PROCESSING",
    SPEAKING: "SPEAKING",
    SLEEPING: "ASLEEP",
    MUTED: "MUTED",
  };

  const onlineTools = tools.filter((t) => t.valid).length;

  const logColor = (text: string) => {
    if (text.startsWith("You:")) return palette.ACC2;
    if (text.startsWith("[Tool]") || text.startsWith("[FastRoute]") || text.startsWith("SYS:"))
      return palette.PRI_DIM;
    if (text.startsWith(`${config.assistantName}:`)) return palette.PRI;
    if (text.startsWith("FILE:") || text.startsWith("CRM:")) return palette.GREEN;
    return palette.TEXT_MED;
  };

  return (
    <div
      style={{
        width: "100vw",
        height: "100vh",
        display: "flex",
        flexDirection: "column",
        background: palette.BG,
        color: palette.TEXT,
        position: "relative",
      }}
      onClick={() => {
        if (settingsMenuOpen) setSettingsMenuOpen(false);
      }}
    >
      <CursorReticle palette={palette} />

      {/* HEADER BAR (58px) */}
      <header
        style={{
          height: 58,
          minHeight: 58,
          background: palette.PANEL,
          borderBottom: `1px solid ${palette.BORDER}`,
          display: "flex",
          alignItems: "center",
          padding: "0 16px",
          gap: 10,
          zIndex: 20,
        }}
      >
        {/* PulseDot */}
        <span
          className="pulse-dot"
          style={{
            width: 9,
            height: 9,
            borderRadius: "50%",
            background: hudState === "MUTED" ? palette.RED : hudState === "SLEEPING" ? palette.TEXT_DIM : palette.PRI,
            boxShadow: `0 0 10px ${hudState === "MUTED" ? palette.RED : palette.PRI}`,
            display: "inline-block",
          }}
        />
        <span
          style={{
            color: palette.TEXT,
            fontFamily: '"Orbitron", "Segoe UI", sans-serif',
            fontSize: 15,
            letterSpacing: "4px",
            fontWeight: 600,
            textShadow: `0 0 12px ${rgba(palette.PRI, 115)}`,
          }}
        >
          {config.assistantName}
        </span>
        <span
          style={{
            color: palette.TEXT_DIM,
            fontFamily: '"JetBrains Mono", Consolas, monospace',
            fontSize: 11,
            letterSpacing: "1.5px",
            fontWeight: 300,
          }}
        >
          // {hudState === "MUTED" ? "MUTED" : "ONLINE"}
        </span>
        <button
          type="button"
          onClick={() => openOverlay("tools")}
          onMouseEnter={() => playHover()}
          title="Open the toolkit: every live capability"
          style={{
            background: "transparent",
            color: palette.PRI_DIM,
            border: `1px solid ${palette.BORDER}`,
            padding: "3px 9px",
            fontSize: 9,
            letterSpacing: "2px",
            borderRadius: 3,
            marginLeft: 8,
            cursor: "pointer",
          }}
        >
          {onlineTools || "—"} TOOLS &gt;
        </button>

        <div style={{ flex: 1 }} />

        <span style={{ color: palette.TEXT_MED, fontSize: 11, letterSpacing: "1px", marginRight: 6 }}>
          {clock}
        </span>

        <div style={{ position: "relative", display: "flex", alignItems: "center", gap: 2 }}>
          {[
            {
              glyph: "⚙",
              tip: "Settings",
              onClick: (e: React.MouseEvent) => {
                e.stopPropagation();
                playClick();
                setSettingsMenuOpen((v) => !v);
              },
            },
            { glyph: "◈", tip: "Customise", onClick: () => openOverlay("customize") },
            { glyph: "▤", tip: "Memory", onClick: () => openOverlay("memory") },
            {
              glyph: "◐",
              tip: "Theme",
              onClick: () => {
                playClick();
                cycleTheme();
              },
            },
            {
              glyph: "⛶",
              tip: "Fullscreen",
              onClick: () => {
                playClick();
                if (!document.fullscreenElement) {
                  document.documentElement.requestFullscreen?.().catch(() => {});
                } else {
                  document.exitFullscreen?.().catch(() => {});
                }
              },
            },
          ].map((b) => (
            <button
              key={b.tip}
              type="button"
              title={b.tip}
              onMouseEnter={() => playHover()}
              onClick={b.onClick}
              style={{
                width: 36,
                height: 36,
                background: "transparent",
                color: palette.TEXT_MED,
                border: "none",
                fontSize: 20,
                cursor: "pointer",
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
              }}
            >
              {b.glyph}
            </button>
          ))}

          {settingsMenuOpen && (
            <div
              onClick={(e) => e.stopPropagation()}
              style={{
                position: "absolute",
                top: 44,
                right: 110,
                width: 190,
                background: palette.PANEL,
                border: `1px solid ${palette.BORDER_B}`,
                borderRadius: 6,
                boxShadow: "0 10px 26px rgba(0,0,0,0.7)",
                padding: "4px 0",
                zIndex: 80,
              }}
            >
              {[
                { label: "Toolkit", action: () => openOverlay("tools") },
                { label: "Customise", action: () => openOverlay("customize") },
                { label: "Memory & Notes", action: () => openOverlay("memory") },
                { label: "Business CRM", action: () => openOverlay("crm") },
                {
                  label: `Voice Output: ${config.voiceOutputEnabled ? "ON" : "OFF"}`,
                  action: () => {
                    updateConfig({ voiceOutputEnabled: !config.voiceOutputEnabled });
                    setSettingsMenuOpen(false);
                  },
                },
              ].map((item) => (
                <button
                  key={item.label}
                  type="button"
                  onClick={() => {
                    playClick();
                    item.action();
                  }}
                  style={{
                    width: "100%",
                    textAlign: "left",
                    background: "transparent",
                    color: palette.TEXT,
                    border: "none",
                    padding: "8px 16px",
                    fontSize: 12,
                    cursor: "pointer",
                  }}
                >
                  {item.label}
                </button>
              ))}
            </div>
          )}
        </div>
      </header>

      {/* BODY (3 columns) */}
      <main
        style={{
          flex: 1,
          minHeight: 0,
          display: "flex",
          padding: 10,
          gap: 10,
        }}
      >
        {/* LEFT PANEL: SYSTEM (210px) */}
        <aside
          style={{
            width: 210,
            minWidth: 210,
            background: palette.PANEL,
            border: `1px solid ${palette.BORDER}`,
            borderRadius: 6,
            padding: "10px 12px",
            display: "flex",
            flexDirection: "column",
            gap: 8,
            overflowY: "auto",
          }}
        >
          <div style={{ color: palette.TEXT_DIM, fontSize: 9, letterSpacing: "3px" }}>SYSTEM</div>

          <div
            style={{
              color: palette.PRI,
              fontFamily: '"Kaushan Script", "Segoe Script", cursive',
              fontSize: 15,
              letterSpacing: "1px",
            }}
          >
            {stateWordMap[hudState]}
          </div>

          {[
            { label: "CPU", val: metrics.cpu, text: `${metrics.cpu}%`, color: palette.PRI },
            { label: "RAM", val: metrics.ram, text: `${metrics.ram}%`, color: palette.GREEN },
            { label: "GPU", val: metrics.gpu, text: metrics.gpu ? `${metrics.gpu}%` : "n/a", color: palette.ACC },
            { label: "TEMP", val: metrics.temp, text: metrics.temp ? `${metrics.temp}°` : "0°", color: palette.ACC2 },
          ].map((m) => (
            <div key={m.label} style={{ display: "flex", flexDirection: "column", gap: 4, height: 28 }}>
              <div style={{ display: "flex", justifyContent: "space-between", fontSize: 10 }}>
                <span style={{ color: palette.TEXT_DIM }}>{m.label}</span>
                <span style={{ color: palette.TEXT }}>{m.text}</span>
              </div>
              <div style={{ height: 5, background: palette.BAR_BG, width: "100%", borderRadius: 2 }}>
                <div
                  style={{
                    height: "100%",
                    width: `${Math.max(0, Math.min(100, m.val))}%`,
                    background: m.color,
                    borderRadius: 2,
                    transition: "width 0.4s ease",
                  }}
                />
              </div>
            </div>
          ))}

          <div style={{ height: 1, background: palette.BORDER, margin: "4px 0" }} />

          <div style={{ color: palette.TEXT_DIM, fontSize: 9, letterSpacing: "3px" }}>QUICK ACTIONS</div>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 6 }}>
            {[
              { label: "CRM VIEW", cmd: "Show my CRM client overview" },
              { label: "MORNING BRIEF", cmd: "Give me my morning briefing and pending follow-ups or reminders" },
              { label: "WHATS NEW", cmd: "What's new in tech and world news today?" },
              { label: "CLEAR LOG", cmd: "__clear__" },
            ].map((q) => (
              <button
                key={q.label}
                type="button"
                onMouseEnter={() => playHover()}
                onClick={() => {
                  playClick();
                  if (q.cmd === "__clear__") {
                    setLogs([]);
                  } else {
                    sendCommand(q.cmd);
                  }
                }}
                style={{
                  background: palette.PANEL2,
                  color: palette.TEXT_MED,
                  border: `1px solid ${palette.BORDER}`,
                  padding: "7px 5px",
                  fontSize: 9,
                  letterSpacing: "1px",
                  borderRadius: 3,
                  cursor: "pointer",
                }}
              >
                {q.label}
              </button>
            ))}
          </div>

          <div style={{ display: "flex", alignItems: "center", gap: 6, marginTop: 4 }}>
            <span style={{ color: palette.TEXT_DIM, fontSize: 9, letterSpacing: "3px" }}>TOOLKIT</span>
            <div style={{ flex: 1 }} />
            <span style={{ color: palette.GREEN, fontSize: 8, letterSpacing: "1px" }}>
              {onlineTools ? `${onlineTools} LIVE` : "—"}
            </span>
            <button
              type="button"
              onMouseEnter={() => playHover()}
              onClick={() => openOverlay("tools")}
              style={{
                background: palette.PANEL2,
                color: palette.PRI,
                border: `1px solid ${palette.BORDER}`,
                padding: "4px 8px",
                fontSize: 8,
                letterSpacing: "1px",
                borderRadius: 3,
                cursor: "pointer",
              }}
            >
              VIEW
            </button>
          </div>

          <div style={{ color: palette.TEXT_DIM, fontSize: 9, letterSpacing: "3px", marginTop: 4 }}>FILE UPLOAD</div>
          <FileDropZone
            palette={palette}
            filename={fileState.filename}
            reading={fileState.reading}
            error={fileState.error}
            onFileSelected={handleFileSelected}
            onClear={() => {
              writeLog(`FILE: removed ${fileState.filename}`);
              setFileState({ filename: "", reading: false, error: "" });
            }}
          />

          <div style={{ flex: 1 }} />
          <div style={{ color: palette.TEXT_DIM, fontSize: 8, letterSpacing: "0.8px" }}>
            MIC / BROWSER AUDIO
          </div>
        </aside>

        {/* CENTER: HUD CANVAS + CONTENT PANEL + COMMAND INPUT */}
        <section style={{ flex: 1, minWidth: 0, display: "flex", flexDirection: "column", gap: 8 }}>
          <div
            style={{
              flex: 1,
              minHeight: 0,
              background: palette.BG,
              border: `1px solid ${palette.BORDER}`,
              borderRadius: 6,
              overflow: "hidden",
              position: "relative",
            }}
          >
            <HudCanvas
              assistantName={config.assistantName}
              hudStyle={config.hudStyle}
              state={hudState}
              audioLevel={audioLevel}
              palette={palette}
              visemes={visemesRef.current}
              glanceSeq={glanceSeq}
            />
          </div>

          {contentPanel && (
            <div
              style={{
                height: 150,
                background: palette.PANEL,
                border: `1px solid ${palette.BORDER}`,
                borderRadius: 6,
                padding: "10px 14px",
                display: "flex",
                flexDirection: "column",
                gap: 6,
              }}
            >
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <span style={{ color: palette.PRI, fontSize: 10, letterSpacing: "2px" }}>
                  {contentPanel.title.toUpperCase()}
                </span>
                <button
                  type="button"
                  onClick={() => setContentPanel(null)}
                  style={{
                    background: "transparent",
                    color: palette.TEXT_DIM,
                    border: "none",
                    fontSize: 14,
                    cursor: "pointer",
                  }}
                >
                  ×
                </button>
              </div>
              <div
                style={{
                  flex: 1,
                  overflowY: "auto",
                  color: palette.TEXT,
                  fontSize: 11,
                  whiteSpace: "pre-wrap",
                  lineHeight: 1.45,
                  userSelect: "text",
                }}
              >
                {contentPanel.text}
              </div>
            </div>
          )}

          {/* INPUT ROW */}
          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (!inputText.trim()) return;
              const txt = inputText;
              setInputText("");
              sendCommand(txt);
            }}
            style={{ display: "flex", alignItems: "center", gap: 8 }}
          >
            <button
              type="button"
              title="Stop the answer"
              disabled={hudState !== "SPEAKING" && hudState !== "THINKING"}
              onClick={() => {
                playClick();
                stopSpeech();
                writeLog("SYS: stopped.");
              }}
              style={{
                width: 42,
                height: 40,
                background: palette.PANEL2,
                color: hudState === "SPEAKING" || hudState === "THINKING" ? palette.RED : palette.TEXT_DIM,
                border: `1px solid ${palette.BORDER_B}`,
                borderRadius: 4,
                fontSize: 12,
                cursor: "pointer",
              }}
            >
              ■
            </button>

            <div className="stonica-cmd-wrap">
              <input
                className="stonica-cmd-input"
                value={inputText}
                onChange={(e) => setInputText(e.target.value)}
                placeholder="Type a command, or hold Ctrl+Space to talk…"
              />
            </div>

            <button
              type="button"
              title={micRecording ? "Stop recording & send" : "Click to speak (or Ctrl+M to mute)"}
              onMouseEnter={() => playHover()}
              onClick={() => {
                playClick();
                if (micRecording) stopMicCapture();
                else startMicCapture();
              }}
              style={{
                width: 42,
                height: 40,
                background: palette.PANEL2,
                color: micRecording ? palette.GREEN : muted ? palette.RED : palette.PRI,
                border: `1px solid ${micRecording ? palette.GREEN : palette.BORDER_B}`,
                borderRadius: 4,
                fontSize: 16,
                cursor: "pointer",
              }}
            >
              ◉
            </button>

            <button
              type="submit"
              onMouseEnter={() => playHover()}
              onClick={() => playClick()}
              style={{
                height: 40,
                background: palette.PRI_GHO,
                color: palette.PRI,
                border: `1px solid ${palette.BORDER_B}`,
                padding: "0 16px",
                borderRadius: 4,
                fontSize: 10,
                letterSpacing: "2px",
                cursor: "pointer",
              }}
            >
              SEND
            </button>
          </form>
        </section>

        {/* RIGHT PANEL: ACTIVITY (340px) */}
        <aside
          style={{
            width: 340,
            minWidth: 280,
            background: palette.PANEL,
            border: `1px solid ${palette.BORDER}`,
            borderRadius: 6,
            padding: "10px 12px",
            display: "flex",
            flexDirection: "column",
            gap: 8,
          }}
        >
          <div style={{ color: palette.TEXT_DIM, fontSize: 9, letterSpacing: "3px" }}>ACTIVITY</div>
          <div
            style={{
              flex: 1,
              background: palette.PANEL2,
              borderRadius: 4,
              padding: 8,
              overflowY: "auto",
              fontFamily: '"JetBrains Mono", Consolas, monospace',
              fontSize: 10.5,
              lineHeight: 1.45,
              userSelect: "text",
            }}
          >
            {logs.map((entry) => (
              <div key={entry.id} style={{ color: logColor(entry.text), marginBottom: 5, wordBreak: "break-word" }}>
                {entry.text}
              </div>
            ))}
            <div ref={logEndRef} />
          </div>
        </aside>
      </main>

      {/* FOOTER BAR (40px) */}
      <footer
        style={{
          height: 40,
          minHeight: 40,
          background: palette.PANEL,
          borderTop: `1px solid ${palette.BORDER}`,
          display: "flex",
          alignItems: "center",
          padding: "0 16px",
          gap: 8,
        }}
      >
        {[
          {
            label: "VOICE OUTPUT",
            active: config.voiceOutputEnabled,
            onClick: () => updateConfig({ voiceOutputEnabled: !config.voiceOutputEnabled }),
          },
          {
            label: "PUSH-TO-TALK",
            active: config.pushToTalkEnabled || micRecording,
            onClick: () => {
              if (micRecording) stopMicCapture();
              else startMicCapture();
            },
          },
          {
            label: "BRIEFING",
            active: config.morningBriefEnabled,
            onClick: () => updateConfig({ morningBriefEnabled: !config.morningBriefEnabled }),
          },
          {
            label: "CRM",
            active: overlay === "crm",
            onClick: () => openOverlay("crm"),
          },
          {
            label: "TOOLKIT",
            active: overlay === "tools",
            onClick: () => openOverlay("tools"),
          },
        ].map((btn) => (
          <button
            key={btn.label}
            type="button"
            onMouseEnter={() => playHover()}
            onClick={() => {
              playClick();
              btn.onClick();
            }}
            style={{
              background: btn.active ? palette.PRI_GHO : "transparent",
              color: btn.active ? palette.PRI : palette.TEXT_DIM,
              border: `1px solid ${btn.active ? palette.BORDER_B : palette.BORDER}`,
              padding: "5px 10px",
              fontSize: 8.5,
              letterSpacing: "1px",
              borderRadius: 3,
              cursor: "pointer",
            }}
          >
            {btn.label}
          </button>
        ))}

        <div style={{ flex: 1 }} />
        <span style={{ color: palette.TEXT_DIM, fontSize: 9 }}>
          Ctrl+Space · push-to-talk &nbsp;&nbsp;&nbsp; Ctrl+M · mute
        </span>
      </footer>

      {/* OVERLAYS */}
      {overlay === "customize" && (
        <CustomiseOverlay
          pal={palette}
          config={config}
          voices={options.voices}
          voiceStyles={options.voiceStyles}
          emotions={options.emotions}
          onPreviewColor={(hex, themeName) => updateConfig({ uiColor: hex, themeName })}
          onSave={(patch) => updateConfig(patch)}
          onClose={() => setOverlay(null)}
        />
      )}

      {overlay === "memory" && (
        <MemoryOverlay
          pal={palette}
          facts={facts}
          notes={notes}
          onDeleteFact={async (cat, key) => {
            const res = await fetch(`/api/memory/${encodeURIComponent(cat)}/${encodeURIComponent(key)}`, {
              method: "DELETE",
            });
            const data = await res.json();
            if (data.facts) setFacts(data.facts);
          }}
          onDeleteNote={async (id) => {
            const res = await fetch(`/api/notes/${id}`, { method: "DELETE" });
            const data = await res.json();
            if (data.notes) setNotes(data.notes);
          }}
          onClose={() => setOverlay(null)}
        />
      )}

      {overlay === "tools" && (
        <ToolsOverlay
          pal={palette}
          assistantName={config.assistantName}
          tools={tools}
          onClose={() => setOverlay(null)}
        />
      )}

      {overlay === "crm" && (
        <CrmOverlay pal={palette} crm={crm} onClose={() => setOverlay(null)} />
      )}

      {confirmBanner && (
        <ConfirmBanner
          pal={palette}
          title={confirmBanner.title}
          detail={confirmBanner.detail}
          onAnswer={handleConfirmAnswer}
        />
      )}
    </div>
  );
}

export default App;
