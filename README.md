# Disciplined Crypto Analyst

An evidence-based, read-only agent skill for cryptocurrency market review and risk planning.

It can analyze charts and market structure, derivatives positioning, order flow, sentiment, on-chain or whale evidence, altcoin quality, pump-and-dump warning signs, relationship-investment scams, and entry/stop/target plans. It does not place orders, access wallets, promise returns, or replace regulated financial advice.

## Requirements

- Codex or another host compatible with the open Agent Skills format
- Python 3.10 or newer for the bundled deterministic tools
- Internet access for live collection from public, read-only endpoints

No exchange credentials, wallet permissions, or paid API keys are required.

## Install in Codex

Use the built-in installer in a Codex prompt:

```text
$skill-installer install disciplined-crypto-analyst from https://github.com/qiaobuqi/disciplined-crypto-analyst/tree/main/skills/disciplined-crypto-analyst
```

Codex detects newly installed skills automatically. If it does not appear, restart Codex.

For a manual user-level installation:

```bash
git clone https://github.com/qiaobuqi/disciplined-crypto-analyst.git
mkdir -p ~/.agents/skills
cp -R disciplined-crypto-analyst/skills/disciplined-crypto-analyst ~/.agents/skills/
```

Then invoke it explicitly with `$disciplined-crypto-analyst`, or ask a matching crypto-analysis question and let the host select it implicitly.

## Example prompts

```text
$disciplined-crypto-analyst 分析 BTC 现在的多空结构，给出关键位、失效条件和风险控制。
```

```text
$disciplined-crypto-analyst 这个群说某个小币下周一定拉盘，还让我往指定平台充值。这像骗局吗？
```

```text
$disciplined-crypto-analyst Review ETH using derivatives positioning, spot structure, and a conservative trade plan.
```

## Included tools

- `market_snapshot.py` collects OKX and CoinGecko data, closed-candle turnover, 4H Fibonacci retracements and time-aligned derivatives data
- `public_evidence.py` adds Coin Metrics flows and activity, DefiLlama fees, GeckoTerminal pool trades and dated news candidates for BTC, ETH, LINK and AAVE
- `analyze_snapshot.py`: turn a normalized snapshot and evidence into a structured risk report
- `scan_top200.py`: screen liquid assets with public market data
- `render_chart.py`: render a deterministic SVG chart from collected data
- `journal.py`: maintain a local JSONL decision journal and summary

For BTC and ETH, the default snapshot includes exchange transfers measured on-chain. For LINK and AAVE it samples a single Ethereum Uniswap v3 pool with a lower weight. Activity and fees compare two complete UTC weeks of seven days each. News contributes to coverage only after independent review of a dated source within 72 hours. See the [evidence rules](skills/disciplined-crypto-analyst/references/data-sources.md) for the review format. Use `--market-only` to skip the supplementary collection.

The skill keeps source freshness and unavailable evidence explicit. Thin-liquidity assets, anonymous promotions, blocked withdrawals, advance fees, and requests for seed phrases or private keys receive stricter treatment.

## Development

Run the deterministic unit tests:

```bash
python3 -m unittest discover \
  -s skills/disciplined-crypto-analyst/tests \
  -p 'test_*.py' \
  -v
```

The repository is also packaged as a Codex plugin through `.codex-plugin/plugin.json`. Public listing in the universal Plugins Directory is a separate review and publication step; the GitHub installation above works independently for local use.

## License

MIT
