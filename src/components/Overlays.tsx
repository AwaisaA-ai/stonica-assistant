import React, { useState } from "react";
import { UI_THEMES, type StonicaPalette } from "../lib/palette";
import { playClick, playHover } from "../lib/sounds";

export interface AppConfig {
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

export interface ToolItem {
  name: string;
  description: string;
  valid: boolean;
  kind: string;
  group: string;
}

export interface MemoryFact {
  category: string;
  key: string;
  value: string;
  updated: string;
}

export interface SavedNote {
  id: number;
  title: string;
  content: string;
  updated: string;
}

export interface CrmData {
  clients: Array<{ id: number; name: string; company: string; phone: string; email: string; tags: string }>;
  quotes: Array<{ id: number; clientId: number; title: string; amount: string; currency: string; status: string }>;
  projects: Array<{ id: number; clientId: number; title: string; status: string }>;
  followups: Array<{ id: number; clientName: string; what: string; due: string; done: boolean }>;
  drafts: Array<{ id: number; chat: string; body: string; status: string; created: string }>;
}

const overlayShell = (pal: StonicaPalette, width: number, height: number): React.CSSProperties => ({
  position: "fixed",
  top: "50%",
  left: "50%",
  transform: "translate(-50%, -50%)",
  width: `min(${width}px, 94vw)`,
  maxHeight: `min(${height}px, 88vh)`,
  background: pal.PANEL,
  border: `1px solid ${pal.BORDER_B}`,
  borderRadius: 8,
  boxShadow: "0 12px 40px rgba(0, 0, 0, 0.72)",
  padding: "18px 22px",
  display: "flex",
  flexDirection: "column",
  gap: 10,
  zIndex: 60,
});

const fieldStyle = (pal: StonicaPalette): React.CSSProperties => ({
  width: "100%",
  background: pal.PANEL2,
  color: pal.TEXT,
  border: `1px solid ${pal.BORDER}`,
  borderRadius: 4,
  padding: "7px 9px",
  fontSize: 12,
  outline: "none",
});

const labelStyle = (pal: StonicaPalette): React.CSSProperties => ({
  color: pal.TEXT_DIM,
  fontSize: 9,
  letterSpacing: "2px",
  marginBottom: 4,
  display: "block",
});

export const CustomiseOverlay: React.FC<{
  pal: StonicaPalette;
  config: AppConfig;
  voices: string[];
  voiceStyles: string[];
  emotions: string[];
  onPreviewColor: (hex: string, themeName: string) => void;
  onSave: (patch: Partial<AppConfig>) => void;
  onClose: () => void;
}> = ({ pal, config, voices, voiceStyles, emotions, onPreviewColor, onSave, onClose }) => {
  const [userName, setUserName] = useState(config.userName);
  const [voice, setVoice] = useState(config.voice);
  const [voiceStyle, setVoiceStyle] = useState(config.voiceStyle);
  const [emotion, setEmotion] = useState(config.emotion);
  const [voiceTempo, setVoiceTempo] = useState(config.voiceTempo);
  const [uiSounds, setUiSounds] = useState(config.uiSoundsEnabled);
  const [voiceOutput, setVoiceOutput] = useState(config.voiceOutputEnabled);
  const [hudStyle, setHudStyle] = useState(config.hudStyle);

  return (
    <div style={overlayShell(pal, 460, 590)}>
      <div style={{ color: pal.PRI, fontSize: 12, letterSpacing: "3px" }}>CUSTOMISE</div>
      <div style={{ overflowY: "auto", flex: 1, paddingRight: 6, display: "flex", flexDirection: "column", gap: 10 }}>
        <div>
          <span style={labelStyle(pal)}>ASSISTANT NAME (FIXED)</span>
          <input
            readOnly
            value={config.assistantName}
            style={{
              ...fieldStyle(pal),
              background: "transparent",
              color: pal.TEXT_DIM,
            }}
          />
        </div>
        <div>
          <span style={labelStyle(pal)}>YOUR NAME</span>
          <input
            value={userName}
            placeholder="Your name"
            onChange={(e) => setUserName(e.target.value)}
            style={fieldStyle(pal)}
          />
        </div>
        <div>
          <span style={labelStyle(pal)}>VOICE</span>
          <select value={voice} onChange={(e) => setVoice(e.target.value)} style={fieldStyle(pal)}>
            {voices.map((v) => (
              <option key={v} value={v}>
                {v}
              </option>
            ))}
          </select>
        </div>
        <div>
          <span style={labelStyle(pal)}>VOICE STYLE (SOFT / ROMANTIC / CALM)</span>
          <select value={voiceStyle} onChange={(e) => setVoiceStyle(e.target.value)} style={fieldStyle(pal)}>
            {voiceStyles.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
        </div>
        <div>
          <span style={labelStyle(pal)}>EMOTION (TONE OF THE VOICE)</span>
          <select value={emotion} onChange={(e) => setEmotion(e.target.value)} style={fieldStyle(pal)}>
            {emotions.map((em) => (
              <option key={em} value={em}>
                {em}
              </option>
            ))}
          </select>
        </div>
        <div>
          <span style={labelStyle(pal)}>VOICE SPEED (1.0 = NORMAL, 0.8 = VERY SLOW)</span>
          <select
            value={String(voiceTempo)}
            onChange={(e) => setVoiceTempo(Number(e.target.value))}
            style={fieldStyle(pal)}
          >
            <option value="1">Normal (1.0)</option>
            <option value="0.95">Soft (0.95)</option>
            <option value="0.9">Slow (0.9)</option>
            <option value="0.85">Very slow (0.85)</option>
            <option value="0.8">Whisper slow (0.8)</option>
          </select>
        </div>
        <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 11, color: pal.TEXT, cursor: "pointer" }}>
          <input type="checkbox" checked={voiceOutput} onChange={(e) => setVoiceOutput(e.target.checked)} />
          Speak replies aloud (Gemini TTS)
        </label>
        <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 11, color: pal.TEXT, cursor: "pointer" }}>
          <input type="checkbox" checked={uiSounds} onChange={(e) => setUiSounds(e.target.checked)} />
          Play click & hover sounds on buttons
        </label>
        <div>
          <span style={labelStyle(pal)}>HUD CENTREPIECE</span>
          <select
            value={hudStyle}
            onChange={(e) => setHudStyle(e.target.value as AppConfig["hudStyle"])}
            style={fieldStyle(pal)}
          >
            <option value="reactor">reactor</option>
            <option value="core">core</option>
            <option value="orb">orb</option>
            <option value="harmonic">harmonic</option>
          </select>
        </div>
        <div>
          <span style={labelStyle(pal)}>ACCENT COLOUR</span>
          <div style={{ display: "flex", gap: 10 }}>
            {UI_THEMES.map((t) => (
              <button
                key={t.name}
                type="button"
                title={t.name}
                onMouseEnter={() => playHover()}
                onClick={() => {
                  playClick();
                  onPreviewColor(t.accent, t.name);
                }}
                style={{
                  width: 28,
                  height: 28,
                  borderRadius: "50%",
                  background: t.accent,
                  border: `1px solid ${pal.BORDER_B}`,
                  cursor: "pointer",
                }}
              />
            ))}
          </div>
        </div>
      </div>

      <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, paddingTop: 6 }}>
        <button
          type="button"
          onClick={() => {
            playClick();
            onClose();
          }}
          style={{
            background: "transparent",
            color: pal.TEXT_DIM,
            border: `1px solid ${pal.BORDER}`,
            padding: "7px 14px",
            borderRadius: 4,
            cursor: "pointer",
            fontSize: 11,
          }}
        >
          CANCEL
        </button>
        <button
          type="button"
          onClick={() => {
            playClick();
            onSave({
              userName: userName.trim(),
              voice,
              voiceStyle,
              emotion,
              voiceTempo,
              uiSoundsEnabled: uiSounds,
              voiceOutputEnabled: voiceOutput,
              hudStyle,
            });
            onClose();
          }}
          style={{
            background: pal.PRI_GHO,
            color: pal.PRI,
            border: `1px solid ${pal.BORDER_B}`,
            padding: "7px 18px",
            borderRadius: 4,
            cursor: "pointer",
            fontSize: 11,
          }}
        >
          SAVE
        </button>
      </div>
    </div>
  );
};

export const MemoryOverlay: React.FC<{
  pal: StonicaPalette;
  facts: MemoryFact[];
  notes: SavedNote[];
  onDeleteFact: (cat: string, key: string) => void;
  onDeleteNote: (id: number) => void;
  onClose: () => void;
}> = ({ pal, facts, notes, onDeleteFact, onDeleteNote, onClose }) => (
  <div style={overlayShell(pal, 560, 500)}>
    <div style={{ color: pal.PRI, fontSize: 12, letterSpacing: "3px" }}>MEMORY & NOTES</div>
    <div style={{ overflowY: "auto", flex: 1, display: "flex", flexDirection: "column", gap: 6 }}>
      {facts.length === 0 && notes.length === 0 && (
        <div style={{ color: pal.TEXT_DIM, fontSize: 11 }}>Nothing stored yet. Ask Stonica to remember something or save a note.</div>
      )}
      {facts.map((f) => (
        <div
          key={`${f.category}:${f.key}`}
          style={{
            background: pal.PANEL2,
            border: `1px solid ${pal.BORDER}`,
            borderRadius: 4,
            padding: "7px 10px",
            display: "flex",
            alignItems: "center",
            gap: 8,
          }}
        >
          <div style={{ flex: 1, fontSize: 11, color: pal.TEXT }}>
            <b>{f.key}</b> — {f.value}
            <div style={{ color: pal.TEXT_DIM, fontSize: 9, marginTop: 2 }}>
              {f.category} · {f.updated}
            </div>
          </div>
          <button
            type="button"
            onClick={() => onDeleteFact(f.category, f.key)}
            style={{ background: "transparent", color: pal.RED, border: "none", fontSize: 15, cursor: "pointer" }}
          >
            ×
          </button>
        </div>
      ))}
      {notes.map((n) => (
        <div
          key={`note:${n.id}`}
          style={{
            background: pal.PANEL2,
            border: `1px solid ${pal.BORDER}`,
            borderRadius: 4,
            padding: "7px 10px",
            display: "flex",
            alignItems: "center",
            gap: 8,
          }}
        >
          <div style={{ flex: 1, fontSize: 11, color: pal.TEXT }}>
            <b>NOTE #{n.id}: {n.title}</b> — {n.content}
            <div style={{ color: pal.TEXT_DIM, fontSize: 9, marginTop: 2 }}>{n.updated}</div>
          </div>
          <button
            type="button"
            onClick={() => onDeleteNote(n.id)}
            style={{ background: "transparent", color: pal.RED, border: "none", fontSize: 15, cursor: "pointer" }}
          >
            ×
          </button>
        </div>
      ))}
    </div>
    <div style={{ display: "flex", justifyContent: "flex-end" }}>
      <button
        type="button"
        onClick={() => {
          playClick();
          onClose();
        }}
        style={{
          background: "transparent",
          color: pal.TEXT_DIM,
          border: `1px solid ${pal.BORDER}`,
          padding: "7px 14px",
          borderRadius: 4,
          cursor: "pointer",
          fontSize: 11,
        }}
      >
        CLOSE
      </button>
    </div>
  </div>
);

const IMPORTANT_TOOLS = new Set([
  "save_memory",
  "recall_memory",
  "brain",
  "web_search",
  "file_reader",
  "reminder",
  "business_client",
  "business_save",
  "business_draft",
  "system_status",
]);

export const ToolsOverlay: React.FC<{
  pal: StonicaPalette;
  assistantName: string;
  tools: ToolItem[];
  onClose: () => void;
}> = ({ pal, assistantName, tools, onClose }) => {
  const [search, setSearch] = useState("");
  const needle = search.trim().toLowerCase();
  const online = tools.filter((t) => t.valid).length;

  const grouped = new Map<string, ToolItem[]>();
  for (const t of tools) {
    const hay = `${t.name} ${t.description} ${t.kind} ${t.group}`.toLowerCase();
    if (needle && !hay.includes(needle)) continue;
    const arr = grouped.get(t.group) || [];
    arr.push(t);
    grouped.set(t.group, arr);
  }

  return (
    <div style={overlayShell(pal, 640, 580)}>
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
        <div style={{ color: pal.PRI, fontSize: 13, letterSpacing: "4px" }}>TOOLKIT</div>
        <div style={{ color: pal.TEXT_DIM, fontSize: 9, letterSpacing: "2px" }}>
          {online} ONLINE / {tools.length} TOTAL
        </div>
      </div>
      <div style={{ color: pal.TEXT_DIM, fontSize: 10 }}>
        Har capability jo {assistantName} web session me available hai. ● = core tool.
      </div>
      <input
        value={search}
        onChange={(e) => setSearch(e.target.value)}
        placeholder="Search tools — memory, crm, files, web…"
        style={fieldStyle(pal)}
      />
      <div style={{ overflowY: "auto", flex: 1, display: "flex", flexDirection: "column", gap: 4 }}>
        {Array.from(grouped.entries()).map(([group, rows]) => (
          <div key={group} style={{ display: "flex", flexDirection: "column", gap: 4, marginTop: 6 }}>
            <div style={{ color: pal.TEXT_DIM, fontSize: 8, letterSpacing: "3px", paddingTop: 4 }}>
              {group} · {rows.length}
            </div>
            {rows.map((tool) => {
              const important = IMPORTANT_TOOLS.has(tool.name);
              return (
                <div
                  key={tool.name}
                  style={{
                    background: pal.PANEL2,
                    border: `1px solid ${pal.BORDER}`,
                    borderRadius: 4,
                    padding: "6px 10px",
                  }}
                >
                  <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
                    <span
                      style={{
                        color: important ? pal.PRI : pal.TEXT_MED,
                        fontSize: 10,
                        letterSpacing: "1px",
                      }}
                    >
                      {(important ? "● " : "") + tool.name.toUpperCase()}
                    </span>
                    <span style={{ color: tool.valid ? pal.GREEN : pal.TEXT_DIM, fontSize: 8, letterSpacing: "1px" }}>
                      {tool.valid ? "ACTIVE" : "DESKTOP ONLY"}
                    </span>
                  </div>
                  <div style={{ color: pal.TEXT_DIM, fontSize: 9, marginTop: 2 }}>{tool.description}</div>
                </div>
              );
            })}
          </div>
        ))}
      </div>
      <div style={{ display: "flex", justifyContent: "flex-end" }}>
        <button
          type="button"
          onClick={() => {
            playClick();
            onClose();
          }}
          style={{
            background: "transparent",
            color: pal.TEXT_DIM,
            border: `1px solid ${pal.BORDER}`,
            padding: "7px 14px",
            borderRadius: 4,
            cursor: "pointer",
            fontSize: 11,
          }}
        >
          CLOSE
        </button>
      </div>
    </div>
  );
};

export const CrmOverlay: React.FC<{
  pal: StonicaPalette;
  crm: CrmData;
  onClose: () => void;
}> = ({ pal, crm, onClose }) => (
  <div style={overlayShell(pal, 640, 540)}>
    <div style={{ color: pal.PRI, fontSize: 12, letterSpacing: "3px" }}>BUSINESS CRM</div>
    <div style={{ overflowY: "auto", flex: 1, display: "flex", flexDirection: "column", gap: 8 }}>
      {crm.clients.length === 0 && crm.followups.length === 0 && crm.drafts.length === 0 ? (
        <div style={{ color: pal.TEXT_DIM, fontSize: 11 }}>
          No CRM records yet. Tell Stonica: "Ali ko client add karo" or "Awais ko 25000 PKR ka quote save karo".
        </div>
      ) : (
        <>
          {crm.clients.length > 0 && (
            <div>
              <div style={{ color: pal.TEXT_DIM, fontSize: 9, letterSpacing: "2px", marginBottom: 4 }}>CLIENTS</div>
              {crm.clients.map((c) => (
                <div
                  key={c.id}
                  style={{
                    background: pal.PANEL2,
                    border: `1px solid ${pal.BORDER}`,
                    borderRadius: 4,
                    padding: "6px 10px",
                    marginBottom: 4,
                    fontSize: 11,
                  }}
                >
                  <b>{c.name}</b> {c.company && `(${c.company})`} {c.tags && <span style={{ color: pal.PRI }}>[{c.tags}]</span>}
                  {(c.phone || c.email) && (
                    <div style={{ color: pal.TEXT_DIM, fontSize: 9 }}>
                      {[c.phone, c.email].filter(Boolean).join(" · ")}
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}
          {crm.followups.length > 0 && (
            <div>
              <div style={{ color: pal.TEXT_DIM, fontSize: 9, letterSpacing: "2px", marginBottom: 4 }}>FOLLOW-UPS</div>
              {crm.followups.map((f) => (
                <div
                  key={f.id}
                  style={{
                    background: pal.PANEL2,
                    border: `1px solid ${pal.BORDER}`,
                    borderRadius: 4,
                    padding: "6px 10px",
                    marginBottom: 4,
                    fontSize: 11,
                  }}
                >
                  #{f.id} <b>{f.clientName}</b>: {f.what} — <span style={{ color: pal.TEXT_DIM }}>due {f.due || "anytime"}</span>{" "}
                  <span style={{ color: f.done ? pal.GREEN : pal.PRI }}>[{f.done ? "DONE" : "OPEN"}]</span>
                </div>
              ))}
            </div>
          )}
          {crm.drafts.length > 0 && (
            <div>
              <div style={{ color: pal.TEXT_DIM, fontSize: 9, letterSpacing: "2px", marginBottom: 4 }}>DRAFTS</div>
              {crm.drafts.map((d) => (
                <div
                  key={d.id}
                  style={{
                    background: pal.PANEL2,
                    border: `1px solid ${pal.BORDER}`,
                    borderRadius: 4,
                    padding: "6px 10px",
                    marginBottom: 4,
                    fontSize: 11,
                  }}
                >
                  #{d.id} → <b>{d.chat}</b> <span style={{ color: d.status === "sent" ? pal.GREEN : pal.ACC }}>[{d.status.toUpperCase()}]</span>
                  <div style={{ color: pal.TEXT_DIM, fontSize: 10, marginTop: 2 }}>{d.body}</div>
                </div>
              ))}
            </div>
          )}
        </>
      )}
    </div>
    <div style={{ display: "flex", justifyContent: "flex-end" }}>
      <button
        type="button"
        onClick={() => {
          playClick();
          onClose();
        }}
        style={{
          background: "transparent",
          color: pal.TEXT_DIM,
          border: `1px solid ${pal.BORDER}`,
          padding: "7px 14px",
          borderRadius: 4,
          cursor: "pointer",
          fontSize: 11,
        }}
      >
        CLOSE
      </button>
    </div>
  </div>
);

export const ConfirmBanner: React.FC<{
  pal: StonicaPalette;
  title: string;
  detail: string;
  onAnswer: (accepted: boolean) => void;
}> = ({ pal, title, detail, onAnswer }) => (
  <div
    style={{
      position: "fixed",
      bottom: 66,
      left: "50%",
      transform: "translateX(-50%)",
      width: "min(440px, 92vw)",
      background: pal.PANEL,
      border: `1px solid ${pal.BORDER_B}`,
      borderRadius: 8,
      boxShadow: "0 10px 30px rgba(0, 0, 0, 0.75)",
      padding: "16px 20px",
      zIndex: 70,
      display: "flex",
      flexDirection: "column",
      gap: 8,
    }}
  >
    <div style={{ color: pal.PRI, fontSize: 11, letterSpacing: "2px" }}>{title.toUpperCase()}</div>
    <div style={{ color: pal.TEXT, fontSize: 11, lineHeight: 1.45, whiteSpace: "pre-wrap" }}>{detail}</div>
    <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 4 }}>
      <button
        type="button"
        onClick={() => {
          playClick();
          onAnswer(false);
        }}
        style={{
          background: "transparent",
          color: pal.TEXT_DIM,
          border: `1px solid ${pal.BORDER}`,
          padding: "7px 14px",
          borderRadius: 3,
          cursor: "pointer",
          fontSize: 10,
          letterSpacing: "1px",
        }}
      >
        CANCEL
      </button>
      <button
        type="button"
        onClick={() => {
          playClick();
          onAnswer(true);
        }}
        style={{
          background: pal.PRI_GHO,
          color: pal.PRI,
          border: `1px solid ${pal.BORDER_B}`,
          padding: "7px 14px",
          borderRadius: 3,
          cursor: "pointer",
          fontSize: 10,
          letterSpacing: "1px",
        }}
      >
        CONFIRM
      </button>
    </div>
  </div>
);
