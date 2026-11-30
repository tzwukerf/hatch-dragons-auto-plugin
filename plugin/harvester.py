#!/usr/bin/env python3
"""
harvester.py — Hatch Dragons code-based save editor / harvester.

What works TODAY (offline, no device):
  * Decrypt / edit / re-encrypt the `:salt:base64` config files (goat key) and keep
    `_manifest.json` consistent (re-hash md5 + md5enc) so the tamper check passes.
  * Decode/inspect the `*.save` game-save blobs (3-digit codec).

What is BLOCKED (see plugin/CRACKING.md §6):
  * Reading/writing the actual game state (gold / fruit / dragons) needs the `*.save` AES key,
    which is server-provided per player (hypothesis: /files/info/get-code). Fetch it with
    plugin/tools/sync_api.py (needs consent) or a runtime hook, then set GAME_SAVE_KEY below.
  * Hard currency (gems) is server-authoritative (/api/hc/*) and can't be granted by save edits.

Usage:
  python3 harvester.py list                         # inventory + decrypt-status of save_full/
  python3 harvester.py show   <name>                # decrypt + print one file
  python3 harvester.py edit   <name> <json-patch>   # merge patch into a config file, re-encrypt, re-hash
  python3 harvester.py gamesave <name.save> [keyhex] # decode (+ decrypt if key known)
"""
import sys, os, json, glob, hashlib
sys.path.insert(0, os.path.dirname(__file__))
import save_crypto
from tools import save_dot_save as sds  # noqa

SAVE_DIR = os.path.join(os.path.dirname(__file__), "..", "save_full")
MANIFEST = "_manifest.json"
GAME_SAVE_KEY = None   # set to the 16-byte key (bytes/hex) once recovered

def is_encrypted_config(path):
    try:
        with open(path) as f:
            return f.read(1) == ":"
    except Exception:
        return False

def inventory():
    rows = []
    for p in sorted(glob.glob(os.path.join(SAVE_DIR, "*"))):
        name = os.path.basename(p); size = os.path.getsize(p)
        if name.endswith(".save"):
            kind = "game-save (3-digit AES, key needed)"
        elif is_encrypted_config(p):
            kind = "config :salt:base64 (goat) — editable"
        else:
            kind = "plaintext"
        rows.append((name, size, kind))
    return rows

def decrypt_config(name):
    return save_crypto.decrypt_text(open(os.path.join(SAVE_DIR, name)).read())

def rehash_manifest(edited_name, new_plaintext):
    """Update _manifest.json entry for edited_name (md5 + md5enc) and re-encrypt it."""
    mpath = os.path.join(SAVE_DIR, MANIFEST)
    man = json.loads(save_crypto.decrypt_text(open(mpath).read()))
    stem = edited_name[:-5] if edited_name.endswith(".json") else edited_name
    h = save_crypto.file_hashes(new_plaintext)   # {md5, md5enc, enc}
    hit = False
    for item in man.get("Items", []):
        if item.get("file") == stem or item.get("id", "").endswith(stem):
            item["md5"], item["md5enc"] = h["md5"], h["md5enc"]; hit = True
    man_pt = json.dumps(man, separators=(", ", ": ")).encode()
    open(mpath, "w").write(save_crypto.encrypt_bytes(man_pt))
    return hit

def edit_config(name, patch_json):
    patch = json.loads(patch_json)
    cur = json.loads(decrypt_config(name))
    cur.update(patch)
    new_pt = json.dumps(cur, indent=4).encode()
    open(os.path.join(SAVE_DIR, name), "w").write(save_crypto.encrypt_bytes(new_pt))
    hit = rehash_manifest(name, new_pt)
    print(f"edited {name}; manifest entry {'updated' if hit else 'NOT found (no entry to re-hash)'}")

def gamesave(name, keyhex=None):
    raw = sds.decode(open(os.path.join(SAVE_DIR, name), "rb").read())
    print(f"{name}: {len(raw)} bytes / {len(raw)/16:.0f} AES blocks; head {raw[:16].hex()}")
    key = keyhex or GAME_SAVE_KEY
    if not key:
        print("no key set — decode only (see CRACKING.md §6 for how to obtain it)")
        return
    for label, res in sds.try_decrypt(raw, key):
        print(f"  {label:16} {res}")

if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "list"
    if cmd == "list":
        for name, size, kind in inventory():
            print(f"  {name:48} {size:>8}  {kind}")
    elif cmd == "show":
        print(decrypt_config(sys.argv[2]).decode("utf-8"))
    elif cmd == "edit":
        edit_config(sys.argv[2], sys.argv[3])
    elif cmd == "gamesave":
        gamesave(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else None)
    else:
        print(__doc__)
