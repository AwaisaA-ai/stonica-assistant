"""
Pick which microphone and which speakers Stonica uses.

sounddevice identifies devices by integer index, and those indices shift
whenever a device appears or disappears. Storing index 3 means that after
unplugging a USB interface the saved setting silently points at something else.
We store the device *name* and resolve it to an index at open time.

`query_devices()` talks to the host audio API and can take a few hundred
milliseconds on a machine with many endpoints, so the list is fetched once on a
background thread and served from cache.
"""

from __future__ import annotations

import threading

DEFAULT_LABEL = "System default"
DEFAULT_VALUE = ""

_cache: dict[str, list[str]] | None = None
_cache_lock = threading.Lock()
_rates: dict[str, int] = {"input": 16000, "output": 24000}

# Pseudo-devices are aliases for "whatever the OS picks", which is precisely
# the "System default" entry already at the top of the list.
_PSEUDO = {
    "microsoft sound mapper", "primary sound driver", "primary sound capture driver",
    "default", "sysdefault", "dmix", "pulse", "pipewire", "jack",
}

# Prefer the APIs that resample. WASAPI shared mode does not, and the app streams
# 16 kHz in / 24 kHz out; DirectSound output is a silent sink on some drivers.
_PREFERRED_APIS = {
    "Windows": ("mme", "directsound", "wasapi"),
    "Darwin": ("core audio",),
    "Linux": ("pulse", "pipewire", "alsa"),
}


def configure(input_rate: int, output_rate: int) -> None:
    _rates["input"] = int(input_rate)
    _rates["output"] = int(output_rate)


def _is_pseudo(name: str) -> bool:
    lowered = (name or "").strip().lower()
    return not lowered or lowered in _PSEUDO


def _query() -> dict[str, list[str]]:
    global _cache
    with _cache_lock:
        if _cache is not None:
            return _cache
        result: dict[str, list[str]] = {"input": [], "output": []}
        try:
            import platform
            import sounddevice as sd

            devices = sd.query_devices()
            apis = sd.query_hostapis()
            preferred = _PREFERRED_APIS.get(platform.system(), ())

            for kind, key in (("input", "max_input_channels"), ("output", "max_output_channels")):
                candidates = []
                for index, device in enumerate(devices):
                    if int(device.get(key, 0) or 0) <= 0:
                        continue
                    name = str(device.get("name") or "").strip()
                    if _is_pseudo(name):
                        continue
                    api_name = ""
                    try:
                        api_name = str(apis[device.get("hostapi", 0)].get("name", "")).lower()
                    except Exception:
                        pass
                    rank = next(
                        (i for i, token in enumerate(preferred) if token in api_name),
                        len(preferred),
                    )
                    candidates.append((rank, name, index))
                candidates.sort(key=lambda item: (item[0], item[1].lower()))
                seen: set[str] = set()
                for _rank, name, _index in candidates:
                    if name.lower() in seen:
                        continue
                    seen.add(name.lower())
                    result[kind].append(name)
        except Exception as exc:
            print(f"[Audio] device scan failed: {exc}")
        _cache = result
        return result


def prefetch() -> None:
    threading.Thread(target=_query, daemon=True, name="AudioDeviceScan").start()


def list_devices(kind: str, refresh: bool = False) -> list[str]:
    global _cache
    if refresh:
        with _cache_lock:
            _cache = None
    devices = _query().get(kind, [])
    return [DEFAULT_LABEL] + list(devices)


def resolve(name: str, kind: str):
    """Return a sounddevice index, or None for 'system default' / not found."""
    name = (name or "").strip()
    if not name or name == DEFAULT_LABEL:
        return None
    try:
        import sounddevice as sd

        devices = sd.query_devices()
        key = "max_input_channels" if kind == "input" else "max_output_channels"
        lowered = name.lower()

        for index, device in enumerate(devices):
            if int(device.get(key, 0) or 0) <= 0:
                continue
            if str(device.get("name", "")).strip().lower() == lowered:
                return index
        for index, device in enumerate(devices):
            if int(device.get(key, 0) or 0) <= 0:
                continue
            if lowered in str(device.get("name", "")).strip().lower():
                return index
    except Exception as exc:
        print(f"[Audio] resolve('{name}', {kind}) failed: {exc}")
    return None
