"""Weekly "Options watch" post, built by rules from public data (no AI).

For next week's earnings (data/calendar.json), takes the larger companies, prices the at-the-money straddle
for the first expiry after the report (implied move = (call mid + put mid) / share price) and compares it
with the stock's average move on its last earnings reports (Finnhub earnings dates + Yahoo closes).
Appends one pending item to data/posts_queue.json; the Saturday workflow publishes it.

Usage: python scripts/options_watch.py [--dry-run] [--from YYYY-MM-DD]   (--from: test another week)
"""
import json
import os
import sys
import time
import urllib.parse
from datetime import date, datetime, timedelta, timezone

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import DATA, load_json  # noqa: E402
from yahoo import chart, options, quotes  # noqa: E402

DRY = "--dry-run" in sys.argv
SITE = "https://analystledger.com"
MIN_CAP = 20e9          # only companies worth at least $20 billion
MAX_NAMES = 25          # price at most this many chains per run
QUEUE = os.path.join(DATA, "posts_queue.json")


def next_week(today):
    monday = today + timedelta(days=7 - today.weekday())
    return monday, monday + timedelta(days=4)


def mid(o):
    b, a = o.get("bid") or 0, o.get("ask") or 0
    if b > 0 and a > 0 and a >= b:
        return (a + b) / 2
    return o.get("lastPrice") or 0


def implied_move(t, report_day, hour):
    """(implied move as a fraction, expiry date) for the first expiry that includes the reaction."""
    first_trade = report_day + timedelta(days=0 if hour == "bmo" else 1)
    chain = options(t)
    if not chain:
        return None, None
    exp = [e for e in chain.get("expirationDates", [])
           if datetime.fromtimestamp(e, timezone.utc).date() >= first_trade]
    if not exp:
        return None, None
    chain = options(t, exp[0])
    price = chain["quote"].get("regularMarketPrice")
    opt = chain["options"][0] if chain.get("options") else None
    if not price or not opt:
        return None, None
    calls = {c["strike"]: c for c in opt["calls"]}
    puts = {p["strike"]: p for p in opt["puts"]}
    common = sorted(set(calls) & set(puts), key=lambda k: abs(k - price))
    if not common:
        return None, None
    k = common[0]
    straddle = mid(calls[k]) + mid(puts[k])
    if straddle <= 0:
        return None, None
    return straddle / price, datetime.fromtimestamp(exp[0], timezone.utc).date()


def past_moves_nasdaq(t):
    """Report dates from Nasdaq's earnings-surprise table (last 4 quarters, no key needed). The time of day is
    not given, so the reaction is the larger of the report-day and next-day moves."""
    try:
        r = requests.get(f"https://api.nasdaq.com/api/company/{t}/earnings-surprise", timeout=20,
                         headers={"User-Agent": "Mozilla/5.0 (analystledger options watch)", "Accept": "application/json"})
        rows = (((r.json().get("data") or {}).get("earningsSurpriseTable") or {}).get("rows")) or []
    except (requests.RequestException, ValueError) as ex:
        print(f"{t}: Nasdaq history failed ({ex})")
        return None
    dates = []
    for x in rows:
        try:
            dates.append(datetime.strptime(x.get("dateReported", ""), "%m/%d/%Y").date().isoformat())
        except ValueError:
            pass
    if len(dates) < 3:
        print(f"{t}: Nasdaq gave {len(dates)} report dates")
        return None
    bars, _ = chart(t, "2y")
    days = [d for d, _ in bars]
    closes = dict(bars)
    moves = []
    for d in dates:
        if d not in closes:
            continue
        i = days.index(d)
        cand = []
        if i > 0:
            cand.append(abs(closes[d] / closes[days[i - 1]] - 1))
        if i + 1 < len(days):
            cand.append(abs(closes[days[i + 1]] / closes[d] - 1))
        if cand:
            moves.append(max(cand))
    return sum(moves) / len(moves) if len(moves) >= 3 else None


def past_moves(t, key):
    """Average absolute one-day move on the last (up to) 8 earnings reports."""
    if not key:
        return past_moves_nasdaq(t)
    frm = (date.today() - timedelta(days=760)).isoformat()
    url = "https://finnhub.io/api/v1/calendar/earnings?" + urllib.parse.urlencode(
        {"from": frm, "to": (date.today() - timedelta(days=1)).isoformat(), "symbol": t, "token": key})
    try:
        rows = requests.get(url, timeout=20).json().get("earningsCalendar") or []
    except (requests.RequestException, ValueError) as ex:
        print(f"{t}: Finnhub history failed ({ex})")
        return None
    if not rows:
        print(f"{t}: Finnhub returned no past earnings dates")
        return past_moves_nasdaq(t)
    bars, _ = chart(t, "3y")
    days = [d for d, _ in bars]
    closes = dict(bars)
    moves = []
    for r in sorted(rows, key=lambda r: r["date"], reverse=True)[:8]:
        d = r["date"]
        if d not in closes:
            continue
        i = days.index(d)
        if r.get("hour") == "bmo" and i > 0:
            moves.append(abs(closes[d] / closes[days[i - 1]] - 1))
        elif i + 1 < len(days):
            moves.append(abs(closes[days[i + 1]] / closes[d] - 1))
    return sum(moves) / len(moves) if len(moves) >= 3 else past_moves_nasdaq(t)


def main():
    today = date.today()
    mon, fri = next_week(today)
    if "--from" in sys.argv:
        mon = date.fromisoformat(sys.argv[sys.argv.index("--from") + 1])
        fri = mon + timedelta(days=4)
    cal = load_json(os.path.join(DATA, "calendar.json"), {})
    upcoming = [e for e in cal.get("earnings", []) if max(mon, today).isoformat() <= e["date"] <= fri.isoformat()]
    q = quotes([e["ticker"] for e in upcoming]) if upcoming else {}
    big = []
    for cap_floor in (MIN_CAP, 5e9):                    # quiet weeks: allow mid-sized companies
        big = []
        for e in upcoming:
            qq = q.get(e["ticker"].replace(".", "-")) or {}
            if (qq.get("marketCap") or 0) >= cap_floor and qq.get("quoteType") == "EQUITY":
                big.append((qq["marketCap"], e, qq))
        if len(big) >= 3:
            break
    if len(big) < 3:
        print(f"Only {len(big)} companies worth $5B+ report {mon}..{fri}; no options watch this week")
        return
    big.sort(key=lambda x: -x[0])
    key = os.environ.get("FINNHUB_API_KEY", "")
    rows = []
    for cap, e, qq in big[:MAX_NAMES]:
        t = e["ticker"]
        try:
            im, exp = implied_move(t, date.fromisoformat(e["date"]), e.get("hour", ""))
        except Exception as ex:  # one bad chain should not stop the post
            print(f"{t}: chain failed ({ex})")
            continue
        if not im:
            print(f"{t}: no usable option prices")
            continue
        try:
            avg = past_moves(t, key)
        except Exception:
            avg = None
        rows.append(dict(t=t, name=qq.get("shortName", t), day=date.fromisoformat(e["date"]), hour=e.get("hour", ""),
                         im=im, avg=avg, exp=exp, cap=cap))
        print(f"{t}: implied {im:.1%}, average {avg:.1%}" if avg else f"{t}: implied {im:.1%}, no history")
        time.sleep(0.5)
    if len(rows) < 3:
        print(f"Only {len(rows)} names with usable option prices; no options watch this week")
        return

    # Lead with the widest premium to history (ratio), then the largest implied moves.
    with_hist = sorted([r for r in rows if r["avg"]], key=lambda r: -r["im"] / r["avg"])
    top = with_hist[:3]
    if len(top) < 3:
        top += sorted([r for r in rows if r not in top], key=lambda r: -r["im"])[:3 - len(top)]
    rest = sorted([r for r in rows if r not in top], key=lambda r: -r["cap"])[:3]

    def when(r):
        return f"{r['day']:%a %b} {r['day'].day}" + {"bmo": " before the open", "amc": " after the close"}.get(r["hour"], "")

    def card(r):
        base = f"${r['t']}: ~{r['im'] * 100:.1f}% implied"
        return (base + f" vs ~{r['avg'] * 100:.1f}% avg" if r["avg"] else base) + f"; {r['day']:%b} {r['day'].day}"

    def bullet(r):
        s = f"• ${r['t']} ({r['name']}) reports {when(r)}. Options imply a move near ±{r['im'] * 100:.1f}%"
        if r["avg"]:
            cmp = "above" if r["im"] > r["avg"] * 1.05 else "below" if r["im"] < r["avg"] * 0.95 else "in line with"
            s += f", {cmp} its ~{r['avg'] * 100:.1f}% average move on recent reports"
        return s + "."

    title = "Options price " + ("big moves" if any(r["avg"] and r["im"] > r["avg"] * 1.2 for r in top) else "next week's movers") \
        + " for " + ", ".join(f"${r['t']}" for r in top)
    title = title if len(title) <= 50 else f"Options watch: {', '.join('$' + r['t'] for r in top)}"
    short = "Options watch: " + ", ".join(
        f"${r['t']} ~{r['im'] * 100:.1f}%" + (f" vs ~{r['avg'] * 100:.1f}% avg" if r["avg"] else "") + f" ({r['day']:%b} {r['day'].day})"
        for r in top) + f". {SITE} #options #stocks"
    if len(short) > 240:
        short = "Options watch: " + ", ".join(f"${r['t']} ~{r['im'] * 100:.0f}%" for r in top) + f" implied next week. {SITE} #options #stocks"
    long = ("Weekly options watch: the at-the-money straddle shows how big a move the options market is pricing "
            "for each company's earnings next week.\n\n" + "\n\n".join(bullet(r) for r in top))
    if rest:
        long += "\n\nAlso on deck: " + ", ".join(f"${r['t']} (±{r['im'] * 100:.1f}%)" for r in rest) + "."
    long += (f"\n\nImplied moves are as of {today:%b} {today.day} and change with option prices. Averages are the "
             f"stock's typical one-day move after its recent reports.\n\nTrack every rating change free at {SITE}\n\nEducational only — not investment advice.\n#options #stocks")
    item = {"id": f"options-{today.isoformat()}", "status": "pending", "kicker": "Weekly options watch", "title": title,
            "card_lines": [card(r)[:60] for r in top], "short": short, "long": long, "source": "rules"}
    print(json.dumps(item, indent=1, ensure_ascii=False))
    if DRY:
        return
    q = load_json(QUEUE, [])
    if any(x["id"] == item["id"] for x in q):
        sys.exit(f"{item['id']} is already in the queue")
    q.append(item)
    with open(QUEUE, "w") as f:
        json.dump(q, f, indent=1, ensure_ascii=False)
        f.write("\n")


if __name__ == "__main__":
    main()
