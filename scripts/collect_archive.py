"""Collect extra daily data for our own history (copied to OneDrive every night).

Writes small JSON files to docs/data/archive/ on the published site; the nightly
task on the owner's computer saves them into OneDrive. Every part is optional:
a failing source is recorded in the file and never stops the site update.

  options.json   bid/ask/open interest/implied volatility of the nearest weekly
                 options (strikes within +-15% of the price) for the practice list
  market.json    VIX, 10-year yield, S&P 500 / Nasdaq-100 / Russell 2000 closes,
                 SPY 50- and 200-day averages and a simple bull/bear label
  earnings.json  last 8 reports per stock: EPS expected vs actual, surprise %,
                 and the price move from the close before to the close after
                 (refreshed on Mondays or when missing)
  social.json    followers per platform and likes/reposts of recent posts
"""
import json
import os
import sys
from datetime import date, datetime, timezone

import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "docs", "data", "archive")
sys.path.insert(0, os.path.join(ROOT, "scripts"))
try:
    from fundamentals_check import TICKERS  # practice + watch lists
except Exception:  # noqa: BLE001
    TICKERS = []
EXTRA = ["CRWV", "QQQ", "SPYM", "QQQM", "SPY", "IWM"]
LIST = list(dict.fromkeys(TICKERS + EXTRA))
NOW = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def save(name, obj):
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, name), "w") as fh:
        json.dump(obj, fh, separators=(",", ":"), default=str)
    print(f"archive/{name}: written")


def num(x, nd=4):
    try:
        v = float(x)
        return None if v != v else round(v, nd)
    except (TypeError, ValueError):
        return None


def options(yf):
    res, errors = {}, {}
    for t in LIST:
        try:
            tk = yf.Ticker(t)
            exps = tk.options
            if not exps:
                continue
            today = date.today()
            exp = next((e for e in exps if (date.fromisoformat(e) - today).days >= 2), exps[0])
            spot = num(tk.fast_info.get("lastPrice"), 2)
            ch = tk.option_chain(exp)
            rows = {}
            for kind, df in (("put", ch.puts), ("call", ch.calls)):
                if spot:
                    df = df[(df.strike >= 0.85 * spot) & (df.strike <= 1.15 * spot)]
                rows[kind] = [[num(r.strike, 2), num(r.bid, 2), num(r.ask, 2), num(r.lastPrice, 2),
                               int(r.volume) if r.volume == r.volume else 0,
                               int(r.openInterest) if r.openInterest == r.openInterest else 0,
                               num(r.impliedVolatility)] for r in df.itertuples()]
            res[t] = {"price": spot, "expiry": exp, **rows}
        except Exception as e:  # noqa: BLE001
            errors[t] = str(e)[:120]
    save("options.json", {"date": date.today().isoformat(), "made": NOW, "source": "Yahoo Finance (delayed)",
                          "columns": ["strike", "bid", "ask", "last", "volume", "open_interest", "implied_vol"],
                          "stocks": res, "errors": errors})


def market(yf):
    out, errors = {}, {}
    syms = {"VIX": "^VIX", "US10Y": "^TNX", "SP500": "^GSPC", "NDX": "^NDX", "RUT": "^RUT",
            "SPY": "SPY", "QQQ": "QQQ", "GOLD": "GC=F", "OIL": "CL=F", "EURUSD": "EURUSD=X"}
    for k, s in syms.items():
        try:
            h = yf.Ticker(s).history(period="1y")["Close"].dropna()
            row = {"close": num(h.iloc[-1], 3), "date": str(h.index[-1].date())}
            if k in ("SPY", "SP500", "QQQ"):
                ma50, ma200 = h.tail(50).mean(), h.tail(200).mean()
                row.update(ma50=num(ma50, 2), ma200=num(ma200, 2),
                           off_high_pct=num((h.iloc[-1] / h.max() - 1) * 100, 2))
            if k == "US10Y":
                row["close"] = num(row["close"], 3)  # yield in %
            out[k] = row
        except Exception as e:  # noqa: BLE001
            errors[k] = str(e)[:120]
    spy = out.get("SPY", {})
    if spy.get("ma200"):
        bull = spy["close"] > spy["ma200"] and spy.get("off_high_pct", 0) > -20
        out["regime"] = "bull (SPY above its 200-day average)" if bull else "bear or correction (SPY below its 200-day average or >20% off high)"
    save("market.json", {"date": date.today().isoformat(), "made": NOW, "source": "Yahoo Finance", "data": out, "errors": errors})


def earnings(yf):
    path = os.path.join(OUT, "earnings.json")
    if os.path.exists(path) and date.today().weekday() != 0:
        print("archive/earnings.json: kept (refreshed on Mondays)")
        return
    res, errors = {}, {}
    for t in [x for x in LIST if x not in ("QQQ", "SPYM", "QQQM", "SPY", "IWM")]:
        try:
            tk = yf.Ticker(t)
            ed = tk.get_earnings_dates(limit=12)
            hist = tk.history(period="5y")["Close"]
            hist.index = hist.index.tz_localize(None)
            rows = []
            for ts, r in ed.iterrows():
                d = ts.tz_localize(None) if ts.tzinfo else ts
                if d > datetime.now() or r.get("Reported EPS") != r.get("Reported EPS"):
                    continue
                before = hist[hist.index < d.normalize()].tail(1)
                after = hist[hist.index > d.normalize()].head(1) if d.hour >= 12 else hist[hist.index >= d.normalize()].head(1)
                move = num((after.iloc[0] / before.iloc[0] - 1) * 100, 2) if len(before) and len(after) else None
                rows.append({"date": str(d.date()), "eps_est": num(r.get("EPS Estimate")), "eps": num(r.get("Reported EPS")),
                             "surprise_pct": num(r.get("Surprise(%)"), 2), "move_pct": move})
            res[t] = rows[:8]
        except Exception as e:  # noqa: BLE001
            errors[t] = str(e)[:120]
    save("earnings.json", {"date": date.today().isoformat(), "made": NOW, "source": "Yahoo Finance",
                           "note": "move_pct = close before the report to the first close after it", "stocks": res, "errors": errors})


def social():
    E = os.environ.get
    out, errors = {}, {}
    try:
        h = E("BSKY_HANDLE")
        if h:
            p = requests.get("https://public.api.bsky.app/xrpc/app.bsky.actor.getProfile", params={"actor": h}, timeout=30).json()
            f = requests.get("https://public.api.bsky.app/xrpc/app.bsky.feed.getAuthorFeed",
                             params={"actor": h, "limit": 50}, timeout=30).json().get("feed", [])
            out["bluesky"] = {"followers": p.get("followersCount"), "posts": p.get("postsCount"),
                              "recent": [{"date": x["post"].get("indexedAt", "")[:10], "likes": x["post"].get("likeCount"),
                                          "reposts": x["post"].get("repostCount"), "replies": x["post"].get("replyCount"),
                                          "text": (x["post"].get("record", {}).get("text") or "")[:80]} for x in f]}
    except Exception as e:  # noqa: BLE001
        errors["bluesky"] = str(e)[:120]
    try:
        inst, tok = (E("MASTODON_INSTANCE") or "").rstrip("/"), E("MASTODON_TOKEN")
        if inst and tok:
            hd = {"Authorization": f"Bearer {tok}"}
            me = requests.get(f"{inst}/api/v1/accounts/verify_credentials", headers=hd, timeout=30).json()
            st = requests.get(f"{inst}/api/v1/accounts/{me['id']}/statuses", headers=hd, params={"limit": 40}, timeout=30).json()
            out["mastodon"] = {"followers": me.get("followers_count"), "posts": me.get("statuses_count"),
                               "recent": [{"date": s.get("created_at", "")[:10], "likes": s.get("favourites_count"),
                                           "reposts": s.get("reblogs_count"), "replies": s.get("replies_count")} for s in st]}
    except Exception as e:  # noqa: BLE001
        errors["mastodon"] = str(e)[:120]
    try:
        tok, chat = E("TELEGRAM_BOT_TOKEN"), E("TELEGRAM_CHAT_ID")
        if tok and chat:
            r = requests.get(f"https://api.telegram.org/bot{tok}/getChatMemberCount", params={"chat_id": chat}, timeout=30).json()
            out["telegram"] = {"members": r.get("result")}
    except Exception as e:  # noqa: BLE001
        errors["telegram"] = type(e).__name__  # never echo the token
    try:
        pid, tok = E("FB_PAGE_ID"), E("FB_PAGE_TOKEN")
        if pid and tok:
            g = "https://graph.facebook.com/v21.0"
            r = requests.get(f"{g}/{pid}", params={"fields": "followers_count,fan_count", "access_token": tok}, timeout=30).json()
            out["facebook"] = {"followers": r.get("followers_count"), "likes": r.get("fan_count")}
            ig = E("IG_USER_ID")
            if ig:
                r = requests.get(f"{g}/{ig}", params={"fields": "followers_count,media_count", "access_token": tok}, timeout=30).json()
                out["instagram"] = {"followers": r.get("followers_count"), "posts": r.get("media_count")}
    except Exception as e:  # noqa: BLE001
        errors["facebook"] = type(e).__name__
    try:
        tok, site = E("CF_ANALYTICS_TOKEN"), E("CF_SITE_TAG")
        if tok and site:
            from datetime import timedelta
            d = (date.today() - timedelta(days=1)).isoformat()
            q = """query($a:String!,$s:String!,$d:Date!){viewer{accounts(filter:{accountTag:$a}){
              total:rumPageloadEventsAdaptiveGroups(limit:1,filter:{date:$d,siteTag:$s}){count sum{visits}}
              pages:rumPageloadEventsAdaptiveGroups(limit:25,orderBy:[count_DESC],filter:{date:$d,siteTag:$s}){count dimensions{requestPath}}
              countries:rumPageloadEventsAdaptiveGroups(limit:15,orderBy:[count_DESC],filter:{date:$d,siteTag:$s}){count dimensions{countryName}}}}}"""
            r = requests.post("https://api.cloudflare.com/client/v4/graphql", timeout=30,
                              headers={"Authorization": f"Bearer {tok}"},
                              json={"query": q, "variables": {"a": E("CF_ACCOUNT_ID") or "86cbe26720968b9bd49a7fef66625db4", "s": site, "d": d}}).json()
            acc = ((r.get("data") or {}).get("viewer") or {}).get("accounts") or [{}]
            a = acc[0] if acc else {}
            tot = (a.get("total") or [{}])
            out["website"] = {"day": d, "page_views": tot[0].get("count") if tot else None,
                              "visits": (tot[0].get("sum") or {}).get("visits") if tot else None,
                              "top_pages": [[x["dimensions"]["requestPath"], x["count"]] for x in a.get("pages") or []],
                              "countries": [[x["dimensions"]["countryName"], x["count"]] for x in a.get("countries") or []]}
            if r.get("errors"):
                errors["website"] = str(r["errors"])[:200]
    except Exception as e:  # noqa: BLE001
        errors["website"] = type(e).__name__
    try:
        key = E("KIT_API_KEY")
        if key:
            r = requests.get("https://api.kit.com/v4/subscribers", timeout=30, headers={"X-Kit-Api-Key": key},
                             params={"status": "active", "include_total_count": "true", "per_page": 1}).json()
            out["newsletter"] = {"active_subscribers": (r.get("pagination") or {}).get("total_count")}
    except Exception as e:  # noqa: BLE001
        errors["newsletter"] = type(e).__name__
    save("social.json", {"date": date.today().isoformat(), "made": NOW, "platforms": out, "errors": errors})


def feedback():
    """Add yesterday's anonymous "Was this useful?" votes to running totals (public: counts only)."""
    tok = os.environ.get("CF_ANALYTICS_TOKEN")
    if not tok:
        return
    from datetime import timedelta
    path = os.path.join(OUT, "feedback.json")
    try:
        cur = json.load(open(path))
    except (OSError, ValueError):
        cur = {"items": {}, "days": []}
    day = (date.today() - timedelta(days=1)).isoformat()
    if day in cur.get("days", []):
        print("archive/feedback.json: yesterday already counted")
        return
    acc = os.environ.get("CF_ACCOUNT_ID") or "86cbe26720968b9bd49a7fef66625db4"
    sql = ("SELECT blob1 AS kind, blob2 AS ref, SUM(_sample_interval * double1) AS up, SUM(_sample_interval) AS total "
           f"FROM site_feedback WHERE timestamp >= toDateTime('{day} 00:00:00') AND timestamp < toDateTime('{date.today().isoformat()} 00:00:00') "
           "GROUP BY kind, ref FORMAT JSON")
    r = requests.post(f"https://api.cloudflare.com/client/v4/accounts/{acc}/analytics_engine/sql",
                      headers={"Authorization": f"Bearer {tok}"}, data=sql, timeout=30)
    if r.status_code != 200:
        print(f"archive/feedback.json: query failed ({r.status_code})")
        return
    for row in r.json().get("data", []):
        k = f"{row['kind']}/{row['ref']}"
        it = cur["items"].setdefault(k, {"up": 0, "total": 0})
        it["up"] += int(float(row["up"]))
        it["total"] += int(float(row["total"]))
    cur["days"] = (cur.get("days", []) + [day])[-400:]
    cur["updated"] = date.today().isoformat()
    for it in cur["items"].values():
        it["useful_pct"] = round(100 * it["up"] / it["total"]) if it["total"] else None
    save("feedback.json", cur)


def main():
    try:
        import yfinance as yf
    except ImportError:
        yf = None
        print("yfinance not installed; skipping market data")
    parts = sys.argv[1:] or ["options", "market", "earnings", "social", "feedback"]
    for p in parts:
        try:
            if p == "social":
                social()
            elif p == "feedback":
                feedback()
            elif yf is not None:
                {"options": options, "market": market, "earnings": earnings}[p](yf)
        except Exception as e:  # noqa: BLE001
            print(f"archive/{p}: failed: {e}")


if __name__ == "__main__":
    main()
