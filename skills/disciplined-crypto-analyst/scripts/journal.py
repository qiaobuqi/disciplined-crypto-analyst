#!/usr/bin/env python3
"""Maintain an append-only analysis/outcome journal and review calibration."""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def append_event(path: Path, event: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n")


def read_events(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    events = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise ValueError(f"invalid JSONL at line {line_no}: {exc}") from exc
    return events


def add(args: argparse.Namespace) -> dict[str, Any]:
    analysis = json.loads(Path(args.analysis).expanduser().read_text(encoding="utf-8"))
    event = {
        "event": "analysis",
        "recorded_at": now_iso(),
        "analysis_id": analysis["analysis_id"],
        "asset": analysis.get("asset"),
        "snapshot_generated_at": analysis.get("snapshot_generated_at"),
        "recommendation": analysis.get("recommendation"),
        "composite_score": analysis.get("composite_score"),
        "risk_score": analysis.get("risk_score"),
        "coverage": analysis.get("coverage"),
        "price": (analysis.get("market") or {}).get("last_price") or (analysis.get("indicators") or {}).get("last_close"),
    }
    append_event(Path(args.journal).expanduser(), event)
    return {"added": event["analysis_id"]}


def outcome(args: argparse.Namespace) -> dict[str, Any]:
    event = {
        "event": "outcome",
        "recorded_at": now_iso(),
        "analysis_id": args.id,
        "exit_price": args.exit_price,
        "mfe_pct": args.mfe_pct,
        "mae_pct": args.mae_pct,
        "notes": args.notes,
    }
    append_event(Path(args.journal).expanduser(), event)
    return {"outcome_added": args.id}


def review(args: argparse.Namespace) -> dict[str, Any]:
    events = read_events(Path(args.journal).expanduser())
    analyses: dict[str, dict[str, Any]] = {}
    outcomes: dict[str, dict[str, Any]] = {}
    for event in events:
        if event.get("event") == "analysis":
            analyses[event["analysis_id"]] = event
        elif event.get("event") == "outcome":
            outcomes[event["analysis_id"]] = event
    matched = []
    by_recommendation: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for analysis_id, analysis in analyses.items():
        result = outcomes.get(analysis_id)
        if not result:
            continue
        entry = analysis.get("price")
        exit_price = result.get("exit_price")
        return_pct = None
        if entry not in (None, 0) and exit_price is not None:
            return_pct = (float(exit_price) / float(entry) - 1.0) * 100.0
        row = {**analysis, **result, "return_pct": return_pct}
        matched.append(row)
        by_recommendation[analysis.get("recommendation") or "UNKNOWN"].append(row)

    groups = {}
    for name, rows in by_recommendation.items():
        returns = [row["return_pct"] for row in rows if row["return_pct"] is not None]
        mfe = [float(row["mfe_pct"]) for row in rows if row.get("mfe_pct") is not None]
        mae = [float(row["mae_pct"]) for row in rows if row.get("mae_pct") is not None]
        if name == "CONDITIONAL_LONG":
            hits = [value > 0 for value in returns]
        elif name == "BEARISH_CAUTION":
            hits = [value < 0 for value in returns]
        else:
            hits = []
        groups[name] = {
            "count": len(rows),
            "outcomes_with_return": len(returns),
            "directional_hit_rate": sum(hits) / len(hits) if hits else None,
            "mean_return_pct": statistics.mean(returns) if returns else None,
            "median_return_pct": statistics.median(returns) if returns else None,
            "mean_mfe_pct": statistics.mean(mfe) if mfe else None,
            "mean_mae_pct": statistics.mean(mae) if mae else None,
        }
    report = {
        "generated_at": now_iso(),
        "analyses": len(analyses),
        "outcomes": len(outcomes),
        "matched": len(matched),
        "by_recommendation": groups,
        "calibration_ready": len(matched) >= 20,
        "note": "至少20个可比样本后再讨论阈值；需同时检查市场阶段、持有周期、费用、MFE与MAE，不能只看胜率。",
    }
    output = Path(args.output).expanduser()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"output": str(output), "matched": len(matched), "calibration_ready": report["calibration_ready"]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    add_parser = sub.add_parser("add")
    add_parser.add_argument("--analysis", required=True)
    add_parser.add_argument("--journal", required=True)
    outcome_parser = sub.add_parser("outcome")
    outcome_parser.add_argument("--id", required=True)
    outcome_parser.add_argument("--exit-price", type=float, required=True)
    outcome_parser.add_argument("--mfe-pct", type=float)
    outcome_parser.add_argument("--mae-pct", type=float)
    outcome_parser.add_argument("--notes")
    outcome_parser.add_argument("--journal", required=True)
    review_parser = sub.add_parser("review")
    review_parser.add_argument("--journal", required=True)
    review_parser.add_argument("--output", required=True)
    args = parser.parse_args()
    result = {"add": add, "outcome": outcome, "review": review}[args.command](args)
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
