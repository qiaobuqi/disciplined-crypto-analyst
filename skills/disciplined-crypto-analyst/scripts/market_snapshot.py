#!/usr/bin/env python3
"""Collect a read-only crypto market snapshot from public OKX/CoinGecko APIs."""

from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen


USER_AGENT = "disciplined-crypto-analyst/1.0 (+read-only research)"
OKX = "https://www.okx.com"
COINGECKO = "https://api.coingecko.com/api/v3"
GECKOTERMINAL = "https://api.geckoterminal.com/api/v2"


def iso_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def fetch_json(url: str, retries: int = 3, timeout: int = 15) -> Any:
    last_error: Exception | None = None
    for attempt in range(retries):
        try:
            request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
            with urlopen(request, timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            last_error = exc
            if exc.code != 429 or attempt == retries - 1:
                raise
        except (URLError, TimeoutError, json.JSONDecodeError) as exc:
            last_error = exc
            if attempt == retries - 1:
                raise
        time.sleep(2**attempt)
    raise RuntimeError(f"request failed: {last_error}")


def okx(path: str, params: dict[str, Any]) -> list[Any]:
    payload = fetch_json(f"{OKX}{path}?{urlencode(params)}")
    if payload.get("code") != "0":
        raise RuntimeError(f"OKX {path}: {payload.get('code')} {payload.get('msg')}")
    return payload.get("data", [])


def f(value: Any) -> float | None:
    try:
        if value in (None, ""):
            return None
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError):
        return None


def pct_change(new: float | None, old: float | None) -> float | None:
    if new is None or old in (None, 0):
        return None
    return (new / old - 1.0) * 100.0


def ema(values: list[float], period: int) -> list[float]:
    if not values:
        return []
    alpha = 2.0 / (period + 1.0)
    result = [values[0]]
    for value in values[1:]:
        result.append(alpha * value + (1.0 - alpha) * result[-1])
    return result


def rsi(values: list[float], period: int = 14) -> float | None:
    if len(values) <= period:
        return None
    deltas = [values[i] - values[i - 1] for i in range(1, len(values))]
    gains = [max(delta, 0.0) for delta in deltas]
    losses = [max(-delta, 0.0) for delta in deltas]
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for gain, loss in zip(gains[period:], losses[period:]):
        avg_gain = (avg_gain * (period - 1) + gain) / period
        avg_loss = (avg_loss * (period - 1) + loss) / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100.0 - 100.0 / (1.0 + rs)


def atr(candles: list[dict[str, Any]], period: int = 14) -> float | None:
    if len(candles) <= period:
        return None
    ranges: list[float] = []
    for i in range(1, len(candles)):
        high = candles[i]["high"]
        low = candles[i]["low"]
        prev_close = candles[i - 1]["close"]
        ranges.append(max(high - low, abs(high - prev_close), abs(low - prev_close)))
    value = sum(ranges[:period]) / period
    for true_range in ranges[period:]:
        value = (value * (period - 1) + true_range) / period
    return value


def zscore(values: list[float], window: int = 20) -> float | None:
    if len(values) < window:
        return None
    sample = values[-window:]
    stdev = statistics.pstdev(sample)
    if stdev == 0:
        return 0.0
    return (sample[-1] - statistics.mean(sample)) / stdev


def parse_candles(rows: list[list[str]]) -> list[dict[str, Any]]:
    candles = []
    for row in reversed(rows):
        if len(row) < 9:
            continue
        candles.append(
            {
                "ts": int(row[0]),
                "open": float(row[1]),
                "high": float(row[2]),
                "low": float(row[3]),
                "close": float(row[4]),
                "base_volume": float(row[5]),
                "quote_volume": float(row[7]),
                "confirmed": row[8] == "1",
            }
        )
    return candles


def fibonacci_range(confirmed: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Measure retracement from the later extreme of a fixed 20-bar window."""
    if len(confirmed) < 20:
        return None
    window = confirmed[-20:]
    high = max(window, key=lambda row: (row["high"], row["ts"]))
    low = min(window, key=lambda row: (row["low"], -row["ts"]))
    if low["ts"] == high["ts"] or high["high"] <= low["low"]:
        return None
    start, end = sorted([(low["ts"], low["low"]), (high["ts"], high["high"])])
    return {
        "start_ts": start[0], "start_price": start[1],
        "end_ts": end[0], "end_price": end[1],
        "bars_after_end": sum(row["ts"] > end[0] for row in window),
        "levels": {label: end[1] + ratio * (start[1] - end[1])
                   for label, ratio in (("38.2%", 0.382), ("50%", 0.5), ("61.8%", 0.618))},
    }


def summarize_timeframe(candles: list[dict[str, Any]]) -> dict[str, Any]:
    confirmed = [c for c in candles if c["confirmed"]]
    if len(confirmed) < 20:
        raise RuntimeError(f"only {len(confirmed)} confirmed candles available")
    closes = [c["close"] for c in confirmed]
    volumes = [c["quote_volume"] for c in confirmed]
    ema20_series = ema(closes, 20)
    ema50_series = ema(closes, 50)
    atr14 = atr(confirmed, 14)
    current = closes[-1]
    ema20_value = ema20_series[-1]
    ema50_value = ema50_series[-1]
    slope_lookback = min(5, len(ema20_series) - 1)
    ema20_slope_pct = pct_change(ema20_series[-1], ema20_series[-1 - slope_lookback])
    if current > ema20_value > ema50_value and (ema20_slope_pct or 0) > 0:
        trend = "up"
    elif current < ema20_value < ema50_value and (ema20_slope_pct or 0) < 0:
        trend = "down"
    else:
        trend = "mixed"
    recent = confirmed[-20:]
    previous = confirmed[-40:-20] if len(confirmed) >= 40 else confirmed[:-20]
    recent_high = max(c["high"] for c in recent)
    recent_low = min(c["low"] for c in recent)
    structure = "range"
    if previous:
        previous_high = max(c["high"] for c in previous)
        previous_low = min(c["low"] for c in previous)
        if recent_high > previous_high and recent_low > previous_low:
            structure = "higher_highs_lows"
        elif recent_high < previous_high and recent_low < previous_low:
            structure = "lower_highs_lows"
    lookback = min(24, len(closes) - 1)
    baseline = statistics.mean(volumes[-21:-1]) if len(volumes) >= 21 else None
    return {
        "confirmed_candles": len(confirmed),
        "last_confirmed_ts": confirmed[-1]["ts"],
        "last_close": current,
        "ema20": ema20_value,
        "ema50": ema50_value,
        "ema20_slope_pct": ema20_slope_pct,
        "rsi14": rsi(closes, 14),
        "atr14": atr14,
        "atr_pct": (atr14 / current * 100.0) if atr14 and current else None,
        "volume_z20": zscore(volumes, 20),
        "quote_volume_ratio20": volumes[-1] / baseline if baseline else None,
        "bar_change_pct": pct_change(current, confirmed[-1]["open"]),
        "fibonacci": fibonacci_range(confirmed),
        "return_24bars_pct": pct_change(closes[-1], closes[-1 - lookback]),
        "trend": trend,
        "structure": structure,
        "support_20": recent_low,
        "resistance_20": recent_high,
        "range_position": (current - recent_low) / (recent_high - recent_low) if recent_high > recent_low else 0.5,
    }


def source_call(snapshot: dict[str, Any], section: str, source: str, fn) -> Any:
    try:
        result = fn()
        if result == [] or result == {}:
            raise ValueError("empty response")
        snapshot["source_status"][section] = {"status": "ok", "source": source, "as_of": iso_now()}
        return result
    except Exception as exc:  # isolated source failures are part of the output
        snapshot["source_status"][section] = {
            "status": "error",
            "source": source,
            "as_of": iso_now(),
            "error": f"{type(exc).__name__}: {exc}",
        }
        return None


HOUR_MS = 3_600_000


def oi_comparison(series, candles, as_of):
    """Match two completed hourly OI buckets and the same spot candle closes."""
    end = as_of // HOUR_MS * HOUR_MS - HOUR_MS
    start = end - 24 * HOUR_MS
    interest = {row[0]: row[1] for row in series}
    closes = {c["ts"]: c["close"] for c in candles if c["confirmed"]}
    return {
        "oi_start_ts": start,
        "oi_end_ts": end,
        "oi_change_24periods_pct": pct_change(interest.get(end), interest.get(start)),
        "spot_change_24h_pct": pct_change(closes.get(end), closes.get(start)),
    }


def collect(args: argparse.Namespace) -> dict[str, Any]:
    symbol = args.symbol.upper()
    quote_ccy = args.quote.upper()
    spot = f"{symbol}-{quote_ccy}"
    swap = f"{spot}-SWAP"
    snapshot: dict[str, Any] = {
        "schema_version": "1.0",
        "generated_at": iso_now(),
        "asset": {
            "symbol": symbol,
            "quote": quote_ccy,
            "spot_instrument": spot,
            "swap_instrument": swap,
            "coingecko_id": args.coingecko_id,
            "network": args.network,
            "token_address": args.token_address,
        },
        "source_status": {},
        "market": {},
        "timeframes": {},
        "derivatives": {},
        "orderbook": {},
        "onchain": {},
    }

    if not getattr(args, "market_only", False) and not (args.network or args.token_address):
        if __package__:
            from .public_evidence import ASSETS, collect_public
        else:
            from public_evidence import ASSETS, collect_public
        if symbol in ASSETS and args.coingecko_id in (None, ASSETS[symbol]):
            snapshot["public_evidence"] = collect_public(symbol, fetch_json)

    for timeframe in [part.strip() for part in args.timeframes.split(",") if part.strip()]:
        rows = source_call(
            snapshot,
            f"okx_candles_{timeframe}",
            "OKX public market candles",
            lambda tf=timeframe: okx("/api/v5/market/candles", {"instId": spot, "bar": tf, "limit": args.bars}),
        )
        if rows:
            candles = parse_candles(rows)
            try:
                indicators = summarize_timeframe(candles)
            except Exception as exc:
                indicators = {"error": f"{type(exc).__name__}: {exc}"}
            snapshot["timeframes"][timeframe] = {"candles": candles, "indicators": indicators}

    ticker_rows = source_call(
        snapshot, "okx_ticker", "OKX public ticker", lambda: okx("/api/v5/market/ticker", {"instId": spot})
    )
    if ticker_rows:
        row = ticker_rows[0]
        snapshot["market"].update(
            {
                "last_price": f(row.get("last")),
                "open_24h": f(row.get("open24h")),
                "high_24h": f(row.get("high24h")),
                "low_24h": f(row.get("low24h")),
                "volume_quote_24h": f(row.get("volCcy24h")),
                "okx_ts": int(row.get("ts")) if row.get("ts") else None,
            }
        )
        snapshot["market"]["change_24h_pct"] = pct_change(snapshot["market"]["last_price"], snapshot["market"]["open_24h"])

    as_of = snapshot["market"].get("okx_ts") or int(time.time() * 1000)
    for key, hours in (("1H", 1), ("4H", 4)):
        block = snapshot["timeframes"].get(key)
        if not block:
            continue
        interval = hours * HOUR_MS
        last_open = as_of // interval * interval - interval
        times = [row["ts"] for row in block["candles"] if row["confirmed"]]
        if len(times) < 21 or times[-21:] != list(range(last_open - 20 * interval, last_open + 1, interval)):
            snapshot["source_status"][f"okx_candles_{key}"]["status"] = "missing_closed_bars"
            block["indicators"] = {"error": "最新21根已收盘K线不连续或延迟"}
    book_rows = source_call(
        snapshot, "okx_orderbook", "OKX public order book", lambda: okx("/api/v5/market/books", {"instId": spot, "sz": 20})
    )
    if book_rows:
        row = book_rows[0]
        asks = row.get("asks", [])
        bids = row.get("bids", [])
        ask_size = sum(float(level[1]) for level in asks)
        bid_size = sum(float(level[1]) for level in bids)
        best_ask = float(asks[0][0]) if asks else None
        best_bid = float(bids[0][0]) if bids else None
        total_size = ask_size + bid_size
        mid = (best_ask + best_bid) / 2 if best_ask and best_bid else None
        snapshot["orderbook"] = {
            "depth_levels": min(len(asks), len(bids)),
            "bid_size": bid_size,
            "ask_size": ask_size,
            "imbalance": (bid_size - ask_size) / total_size if total_size else None,
            "spread_bps": ((best_ask - best_bid) / mid * 10000.0) if mid else None,
            "as_of_ts": int(row.get("ts")) if row.get("ts") else None,
            "note": "single snapshot; cancellable orders can be spoofed",
        }

    funding_rows = source_call(
        snapshot, "okx_funding", "OKX public funding rate", lambda: okx("/api/v5/public/funding-rate", {"instId": swap})
    )
    if funding_rows:
        row = funding_rows[0]
        snapshot["derivatives"]["funding_rate"] = f(row.get("fundingRate"))
        snapshot["derivatives"]["funding_time"] = int(row.get("fundingTime")) if row.get("fundingTime") else None

    oi_rows = source_call(
        snapshot,
        "okx_oi_history",
        "OKX public open-interest statistics",
        lambda: okx("/api/v5/rubik/stat/contracts/open-interest-volume", {"ccy": symbol, "period": "1H"}),
    )
    if oi_rows:
        series = sorted(([int(row[0]), float(row[1]), float(row[2])] for row in oi_rows), key=lambda row: row[0])
        hourly = snapshot["timeframes"].get("1H", {}).get("candles", [])
        snapshot["derivatives"].update(
            {
                "oi_usd": series[-1][1],
                **oi_comparison(series, hourly, as_of),
                "oi_volume_latest_usd": series[-1][2],
                "oi_series_points": len(series),
            }
        )

    ls_rows = source_call(
        snapshot,
        "okx_long_short",
        "OKX public account long/short statistics",
        lambda: okx("/api/v5/rubik/stat/contracts/long-short-account-ratio", {"ccy": symbol, "period": "1H"}),
    )
    if ls_rows:
        series = sorted(([int(row[0]), float(row[1])] for row in ls_rows), key=lambda row: row[0])
        snapshot["derivatives"]["long_short_account_ratio"] = series[-1][1]
        snapshot["derivatives"]["long_short_series_points"] = len(series)

    taker_rows = source_call(
        snapshot,
        "okx_taker_volume",
        "OKX public taker-volume statistics",
        lambda: okx("/api/v5/rubik/stat/taker-volume", {"ccy": symbol, "instType": "CONTRACTS", "period": "1H"}),
    )
    latest = None
    if taker_rows:
        series = sorted(([int(row[0]), float(row[1]), float(row[2])] for row in taker_rows), key=lambda row: row[0])
        last_hour = as_of // HOUR_MS * HOUR_MS - HOUR_MS
        latest = next((row for row in series if row[0] == last_hour), None)
        if not latest:
            snapshot["source_status"]["okx_taker_volume"]["status"] = "missing_closed_hour"
    if latest:
        snapshot["derivatives"].update(
            {
                "taker_sell_volume": latest[1],
                "taker_ts": latest[0],
                "taker_buy_volume": latest[2],
                "taker_buy_sell_ratio": latest[2] / latest[1] if latest[1] else None,
                "taker_series_points": len(series),
            }
        )

    if args.coingecko_id:
        def cg_call():
            params = urlencode(
                {
                    "ids": args.coingecko_id,
                    "vs_currencies": "usd",
                    "include_24hr_change": "true",
                    "include_24hr_vol": "true",
                    "include_market_cap": "true",
                }
            )
            return fetch_json(f"{COINGECKO}/simple/price?{params}")

        cg = source_call(snapshot, "coingecko_market", "CoinGecko keyless market API", cg_call)
        if cg and args.coingecko_id in cg:
            row = cg[args.coingecko_id]
            snapshot["market"]["coingecko"] = {
                "usd": f(row.get("usd")),
                "market_cap_usd": f(row.get("usd_market_cap")),
                "volume_24h_usd": f(row.get("usd_24h_vol")),
                "change_24h_pct": f(row.get("usd_24h_change")),
            }

    if args.network and args.token_address:
        def pools_call():
            network = quote(args.network, safe="")
            address = quote(args.token_address, safe="")
            return fetch_json(f"{GECKOTERMINAL}/networks/{network}/tokens/{address}/pools?page=1")

        pools = source_call(snapshot, "geckoterminal_pools", "GeckoTerminal keyless token pools API", pools_call)
        if pools:
            candidates = pools.get("data", [])
            parsed = []
            for pool in candidates:
                attrs = pool.get("attributes", {})
                parsed.append(
                    {
                        "pool_address": attrs.get("address"),
                        "name": attrs.get("name"),
                        "reserve_usd": f(attrs.get("reserve_in_usd")),
                        "fdv_usd": f(attrs.get("fdv_usd")),
                        "market_cap_usd": f(attrs.get("market_cap_usd")),
                        "volume_24h_usd": f((attrs.get("volume_usd") or {}).get("h24")),
                        "transactions_24h": (attrs.get("transactions") or {}).get("h24"),
                        "price_change_24h_pct": f((attrs.get("price_change_percentage") or {}).get("h24")),
                        "created_at": attrs.get("pool_created_at"),
                    }
                )
            parsed.sort(key=lambda item: item.get("reserve_usd") or 0, reverse=True)
            snapshot["onchain"]["top_pools"] = parsed[:5]
            if parsed:
                snapshot["onchain"]["primary_pool"] = parsed[0]

    ts = snapshot["market"].get("okx_ts")
    if not ts or not snapshot["market"].get("last_price") or not -30_000 <= time.time() * 1000 - ts <= 180_000:
        snapshot["source_status"]["okx_ticker"]["status"] = "missing_or_stale"
        snapshot["market"]["last_price"] = None
    snapshot["generated_at"] = iso_now()
    return snapshot


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbol", required=True, help="Base symbol, e.g. BTC")
    parser.add_argument("--quote", default="USDT", help="Quote currency, default USDT")
    parser.add_argument("--coingecko-id", help="CoinGecko coin ID, e.g. bitcoin")
    parser.add_argument("--market-only", action="store_true", help="Skip supplementary public evidence")
    parser.add_argument("--network", help="GeckoTerminal network ID, e.g. solana or eth")
    parser.add_argument("--token-address", help="Token contract/address on --network")
    parser.add_argument("--timeframes", default="1H,4H,1D", help="Comma-separated OKX bars")
    parser.add_argument("--bars", type=int, default=120, choices=range(50, 301), metavar="50..300")
    parser.add_argument("--output", required=True, help="Output JSON path")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    snapshot = collect(args)
    output = Path(args.output).expanduser()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    failures = sum(1 for status in snapshot["source_status"].values() if status["status"] != "ok")
    failures += sum(s["status"] != "ok" for s in snapshot.get("public_evidence", {}).get("sources", {}).values())
    print(json.dumps({"output": str(output), "generated_at": snapshot["generated_at"], "source_failures": failures}, ensure_ascii=False))
    return 0 if snapshot["timeframes"] else 2


if __name__ == "__main__":
    sys.exit(main())
