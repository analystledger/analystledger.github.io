"""Sanity check for data/sigma_backtest.json before it is committed. Exits non-zero if anything looks wrong."""
import datetime as dt
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
d = json.load(open(os.path.join(ROOT, "data", "sigma_backtest.json")))
problems = []
for t in ("SPY", "QQQ"):
    s = d.get(t) or {}
    weeks = s.get("weeks", 0)
    if not 245 <= weeks <= 265:
        problems.append(f"{t}: {weeks} weeks (expected about 250-262)")
    last = s.get("last")
    if not last or (dt.date.today() - dt.date.fromisoformat(last)).days > 10:
        problems.append(f"{t}: last week {last} is more than 10 days old")
    share = s.get("below", {}).get("1", 0) / max(weeks, 1)
    if not 0.15 <= share <= 0.25:
        problems.append(f"{t}: {share:.0%} of weeks below -1 sigma (expected 15-25%)")
if problems:
    sys.exit("Sigma backtest failed the sanity check:\n" + "\n".join(problems))
print("Sigma backtest passed the sanity check")
