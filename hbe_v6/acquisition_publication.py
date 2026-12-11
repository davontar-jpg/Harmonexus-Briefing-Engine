"""A small publication of dated references and aggregates; not a raw-data channel."""
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from pathlib import Path
from types import MappingProxyType
import json
import re

from .acquisition_catalog import PROVIDERS, REFERENCE_CATALOG, ReferenceDefinition
from .registry import load_registry

PUBLICATION_SCHEMA = "harmonexus.market-reference-summary.v1"
PUBLICATION_PATH = Path(__file__).with_name("reference_publication.json")
_FIELDS = {"provider", "series", "first_on", "last_on", "observations", "checked_at", "result",
           "latest", "changes", "recent_range", "months"}
_RESULTS = frozenset({"verified", "refresh_failed"})
_MAX_PUBLICATION = 128_000


@dataclass(frozen=True, slots=True)
class MarketReference:
    instrument: ReferenceDefinition
    first_on: date
    last_on: date
    observations: int
    checked_at: datetime
    result: str
    latest: Decimal
    changes: tuple[Decimal | None, ...]
    recent_range: tuple[Decimal, Decimal]
    months: tuple[tuple[str, Decimal, int], ...]

    def status(self, now: datetime) -> str:
        policy = PROVIDERS[self.instrument.provider]
        today = now.astimezone(timezone.utc).date()
        if self.last_on > today or self.checked_at > now:
            return "Unavailable"
        days = (today - self.last_on).days
        if self.instrument.frequency == "daily":
            # The grace bands absorb ordinary nonpublication days but do not
            # guess a Friday/Sunday close or a provider-specific holiday fixing.
            days = sum((today - timedelta(days=i)).weekday() < 5 for i in range(min(days, 32)))
        if days > policy.max_age:
            return "Research only · dated history"
        if self.result != "verified":
            return "Partially operational · refresh failed"
        return "Partially operational"


def _amount(value):
    if not isinstance(value, str) or not re.fullmatch(r"-?\d{1,5}(?:\.\d{1,10})?", value):
        raise ValueError("Invalid reference level.")
    return Decimal(value)


def _decimal(value):
    return format(value.quantize(Decimal("0.0000000001")).normalize(), "f")


def _shift_month(day: date, count: int) -> str:
    ordinal = day.year * 12 + day.month - 1 - count
    return f"{ordinal // 12:04d}-{ordinal % 12 + 1:02d}"


def summarize_reference(spec, rows, *, checked_at, result):
    """Materialize an allowlisted summary from one already qualified series."""
    if not rows or (type(rows[0][0]) is not date or any(
            type(day) is not date or not isinstance(value, Decimal) or not value.is_finite() or day > checked_at.date()
            or abs(value) >= 100_000 for day, value in rows)):
        raise ValueError("Missing or invalid private reference observations.")
    rows = sorted(set(rows))
    if len({day for day, _ in rows}) != len(rows):
        raise ValueError("Conflicting private reference observations.")
    first, last = rows[0][0], rows[-1][0]
    count = len(rows)
    minimum = 36 if spec.frequency == "monthly" else 120
    if count < minimum:
        raise ValueError("Not enough observations to admit a reference instrument.")
    months = {}
    cutoff = _shift_month(last, 23)
    for day, level in rows:
        month = day.isoformat()[:7]
        if month >= cutoff:
            months.setdefault(month, []).append(level)
    last_value = rows[-1][1]
    changes = []
    monthly = spec.frequency == "monthly"
    for lag in ((1, 3, 12) if monthly else (1, 5, 21)):
        old_day, old_value = rows[-lag-1]
        if monthly:
            covered = old_day.isoformat()[:7] == _shift_month(last, lag)
        else:
            covered = (last-old_day).days <= {1: 7, 5: 15, 21: 55}[lag]
        delta = (last_value-old_value) * (100 if spec.unit == "% yield" else 1)
        changes.append(_decimal(delta) if covered else None)
    recent = [level for _, level in rows[-(12 if monthly else 21):]]
    return {"provider": spec.provider, "series": spec.series, "first_on": first.isoformat(),
            "last_on": last.isoformat(), "observations": count, "checked_at": checked_at.isoformat(), "result": result,
            "latest": _decimal(last_value), "changes": changes, "recent_range": [_decimal(min(recent)), _decimal(max(recent))],
            "months": [[name, _decimal(sum(values)/len(values)), len(values)] for name, values in months.items()]}


def _time(value):
    if not isinstance(value, str):
        raise ValueError("Invalid reference time.")
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError("Invalid reference time.")
    return parsed.astimezone(timezone.utc)


def decode_publication(value, *, now: datetime) -> Mapping[str, MarketReference]:
    if (not isinstance(value, dict) or set(value) != {"schema", "published_at", "instruments"}
            or value["schema"] != PUBLICATION_SCHEMA or not isinstance(value["instruments"], dict)):
        raise ValueError("Invalid market reference publication.")
    issued = _time(value["published_at"])
    if issued > now:
        raise ValueError("Market reference publication has a future timestamp.")
    core = load_registry()
    names = {item.display_symbol.casefold() for item in core.values()}
    output = {}
    for symbol, raw in value["instruments"].items():
        spec = REFERENCE_CATALOG.get(symbol)
        if (spec is None or symbol in core or symbol.casefold() in names
                or not isinstance(raw, dict) or set(raw) != _FIELDS
                or (raw["provider"], raw["series"]) != (spec.provider, spec.series)):
            raise ValueError("Invalid or duplicate market reference identity.")
        first, last = (date.fromisoformat(raw[key]) for key in ("first_on", "last_on"))
        checked = _time(raw["checked_at"])
        minimum = 36 if spec.frequency == "monthly" else 120
        n = raw["observations"]
        if (not first < last <= checked.date() <= issued.date() or checked > issued
                or type(n) is not int or not minimum <= n <= (last-first).days+1
                or raw["result"] not in _RESULTS):
            raise ValueError("Invalid market reference coverage.")
        change, span, months = raw["changes"], raw["recent_range"], raw["months"]
        if (not isinstance(change, list) or len(change) != 3 or not isinstance(span, list) or len(span) != 2
                or not isinstance(months, list) or not 3 <= len(months) <= 24):
            raise ValueError("Market reference contains an invalid summary.")
        previous_month = ""
        aggregates = []
        for row in months:
            if not isinstance(row, list) or len(row) != 3:
                raise ValueError("Invalid market reference month.")
            month, level, count = row
            if (not isinstance(month, str) or not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month)
                    or not first.isoformat()[:7] <= month <= last.isoformat()[:7] or month <= previous_month
                    or type(count) is not int or not 1 <= count <= (1 if spec.frequency == "monthly" else 31)):
                raise ValueError("Invalid market reference month.")
            aggregates.append((month, _amount(level), count))
            previous_month = month
        low, high, level = _amount(span[0]), _amount(span[1]), _amount(raw["latest"])
        if not low <= level <= high or aggregates[-1][0] != last.isoformat()[:7]:
            raise ValueError("Inconsistent market reference summary.")
        output[symbol] = MarketReference(spec, first, last, n, checked, raw["result"], level,
                                         tuple(None if amount is None else _amount(amount) for amount in change),
                                         (low, high), tuple(aggregates))
    return MappingProxyType(output)


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate market publication field.")
        result[key] = value
    return result


@lru_cache(maxsize=2)
def _read_packaged(version: int):
    del version
    try:
        with PUBLICATION_PATH.open("rb") as entry:
            raw = entry.read(_MAX_PUBLICATION+1)
        if len(raw) > _MAX_PUBLICATION:
            raise ValueError("Oversized market publication.")
        return decode_publication(json.loads(raw, object_pairs_hook=_unique), now=datetime.now(timezone.utc))
    except (OSError, ValueError, UnicodeError, TypeError, InvalidOperation, RecursionError):
        return MappingProxyType({})


def load_market_references() -> Mapping[str, MarketReference]:
    try:
        return _read_packaged(PUBLICATION_PATH.stat().st_mtime_ns)
    except OSError:
        return MappingProxyType({})
