"""Isolated public capture for the existing issuer archive reader."""
import hashlib
import json
import re
import time
from pathlib import Path
from urllib.parse import urljoin
from .issuer_ratio_market_health_source import (
    ASSETS, SEC_SUBMISSIONS, _request, _document_url, _accepted_ms,
    capture_mnav_quotes, capture_strategy_shares_archive, _LedgerTable, _plain, DATE_RE, _date_ms,
)

def capture(root: Path, *, user_agent: str, limit: int = 12):
    folder = root / "sec-disclosures"
    folder.mkdir(parents=True, exist_ok=False)
    manifest, failures = [], []
    def retain(name, raw):
        (folder / name).write_bytes(raw)
        return hashlib.sha256(raw).hexdigest()
    for asset, spec in ASSETS.items():
        try:
            raw = _request(f"{SEC_SUBMISSIONS}/CIK{spec['cik']}.json", user_agent)
            index_time = int(time.time()*1000)
            digest = retain(f"{asset}-submissions.json", raw)
            recent = json.loads(raw)["filings"]["recent"]
            if str(json.loads(raw)["cik"]).zfill(10) != spec["cik"]:
                raise ValueError("SEC_INDEX_CIK_MISMATCH")
        except Exception as exc:
            failures.append(dict(asset=asset, stage="index", reason=type(exc).__name__))
            continue
        count = 0
        for i, form in enumerate(recent["form"]):
            if form not in spec["forms"]:
                continue
            if count >= limit:
                break
            count += 1
            accession = recent["accessionNumber"][i]
            primary = recent["primaryDocument"][i]
            accepted = recent["acceptanceDateTime"][i]
            try:
                if not re.fullmatch(r"\d{10}-\d{2}-\d{6}", accession) or not re.fullmatch(r"[A-Za-z0-9_.-]+", primary):
                    raise ValueError("SEC_DOCUMENT_IDENTITY_INVALID")
                url = _document_url(spec["cik"], accession, primary)
                raw = _request(url, user_agent)
                now = int(time.time()*1000)
                if not 0 < _accepted_ms(accepted) <= index_time <= now:
                    raise ValueError("SEC_CLOCK_INVALID")
                row = dict(asset=asset, accession=accession, primary=primary,
                           accepted=accepted, source_url=url, retrieved_at_ms=now,
                           raw_sha256=retain(f"{asset}-{accession}.html", raw),
                           issuer_index_raw_sha256=digest,
                           issuer_index_retrieved_at_ms=index_time)
                manifest.append(row)
                links = set(re.findall(r"""href\s*=\s*["']([^"']+)["']""", raw.decode("utf-8"), re.I))
                for link in sorted(links):
                    name = link.rsplit("/",1)[-1]
                    allowed = (asset == "MSTR" and name == "mstr-ex99_1.htm") or (asset == "ASST" and re.fullmatch(r"(?:exhibit10[12]-[A-Za-z0-9_-]+|dp\d+_ex9901)\.htm", name))
                    target = _document_url(spec["cik"], accession, name)
                    if not allowed or urljoin(url, link) != target:
                        continue
                    if any(r["asset"]==asset and r["accession"]==accession and r["primary"]==name for r in manifest):
                        continue
                    try:
                        time.sleep(.15)
                        exhibit = _request(target, user_agent)
                        manifest.append(dict(asset=asset, accession=accession, primary=name,
                            accepted=accepted, source_url=target, retrieved_at_ms=int(time.time()*1000),
                            raw_sha256=retain(f"{asset}-{accession}-{name}.html", exhibit),
                            parent_document={k:row[k] for k in ("primary","raw_sha256","retrieved_at_ms")}))
                    except Exception as exc:
                        failures.append(dict(asset=asset, accession=accession, stage="exhibit", reason=type(exc).__name__))
            except Exception as exc:
                failures.append(dict(asset=asset, accession=accession, stage="primary", reason=type(exc).__name__))
            time.sleep(.15)
    (folder/"manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    # Derive the cross-check from the newest retained SEC purchase table,
    # not a remembered holding count or the shares page itself.
    anchors = []
    for row in manifest:
        if row["asset"] != "MSTR" or "parent_document" in row:
            continue
        raw = (folder / f"MSTR-{row['accession']}.html").read_bytes()
        parser = _LedgerTable()
        try:
            parser.feed(raw.decode("utf-8"))
            dates = list(re.finditer(r"as of\s+" + DATE_RE, _plain(raw), re.I))
            for table in parser.tables:
                flat = " ".join(" ".join(r) for r in table)
                if not all(x in flat for x in ("BTC Purchased", "Aggregate BTC Holdings")):
                    continue
                for cells in table:
                    match = re.fullmatch(r"([\d,]+) \$ ([\d.]+) \$ ([\d,]+) ([\d,]+) \$ ([\d.]+) \$ ([\d,]+)", " ".join(c for c in cells if c))
                    if match:
                        # Require the holding date in the table header itself.
                        table_dates = list(re.finditer(DATE_RE, flat, re.I))
                        unique = sorted(set(_date_ms(d) for d in table_dates))
                        if unique:
                            from datetime import datetime, timezone
                            date = datetime.fromtimestamp(unique[-1]/1000, timezone.utc).date().isoformat()
                            anchors.append((row["accepted"], date, int(match[4].replace(",",""))))
        except (ValueError, UnicodeError):
            continue
    shares = {"state":"BLOCKED","reason":"SEC_ANCHOR_UNRESOLVED"}
    if anchors:
        latest = max(a[0] for a in anchors)
        candidates = {(a[1],a[2]) for a in anchors if a[0]==latest}
        if len(candidates)==1:
            date, btc = candidates.pop()
            shares = capture_strategy_shares_archive(root, expected_date=date, expected_btc=btc)
    (root/"shares-capture-index.json").write_text(json.dumps(shares), encoding="utf-8")
    capture_mnav_quotes(root)
    result = dict(state="CAPTURE_ATTEMPTED", documents=len(manifest), failures=failures,
                  scope="BOUNDED_RECENT_FILINGS_NOT_COMPLETE_COVERAGE", action_output="NONE")
    (root/"capture-index.json").write_text(json.dumps(result), encoding="utf-8")
    return result
