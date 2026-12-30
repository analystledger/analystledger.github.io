"""Latest 13F holdings for the investors on investors.html, straight from SEC EDGAR (no key needed).

For each investor in data/investors.json (field "cik"): find the two newest 13F-HR filings, read their
information tables, and store the total value, the top holdings with weights and the main changes
(new positions, exits, biggest adds and cuts) in data/investor_filings.json.
A filing already stored is not downloaded again, so daily runs cost one small request per investor.
Usage: python scripts/investors_data.py [--force]
"""
import json
import os
import sys
import time
import xml.etree.ElementTree as ET
from datetime import date, timedelta

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import DATA, load_json  # noqa: E402

OUT = os.path.join(DATA, "investor_filings.json")
UA = {"User-Agent": "Analyst Ledger research bot contact@analystledger.com", "Accept-Encoding": "gzip, deflate"}
FORCE = "--force" in sys.argv
VERSION = 2  # bump to re-read stored filings after a parsing change


def log(m):
    print(f"[13F] {m}", file=sys.stderr)


def get(url, as_json=True):
    for attempt in range(3):
        try:
            r = requests.get(url, headers=UA, timeout=30)
            if r.status_code == 200:
                return r.json() if as_json else r.content
            log(f"{url} -> HTTP {r.status_code}")
        except (requests.RequestException, ValueError) as ex:
            log(f"{url} -> {ex}")
        time.sleep(1.5 * (attempt + 1))
    return None


def filings_13f(cik):
    sub = get(f"https://data.sec.gov/submissions/CIK{int(cik):010d}.json")
    if not sub:
        return []
    r = sub.get("filings", {}).get("recent", {})
    out = []
    for form, acc, filed, period in zip(r.get("form", []), r.get("accessionNumber", []),
                                        r.get("filingDate", []), r.get("reportDate", [])):
        if form.startswith("13F-HR"):
            out.append({"acc": acc, "filed": filed, "period": period})
    # newest period first; for duplicates keep the latest filing of that period
    best = {}
    for f in out:
        if f["period"] not in best or f["filed"] > best[f["period"]]["filed"]:
            best[f["period"]] = f
    return sorted(best.values(), key=lambda f: f["period"], reverse=True)


def info_table(cik, acc):
    folder = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-', '')}"
    idx = get(folder + "/index.json")
    if not idx:
        return None
    names = [i["name"] for i in idx.get("directory", {}).get("item", [])]
    xmls = [n for n in names if n.lower().endswith(".xml") and n.lower() != "primary_doc.xml"]
    xmls.sort(key=lambda n: ("info" not in n.lower(), n))
    for n in xmls:
        raw = get(f"{folder}/{n}", as_json=False)
        if not raw:
            continue
        try:
            root = ET.fromstring(raw)
        except ET.ParseError:
            continue
        rows = {}
        for it in root.iter():
            if not it.tag.endswith("infoTable"):
                continue
            f = {c.tag.split("}")[-1]: c for c in it.iter()}
            if f.get("putCall") is not None and (f["putCall"].text or "").strip():
                continue  # skip option positions; holdings only
            cusip = (f.get("cusip").text or "").strip() if f.get("cusip") is not None else ""
            name = (f.get("nameOfIssuer").text or "").strip() if f.get("nameOfIssuer") is not None else cusip
            try:
                val = float(f["value"].text)
                sh = float(f["sshPrnamt"].text) if f.get("sshPrnamt") is not None else 0.0
            except (KeyError, TypeError, ValueError):
                continue
            key = name.upper()  # merge share classes (e.g. Alphabet A and C) under one name
            r = rows.setdefault(key, {"name": name.title(), "cusip": cusip, "value": 0.0, "shares": 0.0})
            r["value"] += val
            r["shares"] += sh
        if rows:
            # 13F values are in dollars since 2023; a few filers still send thousands. Any 13F filer
            # holds at least $100M, so a smaller total means the figures are in thousands.
            if sum(r["value"] for r in rows.values()) < 1e8:
                for r in rows.values():
                    r["value"] *= 1000
            return rows
    return None


def summarize(cur, prev):
    total = sum(r["value"] for r in cur.values()) or 1
    top = sorted(cur.values(), key=lambda r: r["value"], reverse=True)
    out = {"total": round(total), "count": len(cur), "top": [], "new": [], "sold": [], "added": [], "cut": []}
    for r in top[:8]:
        p = (prev or {}).get(r["name"].upper())
        chg = None if prev is None else ("new" if not p else round(100 * (r["shares"] / p["shares"] - 1), 1) if p["shares"] else None)
        out["top"].append({"name": r["name"], "weight": round(100 * r["value"] / total, 1), "value": round(r["value"]), "change": chg})
    if prev is not None:
        new = [r for k, r in cur.items() if k not in prev]
        sold = [r for k, r in prev.items() if k not in cur]
        both = [(r, prev[k]) for k, r in cur.items() if k in prev and prev[k]["shares"]]
        out["new"] = [r["name"] for r in sorted(new, key=lambda r: r["value"], reverse=True)[:5]]
        out["sold"] = [r["name"] for r in sorted(sold, key=lambda r: r["value"], reverse=True)[:5]]
        adds = [(r, r["shares"] / p["shares"] - 1) for r, p in both if r["shares"] > p["shares"] * 1.1]
        cuts = [(r, r["shares"] / p["shares"] - 1) for r, p in both if r["shares"] < p["shares"] * 0.9]
        out["added"] = [{"name": r["name"], "pct": round(100 * c)} for r, c in sorted(adds, key=lambda x: x[0]["value"], reverse=True)[:5]]
        out["cut"] = [{"name": r["name"], "pct": round(100 * c)} for r, c in sorted(cuts, key=lambda x: x[0]["value"], reverse=True)[:5]]
    return out


def next_due(period):
    """13F for the quarter after `period` is due 45 days after that quarter ends."""
    d = date.fromisoformat(period)
    m = d.month + 3
    y = d.year + (m - 1) // 12
    m = (m - 1) % 12 + 1
    end = date(y, m, [31, 29 if y % 4 == 0 else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m - 1])
    return (end + timedelta(days=45)).isoformat()


def main():
    investors = load_json(os.path.join(DATA, "investors.json"), [])
    db = load_json(OUT, {})
    changed = False
    for inv in investors:
        slug, cik = inv["slug"], inv.get("cik")
        if not cik:
            continue
        fl = filings_13f(cik)
        time.sleep(0.3)
        if not fl:
            log(f"{slug}: no 13F-HR found")
            continue
        latest = fl[0]
        log(f"{slug}: 13F filings found " + ", ".join(f"{f['period']}({f['filed']})" for f in fl[:4]))
        old = db.get(slug, {})
        if old.get("acc") == latest["acc"] and old.get("v") == VERSION and not FORCE:
            continue
        cur = info_table(cik, latest["acc"])
        prev = info_table(cik, fl[1]["acc"]) if len(fl) > 1 else None
        if not cur:
            log(f"{slug}: could not read information table for {latest['acc']}")
            continue
        db[slug] = {"v": VERSION, "acc": latest["acc"], "period": latest["period"], "filed": latest["filed"],
                    "prev_period": fl[1]["period"] if len(fl) > 1 else None,
                    "next_due": next_due(latest["period"]), **summarize(cur, prev)}
        changed = True
        log(f"{slug}: {latest['period']} filed {latest['filed']}, {len(cur)} holdings")
        time.sleep(0.5)
    if changed or not os.path.exists(OUT):
        db["updated"] = date.today().isoformat()
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump(db, f, indent=1, ensure_ascii=False)
    log("done")


if __name__ == "__main__":
    main()
