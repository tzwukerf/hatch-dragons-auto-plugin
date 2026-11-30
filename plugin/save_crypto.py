"""
save_crypto.py - Decrypt / encrypt Hatch Dragons save files.

CRACKED SCHEME (Runaway.UFoundation.dll: LoadAndDecryptToBytes -> Decrypt -> DecryptBytes):
  - Format:   ":<16-char-salt>:<base64 ciphertext>"   (the ':salt:base64' files)
  - Cipher:   AES-128-CBC, PKCS7 padding (System.Security.Cryptography.AesManaged, KeySize=128)
  - Key:      b"goatgoatgoatgoat"   (hardcoded 16-byte ASCII key, UTF8-encoded string literal)
  - IV:       the 16 salt characters, as ASCII bytes  (RemoveSalt extracts str[1:17])
  - Plaintext is UTF-8 JSON.

Verified against Misc.json and _manifest.json from a real device save.

Tamper check (DoesFileMD5MatchEncrypted / _manifest.json): each managed file is listed with
  "md5"     = MD5 of the decrypted (plaintext) bytes
  "md5enc"  = MD5 of the encrypted file's bytes
So after editing a file you must: re-encrypt it (new random 16-digit salt is fine), then update
BOTH md5 and md5enc for it inside _manifest.json and re-encrypt _manifest.json too.

Usage:
  python save_crypto.py decrypt <file>           # print decrypted JSON
  python save_crypto.py encrypt <plain> <out>    # encrypt plaintext -> :salt:base64 file
  python save_crypto.py md5 <plainfile>          # md5 + md5enc helper
"""
import sys, base64, hashlib, os
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.padding import PKCS7

KEY = b"goatgoatgoatgoat"

def decrypt_text(text: str) -> bytes:
    assert text and text[0] == ":", "not a :salt:base64 file"
    i2 = text.index(":", 1)
    salt = text[1:i2].encode("ascii")          # IV = salt chars as ASCII bytes
    ct = base64.b64decode(text[i2+1:])
    dec = Cipher(algorithms.AES(KEY), modes.CBC(salt)).decryptor()
    pt = dec.update(ct) + dec.finalize()
    unp = PKCS7(128).unpadder()
    return unp.update(pt) + unp.finalize()

def encrypt_bytes(plain: bytes, salt: str | None = None) -> str:
    if salt is None:
        # 16 decimal digits, same shape the game writes
        salt = "".join(str(b % 10) for b in os.urandom(16))
    iv = salt.encode("ascii")
    assert len(iv) == 16
    pad = PKCS7(128).padder()
    data = pad.update(plain) + pad.finalize()
    enc = Cipher(algorithms.AES(KEY), modes.CBC(iv)).encryptor()
    ct = enc.update(data) + enc.finalize()
    return f":{salt}:{base64.b64encode(ct).decode()}"

def file_hashes(plain: bytes):
    enc = encrypt_bytes(plain)
    return {"md5": hashlib.md5(plain).hexdigest(),
            "md5enc": hashlib.md5(enc.encode()).hexdigest(), "enc": enc}

if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "decrypt":
        print(decrypt_text(open(sys.argv[2]).read()).decode("utf-8"))
    elif cmd == "encrypt":
        plain = open(sys.argv[2], "rb").read()
        open(sys.argv[3], "w").write(encrypt_bytes(plain))
        print("wrote", sys.argv[3])
    elif cmd == "md5":
        import json
        print(json.dumps(file_hashes(open(sys.argv[2], "rb").read()), indent=2)[:200])
    else:
        print(__doc__)
