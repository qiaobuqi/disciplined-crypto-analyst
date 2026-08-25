#!/usr/bin/env python3
"""Screen CoinGecko's top market-cap coins against OKX and Binance spot markets."""

from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


CG_MARKETS = "https://api.coingecko.com/api/v3/coins/markets"
OKX_INSTRUMENTS = "https://www.okx.com/api/v5/public/instruments?instType=SPOT"
OKX_TICKERS = "https://www.okx.com/api/v5/market/tickers?instType=SPOT"
BINANCE_INFO = "https://data-api.binance.vision/api/v3/exchangeInfo"
BINANCE_TICKERS = "https://data-api.binance.vision/api/v3/ticker/24hr"
USER_AGENT = "disciplined-crypto-analyst/1.1 (+read-only market screen)"
QUOTE_PRIORITY = {"USDT": 0, "USDC": 1, "FDUSD": 2, "USD": 3, "BTC": 4, "ETH": 5}

STABLE_SYMBOLS = {
    "usdt", "usdc", "dai", "usds", "usde", "usdd", "fdusd", "tusd", "pyusd",
    "usdg", "usdf", "usd1", "usdx", "frax", "lusd", "crvusd", "gho", "rlusd",
    "susds", "susde", "ousg", "eurc", "eurt", "eurs", "xsgd", "usyc", "busd",
}
WRAPPED_OR_STAKED_SYMBOLS = {
    "wbtc", "weth", "steth", "wsteth", "weeth", "ezeth", "reth", "cbeth", "wbeth",
    "meth", "cmeth", "jitosol", "bsol", "msol", "lst", "savax", "ankreth", "lbtc",
}


def iso_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def f(value: Any) -> float | None:
    try:
        if value in (None, "") or isinstance(value, bool):
            return None
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError):
        return None


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def fetch_json(url: str, retries: int = 4, timeout: int = 30) -> Any:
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


def is_stablecoin(symbol: str, name: str) -> bool:
    symbol_l = symbol.lower()
    name_l = name.lower()
    return symbol_l in STABLE_SYMBOLS or "stablecoin" in name_l or name_l.endswith(" usd")


def is_wrapped_or_staked(symbol: str, name: str) -> bool:
    symbol_l = symbol.lower()
    name_l = name.lower()
    keywords = ("wrapped ", "staked ", "liquid staking", "restaked ", "bridged ")
    return symbol_l in WRAPPED_OR_STAKED_SYMBOLS or any(keyword in name_l for keyword in keywords)


def normalized_return(value: float | None, scale: float) -> float:
    return 0.0 if value is None else clamp(value / scale * 100.0, -100.0, 100.0)


def liquidity_score(turnover: float | None) -> float:
    if turnover is None:
        return 0.0
    if turnover < 0.005:
        return 10.0
    if turnover < 0.02:
        return 30.0
    if turnover < 0.05:
        return 55.0
    if turnover < 0.15:
        return 75.0
    if turnover < 0.50:
        return 90.0
    return 65.0  # very high turnover may be event-driven or manufactured


def classify_regime(change_24h: float | None, change_7d: float | None, change_30d: float | None) -> str:
    a, b, c = change_24h or 0.0, change_7d or 0.0, change_30d or 0.0
    if b >= 25 or (a >= 10 and b >= 0):
        return "extended_up"
    if a > 0 and b > 0 and c > 0:
        return "broad_uptrend"
    if a > 0 and b > 0 and c <= 0:
        return "rebound"
    if a < 0 and b < 0 and c < 0:
        return "broad_downtrend"
    if a < 0 and b > 0 and c > 0:
        return "uptrend_pullback"
    if a > 0 and b < 0 and c < 0:
        return "countertrend_bounce"
    if a > 0 and b < 0 and c >= 0:
        return "short_term_rebound"
    return "mixed"


def choose_pair(pairs: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not pairs:
        return None
    return sorted(pairs, key=lambda item: (QUOTE_PRIORITY.get(item.get("quote", ""), 99), -(item.get("quote_volume") or 0)))[0]


def build_okx() -> dict[str, list[dict[str, Any]]]:
    instruments_payload = fetch_json(OKX_INSTRUMENTS)
    tickers_payload = fetch_json(OKX_TICKERS)
    if instruments_payload.get("code") != "0" or tickers_payload.get("code") != "0":
        raise RuntimeError("OKX returned non-zero response code")
    ticker_by_id = {row.get("instId"): row for row in tickers_payload.get("data", [])}
    result: dict[str, list[dict[str, Any]]] = {}
    for inst in instruments_payload.get("data", []):
        if inst.get("state") != "live":
            continue
        base = (inst.get("baseCcy") or "").upper()
        quote_ccy = (inst.get("quoteCcy") or "").upper()
        if not base or not quote_ccy:
            continue
        ticker = ticker_by_id.get(inst.get("instId"), {})
        last = f(ticker.get("last"))
        open_24h = f(ticker.get("open24h"))
        result.setdefault(base, []).append(
            {
                "venue": "OKX",
                "instrument": inst.get("instId"),
                "quote": quote_ccy,
                "last": last,
                "change_24h_pct": ((last / open_24h - 1) * 100) if last is not None and open_24h not in (None, 0) else None,
                "quote_volume": f(ticker.get("volCcy24h")),
            }
        )
    return result


def build_binance() -> dict[str, list[dict[str, Any]]]:
    info = fetch_json(BINANCE_INFO)
    tickers = fetch_json(BINANCE_TICKERS)
    ticker_by_symbol = {row.get("symbol"): row for row in tickers}
    result: dict[str, list[dict[str, Any]]] = {}
    for inst in info.get("symbols", []):
        if inst.get("status") != "TRADING" or not inst.get("isSpotTradingAllowed", True):
            continue
        base = (inst.get("baseAsset") or "").upper()
        quote_ccy = (inst.get("quoteAsset") or "").upper()
        ticker = ticker_by_symbol.get(inst.get("symbol"), {})
        result.setdefault(base, []).append(
            {
                "venue": "Binance",
                "instrument": inst.get("symbol"),
                "quote": quote_ccy,
                "last": f(ticker.get("lastPrice")),
                "change_24h_pct": f(ticker.get("priceChangePercent")),
                "quote_volume": f(ticker.get("quoteVolume")),
            }
        )
    return result


def get_coins(limit: int) -> list[dict[str, Any]]:
    params = urlencode(
        {
            "vs_currency": "usd",
            "order": "market_cap_desc",
            "per_page": limit,
            "page": 1,
            "sparkline": "false",
            "price_change_percentage": "1h,24h,7d,30d",
        }
    )
    data = fetch_json(f"{CG_MARKETS}?{params}")
    if not isinstance(data, list):
        raise RuntimeError("CoinGecko markets response is not a list")
    return data


def make_row(coin: dict[str, Any], okx_pairs: dict[str, list[dict[str, Any]]], bn_pairs: dict[str, list[dict[str, Any]]], collisions: Counter) -> dict[str, Any]:
    symbol = (coin.get("symbol") or "").upper()
    mcap = f(coin.get("market_cap"))
    volume = f(coin.get("total_volume"))
    fdv = f(coin.get("fully_diluted_valuation"))
    circulating = f(coin.get("circulating_supply"))
    total_supply = f(coin.get("total_supply"))
    turnover = volume / mcap if volume is not None and mcap not in (None, 0) else None
    fdv_mcap = fdv / mcap if fdv is not None and mcap not in (None, 0) else None
    supply_ratio = circulating / total_supply if circulating is not None and total_supply not in (None, 0) else None
    p1h = f(coin.get("price_change_percentage_1h_in_currency"))
    p24h = f(coin.get("price_change_percentage_24h_in_currency"))
    if p24h is None:
        p24h = f(coin.get("price_change_percentage_24h"))
    p7d = f(coin.get("price_change_percentage_7d_in_currency"))
    p30d = f(coin.get("price_change_percentage_30d_in_currency"))
    trend = 0.25 * normalized_return(p24h, 10) + 0.35 * normalized_return(p7d, 25) + 0.40 * normalized_return(p30d, 50)
    okx = choose_pair(okx_pairs.get(symbol, []))
    bn = choose_pair(bn_pairs.get(symbol, []))
    venue_count = int(okx is not None) + int(bn is not None)
    venue_score = {0: 0.0, 1: 55.0, 2: 100.0}[venue_count]
    liq_score = liquidity_score(turnover)
    penalty = 0.0
    flags: list[str] = []
    stable = is_stablecoin(symbol, coin.get("name") or "")
    wrapped = is_wrapped_or_staked(symbol, coin.get("name") or "")
    if venue_count == 0:
        flags.append("not_on_okx_or_binance_spot")
        penalty += 15
    if turnover is not None and turnover < 0.005:
        flags.append("low_turnover")
        penalty += 12
    if turnover is not None and turnover > 0.50:
        flags.append("extreme_turnover_review")
        penalty += 8
    if fdv_mcap is not None and fdv_mcap >= 3:
        flags.append("high_fdv_to_mcap")
        penalty += min(20, (fdv_mcap - 3) * 2)
    if supply_ratio is not None and supply_ratio < 0.35:
        flags.append("low_circulating_ratio")
        penalty += 12
    if p24h is not None and abs(p24h) >= 20:
        flags.append("extreme_24h_move")
        penalty += 10
    if p7d is not None and p7d >= 50:
        flags.append("extreme_7d_extension")
        penalty += min(25, 10 + (p7d - 50) * 0.15)
    if p30d is not None and p30d >= 100:
        flags.append("extreme_30d_extension")
        penalty += min(20, 8 + (p30d - 100) * 0.05)
    if collisions[symbol] > 1:
        flags.append("symbol_collision_manual_identity_check")
    if stable:
        flags.append("stablecoin_excluded_from_directional_watch")
    if wrapped:
        flags.append("wrapped_or_staked_excluded_from_directional_watch")
    screen_score = clamp(0.55 * trend + 0.25 * liq_score + 0.20 * venue_score - penalty, -100, 100)
    cg_price = f(coin.get("current_price"))
    prices = [item["last"] for item in (okx, bn) if item and item.get("last") is not None]
    venue_divergence = None
    if len(prices) == 2 and min(prices) > 0:
        venue_divergence = (max(prices) / min(prices) - 1) * 100
        if venue_divergence > 1.5:
            flags.append("venue_price_divergence")
    return {
        "rank": coin.get("market_cap_rank"),
        "id": coin.get("id"),
        "symbol": symbol,
        "name": coin.get("name"),
        "price_usd": cg_price,
        "market_cap_usd": mcap,
        "fdv_usd": fdv,
        "volume_24h_usd": volume,
        "turnover_24h": turnover,
        "fdv_to_mcap": fdv_mcap,
        "circulating_to_total": supply_ratio,
        "change_1h_pct": p1h,
        "change_24h_pct": p24h,
        "change_7d_pct": p7d,
        "change_30d_pct": p30d,
        "ath_drawdown_pct": f(coin.get("ath_change_percentage")),
        "regime": classify_regime(p24h, p7d, p30d),
        "trend_score": round(trend, 2),
        "liquidity_score": round(liq_score, 2),
        "screen_score": round(screen_score, 2),
        "is_stablecoin": stable,
        "is_wrapped_or_staked": wrapped,
        "okx_listed": okx is not None,
        "okx_pair": okx.get("instrument") if okx else None,
        "okx_price": okx.get("last") if okx else None,
        "okx_quote_volume_24h": okx.get("quote_volume") if okx else None,
        "binance_listed": bn is not None,
        "binance_pair": bn.get("instrument") if bn else None,
        "binance_price": bn.get("last") if bn else None,
        "binance_quote_volume_24h": bn.get("quote_volume") if bn else None,
        "venue_price_divergence_pct": venue_divergence,
        "symbol_collision_count": collisions[symbol],
        "risk_flags": flags,
        "last_updated": coin.get("last_updated"),
    }


def pct_positive(rows: list[dict[str, Any]], key: str) -> float | None:
    values = [row[key] for row in rows if row.get(key) is not None]
    return sum(value > 0 for value in values) / len(values) * 100 if values else None


def top(rows: list[dict[str, Any]], key: str, count: int = 15, reverse: bool = True, predicate=None) -> list[dict[str, Any]]:
    selected = [row for row in rows if row.get(key) is not None and (predicate(row) if predicate else True)]
    return sorted(selected, key=lambda row: row[key], reverse=reverse)[:count]


def compact(row: dict[str, Any]) -> dict[str, Any]:
    keys = [
        "rank", "id", "symbol", "name", "screen_score", "regime", "change_24h_pct", "change_7d_pct",
        "change_30d_pct", "turnover_24h", "fdv_to_mcap", "okx_pair", "binance_pair", "risk_flags",
    ]
    return {key: row.get(key) for key in keys}


def summary(rows: list[dict[str, Any]], generated_at: str) -> dict[str, Any]:
    directional = [row for row in rows if not row["is_stablecoin"] and not row["is_wrapped_or_staked"]]
    listed_any = [row for row in directional if row["okx_listed"] or row["binance_listed"]]
    both = [row for row in directional if row["okx_listed"] and row["binance_listed"]]
    eligible = lambda row: (
        row["rank"] and row["rank"] > 2 and row["okx_listed"] and row["binance_listed"]
        and row["turnover_24h"] is not None and row["turnover_24h"] >= 0.02
        and row["regime"] in {"broad_uptrend", "rebound", "uptrend_pullback"}
        and abs(row.get("change_24h_pct") or 0) < 15 and (row.get("change_7d_pct") or 0) < 30
        and "high_fdv_to_mcap" not in row["risk_flags"] and "low_circulating_ratio" not in row["risk_flags"]
    )
    return {
        "generated_at": generated_at,
        "universe": {
            "rows": len(rows),
            "directional_assets": len(directional),
            "listed_on_either": len(listed_any),
            "listed_on_both": len(both),
            "stablecoins_excluded": sum(row["is_stablecoin"] for row in rows),
            "wrapped_or_staked_excluded": sum(row["is_wrapped_or_staked"] for row in rows),
        },
        "breadth": {
            "positive_1h_pct": pct_positive(directional, "change_1h_pct"),
            "positive_24h_pct": pct_positive(directional, "change_24h_pct"),
            "positive_7d_pct": pct_positive(directional, "change_7d_pct"),
            "positive_30d_pct": pct_positive(directional, "change_30d_pct"),
            "regime_counts": dict(Counter(row["regime"] for row in directional)),
        },
        "lists": {
            "screen_leaders": [compact(row) for row in top(directional, "screen_score", predicate=lambda row: row["okx_listed"] or row["binance_listed"])],
            "momentum_7d": [compact(row) for row in top(directional, "change_7d_pct")],
            "weakest_7d": [compact(row) for row in top(directional, "change_7d_pct", reverse=False)],
            "highest_turnover": [compact(row) for row in top(directional, "turnover_24h")],
            "fdv_supply_risk": [compact(row) for row in top(directional, "fdv_to_mcap", predicate=lambda row: (row.get("fdv_to_mcap") or 0) >= 2)],
            "venue_divergence": [compact(row) for row in top(directional, "venue_price_divergence_pct", predicate=lambda row: (row.get("venue_price_divergence_pct") or 0) >= 1)],
            "deep_dive_candidates": [compact(row) for row in top(directional, "screen_score", count=10, predicate=eligible)],
        },
        "limitations": [
            "The top-200 rank and long-horizon returns come from CoinGecko; venue listing and 24h ticker data come from exchange-native public APIs.",
            "Symbol matching can be ambiguous; any symbol collision requires contract/asset identity verification before deep analysis.",
            "This is a cross-sectional screen, not a complete technical/on-chain/fundamental recommendation for every asset.",
            "Turnover is a liquidity proxy, not executable depth; extreme turnover may reflect events, derivatives spillover, or manufactured volume.",
        ],
    }


def render_report(data: dict[str, Any]) -> str:
    universe = data["universe"]
    breadth = data["breadth"]
    lists = data["lists"]

    def p(value: float | None) -> str:
        return "未知" if value is None else f"{value:.1f}%"

    def table(title: str, items: list[dict[str, Any]]) -> list[str]:
        lines = [f"## {title}", "", "|排名|币种|筛选分|状态|24h|7d|30d|换手代理|OKX/BN|风险标签|", "|---:|---|---:|---|---:|---:|---:|---:|---|---|"]
        for row in items:
            venues = f"{'Y' if row.get('okx_pair') else '-'} / {'Y' if row.get('binance_pair') else '-'}"
            lines.append(
                f"|{row.get('rank')}|{row.get('symbol')} {row.get('name')}|{row.get('screen_score'):.1f}|{row.get('regime')}|"
                f"{p(row.get('change_24h_pct'))}|{p(row.get('change_7d_pct'))}|{p(row.get('change_30d_pct'))}|"
                f"{p((row.get('turnover_24h') or 0) * 100)}|{venues}|{', '.join(row.get('risk_flags') or []) or '-'}|"
            )
        return lines

    regimes = ", ".join(f"{key}={value}" for key, value in sorted(breadth["regime_counts"].items()))
    lines = [
        f"# OKX / Binance 市值前200币基础扫描 — {data['generated_at']}",
        "",
        "## 一句话结论",
        f"仅观察。方向性资产中，24h上涨占比 {p(breadth['positive_24h_pct'])}、7d上涨占比 {p(breadth['positive_7d_pct'])}、30d上涨占比 {p(breadth['positive_30d_pct'])}。这是市场广度体检，不是200个币的买入清单。",
        "",
        "## 数据范围",
        f"- CoinGecko市值前200：{universe['rows']}个；剔除稳定币{universe['stablecoins_excluded']}个、包装/质押映射币{universe['wrapped_or_staked_excluded']}个后，方向性资产{universe['directional_assets']}个。",
        f"- 方向性资产中，OKX或Binance至少一家现货上架{universe['listed_on_either']}个，两家均上架{universe['listed_on_both']}个。",
        "- 排名、1h/24h/7d/30d、市值、FDV和总成交额来自CoinGecko；上架与交易对来自OKX/Binance官方只读API。",
        f"- 市场状态分布：{regimes}",
        "",
        "## 方法边界",
        "- 筛选分只综合多周期方向、成交额/市值代理和交易所覆盖，并扣除极端涨跌、低流通、FDV悬殊等风险；不是胜率或上涨概率。",
        "- 批量层没有逐币K线、OI、资金费率、持仓集中、解锁和合约权限，因此任何候选最多是‘进入深挖名单’。",
        "- 稳定币和包装/质押映射币不参与方向候选，但仍保留在全量CSV中。",
        "",
        *table("趋势强度领先（多数已延伸，不等于低风险）", lists["screen_leaders"][:12]),
        "",
        *table("建议优先深挖的候选", lists["deep_dive_candidates"][:10]),
        "",
        *table("7日过热/强势代表", lists["momentum_7d"][:10]),
        "",
        *table("7日弱势代表", lists["weakest_7d"][:10]),
        "",
        *table("FDV/流通风险代表", lists["fdv_supply_risk"][:10]),
        "",
        "## 仍需验证",
        "- 对候选逐一采集1H/4H确认K线、OI/资金费率/主动成交与盘口持续性。",
        "- 对低市值币唯一核验链、合约、主池、持仓集中、LP和权限；符号相同不等于同一资产。",
        "- 对极端换手或跨交易所价差进行深度/滑点与数据质量复核。",
        "",
        "本报告是概率性的市场筛选，不保证收益，也不替代持牌专业意见。",
    ]
    return "\n".join(lines).rstrip() + "\n"


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    fields = list(rows[0].keys()) if rows else []
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            output = dict(row)
            output["risk_flags"] = ";".join(row.get("risk_flags") or [])
            writer.writerow(output)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=200, choices=range(50, 251), metavar="50..250")
    parser.add_argument("--output-dir", required=True)
    args = parser.parse_args()
    output_dir = Path(args.output_dir).expanduser()
    output_dir.mkdir(parents=True, exist_ok=True)
    generated_at = iso_now()
    coins = get_coins(args.limit)
    collisions = Counter((coin.get("symbol") or "").upper() for coin in coins)
    okx_pairs = build_okx()
    binance_pairs = build_binance()
    rows = [make_row(coin, okx_pairs, binance_pairs, collisions) for coin in coins]
    data = summary(rows, generated_at)
    (output_dir / "top200.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    (output_dir / "summary.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    (output_dir / "report.md").write_text(render_report(data), encoding="utf-8")
    write_csv(output_dir / "top200.csv", rows)
    print(json.dumps({"output_dir": str(output_dir), "rows": len(rows), "generated_at": generated_at, "deep_dive_candidates": len(data["lists"]["deep_dive_candidates"])}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
