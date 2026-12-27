#!/usr/bin/env python3
"""Recommend an approach threshold from real pre-start visitor distances."""

from __future__ import annotations

import argparse
import csv
import math
import statistics
from pathlib import Path


def percentile(values: list[float], percentage: float) -> float:
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    index = (len(ordered) - 1) * percentage / 100
    lower = math.floor(index)
    upper = math.ceil(index)
    if lower == upper:
        return ordered[lower]
    fraction = index - lower
    return ordered[lower] * (1 - fraction) + ordered[upper] * fraction


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv_path", type=Path, nargs="?", default=Path("data/sessions.csv"))
    parser.add_argument("--minimum-sessions", type=int, default=10)
    parser.add_argument("--percentile", type=float, default=90)
    parser.add_argument("--margin-cm", type=float, default=15)
    args = parser.parse_args()

    with args.csv_path.open(newline="") as source:
        rows = list(csv.DictReader(source))
    values = []
    for row in rows:
        raw = row.get("pre_start_median_cm", "").strip()
        if raw and row.get("completed") in {"yes", "abandoned"}:
            values.append(float(raw))

    print(f"Usable sessions: {len(values)}")
    if values:
        selected = percentile(values, args.percentile)
        print(f"Mean button-press distance: {statistics.fmean(values):.1f} cm")
        print(f"Median button-press distance: {statistics.median(values):.1f} cm")
        print(f"{args.percentile:g}th percentile: {selected:.1f} cm")
    if len(values) < args.minimum_sessions:
        print(f"COLLECT MORE DATA: need at least {args.minimum_sessions} usable sessions before changing approach_cm.")
        return 1

    recommendation = min(400, math.ceil(selected + args.margin_cm))
    print(f"Recommended approach_cm starting point: {recommendation} cm")
    print("This is a recommendation only; verify left, centre and right floor positions before updating config.yaml.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
