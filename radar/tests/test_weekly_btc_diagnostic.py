"""Research proxy price calculations: synthetic fixtures, never live evidence."""
import unittest
from scripts.weekly_btc_diagnostic import calculate, calculate_daily, DAY, WEEK


class WeeklyDailyPriceDiagnosticTests(unittest.TestCase):
    def test_completed_daily_and_weekly_cutoffs_differ(self):
        week_cutoff = 260*WEEK
        daily_cutoff = week_cutoff+2*DAY
        days = {i*DAY: float(i+1) for i in range(1822)}
        weeks = {t: days[t+6*DAY] for t in range(0,week_cutoff,WEEK)}
        a = calculate(weeks,week_cutoff)
        b = calculate_daily(days,daily_cutoff)
        self.assertEqual(a["last_close"],1820)
        self.assertEqual(b["daily_last_close"],1822)
        self.assertEqual(b["sma200d"],1722.5)
        self.assertEqual(a["completed_weeks"],260)
        self.assertEqual(len(b["daily_bars_sha256"]),64)

    def test_stale_or_missing_or_future_bar_is_rejected(self):
        cutoff = 202*DAY
        days = {i*DAY: float(i+1) for i in range(202)}
        for t in (DAY,201*DAY):
            broken = dict(days)
            del broken[t]
            with self.assertRaises(ValueError):
                calculate_daily(broken,cutoff)
        with self.assertRaises(ValueError):
            calculate_daily({**days,cutoff:203.0},cutoff)

    def test_hash_is_order_independent_and_value_sensitive(self):
        cutoff = 200*DAY
        days = {i*DAY: 1.0 for i in range(200)}
        a = calculate_daily(days,cutoff)
        b = calculate_daily(dict(reversed(list(days.items()))),cutoff)
        self.assertEqual(a["daily_bars_sha256"],b["daily_bars_sha256"])
        days[0] = 2.0
        self.assertNotEqual(a["daily_bars_sha256"],calculate_daily(days,cutoff)["daily_bars_sha256"])


if __name__ == "__main__":
    unittest.main()
