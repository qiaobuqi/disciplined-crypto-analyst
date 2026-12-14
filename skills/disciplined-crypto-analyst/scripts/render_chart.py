#!/usr/bin/env python3
"""Render a dependency-free SVG price/EMA/volume chart from a collected snapshot."""

from __future__ import annotations

import argparse
import html
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path


def ema(values: list[float], period: int) -> list[float]:
    alpha = 2.0 / (period + 1.0)
    result = [values[0]]
    for value in values[1:]:
        result.append(alpha * value + (1.0 - alpha) * result[-1])
    return result


def points(values: list[float], left: float, top: float, width: float, height: float, low: float, high: float) -> str:
    span = high - low or 1.0
    return " ".join(
        f"{left + i * width / max(1, len(values) - 1):.2f},{top + (high - value) * height / span:.2f}"
        for i, value in enumerate(values)
    )


def render(snapshot: dict, timeframe: str, bars: int) -> str:
    block = (snapshot.get("timeframes") or {}).get(timeframe)
    if not block:
        raise ValueError(f"timeframe {timeframe!r} not present")
    confirmed = [row for row in block.get("candles", []) if row.get("confirmed")]
    candles = confirmed[-bars:]
    if len(candles) < 20:
        raise ValueError("at least 20 confirmed candles are required")
    closes = [float(row["close"]) for row in candles]
    volumes = [float(row.get("quote_volume", 0)) for row in candles]
    history = [float(row["close"]) for row in confirmed]
    ema20 = ema(history, 20)[-bars:]
    ema50 = ema(history, 50)[-bars:]
    low = min(min(float(row["low"]) for row in candles), min(ema20), min(ema50))
    high = max(max(float(row["high"]) for row in candles), max(ema20), max(ema50))
    max_volume = max(volumes) or 1.0
    width, height = 1200, 680
    left, top, chart_w, chart_h = 105, 60, 930, 430
    volume_top, volume_h = 520, 100
    asset = snapshot.get("asset") or {}
    title = html.escape(f"{asset.get('symbol', '?')}/{asset.get('quote', '?')} {timeframe} — confirmed candles")
    close_points = points(closes, left, top, chart_w, chart_h, low, high)
    ema20_points = points(ema20, left, top, chart_w, chart_h, low, high)
    ema50_points = points(ema50, left, top, chart_w, chart_h, low, high)
    bars_svg = []
    guides = []
    step = chart_w / (len(candles) - 1)
    def y(price):
        return top + chart_h * (high - price) / (high - low or 1)

    fib = (block.get("indicators") or {}).get("fibonacci")
    if fib:
        for label, value in fib["levels"].items():
            line_y = y(value)
            guides.append(f'<path d="M{left + chart_w - 19*step} {line_y} H{left+chart_w}" stroke="#c4b5fd" stroke-dasharray="6 4"/>')
            guides.append(f'<text x="1046" y="{line_y+5}" fill="#ddd6fe" font-family="monospace" font-size="14">{label} {value:,.4f}</text>')
        for key in ("start", "end"):
            index = next(i for i, row in enumerate(candles) if row["ts"] == fib[key + "_ts"])
            guides.append(f'<circle cx="{left + index*step}" cy="{y(fib[key + "_price"])}" r="5" fill="#ddd6fe"/>')
        guides.append(f'<text x="1140" y="32" text-anchor="end" fill="#ddd6fe" font-family="monospace" font-size="16">20 bars · {fib["start_price"]:,.4f} → {fib["end_price"]:,.4f}</text>')
    for i, row in enumerate(candles):
        x = left + step * i
        color = "#2dd4bf" if row["close"] >= row["open"] else "#fb7185"
        guides.append(f'<path d="M{x} {y(row["low"])} V{y(row["high"])}" stroke="{color}" opacity=".68"/>')
        if row.get("ts") and i in {0, len(candles)//2, len(candles)-1}:
            stamp = datetime.fromtimestamp(row["ts"]/1000, timezone(timedelta(hours=8)))
            guides.append(f'<text x="{x}" y="510" text-anchor="middle" fill="#cbd5e1" font-family="monospace" font-size="13">{stamp:%m-%d %H:%M} +08</text>')
    bar_width = max(2.0, chart_w / len(volumes) * 0.65)
    for i, volume in enumerate(volumes):
        x = left + i * chart_w / max(1, len(volumes) - 1) - bar_width / 2
        bar_h = volume / max_volume * volume_h
        color = "#2dd4bf" if closes[i] >= candles[i]["open"] else "#fb7185"
        bars_svg.append(f'<rect x="{x:.2f}" y="{volume_top + volume_h - bar_h:.2f}" width="{bar_width:.2f}" height="{bar_h:.2f}" fill="{color}" opacity="0.75"/>')
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">
<rect width="100%" height="100%" fill="#0f172a"/>
<text x="{left}" y="32" fill="#f8fafc" font-family="system-ui,sans-serif" font-size="20">{title}</text>
<rect x="{left}" y="{top}" width="{chart_w}" height="{chart_h}" fill="#111827" stroke="#334155"/>
<line x1="{left}" y1="{top}" x2="{left + chart_w}" y2="{top}" stroke="#334155"/>
<line x1="{left}" y1="{top + chart_h}" x2="{left + chart_w}" y2="{top + chart_h}" stroke="#334155"/>
<text x="12" y="{top + 8}" fill="#94a3b8" font-family="monospace" font-size="13">{high:,.4f}</text>
<text x="12" y="{top + chart_h}" fill="#94a3b8" font-family="monospace" font-size="13">{low:,.4f}</text>
{''.join(guides)}
<polyline points="{close_points}" fill="none" stroke="#f8fafc" stroke-width="2"/>
<polyline points="{ema20_points}" fill="none" stroke="#22d3ee" stroke-width="2"/>
<polyline points="{ema50_points}" fill="none" stroke="#f59e0b" stroke-width="2"/>
<rect x="{left}" y="{volume_top}" width="{chart_w}" height="{volume_h}" fill="#111827" stroke="#334155"/>
{''.join(bars_svg)}
<text x="{left}" y="655" fill="#22d3ee" font-family="system-ui,sans-serif" font-size="14">EMA20</text>
<text x="{left + 90}" y="655" fill="#f59e0b" font-family="system-ui,sans-serif" font-size="14">EMA50</text>
<text x="{left + 180}" y="655" fill="#f8fafc" font-family="system-ui,sans-serif" font-size="14">Close</text>
<text x="{left + 260}" y="655" fill="#94a3b8" font-family="system-ui,sans-serif" font-size="14">High–low range · Quote turnover · Bar opening time (UTC+8)</text>
</svg>'''


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", required=True)
    parser.add_argument("--timeframe", default="4H")
    parser.add_argument("--bars", type=int, default=80)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    snapshot = json.loads(Path(args.snapshot).expanduser().read_text(encoding="utf-8"))
    svg = render(snapshot, args.timeframe, args.bars)
    output = Path(args.output).expanduser()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(svg, encoding="utf-8")
    print(json.dumps({"output": str(output), "timeframe": args.timeframe}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())

