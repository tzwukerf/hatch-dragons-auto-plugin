#!/usr/bin/env python3
"""
firebase_config.py — fetch the app's Firebase Remote Config (the config the game downloads on
launch). Uses only APK-embedded, app-level Firebase credentials — NO user data / personal token.
Goal: find the real platform/server base URL the live client uses (not the stale APK fallback).

Flow: register a Firebase Installation (FIS) -> get an auth token -> POST remote-config fetch.
"""
import json, os, base64, urllib.request, urllib.error

API_KEY   = "AIzaSyBcDvgbjg6ZJOypug8olxWEKqujMl0ipGM"
PROJECT_ID= "dragons-9e043"
PROJ_NUM  = "551218869530"
APP_ID    = "1:551218869530:android:a2e22c7312808475e7a8a3"
PACKAGE   = "com.runawayplay.dragons"

def gen_fid():
    b = bytearray(os.urandom(17))
    b[0] = 0x70 | (b[0] & 0x0f)            # FID version nibble 0111
    return base64.urlsafe_b64encode(bytes(b)).decode().rstrip("=")[:22]

def post(url, body, headers):
    data = json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, headers={**headers, "Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            return r.status, json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")

def register_installation(fid):
    url = f"https://firebaseinstallations.googleapis.com/v1/projects/{PROJECT_ID}/installations"
    headers = {"x-goog-api-key": API_KEY, "X-Android-Package": PACKAGE, "X-Android-Cert": ""}
    body = {"fid": fid, "appId": APP_ID, "authVersion": "FIS_v2", "sdkVersion": "a:17.2.0"}
    return post(url, body, headers)

def fetch_config(fid, auth_token):
    url = f"https://firebaseremoteconfig.googleapis.com/v1/projects/{PROJ_NUM}/namespaces/firebase:fetch?key={API_KEY}"
    headers = {"x-goog-api-key": API_KEY}
    body = {"appInstanceId": fid, "appInstanceIdToken": auth_token, "appId": APP_ID,
            "packageName": PACKAGE, "languageCode": "en-US", "platformVersion": "34",
            "sdkVersion": "21.2.0", "analyticsUserProperties": {}}
    return post(url, body, headers)

if __name__ == "__main__":
    fid = gen_fid()
    print("FID:", fid)
    st, inst = register_installation(fid)
    print("installations ->", st)
    if st != 200:
        print(inst); raise SystemExit(1)
    tok = inst["authToken"]["token"]
    print("authToken:", tok[:12], "…")
    st, cfg = fetch_config(fid, tok)
    print("remote-config fetch ->", st)
    if isinstance(cfg, dict):
        entries = cfg.get("entries", {})
        print(f"state={cfg.get('state')}  {len(entries)} entries")
        # highlight anything URL-ish
        for k, v in entries.items():
            if any(t in (str(k)+str(v)).lower() for t in ("url", "http", "server", "api", "host", "platform", "endpoint", "base")):
                print(f"  ** {k} = {v}")
        print("\n--- full entries ---")
        print(json.dumps(entries, indent=2)[:6000])
    else:
        print(cfg[:2000])
