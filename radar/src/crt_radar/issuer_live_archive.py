"""Isolated public capture for the existing issuer archive reader."""
import hashlib
import json
import re
import time
from pathlib import Path
from urllib.parse import urljoin
from .issuer_ratio_market_health_source import (
    ASSETS, SEC_SUBMISSIONS, _request, _document_url, _accepted_ms,
    capture_mnav_quotes, _capture_strategy_html, STRATEGY_NOTES_URL, STRATEGY_SHARES_URLS, parse_strategy_shares,
)

def capture(root: Path, *, user_agent: str, limit: int = 12):
    folder = root / "sec-disclosures"
    folder.mkdir(parents=True, exist_ok=False)
    manifest, failures = [], []
    coverage = {}
    def retain(name, raw):
        (folder / name).write_bytes(raw)
        return hashlib.sha256(raw).hexdigest()
    for asset, spec in ASSETS.items():
        try:
            raw = _request(f"{SEC_SUBMISSIONS}/CIK{spec['cik']}.json", user_agent)
            index_time = int(time.time()*1000)
            digest = retain(f"{asset}-submissions.json", raw)
            retain(f"{asset}-submissions-{digest}.json", raw)
            recent = json.loads(raw)["filings"]["recent"]
            if str(json.loads(raw)["cik"]).zfill(10) != spec["cik"]:
                raise ValueError("SEC_INDEX_CIK_MISMATCH")
        except Exception as exc:
            failures.append(dict(asset=asset, stage="index", reason=type(exc).__name__))
            continue
        # Governance capture is broader than the valuation parser's admitted forms.
        governance_forms = {"10-Q", "10-K", "10-Q/A", "10-K/A", "DEF 14A", "DEFA14A", "4", "4/A", "S-3", "S-3/A", "424B2", "424B3", "424B5", "FWP"}
        capture_forms = spec["forms"] | governance_forms
        eligible = sum(form in capture_forms for form in recent["form"])
        coverage[asset] = {"eligible_recent_index": eligible, "limit": limit,
                           "truncated": eligible > limit, "attempted": 0}
        # Explicit backlog inventory: capture limits must not hide unprocessed filings.
        candidates = [i for i, form in enumerate(recent["form"]) if form in capture_forms]
        candidates.sort(key=lambda i: recent["acceptanceDateTime"][i], reverse=True)
        pending = candidates[limit:]
        coverage[asset]["unattempted_filings"] = [
            {"accession": recent["accessionNumber"][i], "form": recent["form"][i],
             "accepted": recent["acceptanceDateTime"][i]}
            for i in pending
        ]
        coverage[asset]["historical_index_files"] = json.loads(raw)["filings"].get("files", [])
        count = 0
        for i in candidates[:limit]:
            form = recent["form"][i]
            count += 1
            coverage[asset]["attempted"] = count
            coverage[asset]["capture_forms"] = sorted(capture_forms)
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
                row = dict(asset=asset, accession=accession, primary=primary, form=form,
                           accepted=accepted, source_url=url, retrieved_at_ms=now,
                           raw_sha256=retain(f"{asset}-{accession}.html", raw),
                           issuer_index_raw_sha256=digest,
                           issuer_index_retrieved_at_ms=index_time)
                manifest.append(row)
                links = set(re.findall(r"""href\s*=\s*["']([^"']+)["']""", raw.decode("utf-8"), re.I))
                for link in sorted(links):
                    name = link.rsplit("/",1)[-1]
                    # Capture same-accession HTML attachments without issuer-specific filename assumptions.
                    allowed = bool(re.fullmatch(r"[A-Za-z0-9_.-]+\.html?", name, re.I)) and name != primary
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
    # V0.3: retain independently dated issuer facts; do not require
    # a matching SEC date to create a locally visible source receipt.
    directory = root / "shares-raw"
    directory.mkdir(exist_ok=True)
    shares = {"state": "BLOCKED", "errors": [], "observations": []}
    notes, note_raw = None, None
    try:
        notes, note_raw = _capture_strategy_html(STRATEGY_NOTES_URL, directory, "notes")
    except (OSError, ValueError, UnicodeError) as exc:
        shares["errors"].append({"url": STRATEGY_NOTES_URL, "reason": str(exc)})
    try:
        for url in STRATEGY_SHARES_URLS:
            try:
                entry, raw = _capture_strategy_html(url, directory, "shares")
                if note_raw is None:
                    shares.setdefault("unqualified_raw_captures", []).append(entry)
                    continue
                rows = parse_strategy_shares(raw, note_raw, retrieved_at_ms=entry["retrieved_at_ms"])
                shares["observations"].append((entry, rows))
            except (OSError, ValueError, UnicodeError) as exc:
                shares["errors"].append({"url":url,"reason":str(exc)})
        if shares["observations"]:
            latest = max(rows[-1]["as_of_date"] for _, rows in shares["observations"])
            candidates = [(e,r) for e,r in shares["observations"] if r[-1]["as_of_date"]==latest]
            if any(r[-1]!=candidates[0][1][-1] for _,r in candidates):
                shares["reason"]="SAME_DATE_CONFLICT"
            else:
                entry, rows = max(candidates,key=lambda x:x[0]["retrieved_at_ms"])
                receipt = dict(shares=entry, notes=notes, state="RESEARCH_AVAILABLE",
                               current=rows[-1], action_output="NONE")
                with (directory/f"retrieval-{entry['retrieved_at_ms']}-{entry['sha256']}.json").open("x") as f:
                    json.dump(receipt,f)
                shares["state"]="RESEARCH_AVAILABLE"
    except (OSError, ValueError, UnicodeError) as exc:
        shares["errors"].append({"reason":str(exc)})
    (root/"shares-capture-index.json").write_text(json.dumps(shares), encoding="utf-8")
    try:
        from .issuer_ratio_market_health_source import parse_strategy_ledger
        entry, raw = _capture_strategy_html("https://www.strategy.com/ledger", directory, "ledger")
        rows = parse_strategy_ledger(raw, source_url="https://www.strategy.com/ledger", retrieved_at_ms=entry["retrieved_at_ms"])
        shares["ledger_probe"] = {"state": "PARSED" if rows else "EMPTY", "count": len(rows), "latest": rows[-1] if rows else None, "receipt": entry}
    except (OSError, ValueError, UnicodeError) as exc:
        shares["ledger_probe"] = {"state": "BLOCKED", "reason": str(exc)}
    (root/"shares-capture-index.json").write_text(json.dumps(shares), encoding="utf-8")
    capture_mnav_quotes(root)
    result = dict(state="CAPTURE_ATTEMPTED", documents=len(manifest), failures=failures,
                  scope="BOUNDED_RECENT_FILINGS_NOT_COMPLETE_COVERAGE", action_output="NONE",
                  coverage=coverage, event_window_state="NOT_VERIFIED",
                  event_window_reason="NO_LAST_SUCCESS_WATERMARK")
    (root/"capture-index.json").write_text(json.dumps(result), encoding="utf-8")
    return result
