import importlib.util
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("scan_top200", ROOT / "scripts" / "scan_top200.py")
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader
SPEC.loader.exec_module(MODULE)


class ScanTests(unittest.TestCase):
    def test_stable_and_wrapped_detection(self):
        self.assertTrue(MODULE.is_stablecoin("USDT", "Tether"))
        self.assertTrue(MODULE.is_stablecoin("X", "Example Stablecoin"))
        self.assertTrue(MODULE.is_wrapped_or_staked("WBTC", "Wrapped Bitcoin"))
        self.assertFalse(MODULE.is_stablecoin("BTC", "Bitcoin"))

    def test_regime_classification(self):
        self.assertEqual(MODULE.classify_regime(2, 8, 15), "broad_uptrend")
        self.assertEqual(MODULE.classify_regime(12, 20, 30), "extended_up")
        self.assertEqual(MODULE.classify_regime(-2, -8, -15), "broad_downtrend")
        self.assertEqual(MODULE.classify_regime(2, 3, -10), "rebound")
        self.assertEqual(MODULE.classify_regime(12, -30, 20), "short_term_rebound")

    def test_liquidity_score_penalizes_extremes(self):
        self.assertLess(MODULE.liquidity_score(0.001), MODULE.liquidity_score(0.08))
        self.assertLess(MODULE.liquidity_score(0.8), MODULE.liquidity_score(0.2))

    def test_pair_priority_prefers_usdt(self):
        pairs = [
            {"quote": "BTC", "quote_volume": 1000, "instrument": "A-BTC"},
            {"quote": "USDT", "quote_volume": 10, "instrument": "A-USDT"},
        ]
        self.assertEqual(MODULE.choose_pair(pairs)["instrument"], "A-USDT")


if __name__ == "__main__":
    unittest.main()
