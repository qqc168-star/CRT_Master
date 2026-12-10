import tempfile
import unittest
from unittest.mock import patch

from crt_radar.issuer_ratio_market_health_source import (
    capture_strategy_shares_archive, _reported_strive_settled_btc,
    _reported_strive_all_dilutive_scope,
    STRATEGY_SHARES_URLS, STRATEGY_NOTES_URL,
)


def capture_stub(url, directory, name):
    return dict(source_url=url, retrieved_at_ms=1000,
                sha256="a"*64, length=1), url.encode()


def parser_stub(raw, notes, *, retrieved_at_ms):
    date, btc, shares = ("2026-08-09", 840447, 423850000) if raw.decode() == STRATEGY_SHARES_URLS[0] else (
        "2026-12-06", 853000, 463812000)
    return [dict(as_of_date=date, btc_holdings=btc, diluted_shares=shares)]


class StrategyCaptureCandidateTests(unittest.TestCase):
    def test_stale_canonical_is_not_selected(self):
        with tempfile.TemporaryDirectory() as root, patch(
                "crt_radar.issuer_ratio_market_health_source._capture_strategy_html", side_effect=capture_stub), patch(
                "crt_radar.issuer_ratio_market_health_source.parse_strategy_shares", side_effect=parser_stub):
            out = capture_strategy_shares_archive(root, expected_date="2026-12-06", expected_btc=853000)
            self.assertEqual(out["state"], "RESEARCH_AVAILABLE")
            self.assertEqual(out["shares"]["source_url"], STRATEGY_SHARES_URLS[1])
            self.assertEqual(out["formal_valuation_state"], "BLOCKED")
            self.assertEqual(len(out["observations"]), 2)

    def test_no_matching_anchor_fails_closed(self):
        with tempfile.TemporaryDirectory() as root, patch(
                "crt_radar.issuer_ratio_market_health_source._capture_strategy_html", side_effect=capture_stub), patch(
                "crt_radar.issuer_ratio_market_health_source.parse_strategy_shares", side_effect=parser_stub):
            out = capture_strategy_shares_archive(root, expected_date="2026-12-07", expected_btc=854000)
            self.assertEqual(out["reason"], "SHARES_EXPECTED_ANCHOR_NOT_FOUND")

    def test_newer_candidate_does_not_fall_back_to_old(self):
        with tempfile.TemporaryDirectory() as root, patch(
                "crt_radar.issuer_ratio_market_health_source._capture_strategy_html", side_effect=capture_stub), patch(
                "crt_radar.issuer_ratio_market_health_source.parse_strategy_shares", side_effect=parser_stub):
            out = capture_strategy_shares_archive(root, expected_date="2026-08-09", expected_btc=840447)
            self.assertEqual(out["reason"], "SHARES_EXPECTED_ANCHOR_SUPERSEDED")

    def test_same_date_conflict_rejected(self):
        def conflict(raw, notes, *, retrieved_at_ms):
            rows = parser_stub(raw, notes, retrieved_at_ms=retrieved_at_ms)
            rows[-1].update(as_of_date="2026-12-06", btc_holdings=853000)
            return rows
        with tempfile.TemporaryDirectory() as root, patch(
                "crt_radar.issuer_ratio_market_health_source._capture_strategy_html", side_effect=capture_stub), patch(
                "crt_radar.issuer_ratio_market_health_source.parse_strategy_shares", side_effect=conflict):
            out = capture_strategy_shares_archive(root, expected_date="2026-12-06", expected_btc=853000)
            self.assertEqual(out["reason"], "SHARES_SAME_DATE_SCOPE_OR_VALUE_CONFLICT")

    def test_amended_settlement_stays_separate_from_shares(self):
        text = ("This Amendment No. 1 on Form 8-K/A amends the Original Report. "
                "In addition to the above correction, on December 7, 2026, the Company settled "
                "the previously reported purchase of approximately 667.85 bitcoin for $30.0 million. "
                "Following this transaction, the Company holds 44,210.2 bitcoin.")
        row = _reported_strive_settled_btc(text, disclosed=1796688000000)
        self.assertIsNotNone(row)
        self.assertEqual(row["btc_holdings"], 44210.2)
        self.assertNotIn("diluted_shares", row)
        self.assertEqual(row["formal_valuation_state"], "BLOCKED")
        self.assertIsNone(_reported_strive_settled_btc(text.replace("settled", "will settle"), disclosed=1796688000000))
        self.assertIsNone(_reported_strive_settled_btc(text, disclosed=1))

    def test_new_scope_footnote_without_following_number(self):
        scope = ("Effective Common Shares Outstanding plus shares underlying all potentially "
                 "dilutive securities, including options and unvested employee stock awards")
        text = "(4) Assumed Fully Diluted Shares Outstanding represents " + scope + ". In addition to the purchase"
        self.assertEqual(_reported_strive_all_dilutive_scope(text), scope)
        self.assertIsNone(_reported_strive_all_dilutive_scope("Assumed Fully Diluted Shares Outstanding represents other shares."))
        self.assertIsNone(_reported_strive_all_dilutive_scope(text + " " + text))

    def test_notes_unavailable_does_not_prevent_independent_capture(self):
        from urllib.error import HTTPError
        visited = []
        def capture(url, directory, name):
            visited.append(url)
            if url == STRATEGY_NOTES_URL:
                raise HTTPError(url, 403, "Forbidden", None, None)
            return capture_stub(url, directory, name)
        with tempfile.TemporaryDirectory() as root, patch(
                "crt_radar.issuer_ratio_market_health_source._capture_strategy_html", side_effect=capture), patch(
                "crt_radar.issuer_ratio_market_health_source.parse_strategy_shares") as parse:
            out = capture_strategy_shares_archive(root, expected_date="2026-12-06", expected_btc=853000)
            self.assertEqual(visited, [STRATEGY_NOTES_URL, *STRATEGY_SHARES_URLS])
            self.assertEqual(len(out["raw_captures"]), 2)
            self.assertEqual(out["reason"], "SHARES_SEMANTIC_SOURCE_UNAVAILABLE")
            self.assertEqual(out["formal_valuation_state"], "BLOCKED")
            self.assertEqual(out["errors"][0]["http_status"], 403)
            parse.assert_not_called()
