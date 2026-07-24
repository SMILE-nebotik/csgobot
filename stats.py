"""Cumulative usage stats for the About page - how long the bot has actually
run (summed Play sessions) and how many times it's been launched.

Persisted next to gui_config.json, gitignored (purely local, not something
worth version-controlling).
"""
import json
from datetime import datetime
from pathlib import Path
from typing import Optional

STATS_PATH = Path(__file__).resolve().parent / "stats.json"


def _load() -> dict:
    try:
        return json.loads(STATS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save(data: dict) -> None:
    try:
        STATS_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except OSError:
        pass


def get_total_runtime_s() -> float:
    return float(_load().get("total_runtime_s", 0.0))


def get_session_count() -> int:
    return int(_load().get("sessions", 0))


def get_first_used() -> Optional[str]:
    return _load().get("first_used")


def add_session(seconds: float) -> None:
    """Called once a Play session (Play -> Stop) ends."""
    data = _load()
    data["total_runtime_s"] = float(data.get("total_runtime_s", 0.0)) + max(0.0, seconds)
    data["sessions"] = int(data.get("sessions", 0)) + 1
    data.setdefault("first_used", datetime.now().isoformat())
    _save(data)
