#!/usr/bin/env python3
"""
save_dot_save.py — codec + decrypt harness for Hatch Dragons `*.save` game-save files.

File format (confirmed): pure ASCII decimal, 3 zero-padded digits per byte, no separators,
no `:salt:` wrapper. Decode = every 3 chars -> one byte. The decoded bytes are AES ciphertext.

The KEY is NOT in the binary (see plugin/CRACKING.md §6) — it is server-provided per player,
most likely from /files/info/get-code?player_id=<id> (plugin/tools/sync_api.py can fetch it).
Once you have the 16-byte key, `try_decrypt` will produce the JSON.

Usage:
  python3 save_dot_save.py decode  <file.save>              # -> raw ciphertext bytes (stdout hex head)
  python3 save_dot_save.py encode  <bytes_file> <out.save>  # bytes -> 3-digit text
  python3 save_dot_save.py try     <file.save> <keyhex|keystr>  # attempt AES decrypt, all structures
"""
import sys, binascii
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.padding import PKCS7

def decode(text: bytes) -> bytes:
    s = text if isinstance(text, (bytes, bytearray)) else text.encode()
    assert len(s) % 3 == 0, "length not a multiple of 3"
    return bytes(int(s[i:i+3]) for i in range(0, len(s), 3))

def encode(raw: bytes) -> str:
    return "".join("%03d" % b for b in raw)

def _as_key(k):
    if isinstance(k, bytes): return k
    try:
        b = binascii.unhexlify(k)
        if len(b) in (16, 24, 32): return b
    except Exception:
        pass
    return k.encode()

def try_decrypt(raw: bytes, key):
    """Try AES across the plausible structures; return list of (label, plaintext)."""
    key = _as_key(key)
    outs = []
    structs = [
        ("ECB/full",     "ECB", raw,       None),
        ("CBC0/full",    "CBC", raw,       bytes(16)),
        ("CBCkey/full",  "CBC", raw,       key[:16]),
        ("CBC/iv=first16","CBC", raw[16:], raw[:16]),
        ("CBC/iv=last16", "CBC", raw[:-16],raw[-16:]),
    ]
    for label, mode, ct, iv in structs:
        if len(ct) % 16:
            continue
        try:
            dec = Cipher(algorithms.AES(key), modes.ECB() if mode == "ECB" else modes.CBC(iv)).decryptor()
            pt = dec.update(ct) + dec.finalize()
        except Exception as e:
            outs.append((label, f"<err {e}>")); continue
        # try to strip PKCS7
        shown = pt
        try:
            unp = PKCS7(128).unpadder(); shown = unp.update(pt) + unp.finalize()
        except Exception:
            pass
        printable = sum(1 for b in shown[:64] if 9 <= b < 127) / max(1, min(64, len(shown)))
        outs.append((label, f"[{printable:.0%} printable] {shown[:80]!r}"))
    return outs

if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "decode":
        raw = decode(open(sys.argv[2], "rb").read())
        print(f"{len(raw)} bytes, {len(raw)/16:.0f} AES blocks")
        print("head:", raw[:32].hex())
    elif cmd == "encode":
        open(sys.argv[3], "w").write(encode(open(sys.argv[2], "rb").read()))
        print("wrote", sys.argv[3])
    elif cmd == "try":
        raw = decode(open(sys.argv[2], "rb").read())
        for label, res in try_decrypt(raw, sys.argv[3]):
            print(f"  {label:16} {res}")
    else:
        print(__doc__)
