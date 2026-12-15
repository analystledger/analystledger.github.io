"""Small Yahoo Finance helpers shared by the rule-based scripts (no API key needed).

Uses the same session and crumb handling as history_data.py.
"""
import time
from datetime import datetime, timezone

from history_data import S, crumb, ysym


def chart(t, rng="5y", interval="1d"):
    """Daily bars: list of (YYYY-MM-DD, close), oldest first, split-adjusted."""
    r = S.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{ysym(t)}",
              params={"range": rng, "interval": interval}, timeout=20)
    r.raise_for_status()
    res = r.json()["chart"]["result"][0]
    out = []
    for ts, c in zip(res.get("timestamp") or [], res["indicators"]["quote"][0]["close"]):
        if c:
            out.append((datetime.fromtimestamp(ts, timezone.utc).date().isoformat(), float(c)))
    return out, res.get("meta", {})


def quotes(symbols):
    """{symbol: quote dict} from the v7 quote endpoint (price, change %, market cap, name)."""
    out = {}
    syms = [ysym(s) for s in symbols]
    for i in range(0, len(syms), 40):
        r = S.get("https://query2.finance.yahoo.com/v7/finance/quote",
                  params={"symbols": ",".join(syms[i:i + 40]), "crumb": crumb()}, timeout=20)
        r.raise_for_status()
        for q in r.json().get("quoteResponse", {}).get("result", []):
            out[q["symbol"]] = q
        time.sleep(0.5)
    return out


def options(t, expiry_ts=None):
    """Option chain for one expiry (epoch seconds) or the nearest one if None."""
    params = {"crumb": crumb()}
    if expiry_ts:
        params["date"] = int(expiry_ts)
    r = S.get(f"https://query2.finance.yahoo.com/v7/finance/options/{ysym(t)}", params=params, timeout=20)
    r.raise_for_status()
    res = r.json()["optionChain"]["result"]
    return res[0] if res else None

