import importlib.util
import json
import tempfile
import unittest
from argparse import Namespace
from datetime import datetime, timedelta, timezone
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

MARKET_SPEC = importlib.util.spec_from_file_location("market_snapshot", ROOT / "scripts" / "market_snapshot.py")
MARKET = importlib.util.module_from_spec(MARKET_SPEC)
MARKET_SPEC.loader.exec_module(MARKET)

PUBLIC_SPEC = importlib.util.spec_from_file_location("public_evidence", ROOT / "scripts" / "public_evidence.py")
PUBLIC = importlib.util.module_from_spec(PUBLIC_SPEC)
PUBLIC_SPEC.loader.exec_module(PUBLIC)


def fixture(name):
    return json.loads((ROOT / "evals" / "files" / name).read_text(encoding="utf-8"))


class AnalyzeTests(unittest.TestCase):
    def test_week_comparison_requires_complete_utc_days(self):
        today = datetime(2026, 8, 25).date()
        series = {today - timedelta(days=i): 2 if i <= 7 else 1 for i in range(15)}
        series[today] = 999
        self.assertEqual(PUBLIC.comparison(series, today)["change_pct"], 100)
        del series[today - timedelta(days=4)]
        with self.assertRaises(KeyError):
            PUBLIC.comparison(series, today)

    def test_pool_side_identity_deduplication_and_staleness(self):
        now = datetime(2026, 8, 25, 8, tzinfo=timezone.utc)
        token = PUBLIC.POOLS["LINK"][0]
        def trade(key, source, dest, usd):
            return {"id": key, "attributes": {"block_timestamp": now.isoformat(),
                    "from_token_address": source, "to_token_address": dest, "volume_in_usd": usd}}
        buy = trade("buy", PUBLIC.WETH, token, 12)
        sell = trade("sell", token, PUBLIC.WETH, 3)
        other = trade("other", PUBLIC.WETH, "unrelated", 1000)
        result = PUBLIC.pool_flow([buy, sell, buy, other], "LINK", now)
        self.assertEqual((result["count"], result["net_usd"]), (2, 9))
        with self.assertRaises(ValueError):
            PUBLIC.pool_flow([buy], "LINK", now + timedelta(hours=2))

    def test_dated_evidence_has_partial_weight_and_unread_news_has_none(self):
        snapshot = fixture("btc_snapshot.json")
        row = {"asset": "btc", "time": "2026-08-24T00:00:00Z", "FlowInExUSD": 20, "FlowOutExUSD": 10}
        snapshot["public_evidence"] = {
            "symbol": "BTC", "day_utc": "2026-08-24", "collected_at": snapshot["generated_at"],
            "flow": PUBLIC.exchange_flow([row], "BTC", datetime(2026, 8, 25).date()),
            "sources": {"flow": {"status": "ok"}}, "news": [{"title": "BTC"}],
        }
        result = MODULE.analyze(snapshot, {}, "4H")
        self.assertLess(result["domain_scores"]["onchain"], 0)
        self.assertEqual(result["coverage"], 0.625)
        event = {"sentiment": {"source": "https://example.org/report", "evidence": "Reviewed event",
                               "independent": True, "as_of": "2026-08-25T01:00:00Z", "score": 0}}
        self.assertEqual(MODULE.analyze(snapshot, event, "4H")["coverage"], 0.675)
        for stamp in ["2026-08-21T00:00:00Z", "2026-08-25T09:00:00Z", "invalid"]:
            event["sentiment"]["as_of"] = stamp
            self.assertEqual(MODULE.analyze(snapshot, event, "4H")["coverage"], 0.625)
        snapshot["public_evidence"]["sources"]["flow"]["status"] = "error"
        self.assertEqual(MODULE.analyze(snapshot, {}, "4H")["coverage"], 0.55)

    def test_verified_article_is_not_pending_and_stale_override_falls_back(self):
        snapshot = fixture("btc_snapshot.json")
        as_of = snapshot["generated_at"]
        link = "https://example.org/article"
        snapshot["public_evidence"] = {
            "symbol": "BTC", "day_utc": "2026-08-24", "collected_at": as_of,
            "flow": {"kind": "exchange", "in_usd": 20, "out_usd": 10, "net_usd": 10, "provisional": True},
            "sources": {"flow": {"status": "ok", "url": link}},
            "news": [{"title": "Event", "url": link + "/?ref=rss", "published": as_of}],
        }
        common = dict(source=link, evidence="Reviewed event", independent=True, as_of=as_of)
        evidence = {"sentiment": dict(common, score=0), "onchain": dict(common, exchange_flow=1)}
        result = MODULE.analyze(snapshot, evidence, "4H")
        self.assertAlmostEqual(result["coverage_weights"]["onchain"], 0.0375)
        notes = "\n".join(MODULE.public_notes(result))
        self.assertIn("已核验消息", notes)
        self.assertNotIn("待核对原文", notes)
        evidence["onchain"]["as_of"] = "2026-08-10T00:00:00Z"
        result = MODULE.analyze(snapshot, evidence, "4H")
        self.assertAlmostEqual(result["coverage_weights"]["onchain"], 0.075)
        self.assertLess(result["domain_scores"]["onchain"], 0)

    def test_stale_quote_suppresses_scenario(self):
        snapshot = fixture("btc_snapshot.json")
        snapshot["source_status"]["okx_ticker"] = {"status": "missing_or_stale"}
        result = MODULE.analyze(snapshot, fixture("btc_evidence.json"), "4H")
        self.assertEqual(result["recommendation"], "WATCH")
        self.assertIsNone(result["scenario"])
        self.assertIsNone(result["position_plan"])

    def test_volume_direction_uses_same_bar(self):
        data = {"volume_z20": 2, "bar_change_pct": -1, "return_24bars_pct": 10}
        self.assertLess(MODULE.score_technical(data)[0], 0)

    def test_closed_range_and_turnover_exclude_live_bar(self):
        candles = [dict(ts=i, open=15, high=16, low=14, close=15, quote_volume=100, confirmed=True)
                   for i in range(21)]
        candles[3]["low"] = 10
        candles[18]["high"] = 20
        candles[20]["quote_volume"] = 200
        candles.append(dict(confirmed=False, high=50, low=1))
        data = MARKET.summarize_timeframe(candles)
        self.assertEqual(data["quote_volume_ratio20"], 2)
        self.assertAlmostEqual(data["fibonacci"]["levels"]["38.2%"], 16.18)
        candles[20]["low"] = 9
        self.assertAlmostEqual(MARKET.summarize_timeframe(candles)["fibonacci"]["levels"]["38.2%"], 13.202)
        candles[20]["high"] = 21
        self.assertIsNone(MARKET.summarize_timeframe(candles)["fibonacci"])

    def test_hourly_oi_requires_matching_pair(self):
        hour = MARKET.HOUR_MS
        series = [(i*hour, 100+i, 0) for i in range(26)]
        bars = [dict(ts=i*hour, close=200+i, confirmed=True) for i in range(25)]
        data = MARKET.oi_comparison(series, bars, 25*hour)
        self.assertAlmostEqual(data["oi_change_24periods_pct"], 24)
        self.assertAlmostEqual(data["spot_change_24h_pct"], 12)
        self.assertIsNone(MARKET.oi_comparison(series[1:], bars, 25*hour)["oi_change_24periods_pct"])

    def test_no_equity_needed_for_directional_reward_risk(self):
        context = dict(entry=10, invalidation=11, target=8)
        self.assertEqual(MODULE.check_levels(context)["reward_risk_ratio"], 2)
        context["target"] = 12
        self.assertIn("error", MODULE.check_levels(context))
        evidence = fixture("btc_evidence.json")
        evidence["context"] = dict(entry=10, invalidation=9, target=11)
        result = MODULE.analyze(fixture("btc_snapshot.json"), evidence, "4H")
        self.assertEqual(result["recommendation"], "WATCH")
        self.assertIsNone(result["position_plan"])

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
