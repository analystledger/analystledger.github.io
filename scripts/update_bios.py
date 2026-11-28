"""Show or update the social profile bios so they point to the free weekly email.

  python scripts/update_bios.py show    # print the current bios, change nothing
  python scripts/update_bios.py apply   # set the new bio where the platform's API allows it

Platforms whose API cannot change a bio (Instagram, TikTok) are skipped; set those by hand.
Each platform is independent: a failure on one is reported and the others still run.
"""
import os
import sys

import requests

sys.path.insert(0, os.path.dirname(__file__))
from post_social import GRAPH, page_token  # noqa: E402

LINK = "https://analystledger.com/#newsletter"
BIO = ("Every Wall Street analyst upgrade and downgrade, dated, with each analyst's track record. "
       f"Free weekly email: {LINK.replace('https://', '')} · Not investment advice.")
BIO_SHORT = f"Wall Street analyst upgrades & downgrades with track records. Free weekly email: {LINK.replace('https://', '')}"  # X: 160 chars
ENV = os.environ.get
NL = "analystledger.com/#newsletter"
# Per-platform bios, keeping each account's existing style (previous versions are printed by "show").
BIOS = {
    "bluesky": ("📊 Every Wall Street analyst upgrade, downgrade & price-target change, dated, with each analyst's track record.\n"
                f"📬 Free weekly email: {NL}\n👉 analystledger.com\n🤖 Automated. Not investment advice."),
    "telegram": ("📊 Every Wall Street analyst upgrade, downgrade and price-target change, dated, with track records. "
                 f"📬 Free weekly email: {NL} 👉 Full histories free at analystledger.com — automated, not investment advice."),
    "facebook": ("Every Wall Street analyst upgrade, downgrade and price-target change, dated, with each analyst's track record. "
                 f"Free weekly email: {NL}. Full histories free at analystledger.com — automated, not investment advice."),
}


def bluesky(apply):
    base = "https://bsky.social/xrpc"
    s = requests.post(f"{base}/com.atproto.server.createSession", timeout=30,
                      json={"identifier": ENV("BSKY_HANDLE"), "password": ENV("BSKY_APP_PASSWORD")})
    s.raise_for_status()
    s = s.json()
    h = {"Authorization": f"Bearer {s['accessJwt']}"}
    r = requests.get(f"{base}/com.atproto.repo.getRecord", headers=h, timeout=30,
                     params={"repo": s["did"], "collection": "app.bsky.actor.profile", "rkey": "self"})
    rec = r.json().get("value", {"$type": "app.bsky.actor.profile"}) if r.ok else {"$type": "app.bsky.actor.profile"}
    old = rec.get("description", "")
    if apply:
        rec["description"] = BIOS["bluesky"]
        w = requests.post(f"{base}/com.atproto.repo.putRecord", headers=h, timeout=30,  # keeps avatar, banner and name
                          json={"repo": s["did"], "collection": "app.bsky.actor.profile", "rkey": "self", "record": rec})
        w.raise_for_status()
    return old


def mastodon(apply):
    inst, h = ENV("MASTODON_INSTANCE").rstrip("/"), {"Authorization": f"Bearer {ENV('MASTODON_TOKEN')}"}
    me = requests.get(f"{inst}/api/v1/accounts/verify_credentials", headers=h, timeout=30)
    me.raise_for_status()
    me = me.json()
    old = me.get("source", {}).get("note", "")
    if apply:
        fields = [f for f in me.get("source", {}).get("fields", []) if f.get("name") != "Weekly email"][:3]
        data = {"note": BIO}
        for i, f in enumerate(fields + [{"name": "Weekly email", "value": LINK}]):
            data[f"fields_attributes[{i}][name]"] = f["name"]
            data[f"fields_attributes[{i}][value]"] = f["value"]
        w = requests.patch(f"{inst}/api/v1/accounts/update_credentials", headers=h, data=data, timeout=30)
        w.raise_for_status()
    return old


def telegram(apply):
    tok, chat = ENV("TELEGRAM_BOT_TOKEN"), ENV("TELEGRAM_CHAT_ID")
    r = requests.get(f"https://api.telegram.org/bot{tok}/getChat", params={"chat_id": chat}, timeout=30)
    r.raise_for_status()
    old = r.json()["result"].get("description", "")
    if apply:
        w = requests.post(f"https://api.telegram.org/bot{tok}/setChatDescription", timeout=30,
                          data={"chat_id": chat, "description": BIOS["telegram"]})
        if not w.ok and "not modified" not in w.text:
            w.raise_for_status()
    return old


def facebook(apply):
    pid, tok = ENV("FB_PAGE_ID"), page_token()
    r = requests.get(f"{GRAPH}/{pid}", params={"fields": "about,website", "access_token": tok}, timeout=30)
    r.raise_for_status()
    old = r.json().get("about", "")
    if apply:
        w = requests.post(f"{GRAPH}/{pid}", data={"about": BIOS["facebook"], "access_token": tok}, timeout=30)
        if not w.ok:
            raise RuntimeError(w.text[:300])
    return old


def x(apply):
    from requests_oauthlib import OAuth1
    auth = OAuth1(ENV("X_API_KEY"), ENV("X_API_SECRET"), ENV("X_ACCESS_TOKEN"), ENV("X_ACCESS_SECRET"))
    if apply:
        w = requests.post("https://api.twitter.com/1.1/account/update_profile.json", auth=auth, timeout=30,
                          data={"description": BIO_SHORT[:160], "url": "https://analystledger.com"})
        if not w.ok:
            raise RuntimeError(f"HTTP {w.status_code}: {w.text[:200]}")
        return "(previous bio not readable)"
    return "(X bio is not readable on this API plan)"


def main():
    mode = (sys.argv[1:] or ["show"])[0]
    apply = mode == "apply"
    for k, v in BIOS.items():
        print(f"{k} bio ({len(v)} chars): {v!r}")
    print(f"generic bio ({len(BIO)} chars): {BIO}\nX bio ({len(BIO_SHORT)} chars): {BIO_SHORT}\n")
    for name, fn, need in [("Bluesky", bluesky, "BSKY_HANDLE"), ("Mastodon", mastodon, "MASTODON_TOKEN"),
                           ("Telegram", telegram, "TELEGRAM_BOT_TOKEN"), ("Facebook", facebook, "FB_PAGE_TOKEN"),
                           ("X", x, "X_ACCESS_TOKEN")]:
        if not ENV(need):
            print(f"{name}: not configured, skipped")
            continue
        try:
            old = fn(apply)
            print(f"{name}: {'UPDATED' if apply else 'current'} | was: {old!r}")
        except Exception as e:  # report and carry on with the other platforms
            print(f"{name}: FAILED | {str(e)[:300]}")
    print("Instagram, TikTok: no API for bios; set by hand.")


if __name__ == "__main__":
    main()
