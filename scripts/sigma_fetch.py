"""Fetch 5 years of daily SPY and QQQ closes from Yahoo into the format sigma_backtest.py reads.

Usage: python scripts/sigma_fetch.py /tmp/bars   ->  /tmp/bars/SPY.json, /tmp/bars/QQQ.json
The raw files stay outside the repo; only the aggregated statistics are committed.
"""
import json
import os
import sys

from yahoo import chart

out_dir = sys.argv[1] if len(sys.argv) > 1 else "/tmp/bars"
os.makedirs(out_dir, exist_ok=True)
for t in ("SPY", "QQQ"):
    bars, _ = chart(t, "5y")
    if len(bars) < 1000:
        sys.exit(f"{t}: only {len(bars)} bars from Yahoo, stopping")
    with open(os.path.join(out_dir, f"{t}.json"), "w") as f:
        json.dump({"time": [d + "T00:00:00Z" for d, _ in bars], "close": [c for _, c in bars]}, f)
    print(t, len(bars), "bars, last", bars[-1][0])
