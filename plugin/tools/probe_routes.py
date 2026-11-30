#!/usr/bin/env python3
"""Probe candidate API bases/paths to find the correct route. Prints status + routing headers."""
import json, os, sys, urllib.request, urllib.error
HD=os.path.join(os.path.dirname(__file__),"..","..")
d=json.load(open(os.path.join(HD,"save_full","localSaveData.json")))
acc=d["userAccount"]; TOK=acc["access_token"]; UID=acc["user_id"]
UA="HatchDragons-SyncClient/1.0"
def probe(method,url,auth=True,body=None):
    h={"User-Agent":UA,"Accept":"application/json"}
    if auth: h["Authorization"]=f"Bearer {TOK}"
    if body is not None: h["Content-Type"]="application/x-www-form-urlencoded"
    data=body.encode() if isinstance(body,str) else body
    try:
        r=urllib.request.urlopen(urllib.request.Request(url,data=data,headers=h,method=method),timeout=20)
        b=r.read().decode("utf-8","replace")
        print(f"{r.status} {method} {url}")
        print("   Server:",r.headers.get("Server"),"CT:",r.headers.get("Content-Type"))
        print("   body:",b[:400])
    except urllib.error.HTTPError as e:
        print(f"{e.code} {method} {url}")
        print("   Server:",e.headers.get("Server"),"CT:",e.headers.get("Content-Type"),"WWW-Auth:",e.headers.get("WWW-Authenticate"),"Loc:",e.headers.get("Location"))
        print("   body:",e.read().decode("utf-8","replace")[:400])
    except Exception as e:
        print("ERR",method,url,e)
if __name__=="__main__":
    urls=sys.argv[1:]
    B="https://platform.runawayplay.com"
    if not urls:
        # structure check (no auth) then dragons-segment guesses
        probe("GET",B+"/flutter/api/store",auth=False)
        for seg in ("dragons","dragon","nurture","birdkind","hatchdragons"):
            probe("GET",f"{B}/{seg}/api/user/{UID}")
    else:
        for u in urls: probe("GET",u)
