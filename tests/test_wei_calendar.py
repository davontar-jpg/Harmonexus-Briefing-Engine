"""Calendar tests use published recurring rules or explicitly synthetic exceptions."""

from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
import unittest

from hbe_v6.wei_calendar import (DUKASCOPY_SILVER_REGULAR, NY, Interval, WeekPlan,
                                 dukascopy_silver_holiday_risks, dukascopy_silver_weeks)

UTC = timezone.utc


def utc(y, m, d, h):
    return datetime(y, m, d, h, tzinfo=UTC)


class WeeklyCalendarTests(unittest.TestCase):
    def test_week_definition_distinguishes_sunday_evening_from_monday_session(self):
        friday = date(2026, 3, 13)
        plan, = dukascopy_silver_weeks(date(2026, 3, 9), friday)
        opening, closing = plan.intervals[0], plan.intervals[-1]
        self.assertEqual(plan.status, "regular")
        self.assertEqual(plan.calendar_source, DUKASCOPY_SILVER_REGULAR)
        self.assertEqual(plan.week_end, friday)
        self.assertEqual(opening.trading_date, date(2026, 3, 9))
        self.assertEqual(opening.start.astimezone(NY).date(), date(2026, 3, 8))
        self.assertEqual(opening.start, utc(2026, 3, 8, 22))
        self.assertEqual(closing.end, utc(2026, 3, 13, 21))
        self.assertEqual(len(plan.intervals), 5)
        for left, right in zip(plan.intervals, plan.intervals[1:]):
            self.assertEqual(right.start - left.end, timedelta(hours=1))

    def test_both_dst_transitions_preserve_local_sessions(self):
        before_spring, after_spring = dukascopy_silver_weeks(date(2026, 3, 6), date(2026, 3, 13))
        before_fall, after_fall = dukascopy_silver_weeks(date(2026, 10, 30), date(2026, 11, 6))
        for plan, utc_open, utc_close in ((before_spring, 23, 22), (after_spring, 22, 21),
                                          (before_fall, 22, 21), (after_fall, 23, 22)):
            for interval in plan.intervals:
                self.assertEqual(interval.start.hour, utc_open)
                self.assertEqual(interval.end.hour, utc_close)
                self.assertEqual(interval.start.astimezone(NY).hour, 18)
                self.assertEqual(interval.end.astimezone(NY).hour, 17)
                self.assertEqual(interval.end - interval.start, timedelta(hours=23))

    def test_documented_shortening_overrides_schedule_only_for_target_week(self):
        friday = date(2026, 11, 27)
        baseline, = dukascopy_silver_weeks(friday, friday)
        # Synthetic dated evidence, deliberately not a claim about Thanksgiving hours.
        early_end = utc(2026, 11, 27, 18)
        shortened = replace(baseline, status="shortened", calendar_source="TEST notice 2026-11-26",
                            intervals=(*baseline.intervals[:-1], replace(baseline.intervals[-1], end=early_end)))
        applied, following = dukascopy_silver_weeks(friday, date(2026, 12, 4), exceptions=[shortened])
        self.assertEqual(applied, shortened)
        self.assertEqual(applied.intervals[-1].end, early_end)
        self.assertEqual(following.status, "regular")
        self.assertEqual(baseline.intervals[-1].end, utc(2026, 11, 27, 22))

    def test_unverified_week_is_explicit_and_has_nominal_horizon(self):
        friday = date(2026, 11, 27)
        unverified = WeekPlan(friday, (), "unverified", "TEST notice had no exact XAG/USD hours",
                              utc(2026, 11, 27, 22))
        self.assertEqual(dukascopy_silver_weeks(friday, friday, exceptions=(unverified,)), (unverified,))
        with self.assertRaisesRegex(ValueError, "close horizon"):
            replace(unverified, scheduled_close=None)
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            dukascopy_silver_weeks(friday, friday, exceptions=(unverified, unverified))
        with self.assertRaisesRegex(ValueError, "dated evidence"):
            dukascopy_silver_weeks(friday, friday,
                                   exceptions=(replace(unverified, calendar_source=DUKASCOPY_SILVER_REGULAR),))

    def test_non_utc_overlapping_bad_dates_and_early_close_are_rejected(self):
        friday = date(2026, 11, 27)
        plan, = dukascopy_silver_weeks(friday, friday)
        opening = plan.intervals[0]
        with self.assertRaisesRegex(ValueError, "timezone-aware UTC"):
            replace(opening, start=opening.start.replace(tzinfo=None))
        with self.assertRaisesRegex(ValueError, "positive duration"):
            replace(opening, start=opening.end)
        with self.assertRaisesRegex(ValueError, "outside"):
            replace(plan, intervals=(replace(opening, trading_date=date(2026, 11, 29)),))
        with self.assertRaisesRegex(ValueError, "nonoverlapping"):
            replace(plan, intervals=(opening, opening))
        with self.assertRaisesRegex(ValueError, "precedes"):
            replace(plan, scheduled_close=opening.end)

    def test_no_week_is_fabricated_when_range_contains_no_friday(self):
        self.assertEqual(dukascopy_silver_weeks(date(2026, 3, 9), date(2026, 3, 12)), ())
        with self.assertRaisesRegex(ValueError, "reversed"):
            dukascopy_silver_weeks(date(2026, 3, 12), date(2026, 3, 9))

    def test_generic_plan_has_no_silver_weekday_assumptions(self):
        sunday = date(2026, 11, 29)
        weekend_record = Interval(utc(2026, 11, 29, 3), utc(2026, 11, 29, 4), sunday)
        plan = WeekPlan(sunday, (weekend_record,), "shortened", "TEST provider had a Sunday close")
        self.assertEqual(plan.week_end, sunday)
        with self.assertRaisesRegex(ValueError, "Friday identity"):
            dukascopy_silver_weeks(sunday, sunday, exceptions=[plan])

    def test_federal_risks_respect_observed_rule_and_2021_juneteenth_start(self):
        risks = {p.week_end: p for p in dukascopy_silver_holiday_risks(date(2020, 6, 19), date(2022, 7, 8))}
        self.assertNotIn(date(2020, 6, 19), risks)
        self.assertIn("2021-06-18 OPM observed Juneteenth", risks[date(2021, 6, 18)].calendar_source)
        self.assertIn("2022-06-20 OPM observed Juneteenth", risks[date(2022, 6, 24)].calendar_source)
        self.assertIn("2020-07-03 OPM observed Independence Day", risks[date(2020, 7, 3)].calendar_source)
        self.assertIn("2021-07-05 OPM observed Independence Day", risks[date(2021, 7, 9)].calendar_source)
        # An effective next-year holiday observed in this year's week stays in bounds.
        end_of_year = date(2021, 12, 31)
        plan, = dukascopy_silver_holiday_risks(end_of_year, end_of_year)
        self.assertIn("2021-12-31 OPM observed New Year's Day", plan.calendar_source)

    def test_dated_broker_flags_are_opt_in_and_never_assert_shortened_hours(self):
        plans = dukascopy_silver_holiday_risks(date(2025, 1, 3), date(2026, 1, 2))
        risks = {p.week_end: p for p in plans}
        for friday, notice in ((date(2025, 1, 10), "Carter"), (date(2025, 4, 18), "Easter"),
                               (date(2025, 4, 25), "Easter"), (date(2025, 11, 28), "Thanksgiving trading breaks"),
                               (date(2025, 12, 26), "Christmas/New Year"), (date(2026, 1, 2), "Christmas/New Year")):
            plan = risks[friday]
            self.assertEqual(plan.status, "unverified")
            self.assertFalse(plan.intervals)
            self.assertIn(notice, plan.calendar_source)
            self.assertIn("dukascopy.com", plan.calendar_source)
            self.assertEqual(plan.scheduled_close.astimezone(NY).hour, 17)
        friday = date(2025, 11, 28)
        recurring, = dukascopy_silver_weeks(friday, friday)
        filtered, = dukascopy_silver_weeks(friday, friday, exceptions=plans)
        self.assertEqual(recurring.status, "regular")
        self.assertEqual(filtered, risks[friday])
