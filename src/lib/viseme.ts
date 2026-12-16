// Ported from core/viseme.py: Text -> mouth shape, fused with real-time audio energy.

const VISEMES: Record<string, [number, number, number]> = {
  REST: [0.0, 0.0, 0.0],
  AA: [0.92, -0.05, 0.0],
  E: [0.52, 0.42, 0.0],
  I: [0.2, 0.62, 0.0],
  O: [0.55, -0.52, 0.0],
  U: [0.26, -0.74, 0.0],
  MBP: [0.0, 0.0, 1.0],
  FV: [0.1, 0.22, 0.55],
  S: [0.16, 0.42, 0.0],
  L: [0.36, 0.18, 0.0],
  TD: [0.28, 0.12, 0.0],
  K: [0.3, -0.04, 0.0],
  R: [0.28, -0.16, 0.0],
};

const DURATION_WEIGHTS: Record<string, number> = {
  REST: 1.0,
  AA: 1.15,
  E: 1.05,
  I: 1.0,
  O: 1.1,
  U: 1.05,
  MBP: 0.5,
  FV: 0.8,
  S: 0.9,
  L: 0.65,
  TD: 0.5,
  K: 0.55,
  R: 0.55,
};

const LETTER_VISEMES: Record<string, string> = {
  a: "AA",
  e: "E",
  i: "I",
  y: "I",
  o: "O",
  u: "U",
  w: "U",
  b: "MBP",
  p: "MBP",
  m: "MBP",
  f: "FV",
  v: "FV",
  s: "S",
  z: "S",
  c: "S",
  j: "S",
  x: "S",
  l: "L",
  t: "TD",
  d: "TD",
  n: "TD",
  k: "K",
  g: "K",
  h: "K",
  q: "K",
  r: "R",
};

const DIGRAPH: Record<string, string> = {
  sh: "S",
  ch: "S",
  ts: "S",
  th: "TD",
  ck: "K",
  ng: "K",
  gh: "K",
  ph: "FV",
  oo: "U",
  ou: "O",
  ow: "O",
  wh: "U",
  ee: "I",
  ea: "I",
  ie: "I",
  qu: "K",
};

export function textToVisemes(text: string): Array<[string, number]> {
  const lowered = (text || "").toLowerCase();
  const out: Array<[string, number]> = [];
  let i = 0;
  while (i < lowered.length) {
    const ch = lowered[i];
    if (".,;:!?…\n".includes(ch)) {
      out.push(["REST", 1.4]);
      i += 1;
      continue;
    }
    if (/\s/.test(ch)) {
      if (out.length && out[out.length - 1][0] !== "REST") {
        out.push([out[out.length - 1][0], 0.35]);
      }
      i += 1;
      continue;
    }
    const two = lowered.slice(i, i + 2);
    let shape: string | undefined;
    if (two.length === 2 && DIGRAPH[two]) {
      shape = DIGRAPH[two];
      i += 2;
    } else {
      i += 1;
      shape = LETTER_VISEMES[ch];
    }
    if (!shape) continue;
    if (out.length && out[out.length - 1][0] === shape) continue;
    out.push([shape, DURATION_WEIGHTS[shape] ?? 1.0]);
  }
  return out;
}

export class VisemeStream {
  private queue: Array<[string, number]> = [];
  private current: [string, number] = ["REST", 1.0];
  private carry = 0;

  reset(): void {
    this.queue = [];
    this.current = ["REST", 1.0];
    this.carry = 0;
  }

  feedText(text: string): void {
    for (const item of textToVisemes(text)) {
      this.queue.push(item);
    }
    if (this.queue.length > 600) {
      this.queue = this.queue.slice(-600);
    }
  }

  sample(dt: number, audioLevel: number): { openness: number; width: number } {
    if (audioLevel <= 0.015) {
      return { openness: 0, width: 0 };
    }
    const backlog = Math.min(1, this.queue.length / 45);
    const stepSeconds = 0.105 - (0.105 - 0.045) * backlog;
    this.carry += dt / Math.max(0.001, stepSeconds * this.current[1]);
    while (this.carry >= 1 && this.queue.length > 0) {
      this.current = this.queue.shift()!;
      this.carry -= 1;
    }
    if (this.carry >= 1) this.carry = 1;

    const [textOpen, textWide, closure] = VISEMES[this.current[0]] ?? VISEMES.REST;
    let openness: number;
    let width: number;
    if (this.queue.length > 0 || this.current[0] !== "REST") {
      openness = 0.72 * textOpen + 0.28 * Math.min(1, audioLevel * 1.15);
      width = 0.78 * textWide;
    } else {
      openness = Math.min(1, audioLevel * 1.15);
      width = 0;
    }
    openness *= 1 - closure;
    return {
      openness: Math.max(0, Math.min(1, openness)),
      width: Math.max(-1, Math.min(1, width)),
    };
  }
}
