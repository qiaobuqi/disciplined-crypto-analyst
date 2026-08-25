# Methodology

## Purpose

This framework converts heterogeneous evidence into a repeatable decision aid. It does not
estimate an asset's “true probability of pumping”. The deterministic score is useful because it
forces the same evidence to be treated the same way across runs; it is not a validated alpha model.

## Evidence domains

Each domain is normalized to `-100..100` when available.

| Domain | Default weight | Examples |
|---|---:|---|
| Technical | 30% | EMA alignment, structure, RSI, volume confirmation, ATR, support/resistance |
| Derivatives/order flow | 25% | funding, OI-price alignment, long/short crowding, taker buy/sell, liquidation risk |
| Fundamental/token quality | 20% | usage, fees/revenue, valuation, token utility, team/security, unlocks |
| On-chain/liquidity | 15% | smart-money flow, exchange flow, holders, pool depth, LP/contract risks |
| Sentiment/catalysts | 10% | news quality, social acceleration, catalyst verification, rumor risk |

Reweight only across available domains, but do not issue `条件成立才考虑` unless technical data
and at least one independent non-technical domain are present. Missing data is not neutral evidence;
it lowers coverage and confidence.

## Technical interpretation

- `close > EMA20 > EMA50` supports an uptrend; the reverse supports a downtrend.
- EMA slope matters. A stacked but falling EMA structure is weaker than a rising one.
- RSI is context, not a standalone reversal signal. Strong trends can remain overbought/oversold.
- Volume should confirm a breakout. A price spike on weak or declining volume is fragile.
- Use only confirmed candles for indicators.
- Support/resistance from a single venue is approximate, especially for thin tokens.

## Derivatives interpretation

Open interest needs price context:

| Price | OI | Primary interpretation |
|---|---|---|
| Up | Up | new risk entering; bullish confirmation or crowded longs—check funding/taker flow |
| Up | Down | short covering/deleveraging; move may lack fresh sponsorship |
| Down | Up | fresh shorts or trapped longs; bearish pressure/rising squeeze potential |
| Down | Down | liquidation/deleveraging; trend continuation is less certain |

Funding and long/short ratios are crowding indicators, not directional votes. Extreme positive
funding or extreme long bias raises long-squeeze risk; extreme negative readings raise short-squeeze
risk. Taker flow is more immediate but noisy. Require persistence across several periods.

Order-book imbalance is weak evidence by itself because orders can be cancelled. Treat it as useful
only when it persists and agrees with executed taker flow.

## Altcoin quality gate

Before any directional conclusion, check:

1. exact contract and chain;
2. real pool liquidity and 24h volume, not FDV alone;
3. top-holder/creator concentration and linked wallets;
4. mint/freeze/blacklist/tax/honeypot permissions;
5. LP lock/burn status and ability to exit;
6. unlock schedule and circulating vs fully diluted valuation;
7. organic users/fees/revenue and credible catalysts;
8. wash trading, bundled/sniper wallets, copied website, fake team, and unverifiable partners.

Unknown critical fields lower confidence. A low-cap asset with unknown contract permissions should
not receive a “safe” label.

## “Pre-move conditions” score

The bundled analyzer may award points for a cluster such as:

- price compression near a defined range;
- abnormal but not yet euphoric volume;
- OI rising while funding remains non-extreme;
- sustained taker-buy dominance and positive bid imbalance;
- improving, source-verified sentiment/catalyst evidence;
- on-chain accumulation without severe holder/liquidity risks.

Interpretation:

- `0-34`: little evidence of a developing move;
- `35-59`: watchlist only;
- `60-79`: several conditions align, but false positives remain common;
- `80-100`: unusually dense signal cluster; verify manipulation and crowding before acting.

Never translate this to “X% chance of a pump”. Thin-market manipulation can create every one of
these observations before a dump.

## Risk vetoes

Critical relationship-scam flags, blocked withdrawals/advance fees, seed phrase/private-key
requests, honeypot behavior, or a confirmed inability to sell force `规避` regardless of score.
Severe liquidity/holder/unlock risk can also force `规避` or `仅观察`.

## Confidence

Confidence is driven by coverage, freshness, independence, and contradiction—not by how strong the
composite score looks. Use:

- `低`: coverage below 45%, stale critical data, or unresolved identity/contract ambiguity;
- `中`: adequate live market data plus one independent domain, with stated gaps;
- `较高`: multiple independent live sources agree and critical altcoin/scam checks are complete.

“较高” still means probabilistic, not certain.

## Recommendation states

- `规避`: critical fraud/integrity risk or unacceptable liquidity/contract risk.
- `仅观察`: evidence incomplete, contradictory, or pre-move signals lack confirmation.
- `条件成立才考虑`: positive edge with adequate coverage, explicit trigger, invalidation, and
  acceptable reward/risk. The deterministic analyzer requires at least 65% weighted evidence
  coverage; a technical-plus-single-venue-derivatives snapshot remains `仅观察`.
- `当前无交易优势`: score near neutral or reward/risk inadequate.
- `偏空谨慎`: evidence is materially bearish; this is not an instruction to use leverage or short.
