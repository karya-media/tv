"""JSON file store for the validation history (data/validation_history.json).

Committed to the repo by the pipeline so the history survives between
GitHub Actions runs (each run starts on a fresh runner with nothing but
the checkout). Written atomically and only when the content actually
changed, with sorted keys, so the committed diff stays small and
meaningful.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from iptv_manager.domain.entities.validation_history import HistoryEntry, ValidationHistory

_VERSION = 1


class ValidationHistoryError(ValueError):
    """The history file exists but can't be understood."""


def load_validation_history(path: Path) -> ValidationHistory:
    """A missing file is an empty history (the first run)."""
    if not path.exists():
        return ValidationHistory()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if raw.get("version") != _VERSION:
            raise ValidationHistoryError(f"unsupported history version: {raw.get('version')!r}")
        entries = {
            url: HistoryEntry(
                name=str(e["name"]),
                strikes=int(e["strikes"]),
                last_status=str(e["last_status"]),
                first_failed_at=datetime.fromisoformat(e["first_failed_at"]),
                last_strike_at=datetime.fromisoformat(e["last_strike_at"]),
            )
            for url, e in raw["entries"].items()
        }
    except ValidationHistoryError:
        raise
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ValidationHistoryError(f"could not read {path}: {exc}") from exc
    return ValidationHistory(entries=entries)


def save_validation_history(history: ValidationHistory, path: Path) -> bool:
    """Returns True if the file was (re)written, False if it was
    already identical."""
    payload = {
        "version": _VERSION,
        "entries": {
            url: {
                "name": e.name,
                "strikes": e.strikes,
                "last_status": e.last_status,
                "first_failed_at": e.first_failed_at.isoformat(),
                "last_strike_at": e.last_strike_at.isoformat(),
            }
            for url, e in history.entries.items()
        },
    }
    text = json.dumps(payload, indent=1, sort_keys=True, ensure_ascii=False) + "\n"
    if path.exists() and path.read_text(encoding="utf-8") == text:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(text, encoding="utf-8")
    temp.replace(path)
    return True
