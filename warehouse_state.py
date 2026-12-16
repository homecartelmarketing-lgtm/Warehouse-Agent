"""Persistent JSON state store for Warehouse Agent background automation."""
from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path
from typing import Any

import warehouse_paths

BASE_DIR = warehouse_paths.get_app_dir()
DEFAULT_STATE_FILE = BASE_DIR / "data" / "warehouse_state.json"


def _default_state() -> dict[str, Any]:
    return {
        "last_hash": {},
        "reply_counts_by_day": {},
        "breakdown_followup_sent": {},
        "cid_to_company": {},
        "rfq_recipient_hints": {},
        "needs_human": [],
        "transcripts": [],
        "followup_sent": {},
        "keyword_index": 0,
        "pause_until": 0.0,
        "pause_reason": "",
    }


def load_state(state_path: Path = DEFAULT_STATE_FILE) -> dict[str, Any]:
    state_path = Path(state_path)
    base = _default_state()
    if not state_path.exists():
        return base
    try:
        raw = json.loads(state_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("State JSON root must be an object")
        for k, v in base.items():
            raw.setdefault(k, v)
        return raw
    except Exception:
        backup = state_path.with_suffix(state_path.suffix + ".corrupt")
        try:
            shutil.copy2(state_path, backup)
        except Exception:
            pass
        return base


def save_state(state: dict[str, Any], state_path: Path = DEFAULT_STATE_FILE) -> None:
    state_path = Path(state_path)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = state_path.with_suffix(state_path.suffix + ".tmp")
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, state_path)


def set_cooldown(state: dict[str, Any], minutes: int = 60, reason: str = "") -> None:
    state["pause_until"] = time.time() + max(1, minutes) * 60
    state["pause_reason"] = reason or "cooldown"


def is_cooldown_active(state: dict[str, Any], now: float | None = None) -> tuple[bool, str]:
    until = float(state.get("pause_until") or 0.0)
    cur = time.time() if now is None else now
    if until > cur:
        mins_left = max(1, int((until - cur) / 60) + 1)
        reason = str(state.get("pause_reason") or "cooldown")
        return True, f"{reason} ({mins_left}m remaining)"
    return False, ""


def clear_cooldown_safe(state: dict[str, Any], *, force: bool = False) -> tuple[bool, str]:
    """Clear cooldown unless a 24h account restriction lock is active (requires force=True)."""
    reason = str(state.get("pause_reason") or "")
    if reason == "alibaba_account_restricted" and not force:
        return (
            False,
            "Refused to clear alibaba_account_restricted lock automatically. "
            "Switch to a clean Chrome profile (ALIBABA_CHROME_PROFILE) or resolve the appeal first, then pass force=True.",
        )
    state["pause_until"] = 0.0
    state["pause_reason"] = ""
    return True, f"Cleared cooldown ({reason or 'none'})."


def daily_reply_count(state: dict[str, Any], cid: str, day: str) -> int:
    by_day = state.setdefault("reply_counts_by_day", {})
    return int(by_day.get(day, {}).get(cid, 0))


def record_reply_sent(state: dict[str, Any], cid: str, day: str) -> int:
    by_day = state.setdefault("reply_counts_by_day", {})
    day_map = by_day.setdefault(day, {})
    day_map[cid] = int(day_map.get(cid, 0)) + 1
    return day_map[cid]


def append_transcript(state: dict[str, Any], entry: dict[str, Any], max_items: int = 50) -> None:
    items = state.setdefault("transcripts", [])
    items.append(entry)
    if len(items) > max_items:
        del items[:-max_items]


def flag_needs_human(state: dict[str, Any], item: dict[str, Any], max_items: int = 100) -> None:
    items = state.setdefault("needs_human", [])
    items.append(item)
    if len(items) > max_items:
        del items[:-max_items]


def clear_needs_human(state: dict[str, Any], cid: str, *, preserve_attachments: bool = True) -> int:
    """Remove resolved non-attachment needs_human entries for `cid` after a live reply succeeds."""
    if not cid:
        return 0
    items = state.get("needs_human") or []
    kept = []
    removed = 0
    for it in items:
        if str(it.get("cid") or "") == cid:
            reason = str(it.get("reason") or "").lower()
            if preserve_attachments and ("attachment" in reason or "pdf" in reason or "quote" in reason):
                kept.append(it)
            else:
                removed += 1
        else:
            kept.append(it)
    state["needs_human"] = kept
    return removed
