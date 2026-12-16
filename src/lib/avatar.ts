// Ported from core/avatar_mesh.py and core/avatar.py
import { rgba, type StonicaPalette } from "./palette";

type Vec3 = [number, number, number];

interface HeadMesh {
  verts: Vec3[];
  edges: Array<[number, number]>;
  landmarks: {
    left_eye: number;
    right_eye: number;
    nose: number;
    mouth: number;
    chin: number;
    brow_l: number;
    brow_r: number;
  };
}

function buildHeadMesh(): HeadMesh {
  const rings = 18;
  const segments = 28;
  const verts: Vec3[] = [];
  const faces: Array<[number, number, number]> = [];

  for (let i = 0; i <= rings; i++) {
    const phi = (i / rings) * Math.PI;
    for (let j = 0; j < segments; j++) {
      const theta = (j / segments) * 2 * Math.PI;
      const x = Math.sin(phi) * Math.cos(theta) * 0.8;
      const y = Math.cos(phi) * 1.0;
      const z = Math.sin(phi) * Math.sin(theta) * 0.86;
      verts.push([x, y, z]);
    }
  }
  for (let i = 0; i < rings; i++) {
    for (let j = 0; j < segments; j++) {
      const a = i * segments + j;
      const b = i * segments + ((j + 1) % segments);
      const c = (i + 1) * segments + j;
      const d = (i + 1) * segments + ((j + 1) % segments);
      faces.push([a, c, b], [b, c, d]);
    }
  }

  // Shape jaw
  for (let i = 0; i < verts.length; i++) {
    const [x, y, z] = verts[i];
    if (y < 0) {
      const t = Math.min(1, -y);
      const taper = 1 - 0.42 * Math.pow(t, 1.6);
      verts[i][0] = x * taper;
      verts[i][2] = z * (1 - 0.22 * t) - 0.06 * Math.pow(t, 3);
      if (z < 0) verts[i][2] *= 0.92;
    } else {
      verts[i][1] = y * (1 - 0.06 * Math.pow(y, 2));
    }
  }

  // Add neck
  const nRings = 6;
  const nSegs = 20;
  const start = verts.length;
  for (let i = 0; i <= nRings; i++) {
    const v = i / nRings;
    const y = -0.92 - v * 0.55;
    const radius = 0.3 - 0.04 * v;
    for (let j = 0; j < nSegs; j++) {
      const theta = (j / nSegs) * 2 * Math.PI;
      verts.push([Math.cos(theta) * radius, y, Math.sin(theta) * radius * 0.9]);
    }
  }
  for (let i = 0; i < nRings; i++) {
    for (let j = 0; j < nSegs; j++) {
      const a = start + i * nSegs + j;
      const b = start + i * nSegs + ((j + 1) % nSegs);
      const c = start + (i + 1) * nSegs + j;
      const d = start + (i + 1) * nSegs + ((j + 1) % nSegs);
      faces.push([a, c, b], [b, c, d]);
    }
  }

  const edgeSet = new Set<string>();
  const edges: Array<[number, number]> = [];
  for (const [a, b, c] of faces) {
    for (const [u, v] of [
      [a, b],
      [b, c],
      [c, a],
    ]) {
      const lo = Math.min(u, v);
      const hi = Math.max(u, v);
      const key = `${lo}:${hi}`;
      if (!edgeSet.has(key)) {
        edgeSet.add(key);
        edges.push([lo, hi]);
      }
    }
  }

  const nearest = (target: Vec3) => {
    let best = 0;
    let bestDist = Infinity;
    for (let i = 0; i < verts.length; i++) {
      const dx = verts[i][0] - target[0];
      const dy = verts[i][1] - target[1];
      const dz = verts[i][2] - target[2];
      const d = dx * dx + dy * dy + dz * dz;
      if (d < bestDist) {
        bestDist = d;
        best = i;
      }
    }
    return best;
  };

  return {
    verts,
    edges,
    landmarks: {
      left_eye: nearest([-0.27, 0.12, 0.78]),
      right_eye: nearest([0.27, 0.12, 0.78]),
      nose: nearest([0.0, -0.05, 0.92]),
      mouth: nearest([0.0, -0.38, 0.76]),
      chin: nearest([0.0, -0.92, 0.4]),
      brow_l: nearest([-0.27, 0.28, 0.75]),
      brow_r: nearest([0.27, 0.28, 0.75]),
    },
  };
}

let cachedMesh: HeadMesh | null = null;
function getMesh(): HeadMesh {
  if (!cachedMesh) cachedMesh = buildHeadMesh();
  return cachedMesh;
}

function rate(dt: number, tau: number): number {
  return 1 - Math.exp(-Math.max(0, dt) / Math.max(1e-4, tau));
}

export class HoloAvatar {
  private mesh = getMesh();
  private t = 0;
  private yaw = 0;
  private pitch = 0;
  private roll = 0;
  private energy = 0;
  private mouthOpen = 0;
  private mouthWide = 0;
  private blink = 0;
  private nextBlink = 2.0;
  private brow = 0;
  private gaze: [number, number] = [0, 0];
  private gazeTarget: [number, number] = [0, 0];
  private glanceUntil = 0;
  private fixation = 0;
  private swayPhase = Math.random() * Math.PI * 2;

  glance(dx: number, dy: number, hold = 1.1): void {
    this.gazeTarget = [Math.max(-1, Math.min(1, dx)), Math.max(-1, Math.min(1, dy))];
    this.glanceUntil = this.t + hold;
  }

  step(
    dtRaw: number,
    state: string,
    level: number,
    speaking: boolean,
    mouthOpenVal?: number,
    mouthWideVal?: number
  ): void {
    const dt = Math.max(0, Math.min(0.1, dtRaw));
    this.t += dt;
    this.energy += (Math.max(0, Math.min(1, level)) - this.energy) * rate(dt, 0.12);

    const targetOpen = mouthOpenVal !== undefined ? mouthOpenVal : speaking ? level * 0.85 : 0;
    const targetWide = mouthWideVal !== undefined ? mouthWideVal : 0;
    this.mouthOpen += (targetOpen - this.mouthOpen) * rate(dt, 0.045);
    this.mouthWide += (targetWide - this.mouthWide) * rate(dt, 0.06);

    this.nextBlink -= dt;
    if (this.nextBlink <= 0 && this.blink <= 0) {
      this.nextBlink = 2.2 + Math.random() * 3.8;
    }
    if (this.nextBlink <= 0) {
      this.blink += dt * 9;
      if (this.blink >= 1) {
        this.blink = 1;
        this.nextBlink = 0.05 + Math.random() * 0.07;
      }
    } else if (this.blink > 0) {
      this.blink = Math.max(0, this.blink - dt * 6);
    }

    const asleep = state === "SLEEPING";
    const thinking = state === "THINKING";
    const listening = state === "LISTENING";

    if (this.t > this.glanceUntil) {
      if (thinking) this.gazeTarget = [-0.55, -0.35];
      else if (listening) this.gazeTarget = [0, 0];
      else if (asleep) this.gazeTarget = [0, 0.55];
      else {
        this.fixation -= dt;
        if (this.fixation <= 0) {
          this.fixation = 0.6 + Math.random() * 1.4;
          this.gazeTarget = [(Math.random() - 0.5) * 0.5, (Math.random() - 0.5) * 0.36];
        }
      }
    }
    this.gaze[0] += (this.gazeTarget[0] - this.gaze[0]) * rate(dt, 0.1);
    this.gaze[1] += (this.gazeTarget[1] - this.gaze[1]) * rate(dt, 0.1);

    const browTarget = thinking ? 0.55 : listening ? 0.15 : 0;
    this.brow += (browTarget - this.brow) * rate(dt, 0.18);

    const sway = Math.sin(this.t * 0.55 + this.swayPhase);
    this.yaw = sway * 0.055 + this.gaze[0] * 0.1;
    this.pitch =
      Math.sin(this.t * 0.42 + this.swayPhase) * 0.028 +
      (speaking ? Math.sin(this.t * 7) * 0.012 * this.energy : 0);
    this.roll = Math.sin(this.t * 0.31) * 0.02;

    if (asleep) this.blink = Math.max(this.blink, 0.86);
  }

  paint(ctx: CanvasRenderingContext2D, w: number, h: number, palette: StonicaPalette): void {
    if (w < 20 || h < 20) return;
    ctx.save();
    const scale = Math.min(w, h) * 0.41;
    const cx = w * 0.5;
    const cy = h * 0.52;

    const grad = ctx.createRadialGradient(cx, cy, 0, cx, cy, scale * 1.35);
    grad.addColorStop(0, rgba(palette.PRI, 34 + Math.round(26 * this.energy)));
    grad.addColorStop(0.55, rgba(palette.PRI, 10));
    grad.addColorStop(1, rgba(palette.PRI, 0));
    ctx.fillStyle = grad;
    ctx.beginPath();
    ctx.ellipse(cx, cy, scale * 1.35, scale * 1.45, 0, 0, Math.PI * 2);
    ctx.fill();

    const cy_ = Math.cos(this.yaw);
    const sy_ = Math.sin(this.yaw);
    const cp = Math.cos(this.pitch);
    const sp = Math.sin(this.pitch);
    const cr = Math.cos(this.roll);
    const sr = Math.sin(this.roll);

    const projected: Array<[number, number, number]> = this.mesh.verts.map(([x, y, z]) => {
      const x1 = x * cy_ + z * sy_;
      const z1 = -x * sy_ + z * cy_;
      const y2 = y * cp - z1 * sp;
      const z2 = y * sp + z1 * cp;
      const x3 = x1 * cr - y2 * sr;
      const y3 = x1 * sr + y2 * cr;
      const depth = 1 / (1 + z2 * 0.3);
      return [cx + x3 * scale * depth, cy - y3 * scale * depth, z2];
    });

    ctx.lineWidth = 1;
    for (const [a, b] of this.mesh.edges) {
      const [xa, ya, za] = projected[a];
      const [xb, yb, zb] = projected[b];
      const depth = (za + zb) * 0.5;
      const alpha = 150 - depth * 70;
      if (alpha < 10) continue;
      ctx.strokeStyle = rgba(palette.PRI, alpha * 0.55);
      ctx.beginPath();
      ctx.moveTo(xa, ya);
      ctx.lineTo(xb, yb);
      ctx.stroke();
    }

    // Scanlines
    ctx.strokeStyle = rgba(palette.ACC2, 16);
    for (let y = cy - scale * 1.02; y < cy + scale * 1.08; y += 9) {
      const sq = 1 - Math.pow((y - cy) / (scale * 1.05), 2);
      const half = scale * 0.72 * Math.sqrt(Math.max(0, sq));
      if (half > 2) {
        ctx.beginPath();
        ctx.moveTo(cx - half, y);
        ctx.lineTo(cx + half, y);
        ctx.stroke();
      }
    }

    const lm = this.mesh.landmarks;
    const [lx, ly] = projected[lm.left_eye];
    const [rx, ry] = projected[lm.right_eye];
    const [nx, ny] = projected[lm.nose];
    const [mx, my] = projected[lm.mouth];
    const [blx, bly] = projected[lm.brow_l];
    const [brx, bry] = projected[lm.brow_r];
    const [chinX, chinY] = projected[lm.chin];

    // Eyes
    const eyeW = scale * 0.2;
    const eyeH = scale * 0.105 * (1 - 0.92 * this.blink);
    for (const [ex, ey] of [
      [lx, ly],
      [rx, ry],
    ]) {
      if (eyeH > 1) {
        ctx.strokeStyle = rgba(palette.ACC2, 210);
        ctx.fillStyle = rgba(palette.PRI, 60);
        ctx.lineWidth = 1.4;
        ctx.beginPath();
        ctx.ellipse(ex, ey, eyeW * 0.5, eyeH * 0.5, 0, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();

        const px = ex + this.gaze[0] * eyeW * 0.14;
        const py = ey - this.gaze[1] * eyeH * 0.18;
        ctx.fillStyle = rgba(palette.ACC2, 220);
        ctx.beginPath();
        ctx.ellipse(px, py, eyeW * 0.13, eyeH * 0.22, 0, 0, Math.PI * 2);
        ctx.fill();
      } else {
        ctx.strokeStyle = rgba(palette.ACC2, 170);
        ctx.lineWidth = 1.2;
        ctx.beginPath();
        ctx.moveTo(ex - eyeW * 0.5, ey);
        ctx.lineTo(ex + eyeW * 0.5, ey);
        ctx.stroke();
      }
    }

    // Brows
    const lift = scale * (0.02 + 0.035 * this.brow);
    ctx.strokeStyle = rgba(palette.PRI, 170);
    ctx.lineWidth = 1.6;
    ctx.lineCap = "round";
    for (const [ex, ey] of [
      [blx, bly],
      [brx, bry],
    ]) {
      ctx.beginPath();
      ctx.moveTo(ex - eyeW * 0.52, ey + lift * 0.4);
      ctx.quadraticCurveTo(ex, ey - lift, ex + eyeW * 0.52, ey + lift * 0.25);
      ctx.stroke();
    }

    // Nose
    ctx.strokeStyle = rgba(palette.PRI, 110);
    ctx.lineWidth = 1.2;
    ctx.beginPath();
    ctx.moveTo(nx, ny - scale * 0.1);
    ctx.lineTo(nx, ny + scale * 0.05);
    ctx.moveTo(nx - scale * 0.035, ny + scale * 0.055);
    ctx.lineTo(nx + scale * 0.035, ny + scale * 0.055);
    ctx.stroke();

    // Mouth
    let mouthW = scale * (0.17 + 0.055 * Math.max(0, this.mouthWide));
    if (this.mouthWide < 0) mouthW *= 1 + 0.22 * this.mouthWide;
    const mouthH = scale * (0.012 + 0.075 * this.mouthOpen);
    ctx.strokeStyle = rgba(palette.ACC2, 200);
    ctx.fillStyle = rgba(palette.PRI, 40 + Math.round(80 * this.mouthOpen));
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.moveTo(mx - mouthW, my);
    ctx.quadraticCurveTo(mx, my - mouthH * 0.55, mx + mouthW, my);
    ctx.quadraticCurveTo(mx, my + mouthH, mx - mouthW, my);
    ctx.fill();
    ctx.stroke();

    // Jaw lines
    ctx.strokeStyle = rgba(palette.PRI, 60);
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(lx, ly + scale * 0.16);
    ctx.lineTo(chinX, chinY);
    ctx.moveTo(rx, ry + scale * 0.16);
    ctx.lineTo(chinX, chinY);
    ctx.stroke();

    ctx.restore();
  }
}
