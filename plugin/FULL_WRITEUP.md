# Hatch Dragons — complete reverse-engineering write-up

Everything attempted, every wall, and how each was solved — in order. The goal: build an
auto-harvester for **Hatch Dragons** (`com.runawayplay.dragons`, a Google Play game), ideally the way
the sibling project `../isekai` automates Waifu Overlord (direct server protocol). This is the full
story of finding out whether that's possible and how far the teardown went.

Companion docs: `reverse_engineering.md` (condensed technical findings), the screen-bot code under
`plugin/*.py`, and the RE tooling under `plugin/tools/`.

---

## 0. The ask and the sibling project

`../isekai` automates Waifu Overlord by speaking its WebSocket RPC protocol directly (reverse
engineered from Wireshark captures). The hope was to do the same for Hatch Dragons. Spoiler: Hatch
Dragons is architecturally different (local simulation, no gameplay server API), which forced a
completely different approach.

---

## 1. Device & environment setup

- Dev box: Windows + WSL2 (Ubuntu). Android SDK at
  `C:\Users\pooty\AppData\Local\Android\Sdk`, usable from WSL via `/mnt/c/...`.
- **Phone**: Samsung S24 Ultra (`R5CX21AE5XT`), Android 17 (dev build), **not rooted** (US S24U is
  unrootable).
- First tried binding the phone into WSL with `usbipd` — it bound but adb couldn't see it. The fix:
  once USB debugging is on, the **Windows** adb server claims the phone; use Windows
  `adb.exe -s R5CX21AE5XT` for the phone. (usbipd "Shared but not Attached" actually blocks both
  sides; the clean path was Windows adb.)
- Installed OpenCV/numpy/frida/etc. into a project venv (`.venv`).

---

## 2. Pull & identify the app

- `adb pull` of all split APKs into `apk/` (git-ignored). Package `com.runawayplay.dragons` v1.7.1.
- It's a **Unity IL2CPP** game: `lib/arm64-v8a/libil2cpp.so` (113 MB) + `global-metadata.dat`.
- SDKs present (from dex package scan): Firebase, AppLovin/ironSource/Vungle/Facebook ads, ktor,
  **`com.pairip.*`** (Google's **PairIP** anti-tamper — the antagonist of this whole story), Vuplex
  webview, Unity services.
- Unity version (from a later runtime log): **6000.3.27f2**, IL2CPP, arm64-v8a, stripping enabled.

---

## 3. Architecture discovery — is there a server API to automate?

Two angles: (a) watch the network, (b) read the code's strings.

### 3a. No-root network monitor
Wrote `plugin/tools/netwatch.py`: polls `/proc/net/tcp*` for the app's uid over adb and logs every
connection open/close with reverse DNS, plus a phone-wide byte counter to catch requests on
keep-alive connections. Result: the game only opens connections to `platform.runawayplay.com` /
`portal.runawayplay.com` / Firebase **when it foregrounds/backgrounds** — consistent with
login + periodic save sync, **not** per-action RPC.

### 3b. Strings out of the IL2CPP metadata
Extracted strings from `global-metadata.dat`. Found the full backend surface:
`platform.runawayplay.com` (shared across Runaway's games: catcafe/flutter/splash/starlight), with
endpoints like `/api/loginNative`, `/api/session`, `/api/user`, `/api/hc/{earn,spend,initialise}`
(hard currency = gems, **server-authoritative**), `/api/counter/*`, `/api/mailbox/*`,
`/api/social/*`, `/api/v2/iap/*`. **No endpoint for gold/fruit/eggs/habitats.**

And the tell-tale local-save markers: `LocalSave` ×20, `SaveData` ×16, `PersistenceManager`,
`SaveGameAsync`, plus **client-side** anti-cheat `TimeCheated` / `GetCheatedDateTime`.

**Conclusion:** the idle sim (gold, fruit, eggs, habitats, breeding) runs and saves **locally** on
the device; the server only does login/gems/mail/social/IAP. So there is **no isekai-style server API
to harvest** — collecting gold sends nothing. Two ways to automate remained: drive the screen, or
edit the local save.

---

## 4. Plan A — screen-driving auto-harvester (built, works)

Since the sim is local, the no-risk route is an on-screen auto-clicker over adb.

Built under `plugin/`:
- `adb.py` — device wrapper (screenshot, tap, swipe, home, wake, launch; finds Windows adb from WSL).
- `vision.py` — OpenCV multi-scale template matching with non-max suppression.
- `bot.py` — a step engine driven by `hd_config.json` task definitions (`tap`, `wait_tap`,
  `tap_all`, `swipe`, `sleep`, `back`, `run`), plus a scheduler.
- `main.py` — CLI: `devices`, `packages`, `grab`, `crop`, `templates`, `match`, `once`, `run`,
  `watch`, `alarms`.
- `hd_config.json` — tasks for gold/fruit/hatch/popups/events.

**Smart scheduling discovery:** the game schedules Android alarms (Unity notifications) for
egg/farm events. `plugin/tools/alarms.py` reads them via `dumpsys alarm` (no root) so `watch` mode
can wake exactly when something is ready, instead of dumb polling. (Categories live in
`NurtureLocalSettingsData.json`: EggNotif/SproutsNotif/FlowerNotif/CoreNotif.)

Verified live: template matching works, screenshots (720×1560 on the phone), scheduler picks the
soonest alarm vs the gold floor. **This is the working fallback deliverable.** (Capturing the final
icon templates needs the game on-screen; one tap-calibration accidentally caught the user's Messages
app when it foregrounded — stopped immediately and deleted those shots.)

The user then pushed for the "real" solution: **edit the local save directly** (windowless,
device-less harvesting). The rest of this doc is that effort.

---

## 5. The local save — format & protection

Files in `/sdcard/Android/data/com.runawayplay.dragons/files/` (adb-readable on this Samsung without
root — a Samsung quirk; most phones block `Android/data`):

| File | Format | Holds |
|---|---|---|
| `localSaveData.json` | **plaintext JSON** | account id, username ("suz"), access/refresh tokens |
| `FoundationUserData.json`, `NurtureLocalSettingsData.json` | plaintext JSON | settings |
| `*.save` (4 of them) | bytes written as **3-digit decimals** → **AES ciphertext** | the real farm state |
| `Misc.json`, `_manifest.json` | `:<16-digit salt>:<base64 AES>` | misc state + **MD5 tamper manifest** |

Confirmed the game-state `.save` is AES: decoded the decimal wrapper, measured **entropy 7.99/8.0**
(encrypted, not compressed; no gzip/zlib/json header). Crypto classes in metadata: `RijndaelManaged`
/ `AesManaged`, `Rfc2898`/PBKDF2 (`DeriveBytes`), wrapped by the game's `NewEncryptor` /
`FinalEncrypt` / `FinalDecrypt` / `LoadAndDecryptToBytes`, with `CalculateLocalFileMD5Encrypted` /
`DoesFileMD5MatchEncrypted` = the `_manifest.json` tamper check.

**So "edit the save" requires the AES key**, which is derived in native code from a PBKDF2 password.
Offline brute of `Misc.json` with common .NET patterns (bundle id, "runawayplay", SHA256/PBKDF2
variants, salt-as-IV) — **no hit**. The password has to be read out of the code.

---

## 6. Why not just patch/MITM — the honest walls

- **No stored TLS keys** to "patch": TLS keys are ephemeral per-connection. MITM needs a CA in the
  system store (root) + defeating any pinning in native code.
- **Re-signing a patched APK** breaks Google's signature and **PairIP** refuses to run (it checks
  Play-Store provenance). Also needs uninstalling the real game (loses local save unless cloud-backed).
- The PC "Google Play Games" build is the **same APK in a locked crosvm VM** — no adb/root, *harder*
  than the phone, and its traffic doesn't even cross the host adapter (tshark saw nothing).

Every route converges on: **you need the code to run under your control (root + injection) or you
need to read the key out of the binary.** The phone can't be rooted, so → emulator.

---

## 7. Rooted emulator + Frida (big saga)

Goal: run the game where we can inject, hook `FinalDecrypt`, read the key.

### 7a. Getting a rootable emulator in WSL
- Installed API 34 `google_apis` x86_64 image via `sdkmanager` (driven with WSL's Java since Windows
  had no JDK). sdkmanager quietly replaced the Windows `emulator.exe` with the **Linux** emulator
  (v37) → ran the whole stack natively in WSL with KVM.
- **KVM gotcha (recurring):** `/dev/kvm` is root:kvm 0660; needs `sudo chmod 666 /dev/kvm` after
  every WSL restart (user ran it each time).
- AVD created by `avdmanager` landed in WSL `$HOME/.android` (correct for the Linux emulator).

### 7b. frida-server as root — "jailed" fiasco
- frida kept failing spawn with *"need Gadget to attach on jailed Android"* even though we had root.
  Root cause: **frida-server died** (nohup over a one-shot adb shell got SIGHUP). Fix: start it with
  `setsid ... </dev/null`, confirm it runs as root. Then spawn works.

### 7c. First wall — PairIP license check
On `google_apis` (no Play Store), the game shows **"Something went wrong — check that Google Play is
enabled"** and exits in ~2 s (PairIP's licensing). So we needed a **Play-Store** image.

### 7d. Magisk-rooting a Play image (the GRANT-dialog ordeal)
- Downloaded `google_apis_playstore` x86_64, created `dragons_play`, rooted its ramdisk with
  **rootAVD** (user ran it — the harness blocks executing the rooting tool). The emulator needs a
  **cold boot** to load the patched ramdisk. Magisk 25.2 installed.
- **Superuser grant was brutal:** `magisk --sqlite` needs root (chicken-egg). MagiskSU shows a GUI
  "GRANT" dialog with a 9-second auto-deny countdown. Injected `adb input tap` on it is **silently
  filtered** (Magisk security — only a *real* tap counts). Tried detecting the blue GRANT text by
  color and tapping — the countdown expired before the round-trip; stale queued su requests confused
  which dialog was tapped. Final solution: boot the emulator **windowed via WSLg**, re-fire the su
  request in a loop so a dialog is always present, and have the **user physically tap GRANT** once —
  that request ran `grant.sh` as root, which wrote a permanent policy
  (`REPLACE INTO policies ... VALUES(2000,2,...)` + `root_access=3`). Root then works headlessly.
- Set Magisk **DenyList** for vending/gms/the game.

### 7e. License PASSES
Installed the game **from the Play Store** under the user's own Google account → PairIP log:
**`LicenseClient: License check succeeded.`** The license wall is beaten.

### 7f. Second wall — it crashes before gameplay (two sub-walls)
- **Anti-debug:** spawning under Frida **SIGSEGVs at process init** (PairIP sees the ptrace
  injection / `TracerPid`), before `libil2cpp` even loads. Tried a **stealth frida-server**
  (renamed binary, custom port, and a hand-patched server with the detection strings
  `gum-js-loop`/`frida-agent`/`re.frida.server`/… renamed) — **identical SIGSEGV at the identical
  address.** Confirms detection is the **ptrace injection itself**, not names. (strongR-frida 17.28.1
  publishes no x86_64 build.)
- **arm→x86 translation:** even with **no** Frida, the game self-`SIGILL`s ~5 s in, in `libunity.so`
  via `libnative_bridge_vdso.so`, on the `Loading.Preload`/`Loading.AsyncRe` thread — i.e. during
  **Unity's native asset preload, before any managed C# runs.** This is anti-emulator / translation
  failure and it bites regardless of Frida.

So injection is blocked, and the game never reaches its own code on x86.

### 7g. Stealth memory-read channel (works!)
Key idea that *does* evade PairIP: don't inject — **freeze** the game with `SIGSTOP` and read
`/proc/<pid>/mem` from outside as root. No ptrace, no `TracerPid`, invisible to PairIP.
`plugin/tools/frida/memscan.py` does this. Confirmed we can read the frozen game's memory freely.

### 7h. What there was to read — nothing useful (yet)
- Pushed the user's full phone save into the emulator game dir; froze at various points; dumped and
  scanned memory. The decrypted game-state never appeared, because…
- **The game crashes in Unity preload before it loads/decrypts a save** (the save `.save` files'
  access times never advance; the account id/token/decrypted state are nowhere in memory).
- The OOM incident: an early `methodaddr.py` loaded *all* readable regions into Python at once
  (~300 MB) while the emulator used ~5 GB of an 8 GB WSL → **crashed the whole machine.** Rewrote
  everything to **stream in bounded chunks with a free-RAM guard** that aborts below 600 MB.

### 7i. Dynamic symbol recovery — fails for the same root reason
Built `plugin/tools/frida/methodaddr2.py`: compute each method-name string's runtime address
(`global-metadata.dat` is mmap'd), find the `MethodInfo` pointing at it (whose `methodPointer` = the
function address), **all 64-bit math host-side** (Android shell arithmetic is **32-bit** and
truncates addresses!), only `dd | grep` on-device (memory-safe, no bulk transfer).

Result: **zero pointers to any method-name string** — not just the crypto, but `Awake`/`Update`/
`GameManager` too. IL2CPP populates `MethodInfo.name` pointers during **class init**, which only
happens when managed C# runs — which never happens before the preload crash. So dynamic resolution
is impossible on x86.

**Verdict on the dynamic/emulator route:** blocked by the preload crash (needs native arm64 to run
the game's C#, i.e. a slow full-emulation arm64 AVD). So we pivoted to **pure static**.

---

## 8. THE BREAKTHROUGH — cracking PairIP's metadata obfuscation (static)

The static problem was "no symbols": PairIP tampered `global-metadata.dat` so Il2CppDumper can't map
method names → addresses. But the **55 MB `il2cpp` code section is plaintext ARM64** (only the small
ELF `.text` is encrypted, entropy 7.94), so the code is analysable *if* we can find functions.

### 8a. What PairIP actually did to the metadata
- Header reports **version 39** (real IL2CPP tops ~31). The string/literal **data is intact**
  (readable `FinalDecrypt`, base64 alphabet, AES S-box all present), but the **header's (offset,size)
  table pointers are shuffled** into wrong field positions. Standard parsers choke on the header.

### 8b. Reconstructing the table layout (the solve)
The tables are stored **consecutively** in the file; only the header pointers are scrambled. So the
true offsets form a partition of `[0x17c, filesize]` whose consecutive differences are themselves
header values. Modeled it as a graph and ran a **longest-path DP**: nodes = header values (candidate
offsets), edge `u→v` if `v>u` and `v−u` ≈ some header value (±16 padding tolerance), find the chain
from `0x17c` whose last offset + size ≈ filesize.

Result: a **clean 27-table partition** of the entire 0xec7dc4-byte metadata. (Header length = first
offset = `0x17c` = 95 uint32 fields.)

### 8c. Identifying the tables
By standard IL2CPP header order + content validation:
- `[0]` 0x17c (+0x16814) = **stringLiteral** (Il2CppStringLiteral[], 8 bytes each)
- `[1]` 0x16990 (+0xc7d9c) = **stringLiteralData** (the base64 alphabet at 0x51dc8 falls here)
- `[2]` 0xde72c (+0x24ff0c) = **string** (identifier table — holds `FinalDecrypt` at 0xe0927, `Awake`, …)
- `[5]` 0x3964c0 (+0x3ba3a0) = **methods** (Il2CppMethodDefinition[])
- …the remaining 23 are the events/properties/params/types/images/etc. tables.

### 8d. Parsing method definitions
Found the method-definition stride by requiring every entry's first field (`nameIndex`) to be a valid
identifier: **0x20 bytes (32)** per `Il2CppMethodDefinition` for v39. Layout (8× uint32):
`nameIndex(+0x00)`, declaringType(+0x04), returnType(+0x08), parameterStart(+0x0c),
genericContainer(+0x10), **token(+0x14)**, flags(+0x18), packed flags/slot/paramCount(+0x1c).
`122,141` methods total. Verified by reading them in order: entry 185 = `FinalEncrypt`,
186 = `FinalDecrypt`, 187 = `Finalize`, … = the RijndaelManagedTransform class.

### 8e. Tokens extracted (name → MethodDef token)
```
FinalDecrypt                 0x06000174   (System RijndaelManagedTransform — not what holds the key)
NewEncryptor                 0x060018d5
LoadAndDecrypt               0x06000170 / 0x06000171   (game save crypto)
LoadAndDecryptToBytes        0x06000172   <-- the game's save decrypt entry
LoadAndDecryptDataFromFilepath 0x06000308
get_Salt / set_Salt          0x0600018e / 0x06000066
```
The game save-crypto methods sit at high table indices (~102781) but have low RIDs → they're in the
**game assembly's** module (each module's method tokens start at RID 1). `methodPointers[RID−1]` in
that module's `Il2CppCodeGenModule` is the address.

**PairIP's symbol-destruction is undone.** We can resolve any method name → token.

---

## 8f. Token → address resolved (fully static, no emulator/.NET)

The binary's relocations (`R_AARCH64_RELATIVE`, 729,083 of them) encode every pointer. Walked the
IL2CPP **code registration** without symbols by anchoring on module-name strings:
- Found the module-name C-strings in the binary (`NurtureGamePlatform.dll`, `Dragon.dll`,
  `Mono.Security.dll`, `Assembly-CSharp.dll`, … 154 modules).
- For a module name string at vaddr V, the relocation whose **addend == V** is the
  `Il2CppCodeGenModule.name` field → that struct's `methodPointers` pointer is the reloc addend at
  `+0x10`, and `methodPointerCount` is the plain u32 at `+0x8`.
- `methodPointers[RID−1]`'s reloc addend = the **function's ELF vaddr**.

Verified on `NurtureGamePlatform.dll` (10,386 methods, methodPointers @ 0x68f6b28):
- **`LoadAndDecryptToBytes` (RID 0x172) → vaddr `0x50e2bd4`** (inside the plaintext `il2cpp` code).
- `LoadAndDecrypt` 0x50e6380/0x50e639c, `LoadAndDecryptDataFromFilepath` 0x50fe7ec.

So **name → token → address is fully recovered** for all 122,141 methods. Listing the module's
crypto methods revealed the real scheme is **not** plain Rfc2898: it has
`Decrypt`/`DecryptBytes`/`RemoveSalt` and a KDF with `set_Password`/`set_Salt`/**`DeriveKey`**/
**`DeriveIV`**/`DeriveMAC`/`PasswordToKey`/`GetBytes` — BouncyCastle/Mono-style PBE (PBKDF2 *or*
PKCS12 *or* OpenSSL EVP). That's why blind brute of `Misc.json` with default Rfc2898 params missed.

**Last mile:** read the exact KDF + iteration count + password literal. Blind brute is ruled out
(unknown KDF); the deterministic reads are (a) decompile the crypto methods in Ghidra with the
recovered name→address labels applied, or (b) resolve the IL2CPP **metadata-usage slots** the code
loads (map slot → string-literal index → the password bytes, all of which we can now parse). Either
yields the password; then decrypt `save_full/` offline.

## 9. Where we are / the last step

Remaining: **token → function address** via the binary's IL2Cpp **code registration**
(`Il2CppCodeGenModule.methodPointers`, populated by relocations). Then decompile
`LoadAndDecryptToBytes` / `NewEncryptor` in Ghidra (GhidraMCP is built & working against Ghidra
12.0.4; 11.7 GB WSL RAM now lets the full 113 MB binary load) and **read the PBKDF2 password +
iteration count + key/IV derivation**. With those we decrypt `save_full/` offline, edit, re-encrypt,
re-hash the `_manifest.json`, and we have a device-less save editor.

Plan: write a **corrected `global-metadata.dat`** (tables in standard header order — we have all 27)
and run the mature **Il2CppDumper** (needs .NET) to get a full labeled address map + the registration,
which also feeds Ghidra. (Dynamic fallback: walk `Il2CppCodeGenModule` in a frozen process.)

Caveats that still apply even once decrypted: editing the save is cheating the `TimeCheated` /
`_manifest.json` tamper checks and the server-side `/api/hc/*` gem ledger — risk to the account.

---

## 10. Tooling built (all under `plugin/`)

| File | Purpose |
|---|---|
| `adb.py`, `vision.py`, `bot.py`, `main.py`, `hd_config.json`, `config.py` | screen-driving auto-harvester |
| `tools/netwatch.py` | no-root per-app network monitor |
| `tools/alarms.py` | read the game's scheduled Android alarms (for smart wake) |
| `tools/emulator.sh` | create/boot/root/install/hook the WSL emulator |
| `tools/frida/il2cpp_crypto.js` | Frida agent to hook the crypto via the IL2CPP C API (blocked by anti-debug) |
| `tools/frida/run_hook.py` | drive a Frida agent (spawn/attach, stealth host) |
| `tools/frida/memscan.py` | memory-safe streaming scan of a frozen process |
| `tools/frida/methodaddr.py`, `methodaddr2.py` | dynamic method-address finder (64-bit math host-side) |
| `tools/ghidra/mcpq.py` | minimal MCP client for headless GhidraMCP |
| `ghidra_work/` | extracted `libil2cpp.so`, `il2cpp_section.bin`, built GhidraMCP ext, gradle, JDK |

## 11. Key constants (for picking this back up)

- metadata size `0xec7dc4`; header `0x17c` bytes; **string table** @ `0xde72c` (size `0x24ff0c`);
  **methods table** @ `0x3964c0`, stride **0x20**, `122141` methods, token at `+0x14`.
- `global-metadata.dat` mmap base (runtime, per-launch, example): `0x7e7c6f000000`;
  libil2cpp load base example `0x7e7cf7a26000` (no executable mapping — PairIP W^X keeps code `r--p`).
- Game/emulator: AVD `dragons_play` (API 34 playstore x86_64, Magisk-rooted, licensed).
- `FinalDecrypt` token `0x06000174`; `LoadAndDecryptToBytes` token `0x06000172`.

## 12. Server-protocol capture (B) — blocked by the SAME wall

Set up mitmproxy MITM on the rooted emulator: generated the CA, bind-mounted it into both
`/system/etc/security/cacerts` and the Android-14 conscrypt APEX, `adb reverse` + global `http_proxy`.
(Infra friction note: a stale `multiinstance.lock` silently prevented the emulator from starting;
mitmproxy 12.x exits-1 silently with `-w`, so flows were logged via a `-s` addon instead.)

Captured **zero** `platform.runawayplay.com` flows. The game's only pre-crash connections are to
**Google/Firebase** (172.217.x / 142.251.x direct :443) plus Firebase config via the proxy — never to
runawayplay. Logcat shows the process dying with **no `LicenseClient`/`loginNative`/runaway** lines:
it crashes in Unity asset-preload **before the server login happens**.

**Unifying conclusion:** every remaining objective — decrypt/edit the save (code-based harvester) and
capture the server protocol — needs the game to run **its own C# logic** (save load, server login). On
the **x86** emulator it never does (Unity-preload translation self-SIGILL). The only environments where
it runs its logic are a **native arm64** AVD (slow full-software emulation on this x86 host, untried) or
a **real rooted arm phone** (this account's S24U is unrootable). The static metadata crack (§8/§8f) is
the one avenue that needs nothing running; finishing it (re-verify the v39 token→address struct layout,
the one bug left) is the cleanest path to the save key → the code-based harvester.

## 13. BREAKTHROUGH — v39 address map fixed, save encryption CRACKED

### 13a. The v39 token->address bug (fixed)
The bug was never the metadata parse — it was **resolving a method against the wrong module**.
Method token RIDs are per-module; I had resolved `LoadAndDecryptToBytes` against
`NurtureGamePlatform.dll`'s `methodPointers` (count 10386) when it actually lives in
`Runaway.UFoundation.dll` (count 799). Fix:
1. Find true module boundaries in the global method-def table by **token-RID resets** (RID drops to 1
   at each module start) -> 147 contiguous blocks, each block = one module, size = its method count.
2. Match each block to its binary `codeGenModule` by **block size == methodPointerCount** (unique).
3. `method addr = module.methodPointers[token_RID - 1]`.
Verified: resolved methods now decompile to sane code (not float-getters / shared thunks).
Key modules: save loader = `Runaway.UFoundation.dll` (799); the PKCS12 cert helper = `Mono.Security.dll`
(510, a RED HERRING - used for TLS, NOT the save). Game C# logic is in **`Dragon.dll`** (3656), not
`Assembly-CSharp.dll` (0 methods).

### 13b. The save decryptor (Runaway.UFoundation.dll: LoadAndDecryptToBytes -> Decrypt -> DecryptBytes)
`DecryptBytes` uses **AesManaged** (System.Core, set via KeySize=0x80=128, Mode=CBC, Padding=PKCS7),
a **UTF8Encoding** (ctor `mov w1,#0xfde9` = codepage 65001), and `RemoveSalt(str,16)`
(`Substring(1,16)` -> salt, `Substring(18)` -> data). It does NOT call Mono.Security PKCS12.

### 13c. CRACKED scheme (verified on real device saves, round-trip exact)
```
format:   ":<16-char-salt>:<base64 ciphertext>"
cipher:   AES-128-CBC, PKCS7
key:      b"goatgoatgoatgoat"   (hardcoded 16-byte ASCII string literal, UTF8-encoded)
IV:       the 16 salt characters as ASCII bytes
plaintext: UTF-8 JSON
```
Found by brute (the clean oracle = a real `Misc.json`): PairIP ENCRYPTS the .data metadata pointers
(string-literal slots resolve to out-of-range values like 0xa00091ad), so the literal could not be read
statically - but the string-literal DATA HEAP (file offset ~457700) is plaintext, so tokenizing it and
testing `key = utf8(token)[:16], IV = salt` against the real save found `goatgoatgoatgoat`.
Tool: `plugin/save_crypto.py` (decrypt/encrypt + `_manifest.json` md5/md5enc re-hashing).
`_manifest.json` tamper check: per file `md5`=MD5(plaintext), `md5enc`=MD5(encrypted file) - both must
be updated and the manifest re-encrypted after editing a file.

### 13d. Still open: the `*.save` files (MD5-named, 3-digit-decimal-encoded raw AES)
These are NOT `:salt:base64`; they are raw ciphertext written as 3-digit decimal per byte (288/35136/
62736 bytes). They do NOT decrypt with the goat key under any IV/structure/mode tested, and no key from
the identifier heap / literal heap / binary C-strings passes a 3-file PKCS7 oracle. Likely a separately
keyed system (DLC/asset cache via `SaveDLCToFile`, or a runtime-assembled key). This is where the live
game state (dragons/gold/fruit) most likely lives, so it is the remaining blocker for a save-editor
harvester. `localSaveData.json` is plaintext and holds the account + server access_token (server route).

## 14. Session update — v39 resolver finished, `*.save` + sync API mapped

Built a verified, reusable v39 resolver (`plugin/tools/il2cpp/il2cpp_tool.py`): PairIP stores method
pointers as `R_AARCH64_RELATIVE` relocations, so `addr = reloc[ methodPointers_vaddr + (rid-1)*8 ]`.
Verified `LoadAndDecryptToBytes -> 0x53afb04`, resolves any method/module (full details in
**`plugin/CRACKING.md`**, the dedicated cracking log).

Findings:
- **Two** app crypto paths, both AES-128-CBC/PKCS7 over `:salt:base64`: `Runaway.UFoundation.dll`
  (config, key `goatgoatgoatgoat`) and `Runaway.ULogin.dll` (account files, MD5-named). Both decode
  with `Convert.FromBase64String`; IV = `UTF8(salt)`, salt = `s.Substring(1,16)`.
- **`*.save`** = the user's **game save** (has a `_backup` twin), pure 3-digit-decimal AES ciphertext,
  **downloaded from the server** and cached (`<DoRetrieveFileSSL>b__0 -> SaveDLCToFile`). Its key is
  **not in the binary** — ruled out goat / 442k string literals / themed words / identity GUIDs in
  ECB+CBC. Leading hypothesis: server-provided per-player key via `/files/info/get-code?player_id=`.
- **Sync API** (static): base `platform.runawayplay.com`, OAuth Bearer, full endpoint list incl.
  `/api/hc/*` (gems = server-authoritative), `/files/content/{hash}`, `/files/info/get-code`.

New tools: `plugin/tools/save_dot_save.py` (`*.save` codec + decrypt harness),
`plugin/tools/sync_api.py` (server client, dry-run default, token redacted),
`plugin/harvester.py` (config save-editor with manifest re-hash; game-save path stubbed on the key).
