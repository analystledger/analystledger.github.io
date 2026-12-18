"""Fair analyst and firm scoring, modelled on how TipRanks and LSEG StarMine measure analysts.

Rules (also shown on the About page):
  * A Buy-type or Sell-type rating opens a "call" at the closing price on the rating day.
  * The call closes after 12 months, or earlier when the same firm changes its view on that stock
    (a Hold closes it; a switch Buy <-> Sell closes it and opens the opposite call).
  * Calls younger than 30 days are not scored yet; calls still open are measured to the latest close.
  * Each call is compared with the S&P 500 (SPY) over exactly the same days: the score is the
    stock's directional return minus the market's ("excess return"). A call is a "hit" when it beat
    the market.
  * Each call's excess return is capped at +/-100 percentage points, so one extreme stock
    (e.g. a 40x runner) cannot dominate an average built from hundreds of calls.
  * Rankings use a shrunk average, avg_excess x n / (n + 20), so a few lucky calls cannot top the
    table, and only analysts/firms with at least MIN_CALLS scored calls are ranked.
  * Firm names are normalised (e.g. "BofA Securities", "Bank of America" -> "BofA").

Inputs: data/events.json (this site's ratings, with analyst names), docs/data/hist/<t>.json
(5 years of daily closes and the full firm-level rating history from Yahoo Finance) and
data/benchmark_spy.json (SPY closes; refreshed from Yahoo when reachable).
"""
import json
import os
import re
import sys
from bisect import bisect_left
from collections import defaultdict
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import DATA, DOCS, load_json, slugify, stance  # noqa: E402

HORIZON = 365
MIN_AGE = 30
MIN_CALLS = 10
SHRINK = 20
CAP = 100      # one call can add or subtract at most 100 percentage points vs the market
HIST = os.path.join(DOCS, "data", "hist")
BENCH = os.path.join(DATA, "benchmark_spy.json")

ALIASES = {
    "bank of america": "BofA", "bofa": "BofA", "bofa securities": "BofA", "bofa global research": "BofA",
    "merrill lynch": "BofA", "b of a securities": "BofA", "b of a": "BofA", "bofa merrill lynch": "BofA", "bank of america securities": "BofA",
    "jp morgan": "JPMorgan", "jpmorgan": "JPMorgan", "jpmorgan chase": "JPMorgan", "j p morgan": "JPMorgan",
    "citi": "Citi", "citigroup": "Citi", "citi research": "Citi",
    "truist": "Truist", "truist securities": "Truist", "truist financial": "Truist",
    "rbc": "RBC Capital", "rbc capital": "RBC Capital", "rbc capital markets": "RBC Capital",
    "deutsche bank": "Deutsche Bank", "db": "Deutsche Bank",
    "td cowen": "TD Cowen", "cowen": "TD Cowen", "cowen & co": "TD Cowen", "td securities": "TD Cowen",
    "keybanc": "KeyBanc", "keybanc capital markets": "KeyBanc", "keybanc capital": "KeyBanc",
    "wells fargo": "Wells Fargo", "wells fargo securities": "Wells Fargo",
    "morgan stanley": "Morgan Stanley", "goldman sachs": "Goldman Sachs", "goldman": "Goldman Sachs",
    "ubs": "UBS", "barclays": "Barclays", "jefferies": "Jefferies", "bernstein": "Bernstein",
    "sanford c bernstein": "Bernstein", "alliancebernstein": "Bernstein",
    "evercore isi": "Evercore ISI", "evercore": "Evercore ISI", "evercore isi group": "Evercore ISI",
    "piper sandler": "Piper Sandler", "piper": "Piper Sandler", "oppenheimer": "Oppenheimer",
    "raymond james": "Raymond James", "mizuho": "Mizuho", "mizuho securities": "Mizuho",
    "credit suisse": "Credit Suisse", "stifel": "Stifel", "stifel nicolaus": "Stifel", "baird": "Baird", "rw baird": "Baird", "robert w baird": "Baird",
    "da davidson": "DA Davidson", "d a davidson": "DA Davidson", "needham": "Needham",
    "cantor fitzgerald": "Cantor Fitzgerald", "btig": "BTIG", "bmo capital": "BMO Capital",
    "bmo capital markets": "BMO Capital", "bmo": "BMO Capital", "hsbc": "HSBC", "macquarie": "Macquarie",
    "wolfe research": "Wolfe Research", "guggenheim": "Guggenheim", "loop capital": "Loop Capital",
    "rosenblatt": "Rosenblatt", "benchmark": "Benchmark", "argus": "Argus", "argus research": "Argus",
    "citizens jmp": "Citizens", "citizens": "Citizens", "jmp securities": "Citizens",
    "seaport global": "Seaport Research", "seaport research partners": "Seaport Research",
    "seaport research": "Seaport Research", "new street research": "New Street Research",
    "scotiabank": "Scotiabank", "bank of nova scotia": "Scotiabank", "susquehanna": "Susquehanna",
    "wedbush": "Wedbush", "hc wainwright": "HC Wainwright", "h c wainwright": "HC Wainwright",
    "william blair": "William Blair", "craig hallum": "Craig-Hallum", "craig-hallum": "Craig-Hallum",
    "northland": "Northland", "northland capital markets": "Northland", "erste group": "Erste Group",
    "morningstar": "Morningstar", "cfra": "CFRA",
}
_SUFFIX = re.compile(r"\b(securities|capital markets|research partners|global research|equity research|"
                     r"research|& co|and co|co|llc|inc|ltd|plc|group|partners|markets|isi)\b\.?")


def norm_firm(name):
    """'BofA Securities' -> 'BofA', 'JP Morgan' -> 'JPMorgan'; unknown names keep their own spelling."""
    raw = (name or "").strip()
    k = re.sub(r"[.,()]", " ", raw.lower()).replace("&", " & ")
    k = re.sub(r"\s+", " ", k).strip()
    if k in ALIASES:
        return ALIASES[k]
    short = re.sub(r"\s+", " ", _SUFFIX.sub(" ", k)).strip()
    if short in ALIASES:
        return ALIASES[short]
    return raw


class Series:
    """Daily closes with 'close on or after date' and 'last close' lookups."""

    def __init__(self, rows):
        rows = sorted((d, float(c)) for d, c in rows if c)
        self.d = [r[0] for r in rows]
        self.c = [r[1] for r in rows]

    def __bool__(self):
        return bool(self.d)

    def at(self, day):
        i = bisect_left(self.d, day)
        return (self.d[i], self.c[i]) if i < len(self.d) else (None, None)

    def before(self, day):
        i = bisect_left(self.d, day)
        return (self.d[i - 1], self.c[i - 1]) if i > 0 else (None, None)

    def last(self):
        return (self.d[-1], self.c[-1]) if self.d else (None, None)


def refresh_bench():
    """Top up SPY closes from Yahoo when reachable; otherwise keep the stored file."""
    data = load_json(BENCH, {"p": []})
    try:
        from yahoo import chart
        bars, _ = chart("SPY", "5y")
        if len(bars) > 1000:
            data = {"t": "SPY", "src": "Yahoo Finance", "p": [[d, round(c, 4)] for d, c in bars]}
            with open(BENCH, "w") as f:
                json.dump(data, f)
    except Exception as ex:  # offline/blocked: the stored series is fine
        print(f"SPY refresh skipped ({ex})")
    return Series(data.get("p", []))


def calls_from_ratings(ratings, prices, bench, today=None):
    """ratings: list of (date, stance) for ONE firm/analyst on ONE stock (any order).
    Returns scored calls: dict(open, close, side, ret, mkt, excess, days, still_open)."""
    today = today or date.today().isoformat()
    out = []
    pos = None  # (side, open_date, open_px, open_bench)

    def close(day):
        nonlocal pos
        side, d0, p0, b0 = pos
        pos = None
        end = min(day, today, (date.fromisoformat(d0) + timedelta(days=HORIZON)).isoformat())
        dd, p1 = prices.before(end) if end < "9999" else prices.last()
        if prices.at(end)[0] == end:
            dd, p1 = prices.at(end)
        if not dd or dd < d0:
            return
        bd, b1 = bench.at(dd) if bench.at(dd)[0] == dd else bench.before(dd)
        if not p1 or not b1 or not bd:
            return
        age = (date.fromisoformat(dd) - date.fromisoformat(d0)).days
        if age < MIN_AGE:
            return
        r = (p1 / p0 - 1) * 100
        m = (b1 / b0 - 1) * 100
        sgn = 1 if side == "bullish" else -1
        ex = sgn * (r - m)
        out.append(dict(open=d0, close=dd, side=side, ret=round(sgn * r, 2), mkt=round(sgn * m, 2),
                        excess=round(max(-CAP, min(CAP, ex)), 2), excess_raw=round(ex, 2), days=age,
                        still_open=(end == today and age < HORIZON)))

    for day, st in sorted(ratings):
        if pos and day >= (date.fromisoformat(pos[1]) + timedelta(days=HORIZON)).isoformat():
            close(day)
        if pos and st != pos[0]:
            close(day)
        if st in ("bullish", "bearish") and not pos:
            d0, p0 = prices.at(day)
            _, b0 = bench.at(d0) if d0 else (None, None)
            if d0 and p0 and b0 and d0 <= today:
                pos = (st, d0, p0, b0)
    if pos:
        close(today)
    return out


def summarise(calls):
    n = len(calls)
    if not n:
        return dict(scored=0, avg_ret=None, avg_raw=None, hit=None, score=None, open_calls=0)
    ex = [c["excess"] for c in calls]
    avg = sum(ex) / n
    return dict(scored=n, avg_ret=round(avg, 1), avg_raw=round(sum(c["ret"] for c in calls) / n, 1),
                hit=round(100 * sum(1 for x in ex if x > 0) / n),
                score=round(avg * n / (n + SHRINK), 2), open_calls=sum(c["still_open"] for c in calls))


_HIST_CACHE = {}


def hist(t):
    if t not in _HIST_CACHE:
        _HIST_CACHE[t] = load_json(os.path.join(HIST, f"{slugify(t)}.json"), {})
    return _HIST_CACHE[t]


def price_series(t, fallback=None):
    h = hist(t)
    s = Series(h.get("p") or [])
    if s or not fallback:
        return s
    return Series(fallback)


def score_all(events, cur_prices, today=None):
    """Returns (analyst_stats by analyst slug, firm list ranked, bench)."""
    bench = refresh_bench()
    if not bench:
        raise SystemExit("No SPY benchmark data")
    by_slug_stock = defaultdict(list)    # (analyst slug, ticker) -> [(date, stance)]
    by_firm_stock = defaultdict(set)     # (firm, ticker) -> {(date, stance)}
    fallback = {}
    for e in events:
        st = stance(e.get("rating_to"))
        if not st:
            continue
        by_slug_stock[(e["analyst_slug"], e["ticker"])].append((e["date"], st))
        by_firm_stock[(norm_firm(e["firm"]), e["ticker"])].add((e["date"], st))
        if e.get("price_at_rating") and (cur_prices.get(e["ticker"]) or {}).get("price"):
            cp = cur_prices[e["ticker"]]
            fallback.setdefault(e["ticker"], set()).update(
                {(e["date"], e["price_at_rating"]), (cp.get("date") or date.today().isoformat(), cp["price"])})
    # Full firm-level history from Yahoo (5 years) for every tracked stock
    if os.path.isdir(HIST):
        for fn in os.listdir(HIST):
            if not fn.endswith(".json") or fn == "consensus.json":
                continue
            h = load_json(os.path.join(HIST, fn), {})
            t = h.get("t")
            if not t or h.get("src") != "Yahoo Finance":
                continue
            for a in h.get("a") or []:
                d, firm, to = a[0], a[1], a[3]
                st = stance(to)
                if firm and st:
                    by_firm_stock[(norm_firm(firm), t)].add((d, st))

    def series(t):
        return price_series(t, sorted(fallback.get(t, [])))

    analysts = defaultdict(list)
    for (slug, t), r in by_slug_stock.items():
        s = series(t)
        if s:
            analysts[slug] += calls_from_ratings(r, s, bench, today)
    firms = defaultdict(lambda: {"calls": [], "stocks": set()})
    for (firm, t), r in by_firm_stock.items():
        s = series(t)
        if not s:
            continue
        c = calls_from_ratings(list(r), s, bench, today)
        if c:
            firms[firm]["calls"] += c
            firms[firm]["stocks"].add(t)
    a_stats = {slug: summarise(c) for slug, c in analysts.items()}
    f_list = []
    for firm, v in firms.items():
        s = summarise(v["calls"])
        s.update(firm=firm, slug=slugify(firm), stocks=len(v["stocks"]),
                 first=min(c["open"] for c in v["calls"]), last=max(c["open"] for c in v["calls"]))
        f_list.append(s)
    f_list.sort(key=lambda f: (f["scored"] >= MIN_CALLS, f["score"] or -1e9), reverse=True)
    return a_stats, f_list, bench


if __name__ == "__main__":
    ev = load_json(os.path.join(DATA, "events.json"), [])
    from build_site import analyst_key
    for e in ev:
        e["analyst_slug"] = analyst_key(e)[0]
    a, f, b = score_all(ev, load_json(os.path.join(DATA, "prices.json"), {}))
    ranked = [x for x in f if x["scored"] >= MIN_CALLS]
    print(f"{len(f)} firms, {len(ranked)} ranked (>= {MIN_CALLS} calls), SPY last {b.last()}")
    for x in ranked[:15]:
        print(f"{x['firm']:<28} calls {x['scored']:>5}  avg vs S&P {x['avg_ret']:>6}%  hit {x['hit']:>3}%  "
              f"raw {x['avg_raw']:>6}%  score {x['score']}")
    print("analysts ranked:", sum(1 for v in a.values() if v["scored"] >= MIN_CALLS), "of", len(a))
