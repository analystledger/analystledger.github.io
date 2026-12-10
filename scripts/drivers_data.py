"""Stock drivers: what is pushing each watched stock up or down.

For every stock in STOCKS it scores the factors shown on the Stock drivers page:
  * price trend      - last close against the 50-day average
  * sector trend     - the sector fund's change over about 3 months
  * interest rates   - how the sector behaved after past Fed hike starts (2022, 2026)
                       and cut periods (2024, 2025); the current direction comes from config "fed_cycle"
  * market mood      - S&P 500 change over about 3 months
  * analyst ratings  - buy/hold/sell split and upgrades vs downgrades in the last 30 days
  * earnings, outlook and company news - from data/market_news.json headlines about the stock
and adds the stock's news, its next earnings date and macro dates from data/calendar.json.

Prices: docs/data/hist/<ticker>.json when the site already tracks the stock, else Yahoo Finance,
else data/drivers_seed.json. Writes data/drivers.json, which build_site.py puts into drivers.html.

Usage: python scripts/drivers_data.py
"""
import json
import os
import re
import sys
from datetime import date, datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import DATA, DOCS, config, load_json  # noqa: E402

CFG = config()

OUT = os.path.join(DATA, "drivers.json")

STOCKS = {
    "NVDA": ("Nvidia", "AI chips", "tech"), "INTC": ("Intel", "Chips", "tech"),
    "NBIS": ("Nebius", "AI cloud", "tech"), "COHR": ("Coherent", "AI optics", "tech"),
    "CRWV": ("CoreWeave", "AI cloud", "tech"), "GOOGL": ("Alphabet (Google)", "Search, ads & cloud", "comm"),
    "AMZN": ("Amazon", "Online retail & cloud", "disc"), "LLY": ("Eli Lilly", "Drug maker", "health"),
    "BMY": ("Bristol Myers Squibb", "Drug maker", "health"), "GILD": ("Gilead", "Drug maker", "health"),
    "JPM": ("JPMorgan", "Bank", "fin"), "CB": ("Chubb", "Insurance", "fin"),
    "PG": ("Procter & Gamble", "Household goods", "staples"), "KO": ("Coca-Cola", "Drinks", "staples"),
}

# Average sector move over the first ~3-4 months of past Fed episodes (sector SPDR funds, IBKR monthly closes).
SECTORS = {
    "tech": {"label": "Technology", "etf": "XLK", "hike": -11.3, "cut": 7.6},
    "comm": {"label": "Communication", "etf": "XLC", "hike": -6.1, "cut": 8.3},
    "disc": {"label": "Consumer discretionary", "etf": "XLY", "hike": -6.4, "cut": 11.5},
    "fin": {"label": "Financials", "etf": "XLF", "hike": -5.3, "cut": 3.6},
    "health": {"label": "Health care", "etf": "XLV", "hike": 4.8, "cut": 0.1},
    "staples": {"label": "Consumer staples", "etf": "XLP", "hike": 3.5, "cut": -4.3},
}

POS = r"\b(beats?|beat|raises?|raised|lifts?|jumps?|surges?|soars?|rall(y|ies)|gains?|tops?|record|upgrades?|wins?|approv\w*|boosts?|climbs?)\b"
NEG = r"\b(miss(es|ed)?|cuts?|lowers?|trims?|slides?|falls?|drops?|plunges?|sinks?|tumbles?|slumps?|downgrades?|warns?|probe|lawsuit|recall|delays?|halts?)\b"
GUIDE_UP = r"\b(raises?|lifts?|boosts?|tops?|above)\b[^.]{0,40}\b(outlook|guidance|forecast|guides?)\b|\bguides?\b[^.]{0,30}\babove\b"
GUIDE_DN = r"\b(cuts?|lowers?|trims?|below)\b[^.]{0,40}\b(outlook|guidance|forecast|guides?)\b|\bguides?\b[^.]{0,30}\bbelow\b"


def tone(text):
    t = text.lower()
    p, n = len(re.findall(POS, t)), len(re.findall(NEG, t))
    return 1 if p > n else -1 if n > p else 0


def yahoo(t, ratings=True):
    try:
        from history_data import closes, summary
    except Exception:  # noqa: BLE001
        return None, None
    px, rec = None, None
    try:
        out, _ = closes(t, (date.today() - timedelta(days=200)).isoformat())
        px = sorted(out.items()) or None
    except Exception as e:  # noqa: BLE001
        print(f"  {t}: Yahoo prices failed ({e})")
    if not ratings:
        return px, None
    try:
        tr = (summary(t).get("recommendationTrend") or {}).get("trend") or []
        now = next((x for x in tr if x.get("period") == "0m"), None)
        if now:
            rec = [date.today().strftime("%Y-%m"), now.get("strongBuy", 0), now.get("buy", 0), now.get("hold", 0),
                   now.get("sell", 0), now.get("strongSell", 0)]
    except Exception as e:  # noqa: BLE001
        print(f"  {t}: Yahoo ratings failed ({e})")
    return px, rec


def stock_data(t, seed):
    """Returns (closes [[date, close]], recommendation row or None, analyst actions list)."""
    h = load_json(os.path.join(DOCS, "data", "hist", f"{t.lower()}.json"), None)
    if h and h.get("p"):
        return h["p"], (h.get("r") or [None])[-1], h.get("a") or []
    px, rec = yahoo(t)
    if px:
        return [list(x) for x in px], rec, []
    return seed.get("closes", {}).get(t) or [], rec, []


def pct_change(series, days):
    if len(series) <= days:
        return None
    return round((series[-1][1] / series[-1 - days][1] - 1) * 100, 1)


def factor(name, direction, strength, text):
    return {"name": name, "dir": direction, "str": strength, "text": text}


def strength(x, hi, mid):
    x = abs(x)
    return "High" if x >= hi else "Medium" if x >= mid else "Low"


def main():
    seed = load_json(os.path.join(DATA, "drivers_seed.json"), {})
    news = load_json(os.path.join(DATA, "market_news.json"), [])
    cal = load_json(os.path.join(DATA, "calendar.json"), {})
    prev = load_json(OUT, {})
    cycle = CFG.get("fed_cycle", {"direction": "hike", "text": "The Fed is raising rates."})
    today = date.today()
    cutoff = (today - timedelta(days=45)).isoformat()

    # Sector funds and the S&P 500: about 3 months (63 trading days).
    sec_move = {}
    for key, s in list(SECTORS.items()) + [("spy", {"etf": "SPY"})]:
        px, _ = yahoo(s["etf"], ratings=False)
        ch = pct_change(px, 63) if px else None
        if ch is None:
            ch = (prev.get("sector_move") or {}).get(key)
        if ch is None:
            ch = seed.get("sector_change_3m", {}).get(s["etf"])
        sec_move[key] = ch

    fed = next((n for n in news if n.get("category") == "Macro & Fed" and "fed" in n["headline"].lower()), None)
    macro = [m for m in cal.get("macro", []) if m.get("date", "") >= today.isoformat()][:4]
    stocks = {}
    for t, (name, group, sk) in STOCKS.items():
        px, rec, acts = stock_data(t, seed)
        if len(px) < 50:
            if t in (prev.get("stocks") or {}):
                stocks[t] = prev["stocks"][t]
            continue
        last, asof = px[-1][1], px[-1][0]
        ma = round(sum(c for _, c in px[-50:]) / 50, 2)
        diff = round((last / ma - 1) * 100, 1)
        sec = SECTORS[sk]
        f_right = []
        hist = sec[cycle["direction"]]
        f_right.append(factor("Interest rates", "pos" if hist > 1 else "neg" if hist < -1 else "neu",
                              strength(hist, 8, 3),
                              f"{cycle['text']} {sec['label']} stocks moved {hist:+.1f}% on average in the first months "
                              f"of past {'hiking' if cycle['direction'] == 'hike' else 'cutting'} periods."))
        sm = sec_move.get(sk)
        f_right.append(factor("Sector trend", None if sm is None else "pos" if sm >= 2 else "neg" if sm <= -2 else "neu",
                              None if sm is None else strength(sm, 7, 2),
                              f"{sec['label']} sector {'' if sm is None else ('up ' if sm >= 0 else 'down ') + f'{abs(sm):.1f}%'} over about 3 months."
                              if sm is not None else f"{sec['label']} sector: waiting for data."))
        f_right.append(factor("Price trend", "pos" if diff >= 0 else "neg", strength(diff, 15, 5),
                              f"{t} is {abs(diff):.0f}% {'above' if diff >= 0 else 'below'} its 50-day average (${ma:,.2f})."))
        spy = sec_move.get("spy")
        f_right.append(factor("Market mood", None if spy is None else "pos" if spy >= 2 else "neg" if spy <= -2 else "neu",
                              None if spy is None else strength(spy, 8, 3),
                              f"S&P 500 {'up' if (spy or 0) >= 0 else 'down'} {abs(spy or 0):.1f}% over about 3 months." if spy is not None
                              else "Waiting for market data."))

        mine = [n for n in news if t in (n.get("tickers") or []) and n.get("date", "")[:10] >= cutoff]
        first = name.split()[0].lower()
        earn = next((n for n in mine if n.get("category") == "Earnings"
                     and ((n.get("tickers") or [""])[0] == t or first in n["headline"].lower())), None)
        f_left = []
        if earn:
            e_t = tone(earn["headline"])
            f_left.append(factor("Earnings surprise", {1: "pos", -1: "neg", 0: "neu"}[e_t], "High" if e_t else "Low",
                                 f"{earn['date'][:10]}: {earn['headline']}"))
            txt = (earn["headline"] + " " + earn.get("summary", "")).lower()
            g = 1 if re.search(GUIDE_UP, txt) else -1 if re.search(GUIDE_DN, txt) else 0
            f_left.append(factor("Guidance (outlook)", {1: "pos", -1: "neg", 0: "neu"}[g], "High" if g else "Low",
                                 "Outlook raised at the last report." if g > 0 else "Outlook cut at the last report." if g < 0
                                 else "No clear outlook change in our news."))
        else:
            f_left.append(factor("Earnings surprise", None, None, "No earnings news in the last 45 days."))
            f_left.append(factor("Guidance (outlook)", None, None, "No outlook news in the last 45 days."))
        tones = [tone(n["headline"]) for n in mine]
        up, dn = tones.count(1), tones.count(-1)
        f_left.append(factor("Company news", None if not mine else "pos" if up > dn else "neg" if dn > up else "neu",
                             None if not mine else strength(up - dn, 3, 1),
                             f"{up} positive and {dn} negative of {len(mine)} {t} stories in the last 45 days." if mine
                             else f"No {t} stories in our news feed in the last 45 days."))
        if rec and sum(rec[1:]) > 0:
            tot = sum(rec[1:])
            buy = (rec[1] + rec[2]) / tot * 100
            month_ago = (today - timedelta(days=30)).isoformat()
            recent = [a for a in acts if a[0] >= month_ago]
            ups = sum(1 for a in recent if a[4] == "upgrade")
            dns = sum(1 for a in recent if a[4] == "downgrade")
            d_ = "pos" if buy >= 60 and ups >= dns else "neg" if buy < 40 or dns > ups + 1 else "neu"
            f_left.append(factor("Analyst ratings", d_, "High" if buy >= 75 or buy < 30 else "Medium",
                                 f"{buy:.0f}% of {tot} analysts say buy; {ups} upgrades and {dns} downgrades in the last 30 days."))
        else:
            f_left.append(factor("Analyst ratings", None, None, "Rating data for this stock is being added."))

        w = {"High": 3, "Medium": 2, "Low": 1}
        neg = sum(w[f["str"]] for f in f_left + f_right if f["dir"] == "neg" and f["str"])
        pos = sum(w[f["str"]] for f in f_left + f_right if f["dir"] == "pos" and f["str"])
        n = min(63, len(px))
        nxt = next((e["date"] for e in cal.get("earnings", []) if e.get("ticker") == t and e["date"] >= today.isoformat()), None)
        stocks[t] = {
            "name": name, "group": group, "sector": sec["label"], "price": last, "asof": asof, "ma50": ma, "diff": diff,
            "spark": [round(c, 2) for _, c in px[-n:]],
            "ma_spark": [round(sum(c for _, c in px[max(0, i - 49):i + 1]) / (i + 1 - max(0, i - 49)), 2) for i in range(len(px) - n, len(px))],
            "left": f_left, "right": f_right,
            "neg": neg, "pos": pos, "next_earnings": nxt,
            "news": [{"date": n["date"][:10], "cat": n.get("category", ""), "headline": n["headline"], "tone": tone(n["headline"]),
                      "id": n.get("id")} for n in mine[:5]],
        }
        print(f"{t}: {last} vs 50d {ma} ({diff:+.1f}%), news {len(mine)}, ratings {'yes' if rec else 'no'}")

    out = {"updated": today.isoformat(), "cycle": cycle, "sector_move": sec_move,
           "fed": {"date": fed["date"][:10], "headline": fed["headline"]} if fed else None,
           "macro": macro, "stocks": stocks}
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=1)
    print(f"Wrote {OUT}: {len(stocks)} stocks")


if __name__ == "__main__":
    main()
