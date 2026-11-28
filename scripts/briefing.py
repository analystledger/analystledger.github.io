"""Weekly email briefing: builds the Saturday newsletter from the site's data and saves it in Kit as a DRAFT.

Nothing is ever sent from here. The broadcast is created with send_at = null (a draft); the owner reviews
it in Kit and presses Send. Without KIT_API_KEY the script only writes the preview file.

Usage: python scripts/briefing.py [--date YYYY-MM-DD] [--dry-run]
"""
import html
import json
import os
import sys
import urllib.request
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(__file__))
from articles import load_articles  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
OUT = os.path.join(ROOT, "build", "briefing")
CFG = json.load(open(os.path.join(ROOT, "config.json"), encoding="utf-8"))
SITE = CFG["base_url"].rstrip("/")
UTM = "utm_source=kit&utm_medium=email&utm_campaign=weekly-briefing"

INK, MUTED, LINE, GREEN, RED, ACCENT = "#1a2233", "#5b6678", "#e3e7ee", "#1a7f4b", "#b4232a", "#2456c8"


def load(name, default):
    try:
        with open(os.path.join(DATA, name), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def esc(s):
    return html.escape(str(s or ""), quote=True)


def link(path):
    return f"{SITE}/{path.lstrip('/')}{'&' if '?' in path else '?'}{UTM}"


def money(v):
    return f"${v:,.2f}".replace(".00", "") if isinstance(v, (int, float)) else ""


def pt_change(e):
    a, b = e.get("pt_from"), e.get("pt_to")
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and a > 0:
        return (b - a) / a * 100
    return None


def stock_link(e):
    t = esc(e["ticker"])
    name = f" ({esc(e['company'])})" if e.get("company") else ""
    return f'<a href="{link("stocks/" + e["ticker"].lower() + ".html")}" style="color:{ACCENT};font-weight:600;text-decoration:none">{t}</a>{name}'


def line_for(e):
    firm = esc(e.get("firm") or "An analyst")
    rating = ""
    if e.get("rating_from") and e.get("rating_to") and e["rating_from"] != e["rating_to"]:
        rating = f"{esc(e['rating_from'])} → {esc(e['rating_to'])}"
    elif e.get("rating_to"):
        rating = esc(e["rating_to"])
    pt = ""
    if e.get("pt_to"):
        pt = f"target {money(e['pt_from']) + ' → ' if e.get('pt_from') else ''}{money(e['pt_to'])}"
        ch = pt_change(e)
        if ch is not None:
            pt += f" ({ch:+.0f}%)"
    bits = " · ".join(x for x in (rating, pt) if x)
    return f"{stock_link(e)}: {firm}{' · ' + bits if bits else ''}"


def uniq(items, n):
    """First n events, one per ticker, so one heavily covered stock does not fill a whole list."""
    seen, out = set(), []
    for e in items:
        if e["ticker"] not in seen:
            seen.add(e["ticker"]); out.append(e)
        if len(out) == n:
            break
    return out


def section(title, items, color=INK):
    if not items:
        return ""
    lis = "".join(f'<li style="margin:0 0 8px">{i}</li>' for i in items)
    return (f'<h2 style="font-size:17px;color:{color};margin:28px 0 10px;border-bottom:1px solid {LINE};padding-bottom:6px">{esc(title)}</h2>'
            f'<ul style="padding-left:18px;margin:0;line-height:1.5">{lis}</ul>')


def build(end):
    start = end - timedelta(days=7)
    events = [e for e in load("events.json", []) if start.isoformat() < e.get("date", "") <= end.isoformat()]
    ups = [e for e in events if e["action"] == "upgrade"]
    downs = [e for e in events if e["action"] == "downgrade"]
    inits = [e for e in events if e["action"] == "initiate"]
    moves = [e for e in events if pt_change(e) is not None]
    raises = sorted([e for e in moves if pt_change(e) > 0], key=lambda e: -pt_change(e))
    cuts = sorted([e for e in moves if pt_change(e) < 0], key=pt_change)
    cover = {}
    for e in events:
        cover[e["ticker"]] = cover.get(e["ticker"], 0) + 1
    hot = sorted(cover.items(), key=lambda x: (-x[1], x[0]))[:5]

    news = [n for n in load("market_news.json", []) if n.get("date", "")[:10] > start.isoformat()]
    news.sort(key=lambda n: ({"high": 0, "medium": 1}.get(n.get("impact"), 2), n.get("date", "")), reverse=False)
    news = news[:3]

    bv = load("bank_views.json", {})
    targets = [t for t in bv.get("targets", []) if isinstance(t.get("target"), (int, float))]
    arts = [a for a in load_articles() if start.isoformat() < str(a.get("date", "")) <= end.isoformat()]

    first, last = start + timedelta(days=1), end
    span = f"{first:%-d %b} – {last:%-d %b %Y}"
    subject = f"Analyst Ledger weekly: {len(ups)} upgrades, {len(downs)} downgrades ({first:%-d}–{last:%-d %b})"
    if not events:
        subject = f"Analyst Ledger weekly briefing ({first:%-d}–{last:%-d %b})"

    lead = (f"This week we tracked <b>{len(events)}</b> analyst calls on US stocks: "
            f'<b style="color:{GREEN}">{len(ups)} upgrades</b>, <b style="color:{RED}">{len(downs)} downgrades</b>, '
            f"{len(inits)} new coverage starts and {len(moves)} price-target changes.")
    if hot:
        lead += " The most-discussed stocks were " + ", ".join(
            f'<a href="{link("stocks/" + t.lower() + ".html")}" style="color:{ACCENT};text-decoration:none">{esc(t)}</a> ({n})' for t, n in hot) + "."

    body = [f'<p style="color:{MUTED};margin:0 0 6px;font-size:13px">Week of {esc(span)}</p>',
            f'<h1 style="font-size:22px;margin:0 0 14px;color:{INK}">What Wall Street changed this week</h1>',
            f'<p style="line-height:1.6;margin:0">{lead}</p>']
    body.append(section("Upgrades worth knowing", [line_for(e) for e in uniq(ups, 5)], GREEN))
    body.append(section("Downgrades worth knowing", [line_for(e) for e in uniq(downs, 5)], RED))
    body.append(section("Biggest price-target raises", [line_for(e) for e in uniq(raises, 3)]))
    body.append(section("Biggest price-target cuts", [line_for(e) for e in uniq(cuts, 3)]))
    body.append(section("Market news that moved the calls", [
        f'<b>{esc(n["headline"])}</b><br><span style="color:{MUTED}">{esc(n.get("why") or n.get("summary", ""))}</span>' for n in news]))
    if targets:
        lo, hi = min(t["target"] for t in targets), max(t["target"] for t in targets)
        hz = targets[0].get("horizon", "").replace("-", " ")
        body.append(section("The big banks' S&P 500 view", [
            f"{len(targets)} banks currently target <b>{lo:,.0f} to {hi:,.0f}</b> for the S&P 500 ({esc(hz)}). "
            f'<a href="{link("wall-street.html")}" style="color:{ACCENT}">See every bank\'s call</a>.']))
    body.append(section("New on the site", [
        f'<a href="{link("articles/" + a["slug"] + ".html")}" style="color:{ACCENT};font-weight:600;text-decoration:none">{esc(a["title"])}</a>'
        + (f'<br><span style="color:{MUTED}">{esc(a.get("summary", ""))}</span>' if a.get("summary") else "") for a in arts[:3]]))
    body.append(
        f'<p style="margin:30px 0 0;text-align:center"><a href="{link("")}" style="background:{ACCENT};color:#fff;padding:12px 22px;'
        f'border-radius:6px;text-decoration:none;font-weight:600;display:inline-block">See every call and each analyst\'s track record</a></p>')
    body.append(
        f'<p style="color:{MUTED};font-size:12px;line-height:1.5;margin:28px 0 0">Analyst Ledger is a free, automated record of publicly '
        f"reported analyst rating changes. It is educational and is not investment advice; do your own research before you invest. "
        f"Ratings and targets are as reported by the press and data providers and may contain errors.</p>")
    content = (f'<div style="font-family:Arial,Helvetica,sans-serif;font-size:15px;color:{INK};max-width:600px;margin:0 auto">'
               + "".join(body) + "</div>")
    preview = (f"{len(ups)} upgrades, {len(downs)} downgrades, {len(moves)} target changes"
               + (f"; most covered: {', '.join(t for t, _ in hot[:3])}" if hot else ""))
    return {"subject": subject, "preview": preview, "content": content, "events": len(events), "end": end.isoformat()}


def save_draft(b, key):
    payload = {"subject": b["subject"], "preview_text": b["preview"], "content": b["content"],
               "description": f"Weekly briefing {b['end']} (auto-draft)", "public": False, "send_at": None}
    req = urllib.request.Request("https://api.kit.com/v4/broadcasts", data=json.dumps(payload).encode(), method="POST",
                                 headers={"X-Kit-Api-Key": key, "Content-Type": "application/json", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        res = json.load(r)
    return (res.get("broadcast") or res).get("id")


def main():
    args = sys.argv[1:]
    end = date.fromisoformat(args[args.index("--date") + 1]) if "--date" in args else date.today()
    b = build(end)
    os.makedirs(OUT, exist_ok=True)
    path = os.path.join(OUT, f"briefing-{b['end']}.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
                f"<title>{esc(b['subject'])}</title></head><body style=\"margin:0;padding:24px;background:#f4f6f9\">"
                f"<div style=\"background:#fff;padding:28px;max-width:640px;margin:0 auto;border-radius:8px\">{b['content']}</div></body></html>")
    print(f"Subject: {b['subject']}\nPreview: {b['preview']}\nEvents: {b['events']}\nSaved preview: {path}")
    key = os.environ.get("KIT_API_KEY", "").strip()
    if "--dry-run" in args:
        return
    if not key:
        print("KIT_API_KEY not set: preview only, no Kit draft created.")
        return
    if b["events"] == 0:
        print("No analyst calls this week: no draft created.")
        return
    print(f"Kit draft broadcast created: id {save_draft(b, key)} (not sent; review and send in Kit)")


if __name__ == "__main__":
    main()
