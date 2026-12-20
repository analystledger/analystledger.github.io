"""Ledger signal: a calculated, rules-based reading for each stock (not an opinion).

Four parts, each worth +1, 0 or -1:
  1. Top-ranked firms: the latest 12-month view of every leaderboard firm with a
     positive score, weighted by that score. Net view > +0.33 -> +1, < -0.33 -> -1.
     Needs at least 2 such firms, else 0.
  2. Trend: last close above its 50-day average -> +1, below -> -1.
  3. Fundamentals: default checklist (see DEFAULTS), share of available checks
     passed - 80%+ -> +1, 20% or less -> -1, else 0; fewer than 3 checks -> 0.
  4. Recent downgrade: a top-10 firm downgraded it in the last 30 days -> -1.
Total >= 2 -> Positive, <= -2 -> Negative, otherwise Neutral.
"""
import datetime as dt

from analyst_scores import norm_firm
from common import stance

DEFAULTS = {"rev_g": 0.0, "eps_g": 0.0, "margin": 0.0, "de": 1.5, "ocf": True}


def fundamentals_checks(f, th=DEFAULTS):
    """List of (key, passed or None when no data)."""
    if not f:
        return []
    out = [("rev_g", None if f.get("rev_g") is None else f["rev_g"] > th["rev_g"]),
           ("eps_g", None if f.get("eps_g") is None else f["eps_g"] > th["eps_g"]),
           ("margin", None if f.get("margin") is None else f["margin"] > th["margin"]),
           ("ocf", None if f.get("ocf") is None else f["ocf"] > 0)]
    if f.get("equity") is not None and f["equity"] <= 0:
        out.append(("de", False))
    else:
        out.append(("de", None if f.get("de") is None else f["de"] <= th["de"]))
    return out


def fundamentals_score(f):
    checks = [p for _, p in fundamentals_checks(f) if p is not None]
    if len(checks) < 3:
        return None, len(checks)
    return sum(checks), len(checks)


def trend(closes):
    if len(closes) < 50:
        return None
    avg = sum(c for _, c in closes[-50:]) / 50
    return {"close": closes[-1][1], "avg50": round(avg, 2), "above": closes[-1][1] > avg,
            "pct": round((closes[-1][1] / avg - 1) * 100, 1)}


def top_views(actions, site_events, firm_scores, today):
    """actions: hist 'a' rows [date, firm, from, to, action, ...]; site_events: this site's events."""
    cut = (today - dt.timedelta(days=365)).isoformat()
    rows = [(a[0], norm_firm(a[1]), a[3], a[4]) for a in actions if a[3]]
    rows += [(e["date"], norm_firm(e["firm"]), e.get("rating_to"), e.get("action")) for e in site_events
             if e.get("rating_to")]
    latest = {}
    for d, firm, to, _ in sorted(rows):
        if d >= cut and firm in firm_scores:
            latest[firm] = (d, to)
    w = sum(firm_scores[f] for f in latest)
    net = sum(firm_scores[f] * {"bullish": 1, "bearish": -1}.get(stance(r), 0) for f, (_, r) in latest.items())
    views = sorted(([f, r, d] for f, (d, r) in latest.items()), key=lambda x: -firm_scores[x[0]])
    return {"n": len(latest), "net": round(net / w, 2) if w else None, "views": views}


def recent_downgrades(actions, site_events, top10, today, days=30):
    cut = (today - dt.timedelta(days=days)).isoformat()
    out = set()
    for a in actions:
        f = norm_firm(a[1])
        if a[0] >= cut and f in top10 and (a[4] == "downgrade" or
                                            (stance(a[2]) == "bullish" and a[3] and stance(a[3]) != "bullish")):
            out.add((a[0], f, a[2], a[3]))
    for e in site_events:
        f = norm_firm(e["firm"])
        if e["date"] >= cut and f in top10 and e.get("action") == "downgrade":
            out.add((e["date"], f, e.get("rating_from"), e.get("rating_to")))
    return sorted(out, reverse=True)


def signal(hist, site_events, fund, firm_scores, top10, today=None):
    today = today or dt.date.today()
    acts = hist.get("a", []) if hist else []
    tv = top_views(acts, site_events, firm_scores, today)
    tr = trend(hist.get("p", []) if hist else [])
    fs, fn = fundamentals_score(fund)
    downs = recent_downgrades(acts, site_events, top10, today)
    p_firms = 0 if tv["n"] < 2 or tv["net"] is None else (1 if tv["net"] > 0.33 else -1 if tv["net"] < -0.33 else 0)
    p_trend = 0 if tr is None else (1 if tr["above"] else -1)
    p_fund = 0 if fs is None else (1 if fs / fn >= 0.8 else -1 if fs / fn <= 0.2 else 0)
    p_down = -1 if downs else 0
    total = p_firms + p_trend + p_fund + p_down
    label = "Positive" if total >= 2 else "Negative" if total <= -2 else "Neutral"
    return {"label": label, "total": total, "parts": {"firms": p_firms, "trend": p_trend, "fund": p_fund, "down": p_down},
            "firms": tv, "trend": tr, "fund_score": fs, "fund_n": fn, "downgrades": downs[:5]}


def peg(f, close):
    """Trailing PEG = (price / trailing EPS) / trailing EPS growth %. Shown for information only;
    it is NOT part of the Ledger signal (it flatters cyclical stocks at peak earnings)."""
    if not f or close is None:
        return None
    e, p, g = f.get("eps_ttm"), f.get("eps_ttm_prev"), f.get("eps_ttm_g")
    if e is None or p is None:
        return None
    out = {"eps": e, "eps_prev": p, "g": g, "basis": f.get("eps_basis"), "pe": None, "peg": None, "why": None}
    if e <= 0:
        out["why"] = "loss"
        return out
    pe = close / e
    if not 1 <= pe <= 1000:
        out["why"] = "pe"
        return out
    out["pe"] = round(pe, 1)
    if p <= 0 or g is None or g <= 0:
        out["why"] = "nogrowth"
        return out
    out["peg"] = round(pe / g, 2)
    return out
