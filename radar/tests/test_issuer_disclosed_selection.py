from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from crt_radar.issuer_disclosed_selection import _select, _sec_coverage, build_disclosed_archive_selection

DAY=86400000
T=3*DAY
D=T+1000

def fact(field, value, day="1970-01-01", seen=2*DAY, disclosed=DAY):
    return dict(field=field,value=value,effective_date=day,first_seen_time=seen,
                disclosure_time=disclosed,retrieval_time=seen,source_ref="synthetic:"+str(value),
                raw_sha256="a"*64)

class ArchiveSelectionTests(unittest.TestCase):
    def test_fieldwise_visible_and_no_backfill(self):
        rows=[fact("diluted_shares",100),fact("btc_holdings",20),
              fact("btc_holdings",21,"1970-01-02",seen=T+10,disclosed=2*DAY)]
        selected, blocked=_select(rows,T)
        self.assertEqual(selected["diluted_shares"]["value"],100)
        self.assertNotIn("btc_holdings",selected)
        self.assertIn("POSSIBLE_SUPERSEDING_FACT_NOT_LOCALLY_VISIBLE",[x["code"] for x in blocked])
        rows[-1]["first_seen_time"]=T-1
        selected,_=_select(rows,T)
        self.assertEqual(selected["btc_holdings"]["value"],21)

    def test_same_day_conflict_and_post_cutoff(self):
        rows=[fact("btc_holdings",20),fact("btc_holdings",21),fact("diluted_shares",100)]
        s,b=_select(rows,T)
        self.assertNotIn("btc_holdings",s)
        self.assertIn("SAME_DATE_CONFLICT_UNRESOLVED",[x["code"] for x in b])
        rows[1]["disclosure_time"]=T+1
        rows[1]["first_seen_time"]=T+2
        s,_=_select(rows,T)
        self.assertEqual(s["btc_holdings"]["value"],20)

    def test_no_self_signed_api_or_missing_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            r=build_disclosed_archive_selection(tmp,valuation_ms=T,decision_ms=D)
            self.assertEqual(r["state"],"BLOCKED")
            self.assertEqual(r["reason"],"ARCHIVE_REPARSE_FAILED")
            with self.assertRaises(TypeError):
                build_disclosed_archive_selection(tmp,valuation_ms=T,decision_ms=D,
                    issuer_selection={"coverage_state":"COMPLETE"})

    def test_index_cannot_claim_complete_when_raw_missing_or_event_unreviewed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);folder=root/"sec-disclosures";folder.mkdir()
            raw=json.dumps(dict(cik=1920406,filings={"recent":dict(
                accessionNumber=["0001234567-26-000001"],
                acceptanceDateTime=["1970-01-02T00:00:00.000Z"],
                primaryDocument=["asst.htm"],form=["8-K/A"])})).encode()
            (folder/"ASST-submissions.json").write_bytes(raw)
            manifest=[dict(asset="ASST",accession="0001234567-26-000001",
                issuer_index_raw_sha256=hashlib.sha256(raw).hexdigest(),
                issuer_index_retrieved_at_ms=T-1)]
            r=_sec_coverage(root,manifest,"ASST",{"btc_holdings":fact("btc_holdings",20)},T,D)
            self.assertEqual(r["coverage_state"],"BLOCKED")
            self.assertEqual(r["events"][0]["primary_state"],"MISSING_OR_UNVERIFIED")
            self.assertIn("SEC_INDEX_DOES_NOT_COVER_VALUATION_CUTOFF",r["blockers"])

    def test_reparsed_rows_do_not_grant_scope_or_formal_authority(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);folder=root/"sec-disclosures";folder.mkdir()
            (folder/"manifest.json").write_text("[]")
            row=dict(claim="REPORTED_AFDS_PAIR_RESEARCH_ONLY",btc_holdings=20,diluted_shares=100,
                     disclosure_time=DAY,first_seen_time=2*DAY,retrieval_time=2*DAY,
                     source_ref="synthetic:raw",source_evidence={"effective_date":"1970-01-01","raw_sha256":"a"*64})
            parsed={"ASST":{"source_binding":{"observations":[row],"blockers":[]}},
                    "MSTR":{"source_binding":{"observations":[],"blockers":[]}}}
            # Mock parser boundary only; true original replay is separately executed.
            with patch("crt_radar.issuer_disclosed_selection.build_archived_issuer_ct_inputs",return_value=parsed):
                r=build_disclosed_archive_selection(root,valuation_ms=T,decision_ms=D)
            self.assertEqual(r["formal_mnav_state"],"BLOCKED")
            self.assertEqual(r["issuers"]["ASST"]["selected_facts"]["btc_holdings"]["value"],20)
            self.assertEqual(r["issuers"]["ASST"]["state"],"BLOCKED")
