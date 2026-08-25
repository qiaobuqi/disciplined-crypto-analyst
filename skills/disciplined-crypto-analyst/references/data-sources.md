# Data-source hierarchy

## General rules

1. Prefer official/public APIs and purpose-built read-only skills over screenshots or reposts.
2. Timestamp every observation and state the venue/pool.
3. Use at least two independent upstream providers for a high-confidence conclusion.
4. Do not count two dashboards that reuse the same upstream feed as independent confirmation.
5. Treat unfinished candles, delayed on-chain indexing, and cached sentiment as provisional.
6. API failure reduces coverage. Never substitute remembered market numbers.

## Preferred sources by domain

| Domain | Preferred sources | Notes |
|---|---|---|
| Spot OHLCV/order book | OKX public API, CoinGecko, exchange-native APIs | Venue-specific microstructure differs |
| Derivatives | OKX public statistics, AiCoin/Hyperliquid, exchange-native APIs, CoinGlass | Funding/OI/ratios need price context |
| DEX liquidity/trades | GeckoTerminal/CoinGecko on-chain, Birdeye, DEX-native analytics | Verify network and contract |
| DeFi/fundamentals | DefiLlama, protocol disclosures, audited financial/on-chain data | TVL alone is not product quality |
| Holders/smart money | Explorer, Nansen/Birdeye/RugCheck/AiCoin/Hyperliquid | Labels can be heuristic |
| News/sentiment | OKX/AiCoin news, official project/regulator sources, reputable outlets | Mention velocity is not truth |
| Contract security | Explorer-verified source, RugCheck/TokenSniffer-style tools, audits | Audit does not guarantee safety |

## Bundled public collector

`scripts/market_snapshot.py` uses:

- OKX public market endpoints for candles, ticker, book, funding, open interest, long/short ratio,
  and taker volume;
- CoinGecko keyless market endpoint for cross-provider price/market-cap/volume context;
- GeckoTerminal keyless token-pool endpoint when network and contract are supplied.

These endpoints are read-only and use no trading keys. Keyless endpoints are rate-limited and may
be unsuitable for production/high-frequency use. The collector reports each failed section instead
of fabricating a replacement.

## Manual evidence normalization

Use `assets/evidence.schema.json`. Every manually scored claim should include:

- `value` in the documented range;
- `as_of` timestamp;
- `source` URL/tool/provider;
- a short `evidence` statement;
- `independent: true/false` when upstream independence is known.

Do not enter a positive score for “community excitement” unless the underlying data was actually
measured. Rumors and anonymous group claims should normally reduce catalyst quality.

## Freshness guidance

| Data | Typical maximum age for intraday analysis |
|---|---:|
| Price/order book/taker flow | minutes |
| Funding/OI/long-short | one data interval |
| News/social sentiment | hours, with publication time |
| Holder/liquidity/contract state | hours to one day; recheck before action |
| Fundamentals/unlocks | days, but verify event dates |

Longer-horizon research may tolerate older fundamentals, never stale price or risk-state claims.

