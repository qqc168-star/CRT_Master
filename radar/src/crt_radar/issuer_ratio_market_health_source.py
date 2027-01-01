from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import time
import urllib.request

from datetime import datetime, timezone
from html.parser import HTMLParser
from html import unescape
from pathlib import Path
from typing import Any
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

from .mstr_asst_market_health_runtime import seal_runtime_source
from .mstr_asst_market_health import issuer_ratio_observation


SEC_SUBMISSIONS = "https://data.sec.gov/submissions"
SEC_ARCHIVES = "https://www.sec.gov/Archives/edgar/data"

ASSETS = {
    "MSTR": {
        "cik": "0001050446",
        "forms": {"FWP", "8-K", "8-K/A"},
    },
    "ASST": {
        "cik": "0001920406",
        "forms": {"8-K", "8-K/A"},
    },
}

NY = ZoneInfo("America/New_York")

# Explicit research-only aliases; never trust redirects or arbitrary domains.
STRATEGY_SHARES_URLS = ('https://www.strategy.com/shares', 'https://www.strategy.com/zh/shares')
STRATEGY_NOTES_URL = 'https://www.strategy.com/notes'


class _LedgerTable(HTMLParser):
    """Keep cells within their own table/row; totals are not observations."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[list[list[str]]] = []
        self.table: list[list[str]] | None = None
        self.row: list[str] | None = None
        self.cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag == "table":
            if self.table is not None:
                raise ValueError("nested Ledger table is unsupported")
            self.table = []
        elif tag == "tr" and self.table is not None:
            self.row = []
        elif tag in {"td", "th"} and self.row is not None:
            self.cell = []

    def handle_data(self, data: str) -> None:
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag in {"td", "th"} and self.cell is not None:
            self.row.append(re.sub(r"\s+", " ", "".join(self.cell)).strip())
            self.cell = None
        elif tag == "tr" and self.row is not None:
            self.table.append(self.row)
            self.row = None
        elif tag == "table" and self.table is not None:
            self.tables.append(self.table)
            self.table = None


def parse_strategy_ledger(raw: bytes, *, source_url: str,
                          retrieved_at_ms: int) -> list[dict[str, Any]]:
    parser = _LedgerTable()
    parser.feed(raw.decode("utf-8", errors="strict"))
    required = ("Count", "Reported", "BTC", "ADSO ('000)")
    matches = [(table, row) for table in parser.tables for row in table
               if all(row.count(name) == 1 for name in required)]
    if len(matches) != 1:
        raise ValueError("Ledger requires one unambiguous Reported/BTC/ADSO table")
    table, header = matches[0]
    indexes = [header.index(name) for name in required]
    digest = hashlib.sha256(raw).hexdigest()
    observations: dict[str, dict[str, Any]] = {}
    for row in table:
        if len(row) <= max(indexes):
            continue
        count, reported, btc_text, adso_text = [row[index] for index in indexes]
        if not count.isdecimal() or not reported:
            continue  # Headers and totals cannot supply a paired observation.
        reported_dt = datetime.strptime(reported, "%m/%d/%Y").replace(tzinfo=timezone.utc)
        reported_ms = int(reported_dt.timestamp() * 1000)
        if reported_ms > retrieved_at_ms:
            raise ValueError("Ledger reported date is in the future")
        if btc_text in {"", "-", "—"} or adso_text in {"", "-", "—"}:
            continue  # Earlier history may not publish ADSO.
        if not all(re.fullmatch(r"\d+(?:,\d{3})*(?:\.\d+)?", text)
                   for text in (btc_text, adso_text)):
            raise ValueError("Ledger paired BTC/ADSO numeric schema invalid")
        btc = float(btc_text.replace(",", ""))
        shares = float(adso_text.replace(",", "")) * 1000
        if btc <= 0 or shares <= 0:
            raise ValueError("Ledger paired BTC/ADSO must be positive")
        date_text = reported_dt.date().isoformat()
        observation = {
            "reported_date": date_text,
            "reported_at_ms": reported_ms,
            "btc_holdings": btc,
            "diluted_shares": shares,
            "btc_per_diluted_share": btc / shares,
            "retrieved_at_ms": retrieved_at_ms,
            "first_seen_at_ms": retrieved_at_ms,
            "source_url": source_url,
            "evidence_hash": digest,
        }
        if date_text in observations and observations[date_text] != observation:
            raise ValueError("Ledger conflicting observations for one reported date")
        observations[date_text] = observation
    return sorted(observations.values(), key=lambda row: row["reported_date"])


def build_ledger_ratio_data(history: list[dict[str, Any]]) -> dict[str, Any]:
    if len(history) < 2:
        raise ValueError("MSTR Ledger requires two valid reported observations")
    ordered = sorted(history, key=lambda row: row["reported_date"])
    if len({row["reported_date"] for row in ordered}) != len(ordered):
        raise ValueError("Ledger reported dates must be unique")
    previous, current = ordered[-2:]
    return {
        **{f"{prefix}_{key}": value for prefix, row in
           (("previous", previous), ("current", current)) for key, value in row.items()},
        "source_role": "PRIMARY_OFFICIAL_MSTR_BTC_ADSO_HISTORY",
        "time_semantic": "REPORTED_OBSERVATION_NOT_EFFECTIVE_TIME",
        "reported_at_rule": "REPORTED_DATE_UTC_MIDNIGHT_SORT_KEY_ONLY",
        "comparison_horizon": "ADJACENT_REPORTED_OBSERVATIONS",
        "ct_binding_state": "NOT_CT_BOUND",
        "ct_blocker": "ADSO_EFFECTIVE_TIME_UNRESOLVED",
        "wake_authority": "OBSERVATION_ONLY",
        "machine_execution": "FORBIDDEN",
        "semantic_source_url": "https://www.strategy.com/notes",
        "semantic_authority": "METRIC_SEMANTIC_AUTHORITY",
        "sec_authority": "DISCLOSURE_AND_CAPITAL_EVENT_AUTHORITY",
    }


def parse_strategy_shares(raw: bytes, notes: bytes, *, retrieved_at_ms: int) -> list[dict[str, Any]]:
    """Dated ADSO research facts, never a reconstructed disclosure clock/FDSO.

    Reuse issuer table coordinates: ADSO/FDSO may have the same date header.
    The issuer's rounded thousands are preserved, not treated as exact shares.
    """
    from .issuer_disclosure_tables import _Tables, _number

    text = re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", raw.decode("utf-8"))))
    semantic = re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", notes.decode("utf-8"))))
    for phrase in ("all outstanding convertible notes and convertible preferred stock",
                   "all outstanding stock option awards",
                   "all outstanding restricted stock units and performance stock units"):
        if phrase not in text or phrase not in semantic:
            raise ValueError("ADSO_DEFINITION_UNPROVEN")
    if ("as of the dates presented" not in text or "not calculated using the treasury" not in text
            or "Shares Outstanding (in '000s)" not in text):
        raise ValueError("ADSO_DATE_SCOPE_OR_UNITS_UNPROVEN")
    parser = _Tables()
    parser.feed(raw.decode("utf-8"))
    tables = [t for t in parser.tables if any(label == "ADSO" for row in t['rows'] for _, _, label in row)]
    if len(tables) != 1 or tables[0]['invalid']:
        raise ValueError("ADSO_TABLE_AMBIGUOUS")
    rows = tables[0]['rows']
    groups = [(a, b) for row in rows for a, b, label in row if label == 'ADSO']
    date_rows = [row for row in rows if sum(bool(re.fullmatch(r"\d{2}/\d{2}/\d{4}", t)) for _, _, t in row) >= 2]
    btc_rows = [row for row in rows if row and row[0][2] == 'Total BTC']
    share_rows = [row for row in rows if row and re.fullmatch(r'ADSO\s*\(3\)\s*/\s*FDSO\s*\(4\)', row[0][2])]
    if not (len(groups) == len(date_rows) == len(btc_rows) == len(share_rows) == 1):
        raise ValueError("ADSO_COLUMNS_AMBIGUOUS")
    result = []
    for start, end, date in date_rows[0]:
        if not re.fullmatch(r"\d{2}/\d{2}/\d{4}", date) or not groups[0][0] <= start < end <= groups[0][1]:
            continue
        dt = datetime.strptime(date, '%m/%d/%Y').replace(tzinfo=timezone.utc)
        if int(dt.timestamp() * 1000) > retrieved_at_ms:
            raise ValueError("ADSO_AS_OF_IN_FUTURE")
        btc, thousands = _number(btc_rows[0], start, end), _number(share_rows[0], start, end)
        if (btc is None or thousands is None or not all(math.isfinite(v) and v > 0 for v in (btc, thousands))
                or not math.isfinite(thousands * 1000)):
            raise ValueError("ADSO_PAIRED_FACT_INVALID")
        components = {row[0][2]: _number(row, start, end) for row in rows
                      if row and ('Convert Shares @' in row[0][2] or row[0][2] in
                          ('Class A', 'Class B', 'Options Outstanding', 'RSU/PSU Unvested'))}
        result.append(dict(as_of_date=dt.date().isoformat(), date_precision='DAY',
            btc_holdings=btc, diluted_shares=thousands * 1000,
            btc_per_diluted_share=btc / (thousands * 1000),
            share_basis='STRATEGY_ADSO_ALL_ASSUMED_CONVERSIONS',
            share_precision='ISSUER_ROUNDED_THOUSANDS', components_in_thousands=components))
    dates = [row['as_of_date'] for row in result]
    if len(dates) < 2 or dates != sorted(set(dates)):
        raise ValueError("ADSO_DATES_NOT_UNIQUE_INCREASING")
    return result


def _archived_strategy_shares(root: Path, as_of_ms: int, path: Path) -> list[dict[str, Any]]:
    """Read only immutable receipts. Unknown public release time stays unknown."""
    observations = []
    receipt = json.loads(path.read_text(encoding='utf-8-sig'))
    if not isinstance(receipt, dict):
        raise ValueError('SHARES_RECEIPT_INVALID')
    evidence = {}
    for name in ('shares', 'notes'):
        entry = receipt.get(name, {})
        if not isinstance(entry, dict):
            raise ValueError('SHARES_RECEIPT_INVALID')
        digest = entry.get('sha256', '')
        retrieved, first_seen = entry.get('retrieved_at_ms'), entry.get('first_seen_at_ms')
        allowed = STRATEGY_SHARES_URLS if name == 'shares' else (STRATEGY_NOTES_URL,)
        if (entry.get('source_url') not in allowed
                or entry.get('http_status') != 200 or not isinstance(digest, str)
                or not re.fullmatch('[a-f0-9]{64}', digest)
                or type(retrieved) is not int or type(first_seen) is not int
                or not 0 < first_seen <= retrieved <= as_of_ms):
            raise ValueError('SHARES_SOURCE_OR_LOCAL_VISIBILITY_INVALID')
        raw = (root / 'shares-raw' / (name + '-' + digest + '.html')).read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest or len(raw) != entry.get('length'):
            raise ValueError('SHARES_RAW_HASH_OR_LENGTH_MISMATCH')
        evidence[name] = dict(entry, raw=raw)
    rows = parse_strategy_shares(evidence['shares']['raw'], evidence['notes']['raw'],
                                 retrieved_at_ms=evidence['shares']['retrieved_at_ms'])
    previous, current = rows[-2:]
    observations.append(dict(claim='DATED_ADSO_RESEARCH_OBSERVATION',
        qualification='RESEARCH_ONLY', ct_binding_state='NOT_CT_BOUND',
        as_of_date_state='SOURCE_BOUND', dilution_scope_state='ISSUER_DECLARED_ADSO_RESEARCH_ONLY',
        formal_valuation_state='BLOCKED', disclosure_time=None,
        public_availability_state='UNPROVEN', time_semantic='RETROSPECTIVE_AS_OF_DATE_NOT_DISCLOSURE_TIME',
        source_evidence={key: {k: v for k, v in entry.items() if k != 'raw'}
                         for key, entry in evidence.items()},
        observations=rows, previous=previous, current=current,
        btc_per_diluted_share_change_pct=(current['btc_per_diluted_share'] / previous['btc_per_diluted_share'] - 1) * 100,
        limitations=['PUBLIC_DISCLOSURE_TIME_UNPROVEN', 'ROUNDED_ADSO_NOT_EXACT_SHARE_COUNT',
                     'ASSUMED_CONVERSION_NOT_ACTUAL_DEBT_EXTINGUISHMENT',
                     'NOT_RESIDUAL_VALUE_OR_FORMAL_MNAV'], action_output='NONE'))
    return observations


def _capture_strategy_html(url: str, directory: Path, name: str) -> tuple[dict, bytes]:
    """Retain actual bytes and the local capture clock, not a publication clock."""
    request = urllib.request.Request(url, headers={
        "User-Agent": "CRT-Radar read-only source gate",
        "Accept": "text/html", "Accept-Encoding": "identity",
        "Cache-Control": "no-cache",
    })
    with urllib.request.urlopen(request, timeout=20) as response:
        content_type = response.headers.get("Content-Type", "")
        if (response.status != 200 or response.geturl() != url
                or not content_type.lower().startswith("text/html")):
            raise ValueError("STRATEGY_SHARES_TRANSPORT_INVALID")
        raw = response.read()
    retrieved = int(time.time() * 1000)
    digest = hashlib.sha256(raw).hexdigest()
    path = directory / f"{name}-{digest}.html"
    try:
        with path.open("xb") as handle:
            handle.write(raw)
    except FileExistsError:
        if path.read_bytes() != raw:
            raise ValueError("SHARES_ARCHIVE_CONFLICT")
    return dict(source_url=url, http_status=200, content_type=content_type,
                sha256=digest, length=len(raw), retrieved_at_ms=retrieved,
                first_seen_at_ms=retrieved), raw


def capture_strategy_shares_archive(
    root: str | Path, *, expected_date: str, expected_btc: float
) -> dict:
    """Research-only raw acquisition. Caller supplies a checked SEC anchor.

    The anchor is a rejection check, not a self-certified SEC receipt.
    No forward fill, effective-time inference or formal qualification.
    All successfully fetched raw pages are retained, including stale variants.
    """
    if (not isinstance(expected_date, str)
            or datetime.strptime(expected_date, "%Y-%m-%d").date().isoformat() != expected_date
            or type(expected_btc) not in (int, float)
            or not math.isfinite(expected_btc) or expected_btc <= 0):
        raise ValueError("SHARES_EXPECTED_ANCHOR_INVALID")
    directory = Path(root) / "shares-raw"
    directory.mkdir(parents=True, exist_ok=True)
    observations, errors, matched, raw_captures = [], [], [], []
    notes, note_raw = None, None
    try:
        notes, note_raw = _capture_strategy_html(STRATEGY_NOTES_URL, directory, "notes")
    except (ValueError, OSError, UnicodeError) as exc:
        errors.append(dict(source_url=STRATEGY_NOTES_URL, reason=type(exc).__name__,
                           http_status=getattr(exc, "code", None)))
    for url in STRATEGY_SHARES_URLS:
        try:
            entry, raw = _capture_strategy_html(url, directory, "shares")
            raw_captures.append(entry)
            if note_raw is None:
                # Independent byte capture is still useful; qualification is not.
                continue
            rows = parse_strategy_shares(raw, note_raw, retrieved_at_ms=entry["retrieved_at_ms"])
            current = rows[-1]
            observations.append(dict(**entry, current=current))
            if current["as_of_date"] == expected_date and current["btc_holdings"] == expected_btc:
                matched.append((entry, rows))
        except (ValueError, OSError, UnicodeError) as exc:
            errors.append(dict(source_url=url, reason=type(exc).__name__,
                               detail=str(exc), http_status=getattr(exc, "code", None)))
    result = dict(state="BLOCKED", formal_valuation_state="BLOCKED",
        qualification="RESEARCH_ONLY", expected_anchor=dict(as_of_date=expected_date,
        btc_holdings=expected_btc, authority="CALLER_SUPPLIED_CROSS_CHECK_NOT_SEC_RECEIPT"),
        observations=observations, raw_captures=raw_captures, errors=errors,
        notes=notes, action_output="NONE")
    if note_raw is None:
        result["reason"] = "SHARES_SEMANTIC_SOURCE_UNAVAILABLE"
    elif any(r["current"]["as_of_date"] > expected_date for r in observations):
        result["reason"] = "SHARES_EXPECTED_ANCHOR_SUPERSEDED"
    elif any(r["current"]["as_of_date"] == expected_date
             and r["current"]["btc_holdings"] != expected_btc for r in observations):
        result["reason"] = "SHARES_SAME_DATE_BTC_CONFLICT"
    elif not matched:
        result["reason"] = "SHARES_EXPECTED_ANCHOR_NOT_FOUND"
    elif any(rows[-1] != matched[0][1][-1] for _, rows in matched):
        result["reason"] = "SHARES_SAME_DATE_SCOPE_OR_VALUE_CONFLICT"
    else:
        entry, rows = max(matched, key=lambda pair: pair[0]["retrieved_at_ms"])
        result.update(state="RESEARCH_AVAILABLE", reason="SOURCE_BOUND_DATE_ONLY",
            shares=entry, current=rows[-1])
        # The existing archive reader verifies hashes/length and re-parses.
        # Exclusive receipt creation prevents overwriting an earlier capture.
        receipt = directory / f"retrieval-{entry['retrieved_at_ms']}-{entry['sha256']}.json"
        with receipt.open("x", encoding="utf-8") as handle:
            json.dump(result, handle, indent=2, ensure_ascii=False)
    return result


def _reported_strive_all_dilutive_scope(text: str) -> str | None:
    """Recognize current issuer wording without assuming warrant completeness."""
    pattern = (r"Assumed Fully Diluted Shares Outstanding represents "
               r"(Effective Common Shares Outstanding plus shares underlying "
               r"all potentially dilutive securities, including options and unvested employee stock awards)\.")
    matches = list(re.finditer(pattern, text, re.I))
    return matches[0].group(1) if len(matches) == 1 else None


def _reported_strive_settled_btc(text: str, *, disclosed: int) -> dict | None:
    """Recognize an explicit completed settlement, never a projected purchase."""
    if not re.search(r"Amendment No\.\s*\d+ on Form 8-K/A", text, re.I):
        return None
    pattern = (r"on (" + DATE_RE + r"),\s*the Company settled the previously reported purchase of "
               r"approximately\s+" + NUMBER + r"\s+bitcoin[^.]*?(?:\.[0-9]+[^.]*?)?\.\s*"
               r"Following this transaction, the Company holds\s+(?P<total>" + NUMBER + r")\s+bitcoin")
    matches = list(re.finditer(pattern, text, re.I))
    if len(matches) != 1:
        return None
    match = matches[0]
    at = _date_ms(match)
    value = _scale(match.group("total"))
    if at > disclosed or not math.isfinite(value) or value <= 0:
        return None
    return dict(effective_at_ms=at, btc_holdings=value,
                qualification="SOURCE_BOUND_REPORTED_SETTLED",
                formal_valuation_state="BLOCKED", active_for_calculation=False)


def collect_ledger_states(*, raw_archive_dir: Path | None = None) -> list[dict[str, Any]]:
    contract_path = Path(__file__).resolve().parents[2] / "CONFIG" / "MSTR_ASST_MARKET_HEALTH_SOURCE_V0.1.json"
    contract = json.loads(contract_path.read_text(encoding="utf-8"))
    url = contract["sources"]["issuer_btc_per_diluted_share"]["MSTR"]["ledger"]["source_url"]
    # The private SEC contact identity is never sent to an issuer or CDN.
    request = urllib.request.Request(url, headers={
        "User-Agent": "CRT-Radar/0.4-RC1 read-only source gate",
        "Accept": "text/html", "Accept-Encoding": "identity",
    })
    with urllib.request.urlopen(request, timeout=20) as response:
        if response.status != 200 or response.geturl() != url:
            raise ValueError("Ledger transport requires direct HTTP 200")
        content_type = response.headers.get("Content-Type", "")
        if not content_type.lower().startswith("text/html"):
            raise ValueError("Ledger transport requires HTML")
        raw = response.read()
    retrieved = int(time.time() * 1000)
    digest = hashlib.sha256(raw).hexdigest()
    if raw_archive_dir is not None:
        raw_archive_dir.mkdir(parents=True, exist_ok=True)
        (raw_archive_dir / f"ledger-{digest}.html").write_bytes(raw)
        (raw_archive_dir / f"retrieval-{retrieved}.json").write_text(json.dumps({
            "source_url": url, "http_status": 200, "content_type": content_type,
            "evidence_hash": digest, "retrieved_at_ms": retrieved,
            "first_seen_at_ms": retrieved,
        }, indent=2), encoding="utf-8")
    return parse_strategy_ledger(raw, source_url=url, retrieved_at_ms=retrieved)

MONTHS = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}

DATE_RE = (
    r"(?P<month>"
    + "|".join(sorted(MONTHS, key=len, reverse=True))
    + r")\.?\s+"
    r"(?P<day>\d{1,2}),\s+"
    r"(?P<year>20\d{2})"
)

NUMBER = r"\d[\d,]*(?:\.\d+)?"
SCALE = r"(?:thousand|million|billion|[KMB])"


class _HTMLText(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        if data:
            self.parts.append(data)


def _plain(raw: bytes) -> str:
    parser = _HTMLText()
    parser.feed(raw.decode("utf-8", errors="replace"))
    return re.sub(r"\s+", " ", " ".join(parser.parts)).strip()


def _scale(raw: str, scale: str | None = None) -> float:
    value = float(raw.replace(",", ""))

    if not scale:
        return value

    key = scale.lower()

    if key in {"thousand", "k"}:
        return value * 1_000.0

    if key in {"million", "m"}:
        return value * 1_000_000.0

    if key in {"billion", "b"}:
        return value * 1_000_000_000.0

    raise ValueError(f"unsupported numeric scale: {scale}")


def _date_ms(match: re.Match[str]) -> int:
    month = MONTHS[match.group("month").lower()]
    dt = datetime(
        int(match.group("year")),
        month,
        int(match.group("day")),
        tzinfo=timezone.utc,
    )
    return int(dt.timestamp() * 1000)


def _accepted_ms(value: str) -> int:
    if not value:
        raise ValueError("SEC acceptance timestamp missing")

    text = value.strip()

    if text.endswith("Z"):
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    else:
        dt = datetime.fromisoformat(text)

        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=NY)

    return int(dt.astimezone(timezone.utc).timestamp() * 1000)


_LAST_SEC_REQUEST_AT = 0.0
SEC_MIN_REQUEST_INTERVAL_SECONDS = 0.20


def _request(url: str, user_agent: str) -> bytes:
    global _LAST_SEC_REQUEST_AT

    if (
        not isinstance(user_agent, str)
        or "@" not in user_agent
        or len(user_agent.strip()) < 8
    ):
        raise ValueError(
            "SEC User-Agent must declare an application "
            "name and contact email"
        )

    now = time.monotonic()
    wait = (
        SEC_MIN_REQUEST_INTERVAL_SECONDS
        - (now - _LAST_SEC_REQUEST_AT)
    )

    if wait > 0:
        time.sleep(wait)

    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": user_agent,
            "Accept-Encoding": "identity",
            "Accept": "application/json,text/html,*/*",
        },
    )

    try:
        with urllib.request.urlopen(
            request,
            timeout=20,
        ) as response:
            payload = response.read()
    finally:
        _LAST_SEC_REQUEST_AT = time.monotonic()

    return payload


def _json(url: str, user_agent: str) -> Any:
    return json.loads(_request(url, user_agent).decode("utf-8"))


def _recent_filings(
    cik: str,
    forms: set[str],
    user_agent: str,
    max_filings: int,
) -> list[dict[str, Any]]:
    payload = _json(
        f"{SEC_SUBMISSIONS}/CIK{cik}.json",
        user_agent,
    )

    recent = payload["filings"]["recent"]

    rows: list[dict[str, Any]] = []

    count = len(recent["accessionNumber"])

    for index in range(count):
        form = recent["form"][index]

        if form not in forms:
            continue

        primary = recent["primaryDocument"][index]

        if not primary:
            continue

        rows.append(
            {
                "accession": recent["accessionNumber"][index],
                "form": form,
                "primary": primary,
                "accepted":
                    recent.get("acceptanceDateTime", [""] * count)[index],
                "filing_date":
                    recent.get("filingDate", [""] * count)[index],
            }
        )

        if len(rows) >= max_filings:
            break

    return rows


def _document_url(cik: str, accession: str, primary: str) -> str:
    cik_numeric = str(int(cik))
    accession_compact = accession.replace("-", "")

    return (
        f"{SEC_ARCHIVES}/{cik_numeric}/"
        f"{accession_compact}/{primary}"
    )


def _strategy_state(
    raw: bytes,
    *,
    accepted_at_ms: int,
    source_url: str,
) -> dict[str, Any] | None:
    text = _plain(raw)

    btc_patterns = (
        rf"\b(?:aggregate\s+)?BTC holdings\b"
        rf"(?:\s+were|\s+was|\s+of|:)?\s*"
        rf"(?P<num>{NUMBER})\s*"
        rf"(?P<scale>{SCALE})?\s*"
        rf"(?:BTC|bitcoins?)\b",

        rf"\b(?:holds|held)\s+"
        rf"(?P<num>{NUMBER})\s*"
        rf"(?P<scale>{SCALE})?\s*"
        rf"bitcoins?\b",
    )

    btc_match = None

    for pattern in btc_patterns:
        btc_match = re.search(pattern, text, re.I)
        if btc_match:
            break

    share_patterns = (
        rf"~?\s*(?P<num>{NUMBER})\s*"
        rf"(?P<scale>{SCALE})?\s+"
        rf"(?:assumed\s+)?(?:fully\s+)?"
        rf"diluted shares(?: outstanding)?\b",

        rf"\b(?:assumed\s+)?(?:fully\s+)?"
        rf"diluted shares(?: outstanding)?"
        rf"(?:\s+were|\s+was|\s+of|:)?\s*"
        rf"(?P<num>{NUMBER})\s*"
        rf"(?P<scale>{SCALE})?\b",
    )

    share_match = None

    for pattern in share_patterns:
        share_match = re.search(pattern, text, re.I)
        if share_match:
            break

    if not btc_match or not share_match:
        return None

    btc = _scale(
        btc_match.group("num"),
        btc_match.groupdict().get("scale"),
    )

    shares = _scale(
        share_match.group("num"),
        share_match.groupdict().get("scale"),
    )

    if btc <= 0 or shares <= 0:
        return None

    effective = accepted_at_ms

    nearby = text[
        btc_match.end():
        min(len(text), btc_match.end() + 100)
    ]

    date_match = re.search(
        rf"\bas of\s+{DATE_RE}",
        nearby,
        re.I,
    )

    if date_match:
        effective = _date_ms(date_match)

    return {
        "effective_at_ms": effective,
        "btc_holdings": btc,
        "diluted_shares": shares,
        "btc_per_diluted_share": btc / shares,
        "source_url": source_url,
        "evidence_hash": hashlib.sha256(raw).hexdigest(),
    }


def _strive_states(
    raw: bytes,
    *,
    accepted_at_ms: int,
    source_url: str,
) -> list[dict[str, Any]]:
    text = _plain(raw)

    dates = [
        _date_ms(match)
        for match in re.finditer(
            rf"\bAs of\s+{DATE_RE}",
            text,
            re.I,
        )
    ]

    btc_match = re.search(
        rf"\bBitcoin held\b\s+"
        rf"(?P<previous>{NUMBER})\s+"
        rf"(?P<current>{NUMBER})\b",
        text,
        re.I,
    )

    shares_match = re.search(
        rf"\bAssumed Fully Diluted Shares"
        rf"(?:\s*\(\d+\))?\s+"
        rf"(?P<previous>{NUMBER})\s+"
        rf"(?P<current>{NUMBER})\b",
        text,
        re.I,
    )

    if (
        btc_match
        and shares_match
        and len(dates) >= 2
    ):
        previous_btc = _scale(btc_match.group("previous"))
        current_btc = _scale(btc_match.group("current"))

        previous_shares = _scale(
            shares_match.group("previous")
        )
        current_shares = _scale(
            shares_match.group("current")
        )

        digest = hashlib.sha256(raw).hexdigest()

        return [
            {
                "effective_at_ms": dates[0],
                "btc_holdings": previous_btc,
                "diluted_shares": previous_shares,
                "btc_per_diluted_share":
                    previous_btc / previous_shares,
                "source_url": source_url,
                "evidence_hash": digest,
            },
            {
                "effective_at_ms": dates[1],
                "btc_holdings": current_btc,
                "diluted_shares": current_shares,
                "btc_per_diluted_share":
                    current_btc / current_shares,
                "source_url": source_url,
                "evidence_hash": digest,
            },
        ]

    return []


def _dedupe(states: list[dict[str, Any]]) -> list[dict[str, Any]]:
    unique: dict[tuple[Any, ...], dict[str, Any]] = {}

    for state in states:
        key = (
            state["effective_at_ms"],
            state["btc_holdings"],
            state["diluted_shares"],
        )
        unique[key] = state

    return sorted(
        unique.values(),
        key=lambda row: row["effective_at_ms"],
    )


def collect_states(
    asset: str,
    *,
    user_agent: str,
    max_filings: int,
) -> list[dict[str, Any]]:
    spec = ASSETS[asset]

    filings = _recent_filings(
        spec["cik"],
        spec["forms"],
        user_agent,
        max_filings,
    )

    states: list[dict[str, Any]] = []

    for filing in filings:
        accepted = filing["accepted"]

        if not accepted:
            continue

        accepted_ms = _accepted_ms(accepted)

        url = _document_url(
            spec["cik"],
            filing["accession"],
            filing["primary"],
        )

        try:
            raw = _request(url, user_agent)
        except Exception as exc:
            print(
                f"{asset} SKIP_FETCH {url} "
                f"{type(exc).__name__}"
            )
            continue

        if asset == "MSTR":
            state = _strategy_state(
                raw,
                accepted_at_ms=accepted_ms,
                source_url=url,
            )

            if state:
                states.append(state)

        else:
            states.extend(
                _strive_states(
                    raw,
                    accepted_at_ms=accepted_ms,
                    source_url=url,
                )
            )

        states = _dedupe(states)

        if len(states) >= 2:
            break

        time.sleep(0.12)

    return _dedupe(states)


def build_ratio_data(
    histories: dict[str, list[dict[str, Any]]],
    *, assets: tuple[str, ...] = ("MSTR", "ASST"),
) -> dict[str, Any]:
    data: dict[str, Any] = {}

    for asset in assets:
        history = histories[asset]

        if len(history) < 2:
            raise ValueError(
                f"{asset} requires at least two "
                f"official paired states; found {len(history)}"
            )

        previous, current = history[-2:]

        if (
            current["effective_at_ms"]
            <= previous["effective_at_ms"]
        ):
            raise ValueError(
                f"{asset} state time ordering invalid"
            )

        data[asset] = {
            "previous_btc_per_diluted_share":
                previous["btc_per_diluted_share"],

            "current_btc_per_diluted_share":
                current["btc_per_diluted_share"],

            "previous_effective_at_ms":
                previous["effective_at_ms"],

            "current_effective_at_ms":
                current["effective_at_ms"],

            "previous_btc_holdings":
                previous["btc_holdings"],

            "current_btc_holdings":
                current["btc_holdings"],

            "previous_diluted_shares":
                previous["diluted_shares"],

            "current_diluted_shares":
                current["diluted_shares"],

            "previous_source_url":
                previous["source_url"],

            "current_source_url":
                current["source_url"],

            "previous_evidence_hash":
                previous["evidence_hash"],

            "current_evidence_hash":
                current["evidence_hash"],
        }

    return data


def build_live_issuer_ratio_proof(
    *,
    user_agent: str,
    max_filings: int = 30,
    raw_archive_dir: Path | None = None,
    mstr_source: str = "LEDGER",
) -> dict[str, Any]:
    if mstr_source not in {"LEDGER", "SEC"}:
        raise ValueError("MSTR source must be LEDGER or SEC")
    ledger_history = collect_ledger_states(raw_archive_dir=raw_archive_dir) if mstr_source == "LEDGER" else None
    sec_assets = ("MSTR", "ASST") if mstr_source == "SEC" else ("ASST",)
    histories = {
        asset: collect_states(
            asset,
            user_agent=user_agent,
            max_filings=max_filings,
        )
        for asset in sec_assets
    }

    for asset, history in histories.items():
        print(f"{asset}_PAIRED_STATES={len(history)}")

        for row in history[-3:]:
            print(
                asset,
                row["effective_at_ms"],
                "BTC=",
                row["btc_holdings"],
                "SHARES=",
                row["diluted_shares"],
                "BTC_PER_SHARE=",
                row["btc_per_diluted_share"],
            )
            print(" SOURCE=", row["source_url"])

    data = build_ratio_data(histories, assets=sec_assets)
    if mstr_source == "LEDGER":
        data["MSTR"] = build_ledger_ratio_data(ledger_history)
        issuer_ratio_observation("MSTR", data["MSTR"], generated_at_ms=int(time.time() * 1000))

    proof = seal_runtime_source(
        source_key="issuer_btc_per_diluted_share",
        data=data,
        observed_at_ms=int(time.time() * 1000),
    )

    proof["collection_contract"] = {
        "provider":
            "STRATEGY_LEDGER_AND_ASST_SEC" if mstr_source == "LEDGER"
            else "SEC_EDGAR_AND_ISSUER_OFFICIAL_DISCLOSURES",

        "transport":
            "HTTPS_READ_ONLY",

        "selection":
            "MSTR_ADJACENT_REPORTED_ASST_PAIRED_EFFECTIVE_STATES" if mstr_source == "LEDGER"
            else "LATEST_TWO_COMPLETE_PAIRED_OFFICIAL_STATES",

        "machine_invented_fact":
            False,

        "account_surface":
            "ABSENT",

        "order_surface":
            "ABSENT",
    }

    return proof




def _reconcile_archived_cash(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """Compare economic claims across documents, not document-specific bases.

    No revision authority is inferred. Only the conflicting component is masked;
    source values/references remain available in the conflict diagnostic.
    """
    from copy import deepcopy
    result = deepcopy(rows)
    groups = {}
    for row in result:
        for field in ("usd_cash_usd", "usd_reserve_usd"):
            value = row.get(field)
            if value is None:
                continue
            scope = row.get("source_evidence", {}).get("cash_claim_scopes", {}).get(field)
            if not isinstance(scope, dict) or not all(scope.get(k) for k in ("definition", "accounting_scope", "currency")):
                raise ValueError("Archived cash requires explicit economic scope")
            key = (row["issuer_id"], row["effective_time"], field,
                   scope["definition"], scope["accounting_scope"], scope["currency"])
            groups.setdefault(key, []).append(row)
    conflicts = []
    for key, records in groups.items():
        field = key[2]
        if len({r[field] for r in records}) <= 1:
            continue
        conflicts.append(dict(claim=field, code="CONFLICTING_CASH_AT_SAME_EFFECTIVE_TIME",
            issuer_id=key[0], effective_time=key[1], definition=key[3],
            accounting_scope=key[4], currency=key[5],
            observations=[dict(value=r[field], source_ref=r["source_ref"], basis_ref=r["basis_ref"])
                          for r in records]))
        for row in records:
            row[field] = None
            row["source_evidence"].setdefault("cash_conflict_fields", []).append(field)
    return result, conflicts

def _archived_strive_capital_observations(raw, text, meta, disclosed):
    """Retain dated reported facts without supplying a complete residual basis.

    Reuse the disclosure table reader's column coordinates. In particular a
    single-period preliminary balance sheet is never another row in AFDS's
    same-filing comparison, and stated preferred amounts are not liquidation
    claims. These observations cannot activate CT action calculations.
    """
    from .issuer_disclosure_tables import _Tables, _date, _number

    labels = {
        "Bitcoin held": ("btc_holdings", 1),
        "Class A common stock": ("class_a_common_shares", 1),
        "Class B common stock": ("class_b_common_shares", 1),
        "Effective Common Shares Outstanding": ("basic_shares", 1),
        "Assumed Fully Diluted Shares": ("diluted_shares", 1),
        "Assumed diluted shares outstanding 1": ("diluted_shares", 1),
        "Shares Underlying Traditional Warrants": ("traditional_warrant_shares", 1),
        "Cash and cash equivalents (in thousands)": ("cash_and_cash_equivalents_usd", 1000),
        "Shares of STRC held": ("strc_shares", 1),
        "Fair value of STRC Stock (in thousands)": ("strc_fair_value_usd", 1000),
        "SATA Stock": ("sata_shares", 1),
        "SATS Stock": ("sats_shares", 1),
        "Fair value of bitcoin held (in thousands)": ("btc_fair_value_usd", 1000),
        "Total treasury value (in thousands)": ("total_treasury_value_usd", 1000),
        "Debt principal balance (in thousands)": ("debt_principal_usd", 1000),
        "SATA stated amount (in thousands)": ("preferred_stated_amount_usd", 1000),
        "Total Debt and Preferred (in thousands)": ("reported_total_debt_and_preferred_usd", 1000),
        "Annualized interest obligation (in thousands)": ("reported_annual_payment_obligation_usd", 1000),
        "Market price of BTC": ("reported_btc_price_usd", 1),
    }
    parser = _Tables()
    parser.feed(raw.decode("utf-8", errors="replace"))
    observations = []
    for table in parser.tables:
        if table["invalid"]:
            continue
        rows = table["rows"]
        table_text = " ".join(t for row in rows for _, _, t in row)
        headers = [row for row in rows if sum(t.lower().startswith("as of ") for _, _, t in row) >= 2]
        is_snapshot = not headers and "Balance Sheet" in table_text
        if len(headers) == 1:
            columns = [(a, b, _date(t)) for a, b, t in headers[0] if t.lower().startswith("as of ")]
        elif is_snapshot:
            columns = []
            for row in rows:
                for a, b, t in row:
                    if re.fullmatch(r"\d{1,2}/\d{1,2}/20\d{2}", t):
                        try:
                            date = datetime.strptime(t, "%m/%d/%Y").date().isoformat()
                        except ValueError:
                            continue
                        columns.append((a, b, date))
        else:
            continue
        if not columns or any(date is None for _, _, date in columns) or len({d for _, _, d in columns}) != len(columns):
            continue
        for start, end, date in columns:
            at = int(datetime.fromisoformat(date).replace(tzinfo=timezone.utc).timestamp() * 1000)
            if at > disclosed:
                continue
            values, raw_values, conflicts = {}, {}, []
            for row in rows:
                for _, label_end, label in row:
                    clean = re.sub(r"\s*\(\d+\)$", "", label).strip()
                    if clean not in labels or label_end > start:
                        continue
                    key, scale = labels[clean]
                    value = _number(row, start, end)
                    value = value * scale if value is not None else None
                    if key in values and values[key] != value:
                        conflicts.append(key)
                    values[key] = value
                    raw_values[key] = " ".join(t for a, b, t in row if a >= start and b <= end).strip()
            if not values:
                continue
            for key in conflicts:
                values[key] = None
            if is_snapshot:
                # Preserve the issuer's reported zero at thousand-dollar
                # precision only when its own debt/preferred total agrees.
                debt_text = raw_values.get("debt_principal_usd", "").replace("$", "").strip()
                stated = values.get("preferred_stated_amount_usd")
                if (debt_text in {"—", "–", "-"} and stated is not None
                        and values.get("reported_total_debt_and_preferred_usd") == stated
                        and "debt_principal_usd" not in conflicts):
                    values["debt_principal_usd"] = 0.0
                common = re.search(r"As of " + DATE_RE + r", the Company had ([\d,]+) shares of Class A common stock, ([\d,]+) shares of Class B common stock, and ([\d,]+) shares of SATA Stock outstanding", text, re.I)
                if common and _date_ms(common) == at:
                    values.update(class_a_common_shares=_scale(common.group(4)),
                                  class_b_common_shares=_scale(common.group(5)),
                                  sata_shares=_scale(common.group(6)))
                    values["basic_shares"] = values["class_a_common_shares"] + values["class_b_common_shares"]
            settlement_note = re.search(r"\(1\)\s*(Includes shares outstanding and shares sold through .*?which will be issued on the following business day\.)", table_text, re.I)
            row = dict(**meta(at, "ASST_REPORTED_CAPITAL_STRUCTURE:" + date),
                claim="REPORTED_CAPITAL_STRUCTURE_SNAPSHOT", reported_fields=values,
                reported_raw_values=raw_values, reported_date=date,
                snapshot_kind="PRELIMINARY_TREASURY" if is_snapshot else "COMPARISON_TABLE",
                share_basis=("REPORTED_ADSO_COMPONENTS_NOT_ALL_TRADITIONAL_WARRANTS" if is_snapshot else
                             "AFDS_EXCLUDES_TRADITIONAL_WARRANTS" if "Traditional Warrants are excluded" in table_text else
                             "AFDS_SCOPE_UNRESOLVED"),
                basic_share_basis=("REPORTED_CLASS_A_PLUS_CLASS_B_OUTSTANDING_NOT_WEIGHTED_AVERAGE" if is_snapshot else
                                   "REPORTED_EFFECTIVE_COMMON_SHARES_NOT_WEIGHTED_AVERAGE"),
                share_settlement_scope=("ISSUER_REPORTED_OUTSTANDING_ON_SNAPSHOT_DATE" if is_snapshot else
                                        "INCLUDES_SOLD_NOT_YET_ISSUED_SHARES" if settlement_note else "UNRESOLVED"),
                share_settlement_source_note=(settlement_note.group(1) if settlement_note and not is_snapshot else None),
                economic_qualification="PARTIAL_RESEARCH_ONLY", ct_binding_state="RESEARCH_OBSERVATION_ONLY",
                active_for_calculation=False, field_conflicts=sorted(set(conflicts)),
                preliminary_unaudited=(is_snapshot and "preliminary unaudited" in text.lower()),
                preferred_liquidation_claims_usd=None, other_senior_claims_usd=None,
                tax_liabilities_usd=None, cash_unrestricted=None,
                warrant_exercise_proceeds_usd=None,
                limitations=["OTHER_SENIOR_CLAIMS_AND_TAX_NOT_COMPLETE",
                             "STATED_PREFERRED_AMOUNT_IS_NOT_BOUND_LIQUIDATION_CLAIM",
                             "AGGREGATE_ANNUAL_PAYMENT_NOT_COMPONENT_CARRY",
                             "WARRANT_EXERCISE_TERMS_AND_PROCEEDS_UNBOUND",
                             "REPORTED_CASH_IS_NOT_PROVEN_UNRESTRICTED_OR_DEPLOYABLE"])
            observations.append(row)
    return observations


def _archived_strive_financing_observations(raw, text, meta, disclosed):
    """Disclosed program/period facts, never cash receipts or causal attribution."""
    from .issuer_disclosure_tables import _Tables, _number

    rows = []
    date_pattern = re.sub(r"\(\?P<\w+>", "(?:", DATE_RE)
    # Agreement headers bind the rate to its own security and effective date.
    agreement = re.search(r"AMENDED AND RESTATED CONTROLLED EQUITY OFFERING.*?SALES AGREEMENT.*?(June 5, 2026)", text, re.I)
    rate = re.search(r"an amount up to ([\d.]+)% of the aggregate gross proceeds from each sale of Placement Shares", text, re.I)
    security = ("SATA" if re.search(r"Variable Rate Series A Perpetual Preferred Stock", text, re.I)
                else "ASST" if re.search(r"Class A common stock", text, re.I) else None)
    sats = re.search(r"On (" + date_pattern + r"), the Company entered into a Controlled Equity Offering", text, re.I)
    cap = re.search(r"aggregate sales price of up to \$([\d,]+)", text, re.I)
    sats_rate = re.search(r"commission of up to ([\d.]+)% of the aggregate gross proceeds from each sale", text, re.I)
    if agreement and rate and security:
        at = _date_ms(re.fullmatch(DATE_RE, agreement[1], re.I))
        row = dict(**meta(at, "STRIVE_ATM_COMMISSION_TERMS:" + security),
            claim="ATM_PROGRAM_TERMS", security_id=security, program_stage="AUTHORIZED",
            commission_cap_pct=float(rate[1]), commission_scope="MAXIMUM_SALES_COMMISSION_NOT_ALL_IN_COST",
            authorized_capacity_usd=None)
        rows.append(row)
    elif sats and cap and sats_rate and "Series A Perpetual SATS Preferred Stock" in text:
        at = _date_ms(re.fullmatch(DATE_RE, sats[1], re.I))
        rows.append(dict(**meta(at, "STRIVE_ATM_COMMISSION_TERMS:SATS"),
            claim="ATM_PROGRAM_TERMS", security_id="SATS", program_stage="AUTHORIZED",
            commission_cap_pct=float(sats_rate[1]), authorized_capacity_usd=_scale(cap[1]),
            commission_scope="MAXIMUM_SALES_COMMISSION_NOT_ALL_IN_COST"))
    for row in rows:
        row["source_semantic"]["effective_from"] = row["effective_time"]
        row.update(verified_net_proceeds_usd=None, actual_issued_shares=None,
            active_for_calculation=False, economic_qualification="SOURCE_BOUND_TERMS_ONLY",
            aggregation_role="AUTHORIZATION_NOT_PROCEEDS")

    # Reuse dated table coordinates; never parse adjacent footnotes as money.
    parser = _Tables()
    parser.feed(raw.decode("utf-8", errors="replace"))
    units_verified = bool(re.search(r"STATEMENTS OF CASH FLOWS\s*\(in thousands\)", text, re.I))
    labels = {"Proceeds from issuance of Class A common stock": "common_issuance_proceeds_usd",
        "Proceeds from issuance of preferred stock": "preferred_issuance_proceeds_usd",
        "Payment of issuance costs": "issuance_costs_paid_usd",
        "Preferred stock dividends paid": "preferred_dividends_paid_usd",
        "Net cash provided by financing activities": "net_financing_cash_flow_usd"}
    for table in parser.tables:
        if table["invalid"]:
            continue
        table_text = " ".join(t for r in table["rows"] for _, _, t in r)
        if "Proceeds from issuance of Class A common stock" not in table_text:
            continue
        headers = [(a, b, re.fullmatch(r"Six Months Ended (" + date_pattern + r")", t, re.I))
                   for r in table["rows"] for a, b, t in r]
        for start, end, match in headers:
            if match is None:
                continue
            at = _date_ms(re.fullmatch(DATE_RE, match[1], re.I))
            if at > disclosed or datetime.fromtimestamp(at / 1000, timezone.utc).month != 6:
                continue
            values = {}
            for r in table["rows"]:
                for _, label_end, label in r:
                    if label not in labels or label_end > start:
                        continue
                    value = _number(r, start, end)
                    # Parenthesized cash outflows retain their signed meaning.
                    cell = " ".join(t for a, b, t in r if a >= start and b <= end)
                    if value is None and re.fullmatch(r"\(\s*[\d,]+\s*\)", cell.strip()):
                        value = -float(re.sub(r"[^\d.]", "", cell))
                    values[labels[label]] = None if value is None or not units_verified else value * 1000
            if values and (not units_verified or any(v is not None for v in values.values())):
                year = datetime.fromtimestamp(at / 1000, timezone.utc).year
                rows.append(dict(**meta(at, "STRIVE_REPORTED_HALF_YEAR_FINANCING_CASH_FLOW"),
                    claim="REPORTED_FINANCING_CASH_FLOWS", reported_fields=values,
                    period_start_date=f"{year}-01-01", period_end_date=f"{year}-06-30",
                    unit="USD", source_unit="USD_THOUSANDS" if units_verified else None,
                    qualification="SOURCE_BOUND_REPORTED" if units_verified else "BLOCKED_UNIT_UNVERIFIED",
                    execution_time=None,
                    aggregation_role="CUMULATIVE_NOT_ADDITIVE_WITH_CONTAINED_EVENTS",
                    net_proceeds_by_security=None, active_for_calculation=False,
                    attribution_state="UNALLOCATED_COSTS_AND_USES_NOT_CAUSALLY_ATTRIBUTED"))
    reserve = re.search(r"deposited an equivalent of \$([\d.]+) per share of SATS Stock into an account funded by the Company with a combination of existing cash on hand and securities", text, re.I)
    if reserve:
        rows.append(dict(**meta(disclosed, "STRIVE_SATS_DIVIDEND_RESERVE_TERMS"),
            claim="SATS_RESERVE_TERMS", reserve_per_share_usd=float(reserve[1]),
            funding_scope="EXISTING_CASH_AND_SECURITIES", reserve_nonoverlap_state="UNPROVEN",
            additional_usable_assets_usd=None, active_for_calculation=False))
    return rows


def build_archived_issuer_ct_inputs(archive: str | Path, *, as_of_ms: int) -> dict:
    """Read retained official bytes only; normalize into the existing CT contract.

    No fetch, inferred effective clock, revision policy, or formal valuation.
    SEC date observations reuse _date_ms and retain DATE precision explicitly.
    Local visibility requires retrieval <= replay time (not just publication).
    """
    from .issuer_fact_history import select_fact_history
    from .treasury_company_ct import ISSUERS

    if type(as_of_ms) is not int or as_of_ms <= 0:
        raise ValueError("Positive replay time required")
    root = Path(archive)
    outputs = {asset: dict(issuer_id=issuer, as_of_ms=as_of_ms,
        asset_history=[], funding_instruments=[], capital_conversion_events=[],
        management_events=[], source_binding={"observations": [], "blockers": []})
        for asset, issuer in ISSUERS.items()}
    burdens = {asset: [] for asset in ISSUERS}
    def block(asset, claim, code):
        outputs[asset]["source_binding"]["blockers"].append(dict(claim=claim, code=code))
    manifest = json.loads((root / "sec-disclosures" / "manifest.json").read_text(encoding="utf-8-sig"))
    if not isinstance(manifest, list) or any(not isinstance(row,dict) for row in manifest):
        raise ValueError("SEC archive manifest must be a list")
    seen = set()
    for item in manifest:
        asset = item.get("asset")
        if asset not in ISSUERS:
            raise ValueError("Unknown archive issuer")
        accession = item.get("accession", "")
        claim = accession or "SEC_DOCUMENT"
        try:
            if not re.fullmatch(r"\d{10}-\d{2}-\d{6}", accession):
                raise ValueError("SEC_ACCESSION_INVALID")
            primary = item.get("primary", "")
            if not re.fullmatch(r"[A-Za-z0-9_.-]+", primary):
                raise ValueError("SEC_DOCUMENT_IDENTITY_INVALID")
            expected = _document_url(ASSETS[asset]["cik"], accession, primary)
            if item.get("source_url") != expected:
                raise ValueError("SEC_ISSUER_SOURCE_MISMATCH")
            parent = item.get("parent_document")
            suffix = "-" + primary if parent is not None else ""
            raw = (root / "sec-disclosures" / f"{asset}-{accession}{suffix}.html").read_bytes()
            digest = hashlib.sha256(raw).hexdigest()
            if digest != item.get("raw_sha256"):
                raise ValueError("RAW_HASH_MISMATCH")
            disclosed = _accepted_ms(item.get("accepted", ""))
            retrieved = item.get("retrieved_at_ms")
            if type(retrieved) is not int or not 0 < disclosed <= retrieved:
                raise ValueError("SOURCE_CLOCK_INVALID")
            if retrieved > as_of_ms:
                raise ValueError("NOT_LOCALLY_VISIBLE_AT_REPLAY")
            parent_evidence = None
            if parent is not None:
                parent_rows = [r for r in manifest if r.get("asset") == asset and r.get("accession") == accession
                    and r.get("primary") == parent.get("primary") and r.get("parent_document") is None] if isinstance(parent, dict) else []
                # Document identity is distinct from admission to valuation calculations.
                permitted = bool(re.fullmatch(r"[A-Za-z0-9_.-]+\.html?", primary, re.I))
                legacy_semantic_admission = ((asset == "MSTR" and primary == "mstr-ex99_1.htm")
                    or (asset == "ASST" and re.fullmatch(r"(?:exhibit10[12]-[A-Za-z0-9_-]+|dp\d+_ex9901)\.htm", primary)))
                if not permitted or len(parent_rows) != 1:
                    raise ValueError("SEC_EXHIBIT_PARENT_UNBOUND")
                document = parent_rows[0]
                parent_raw = (root / "sec-disclosures" / f"{asset}-{accession}.html").read_bytes()
                parent_hash = hashlib.sha256(parent_raw).hexdigest()
                parent_url = _document_url(ASSETS[asset]["cik"], accession, document["primary"])
                parent_time = document.get("retrieved_at_ms")
                if (parent_hash != parent.get("raw_sha256") or parent_hash != document.get("raw_sha256")
                        or document.get("source_url") != parent_url or document.get("accepted") != item.get("accepted")
                        or parent_time != parent.get("retrieved_at_ms") or type(parent_time) is not int
                        or not disclosed <= parent_time <= as_of_ms
                        or ASSETS[asset]["cik"] not in parent_raw.decode("utf-8")
                        or expected not in {urljoin(parent_url, link) for link in re.findall(
                            r'''href\s*=\s*["']([^"']+)["']''', parent_raw.decode("utf-8"), re.I)}):
                    raise ValueError("SEC_EXHIBIT_PARENT_PROOF_INVALID")
                parent_evidence = dict(source_url=parent_url, raw_sha256=parent_hash, retrieval_time=parent_time)
                retrieved = max(retrieved, parent_time)
                if not legacy_semantic_admission:
                    governance_text = _plain(raw)
                    # Discovery only: retain exact excerpts, never infer active policy or award amounts.
                    patterns = {
                        "MANAGEMENT_INCENTIVE": r"\b(?:bitcoin yield|performance stock units?|short.term incentive|compensation committee|total shareholder return)\b",
                        "CAPITAL_POLICY": r"\b(?:amplification ratio|leverage target|capital allocation|financing policy|issuance restriction)\b",
                        "PAYMENT_TERMS": r"\b(?:dividend rate|liquidation preference|redemption|payment obligation)\b",
                    }
                    governance_candidates = []
                    for topic, pattern in patterns.items():
                        for match in list(re.finditer(pattern, governance_text, re.I))[:3]:
                            governance_candidates.append(dict(topic=topic,
                                excerpt=governance_text[max(0, match.start()-180):match.end()+180],
                                state="SEMANTIC_REVIEW_REQUIRED",
                                lifecycle={
                                    "state": "UNCONFIRMED",
                                    "disclosed_at_ms": disclosed,
                                    "locally_visible_at_ms": retrieved,
                                    "effective_from": None,
                                    "effective_to": None,
                                    "supersedes": None,
                                    "policy_identity": None,
                                    "reason": "EFFECTIVE_TERMS_AND_REVISION_CHAIN_NOT_ADJUDICATED",
                                }))
                    outputs[asset]["source_binding"]["observations"].append(dict(
                        governance_candidates=governance_candidates,
                        claim="GOVERNANCE_DOCUMENT_IDENTITY_VERIFIED",
                        observation_id=accession + ":" + primary,
                        source_ref=expected + "#sha256=" + digest,
                        raw_sha256=digest, disclosure_time=disclosed,
                        retrieval_time=retrieved, parent_document=parent_evidence,
                        active_for_calculation=False,
                        evidence_qualification="RESEARCH_ONLY",
                        reason="GOVERNANCE_SEMANTIC_REVIEW_REQUIRED"))
                    block(asset, claim + ":" + primary, "GOVERNANCE_SEMANTIC_REVIEW_REQUIRED")
                    continue
            identity = (asset, accession, primary if parent is not None else "PRIMARY")
            if identity in seen:
                raise ValueError("DUPLICATE_ACCESSION_REQUIRES_REVIEW")
            seen.add(identity)
            text = _plain(raw)
            index_digest = None
            if parent_evidence is None and (ASSETS[asset]["cik"] not in raw.decode("utf-8")
                    or "issuer_index_raw_sha256" in item):
                # Some official FWP term sheets omit a CIK in the document.
                # Reuse the CIK/name-verified SEC index, never a ticker match.
                from .issuer_announcement_runner import load_registry, default_registry_path, parse_sec_submissions
                if not re.fullmatch(r"[0-9a-f]{64}", str(item.get("issuer_index_raw_sha256", ""))):
                    raise ValueError("SEC_DOCUMENT_CIK_MISMATCH")
                index_folder = root / "sec-disclosures"
                versioned_index = index_folder / f"{asset}-submissions-{item['issuer_index_raw_sha256']}.json"
                index_path = versioned_index if versioned_index.exists() else index_folder / f"{asset}-submissions.json"
                index_raw = index_path.read_bytes()
                index_digest = hashlib.sha256(index_raw).hexdigest()
                if index_digest != item.get("issuer_index_raw_sha256"):
                    raise ValueError("SEC_ISSUER_INDEX_HASH_MISMATCH")
                index_time = item.get("issuer_index_retrieved_at_ms")
                if type(index_time) is not int or not disclosed <= index_time <= as_of_ms:
                    raise ValueError("SEC_ISSUER_INDEX_VISIBILITY_INVALID")
                registry = load_registry(default_registry_path())
                issuer = next(i for i in registry["issuers"] if i["cik"] == ASSETS[asset]["cik"])
                index_payload = json.loads(index_raw)
                if (not isinstance(index_payload, dict) or not isinstance(index_payload.get("filings"), dict)
                        or not isinstance(index_payload["filings"].get("recent"), dict)):
                    raise ValueError("SEC_ISSUER_INDEX_SCHEMA_INVALID")
                # Identity binding is not the announcement notification filter.
                # Accept amendments to 8-K for retained archive verification;
                # still require the exact CIK, accession, URL and acceptance.
                # Do not modify the announcement registry or its event policy.
                archive_forms = list(dict.fromkeys([*registry["material_forms"], "8-K/A"]))
                bound = parse_sec_submissions(issuer, index_payload,
                    material_forms=archive_forms, material_keywords=registry["material_title_keywords"])
                if not any(e["accession_number"] == accession and e["source_url"] == expected
                        and _accepted_ms(e["accepted_at"]) == disclosed for e in bound):
                    raise ValueError("SEC_DOCUMENT_CIK_MISMATCH")
                retrieved = max(retrieved, index_time)
        except (ValueError, OSError, UnicodeError) as exc:
            block(asset, claim, "ARCHIVE_RAW_UNAVAILABLE" if isinstance(exc, OSError) else str(exc))
            continue
        out = outputs[asset]
        ref = expected + "#sha256=" + digest
        def meta(at, basis):
            return dict(issuer_id=ISSUERS[asset], source_ref=ref,
                verification_state="VALIDATED", effective_time=at,
                disclosure_time=disclosed, first_seen_time=retrieved,
                retrieval_time=retrieved, basis_ref=basis,
                source_semantic=dict(identity=basis, version="V1", effective_from=1, effective_to=None),
                source_evidence=dict(raw_sha256=digest, accession=accession,
                    **({"parent_document": parent_evidence, "raw_retrieval_time": item["retrieved_at_ms"]} if parent_evidence else {}),
                    **({"issuer_index_raw_sha256": index_digest} if index_digest else {}),
                    effective_precision="DATE", effective_date=datetime.fromtimestamp(at / 1000, timezone.utc).date().isoformat(),
                    effective_time_rule="EXISTING_SEC_DATE_UTC_CONVERSION_NOT_INTRADAY_TIME",
                    first_seen_rule="FIRST_PROVEN_LOCAL_ARCHIVE_RETRIEVAL"))
        date_pattern = re.sub(r"\(\?P<\w+>", "(?:", DATE_RE)
        periods = set()
        for match in re.finditer(
                r"during (?:the period (?:from |between )|period )(?P<start>" + date_pattern
                + r") (?:to|through|and) (?P<end>" + date_pattern + r")", text, re.I):
            start = _date_ms(re.fullmatch(DATE_RE, match["start"], re.I))
            end = _date_ms(re.fullmatch(DATE_RE, match["end"], re.I))
            if start <= end <= disclosed:
                periods.add((datetime.fromtimestamp(start / 1000, timezone.utc).date().isoformat(),
                             datetime.fromtimestamp(end / 1000, timezone.utc).date().isoformat()))
        period = (dict(period_start_date=next(iter(periods))[0], period_end_date=next(iter(periods))[1])
                  if len(periods) == 1 else dict(period_candidates=sorted(periods)))
        def period_fact(key, source, destination, amount=None, **effects):
            # CT's existing action contract requires an execution effective_time.
            # A period endpoint is not that clock. Preserve the disclosed facts
            # outside action calculations, including the management-action lane.
            row = dict(issuer_id=ISSUERS[asset], source_ref=ref,
                claim="PERIOD_CAPITAL_FLOW", observation_id=accession + ":" + key,
                source=source, destination=destination, amount_usd=amount,
                disclosure_time=disclosed, first_seen_time=retrieved, retrieval_time=retrieved,
                raw_sha256=digest, period_precision="DATE", **period,
                execution_time=None, ct_binding_state="BLOCKED", active_for_calculation=False,
                reason="PERIOD_AGGREGATE_EXECUTION_TIME_UNRESOLVED", **effects)
            if asset in {"MSTR", "ASST"}:
                row.update(effective_time_precision="PERIOD_ONLY",
                    evidence_qualification="VERIFIED_REPORTED_PERIOD_FACT" if len(periods) == 1 else "BLOCKED_PERIOD_SCOPE",
                    source_evidence={"raw_sha256": digest,
                        **({"parent_document": parent_evidence, "raw_retrieval_time": item["retrieved_at_ms"]} if parent_evidence else {})})
            out["source_binding"]["observations"].append(row)
            for section in ("capital_conversion", "management_evidence"):
                block(asset, section + ":" + row["observation_id"], row["reason"])
        def cash_row(at, basis, **values):
            row = dict(**meta(at, basis), **values)
            row["source_evidence"]["cash_claim_scopes"] = {
                field: dict(definition=("CASH_AND_CASH_EQUIVALENTS" if asset == "ASST" else
                                       "USD_CASH" if field == "usd_cash_usd" else "USD_RESERVE"),
                            accounting_scope="ISSUER_REPORTED_COMPANY_SCOPE", currency="USD")
                for field in ("usd_cash_usd", "usd_reserve_usd") if field in values}
            return row
        if asset == "ASST":
            # Keep the ATM disclosure window distinct from the BTC window.
            from .issuer_disclosure_tables import _Tables, _date, _number
            window_pattern = (r"gross proceeds, before sales agent commissions, from sales under the Company[’']s "
                              r"at-the-market offering programs after 4:00\s*pm EST on (.*?) through 4:00\s*pm EST on (.*?20\d{2})")
            windows = list(re.finditer(window_pattern, text, re.I))
            if len(windows) == 1:
                start, end = (_date(windows[0][i]) for i in (1, 2))
                parser = _Tables()
                parser.feed(raw.decode("utf-8", errors="replace"))
                tables = []
                for table in parser.tables:
                    for header in table["rows"]:
                        shares_cols = [(a,b) for a,b,t in header if t.lower() == "shares sold"]
                        gross_cols = [(a,b) for a,b,t in header if t.lower() == "gross proceeds (in thousands)"]
                        if not table["invalid"] and len(shares_cols) == len(gross_cols) == 1:
                            tables.append((table, shares_cols[0], gross_cols[0]))
                if start and end and start <= end and len(tables) == 1:
                    end_ms = int(datetime.fromisoformat(end).replace(tzinfo=timezone.utc).timestamp()*1000)
                    table, shares_col, gross_col = tables[0]
                    securities = {"Class A common stock":"ASST", "SATA Stock":"SATA", "SATS Stock":"SATS"}
                    candidates = {}
                    for row in table["rows"]:
                        labels = [securities[t] for a,b,t in row if t in securities and b <= shares_col[0]]
                        if len(labels) != 1:
                            continue
                        shares, proceeds = _number(row, *shares_col), _number(row, *gross_col)
                        # Only paired explicit no-sales marks in this ATM table imply zero.
                        if shares is None and proceeds is None:
                            cells = [" ".join(t for a,b,t in row if a >= col[0] and b <= col[1]).replace("$", "").strip()
                                     for col in (shares_col, gross_col)]
                            if all(cell in {"—", "–", "-"} for cell in cells):
                                shares = proceeds = 0.0
                        if shares is None or proceeds is None or not float(shares).is_integer():
                            continue
                        candidates.setdefault(labels[0], []).append((shares, proceeds))
                    if end_ms <= disclosed:
                        for security, values in candidates.items():
                            if len(values) != 1:
                                continue
                            shares, proceeds = values[0]
                            correction = re.search(r'number of shares of Class A common stock was incorrectly reported as ([\d,]+)\. The correct number of shares sold is ([\d,]+)\.', text, re.I)
                            correction_fields = {}
                            original_date = re.search(r'originally filed with the Securities and Exchange Commission on (.*?) \(the ["“]Original Report["”]\)', text, re.I)
                            if (security == "ASST" and item.get("form") == "8-K/A"
                                    and correction and _scale(correction[2]) == shares
                                    and "corrected table" in text.lower() and original_date
                                    and _date(original_date[1])):
                                correction_fields = dict(corrects_reported_shares_sold=_scale(correction[1]),
                                    corrects_original_filing_date=_date(original_date[1]))
                            out["source_binding"]["observations"].append(dict(
                                issuer_id=ISSUERS[asset], source_ref=ref, claim="PERIOD_CAPITAL_FLOW",
                                observation_id=accession+":atm-"+security, source=security+"_ISSUANCE",
                                destination="ISSUER_REPORTED_GROSS_PROCEEDS", amount_usd=proceeds*1000,
                                reported_shares_sold=shares, security_id=security,
                                reported_filing_form=item.get("form"),
                                disclosure_time=disclosed, first_seen_time=retrieved, retrieval_time=retrieved,
                                raw_sha256=digest, source_evidence={"raw_sha256":digest},
                                period_start_date=start, period_end_date=end,
                                period_precision="DATE", effective_time_precision="PERIOD_ONLY", execution_time=None,
                                evidence_qualification="VERIFIED_REPORTED_PERIOD_FACT", ct_binding_state="BLOCKED",
                                active_for_calculation=False, amount_precision="ISSUER_ROUNDED_USD_THOUSANDS",
                                gross_proceeds_scope="BEFORE_SALES_AGENT_COMMISSIONS",
                                aggregation_role="REPORTED_PERIOD_NOT_ADDITIVE_WITH_REVISIONS", **correction_fields))
            # The reported BTC total is independent of the diluted share basis.
            # Do not treat an earlier included settlement as another purchase.
            purchase = re.search(r"Strive purchased ([\d,]+(?:\.\d+)?) bitcoin(?: \([^)]*\))? at an average price of approximately \$([\d,]+(?:\.\d+)?) per bitcoin, inclusive of fees and expenses", text)
            if purchase and len(periods) == 1:
                count, price = _scale(purchase[1]), _scale(purchase[2])
                period_fact("btc-purchase-reported", "FUNDING_SOURCE_UNRESOLVED", "BTC_PURCHASE",
                    count*price, btc_change=count, reported_average_price_usd=price,
                    cost_precision="APPROXIMATE_QUANTITY_TIMES_ROUNDED_AVERAGE",
                    cost_scope="INCLUDES_FEES_AND_EXPENSES",
                    aggregation_role="OVERLAPPING_TOTAL_NOT_ADDITIVE")
            settled = _reported_strive_settled_btc(text, disclosed=disclosed)
            if settled and parent_evidence is None:
                out['source_binding']['observations'].append(dict(
                    **meta(settled['effective_at_ms'], 'ASST_REPORTED_SETTLED_BTC_ONLY'),
                    **settled, claim='REPORTED_SETTLED_BTC_NOT_SYNCHRONIZED_ADSO'))
            from .strive_capital_fact_adapter import build_strive_capital_reflexivity_input
            out["source_binding"]["observations"].extend(
                _archived_strive_financing_observations(raw, text, meta, disclosed))
            sats = build_strive_capital_reflexivity_input(raw, mode="SATS_TERMS",
                issuer_id=ISSUERS[asset], document_id=accession,
                accepted_at_ms=disclosed, retrieved_at_ms=retrieved)
            for fact in sats["issuer_facts"]["items"]:
                terms = fact["value"]
                if fact["fact_type"] == "SATS_DECLARED_DISTRIBUTION_SCHEDULE":
                    # Already passed the original SEC identity, byte hash and
                    # local visibility checks above. Not a financing event.
                    out["source_binding"]["observations"].append(dict(
                        **meta(disclosed, "STRIVE_SATS_DECLARED_DISTRIBUTION_SCHEDULE"),
                        claim="SATS_DECLARED_DISTRIBUTION_SCHEDULE",
                        observation_id=accession + (":" + primary if parent else "") + ":SATS-DIVIDENDS",
                        active_for_calculation=False, reported_schedule=terms))
                    continue
                if fact["fact_type"] != "SATS_OFFERING_TERMS":
                    continue
                if parent_evidence and terms["offering_stage"] == "SETTLED":
                    parent_terms = build_strive_capital_reflexivity_input(parent_raw, mode="SATS_TERMS",
                        issuer_id=ISSUERS[asset], document_id=accession,
                        accepted_at_ms=disclosed, retrieved_at_ms=retrieved)["issuer_facts"]["items"]
                    if len(parent_terms) == 1:
                        # A linked legal-terms document is not the closing release.
                        # Keep both hashes; never manufacture one combined raw source.
                        terms["related_parent_terms"] = parent_terms[0]["value"]
                        terms["related_parent_source"] = parent_evidence
                event = dict(
                    **meta(disclosed, "STRIVE_SATS_REPORTED_OFFERING_TERMS"),
                    source_class="SEC", event_id=accession + (":" + primary if parent else "") + ":SATS",
                    active_for_calculation=False, consequence_basis_ref=ref,
                    funding_stage=terms["offering_stage"], conditional_terms=terms)
                if terms["offering_stage"] == "SETTLED":
                    event.update(settlement_time=terms["reported_settlement_date_ms"],
                        settlement_basis_ref=ref)
                event["source_evidence"].update(effective_precision="DISCLOSURE_TIMESTAMP",
                    effective_time_rule="OFFERING_STAGE_DISCLOSURE_NOT_FINANCING_EXECUTION")
                out.setdefault("preferred_funding_events", []).append(event)
            out["source_binding"]["observations"].extend(
                _archived_strive_capital_observations(raw, text, meta, disclosed))
            try:
                states = _strive_states(raw, accepted_at_ms=disclosed, source_url=expected)
                if any(r["btc_holdings"] <= 0 or r["diluted_shares"] <= 0 for r in states):
                    raise ValueError("Nonpositive issuer asset")
            except (ValueError, ZeroDivisionError, OverflowError):
                block(asset, "asset_history", "SEC_ASSET_SCHEMA_INVALID")
                states = []
            basis_text = re.search(r"Assumed Fully Diluted Shares Outstanding represents (.*?)\(5\)", text)
            if states and basis_text and "Traditional Warrants are excluded" in basis_text.group(1):
                # Comparison limited to the very same filing's restated pair;
                # no implicit cross-filing split or warrant-basis equivalence.
                basis = "ASST_AFDS_EXCLUDES_TRADITIONAL_WARRANTS:" + digest
                for state in states:
                    out["asset_history"].append(dict(**meta(state["effective_at_ms"], basis),
                        btc_holdings=state["btc_holdings"], diluted_shares=state["diluted_shares"]))
                cash = re.search(r"Cash and cash equivalents \(in thousands\) \$ ([\d,]+) \$ ([\d,]+)", text)
                if cash:
                    for state, value in zip(states, cash.groups()):
                        burdens[asset].append(cash_row(state["effective_at_ms"], basis,
                            usd_cash_usd=_scale(value) * 1000))
                preferred = re.search(r"SATA Stock ([\d,]+) ([\d,]+) ([\d,]+)", text)
                if preferred:
                    out["source_binding"]["observations"].append(dict(
                        source_ref=ref, claim="PREFERRED_SHARES_NOT_LIQUIDATION_VALUE",
                        previous_shares=_scale(preferred.group(1)), current_shares=_scale(preferred.group(2)),
                        previous_effective_date=states[0]["effective_at_ms"], current_effective_date=states[1]["effective_at_ms"],
                        disclosure_time=disclosed, retrieval_time=retrieved,
                        limitation="LIQUIDATION_TERMS_AND_ANNUAL_CARRY_COMPONENTS_NOT_BOUND"))
                purchase = re.search(r"Strive purchased ([\d,]+) bitcoin", text)
                if purchase and _scale(purchase.group(1)) == states[1]["btc_holdings"] - states[0]["btc_holdings"]:
                    period_fact("btc-purchase", "FUNDING_SOURCE_UNRESOLVED", "BTC_PURCHASE",
                        btc_change=_scale(purchase.group(1)))
            elif states:
                # New disclosure wording does not prove scope COMPLETE.
                # Preserve the reported pair rather than discard it or promote it.
                reported_scope = _reported_strive_all_dilutive_scope(text)
                if reported_scope:
                    for state in states:
                        out["source_binding"]["observations"].append(dict(
                            **meta(state["effective_at_ms"], "ASST_AFDS_REPORTED_SCOPE_UNPROVEN:" + digest),
                            claim="REPORTED_AFDS_PAIR_RESEARCH_ONLY",
                            btc_holdings=state["btc_holdings"], diluted_shares=state["diluted_shares"],
                            dilution_scope=reported_scope, coverage_state="PARTIAL",
                            formal_valuation_state="BLOCKED", active_for_calculation=False))
                block(asset, "asset_history", "AFDS_BASIS_UNVERIFIED")
            rate = re.search(r"rate per annum on the Company[’']s SATA Stock at ([\d.]+)%, effective for periods commencing on or after (" + DATE_RE + r")", text, re.I)
            if rate:
                out["source_binding"]["observations"].append(dict(
                    source_ref=ref, claim="SATA_ANNUAL_RATE_TERMS", annual_rate_pct=float(rate.group(1)),
                    effective_date=rate.group(2), interpretation="FORWARD_SENSITIVITY_NOT_HISTORICAL_CARRY",
                    disclosure_time=disclosed, retrieval_time=retrieved))
        else:
            # The SEC BTC snapshot is independently useful even when the
            # Strategy ADSO pages are inaccessible. Reuse the existing dated
            # table parser: holdings are neither purchases nor inferred shares.
            if parent_evidence is None:
                from .issuer_disclosure_tables import dated_table_facts
                try:
                    holdings = dated_table_facts(raw, "STRATEGY", disclosed_at_ms=disclosed).get("BTC_HOLDINGS")
                    if holdings is not None:
                        value = holdings.get("value")
                        context = holdings.get("reported_context", {})
                        if (type(value) not in (int, float) or not math.isfinite(value)
                                or value <= 0 or not float(value).is_integer()):
                            raise ValueError("MSTR_REPORTED_BTC_TABLE_VALUE_INVALID")
                        native = context["reported_as_of_date"]
                        at = int(datetime.fromisoformat(native).replace(tzinfo=timezone.utc).timestamp() * 1000)
                        if not 0 < at <= disclosed:
                            raise ValueError("MSTR_REPORTED_BTC_TABLE_DATE_INVALID")
                        out["source_binding"]["observations"].append(dict(
                            **meta(at, "MSTR_REPORTED_AGGREGATE_BTC_ONLY"),
                            claim="REPORTED_MSTR_BTC_HOLDINGS_ONLY", btc_holdings=value,
                            reported_context=context, active_for_calculation=False,
                            formal_valuation_state="BLOCKED"))
                except (ValueError, TypeError, KeyError, OverflowError, UnicodeError):
                    block(asset, "btc_holdings", "MSTR_REPORTED_BTC_TABLE_UNRESOLVED")
            cash = re.search(r"As of " + DATE_RE + r", the balances of the USD Reserve and USD Cash were \$([\d.]+) (million|billion) and \$([\d.]+) (million|billion), respectively", text, re.I)
            if cash:
                at = _date_ms(cash)
                burdens[asset].append(cash_row(at, "MSTR_SEPARATELY_DISCLOSED_USD_CASH_RESERVE",
                    usd_reserve_usd=_scale(cash.group(4), cash.group(5)),
                    usd_cash_usd=_scale(cash.group(6), cash.group(7)),
                    reserve_separate_from_cash=True,
                    reserve_usable_for_carry=(True if re.search(
                        r"USD Reserve.*?intended to support the payment of dividends.*?interest on its outstanding indebtedness", text) else None)))
            # Each disclosed use is independent of the other uses and of a
            # separate cash-balance snapshot. Repeated wording is one fact.
            def amount_for(key, patterns):
                values = {_scale(v)*1e6 for pattern in patterns for v in re.findall(pattern, text, re.I)}
                if len(values) > 1:
                    block(asset, key, "CONFLICTING_REPORTED_PERIOD_AMOUNT")
                return next(iter(values)) if len(values) == 1 else None
            for payment_key, payment_destination, payment_noun in (
                    ("preferred-dividends-paid", "PREFERRED_DIVIDENDS_PAID", "dividends on its preferred stock"),
                    ("convertible-interest-paid", "CONVERTIBLE_INTEREST_PAID", "interest on its convertible notes")):
                paid = amount_for(payment_key, [r"\$([\d.]+) million of the USD Reserve to fund the payment of " + payment_noun])
                if paid is not None:
                    period_fact(payment_key, "USD_RESERVE", payment_destination, paid,
                        aggregation_role="REPORTED_PAYMENT_NOT_ANNUAL_RUN_RATE")
            atm_uses = []
            for key, destination, noun in (("btc-purchase", "BTC_PURCHASE", "bitcoin purchases"),
                                          ("strc-repurchase-common-funded", "STRC_REPURCHASE", "repurchases of STRC Stock")):
                patterns = [r"\$([\d.]+) million in net proceeds from MSTR Stock sales were used to fund " + noun]
                if destination == "BTC_PURCHASE":
                    patterns.append(r"\$([\d.]+) million in bitcoin purchases were made using net proceeds from MSTR Stock sales")
                amount = amount_for(key, patterns)
                if amount is not None:
                    period_fact(key, "MSTR_COMMON_ISSUANCE", destination, amount,
                        aggregation_role="FUNDING_COMPONENT_NOT_ADDITIVE_WITH_TOTAL")
                    atm_uses.append(amount)
            for key, destination, noun in (("btc-purchase-cash-funded", "BTC_PURCHASE", "bitcoin purchases"),
                                          ("strc-repurchase-cash-funded", "STRC_REPURCHASE", "repurchases of STRC Stock")):
                patterns = [r"used \$([\d.]+) million of USD Cash to fund " + noun]
                if destination == "BTC_PURCHASE":
                    patterns.append(r"\$([\d.]+) million in bitcoin purchases were made using USD Cash")
                amount = amount_for(key, patterns)
                if amount is not None:
                    period_fact(key, "USD_CASH", destination, amount, liquidity_change_usd=-amount,
                        aggregation_role="FUNDING_COMPONENT_NOT_ADDITIVE_WITH_TOTAL")
            # Preserve the existing funding-use metric, not an inferred total
            # cash receipt. An explicit as-of balance remains necessary here.
            if atm_uses and cash:
                instrument = dict(**meta(at, "MSTR_REPORTED_COMMON_ISSUANCE_USE"),
                    instrument_id=accession + ":MSTR_COMMON", instrument_type="COMMON_ATM",
                    observed_funding_use_usd=sum(atm_uses) if len(periods) == 1 else None)
                instrument["source_evidence"].update(
                    observation_kind="PERIOD_FUNDING_USE_WITH_AS_OF_CAPACITY_NOT_EXECUTION_TIME", **period)
                out["funding_instruments"].append(instrument)
                if len(periods) != 1:
                    block(asset, "funding:observed_funding_use_usd", "FUNDING_USE_PERIOD_UNRESOLVED")
            parser = _LedgerTable()
            try:
                parser.feed(raw.decode("utf-8"))
            except ValueError:
                block(asset, "period_tables", "ISSUER_PERIOD_TABLE_INVALID")
                parser.tables = []
            def table_rows(claim, required):
                tables = [table for table in parser.tables if all(label in " ".join(" ".join(row) for row in table)
                    for label in required)]
                if len(tables) > 1:
                    block(asset, claim, "ISSUER_PERIOD_TABLE_AMBIGUOUS")
                return [" ".join(cell for cell in row if cell) for row in tables[0]] if len(tables) == 1 else []
            def single_row(claim, pattern, rows):
                matches = [re.fullmatch(pattern, row) for row in rows]
                matches = [match for match in matches if match]
                if len(matches) > 1:
                    block(asset, claim, "ISSUER_PERIOD_ROW_AMBIGUOUS")
                return matches[0] if len(matches) == 1 else None
            issuance = single_row("common_issuance", r"MSTR Stock ([\d,]+) \$ - \$ ([\d.]+)(?: \(\d+\))? \$ ([\d,.]+)",
                table_rows("common_issuance", ("During Period", "Shares Sold", "Net Proceeds (in millions)")))
            if issuance:
                period_fact("common-issuance", "MSTR_COMMON_ISSUANCE", "ISSUER_REPORTED_NET_PROCEEDS",
                    _scale(issuance[2])*1e6, new_common_shares_sold=_scale(issuance[1]),
                    amount_precision="ISSUER_ROUNDED_USD_MILLIONS",
                    net_proceeds_scope="NET_OF_SALES_COMMISSION" if "Net proceeds are presented net of sales commission" in text else "UNRESOLVED",
                    aggregation_role="SOURCE_PROCEEDS_NOT_ADDITIVE_WITH_USES")
                if atm_uses and cash:
                    out["funding_instruments"][-1]["reported_remaining_nominal_capacity_usd"] = _scale(issuance[3])*1e6
            purchase = single_row("btc_purchase_total", r"([\d,]+) \$ ([\d.]+) \$ ([\d,]+) ([\d,]+) \$ ([\d.]+) \$ ([\d,]+)",
                table_rows("btc_purchase_total", ("During Period", "BTC Purchased", "Aggregate BTC Holdings")))
            if purchase:
                period_fact("btc-purchase-total", "FUNDING_SOURCE_UNRESOLVED", "BTC_PURCHASE",
                    _scale(purchase[2])*1e6, btc_change=_scale(purchase[1]),
                    reported_average_price_usd=_scale(purchase[3]), reported_btc_holdings=_scale(purchase[4]),
                    cost_precision="ISSUER_ROUNDED_USD_MILLIONS",
                    cost_scope="INCLUDES_FEES_AND_EXPENSES" if "prices are inclusive of fees and expenses" in text else "UNRESOLVED",
                    aggregation_role="OVERLAPPING_TOTAL_NOT_ADDITIVE")
            repurchase = single_row("strc_repurchase_total", r"STRC Stock(?: \(\d+\))? ([\d,]+) \$ ([\d.]+)",
                table_rows("strc_repurchase_total", ("During Period", "Shares Repurchased", "Aggregate Purchase Price (in millions)")))
            if repurchase:
                period_fact("strc-repurchase-total", "FUNDING_SOURCE_UNRESOLVED", "STRC_REPURCHASE",
                    _scale(repurchase[2])*1e6, shares_repurchased=_scale(repurchase[1]),
                    cost_precision="ISSUER_ROUNDED_USD_MILLIONS",
                    aggregation_role="OVERLAPPING_TOTAL_NOT_ADDITIVE")
        out["source_binding"]["observations"].append(dict(source_ref=ref,
            disclosure_time=disclosed, first_seen_time=retrieved, retrieval_time=retrieved,
            role="DISCLOSURE_AND_CAPITAL_EVENT_AUTHORITY"))
    for asset, out in outputs.items():
        # Whole pairs, not arbitrary latest rows: retain the latest locally
        # visible filing's explicit comparison while rejecting conflicting
        # values across all retained filings at the same effective date.
        rows = out["asset_history"]
        overlay = {"asset_facts": {"coverage_state": "PARTIAL", "items": [dict(
            asset_fact_id=str(i), fact_type="BTC_SHARE_PAIR", issuer_id=out["issuer_id"],
            quality_state="VALID_REPORTED", effective_at_ms=r["effective_time"],
            value=[r["btc_holdings"], r["diluted_shares"]], unit="BTC_AND_SHARES",
            source_refs=[{"evidence_hash": r["source_evidence"]["raw_sha256"]}]) for i, r in enumerate(rows)]}}
        history = select_fact_history(overlay, fact_type="BTC_SHARE_PAIR", issuer_id=out["issuer_id"])
        if history.get("reason") == "CONFLICTING_FACTS_AT_SAME_EFFECTIVE_TIME":
            out["asset_history"] = []
            block(asset, "asset_history", history["reason"])
        elif rows:
            latest = max(rows, key=lambda r: (r["effective_time"], r["disclosure_time"]))
            out["asset_history"] = sorted([r for r in rows if r["source_ref"] == latest["source_ref"]], key=lambda r: r["effective_time"])
        reconciled, conflicts = _reconcile_archived_cash(burdens[asset])
        out["source_binding"]["cash_conflicts"] = conflicts
        for conflict in conflicts:
            block(asset, "burden:" + conflict["claim"], conflict["code"])
        br = sorted(reconciled, key=lambda r: (r["effective_time"], r["disclosure_time"]))
        if br:
            latest = br[-1]
            pair = [r for r in br if r["basis_ref"] == latest["basis_ref"]]
            out["burden_current"] = latest
            older = [r for r in pair if r["effective_time"] < latest["effective_time"]]
            if older:
                out["burden_previous"] = older[-1]
    for receipt_path in sorted((root / "ledger-raw").glob("retrieval-*.json")):
        receipt = json.loads(receipt_path.read_text(encoding="utf-8-sig"))
        try:
            digest = receipt.get("evidence_hash", "")
            if not re.fullmatch(r"[a-f0-9]{64}", digest):
                raise ValueError("LEDGER_HASH_INVALID")
            retrieved = receipt.get("retrieved_at_ms")
            if (receipt.get("source_url") != "https://www.strategy.com/ledger"
                    or receipt.get("http_status") != 200
                    or type(retrieved) is not int or retrieved > as_of_ms):
                raise ValueError("LEDGER_SOURCE_OR_LOCAL_VISIBILITY_INVALID")
            raw = (root / "ledger-raw" / f"ledger-{digest}.html").read_bytes()
            if hashlib.sha256(raw).hexdigest() != digest:
                raise ValueError("LEDGER_RAW_HASH_MISMATCH")
            rows = parse_strategy_ledger(raw, source_url=receipt["source_url"], retrieved_at_ms=retrieved)
            outputs["MSTR"]["source_binding"]["observations"].append({
                "claim": "REPORTED_OBSERVATION_NOT_EFFECTIVE_TIME",
                "ct_binding_state": "NOT_CT_BOUND", "reported_comparison": build_ledger_ratio_data(rows)})
        except (ValueError, OSError, UnicodeError) as exc:
            block("MSTR", "ledger", "ARCHIVE_RAW_UNAVAILABLE" if isinstance(exc, OSError) else str(exc))
    for path in sorted((root / 'shares-raw').glob('retrieval-*.json')):
        try:
            outputs['MSTR']['source_binding']['observations'].extend(_archived_strategy_shares(root, as_of_ms, path))
        except (ValueError, OSError, UnicodeError) as exc:
            block('MSTR', 'dated_adso_research', 'ARCHIVE_RAW_UNAVAILABLE' if isinstance(exc, OSError) else str(exc))
    # Ledger is still not an effective-date authority; dated research does not
    # satisfy the existing formal four-clock/dilution/valuation contracts.
    dated_adso = any(r.get('claim') == 'DATED_ADSO_RESEARCH_OBSERVATION'
                     for r in outputs['MSTR']['source_binding']['observations'])
    block("MSTR", "asset_history", "ADSO_FORMAL_DISCLOSURE_AND_DILUTION_INPUTS_UNPROVEN"
          if dated_adso else "ADSO_EFFECTIVE_TIME_UNRESOLVED")
    return outputs


def capture_mnav_quotes(archive: Path) -> Path:
    """Keep each daily capture immutable. Failed symbols never inherit old bytes."""
    from http.client import HTTPException
    from tempfile import mkdtemp

    folder = archive / "market-raw"
    folder.mkdir(parents=True, exist_ok=True)
    batch = Path(mkdtemp(prefix="quotes-", dir=folder))
    for symbol in ("MSTR", "ASST", "BTC-USD"):
        url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
               "?interval=1m&range=1d&includePrePost=true")
        request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        try:
            with urllib.request.urlopen(request, timeout=12) as response:
                if response.status != 200 or response.geturl() != url:
                    raise ValueError("UNEXPECTED_MARKET_RESPONSE")
                raw = response.read(4_000_001)
                if len(raw) > 4_000_000:
                    raise ValueError("MARKET_RESPONSE_TOO_LARGE")
        except (HTTPException, OSError, ValueError) as exc:
            receipt = dict(source_ref=url, failure=type(exc).__name__)
        else:
            receipt = dict(source_ref=url, retrieval_time=int(time.time() * 1000),
                           raw_sha256=hashlib.sha256(raw).hexdigest())
            (batch / f"{symbol}.raw").write_bytes(raw)
        (batch / f"{symbol}.json").write_text(json.dumps(receipt), encoding="utf-8")
    pointer = batch / "latest"
    pointer.write_text(batch.name, encoding="ascii")
    pointer.replace(folder / "latest")
    return batch


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser()

    parser.add_argument("--output", required=True)
    parser.add_argument("--raw-archive-dir")
    parser.add_argument("--capture-strategy-shares", action="store_true")
    parser.add_argument("--expected-shares-date")
    parser.add_argument("--expected-shares-btc", type=float)
    parser.add_argument("--mstr-source", choices=("LEDGER", "SEC"), default="LEDGER")

    parser.add_argument(
        "--user-agent",
        required=True,
        help=(
            "SEC declared User-Agent containing "
            "application identity and contact email"
        ),
    )

    parser.add_argument(
        "--max-filings",
        type=int,
        default=30,
    )

    return parser


def main() -> int:
    args = _parser().parse_args()

    if args.capture_strategy_shares:
        if args.expected_shares_date is None or args.expected_shares_btc is None:
            raise ValueError("Capture requires explicit SEC anchor date and BTC")
        proof = capture_strategy_shares_archive(
            Path(args.raw_archive_dir) if args.raw_archive_dir else Path(args.output).parent / "raw",
            expected_date=args.expected_shares_date, expected_btc=args.expected_shares_btc)
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(proof, ensure_ascii=False, indent=2), encoding="utf-8")
        return 0 if proof["state"] == "RESEARCH_AVAILABLE" else 2

    proof = build_live_issuer_ratio_proof(
        user_agent=args.user_agent,
        max_filings=args.max_filings,
        raw_archive_dir=Path(args.raw_archive_dir) if args.raw_archive_dir
        else Path(args.output).parent / "raw",
        mstr_source=args.mstr_source,
    )

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)

    temp = output.with_suffix(
        output.suffix + ".tmp"
    )

    temp.write_text(
        json.dumps(
            proof,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        ),
        encoding="utf-8",
    )

    temp.replace(output)

    print("ISSUER_RATIO_LIVE_CANDIDATE_WRITTEN")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
