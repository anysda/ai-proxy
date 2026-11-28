"""Translate passive CLIProxyAPI credential quota observations, never request counters."""

import contextlib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta


@dataclass(frozen=True)
class Window:
    remaining_percent: float | None = None
    resets_at: str | None = None


@dataclass(frozen=True)
class Usage:
    short: Window = Window()
    weekly: Window = Window()
    observed_at: str | None = None


def _timestamp(raw: str) -> datetime | None:
    try:
        if raw.isdecimal():
            return datetime.fromtimestamp(int(raw), UTC)
        parsed = datetime.fromisoformat(raw)
        return parsed.astimezone(UTC) if parsed.tzinfo is not None else None
    except (OverflowError, ValueError, OSError):
        return None


def _iso(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat().replace("+00:00", "Z")


def _remaining(raw: str, scale: int) -> float | None:
    try:
        used = float(raw) * scale
    except ValueError:
        return None
    return round(100 - used, 8) if 0 <= used <= 100 else None


def parse_usage(provider: str, quota: object) -> Usage:
    if not isinstance(quota, dict) or not isinstance(quota.get("signals"), dict):
        return Usage()
    signals = {k.lower(): v for k, v in quota["signals"].items() if isinstance(k, str) and isinstance(v, str)}
    observed_at = _timestamp(str(quota.get("observed_at", "")))
    windows: dict[str, Window] = {}
    if provider == "claude":
        for tag, window in (("5h", "short"), ("7d", "weekly")):
            prefix = f"anthropic-ratelimit-unified-{tag}-"
            windows[window] = Window(
                _remaining(signals.get(prefix + "utilization", ""), 100),
                _iso(_timestamp(signals.get(prefix + "reset", ""))),
            )
    elif provider == "codex":
        for tag in ("primary", "secondary"):
            prefix = f"x-codex-{tag}-"
            # Free accounts may report the weekly limit in the primary slot.
            duration = signals.get(prefix + "window-minutes")
            if duration not in ("300", "10080"):
                continue
            resets_at = _timestamp(signals.get(prefix + "reset-at", ""))
            delay = signals.get(prefix + "reset-after-seconds", "")
            if resets_at is None and observed_at is not None and delay.isdecimal():
                with contextlib.suppress(ValueError, OverflowError):
                    resets_at = observed_at + timedelta(seconds=int(delay))
            windows["short" if duration == "300" else "weekly"] = Window(
                _remaining(signals.get(prefix + "used-percent", ""), 1), _iso(resets_at)
            )
    return Usage(windows.get("short", Window()), windows.get("weekly", Window()), _iso(observed_at))
