"""Builds data/calendar.json: upcoming earnings for tracked stocks plus US macro dates (FOMC, CPI).

Earnings come from Finnhub's earnings calendar (env FINNHUB_API_KEY). Without a key, or if the call
fails, the earnings already in data/calendar.json are kept (past dates dropped).
Macro dates are official schedules; update MACRO once a year:
  FOMC  https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm
  CPI   https://www.bls.gov/schedule/news_release/cpi.htm
"""
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import date, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
OUT = os.path.join(DATA, "calendar.json")
WEEKS_AHEAD = 10

# (date, kind, note). FOMC date = decision day (second day of the meeting).
MACRO = [
    ("2026-12-09", "fomc_decision", ""),
    ("2026-12-10", "cpi", "Nov 2026"),
    ("2027-01-13", "cpi", "Dec 2026"),
    ("2027-01-27", "fomc_decision", ""),
    ("2027-02-11", "cpi", "Jan 2027"),
    ("2027-03-10", "cpi", "Feb 2027"),
    ("2027-03-17", "fomc_decision", ""),
    ("2027-04-13", "cpi", "Mar 2027"),
    ("2027-04-28", "fomc_decision", ""),
    ("2027-05-12", "cpi", "Apr 2027"),
    ("2027-06-09", "fomc_decision", ""),
    ("2027-06-10", "cpi", "May 2027"),
    ("2027-07-14", "cpi", "Jun 2027"),
    ("2027-07-28", "fomc_decision", ""),
    ("2027-08-11", "cpi", "Jul 2027"),
    ("2027-09-14", "cpi", "Aug 2027"),
    ("2027-09-15", "fomc_decision", ""),
    ("2027-10-14", "cpi", "Sep 2027"),
    ("2027-10-27", "fomc_strategy", ""),  # strategy-only meeting, no policy decision
    ("2027-11-10", "cpi", "Oct 2027"),
    ("2027-11-17", "fomc_decision", ""),
    ("2027-12-10", "cpi", "Nov 2027"),
    ("2028-01-26", "fomc_decision", ""),
]


def log(msg):
    print(f"[calendar] {msg}", file=sys.stderr)


def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def tracked_tickers():
    events = load(os.path.join(DATA, "events.json"), [])
    cfg = load(os.path.join(ROOT, "config.json"), {})
    extra = {t.upper() for t in cfg.get("calendar_watch", [])}
    return {e["ticker"].upper() for e in events if e.get("ticker")} | extra


def fetch_nasdaq(start, end, tickers):
    """Keyless fallback: Nasdaq's public earnings calendar, one request per weekday."""
    hours = {"time-pre-market": "bmo", "time-after-hours": "amc"}
    out, d = [], start
    while d <= end:
        if d.weekday() < 5:
            url = "https://api.nasdaq.com/api/calendar/earnings?date=" + d.isoformat()
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (analystledger calendar)",
                                                       "Accept": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    rows = ((json.load(r).get("data") or {}).get("rows")) or []
            except Exception as ex:
                log(f"nasdaq {d}: {ex}")
                rows = []
            for x in rows:
                sym = (x.get("symbol") or "").upper()
                if sym in tickers:
                    out.append({"date": d.isoformat(), "ticker": sym, "hour": hours.get(x.get("time"), ""),
                                "quarter": None, "year": None})
            time.sleep(0.6)
        d += timedelta(days=1)
    return out


def fetch_earnings(key, start, end, tickers):
    out = []
    d = start
    while d <= end:
        chunk_end = min(d + timedelta(days=13), end)
        url = "https://finnhub.io/api/v1/calendar/earnings?" + urllib.parse.urlencode(
            {"from": d.isoformat(), "to": chunk_end.isoformat(), "token": key})
        req = urllib.request.Request(url, headers={"User-Agent": "analystledger-calendar"})
        with urllib.request.urlopen(req, timeout=30) as r:
            rows = json.load(r).get("earningsCalendar") or []
        for x in rows:
            sym = (x.get("symbol") or "").upper()
            if sym in tickers and x.get("date"):
                out.append({"date": x["date"], "ticker": sym, "hour": x.get("hour") or "",
                            "quarter": x.get("quarter"), "year": x.get("year")})
        d = chunk_end + timedelta(days=1)
        time.sleep(1.2)
    seen, uniq = set(), []
    for e in sorted(out, key=lambda e: (e["date"], e["ticker"])):
        if (e["date"], e["ticker"]) not in seen:
            seen.add((e["date"], e["ticker"]))
            uniq.append(e)
    return uniq


def main():
    today = date.today()
    end = today + timedelta(weeks=WEEKS_AHEAD)
    old = load(OUT, {})
    earnings = [e for e in old.get("earnings", []) if e["date"] >= today.isoformat()]
    source_ok = old.get("earnings_updated")
    key = os.environ.get("FINNHUB_API_KEY", "").strip()
    tickers = tracked_tickers()
    fetched = None
    if key:
        try:
            fetched = fetch_earnings(key, today, end, tickers)
        except Exception as ex:
            log(f"finnhub failed: {ex}")
    if fetched is None:
        log("using Nasdaq earnings calendar")
        fetched = fetch_nasdaq(today, end, tickers)
    if fetched:
        manual = [e for e in earnings if e.get("manual") and (e["date"], e["ticker"]) not in {(f["date"], f["ticker"]) for f in fetched}]
        earnings = sorted(fetched + manual, key=lambda e: (e["date"], e["ticker"]))
        source_ok = today.isoformat()
        log(f"{len(earnings)} earnings dates for {len(tickers)} tickers")
    else:
        log("no earnings fetched - keeping previous")
    macro = [{"date": d, "kind": k, "note": n} for d, k, n in MACRO if today.isoformat() <= d <= end.isoformat()]
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump({"updated": today.isoformat(), "earnings_updated": source_ok,
                   "earnings": earnings, "macro": macro}, f, indent=1)


if __name__ == "__main__":
    main()
