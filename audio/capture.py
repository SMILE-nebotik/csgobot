"""
Audio-orientation FOUNDATION - capture the game's stereo output and turn the
left/right energy balance into a rough bearing hint.

Idea: CS2 spatialises sound, so a footstep/shot to the player's right is louder
in the right channel. Comparing left vs right RMS over a short window gives a
coarse "sound is to my left/right" signal. This is only the foundation: it
writes shared_state["audio_bearing"] (-1 left .. +1 right) and
["audio_level"] (0..1 loudness); wiring it into aim/movement (turn toward the
sound) is deliberately left for later.

Capture uses `pw-record --target <monitor> ... -` (streams raw s16 stereo to
stdout) - the monitor of the output sink carries whatever the game is playing.
NB: on some setups (notably Bluetooth outputs) the sink monitor delivers
silence even while audio plays; if audio_level stays 0 in-game, set
AudioConfig.monitor_source explicitly (see `pactl list sources short`) or
route the game to an analog output. The bot never depends on this - it's an
optional, off-by-default signal.
"""

import logging
import subprocess
from typing import Optional, Tuple

import numpy as np

logger = logging.getLogger("Audio")


def stereo_bearing(pcm: np.ndarray, level_ref: float = 6000.0,
                   gate: float = 0.02) -> Tuple[Optional[float], float]:
    """Pure DSP: given interleaved int16 stereo samples, return
    (bearing, level). bearing is (R-L)/(R+L) in [-1..+1] (left..right), or
    None when it's too quiet to be meaningful. level is a 0..1 loudness
    (RMS / level_ref, clipped)."""
    if pcm is None or len(pcm) < 2:
        return None, 0.0
    s = pcm[: len(pcm) // 2 * 2].reshape(-1, 2).astype(np.float32)
    l_rms = float(np.sqrt((s[:, 0] ** 2).mean()))
    r_rms = float(np.sqrt((s[:, 1] ** 2).mean()))
    level = min(1.0, (l_rms + r_rms) / 2.0 / level_ref)
    if level < gate:
        return None, level          # too quiet -> no reliable bearing
    total = l_rms + r_rms
    if total < 1.0:
        return None, level
    return (r_rms - l_rms) / total, level


def _default_monitor() -> Optional[str]:
    try:
        sink = subprocess.check_output(
            ["pactl", "get-default-sink"], text=True, timeout=2).strip()
        return sink + ".monitor" if sink else None
    except Exception:
        return None


def run_audio_capture(shared_state: dict, stop_event, config) -> None:
    """Process entry point (spawned like the GSI server). Streams stereo from
    the sink monitor and publishes a bearing/level hint each window. Never
    takes the bot down - on any capture error it logs and idles."""
    cfg = config.audio
    monitor = cfg.monitor_source or _default_monitor()
    if not monitor:
        logger.warning("No audio monitor source found; audio capture off.")
        shared_state["audio_bearing"] = None
        shared_state["audio_level"] = 0.0
        return

    rate = cfg.rate
    win = max(1, int(rate * cfg.window_ms / 1000.0))
    chunk_bytes = win * 2 * 2  # int16 * 2 channels
    cmd = ["pw-record", "--target", monitor, "--format", "s16",
           "--rate", str(rate), "--channels", "2", "-"]
    logger.info(f"Audio capture from {monitor} ({rate}Hz, {cfg.window_ms}ms windows)")

    proc = None
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, bufsize=chunk_bytes)
        while not stop_event.is_set():
            buf = proc.stdout.read(chunk_bytes)
            if not buf:
                break
            pcm = np.frombuffer(buf, dtype=np.int16)
            bearing, level = stereo_bearing(pcm, cfg.level_ref, cfg.gate)
            shared_state["audio_bearing"] = bearing
            shared_state["audio_level"] = round(level, 3)
    except FileNotFoundError:
        logger.warning("pw-record not found; audio capture off.")
    except Exception as e:
        logger.error(f"Audio capture stopped: {e}")
    finally:
        if proc is not None:
            proc.terminate()
        logger.info("Audio capture stopped")
