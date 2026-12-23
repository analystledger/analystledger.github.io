"""Build the static website into docs/ (served by GitHub Pages)."""
import json
import os
import shutil
import sys
from collections import Counter, defaultdict
from datetime import date, timedelta
from xml.sax.saxutils import escape

from jinja2 import Environment, FileSystemLoader, select_autoescape

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from articles import load_articles  # noqa: E402
from analyst_scores import MIN_CALLS, norm_firm, score_all  # noqa: E402
import re as _re  # noqa: E402
from ledger_signal import BUFFETT, DEFAULTS, buffett, fundamentals_checks, peg, signal  # noqa: E402
from common import ACTIONS, DATA, DOCS, ROOT, config, load_json, save_json, slugify, stance  # noqa: E402

CFG = config()
env = Environment(loader=FileSystemLoader(os.path.join(ROOT, "templates")),
                  autoescape=select_autoescape(["html", "xml"]))


def money(v):
    return f"${v:,.2f}" if isinstance(v, (int, float)) else "—"


def pct(v):
    return f"{v:+.1f}%" if isinstance(v, (int, float)) else "—"


env.filters.update(money=money, pct=pct, slug=slugify)
env.globals.update(ACTIONS=ACTIONS, CFG=CFG, stance=stance)


def analyst_key(e):
    from analyst_scores import norm_firm
    firm = norm_firm(e["firm"])
    name = e.get("analyst") or ""
    if name:
        return slugify(f"{name}-{firm}"), name
    return slugify(f"{firm}-research"), f"{firm} (research team)"


def directional_return(e, prices):
    s = stance(e.get("rating_to"))
    cur = (prices.get(e["ticker"]) or {}).get("price")
    start = e.get("price_at_rating")
    if s not in ("bullish", "bearish") or not cur or not start:
        return None
    r = (cur / start - 1) * 100
    return round(r if s == "bullish" else -r, 1)


LANGS = CFG.get("languages", [{"code": "en", "label": "EN", "name": "English"}])
TR = load_json(os.path.join(ROOT, "i18n", "translations.json"), {"ui": {}, "js": {}})
MISSING = set()


def make_t(lang):
    def _(text, /, **kw):
        if not isinstance(text, str):
            return ""
        out = text
        if lang != "en":
            out = (TR["ui"].get(text) or {}).get(lang)
            if not out:
                MISSING.add(text)
                out = text
        return out.format(**kw) if kw else out
    return _


def js_dict(lang):
    if lang == "en":
        return {}
    return {k: v[lang] for k, v in TR.get("js", {}).items() if v.get(lang)}


def render(path, template, depth, **ctx):
    """Render one page in every language: English at the site root, others under /<code>/."""
    for L in LANGS:
        lang = L["code"]
        prefix = "" if lang == "en" else lang + "/"
        full = os.path.join(DOCS, prefix + path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        names = ([f"{lang}/{template}"] if lang != "en" else []) + [template]
        html = env.select_template(names).render(
            root="../" * depth, aroot="../" * (depth + (0 if lang == "en" else 1)), page_path=path,
            lang=lang, langs=LANGS, _=make_t(lang),
            js_t=json.dumps(js_dict(lang), ensure_ascii=False).replace("</", "<\\/"), **ctx)
        with open(full, "w", encoding="utf-8") as f:
            f.write(html)


def calendar_weeks(cal, weeks=10):
    """Group upcoming earnings and macro dates by week (Monday start) for calendar.html."""
    from datetime import date as _d, timedelta as _td
    today = _d.today()
    start = today - _td(days=today.weekday())
    out = []
    for i in range(weeks):
        ws, we = start + _td(weeks=i), start + _td(weeks=i, days=6)
        rng = (max(ws, today).isoformat(), we.isoformat())
        macro = [m for m in cal.get("macro", []) if rng[0] <= m["date"] <= rng[1]]
        earn = [e for e in cal.get("earnings", []) if rng[0] <= e["date"] <= rng[1]]
        items = sorted([dict(m, type="macro") for m in macro] + [dict(e, type="earn") for e in earn],
                       key=lambda x: (x["date"], x["type"] != "macro", x.get("ticker", "")))
        out.append({"start": ws.isoformat(), "end": we.isoformat(), "items": items,
                    "risk": any(m["kind"] in ("fomc_decision", "cpi") for m in macro), "n_earn": len(earn)})
    return out


def main():
    events = load_json(os.path.join(DATA, "events.json"), [])
    prices = load_json(os.path.join(DATA, "prices.json"), {})
    meta = load_json(os.path.join(DATA, "last_update.json"), {})
    news = sorted(load_json(os.path.join(DATA, "market_news.json"), []),
                  key=lambda n: n.get("date", ""), reverse=True)[:300]
    events.sort(key=lambda e: (e["date"], e["ticker"]), reverse=True)

    # clean generated folders (keep assets + social images)
    for sub in ["analysts", "stocks", "articles"] + [L["code"] for L in LANGS if L["code"] != "en"]:
        shutil.rmtree(os.path.join(DOCS, sub), ignore_errors=True)

    analysts = defaultdict(lambda: {"events": []})
    stocks = defaultdict(lambda: {"events": []})
    for e in events:
        slug, name = analyst_key(e)
        e["analyst_slug"], e["analyst_display"] = slug, name
        e["ret"] = directional_return(e, prices)
        a = analysts[slug]
        a.update(slug=slug, name=name, firm=norm_firm(e["firm"]))
        a["events"].append(e)
        stocks[e["ticker"]]["events"].append(e)
        if e.get("company"):
            stocks[e["ticker"]]["company"] = e["company"]

    # stocks covered without collected ratings (config "extra_tickers"): firm actions from the history file
    cut12 = (date.today() - timedelta(days=365)).isoformat()
    for t, name in (CFG.get("extra_tickers") or {}).items():
        if t in stocks:
            continue
        h = load_json(os.path.join(DOCS, "data", "hist", t.lower() + ".json"), {}) or {}
        if not h.get("p"):
            continue
        prices.setdefault(t, {"price": h["p"][-1][1], "date": h["p"][-1][0], "source": "history"})
        rows = sorted((a for a in h.get("a", []) if a[0] >= cut12), key=lambda a: a[0], reverse=True)[:60]
        evs = [{"date": a[0], "firm": a[1], "rating_from": a[2] or None, "rating_to": a[3] or None,
                "action": a[4] or "reiterated", "pt_to": a[5], "pt_from": a[6], "ticker": t, "company": name,
                "analyst": None, "analyst_slug": None, "ret": None, "from_history": True,
                "source": "Yahoo Finance"} for a in rows]
        if not evs:
            evs = [{"date": h["p"][-1][0], "firm": "—", "rating_from": None, "rating_to": None, "action": "none",
                    "pt_to": None, "pt_from": None, "ticker": t, "company": name, "analyst": None,
                    "analyst_slug": None, "ret": None, "from_history": True, "placeholder": True}]
        stocks[t] = {"events": evs, "company": name, "extra": True}

    # analyst stats: 12-month calls vs the S&P 500 (see scripts/analyst_scores.py)
    a_scores, firms, _bench = score_all(events, prices)
    for a in analysts.values():
        ev = a["events"]
        c = Counter(x["action"] for x in ev)
        sc = a_scores.get(a["slug"]) or {}
        a.update(n=len(ev), upgrades=c["upgrade"], downgrades=c["downgrade"],
                 stocks=len({x["ticker"] for x in ev}), last=ev[0]["date"], first=ev[-1]["date"],
                 avg_ret=sc.get("avg_ret"), hit=sc.get("hit"), scored=sc.get("scored", 0),
                 score=sc.get("score"), ranked=sc.get("scored", 0) >= MIN_CALLS)

    # stock consensus: latest view from each firm within 12 months
    cutoff = (date.today() - timedelta(days=365)).isoformat()
    for t, s in stocks.items():
        latest = {}
        for e in s["events"]:
            k = slugify(e["firm"])
            if e["date"] >= cutoff and k not in latest:
                latest[k] = e
        views = list(latest.values())
        st = Counter(stance(v.get("rating_to")) for v in views if v.get("rating_to"))
        pts = [v["pt_to"] for v in views if v.get("pt_to")]
        s.update(ticker=t, n=len(s["events"]), last=s["events"][0]["date"],
                 bull=st["bullish"], neutral=st["neutral"], bear=st["bearish"],
                 avg_pt=round(sum(pts) / len(pts), 2) if pts else None,
                 high_pt=max(pts) if pts else None, low_pt=min(pts) if pts else None,
                 price=(prices.get(t) or {}).get("price"), firms=len(views))
        if s["avg_pt"] and s["price"]:
            s["upside"] = round((s["avg_pt"] / s["price"] - 1) * 100, 1)

    a_list = sorted(analysts.values(), key=lambda a: (a["last"], a["n"]), reverse=True)
    s_list = sorted(stocks.values(), key=lambda s: (s["last"], s["n"]), reverse=True)
    week_ago = (date.today() - timedelta(days=7)).isoformat()
    week = [e for e in events if e["date"] >= week_ago]
    ranked = [f for f in firms if f["scored"] >= MIN_CALLS]
    save_json(os.path.join(DOCS, "data", "firm_ranking.json"),
              {"updated": __import__("datetime").date.today().isoformat(), "min_calls": MIN_CALLS,
               "firms": [{k: f.get(k) for k in ("firm", "scored", "avg_ret", "hit", "score")} for f in ranked]})
    # Banks/insurers: cash flow and debt ratios don't apply in the Buffett test
    FIN_TICKERS = {"JPM", "BAC", "WFC", "C", "GS", "MS", "SCHW", "USB", "PNC", "TFC", "COF", "AXP", "BK", "STT",
                   "CB", "TRV", "ALL", "PGR", "AIG", "MET", "PRU", "AFL", "HIG", "BRK.B", "BRK-B", "MMC", "AON", "BLK"}
    FIN_RE = _re.compile(r"\b(Bank|Bancorp|Bancshares|Financial|Insurance|Assurance|Capital One)\b", _re.I)
    # Ledger signal + fundamentals for each stock page (see scripts/ledger_signal.py)
    fund_all = load_json(os.path.join(DATA, "fundamentals.json"), {}) or {}
    firm_scores = {f["firm"]: f["score"] for f in ranked if (f.get("score") or 0) > 0}
    top10 = {f["firm"] for f in ranked[:10]}
    for s in s_list:
        hist = load_json(os.path.join(DOCS, "data", "hist", s["ticker"].lower() + ".json"), {}) or {}
        f = (fund_all.get("stocks") or {}).get(s["ticker"])
        s["signal"] = signal(hist, s["events"], f, firm_scores, top10)
        s["fund"] = f
        s["fund_checks"] = dict(fundamentals_checks(f))
        s["peg"] = peg(f, hist["p"][-1][1] if hist.get("p") else None)
        fin = s["ticker"] in FIN_TICKERS or bool(FIN_RE.search(s.get("company") or ""))
        s["buffett"] = buffett(f, hist["p"][-1][1] if hist.get("p") else None, financial=fin)
    fund_meta = {"updated": fund_all.get("updated"), "defaults": DEFAULTS, "buffett": BUFFETT}
    ranked_analysts = sorted([a for a in a_list if a["ranked"]], key=lambda a: a["score"], reverse=True)

    common = dict(updated=meta.get("updated_utc", ""), total=len(events),
                  n_analysts=len(a_list), n_stocks=len(s_list))
    news_by_ticker = defaultdict(list)
    for n in news:
        for t in n.get("tickers", []):
            news_by_ticker[t].append(n)
    for t, st in stocks.items():
        st["news"] = news_by_ticker.get(t, [])[:5]
    articles = load_articles()
    render("index.html", "index.html", 0, pinned=[a for a in articles if a["pinned"]][:2], latest=events[:150], week=week, top_news=news[:5],
           top_stocks=sorted(s_list, key=lambda s: sum(1 for e in s["events"] if e["date"] >= week_ago),
                             reverse=True)[:10],
           ranked=ranked[:10], **common)
    render("analysts/index.html", "analysts.html", 1, analysts=a_list, firms=ranked,
           ranked_analysts=ranked_analysts, min_calls=MIN_CALLS, **common)
    hist_json = json.dumps({"c": {s["ticker"]: s.get("company", "") for s in s_list}},
                           separators=(",", ":")).replace("</", "<\\/")
    render("stocks/index.html", "stocks.html", 1, stocks=s_list, hist_json=hist_json, first_date=events[-1]["date"] if events else "", **common)
    for a in a_list:
        render(f"analysts/{a['slug']}.html", "analyst.html", 1, a=a, **common)
    for s in s_list:
        render(f"stocks/{slugify(s['ticker'])}.html", "stock.html", 1, s=s, fund_meta=fund_meta, **common)
    planner_data = {s["ticker"]: {"c": s.get("company", ""), "p": s["price"], "t": s["avg_pt"],
                                  "b": s["bull"], "n": s["neutral"], "r": s["bear"],
                                  "u": slugify(s["ticker"])} for s in s_list}
    render("planner.html", "planner.html", 0,
           stocks_json=json.dumps(planner_data, separators=(",", ":")).replace("</", "<\\/"), **common)
    render("start.html", "start.html", 0, **common)
    render("news.html", "news.html", 0, news=news, tracked=set(stocks), **common)
    corr = {c["login"].lower(): c for c in load_json(os.path.join(DATA, "correspondents.json"), [])}
    for a in articles:
        a["bio"] = (corr.get((a.get("author_login") or "").lower()) or {}).get("bio", "")
    investors = load_json(os.path.join(DATA, "investors.json"), [])
    for i in investors:
        i["article"] = next((a for a in articles if a.get("investor", "").lower() == i["name"].lower()), None)
    bv = load_json(os.path.join(DATA, "bank_views.json"), {"targets": [], "notes": []})
    render("wall-street.html", "wall_street.html", 0, bv=bv, **common)
    render("academy.html", "academy.html", 0, **common)
    render("investors.html", "investors.html", 0, investors=investors, articles=articles, **common)
    render("contribute.html", "contribute.html", 0, **common)
    for a in articles:
        render(f"articles/{a['slug']}.html", "article.html", 1, a=a, tracked=set(stocks), **common)
    render("learn.html", "learn.html", 0, **common)
    render("tools.html", "tools.html", 0, **common)
    drivers = load_json(os.path.join(DATA, "drivers.json"), {"stocks": {}, "macro": [], "updated": ""})
    tracked_slugs = {slugify(s["ticker"]) for s in s_list}
    for t, d in drivers.get("stocks", {}).items():
        d["page"] = slugify(t) in tracked_slugs
    render("drivers.html", "drivers.html", 0, drivers=drivers,
           drivers_json=json.dumps(drivers, ensure_ascii=False).replace("</", "<\\/"), **common)
    render("calendar.html", "calendar.html", 0, cal=load_json(os.path.join(DATA, "calendar.json"), {}),
           weeks=calendar_weeks(load_json(os.path.join(DATA, "calendar.json"), {})), tracked=set(stocks), **common)
    render("glossary.html", "glossary.html", 0, G=load_json(os.path.join(DATA, "glossary.json"), {"cats": {}, "terms": []}), **common)
    render("journal.html", "journal.html", 0, **common)
    render("strategies.html", "strategies.html", 0, strategies=load_json(os.path.join(DATA, "strategies.json"), []),
           sb=load_json(os.path.join(DATA, "strategy_backtest.json"), {}), **common)
    render("backtest.html", "backtest.html", 0, bt=load_json(os.path.join(DATA, "sigma_backtest.json"), {}), **common)
    render("about.html", "about.html", 0, **common)
    render("terms.html", "terms.html", 0, **common)
    render("privacy.html", "privacy.html", 0, **common)

    # compact search index for the client-side search box
    save_json(os.path.join(DOCS, "assets", "search.json"),
              [{"t": "a", "n": a["name"], "u": f"analysts/{a['slug']}.html"} for a in a_list] +
              [{"t": "s", "n": f"{s['ticker']} {s.get('company', '')}".strip(),
                "u": f"stocks/{slugify(s['ticker'])}.html"} for s in s_list])

    # sitemap, robots, RSS
    base = CFG["base_url"].rstrip("/") + CFG.get("base_path", "")
    urls = ["", "analysts/", "stocks/", "news.html", "investors.html", "contribute.html", "learn.html", "strategies.html", "tools.html", "drivers.html", "backtest.html", "journal.html", "planner.html", "start.html", "about.html"] + \
           [f"analysts/{a['slug']}.html" for a in a_list] + [f"stocks/{slugify(s['ticker'])}.html" for s in s_list] + \
           [f"articles/{a['slug']}.html" for a in articles] + ["wall-street.html", "academy.html", "glossary.html", "calendar.html"]
    urls = [("" if L["code"] == "en" else L["code"] + "/") + u for L in LANGS for u in urls]
    with open(os.path.join(DOCS, "sitemap.xml"), "w") as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n')
        f.writelines(f"<url><loc>{escape(base + '/' + u)}</loc></url>\n" for u in urls)
        f.write("</urlset>\n")
    with open(os.path.join(DOCS, "robots.txt"), "w") as f:
        f.write(f"User-agent: *\nAllow: /\nSitemap: {base}/sitemap.xml\n")
    items = []
    for e in events[:50]:
        title = f"{e['ticker']}: {e['firm']} — {ACTIONS[e['action']]}"
        if e.get("rating_to"):
            title += f" ({e['rating_to']})"
        if e.get("pt_to"):
            title += f", PT {money(e['pt_to'])}"
        items.append(f"<item><title>{escape(title)}</title><link>{base}/analysts/{e['analyst_slug']}.html</link>"
                     f"<guid isPermaLink=\"false\">{e['id']}</guid><pubDate>{e['date']}</pubDate></item>")
    with open(os.path.join(DOCS, "feed.xml"), "w") as f:
        f.write(f'<?xml version="1.0"?><rss version="2.0"><channel><title>{escape(CFG["site_name"])}</title>'
                f"<link>{base}/</link><description>{escape(CFG['tagline'])}</description>{''.join(items)}</channel></rss>")
    open(os.path.join(DOCS, ".nojekyll"), "w").close()
    print(f"Built site: {len(events)} events, {len(a_list)} analysts, {len(s_list)} stocks, "
          f"{len(LANGS)} languages")
    if MISSING:
        print(f"Missing translations ({len(MISSING)}): " + " | ".join(sorted(str(x) for x in MISSING)[:40]))


if __name__ == "__main__":
    main()
