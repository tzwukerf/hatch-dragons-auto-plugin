#!/usr/bin/env python3
"""
sync_api.py — client for the Hatch Dragons server sync API (platform.runawayplay.com).

Recovered statically (see plugin/CRACKING.md §7). This talks to the user's OWN account using the
Bearer token stored in their local save. By default it is **DRY-RUN**: it prints the request it
would make and does NOT contact the network. Pass --live to actually send (your real credentials
leave the device; an unusual client may be flagged by anti-cheat — use read-only calls first).

Reads tokens from a localSaveData.json (plaintext): access_token, refresh_token, user_id, etc.
The token is REDACTED in output unless you pass --show-token.

Usage:
  python3 sync_api.py whoami                       # show account fields from the local save
  python3 sync_api.py get   user                   # GET /api/user/{user_id}      (dry-run)
  python3 sync_api.py get   session|settings|user  # common read-only endpoints
  python3 sync_api.py getcode                       # GET /files/info/get-code?player_id=<id>
  python3 sync_api.py refresh                        # POST /oauth/token (refresh_token grant)
  add  --live  to send for real;  --save <path> to point at localSaveData.json;  --staging
"""
import sys, os, json, argparse, urllib.request, urllib.parse, urllib.error

PROD = "https://platform.runawayplay.com"
STAGING = "https://platform-staging.runawayplay.com"
UA = "HatchDragons-SyncClient/1.0"   # generic; no personal info

def load_save(path):
    with open(path) as f:
        d = json.load(f)
    acc = d.get("userAccount", {})
    return {
        "user_id": acc.get("user_id") or d.get("user", {}).get("id"),
        "access_token": acc.get("access_token"),
        "refresh_token": acc.get("refresh_token"),
        "token_type": acc.get("token_type", "Bearer"),
        "user_game_id": d.get("userGame", {}).get("id"),
        "save_seq": d.get("userGame", {}).get("save_seq"),
    }

def redact(tok, show):
    if not tok: return None
    return tok if show else tok[:4] + "…" + tok[-3:]

ENDPOINTS = {
    "user":     ("GET",  "/api/user/{user_id}"),
    "session":  ("GET",  "/api/session/{user_id}"),
    "settings": ("GET",  "/api/settings/{user_id}"),
    "news":     ("GET",  "/api/news/{user_id}"),
    "getcode":  ("GET",  "/files/info/get-code?player_id={user_id}"),
}

def build(base, method, pathtpl, ctx):
    path = pathtpl.format(**ctx)
    url = base + path
    headers = {"Authorization": f"{ctx['token_type']} {ctx['access_token']}",
               "User-Agent": UA, "Accept": "application/json"}
    return method, url, headers

def do(method, url, headers, body=None, live=False, show_token=False):
    shown = dict(headers)
    if "Authorization" in shown and not show_token:
        kind, _, tok = shown["Authorization"].partition(" ")
        shown["Authorization"] = f"{kind} {tok[:4]}…{tok[-3:]}" if tok else shown["Authorization"]
    print(f"\n{method} {url}")
    for k, v in shown.items(): print(f"  {k}: {v}")
    if body: print(f"  body: {body}")
    if not live:
        print("  (dry-run — not sent; pass --live to send)")
        return None
    data = body.encode() if isinstance(body, str) else body
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            payload = r.read().decode("utf-8", "replace")
            print(f"  <- {r.status}")
            try: print(json.dumps(json.loads(payload), indent=2)[:4000])
            except Exception: print(payload[:4000])
            return payload
    except urllib.error.HTTPError as e:
        print(f"  <- HTTP {e.code}: {e.read().decode('utf-8','replace')[:1000]}")
    except Exception as e:
        print(f"  <- error: {e}")
    return None

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd")
    ap.add_argument("arg", nargs="?")
    ap.add_argument("--save", default=os.path.join(os.path.dirname(__file__), "..", "..", "save_full", "localSaveData.json"))
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--staging", action="store_true")
    ap.add_argument("--show-token", action="store_true")
    a = ap.parse_args()
    base = STAGING if a.staging else PROD
    ctx = load_save(a.save)

    if a.cmd == "whoami":
        print(json.dumps({**ctx,
                          "access_token": redact(ctx["access_token"], a.show_token),
                          "refresh_token": redact(ctx["refresh_token"], a.show_token)}, indent=2))
        return
    if a.cmd == "refresh":
        body = urllib.parse.urlencode({"grant_type": "refresh_token", "refresh_token": ctx["refresh_token"]})
        do("POST", base + "/oauth/token",
           {"Content-Type": "application/x-www-form-urlencoded", "User-Agent": UA},
           body=body, live=a.live, show_token=a.show_token)
        return
    key = a.arg or a.cmd
    if key == "get": key = a.arg
    if key not in ENDPOINTS:
        print("unknown endpoint; choose:", ", ".join(ENDPOINTS)); return
    method, tpl = ENDPOINTS[key]
    m, url, headers = build(base, method, tpl, ctx)
    do(m, url, headers, live=a.live, show_token=a.show_token)

if __name__ == "__main__":
    main()
