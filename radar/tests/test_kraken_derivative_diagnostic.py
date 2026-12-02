"""Offline synthetic cases; actual provider retrieval is a separate diagnostic."""
import importlib.util
from pathlib import Path
import unittest
from datetime import datetime, timezone

spec = importlib.util.spec_from_file_location("kraken_diag", Path(__file__).resolve().parents[1]/"scripts"/"kraken_derivative_diagnostic.py")
k = importlib.util.module_from_spec(spec)
spec.loader.exec_module(k)
END = 1800000000
START = END-k.DAY-k.STEP


def oi_fixture():
    ts=list(range(START,END+k.STEP,k.STEP))
    rows=[[100,110,90,100] for _ in ts]
    rows[-2]=[100,125,90,120]
    rows[-1]=[100,1000,90,999]  # open bar must not be used
    return {"errors":[],"result":{"timestamp":ts,"more":False,"data":rows}}


def iso(ms):
    return datetime.fromtimestamp(ms/1000,timezone.utc).isoformat()


def funding_fixture():
    last=(END*1000)//3600000*3600000
    server=last+12345
    rates=[{"timestamp":iso(t),"relativeFundingRate":0.0001,
            "fundingRate":999} for t in range(last-23*3600000,last+1,3600000)]
    return {"result":"success","serverTime":iso(server),"rates":rates},server


class KrakenDiagnosticTests(unittest.TestCase):
    def test_same_native_oi_close_fields_24h_apart(self):
        p=oi_fixture()
        r=k.oi_observation(p,END)
        self.assertAlmostEqual(r["native_oi_change_pct"],20)
        self.assertEqual(r["coverage_buckets"],289)
        self.assertEqual(r["native_oi_after"],120)
        self.assertEqual(r["native_unit"],"UNVERIFIED_NO_USD_CONVERSION")
        p["result"]["timestamp"]=[t*1000 for t in p["result"]["timestamp"]]
        self.assertEqual(k.oi_observation(p,END),r)

    def test_incomplete_and_bad_grid_fail_closed(self):
        for case in ("more","error","gap","duplicate","mixed","invalid_ohlc"):
            p=oi_fixture()
            r=p["result"]
            if case=="more":r["more"]=True
            elif case=="error":p["errors"]=["synthetic"]
            elif case=="gap":
                r["data"].pop(5);r["timestamp"].pop(5)
            elif case=="duplicate":r["timestamp"][5]=r["timestamp"][4]
            elif case=="mixed":r["timestamp"][5]*=1000
            else:r["data"][5]=[100,90,110,100]
            with self.subTest(case=case), self.assertRaises(ValueError):
                k.oi_observation(p,END)

    def test_hourly_relative_not_absolute_or_predicted_rate(self):
        p,server=funding_fixture()
        r=k.settled_funding(p,server+100,server-100)
        self.assertAlmostEqual(r["relative_rate_last_hour_pct"],.01)
        self.assertAlmostEqual(r["relative_rate_24h_sum_pct"],.24)
        self.assertEqual(r["settlement_count"],24)
        for case in ("gap","future","duplicate","not_hourly","server_clock"):
            p,server=funding_fixture()
            if case=="gap":p["rates"].pop(5)
            elif case=="future":p["rates"][-1]["timestamp"]=iso(server+1)
            elif case=="duplicate":p["rates"][4]=p["rates"][5]
            elif case=="not_hourly":p["rates"][4]["timestamp"]=iso(k.utc_ms(p["rates"][4]["timestamp"])+300000)
            else:p["serverTime"]=iso(server+200)
            with self.subTest(case=case), self.assertRaises(ValueError):
                k.settled_funding(p,server+100,server-100)


if __name__=="__main__":
    unittest.main()
