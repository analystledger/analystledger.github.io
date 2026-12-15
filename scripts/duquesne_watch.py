"""Druckenmiller (Duquesne Family Office) new-filing alert, from the SEC's free JSON feed (no AI).

Checks https://data.sec.gov/submissions/CIK0001536411.json, finds filings not seen before (13F-HR,
13D/13G, Forms 3/4/5), works out what changed for a new 13F against the previous one, and sends a private
message: to the owner's Telegram chat (secret TELEGRAM_OWNER_CHAT_ID + TELEGRAM_BOT_TOKEN) or, if that is
not set, as a GitHub issue in this repository (GitHub then emails the repository's watchers).
State (filings already seen + the last 13F holdings) lives in data/duquesne_state.json; all of it is public
SEC data. The first run only records what exists and sends nothing.

Usage: python scripts/duquesne_watch.py [--dry-run]
"""
import json
import os
import sys
import xml.etree.ElementTree as ET

import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE = os.path.join(ROOT, "data", "duquesne_state.json")
CIK = "1536411"
UA = {"User-Agent": "Analyst Ledger research bot contact@analystledger.com"}   # SEC asks for a contact
FORMS = ("13F-HR", "13F-HR/A", "SC 13D", "SC 13D/A", "SC 13G", "SC 13G/A", "SCHEDULE 13D", "SCHEDULE 13D/A",
         "SCHEDULE 13G", "SCHEDULE 13G/A", "3", "4", "5")
DRY = "--dry-run" in sys.argv


def get(url):
    r = requests.get(url, headers=UA, timeout=30)
    r.raise_for_status()
    return r


def filings():
    rec = get(f"https://data.sec.gov/submissions/CIK{CIK.zfill(10)}.json").json()["filings"]["recent"]
    return [dict(acc=a, form=f, date=d, doc=p) for a, f, d, p in
            zip(rec["accessionNumber"], rec["form"], rec["filingDate"], rec["primaryDocument"]) if f in FORMS]


def folder(acc):
    return f"https://www.sec.gov/Archives/edgar/data/{CIK}/{acc.replace('-', '')}/"


def holdings(acc):
    """{issuer (+ PUT/CALL): value in $} from a 13F information table."""
    items = get(folder(acc) + "index.json").json()["directory"]["item"]
    xmls = [i["name"] for i in items if i["name"].lower().endswith(".xml") and "primary_doc" not in i["name"].lower()]
    if not xmls:
        return {}
    root = ET.fromstring(get(folder(acc) + xmls[0]).content)
    out = {}
    for it in root.iter():
        if not it.tag.endswith("infoTable"):
            continue
        f = {c.tag.split("}")[-1]: (c.text or "").strip() for c in it}
        name = f.get("nameOfIssuer", "?").title()
        if f.get("putCall"):
            name += f" ({f['putCall'].upper()})"
        out[name] = out.get(name, 0) + float((f.get("value") or "0").replace(",", ""))
    if 0 < sum(out.values()) < 1e8:        # some filers still report in $ thousands (13F minimum is $100M)
        out = {k: v * 1000 for k, v in out.items()}
    return out


def describe_13f(new, old):
    total = sum(new.values())
    top = sorted(new.items(), key=lambda x: -x[1])[:5]
    lines = [f"Total about ${total / 1e9:.2f}B across {len(new)} holdings.",
             "Top 5: " + "; ".join(f"{n} {100 * v / total:.1f}%" for n, v in top)]
    if old:
        added = sorted([n for n in new if n not in old], key=lambda n: -new[n])
        exited = sorted([n for n in old if n not in new], key=lambda n: -old[n])
        change = sorted([(n, new[n] - old[n]) for n in new if n in old], key=lambda x: x[1])
        if added:
            lines.append("New positions: " + ", ".join(added[:8]) + (" and more" if len(added) > 8 else ""))
        if exited:
            lines.append("Exited: " + ", ".join(exited[:8]) + (" and more" if len(exited) > 8 else ""))
        ups = [f"{n} (+${d / 1e6:,.0f}M)" for n, d in change[::-1][:3] if d > 0]
        downs = [f"{n} (-${-d / 1e6:,.0f}M)" for n, d in change[:3] if d < 0]
        if ups:
            lines.append("Biggest increases by value: " + ", ".join(ups))
        if downs:
            lines.append("Biggest cuts by value: " + ", ".join(downs))
    lines.append("Note: 13F data is up to 45 days old, shows long US positions only (no shorts, bonds or "
                 "currencies), and value changes include price moves, not only buying and selling.")
    return "\n".join(lines)


def notify(title, body):
    print(f"--- {title}\n{body}")
    if DRY:
        return
    tok, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_OWNER_CHAT_ID")
    if tok and chat:
        r = requests.post(f"https://api.telegram.org/bot{tok}/sendMessage", timeout=30,
                          data={"chat_id": chat, "text": f"{title}\n\n{body}", "disable_web_page_preview": "true"})
        if r.ok:
            return
        print("Telegram failed:", r.status_code, r.text[:200])
    repo, gh = os.environ.get("GITHUB_REPOSITORY"), os.environ.get("GITHUB_TOKEN")
    if repo and gh:
        r = requests.post(f"https://api.github.com/repos/{repo}/issues", timeout=30,
                          headers={"Authorization": f"Bearer {gh}", "Accept": "application/vnd.github+json"},
                          json={"title": title, "body": body, "labels": ["filing-alert"]})
        print("GitHub issue:", r.status_code)


def main():
    state = json.load(open(STATE)) if os.path.exists(STATE) else None
    fl = filings()
    if state is None:                                  # first run: remember everything, alert nothing
        last13 = next((f for f in fl if f["form"].startswith("13F-HR")), None)
        state = {"seen": [f["acc"] for f in fl], "last_13f": last13 and {
            "acc": last13["acc"], "date": last13["date"], "holdings": holdings(last13["acc"])}}
        print(f"First run: recorded {len(fl)} filings; last 13F {last13 and last13['date']}")
    else:
        new = [f for f in fl if f["acc"] not in state["seen"]]
        for f in sorted(new, key=lambda f: f["date"]):
            link = folder(f["acc"])
            if f["form"].startswith("13F-HR"):
                h = holdings(f["acc"])
                old = (state.get("last_13f") or {}).get("holdings") or {}
                notify(f"Druckenmiller's new 13F is out (filed {f['date']})",
                       describe_13f(h, old) + f"\n\nFiling: {link}")
                if f["form"] == "13F-HR":
                    state["last_13f"] = {"acc": f["acc"], "date": f["date"], "holdings": h}
            else:
                notify(f"Duquesne (Druckenmiller) filed a Form {f['form']} on {f['date']}",
                       f"A {f['form']} filing reports a change in a stake (13D/13G: above 5% of a company; "
                       f"Forms 3/4/5: insider holdings).\n\nFiling: {link}")
            state["seen"].append(f["acc"])
        if not new:
            print("No new Duquesne filings")
    if not DRY:
        with open(STATE, "w") as fh:
            json.dump(state, fh, indent=1)
            fh.write("\n")


if __name__ == "__main__":
    main()
