"""Point-in-time analog research. Results describe history, not trade forecasts."""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from math import dist, isfinite
from statistics import median
from types import MappingProxyType


def _aware(value: datetime) -> bool:
    return isinstance(value, datetime) and value.utcoffset() is not None


def _number(value) -> bool:
    return type(value) in (int, float) and -1e30 <= value <= 1e30 and isfinite(value)


@dataclass(frozen=True)
class AnalogFeature:
    """A value with both its observation and actual availability timestamps."""
    value: float
    observed_at: datetime
    available_at: datetime


@dataclass(frozen=True)
class AnalogFrame:
    instrument: str
    decided_at: datetime
    features: Mapping[str, AnalogFeature]

    def __post_init__(self):
        object.__setattr__(self, "features", MappingProxyType(dict(self.features)))


@dataclass(frozen=True)
class AnalogSample:
    frame: AnalogFrame
    horizon: str
    unit: str
    outcome: float
    outcome_end: datetime
    outcome_available_at: datetime
    source: str = ""
    authorized: bool = False
    scope: str = "historical"


@dataclass(frozen=True)
class AnalogPlan:
    """One predeclared distance and one untouched evaluation window."""
    study_id: str
    instrument: str
    horizon: str
    unit: str
    feature_scales: Mapping[str, float]
    frozen_at: datetime
    evaluation_start: datetime
    evaluation_end: datetime
    minimum_fit: int = 30
    minimum_holdout: int = 15
    neighbors: int = 8
    minimum_improvement: float = 0.05
    embargo: timedelta = timedelta()
    max_neighbor_distance: float = 2.5
    scope: str = "historical"

    def __post_init__(self):
        object.__setattr__(self, "feature_scales", MappingProxyType(dict(self.feature_scales)))
        if not all(isinstance(v, str) and 0 < len(v) <= 80 for v in
                   (self.study_id, self.instrument, self.horizon, self.unit)):
            raise ValueError("Declare one instrument, horizon, unit and study identifier.")
        if self.scope not in ("historical", "fixture"):
            raise ValueError("Choose historical research or an explicitly synthetic fixture.")
        if (not self.feature_scales or len(self.feature_scales) > 12
                or any(not isinstance(name, str) or not 0 < len(name) <= 60
                       or not _number(value) or not 1e-12 <= value <= 1e12
                       for name, value in self.feature_scales.items())):
            raise ValueError("Declare bounded numerical scales for all required features.")
        if (not all(_aware(x) for x in (self.frozen_at, self.evaluation_start, self.evaluation_end))
                or not self.frozen_at <= self.evaluation_start < self.evaluation_end
                or not isinstance(self.embargo, timedelta) or self.embargo < timedelta()):
            raise ValueError("Use an ordered, timezone-aware chronological split.")
        if (not all(type(n) is int for n in (self.minimum_fit, self.minimum_holdout, self.neighbors))
                or not 3 <= self.neighbors <= self.minimum_fit or self.minimum_holdout < 5
                or not _number(self.minimum_improvement) or not 0 < self.minimum_improvement < 1
                or not _number(self.max_neighbor_distance) or not 0 < self.max_neighbor_distance <= 50):
            raise ValueError("Invalid analog coverage or evaluation thresholds.")


@dataclass(frozen=True)
class AnalogStudy:
    plan: AnalogPlan
    fit: tuple[AnalogSample, ...]
    evaluated_n: int
    unsupported_n: int
    excluded_n: int
    status: str
    baseline_mae: float | None
    analog_mae: float | None
    relative_improvement: float | None
    reason: str

    def diagnostics(self) -> dict:
        """Safe evidence ledger, including rejected evaluations, not raw rows."""
        return {
            "study_id": self.plan.study_id, "instrument": self.plan.instrument, "horizon": self.plan.horizon,
            "unit": self.plan.unit, "frozen_at": self.plan.frozen_at.isoformat(),
            "scope": self.plan.scope,
            "evaluation_start": self.plan.evaluation_start.isoformat(),
            "evaluation_end": self.plan.evaluation_end.isoformat(), "features": dict(self.plan.feature_scales),
            "fit_n": len(self.fit), "evaluated_n": self.evaluated_n, "unsupported_n": self.unsupported_n,
            "excluded_n": self.excluded_n, "status": self.status, "baseline_mae": self.baseline_mae,
            "analog_mae": self.analog_mae, "relative_improvement": self.relative_improvement,
            "reason": self.reason, "operational": False,
        }


@dataclass(frozen=True)
class HistoricalAnalog:
    study_id: str
    instrument: str
    horizon: str
    unit: str
    sample_size: int
    historical_median: float
    historical_low: float
    historical_high: float
    baseline_median: float
    cohort_from: datetime
    cohort_through: datetime
    available_at: datetime
    qualification: str = "historical_descriptive"


def _vector(frame: AnalogFrame, plan: AnalogPlan) -> tuple[float, ...] | None:
    if not isinstance(frame, AnalogFrame) or frame.instrument != plan.instrument or not _aware(frame.decided_at):
        return None
    points = []
    for name, scale in plan.feature_scales.items():
        point = frame.features.get(name)
        if (not isinstance(point, AnalogFeature) or not _number(point.value)
                or not _aware(point.observed_at) or not _aware(point.available_at)
                or not point.observed_at <= point.available_at <= frame.decided_at):
            return None
        points.append(point.value / scale)
    return tuple(points)


def _eligible(sample: AnalogSample, plan: AnalogPlan) -> bool:
    return (isinstance(sample, AnalogSample) and sample.horizon == plan.horizon and sample.unit == plan.unit
            and sample.scope == plan.scope and sample.authorized is True
            and isinstance(sample.source, str) and 0 < len(sample.source.strip()) <= 100
            and _number(sample.outcome) and _vector(sample.frame, plan) is not None
            and _aware(sample.outcome_end) and _aware(sample.outcome_available_at)
            and sample.frame.decided_at < sample.outcome_end <= sample.outcome_available_at)


def _disjoint(rows: list[AnalogSample]) -> tuple[list[AnalogSample], int]:
    """Do not count overlapping return intervals as independent observations."""
    result, excluded = [], 0
    end = None
    for item in sorted(rows, key=lambda row: row.frame.decided_at):
        if end is not None and item.frame.decided_at < end:
            excluded += 1
        else:
            result.append(item)
            end = item.outcome_end
    return result, excluded


def _matches(frame: AnalogFrame, fit: tuple[AnalogSample, ...], plan: AnalogPlan) -> tuple[AnalogSample, ...]:
    target = _vector(frame, plan)
    if target is None:
        return ()
    distances = []
    for item in fit:
        distance = dist(target, _vector(item.frame, plan)) / len(target) ** 0.5
        if distance <= plan.max_neighbor_distance:
            distances.append((distance, item.frame.decided_at, item))
    if len(distances) < plan.neighbors:
        return ()
    return tuple(row[2] for row in sorted(distances)[:plan.neighbors])


def qualify_analog_study(samples: Iterable[AnalogSample], plan: AnalogPlan, *, as_of: datetime) -> AnalogStudy:
    """Compare a frozen nearest-neighbor method against the unconditional fit median.

    Outcomes must be observed by the appropriate cutoff. No fitting or method
    selection occurs on evaluation rows; failed evidence is returned unchanged.
    The caller must reserve that evaluation window and not reuse it for retuning.
    """
    if not _aware(as_of) or as_of < plan.evaluation_end:
        raise ValueError("Observe the declared evaluation window before qualifying analogs.")
    raw_fit, raw_holdout, excluded, decisions = [], [], 0, set()
    for index, sample in enumerate(samples):
        if index >= 50_000:
            raise ValueError("Analog sample limit exceeded.")
        if not _eligible(sample, plan):
            excluded += 1
            continue
        decided = sample.frame.decided_at
        if decided in decisions:
            raise ValueError("Duplicate decision timestamps are not independent analogs.")
        decisions.add(decided)
        if sample.outcome_available_at <= plan.frozen_at - plan.embargo and decided < plan.frozen_at:
            raw_fit.append(sample)
        elif (plan.evaluation_start <= decided < plan.evaluation_end
              and sample.outcome_available_at <= plan.evaluation_end):
            raw_holdout.append(sample)
        else:
            excluded += 1
    fit_rows, overlap_fit = _disjoint(raw_fit)
    holdout, overlap_holdout = _disjoint(raw_holdout)
    fit = tuple(fit_rows)
    excluded += overlap_fit + overlap_holdout
    if len(fit) < plan.minimum_fit:
        return AnalogStudy(plan, fit, 0, len(holdout), excluded, "insufficient", None, None, None,
                           "Not enough independent, point-in-time fit observations.")
    baseline = median(row.outcome for row in fit)
    analog_losses, baseline_losses = [], []
    for sample in holdout:
        matches = _matches(sample.frame, fit, plan)
        if matches:
            estimate = median(row.outcome for row in matches)
            analog_losses.append(abs(estimate - sample.outcome))
            baseline_losses.append(abs(baseline - sample.outcome))
    n = len(analog_losses)
    unsupported = len(holdout) - n
    if n < plan.minimum_holdout or unsupported > len(holdout) / 4:
        return AnalogStudy(plan, fit, n, unsupported, excluded, "insufficient", None, None, None,
                           "Too few comparable untouched outcomes or too many unmatched observations.")
    b_mae, a_mae = sum(baseline_losses) / n, sum(analog_losses) / n
    improvement = (b_mae-a_mae) / b_mae if b_mae > 0 else None
    if improvement is None or improvement < plan.minimum_improvement:
        return AnalogStudy(plan, fit, n, unsupported, excluded, "not_qualified", b_mae, a_mae, improvement,
                           "The predeclared method did not beat the unconditional median by the required margin.")
    status = "fixture_supported" if plan.scope == "fixture" else "historical_qualified"
    return AnalogStudy(plan, fit, n, unsupported, excluded, status, b_mae, a_mae, improvement,
                       "Untouched outcomes support descriptive comparison only; no operational validation.")


def describe_analogs(frame: AnalogFrame, study: AnalogStudy) -> HistoricalAnalog | None:
    """Return only comparable observed historical outcomes after the frozen evaluation."""
    if (study.status not in ("historical_qualified", "fixture_supported") or _vector(frame, study.plan) is None
            or frame.decided_at < study.plan.evaluation_end + study.plan.embargo):
        return None
    matches = _matches(frame, study.fit, study.plan)
    if not matches:
        return None
    values = [row.outcome for row in matches]
    return HistoricalAnalog(study.plan.study_id, study.plan.instrument, study.plan.horizon, study.plan.unit,
                            len(values), median(values), min(values), max(values),
                            median(row.outcome for row in study.fit),
                            min(row.frame.decided_at for row in matches), max(row.outcome_end for row in matches),
                            frame.decided_at,
                            "fixture" if study.plan.scope == "fixture" else "historical_descriptive")
