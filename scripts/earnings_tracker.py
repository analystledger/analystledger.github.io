"""Earnings reaction tracker: expected move (options) vs actual move and the drift afterwards.

Runs in the daily workflow. Two steps on every run:
1. Capture  (evening run only, after the US close): for reports on the next trading day, price the at-the-money
   straddle for the first expiry after the report and store the implied move with the last close.
2. Settle: for captured reports whose reaction day has passed, store the actual move, actual / implied,
   and the move relative to SPY 5 and 20 trading days after the reaction day (filled in as the days pass).

Data: data/earnings_moves.json -> {"updated": ..., "records": [...]}; seeded history has implied = null.
Usage: python scripts/earnings_tracker.py [--capture-now] [--dry-run]
"""
import json
import os
import sys
import time
from datetime import date, datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import DATA, load_json  # noqa: E402
from yahoo import chart, quotes  # noqa: E402
from options_watch import implied_move  # noqa: E402

ROOT = os.path.dirname(DATA)
OUT = os.path.join(DATA, "earnings_moves.json")
MIN_CAP = 10e9      # options on smaller companies are often too thin to price fairly
MAX_CHAINS = 40
DRY = "--dry-run" in sys.argv


def log(m):
    print(f"[earnings] {m}", file=sys.stderr)


def next_trading_day(d):
    d += timedelta(days=1)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def universe():
    cfg = load_json(os.path.join(ROOT, "config.json"), {})
    watch = {t.upper() for t in cfg.get("calendar_watch", [])}
    events = load_json(os.path.join(DATA, "events.json"), [])
    tracked = {e["ticker"].upper() for e in events if e.get("ticker")}
    return watch, tracked


def capture(db, today):
    target = next_trading_day(today).isoformat()
    cal = load_json(os.path.join(DATA, "calendar.json"), {})
    watch, tracked = universe()
    have = {(r["ticker"], r["date"]) for r in db["records"]}
    todo = [e for e in cal.get("earnings", []) if e["date"] == target and (e["ticker"], e["date"]) not in have
            and (e["ticker"] in watch or e["ticker"] in tracked)]
    if not todo:
        log(f"no reports to capture for {target}")
        return 0
    try:
        caps = {k: (q.get("marketCap") or 0) for k, q in quotes([e["ticker"] for e in todo]).items()}
    except Exception as ex:
        log(f"quote lookup failed ({ex}); capturing watchlist names only")
        caps = {}
    todo = [e for e in todo if e["ticker"] in watch or caps.get(e["ticker"].replace(".", "-"), 0) >= MIN_CAP]
    todo.sort(key=lambda e: (e["ticker"] not in watch, -caps.get(e["ticker"], 0)))
    n = 0
    for e in todo[:MAX_CHAINS]:
        t = e["ticker"]
        try:
            imp, exp = implied_move(t, date.fromisoformat(e["date"]), e.get("hour") or "")
            bars, _ = chart(t, "5d")
        except Exception as ex:
            log(f"{t}: option chain failed ({ex})")
            continue
        if not imp or not bars:
            log(f"{t}: no usable straddle")
            continue
        db["records"].append({"ticker": t, "date": e["date"], "hour": e.get("hour") or "",
                              "implied": round(imp, 4), "expiry": exp.isoformat() if exp else None,
                              "pre_close": round(bars[-1][1], 2), "captured": today.isoformat(),
                              "move": None, "ratio": None, "d5": None, "d20": None, "source": "tracker"})
        n += 1
        log(f"{t} {e['date']}: implied ±{imp * 100:.1f}%")
        time.sleep(0.6)
    return n


def settle(db):
    open_recs = [r for r in db["records"] if r.get("move") is None or r.get("d20") is None]
    if not open_recs:
        return 0
    try:
        spy = dict(chart("SPY", "1y")[0])
    except Exception as ex:
        log(f"SPY history failed ({ex})")
        return 0
    cache, n = {}, 0
    for r in open_recs:
        t = r["ticker"]
        if t not in cache:
            try:
                cache[t] = chart(t, "1y")[0]
            except Exception as ex:
                log(f"{t}: history failed ({ex})")
                cache[t] = []
            time.sleep(0.3)
        bars = cache[t]
        days = [d for d, _ in bars]
        px = dict(bars)
        if r["date"] not in px:
            continue
        i = days.index(r["date"])
        hour = r.get("hour") or ""
        # reaction window: bmo -> (previous close, report-day close); amc -> (report-day close, next close)
        if hour == "bmo":
            if i == 0:
                continue
            a, b = days[i - 1], days[i]
        elif hour == "amc":
            if i + 1 >= len(days):
                continue
            a, b = days[i], days[i + 1]
        else:  # time unknown: take the larger of the two possible one-day moves
            if i == 0 or i + 1 >= len(days):
                continue
            m1, m2 = px[days[i]] / px[days[i - 1]] - 1, px[days[i + 1]] / px[days[i]] - 1
            a, b = (days[i - 1], days[i]) if abs(m1) >= abs(m2) else (days[i], days[i + 1])
        move = px[b] / px[a] - 1
        if r.get("move") is None:
            r["move"] = round(move, 4)
            if r.get("implied"):
                r["ratio"] = round(abs(move) / r["implied"], 2)
            n += 1
        j = days.index(b)
        for k in (5, 20):
            key = f"d{k}"
            if r.get(key) is None and j + k < len(days) and b in spy and days[j + k] in spy:
                rel = (px[days[j + k]] / px[b] - 1) - (spy[days[j + k]] / spy[b] - 1)
                r[key] = round(rel, 4)
                n += 1
    return n


def main():
    db = load_json(OUT, {"records": []})
    db.setdefault("records", [])
    now = datetime.now(timezone.utc)
    today = now.date()
    added = 0
    if now.hour >= 20 or "--capture-now" in sys.argv:
        added = capture(db, today)
    changed = settle(db)
    db["records"].sort(key=lambda r: (r["date"], r["ticker"]), reverse=True)
    db["updated"] = today.isoformat()
    log(f"captured {added}, settled {changed} values, {len(db['records'])} records")
    if not DRY:
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump(db, f, indent=1)


if __name__ == "__main__":
    main()
