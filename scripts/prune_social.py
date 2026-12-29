"""Delete social-media images more than KEEP_DAYS old from docs/social.

Posted images stay on the social networks; the website does not need them.
docs/social/.seen.json records the date each file was first seen. Files not yet
in it get a date from their name (YYYY-MM-DD), from data/events.json for
alert-<id> images, or today. Run before each publish of the site branch.
"""
import json
import os
import re
import sys
from datetime import date, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOCIAL = os.path.join(ROOT, "docs", "social")
SEEN = os.path.join(SOCIAL, ".seen.json")
KEEP_DAYS = 30
DATE_RE = re.compile(r"(20\d\d-\d\d-\d\d)")


def guess(rel, events):
    m = DATE_RE.search(rel)
    if m:
        return m.group(1)
    base = os.path.basename(rel)
    if base.startswith("alert-"):
        eid = os.path.splitext(base)[0][6:]
        if eid in events:
            return events[eid]
    return date.today().isoformat()


def main():
    if not os.path.isdir(SOCIAL):
        return
    try:
        seen = json.load(open(SEEN))
    except (OSError, ValueError):
        seen = {}
    try:
        events = {e.get("id"): e.get("date") for e in json.load(open(os.path.join(ROOT, "data", "events.json")))
                  if e.get("id") and e.get("date")}
    except (OSError, ValueError):
        events = {}
    cutoff = (date.today() - timedelta(days=KEEP_DAYS)).isoformat()
    present, removed = set(), 0
    for dirpath, _, files in os.walk(SOCIAL):
        for f in files:
            full = os.path.join(dirpath, f)
            rel = os.path.relpath(full, SOCIAL).replace(os.sep, "/")
            if rel == ".seen.json":
                continue
            first = seen.get(rel) or guess(rel, events)
            if first < cutoff:
                os.remove(full)
                removed += 1
                seen.pop(rel, None)
                continue
            seen[rel] = first
            present.add(rel)
    seen = {k: v for k, v in seen.items() if k in present}
    for dirpath, dirs, files in os.walk(SOCIAL, topdown=False):
        if dirpath != SOCIAL and not os.listdir(dirpath):
            os.rmdir(dirpath)
    with open(SEEN, "w") as fh:
        json.dump(dict(sorted(seen.items())), fh, indent=1)
        fh.write("\n")
    print(f"Social images: kept {len(present)}, deleted {removed} older than {KEEP_DAYS} days")


if __name__ == "__main__":
    sys.exit(main())
