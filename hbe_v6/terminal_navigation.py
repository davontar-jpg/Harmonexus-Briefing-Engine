"""Canonical terminal routes and keyboard-friendly discovery state."""
from collections.abc import Mapping

from .acquisition_publication import load_market_references
from .contracts import EvidenceStatus
from .registry import load_registry

DESTINATIONS = {
    "command": "Global Command Center",
    "radar": "Opportunity Radar",
    "instrument": "Instrument Intelligence",
    "compare": "Comparative Intelligence",
    "structural": "Structural Timing Directory",
    "weekly-extremes": "Weekly Extreme Directory",
    "archive": "Intelligence Archive",
    "cio": "Personal CIO Workspace",
    "observatory": "Research & Data Observatory",
}
GROUPS = {
    "Metals": ("metal",),
    "Equity indices": ("equity",),
    "Currencies & dollar index": ("fx-index", "fx", "fx-cross"),
    "Treasury rates": ("rate",),
}
FLAGSHIP = "XAGUSD"
NAV_KEY = "hbe_active_view"
INSTRUMENT_KEY = "hbe_active_instrument"
RECENT_KEY = "hbe_recent_instruments"
FAVORITE_KEY = "hbe_favorite_instruments"
PRIORITY_KEY = "hbe_session_priorities"


def terminal_registry():
    """The 19 scoring identities plus independently verified reference identities."""
    return {**load_registry(), **{key: row.instrument for key, row in load_market_references().items()}}

def parse_route(params: Mapping) -> tuple[str, str, bool]:
    """Resolve a deep link by stable internal identity only."""
    raw_id = params.get("instrument")
    raw_view = params.get("view")
    if isinstance(raw_id, list):
        raw_id = raw_id[-1] if raw_id else None
    if isinstance(raw_view, list):
        raw_view = raw_view[-1] if raw_view else None
    key = raw_id.strip().upper() if isinstance(raw_id, str) else None
    valid = key in terminal_registry()
    view = raw_view if isinstance(raw_view, str) and raw_view in DESTINATIONS else ("instrument" if valid else "command")
    return view, key if valid else FLAGSHIP, raw_id is not None and not valid


def find_instruments(query: str) -> tuple[str, ...]:
    """Match symbol/name substrings; exact symbol matches come first."""
    normalized = " ".join(query.casefold().split())
    if not normalized:
        return ()
    candidates = terminal_registry()
    matches = [key for key, item in candidates.items()
               if normalized in key.casefold() or normalized in item.name.casefold()
               or normalized in getattr(item, "display_symbol", key).casefold()]
    return tuple(sorted(matches, key=lambda key: (
        normalized not in (key.casefold(), getattr(candidates[key], "display_symbol", key).casefold()), key != FLAGSHIP,
    )))


def note_recent(current: tuple[str, ...], instrument: str) -> tuple[str, ...]:
    return (instrument, *[key for key in current if key != instrument])[:5]


def owner_priorities(additions=()) -> tuple[str, ...]:
    """Silver is permanent; other preferences affect discovery only."""
    registry = terminal_registry()
    symbols = (key for key in additions if isinstance(key, str) and key in registry and key != FLAGSHIP)
    return (FLAGSHIP, *tuple(dict.fromkeys(symbols))[:6])


def reading_label(item) -> str:
    """A compact label, not a new conviction formula."""
    direction, score = item.evidence["direction"], item.evidence["directional_score"]
    if EvidenceStatus.STALE in (direction.status, score.status):
        return "Stale"
    if direction.value not in ("Bullish", "Bearish", "Neutral"):
        return "No reading"
    value = score.value.get("signed_calibrated") if isinstance(score.value, Mapping) else None
    return f"{direction.value} · {value:+.1f}".replace("-", "−") if value is not None else direction.value
