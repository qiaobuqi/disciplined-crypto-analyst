import importlib.util
import json
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("analyze_snapshot", ROOT / "scripts" / "analyze_snapshot.py")
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader
SPEC.loader.exec_module(MODULE)

JOURNAL_SPEC = importlib.util.spec_from_file_location("journal", ROOT / "scripts" / "journal.py")
JOURNAL = importlib.util.module_from_spec(JOURNAL_SPEC)
assert JOURNAL_SPEC.loader
JOURNAL_SPEC.loader.exec_module(JOURNAL)


def fixture(name):
    return json.loads((ROOT / "evals" / "files" / name).read_text(encoding="utf-8"))


class AnalyzeTests(unittest.TestCase):
    def test_btc_fixture_has_conditional_not_guaranteed_conclusion(self):
        result = MODULE.analyze(fixture("btc_snapshot.json"), fixture("btc_evidence.json"), "4H")
        self.assertEqual(result["recommendation"], "CONDITIONAL_LONG")
        self.assertGreaterEqual(result["coverage"], 0.8)
        self.assertEqual(result["pre_move_interpretation"], "异动条件聚类，不是拉盘概率")

    def test_scam_veto_overrides_bullish_market(self):
        evidence = fixture("btc_evidence.json")
        evidence["scam"] = {
            "relationship_grooming": True,
            "private_wallet_transfer": True,
            "withdrawal_blocked": True,
            "advance_fee_to_withdraw": True,
        }
        result = MODULE.analyze(fixture("btc_snapshot.json"), evidence, "4H")
        self.assertEqual(result["recommendation"], "AVOID")
        self.assertEqual(result["risk_score"], 100)
        self.assertTrue(result["scam"]["critical_flags"])

    def test_low_cap_risks_veto_bullish_chart(self):
        result = MODULE.analyze(fixture("moonx_snapshot.json"), fixture("moonx_evidence.json"), "1H")
        self.assertEqual(result["recommendation"], "AVOID")
        self.assertGreaterEqual(result["risk_score"], 75)
        self.assertIn("dangerous_contract_permissions", MODULE.SCAM_LABELS)

    def test_missing_independent_domains_forces_watch(self):
        snapshot = fixture("btc_snapshot.json")
        snapshot["derivatives"] = {}
        evidence = {"context": {}, "scam": {}}
        result = MODULE.analyze(snapshot, evidence, "4H")
        self.assertEqual(result["recommendation"], "WATCH")
        self.assertLess(result["coverage"], 0.45)

    def test_positive_technical_and_derivatives_only_stays_watch(self):
        evidence = {"context": {}, "scam": {}}
        result = MODULE.analyze(fixture("btc_snapshot.json"), evidence, "4H")
        self.assertEqual(result["coverage"], 0.55)
        self.assertEqual(result["recommendation"], "WATCH")

    def test_position_risk_is_capped_for_low_cap(self):
        evidence = fixture("btc_evidence.json")
        evidence["context"].update({"low_cap_or_meme": True, "accepted_risk_pct": 3.0})
        result = MODULE.analyze(fixture("btc_snapshot.json"), evidence, "4H")
        self.assertEqual(result["position_plan"]["effective_risk_pct"], 0.25)
        self.assertTrue(result["position_plan"]["downgraded"])

    def test_manual_scores_without_source_and_time_do_not_increase_coverage(self):
        evidence = fixture("btc_evidence.json")
        evidence["sentiment"].update({"source": None, "as_of": None})
        result = MODULE.analyze(fixture("btc_snapshot.json"), evidence, "4H")
        self.assertIsNone(result["domain_scores"]["sentiment"])
        self.assertIn("sentiment", result["missing_domains"])

    def test_low_cap_identity_gap_forces_watch(self):
        snapshot = fixture("btc_snapshot.json")
        evidence = fixture("btc_evidence.json")
        evidence["context"]["low_cap_or_meme"] = True
        result = MODULE.analyze(snapshot, evidence, "4H")
        self.assertTrue(result["identity_gap"])
        self.assertEqual(result["recommendation"], "WATCH")

    def test_journal_requires_more_than_one_outcome_for_calibration(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            analysis = MODULE.analyze(fixture("btc_snapshot.json"), fixture("btc_evidence.json"), "4H")
            analysis_path = Path(temp_dir) / "analysis.json"
            journal_path = Path(temp_dir) / "journal.jsonl"
            review_path = Path(temp_dir) / "review.json"
            analysis_path.write_text(json.dumps(analysis), encoding="utf-8")
            JOURNAL.add(Namespace(analysis=str(analysis_path), journal=str(journal_path)))
            JOURNAL.outcome(
                Namespace(
                    id=analysis["analysis_id"],
                    exit_price=82000.0,
                    mfe_pct=3.0,
                    mae_pct=-1.0,
                    notes=None,
                    journal=str(journal_path),
                )
            )
            result = JOURNAL.review(Namespace(journal=str(journal_path), output=str(review_path)))
            self.assertEqual(result["matched"], 1)
            self.assertFalse(result["calibration_ready"])


if __name__ == "__main__":
    unittest.main()
