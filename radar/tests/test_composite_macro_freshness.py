"""Synthetic component-clock regressions for existing Source Gate policies."""
from datetime import datetime, timedelta, timezone
import unittest

from crt_radar.source_gate_runner import (
    _assert_parsed_fresh, ContractViolation, StaleData,
    parse_macro_context, parse_rates_context, parse_credit_liquidity_context,
    default_registry_path,
)
from crt_radar.source_registry import SourceRegistry

NOW = datetime(2026, 11, 20, 12, tzinfo=timezone.utc)
MS = int(NOW.timestamp()*1000)
REGISTRY = SourceRegistry.load(default_registry_path())


def csv_history(series, count, last_day, initial=100.0):
    days = [(last_day-timedelta(days=count-1-i)).date().isoformat() for i in range(count)]
    return "observation_date,"+series+"\n"+"\n".join(
        f"{day},{initial+i/100}" for i,day in enumerate(days))


class CompositeMacroFreshnessTests(unittest.TestCase):
    def check(self, family, parsed):
        _assert_parsed_fresh(parsed, spec=REGISTRY.by_input_family(family), now_ms=MS)

    def test_recent_effr_cannot_refresh_old_core_pce(self):
        payload = dict(core_cpi=csv_history("CPILFESL", 13, NOW),
            unemployment=csv_history("UNRATE", 15, NOW, 4),
            effr=csv_history("EFFR", 2, NOW, 4),
            core_pce=csv_history("PCEPILFE", 13, NOW-timedelta(days=90)))
        result = parse_macro_context(payload)
        with self.assertRaisesRegex(StaleData, "PCEPILFE"):
            self.check("MACRO_CONTEXT",result)
        payload["core_pce"] = csv_history("PCEPILFE", 13, NOW-timedelta(days=25))
        self.check("MACRO_CONTEXT",parse_macro_context(payload))

    def test_recent_nominal_yield_cannot_refresh_old_real_yield(self):
        payload = dict(broad_usd=csv_history("DTWEXBGS", 21, NOW),
            real_10y=csv_history("DFII10", 21, NOW-timedelta(days=15), 2),
            nominal_2y=csv_history("DGS2", 21, NOW, 4))
        with self.assertRaisesRegex(StaleData, "real_10y_yield_pct"):
            self.check("RATES_CONTEXT",parse_rates_context(payload))
        payload["real_10y"] = csv_history("DFII10", 21, NOW-timedelta(days=2), 2)
        parsed = parse_rates_context(payload)
        self.check("RATES_CONTEXT",parsed)
        del parsed["level_observed_at_ms"]["real_10y_yield_pct"]
        with self.assertRaises(ContractViolation):
            self.check("RATES_CONTEXT",parsed)

    def test_recent_stablecoin_supply_cannot_refresh_old_credit_spread(self):
        now = MS//1000
        def stablecoin():
            return [{"date":now-30*86400,"totalCirculatingUSD":{"peggedUSD":100}},
                    {"date":now,"totalCirculatingUSD":{"peggedUSD":110}}]
        payload = dict(usdt=stablecoin(),usdc=stablecoin(),
            high_yield_oas=csv_history("BAMLH0A0HYM2",21,NOW-timedelta(days=15),3))
        with self.assertRaisesRegex(StaleData,"BAMLH0A0HYM2"):
            self.check("CREDIT_LIQUIDITY_CONTEXT",parse_credit_liquidity_context(payload))
        payload["high_yield_oas"] = csv_history("BAMLH0A0HYM2",21,NOW-timedelta(days=2),3)
        self.check("CREDIT_LIQUIDITY_CONTEXT",parse_credit_liquidity_context(payload))


if __name__ == "__main__":
    unittest.main()
