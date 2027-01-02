"""Print recent Mastodon mentions for the Analyst Ledger account (read-only).
Direct (private) messages are only counted, never printed, because Actions logs are public."""
import html
import os
import re

import requests

inst = os.environ["MASTODON_INSTANCE"].rstrip("/")
h = {"Authorization": f"Bearer {os.environ['MASTODON_TOKEN']}"}
r = requests.get(f"{inst}/api/v1/notifications", headers=h, params={"limit": 30, "types[]": ["mention"]}, timeout=20)
print("status", r.status_code)
if r.status_code != 200:
    print(r.text[:300])
    raise SystemExit(0)
private = 0
for n in r.json():
    s = n.get("status") or {}
    if s.get("visibility") == "direct":
        private += 1
        continue
    text = html.unescape(re.sub(r"<[^>]+>", " ", s.get("content", ""))).strip()
    print("---", n["created_at"], "@" + n["account"]["acct"], s.get("url"))
    print("    in reply to:", s.get("in_reply_to_id"))
    print("   ", re.sub(r"\s+", " ", text)[:600])
print("direct messages (not shown):", private)
