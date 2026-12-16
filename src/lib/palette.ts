export interface StonicaPalette {
  BG: string;
  PANEL: string;
  PANEL2: string;
  BORDER: string;
  BORDER_B: string;
  BORDER_A: string;
  PRI: string;
  PRI_DIM: string;
  PRI_GHO: string;
  ACC: string;
  ACC2: string;
  GREEN: string;
  GREEN_D: string;
  RED: string;
  TEXT: string;
  TEXT_DIM: string;
  TEXT_MED: string;
  WHITE: string;
  DARK: string;
  BAR_BG: string;
}

export const PALETTE_DEFAULTS: StonicaPalette = {
  BG: "#070503",
  PANEL: "#120d07",
  PANEL2: "#181109",
  BORDER: "#362714",
  BORDER_B: "#5c4220",
  BORDER_A: "#453117",
  PRI: "#e5b654",
  PRI_DIM: "#7a5d1d",
  PRI_GHO: "#221a0b",
  ACC: "#d4642a",
  ACC2: "#f5dfa0",
  GREEN: "#62d695",
  GREEN_D: "#2e9458",
  RED: "#e65a4e",
  TEXT: "#f0e4c2",
  TEXT_DIM: "#8d7b52",
  TEXT_MED: "#c7b478",
  WHITE: "#faf2da",
  DARK: "#0c0803",
  BAR_BG: "#150f05",
};

const HUE_LINKED: Array<keyof StonicaPalette> = [
  "BG",
  "PANEL",
  "PANEL2",
  "BORDER",
  "BORDER_B",
  "BORDER_A",
  "PRI",
  "PRI_DIM",
  "PRI_GHO",
  "TEXT",
  "TEXT_DIM",
  "TEXT_MED",
  "WHITE",
  "DARK",
  "BAR_BG",
];

export const UI_THEMES = [
  { name: "EMBER", accent: "#e5b654" },
  { name: "CYAN", accent: "#3fd8f0" },
  { name: "COBALT", accent: "#4fa3e3" },
  { name: "VIOLET", accent: "#9a6cf5" },
  { name: "MINT", accent: "#57c98f" },
  { name: "GHOST", accent: "#a6a6a6" },
] as const;

function rgbToHsv(r: number, g: number, b: number): [number, number, number] {
  const max = Math.max(r, g, b);
  const min = Math.min(r, g, b);
  const d = max - min;
  let h = 0;
  if (d !== 0) {
    if (max === r) h = ((g - b) / d) % 6;
    else if (max === g) h = (b - r) / d + 2;
    else h = (r - g) / d + 4;
    h /= 6;
    if (h < 0) h += 1;
  }
  const s = max === 0 ? 0 : d / max;
  return [h, s, max];
}

function hsvToRgb(h: number, s: number, v: number): [number, number, number] {
  const i = Math.floor(h * 6);
  const f = h * 6 - i;
  const p = v * (1 - s);
  const q = v * (1 - f * s);
  const t = v * (1 - (1 - f) * s);
  switch (i % 6) {
    case 0:
      return [v, t, p];
    case 1:
      return [q, v, p];
    case 2:
      return [p, v, t];
    case 3:
      return [p, q, v];
    case 4:
      return [t, p, v];
    default:
      return [v, p, q];
  }
}

function parseHexHsv(hex: string): [number, number, number] {
  const r = parseInt(hex.slice(1, 3), 16) / 255;
  const g = parseInt(hex.slice(3, 5), 16) / 255;
  const b = parseInt(hex.slice(5, 7), 16) / 255;
  return rgbToHsv(r, g, b);
}

export function derivePalette(accentHex: string): StonicaPalette {
  const clean = (accentHex || "").trim().toLowerCase();
  if (!/^#[0-9a-f]{6}$/.test(clean)) {
    return { ...PALETTE_DEFAULTS };
  }
  const baseH = parseHexHsv(PALETTE_DEFAULTS.PRI)[0];
  const [accH, accS] = parseHexHsv(clean);
  const dh = accH - baseH;
  const grey = accS < 0.08;

  const out: StonicaPalette = { ...PALETTE_DEFAULTS };
  for (const key of HUE_LINKED) {
    const [h, s0, v] = parseHexHsv(PALETTE_DEFAULTS[key]);
    const s = grey ? s0 * 0.15 : s0;
    const [r, g, b] = hsvToRgb(((h + dh) % 1 + 1) % 1, s, v);
    const toHex = (n: number) =>
      Math.max(0, Math.min(255, Math.round(n * 255)))
        .toString(16)
        .padStart(2, "0");
    out[key] = `#${toHex(r)}${toHex(g)}${toHex(b)}`;
  }
  return out;
}

export function applyCssPalette(palette: StonicaPalette): void {
  const root = document.documentElement;
  root.style.setProperty("--bg", palette.BG);
  root.style.setProperty("--panel", palette.PANEL);
  root.style.setProperty("--panel2", palette.PANEL2);
  root.style.setProperty("--border", palette.BORDER);
  root.style.setProperty("--border-b", palette.BORDER_B);
  root.style.setProperty("--border-a", palette.BORDER_A);
  root.style.setProperty("--pri", palette.PRI);
  root.style.setProperty("--pri-dim", palette.PRI_DIM);
  root.style.setProperty("--pri-gho", palette.PRI_GHO);
  root.style.setProperty("--acc", palette.ACC);
  root.style.setProperty("--acc2", palette.ACC2);
  root.style.setProperty("--green", palette.GREEN);
  root.style.setProperty("--green-d", palette.GREEN_D);
  root.style.setProperty("--red", palette.RED);
  root.style.setProperty("--text", palette.TEXT);
  root.style.setProperty("--text-dim", palette.TEXT_DIM);
  root.style.setProperty("--text-med", palette.TEXT_MED);
  root.style.setProperty("--white", palette.WHITE);
  root.style.setProperty("--dark", palette.DARK);
  root.style.setProperty("--bar-bg", palette.BAR_BG);
}

export function rgba(hex: string, alpha255: number): string {
  const clean = (hex || "#e5b654").replace("#", "");
  const r = parseInt(clean.slice(0, 2), 16) || 0;
  const g = parseInt(clean.slice(2, 4), 16) || 0;
  const b = parseInt(clean.slice(4, 6), 16) || 0;
  const a = Math.max(0, Math.min(1, alpha255 / 255));
  return `rgba(${r}, ${g}, ${b}, ${a.toFixed(3)})`;
}

export function mixHex(a: string, b: string, t: number): string {
  const ca = a.replace("#", "");
  const cb = b.replace("#", "");
  const ar = parseInt(ca.slice(0, 2), 16);
  const ag = parseInt(ca.slice(2, 4), 16);
  const ab = parseInt(ca.slice(4, 6), 16);
  const br = parseInt(cb.slice(0, 2), 16);
  const bg = parseInt(cb.slice(2, 4), 16);
  const bb = parseInt(cb.slice(4, 6), 16);
  const toHex = (n: number) => Math.round(n).toString(16).padStart(2, "0");
  return `#${toHex(ar * (1 - t) + br * t)}${toHex(ag * (1 - t) + bg * t)}${toHex(ab * (1 - t) + bb * t)}`;
}
