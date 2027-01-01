"""Carousel: 'Buy last year's best S&P 500 stock every January' — the honest version.

Usage: python scripts/best_stock_story.py [--out docs/social/best-stock]
Reads data/best_stock_backtest.json (from best_stock_backtest.py) and draws 6 portrait slides.
"""
import json
import math
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
from cards import BLUE, GREEN, MUTED, RED, WHITE, font  # noqa: E402
from hold_story import H, W, base, footer, para, save  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AMBER = "#f5b942"
NAMES = {"LUV": "Southwest", "NFLX": "Netflix", "NVDA": "Nvidia", "NRG": "NRG Energy", "AMD": "AMD",
         "TSLA": "Tesla", "DVN": "Devon Energy", "OXY": "Occidental", "PLTR": "Palantir", "SNDK": "Sandisk",
         "MRNA": "Moderna", "OKTA": "Okta", "DELL": "Dell", "PANW": "Palo Alto Networks"}


def money(v):
    if v >= 1e6:
        return f"${v / 1e6:.2f}M"
    if v >= 1e3:
        return f"${v / 1e3:,.0f}K"
    return f"${v:,.0f}"


def lines_chart(d, curve, box):
    x0, y0, x1, y1 = box
    allv = [v for row in curve for v in row[1:]]
    lo, hi = math.log(min(allv)), math.log(max(allv))

    def pt(i, v):
        return (x0 + (x1 - x0) * i / (len(curve) - 1), y1 - (y1 - y0) * (math.log(v) - lo) / (hi - lo))
    for val in (1e4, 1e5, 1e6, 1e7):
        if min(allv) <= val <= max(allv) * 1.01:
            yy = pt(0, val)[1]
            d.line([x0, yy, x1, yy], fill="#22345a", width=2)
            d.text((x0 + 4, yy - 34), {1e4: "$10K", 1e5: "$100K", 1e6: "$1M", 1e7: "$10M"}[val], font=font(24), fill=MUTED)
    for idx, col, w in ((3, "#8fa3c7", 4), (2, AMBER, 5), (1, GREEN, 6)):
        d.line([pt(i, r[idx]) for i, r in enumerate(curve)], fill=col, width=w, joint="curve")
    d.text((x0, y1 + 12), curve[0][0][:4], font=font(26), fill=MUTED)
    d.text((x1, y1 + 12), curve[-1][0][:4], font=font(26), fill=MUTED, anchor="ra")


def legend(d, y, r):
    for col, label in ((GREEN, f"Top 1 stock: {money(r['top1_value'])}"),
                       (AMBER, f"Top 5 stocks: {money(r['top5_value'])}"),
                       ("#8fa3c7", f"S&P 500: {money(r['spy_value'])}")):
        d.rectangle([70, y + 10, 100, y + 34], fill=col)
        d.text((118, y), label, font=font(34, True), fill=WHITE)
        y += 52
    return y


def build(b, out_dir):
    T, yrs, last = 6, b["years"], b["years"][-1]
    curve = [[b["curve_monthly"][0][0]] + [10000, 10000, 10000]] + b["curve_monthly"]
    paths = []

    img, d = base("The viral chart, checked", 1, T)
    y = para(d, 250, "Buy last year's best S&P 500 stock every January since 2015", 54, WHITE, True)
    y = para(d, y + 6, f"$10K → {money(last['top1_value'])}", 64, GREEN, True)
    y = para(d, y + 10, "We re-ran it with our own data. The number holds up. What it leaves out matters more.", 36)
    lines_chart(d, curve, (70, y + 40, W - 70, H - 430))
    legend(d, H - 380, last)
    footer(d, "Swipe for the part the chart skips  →")
    paths.append(os.path.join(out_dir, "1.png")); save(img, paths[-1])

    img, d = base("Year by year", 2, T)
    d.text((70, 250), "Bought", font=font(28, True), fill=MUTED)
    d.text((560, 250), "Return", font=font(28, True), fill=MUTED)
    d.text((W - 70, 250), "S&P 500", font=font(28, True), fill=MUTED, anchor="ra")
    y = 300
    for r in yrs:
        col = RED if r["top1_return"] < 0 else (AMBER if r["top1_return"] < r["spy_return"] else GREEN)
        d.text((70, y), f"{r['year']}  {NAMES.get(r['pick'], r['pick'])}", font=font(38, True), fill=WHITE)
        d.text((560, y), f"{r['top1_return']:+.0%}", font=font(38, True), fill=col)
        d.text((W - 70, y), f"{r['spy_return']:+.0%}", font=font(34), fill="#8fa3c7", anchor="ra")
        y += 62
    para(d, y + 24, f"Lost money in {b['losing_years']['top1']} year; trailed the S&P 500 in {b['losing_years']['top1_behind_spy']}.", 34)
    footer(d)
    paths.append(os.path.join(out_dir, "2.png")); save(img, paths[-1])

    dd = b["max_drawdown"]["top1"][0]
    peak = max(r[1] for r in b["curve_monthly"])
    img, d = base("The ride", 3, T, RED)
    d.text((70, 260), f"{dd:.0%}", font=font(150, True), fill=RED)
    y = para(d, 440, "The biggest fall from a high, in 2026 alone.", 44, WHITE, True)
    y = para(d, y + 20, f"The portfolio reached about {money(peak)} in mid-2026 holding one stock, Sandisk, then gave most of it back and ended the year at {money(last['top1_value'])}.", 38)
    y = para(d, y + 30, f"The S&P 500's worst fall over the whole period was {b['max_drawdown']['spy'][0]:.0%} (March 2020).", 38)
    para(d, y + 30, "Few people hold one stock through a 75% drop on paper, especially after years of gains.", 38, "#7cb0ff", True)
    footer(d)
    paths.append(os.path.join(out_dir, "3.png")); save(img, paths[-1])

    wb = b["top1_without_best3"]
    img, d = base("Three years did most of the work", 4, T)
    y = 260
    for yr, t in sorted(wb["replaced"]):
        r = next(x for x in yrs if x["year"] == yr)
        d.text((70, y), f"{yr}  {NAMES.get(t, t)}", font=font(46, True), fill=WHITE)
        d.text((W - 70, y), f"{r['top1_return']:+.0%}", font=font(46, True), fill=GREEN, anchor="ra")
        y += 76
    y = para(d, y + 30, f"Swap just those three years for the S&P 500 and $10K ends at {money(wb['value'])} instead of {money(last['top1_value'])}.", 42, WHITE, True)
    para(d, y + 30, "Still far ahead of the index, which is why the idea is tempting. But the headline number depends on a handful of picks landing at the right time.", 36)
    footer(d)
    paths.append(os.path.join(out_dir, "4.png")); save(img, paths[-1])

    img, d = base("Spread it over five stocks", 5, T, AMBER)
    y = para(d, 260, "Same rule, but buy the top 5 of last year in equal amounts:", 42, WHITE, True)
    stats = [(money(last["top5_value"]), "from $10K (S&P 500: " + money(last["spy_value"]) + ")"),
             (f"{b['max_drawdown']['top5'][0]:.0%}", "worst fall from a high"),
             (str(b["losing_years"]["top5"]), "losing years out of 12"),
             (str(b["losing_years"]["top5_behind_spy"]), "years behind the S&P 500")]
    y += 30
    for big, small in stats:
        d.text((70, y), big, font=font(58, True), fill=AMBER)
        d.text((420, y + 18), small, font=font(32), fill="#dbe4f3")
        y += 100
    para(d, y + 20, "Less spectacular, still far ahead of the index, and no losing year. Diversifying cost most of the jackpot but cut the risk of one bad pick.", 36)
    footer(d)
    paths.append(os.path.join(out_dir, "5.png")); save(img, paths[-1])

    nxt = b["next_picks"]
    img, d = base(f"The rule's picks for {nxt['year']}", 6, T)
    y = para(d, 260, f"Top 1: {NAMES.get(nxt['top1'])}", 58, GREEN, True)
    y = para(d, y + 4, "Up about 765% in 2026, mostly in one day after a cancer vaccine trial.", 36)
    y = para(d, y + 24, "Top 5: " + ", ".join(NAMES.get(t, t) for t in nxt["top5"]), 40, AMBER, True)
    y = para(d, y + 24, "A jump driven by one trial result is a different kind of winner from the chip and AI names of recent years. Nothing here says it will repeat.", 36)
    para(d, H - 360, "Total returns with dividends, Yahoo Finance adjusted closes, last close of each year. Leaders are S&P 500 members that year, as reported at the time. Nine bought-out or delisted stocks use published prices. Taxes and fees excluded. Past results do not predict future ones.", 24, MUTED, gap=6)
    footer(d, "Full method: analystledger.com")
    paths.append(os.path.join(out_dir, "6.png")); save(img, paths[-1])

    caption = (f"\"Buy last year's best S&P 500 stock every January\" turned $10K into {money(last['top1_value'])} since 2015. "
               f"We checked it: true, but it meant a {dd:.0%} fall in 2026 alone, and three picks did most of the work. "
               f"The top-5 version made {money(last['top5_value'])} with no losing year; the S&P 500 made {money(last['spy_value'])}. "
               "Hypothetical backtest. Not investment advice.\n\n#stocks #investing #SP500 #backtest")
    with open(os.path.join(out_dir, "story.json"), "w") as f:
        json.dump({"caption": caption, "slides": [os.path.relpath(p, ROOT) for p in paths]}, f, indent=1)
    return paths, caption


if __name__ == "__main__":
    out = sys.argv[sys.argv.index("--out") + 1] if "--out" in sys.argv else os.path.join(ROOT, "docs", "social", "best-stock")
    with open(os.path.join(ROOT, "data", "best_stock_backtest.json")) as f:
        b = json.load(f)
    ps, cap = build(b, out)
    print("\n".join(ps)); print(cap)
