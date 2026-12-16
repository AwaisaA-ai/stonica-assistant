const SOUNDS: Record<string, { file: string; volume: number }> = {
  click: { file: "button.wav", volume: 0.25 },
  press: { file: "04_ui_click.wav", volume: 0.1 },
  hover: { file: "hover_button.wav", volume: 0.2 },
  hover_soft: { file: "hover.wav", volume: 0.14 },
  panel_open: { file: "02_hologram_panel_open.wav", volume: 0.22 },
  success: { file: "05_access_granted.wav", volume: 0.25 },
  error: { file: "06_soft_error.wav", volume: 0.25 },
  notification: { file: "09_notification.wav", volume: 0.25 },
};

let enabled = true;
let lastHover = 0;
const cache = new Map<string, HTMLAudioElement>();

export function setUiSoundsEnabled(val: boolean): void {
  enabled = Boolean(val);
}

export function playSound(name: keyof typeof SOUNDS): void {
  if (!enabled) return;
  const spec = SOUNDS[name];
  if (!spec) return;
  try {
    let audio = cache.get(name);
    if (!audio) {
      audio = new Audio(`/assets/audio/${spec.file}`);
      audio.volume = spec.volume;
      cache.set(name, audio);
    }
    audio.currentTime = 0;
    audio.play().catch(() => {});
  } catch {
    // Ignore autoplay restrictions before first gesture
  }
}

export function playHover(): void {
  const now = performance.now();
  if (now - lastHover < 120) return;
  lastHover = now;
  playSound("hover");
}

export const playClick = () => playSound("click");
export const playPanelOpen = () => playSound("panel_open");
export const playSuccess = () => playSound("success");
export const playError = () => playSound("error");
export const playNotification = () => playSound("notification");
