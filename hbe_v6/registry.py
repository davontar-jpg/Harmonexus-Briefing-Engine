"""Canonical V6 instrument identities and declared coverage, not a live data probe.

Provider mappings identify a series or product for a specific purpose. They
are not interchangeable quotes and do not assert entitlement or freshness.
The existing Apps Script configuration remains the authority for V5 scoring.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import json
from pathlib import Path, PurePosixPath
import re
from types import MappingProxyType
from typing import Any, Mapping


_PATH = Path(__file__).with_name("instrument_registry.json")
_ASSET_CLASSES = frozenset({"metal", "equity", "fx-index", "fx", "fx-cross", "rate"})
_PRICE_UNITS = frozenset({"USD_per_troy_ounce", "index_points", "quote_currency_per_base_unit", "percent_yield"})
_PURPOSE_ACCESS = {
    "indicative_otc_midpoint": frozenset({"configured", "conditional"}),
    "positioning_proxy": frozenset({"configured"}),
    "reference_yield": frozenset({"configured"}),
    "historical_research": frozenset({"historical_only"}),
}
_REQUIRED = frozenset({
    "id", "display_symbol", "name", "asset_class", "quote_currency", "price_unit",
    "related_instruments", "fundamental_relationships", "provider_symbols",
})
_OPTIONAL = frozenset({"priority", "execution_point_convention", "session_calendar", "trading_timezone", "additional_modules"})


class RegistryError(ValueError):
    """Invalid or unavailable registry, without raw data or machine paths."""


@dataclass(frozen=True)
class ProviderSymbol:
    provider: str
    symbol: str
    purpose: str
    access: str
    source: str
    source_revision: str | None = None
    notes: str | None = None

    def to_dict(self) -> dict[str, str | None]:
        return {
            "provider": self.provider,
            "symbol": self.symbol,
            "purpose": self.purpose,
            "access": self.access,
            "source": self.source,
            "source_revision": self.source_revision,
            "notes": self.notes,
        }


@dataclass(frozen=True)
class InstrumentDefinition:
    id: str
    display_symbol: str
    name: str
    asset_class: str
    quote_currency: str | None
    price_unit: str | None
    provider_symbols: tuple[ProviderSymbol, ...]
    fundamental_relationships: tuple[str, ...]
    related_instruments: tuple[str, ...]
    priority: str
    execution_point_convention: str | None
    session_calendar: str | None
    trading_timezone: str | None
    additional_modules: tuple[str, ...]

    @property
    def supported_modules(self) -> tuple[str, ...]:
        modules = ["composite_score"]
        if any(p.purpose == "historical_research" for p in self.provider_symbols):
            modules.append("historical_research")
        if any(p.purpose == "positioning_proxy" for p in self.provider_symbols):
            modules.append("positioning_context")
        if any(p.purpose == "reference_yield" for p in self.provider_symbols):
            modules.append("yield_context")
        return tuple(dict.fromkeys(modules + list(self.additional_modules)))

    def to_dict(self) -> dict[str, Any]:
        """Fresh JSON-safe metadata; null denotes unknown or not applicable."""
        return {
            "id": self.id,
            "display_symbol": self.display_symbol,
            "name": self.name,
            "asset_class": self.asset_class,
            "quote_currency": self.quote_currency,
            "price_unit": self.price_unit,
            "provider_symbols": [p.to_dict() for p in self.provider_symbols],
            "execution_point_convention": self.execution_point_convention,
            "session_calendar": self.session_calendar,
            "trading_timezone": self.trading_timezone,
            "fundamental_relationships": list(self.fundamental_relationships),
            "related_instruments": list(self.related_instruments),
            "supported_modules": list(self.supported_modules),
            "priority": self.priority,
            "data_availability": {
                "configured_purposes": sorted({p.purpose for p in self.provider_symbols if p.access == "configured"}),
                "conditional_purposes": sorted({p.purpose for p in self.provider_symbols if p.access == "conditional"}),
                "current_availability": None,
            },
            "research_coverage": [p.symbol for p in self.provider_symbols if p.access == "historical_only"],
            "operational_eligibility": {
                "decision_support": True,
                "execution": False,
                "current_analysis_eligibility": None,
            },
        }


def _strings(values: Any, field: str) -> tuple[str, ...]:
    if not isinstance(values, list) or any(not _valid_text(value) for value in values):
        raise RegistryError(f"Invalid instrument {field}.")
    if len(values) != len(set(values)):
        raise RegistryError(f"Duplicate instrument {field}.")
    return tuple(values)


def _valid_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value) and value == value.strip() and all(c.isprintable() for c in value)


def _parse_provider(value: Any) -> ProviderSymbol:
    fields = {"provider", "symbol", "purpose", "access", "source"}
    if not isinstance(value, dict) or not fields <= set(value) <= fields | {"notes", "source_revision"}:
        raise RegistryError("Invalid provider mapping fields.")
    if any(not _valid_text(item) for item in value.values()):
        raise RegistryError("Invalid provider mapping text.")
    if not re.fullmatch(r"[a-z][a-z0-9_]*", value["provider"]):
        raise RegistryError("Invalid normalized provider identity.")
    if value["access"] not in _PURPOSE_ACCESS.get(value["purpose"], ()):
        raise RegistryError("Invalid provider purpose or access classification.")
    if "source_revision" in value and not re.fullmatch(r"[0-9a-f]{40}", value["source_revision"]):
        raise RegistryError("Invalid provider source revision.")
    path = PurePosixPath(value["source"])
    if (
        path.is_absolute()
        or not re.fullmatch(r"[a-zA-Z0-9_./-]+\.(?:gs|py|json)", value["source"])
        or ".." in path.parts
    ):
        raise RegistryError("Provider provenance must be a repository-relative source file.")
    return ProviderSymbol(**value)


def _parse_instrument(value: Any) -> InstrumentDefinition:
    if not isinstance(value, dict) or not _REQUIRED <= set(value) <= _REQUIRED | _OPTIONAL:
        raise RegistryError("Invalid instrument definition fields.")
    for field in ("id", "display_symbol", "name", "asset_class"):
        if not _valid_text(value[field]):
            raise RegistryError(f"Invalid instrument {field}.")
    if not re.fullmatch(r"[A-Z][A-Z0-9]*", value["id"]):
        raise RegistryError("Invalid canonical instrument identity.")
    if value["asset_class"] not in _ASSET_CLASSES:
        raise RegistryError("Invalid asset class.")
    currency = value["quote_currency"]
    if currency is not None and (not isinstance(currency, str) or not re.fullmatch(r"[A-Z]{3}", currency)):
        raise RegistryError("Invalid quote currency.")
    unit = value["price_unit"]
    if unit is not None and (not isinstance(unit, str) or unit not in _PRICE_UNITS):
        raise RegistryError("Invalid price unit.")
    if not isinstance(value["provider_symbols"], list):
        raise RegistryError("Invalid provider mapping list.")
    priority = value.get("priority", "standard")
    if priority not in ("standard", "flagship"):
        raise RegistryError("Invalid instrument priority.")
    for field in ("execution_point_convention", "session_calendar", "trading_timezone"):
        if value.get(field) is not None and not _valid_text(value[field]):
            raise RegistryError(f"Invalid instrument {field}.")
    return InstrumentDefinition(
        id=value["id"],
        display_symbol=value["display_symbol"],
        name=value["name"],
        asset_class=value["asset_class"],
        quote_currency=currency,
        price_unit=unit,
        provider_symbols=tuple(_parse_provider(row) for row in value["provider_symbols"]),
        fundamental_relationships=_strings(value["fundamental_relationships"], "fundamental relationships"),
        related_instruments=_strings(value["related_instruments"], "related instruments"),
        priority=priority,
        execution_point_convention=value.get("execution_point_convention"),
        session_calendar=value.get("session_calendar"),
        trading_timezone=value.get("trading_timezone"),
        additional_modules=_strings(value.get("additional_modules", []), "additional modules"),
    )


def _parse_registry(value: Any) -> Mapping[str, InstrumentDefinition]:
    if (
        not isinstance(value, dict)
        or set(value) != {"schema_version", "instruments"}
        or type(value["schema_version"]) is not int
        or value["schema_version"] != 1
        or not isinstance(value["instruments"], list)
        or not value["instruments"]
    ):
        raise RegistryError("Invalid instrument registry schema.")
    result: dict[str, InstrumentDefinition] = {}
    displays: set[str] = set()
    providers: set[tuple[str, str, str]] = set()
    for raw in value["instruments"]:
        item = _parse_instrument(raw)
        display = item.display_symbol.casefold()
        if item.id in result or display in displays:
            raise RegistryError("Duplicate instrument identity or display symbol.")
        result[item.id] = item
        displays.add(display)
        for mapping in item.provider_symbols:
            key = (mapping.provider, mapping.purpose, mapping.symbol.casefold())
            if key in providers:
                raise RegistryError("Ambiguous or duplicate provider mapping for its purpose.")
            providers.add(key)
    if [item.id for item in result.values() if item.priority == "flagship"] != ["XAGUSD"]:
        raise RegistryError("Silver must be the sole flagship instrument.")
    for item in result.values():
        if any(peer == item.id or peer not in result for peer in item.related_instruments):
            raise RegistryError("Unknown or self-referential related instrument.")
    return MappingProxyType(result)


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise RegistryError("Duplicate JSON property in registry.")
        result[key] = value
    return result


@lru_cache(maxsize=1)
def load_registry() -> Mapping[str, InstrumentDefinition]:
    """Load and validate the packaged registry once; returned data is immutable."""
    try:
        raw = json.loads(_PATH.read_text(encoding="utf-8"), object_pairs_hook=_no_duplicate_keys)
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise RegistryError("Packaged instrument registry is unavailable or invalid JSON.") from None
    return _parse_registry(raw)


def resolve_provider_symbol(provider: str, symbol: str, *, purpose: str) -> InstrumentDefinition | None:
    """Resolve an explicit provider/purpose pair, never a cross-provider proxy."""
    requested = (provider.strip().casefold(), purpose, symbol.strip().casefold())
    for item in load_registry().values():
        for mapping in item.provider_symbols:
            if requested == (mapping.provider, mapping.purpose, mapping.symbol.casefold()):
                return item
    return None
