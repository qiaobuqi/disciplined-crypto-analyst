"""Read-only, dated evidence for the four supported intraday assets."""

from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


ASSETS = {"BTC": "bitcoin", "ETH": "ethereum", "AAVE": "aave", "LINK": "chainlink"}
POOLS = {
    # Ethereum mainnet, Uniswap v3, token / WETH 0.3%.
    "LINK": ("0x514910771af9ca656af840dff83e8264ecf986ca", "0xa6cc3c2531fdaa6ae1a3ca84c2855806728693e8"),
    "AAVE": ("0x7fc66500c84a76ad7e9c93437bfc5ac33e2ddae9", "0x5ab53ee1d50eef2c1dd3d5402789cd27bb52c1bb"),
}
WETH = "0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2"
METRICS = "https://community-api.coinmetrics.io/v4/timeseries/asset-metrics"
FEEDS = {
    "coindesk": "https://www.coindesk.com/arc/outboundfeeds/rss/",
    "theblock": "https://www.theblock.co/rss.xml",
}


def amount(value):
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise ValueError("invalid amount")
    return number


def comparison(series, today):
    """Compare two contiguous weeks ending on the last complete UTC day."""
    days = [today - timedelta(days=n) for n in range(1, 15)]
    values = [amount(series[day]) for day in days]
    current, previous = sum(values[:7]), sum(values[7:])
    if not previous:
        raise ValueError("zero baseline")
    return {"last_7d": current, "prior_7d": previous, "change_pct": (current / previous - 1) * 100}


def network_stats(rows, symbol, today):
    daily = {datetime.fromisoformat(r["time"][:10]).date(): r for r in rows if r["asset"] == symbol.lower()}
    return comparison({day: row.get("AdrActCnt") for day, row in daily.items()}, today)


def exchange_flow(rows, symbol, today):
    day = today - timedelta(days=1)
    row = next((r for r in rows if r["asset"] == symbol.lower() and r["time"][:10] == day.isoformat()), None)
    if not row:
        raise ValueError("missing last full UTC day")
    deposits = amount(row["FlowInExUSD"])
    withdrawals = amount(row["FlowOutExUSD"])
    if not deposits + withdrawals:
        raise ValueError("no measured transfers")
    return {"kind": "exchange", "in_usd": deposits, "out_usd": withdrawals,
            "net_usd": deposits - withdrawals,
            "provisional": any(row.get(k + "-status") == "flash" for k in ("FlowInExUSD", "FlowOutExUSD"))}


def pool_flow(trades, symbol, now):
    token, pool = POOLS[symbol]
    buys, sells, seen, times = 0.0, 0.0, set(), []
    for trade in trades:
        row = trade["attributes"]
        ts = datetime.fromisoformat(row["block_timestamp"].replace("Z", "+00:00"))
        if not now - timedelta(hours=24) <= ts <= now or row.get("is_anomalous") or trade["id"] in seen:
            continue
        pair = (row["from_token_address"].lower(), row["to_token_address"].lower())
        usd = amount(row["volume_in_usd"])
        if pair == (WETH, token):
            buys += usd
        elif pair == (token, WETH):
            sells += usd
        else:
            continue
        seen.add(trade["id"])
        times.append(ts)
    if not times or max(times) < now - timedelta(hours=1) or not buys + sells:
        raise ValueError("pool trade sample absent or stale")
    return {"kind": "pool", "address": pool, "count": len(times),
            "start": min(times).isoformat(), "end": max(times).isoformat(),
            "buy_usd": buys, "sell_usd": sells, "net_usd": buys - sells}


def news_item(title, url, published, now):
    if not published.tzinfo or not now - timedelta(days=7) <= published <= now:
        return None
    if urlsplit(url).scheme != "https" or not urlsplit(url).hostname:
        return None
    return {"title": " ".join(title.split())[:240], "url": url, "published": published.isoformat()}


def feed_items(content, symbol, now):
    pattern = re.compile(r"\b" + ASSETS[symbol] + r"\b", re.I)
    items = []
    if b"<!DOCTYPE" in content.upper():
        raise ValueError("unexpected feed document type")
    for item in ET.fromstring(content).findall("./channel/item"):
        title = item.findtext("title") or ""
        if not pattern.search(title) and not re.search(r"\b" + symbol + r"\b", title):
            continue
        try:
            published = parsedate_to_datetime(item.findtext("pubDate") or "")
            result = news_item(title, item.findtext("link") or "", published, now)
        except (TypeError, ValueError, OverflowError):
            continue
        if result:
            items.append(result)
    return items


class PressLinks(HTMLParser):
    """Read dated cards from the official Chainlink press archive."""

    def __init__(self, now):
        super().__init__()
        self.now = now
        self.items = []
        self.href = ""
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.href = dict(attrs).get("href") or ""
            self.parts = []

    def handle_data(self, data):
        if self.href:
            self.parts.append(data.strip())

    def handle_endtag(self, tag):
        if tag != "a" or not self.href:
            return
        url, self.href = self.href, ""
        text = " ".join(self.parts)
        match = re.search(r"([A-Z][a-z]{2} \d{1,2}, \d{4})", text)
        if not match or "chainlink" not in text.lower():
            return
        day = datetime.strptime(match[1], "%b %d, %Y").replace(tzinfo=timezone.utc)
        result = news_item(text[:match.start()], url, day, self.now)
        if result:
            result["published"] = day.date().isoformat()
            self.items.append(result)


def read_feed(url):
    with urlopen(Request(url, headers={"User-Agent": "disciplined-crypto-analyst/1.1"}), timeout=8) as response:
        return response.read(2_000_000)


def collect_public(symbol, fetch_json):
    now = datetime.now(timezone.utc)
    today = now.date()
    start = today - timedelta(days=14)
    end = today - timedelta(days=1)
    result = {"symbol": symbol, "collected_at": now.isoformat(), "day_utc": end.isoformat(),
              "sources": {}, "news": []}
    base = f"{METRICS}?assets={symbol.lower()}&start_time={start}&end_time={end}&metrics="
    urls = {
        "activity": base + "AdrActCnt",
        "fees": "https://api.llama.fi/summary/fees/" + ASSETS[symbol],
    }
    if symbol in POOLS:
        urls["flow"] = f"https://api.geckoterminal.com/api/v2/networks/eth/pools/{POOLS[symbol][1]}/trades"
    else:
        urls["flow"] = base + "FlowInExUSD,FlowOutExUSD"
        outlet = "theblock" if symbol == "BTC" else "coindesk"
        urls[outlet] = FEEDS[outlet]
    if symbol == "AAVE":
        urls["governance"] = "https://governance.aave.com/latest.json"
    if symbol == "LINK":
        urls["press"] = "https://chain.link/press"

    def read(key):
        url = urls[key]
        if key in FEEDS:
            return feed_items(read_feed(url), symbol, now)
        if key == "press":
            parser = PressLinks(now)
            parser.feed(read_feed(url).decode())
            return parser.items
        payload = fetch_json(url, retries=2, timeout=8)
        if key == "governance":
            topics = payload["topic_list"]["topics"]
            return [news_item(t["title"], f"https://governance.aave.com/t/{t['slug']}/{t['id']}",
                              datetime.fromisoformat(t["created_at"].replace("Z", "+00:00")), now) for t in topics]
        if key == "fees":
            if payload["name"].lower() != ASSETS[symbol]:
                raise ValueError("unexpected protocol")
            series = {datetime.fromtimestamp(ts, timezone.utc).date(): value for ts, value in payload["totalDataChart"]}
            return comparison(series, today)
        if key == "activity":
            return network_stats(payload["data"], symbol, today)
        if symbol in POOLS:
            return pool_flow(payload["data"], symbol, now)
        return exchange_flow(payload["data"], symbol, today)

    articles = {}
    with ThreadPoolExecutor(max_workers=4) as executor:
        futures = {key: executor.submit(read, key) for key in urls}
        for key, future in futures.items():
            source = {"url": urls[key], "status": "ok"}
            try:
                value = future.result()
                if isinstance(value, list):
                    for item in value:
                        if item:
                            articles[item["url"].split("?")[0]] = item
                else:
                    result[key] = value
            except Exception as exc:
                source.update(status="error", error=f"{type(exc).__name__}: {exc}")
            result["sources"][key] = source
    result["news"] = sorted(articles.values(), key=lambda item: item["published"], reverse=True)[:8]
    return result
