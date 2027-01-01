"""Backtest: buy last year's best S&P 500 stock (top 1, and top 5 equal-weighted) every January.

Lists of each year's leaders are point-in-time (S&P 500 members during that year, as reported at
the time by S&P Global / Motley Fool / Benzinga / CNBC and others). Returns are total returns from
Yahoo adjusted closes, last close of one year to the last close of the next. Stocks that were bought
out or delisted fall back to a documented manual return, held flat during that year.
Output: data/best_stock_backtest.json
"""
import json
import os
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from history_data import S  # noqa: E402

LEADERS = {  # year -> top 5 S&P 500 stocks of that year, best first
    2014: ["LUV", "EA", "EW", "AGN", "AVGO"],
    2015: ["NFLX", "AMZN", "ATVI", "NVDA", "CVC"],
    2016: ["NVDA", "OKE", "FCX", "NEM", "SE"],
    2017: ["NRG", "ALGN", "VRTX", "WYNN", "BA"],
    2018: ["AMD", "ABMD", "AAP", "TRIP", "FTNT"],
    2019: ["AMD", "LRCX", "KLAC", "TGT", "QRVO"],
    2020: ["TSLA", "ETSY", "CARR", "NVDA", "PYPL"],
    2021: ["DVN", "MRO", "FTNT", "MRNA", "F"],
    2022: ["OXY", "CEG", "HES", "MPC", "XOM"],
    2023: ["NVDA", "META", "RCL", "BLDR", "UBER"],
    2024: ["PLTR", "VST", "NVDA", "UAL", "GEV"],
    2025: ["SNDK", "WDC", "MU", "STX", "HOOD"],
    2026: ["MRNA", "OKTA", "DELL", "SNDK", "PANW"],
}
# Total return in the FOLLOWING year when Yahoo has no data (bought out / delisted), with the reason
MANUAL = {
    ("AGN", 2015): (0.149, "Allergan was bought by Actavis in March 2015: $129.22 cash + 0.3683 Actavis shares, valued at Actavis' end-2015 price"),
    ("EA", 2015): (0.461, "Electronic Arts 2015: $47.02 to $68.72 (no dividend); EA has since been taken private"),
    ("QRVO", 2020): (0.431, "Qorvo 2020: $116.23 to $166.27 (no dividend); Qorvo has since merged with Skyworks"),
    ("ATVI", 2016): (-0.061, "Activision Blizzard 2016: $38.71 to $36.11 plus $0.26 dividend"),
    ("CVC", 2016): (0.101, "Cablevision was bought by Altice for $34.90 cash in June 2016 (from $31.90), plus dividends; cash held to year end"),
    ("SE", 2017): (-0.017, "Spectra Energy merged into Enbridge in February 2017 at 0.984 Enbridge shares; Enbridge end-2017 price plus dividends"),
    ("ABMD", 2019): (-0.475, "Abiomed 2019: $325.04 to $170.59"),
    ("MRO", 2022): (0.668, "Marathon Oil 2022: $16.42 to $27.07 plus dividends"),
    ("HES", 2023): (0.029, "Hess 2023: $141.82 to $144.16 plus dividends"),
}
START, END = 2015, 2026  # holding years


def adj_series(t):
    p1 = int(datetime(2014, 12, 1, tzinfo=timezone.utc).timestamp())
    p2 = int(datetime(2027, 1, 2, tzinfo=timezone.utc).timestamp())
    for attempt in range(3):
        try:
            r = S.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{t}",
                      params={"period1": p1, "period2": p2, "interval": "1d", "events": "div,split"}, timeout=25)
            if r.status_code == 404:
                return {}
            r.raise_for_status()
            res = r.json()["chart"]["result"][0]
            adj = res["indicators"]["adjclose"][0]["adjclose"]
            out = {datetime.fromtimestamp(ts, timezone.utc).date().isoformat(): float(a)
                   for ts, a in zip(res.get("timestamp") or [], adj) if a}
            if len(out) < 100 and attempt < 2:
                print("short series, retrying", t, len(out))
                time.sleep(3)
                continue
            return out
        except Exception as e:  # noqa: BLE001
            print("retry", t, e)
            time.sleep(2)
    return {}


def main():
    tickers = sorted({t for v in LEADERS.values() for t in v} | {"SPY"})
    data = {}
    for t in tickers:
        data[t] = adj_series(t)
        time.sleep(0.7)
    for t in tickers:
        print(t, len(data[t]), "days")
    spy = data["SPY"]
    days = sorted(d for d in spy if d >= "2014-12-31")

    def last_close(series, year):
        ds = [d for d in series if d <= f"{year}-12-31"]
        return series[max(ds)] if ds else None

    def year_path(t, year):
        """(daily value path relative to start of year, total return, source note)."""
        s = data.get(t) or {}
        a = last_close(s, year - 1)
        b = last_close(s, year)
        ydays = [d for d in days if d.startswith(str(year))]
        first = min((d for d in s if d.startswith(str(year))), default=None)
        if a and b and first and first <= f"{year}-01-10" and max(d for d in s if d.startswith(str(year))) >= f"{year}-12-20":
            path, lastv = [], 1.0
            for d in ydays:
                if d in s:
                    lastv = s[d] / a
                path.append(lastv)
            return path, b / a - 1, "yahoo"
        if (t, year) in MANUAL:
            r, note = MANUAL[(t, year)]
            return [1.0] * (len(ydays) - 1) + [1 + r], r, "manual: " + note
        raise SystemExit(f"no data for {t} in {year}")

    out = {"updated": datetime.now(timezone.utc).date().isoformat(), "leaders": LEADERS, "years": [], "notes": []}
    eq1, eq5, eqs = 10000.0, 10000.0, 10000.0
    curve = []  # (date, top1, top5, spy)
    for y in range(START, END + 1):
        picks = LEADERS[y - 1]
        p1, r1, src1 = year_path(picks[0], y)
        paths5 = [year_path(t, y) for t in picks]
        ps, rs, _ = year_path("SPY", y)
        ydays = [d for d in days if d.startswith(str(y))]
        for i, d in enumerate(ydays):
            v5 = sum(p[0][i] for p in paths5) / 5
            curve.append((d, round(eq1 * p1[i], 2), round(eq5 * v5, 2), round(eqs * ps[i], 2)))
        r5 = sum(p[1] for p in paths5) / 5
        eq1 *= 1 + r1
        eq5 *= 1 + r5
        eqs *= 1 + rs
        out["years"].append({"year": y, "pick": picks[0], "top1_return": round(r1, 4), "picks5": picks,
                             "returns5": {t: round(p[1], 4) for t, p in zip(picks, paths5)},
                             "top5_return": round(r5, 4), "spy_return": round(rs, 4),
                             "top1_value": round(eq1, 2), "top5_value": round(eq5, 2), "spy_value": round(eqs, 2)})
        for t, p in zip(picks, paths5):
            if p[2] != "yahoo":
                out["notes"].append(f"{t} {y}: {p[2]}")

    def max_dd(idx):
        peak, worst, wd = 0, 0, None
        for row in curve:
            v = row[idx]
            peak = max(peak, v)
            dd = v / peak - 1
            if dd < worst:
                worst, wd = dd, row[0]
        return round(worst, 4), wd

    out["max_drawdown"] = {"top1": max_dd(1), "top5": max_dd(2), "spy": max_dd(3)}
    # Top 1 with its three best years replaced by the S&P 500's return that year
    best3 = sorted(out["years"], key=lambda r: r["top1_return"], reverse=True)[:3]
    v = 10000.0
    for r in out["years"]:
        v *= 1 + (r["spy_return"] if r in best3 else r["top1_return"])
    out["top1_without_best3"] = {"value": round(v, 2), "replaced": [(r["year"], r["pick"]) for r in best3]}
    out["losing_years"] = {"top1": sum(r["top1_return"] < 0 for r in out["years"]),
                           "top5": sum(r["top5_return"] < 0 for r in out["years"]),
                           "top1_behind_spy": sum(r["top1_return"] < r["spy_return"] for r in out["years"]),
                           "top5_behind_spy": sum(r["top5_return"] < r["spy_return"] for r in out["years"])}
    out["curve_monthly"] = [c for i, c in enumerate(curve) if i == len(curve) - 1 or curve[i + 1][0][:7] != c[0][:7]]
    out["next_picks"] = {"year": END + 1, "top1": LEADERS[END][0], "top5": LEADERS[END]}
    os.makedirs("data", exist_ok=True)
    with open("data/best_stock_backtest.json", "w") as f:
        json.dump(out, f, indent=1)
    print(json.dumps({k: out[k] for k in ("max_drawdown", "top1_without_best3", "losing_years")}, indent=1))
    for r in out["years"]:
        print(r["year"], r["pick"], r["top1_return"], r["top5_return"], r["spy_return"], r["top1_value"], r["top5_value"], r["spy_value"])
    print("\n".join(out["notes"]))


if __name__ == "__main__":
    main()
