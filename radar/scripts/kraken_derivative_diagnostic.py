"""Public-only qualification diagnostic for the existing Kraken PF_XBTUSD candidate.

No formal L4 input, cross-venue substitution, score, forecast or trade.
Retain original bytes and acquisition clock. Only dimensionless OI changes
and explicitly hourly historical relative funding rates are interpreted.
Liquidation quantity units and direction remain unresolved.
"""
from __future__ import annotations

import hashlib
import json
import math
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

SYMBOL = "PF_XBTUSD"
BASE = "https://futures.kraken.com/api/charts/v1/analytics/" + SYMBOL
FUNDING = "https://futures.kraken.com/derivatives/api/v3/historical-funding-rates"
STEP = 300
DAY = 86400


def number(value):
    if isinstance(value, bool) or value is None:
        raise ValueError("MISSING_NUMBER")
    v = float(value)
    if not math.isfinite(v):
        raise ValueError("NONFINITE_NUMBER")
    return v


def utc_ms(value):
    t = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if t.utcoffset() is None:
        raise ValueError("TIMEZONE_REQUIRED")
    return int(t.timestamp() * 1000)


def buckets(payload, start, end):
    """Exact grid including the previous completed 5m bucket."""
    if payload.get("errors") != [] or payload["result"].get("more") is not False:
        raise ValueError("API_ERRORS_OR_INCOMPLETE_PAGE")
    result = payload["result"]
    ts, data = result["timestamp"], result["data"]
    if not isinstance(ts, list) or not ts or not isinstance(data, list) or len(ts) != len(data):
        raise ValueError("ARRAY_LENGTH_MISMATCH")
    if any(type(t) is not int or t <= 0 for t in ts):
        raise ValueError("NONINTEGER_TIMESTAMP")
    millis = [t >= 10**12 for t in ts]
    if any(millis) and not all(millis):
        raise ValueError("MIXED_TIME_UNITS")
    if all(millis):
        if any(t % 1000 for t in ts):
            raise ValueError("SUBSECOND_TIMESTAMP")
        ts = [t//1000 for t in ts]
    if len(set(ts)) != len(ts) or any(t % STEP for t in ts):
        raise ValueError("DUPLICATE_OR_MISALIGNED_BUCKET")
    # A bucket starting at end is still open; never include its value.
    if any(t < start or t > end for t in ts):
        raise ValueError("OUT_OF_REQUEST_WINDOW")
    rows = {t:v for t,v in zip(ts,data) if t < end}
    if set(rows) != set(range(start,end,STEP)):
        raise ValueError("INCOMPLETE_COMPLETED_GRID")
    return rows


def oi_observation(payload, end):
    start = end - DAY - STEP
    rows = buckets(payload, start, end)
    closes = {}
    for t, raw in rows.items():
        if not isinstance(raw,list) or len(raw) != 4:
            raise ValueError("OHLC_SHAPE_REQUIRED")
        o,h,l,c = map(number,raw)
        if min(o,h,l,c) < 0 or not l <= min(o,c) <= max(o,c) <= h:
            raise ValueError("INVALID_OHLC")
        closes[t] = c
    before, after = closes[start], closes[end-STEP]
    if before <= 0:
        raise ValueError("POSITIVE_OI_BASE_REQUIRED")
    change = number(100*(after/before-1))
    return {"qualification":"RESEARCH_ONLY",
            "basis":"SAME_NATIVE_OHLC_CLOSE_FIELD_24H_APART",
            "first_bucket_s":start,"last_bucket_s":end-STEP,
            "native_oi_change_pct":change,
            "native_unit":"UNVERIFIED_NO_USD_CONVERSION",
            "native_oi_before":before,"native_oi_after":after,
            "coverage_buckets":len(rows),
            "formal_l4_authority":"NONE"}


def settled_funding(payload, retrieved_ms, request_started_ms):
    if payload.get("result") != "success":
        raise ValueError("FUNDING_API_ERROR")
    server = utc_ms(payload["serverTime"])
    if not request_started_ms <= server <= retrieved_ms:
        raise ValueError("SERVER_CLOCK_OUTSIDE_ACQUISITION")
    rows = {}
    for row in payload["rates"]:
        t = utc_ms(row["timestamp"])
        if t > server:
            raise ValueError("FUTURE_SETTLEMENT")
        if t < server-25*3600000:
            continue
        if t % 3600000 or t in rows:
            raise ValueError("NONHOURLY_OR_DUPLICATE_SETTLEMENT")
        rows[t] = number(row["relativeFundingRate"])
    if not rows:
        raise ValueError("NO_RECENT_SETTLEMENT")
    last = max(rows)
    if not 0 <= server-last < 2*3600000:
        raise ValueError("LAST_SETTLEMENT_NOT_RECENT")
    times = list(range(last-23*3600000,last+1,3600000))
    if any(t not in rows for t in times):
        raise ValueError("INCOMPLETE_24_HOURLY_SETTLEMENTS")
    return {"qualification":"RESEARCH_ONLY",
            "basis":"ACTUAL_REPORTED_HOURLY_RELATIVE_FUNDING",
            "first_settlement_ms":times[0],"last_settlement_ms":last,
            "relative_rate_last_hour_pct":number(100*rows[last]),
            "relative_rate_24h_sum_pct":number(100*math.fsum(rows[t] for t in times)),
            "settlement_count":24,"formal_l4_authority":"NONE",
            "limitation":"SUM_NOT_COMPOUNDED_RETURN_OR_8H_RATE"}


def collect(root: Path):
    root.mkdir(parents=True,exist_ok=True)
    end = int(time.time())//STEP*STEP
    start = end-DAY-STEP
    out = {"scope":"KRAKEN_PF_XBTUSD_ONLY","formal_l4_authority":"NONE",
           "action_output":"NONE","families":{}}
    for name in ("open-interest","historical-funding","liquidation-volume"):
        url = (FUNDING+"?"+urllib.parse.urlencode({"symbol":SYMBOL})
               if name=="historical-funding" else BASE+"/"+name+"?"+
               urllib.parse.urlencode({"since":start,"to":end,"interval":STEP}))
        entry = {"qualification":"BLOCKED","source_url":url,
                 "request_started_ms":int(time.time()*1000)}
        try:
            with urllib.request.urlopen(urllib.request.Request(url,headers={
                    "User-Agent":"CRT read-only public source diagnostic",
                    "Accept":"application/json"}),timeout=25) as response:
                raw = response.read(24*1024*1024+1)
                entry["http_status"] = response.status
            entry["retrieved_at_ms"] = int(time.time()*1000)
            if len(raw)>24*1024*1024:
                raise ValueError("RESPONSE_SIZE_LIMIT")
            entry["raw_sha256"] = hashlib.sha256(raw).hexdigest()
            with (root/(name+".json")).open("xb") as f:
                f.write(raw)
            payload = json.loads(raw)
            if name=="open-interest":
                entry.update(oi_observation(payload,end))
            elif name=="historical-funding":
                entry.update(settled_funding(payload,entry["retrieved_at_ms"],entry["request_started_ms"]))
            else:
                rows = buckets(payload,start,end)
                if any(number(v)<0 for v in rows.values()):
                    raise ValueError("NEGATIVE_LIQUIDATION_VOLUME")
                entry.update(reason="LIQUIDATION_UNIT_AND_SIDE_UNPROVEN",
                             completed_bucket_count=len(rows),
                             native_amount=None,long_usd=None,short_usd=None)
            entry["validated_at_ms"] = int(time.time()*1000)
        except (OSError,ValueError,TypeError,KeyError,OverflowError,AttributeError) as exc:
            entry.update(qualification="BLOCKED",reason=type(exc).__name__+":"+str(exc)[:180])
            if isinstance(exc,urllib.error.HTTPError):
                entry["http_status"] = exc.code
        out["families"][name] = entry
    return out


if __name__=="__main__":
    import sys
    root=Path(sys.argv[1])
    result=collect(root)
    with (root/"index.json").open("x",encoding="utf-8") as f:
        json.dump(result,f,ensure_ascii=False,allow_nan=False)
    print(json.dumps(result,ensure_ascii=False,allow_nan=False))
