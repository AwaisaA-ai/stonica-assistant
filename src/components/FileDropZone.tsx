import React, { useRef, useState } from "react";
import { rgba, type StonicaPalette } from "../lib/palette";
import { playClick, playHover } from "../lib/sounds";

interface FileDropZoneProps {
  palette: StonicaPalette;
  reading: boolean;
  filename: string;
  error: string;
  onFileSelected: (file: File) => void;
  onClear: () => void;
}

export const FileDropZone: React.FC<FileDropZoneProps> = ({
  palette,
  reading,
  filename,
  error,
  onFileSelected,
  onClear,
}) => {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [dragHover, setDragHover] = useState(false);

  const accent = error ? palette.RED : reading && filename ? palette.PRI : filename ? palette.GREEN : palette.PRI;
  const title =
    filename && reading
      ? "READING FILE…"
      : error
      ? "READ FAILED"
      : filename
      ? "FILE READY"
      : "DROP FILE HERE";

  return (
    <div
      onDragOver={(e) => {
        e.preventDefault();
        setDragHover(true);
      }}
      onDragLeave={() => setDragHover(false)}
      onDrop={(e) => {
        e.preventDefault();
        setDragHover(false);
        const file = e.dataTransfer.files?.[0];
        if (file) onFileSelected(file);
      }}
      onClick={() => {
        playClick();
        inputRef.current?.click();
      }}
      onMouseEnter={() => playHover()}
      title={filename ? `${filename}\nClick to replace, or × to remove` : "Drop any file here, or click to browse"}
      style={{
        position: "relative",
        minHeight: 118,
        borderRadius: 7,
        cursor: "pointer",
        background: `radial-gradient(circle at center, ${rgba(accent, dragHover ? 62 : 16)}, ${
          dragHover ? palette.PANEL2 : palette.PANEL
        })`,
        display: "flex",
        flexDirection: "column",
        alignItems: "center",
        justifyContent: "center",
        padding: "12px 10px",
        overflow: "hidden",
      }}
    >
      <input
        ref={inputRef}
        type="file"
        style={{ display: "none" }}
        accept=".txt,.md,.py,.js,.ts,.tsx,.jsx,.json,.csv,.html,.css,.pdf,.png,.jpg,.jpeg,.webp,.log,.xml,.yaml,.yml"
        onChange={(e) => {
          const file = e.target.files?.[0];
          if (file) onFileSelected(file);
          e.target.value = "";
        }}
      />

      {/* Animated marching dashed border + HUD corner brackets */}
      <svg
        width="100%"
        height="100%"
        style={{ position: "absolute", inset: 0, pointerEvents: "none" }}
      >
        <rect
          x="1.5"
          y="1.5"
          width="calc(100% - 3px)"
          height="calc(100% - 3px)"
          rx="7"
          ry="7"
          fill="none"
          stroke={rgba(accent, dragHover ? 245 : 175)}
          strokeWidth={dragHover ? 1.9 : 1.5}
          strokeDasharray="3 3"
          strokeLinecap="round"
          className="dash-march"
        />
      </svg>

      {/* Corner brackets */}
      <span style={{ position: "absolute", top: 5, left: 5, width: 9, height: 9, borderTop: `1.6px solid ${rgba(accent, 220)}`, borderLeft: `1.6px solid ${rgba(accent, 220)}`, pointerEvents: "none" }} />
      <span style={{ position: "absolute", top: 5, right: 5, width: 9, height: 9, borderTop: `1.6px solid ${rgba(accent, 220)}`, borderRight: `1.6px solid ${rgba(accent, 220)}`, pointerEvents: "none" }} />
      <span style={{ position: "absolute", bottom: 5, left: 5, width: 9, height: 9, borderBottom: `1.6px solid ${rgba(accent, 220)}`, borderLeft: `1.6px solid ${rgba(accent, 220)}`, pointerEvents: "none" }} />
      <span style={{ position: "absolute", bottom: 5, right: 5, width: 9, height: 9, borderBottom: `1.6px solid ${rgba(accent, 220)}`, borderRight: `1.6px solid ${rgba(accent, 220)}`, pointerEvents: "none" }} />

      {filename && (
        <button
          type="button"
          title="Remove this file"
          onClick={(e) => {
            e.stopPropagation();
            playClick();
            onClear();
          }}
          style={{
            position: "absolute",
            top: 7,
            right: 7,
            width: 20,
            height: 20,
            borderRadius: "50%",
            background: palette.PANEL2,
            color: palette.TEXT_MED,
            border: `1px solid ${palette.BORDER_B}`,
            fontSize: 13,
            lineHeight: "16px",
            padding: 0,
            cursor: "pointer",
            zIndex: 2,
          }}
        >
          ×
        </button>
      )}

      {/* Glyph */}
      <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke={accent} strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
        {error ? (
          <>
            <line x1="6" y1="6" x2="18" y2="18" />
            <line x1="18" y1="6" x2="6" y2="18" />
          </>
        ) : filename ? (
          <polyline points="5 12 10 17 19 7" />
        ) : (
          <>
            <line x1="12" y1="15" x2="12" y2="4" />
            <polyline points="7.5 8.5 12 4 16.5 8.5" />
            <path d="M4 16v3h16v-3" />
          </>
        )}
      </svg>

      <div
        style={{
          marginTop: 6,
          fontSize: 10,
          fontWeight: 600,
          letterSpacing: "1.6px",
          color: accent,
          textAlign: "center",
        }}
      >
        {title}
      </div>
      <div
        style={{
          marginTop: 3,
          fontSize: 9,
          color: filename ? palette.TEXT_MED : palette.TEXT_DIM,
          maxWidth: "100%",
          overflow: "hidden",
          textOverflow: "ellipsis",
          whiteSpace: "nowrap",
          textAlign: "center",
        }}
      >
        {filename || "or click to browse"}
      </div>
      <div
        style={{
          marginTop: 5,
          fontSize: 8,
          letterSpacing: "0.7px",
          color: rgba(palette.TEXT_DIM, 180),
          textAlign: "center",
          lineHeight: 1.35,
        }}
      >
        {filename ? "click to replace · × to remove" : "TXT · PDF · CODE · CSV\nPNG · JPEG · JSON"}
      </div>
    </div>
  );
};
