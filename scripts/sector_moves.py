"""Price-based sector move alerts (rules only, no AI).

Checks sector ETFs (and bitcoin) against the previous close. When one moves at least 3% (bitcoin 5%) in a
session, queues one "Sector move" post with the biggest members' moves. Each symbol alerts at most once a
day per direction. It only says WHAT moved; the Claude sector-alert task explains WHY when a cause is known.

Usage: python scripts/sector_moves.py [--dry-run]
"""
import json
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import DATA, load_json  # noqa: E402
from yahoo import quotes  # noqa: E402

DRY = "--dry-run" in sys.argv
SITE = "https://analystledger.com"
STATE = os.path.join(DATA, "sector_moves_state.json")
QUEUE = os.path.join(DATA, "posts_queue.json")

# symbol: (group name, threshold %, members shown, hashtag)
GROUPS = {
    "XLK": ("Technology stocks", 3, ["AAPL", "MSFT", "NVDA", "AVGO"], "#tech"),
    "SMH": ("Chip stocks", 3, ["NVDA", "TSM", "AVGO", "AMD", "MU"], "#semiconductors"),
    "XLF": ("Financial stocks", 3, ["JPM", "BRK-B", "V", "BAC"], "#banks"),
    "KRE": ("Regional bank stocks", 3, ["CFG", "HBAN", "RF", "KEY"], "#banks"),
    "XLV": ("Health-care stocks", 3, ["LLY", "JNJ", "UNH", "ABBV"], "#healthcare"),
    "XBI": ("Biotech stocks", 3, ["VRTX", "GILD", "REGN", "AMGN"], "#biotech"),
    "XLE": ("Energy stocks", 3, ["XOM", "CVX", "COP", "SLB"], "#energy"),
    "XLI": ("Industrial stocks", 3, ["GE", "CAT", "RTX", "UBER"], "#industrials"),
    "XLY": ("Consumer discretionary stocks", 3, ["AMZN", "TSLA", "HD", "MCD"], "#retail"),
    "XLP": ("Consumer staples stocks", 3, ["WMT", "COST", "PG", "KO"], "#consumer"),
    "XLU": ("Utility stocks", 3, ["NEE", "SO", "DUK", "CEG"], "#utilities"),
    "XLB": ("Materials stocks", 3, ["LIN", "SHW", "FCX", "NEM"], "#materials"),
    "XLRE": ("Real-estate stocks", 3, ["PLD", "AMT", "EQIX", "WELL"], "#realestate"),
    "XLC": ("Communication stocks", 3, ["META", "GOOGL", "NFLX", "DIS"], "#media"),
    "GDX": ("Gold miners", 3, ["NEM", "AEM", "B", "WPM"], "#gold"),
    "BTC-USD": ("Bitcoin", 5, ["COIN", "MSTR", "HOOD", "MARA"], "#crypto"),
}


def pct(q):
    v = q.get("regularMarketChangePercent")
    return float(v) if v is not None else None


def main():
    now = datetime.now(timezone.utc)
    today = now.date().isoformat()
    q = quotes(list(GROUPS))
    state = load_json(STATE, {})
    state = {d: v for d, v in state.items() if d >= today}       # keep today's only
    done = state.setdefault(today, [])
    new = []
    for sym, (name, thr, members, tag) in GROUPS.items():
        qq = q.get(sym) or {}
        if sym != "BTC-USD" and qq.get("marketState") not in ("REGULAR", "POST", "POSTPOST"):
            continue                                               # US stock market not open today
        p = pct(qq)
        if p is None or abs(p) < thr:
            continue
        key = f"{sym}:{'up' if p > 0 else 'down'}"
        if key in done:
            continue
        new.append((sym, name, p, members, tag, qq))
        done.append(key)
    if not new:
        print("No sector moves above the thresholds")
        if not DRY:
            json.dump(state, open(STATE, "w"), indent=1)
        return
    mq = quotes(sorted({m for n in new for m in n[3]}))
    queue = load_json(QUEUE, [])
    for sym, name, p, members, tag, qq in new[:2]:                  # at most two posts per run
        btc = sym == "BTC-USD"
        verb = ("rises" if p > 0 else "falls") if btc else ("rise" if p > 0 else "fall")
        since = "since 00:00 UTC" if btc else "vs the previous close"
        ms = sorted(((m, pct(mq.get(m) or {})) for m in members if pct(mq.get(m) or {}) is not None),
                    key=lambda x: -abs(x[1]))[:3]
        cash = "$" + sym.replace("-USD", "") if sym == "BTC-USD" else "$" + sym
        moves = ", ".join(f"${m.replace('-', '.')} {v:+.1f}%" for m, v in ms)
        label = "Bitcoin" if sym == "BTC-USD" else f"{name} ({cash})"
        title = f"{name} {verb} {abs(p):.1f}% today"
        item = {
            "id": f"move-{sym.lower().replace('-usd', '')}-{'up' if p > 0 else 'down'}-{today}",
            "status": "pending", "kicker": "Sector move", "title": title[:45],
            "card_lines": [f"{cash} {p:+.1f}% {since}"[:55]]
                          + [f"${m.replace('-', '.')} {v:+.1f}%" for m, v in ms[:2]],
            "short": (f"Sector move: {label} {p:+.1f}% {since}; {moves}. "
                      f"News and context: {SITE}/news.html {tag} #stocks")[:240],
            "long": (f"Sector move: {label} {'rose' if p > 0 else 'fell'} {abs(p):.1f}% {since.replace('vs', 'against')} "
                     f"as of {now:%H:%M} UTC.\n\n" + "\n".join(f"• ${m.replace('-', '.')} {v:+.1f}%" for m, v in ms)
                     + "\n\nThis is an automatic price alert: it shows what moved, not why. Our news page adds the "
                     f"cause when a reliable source reports one: {SITE}/news.html\n\n{tag} #stocks"),
            "source": "rules",
        }
        if any(x["id"] == item["id"] for x in queue):
            continue
        print(json.dumps(item, indent=1, ensure_ascii=False))
        queue.append(item)
    if not DRY:
        with open(QUEUE, "w") as f:
            json.dump(queue, f, indent=1, ensure_ascii=False)
            f.write("\n")
        json.dump(state, open(STATE, "w"), indent=1)


if __name__ == "__main__":
    main()
