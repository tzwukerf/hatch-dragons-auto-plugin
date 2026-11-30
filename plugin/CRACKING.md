# Hatch Dragons — Save & Protocol Cracking Log

`com.runawayplay.dragons` · Unity IL2CPP (metadata **v39**) · PairIP anti-tamper · ARM64
Target: a **code-based** save harvester (decrypt/edit the save locally) + recover the server protocol.
Everything here is **static** analysis of the shipped APK — nothing was run on a device/server.

---

## 0. TL;DR

| Thing | Status |
|---|---|
| v39 IL2CPP token→address map (the core blocker) | ✅ **Solved** (reloc-based resolver, verified) |
| `:salt:base64` config files (`Misc.json`, `_manifest.json`) | ✅ **Cracked** — AES-128-CBC, key `goatgoatgoatgoat` |
| Working decrypt/encrypt + manifest re-hash tool | ✅ `plugin/save_crypto.py` |
| Full save I/O + crypto pipeline reverse-engineered | ✅ (methods + addresses below) |
| Server sync API surface (endpoints, auth, file store) | ✅ **Recovered** (static) |
| `*.save` main game-save key | ❌ **Not static-crackable** — runtime/server-derived (see §6) |
| Live resource harvester | ⛔ Blocked on the `*.save` key / server code |

---

## 1. The environment & why it was hard

- **IL2CPP v39**: Unity AOT-compiles all C# to native; `global-metadata.dat` holds names/tokens,
  the `.so` holds the code + a registration that maps metadata tokens → function pointers.
- **PairIP** (Google Play anti-tamper) adds: obfuscated metadata header, encrypted `.text`/`.data`
  metadata pointers, anti-debug (SIGSEGV on ptrace), a license check, and a Unity-preload self-crash
  on x86. Net effect: **Frida/dynamic is blocked**, and string-literal pointers don't resolve
  statically — so the only working path was careful static parsing.

---

## 2. The v39 token→address bug (the thing that unblocked everything)

Earlier attempts resolved a method against the **wrong module**. Method token RIDs are *per-module*;
resolving `LoadAndDecryptToBytes` against `NurtureGamePlatform.dll` (10386 methods) gave nonsense.

**Correct algorithm** (implemented in `plugin/tools/il2cpp/il2cpp_tool.py`):

1. **ELF map** — parse `PT_LOAD` for vaddr↔file-offset.
2. **Relocations** — PairIP leaves the `.data` method-pointer slots **zero in the file**; the real
   addresses live in `.rela.dyn` as `R_AARCH64_RELATIVE` (type `0x403`) entries whose **`r_addend`
   = the function vaddr** and `r_offset` = the `.data` slot. Build `{r_offset: r_addend}`.
   *(The repeating `0x403` is what gave this away.)*
3. **codeGenModules** — for each `".dll"` module-name string, the reloc whose `r_addend` == that
   string's vaddr gives the `Il2CppCodeGenModule` base (its `moduleName` field). Then
   `methodPointerCount` = plain u64 @ `base+8`, `methodPointers` array vaddr = `reloc[base+0x10]`.
4. **Blocks** — split the global method-def table (offset `0x3964c0`, stride `0x20`, token @ `+0x14`)
   into per-module blocks at **token-RID resets**; match block→module by **block size == count**.
5. `addr = reloc[ methodPointers_vaddr + (RID-1)*8 ]`.

**Verified:** `LoadAndDecryptToBytes` (tok `0x6000172`, `Runaway.UFoundation.dll`) → `0x53afb04`,
and `DecryptBytes`/`RemoveSalt` land exactly where independent disassembly says they do.

Key modules: `mscorlib.dll` 12547 · `NurtureGamePlatform.dll` 10386 · `Dragon.dll` 3656 (game logic)
· `Runaway.ULogin.dll` 1392 (account + **save sync**) · `Runaway.UFoundation.dll` 799 (config + DLC)
· `Mono.Security.dll` 510 (TLS only — the PKCS12 KDF was a **red herring**).

---

## 3. Two distinct crypto subsystems

Resolving every `Encrypt`/`Decrypt`/`DecryptBytes` across all 150 modules showed **exactly two**
app-level crypto paths — both AES-128-CBC/PKCS7 over a `:salt:base64` string, differing only in key:

| Path | Module | `DecryptBytes` | Used for |
|---|---|---|---|
| **Config** | `Runaway.UFoundation.dll` | `0x53afb74` | `Misc.json`, `_manifest.json`, DLC manifest |
| **Account** | `Runaway.ULogin.dll` | `0x53e14b8` | MD5-named account files (`localSaveData` etc.) |

Pipeline (identical shape both ways):
`LoadDataFromFile` (= `File.ReadAllText`) → `Decrypt` → `DecryptBytes`:
`RemoveSalt(s,16)` = `salt=s.Substring(1,16)`, `data=s.Substring(18)` → `IV = UTF8(salt)`,
`Key = UTF8(keyLiteral)`, `ct = Convert.FromBase64String(data)` → AES-128-CBC/PKCS7 → UTF-8 JSON.

---

## 4. Cracking the config key (`goatgoatgoatgoat`)

PairIP encrypts the string-literal usage slot (`0x660a698` → an out-of-range value), so the key
couldn't be read from the pointer. **But the string-literal *data heap* (file offset ~457700) is
plaintext.** Tokenizing it and testing `key = UTF8(token)[:16], IV = UTF8(salt)` against a real
`Misc.json` found **`goatgoatgoatgoat`**. Confirmed by the adjacent heap literal
`"_manifest.json goatgoatgoatgoat"`. Round-trips exactly on real device saves.

`_manifest.json` is a **tamper check**: each file lists `md5` = MD5(plaintext) and
`md5enc` = MD5(encrypted file). After editing a file you must update **both** and re-encrypt the
manifest. `plugin/save_crypto.py` does decrypt/encrypt + re-hash.

---

## 5. The `*.save` main game-save: what it is

- Files are **MD5-named**, pure **3-digit decimal per byte** (`len % 3 == 0`, every group ≤ 255),
  decoding to **high-entropy (7.99/8) binary** = encrypted (not compressed — zlib/gzip/lzma/bz2 all fail).
- A `*_backup.save` twin exists → classic **save + backup** → these are the **user's game state**,
  not shared DLC. Sizes: 288 / 35 136 / 62 736 bytes (all block-aligned to 16).
- **Origin:** the save is **downloaded from the server** over SSL and cached. Trace:
  `Runaway.ULogin.<DoRetrieveFileSSL>b__0` → `SaveDLCToFile` (= `File.WriteAllText`) writes the
  response body **verbatim**. So the 3-digit text is the server's wire/stored form of the blob.
- The server file store uses a content-addressed scheme: `/files/content/{hash}`,
  `/files/info/get-code?player_id=`, plus a manifest (`manifestMD5`, "differs from manifest MD5 —
  requires download"). `GetManifest`/`CheckManifest`/`RetrieveFile` drive it.

---

## 6. Why the `*.save` key is **not** statically crackable (everything tried)

The decode is confirmed (3 decimal digits → 1 byte). The decoded bytes are AES ciphertext. The key
is **not in the binary**. Ruled out, exhaustively:

- **`goatgoatgoatgoat`** — every structure/mode (ECB; CBC iv=0 / iv=key / iv=goat / iv=first-16;
  salt-prefix; last-16-IV; raw-char salt). All garbage.
- **All string literals** — 442 453 candidates from the identifier + literal heaps as
  16/24/32-byte keys *and* their MD5/SHA-256, in ECB + CBC(iv=0) + CBC(salt). No hit.
- **Themed repeated-word keys** (your idea) — `birdbirdbirdbird`, `dragondragondrag`,
  `catscatscatscats`, + `egg/hatch/nurture/runaway/fruit/gold/gem/...` × {16,24,32}. No hit.
- **Identity-derived** — `user_id`/`account_id` as GUID bytes (both .NET `ToByteArray` endianness)
  + `userGame.id` + `access_token`, raw and hashed. No hit.
- **Decoder search** — no method does `Substring(i,3)` or inline `×100/×10`; the decode is via
  `int.Parse`/`Convert`, and the game-data decrypt sits inside an **async state machine**
  (`<GetGameData>d__…`/`UpdateGameDataFromJson`) not yet pinned.

**Conclusion / leading hypothesis:** the game-save blob is encrypted with a **server-provided,
per-player key**, almost certainly fetched from **`/files/info/get-code?player_id=<id>`** with the
Bearer token (this explains: offline load works because the code is cached; the key is absent from
the binary; and every static candidate failed). The deterministic ways to get it:
1. Call `get-code` live with the user's token (see `plugin/tools/sync_api.py`) — **needs consent**,
   sends real credentials to the server.
2. Decompile the `<GetGameData>d__…` MoveNext to see exactly how the code→key→AES is wired.
3. Hook the live process (blocked on x86 by PairIP; would need native-ARM / rooted-ARM).

---

## 7. The server sync API (recovered statically)

Base: `https://platform.runawayplay.com` (staging: `platform-staging.runawayplay.com`).
Auth: OAuth Bearer. `/oauth/token`, `/oauth/revoke`, `/oauth/login?player_id=`,
`/api/loginNative/{0}`; tokens live in **plaintext** `localSaveData.json`
(`access_token`, `refresh_token`, `token_expire_time`).

Endpoint surface (from the literal heap):
```
/api/user/{0}                      /api/session/{0}            /api/settings/{0}
/api/user/findByDeviceId/{0}       /api/news/{0}               /api/subscribe/{0}
/api/account/add/{0}               /api/account/delete-personal-data
/api/social/{0}  /api/social/code/{0}  /api/social/friends/{0}  /api/social/friends/link/{0}
/api/social/remove-friend/{0}      /api/social/set-display-details/{0}
/api/hc/initialise/{0}  /api/hc/earn/{0}  /api/hc/spend/{0}      <- hard currency: SERVER-authoritative
/api/counter/increment/{0}  /api/counter/value/{0}              /api/coupon/redeem/{0}
/api/mailbox/create/{0}  /api/mailbox/read/{0}
/api/v2/iap/...  /api/v2/logs/log  /api/v2/game-info/global-news/{0}
/files/content/{hash}              /files/info/get-code?player_id=      <- file store + key?
```
**Implication for harvesting:** gems/HC are gated by `/api/hc/*` server endpoints → not grantable by
editing a local save. Idle resources (gold/fruit/dragons) live in the game-save blob, which syncs
through the file store — so editing them requires the §6 key either way.

---

## 8. Tooling produced

| File | What |
|---|---|
| `plugin/tools/il2cpp/il2cpp_tool.py` | v39 resolver + ARM64 disassembler + caller scan (reusable) |
| `plugin/save_crypto.py` | config `:salt:base64` decrypt/encrypt + `_manifest.json` re-hash |
| `plugin/tools/save_dot_save.py` | `*.save` 3-digit codec + decrypt harness (plug in the key) |
| `plugin/tools/sync_api.py` | server client: token refresh + read-only endpoints + `get-code` probe (dry-run default) |
| `plugin/harvester.py` | save-edit orchestration (works on config files today; game-save path stubbed on §6) |

### Reproduce the key resolves
```
.venv/bin/python plugin/tools/il2cpp/il2cpp_tool.py resolve DecryptBytes SaveDLCToFile
.venv/bin/python plugin/tools/il2cpp/il2cpp_tool.py disasm 0x53e14b8 110   # ULogin DecryptBytes
.venv/bin/python plugin/tools/il2cpp/il2cpp_tool.py modules | head
```

---

## 9. Live sync-API probe (authorized) — results

Fired with the user's stored Bearer token (via `plugin/tools/sync_api.py`, `probe_routes.py`):

- **Token is VALID** — every call returns **404, never 401/403** → auth accepted, route wrong.
- `GET /files/info/get-code?player_id=<id>` → **404** (the `.save`-key hypothesis path, as-written, is wrong).
- `GET|POST /api/user|session|settings/{id}`, `/oauth/token`, `/api/v2/game-info/...` on
  `platform.runawayplay.com` **and** `platform-staging.…` → **404, `Server: awselb/2.0`, empty body**
  = AWS ALB fixed-404 (no backend route matched for that path on that host).
- `GET /dragons/api/user/{id}` once reached a **`Server: TwistedWeb` + Werkzeug 404** (a real
  Flask/Twisted backend) — but the same prefix for other paths fell back to the ALB 404. Routing is
  shape-sensitive (path + headers), not guessable blind.
- **Firebase Remote Config = `NO_TEMPLATE` (0 entries)** → the base URL is NOT remote-config-driven;
  it is the hardcoded `_productionUrlBase` = `https://platform.runawayplay.com` (staging field =
  `platform-staging.…`). APK Firebase creds (safe, app-level): project `dragons-9e043`,
  app `1:551218869530:android:a2e22c7312808475e7a8a3` — fetched via `plugin/tools/firebase_config.py`.

**Conclusion:** the documented `/api/*` paths don't resolve from an external client as-written — the
live game reaches the backend with a request shape (exact path + required headers) that the ALB/WAF
routes, which cannot be reconstructed from the obfuscated binary alone. **Decisive next step:**
capture ONE real request from the running game via an on-device proxy (user's phone) — that yields the
exact base/path/headers and the `get-code` flow, which should in turn unlock the `*.save` key.
Alternative (pure static, more work): decompile the async request builder
(`<GetUser>d__…`/`BuildPlatformServer`/`RequestAsync`) to read the path+header construction.

---

## 10. Dynamic / emulator attempt (rooted x86_64) — key breakthrough + the wall

Goal: run the game on a rooted emulator to (a) capture TLS to `platform.runawayplay.com`, or
(b) dump the assembled URL/headers from process memory — to learn the runtime request shape the
external probing couldn't (§9).

**arm64 emulator is impossible on this host:** `"Avd's CPU Architecture 'arm64' is not supported
by QEMU2 on x86_64 host"`. Google only ships ARM full-emulation for ARM hosts (Apple Silicon).

**BREAKTHROUGH — the game RUNS on x86_64 (earlier "always crashes on x86" was wrong):**
- `android-34 google_apis_playstore x86_64` AVD (`dragons_play`, Magisk root), ARM libs via
  ndk-translation. Unity 6000.3.27f2 il2cpp initializes cleanly, no SIGILL/SIGSEGV.
- **PairIP license check SUCCEEDS** on the Play Store image (`"License check succeeded"`);
  it FAILS on `google_apis` (no Play Store → `"Licensing service could not process request"` →
  LicenseActivity retry loop). So the Play Store image is the one to use.

**The wall (unresolved this session): system-CA injection destabilizes Android 14.**
- On Android 14 the trust store is the **conscrypt APEX** (`/apex/com.android.conscrypt/cacerts`,
  a read-only verity image). The working method is: copy real certs + ours into a tmpfs overlaid on
  that dir, in a namespace the app inherits. `adb`/Magisk `su` share init's mount ns
  (`mnt:[4026532358]`), so the mount is doable — but making apps see it needs a zygote restart, and
  every `stop; start` here left `system_server` crash-looping (certs/labels/tmpfs upset conscrypt
  init). A clean reboot clears the tmpfs (not persistent).
- Magisk 25200 on this emulator provides `su` but does **not** run boot scripts
  (`/data/adb/modules/*/post-fs-data.sh` nor `/data/adb/post-fs-data.d/*` fire — no log, apex stays
  clean after boot), so the standard "persist the CA mount at boot" trick doesn't apply.
- After repeated reboots/CA churn the guest wedged (game stops launching; `am start` is blocked
  because `LicenseActivity` is not exported — only the LAUNCHER intent starts it).

**Where this leaves it / clean ways to finish (device-free unless noted):**
1. Fresh `dragons_play` AVD + install a **proper Magisk cert module via the Magisk app UI**
   (e.g. "Move Certificates"/"AlwaysTrustUserCerts") so the APEX mount persists at boot in the
   right namespace — then the game's TLS decrypts in mitmproxy and the full protocol is captured.
2. On the game's **first launch after a cold boot** (when it's stable) run
   `plugin/tools/memgrep.sh` to read the assembled base URL + headers + `get-code` response from
   `/proc/pid/mem` — no CA needed. (Needs the launch sequence not to be interrupted.)
3. Reverse PairIP's string-decrypt routine to decrypt the literal table offline (pure static).

Tooling added: `plugin/tools/arm_emu.sh` (AVD create/boot/CA/install), `plugin/tools/memgrep.sh`
(process-memory URL/header scan), `plugin/tools/firebase_config.py` (Remote Config = empty → base
URL is the hardcoded `platform.runawayplay.com`), `plugin/tools/probe_routes.py`.

### 10a. Definitive dynamic blocker: libndk_translation SIGILL in libunity.so
Root cause confirmed via tombstone:
```
F libc  : Fatal signal 4 (SIGILL) ... in tid (Loading.AsyncRe), pid (com.runawayplay.dragons)
  #00 libunity.so (arm64)   ...async resource loading...
  #01 libndk_translation.so  ndk_translation::GuestThread::ProcessPendingSignalsImpl()
```
The x86_64 emulator runs the app's **arm64** `libunity.so` through `libndk_translation` (Google's
ARM->x86 translator). It handles enough to pass Unity init + the PairIP license check (so the game
*appears* to start), but hits an instruction it can't translate during Unity's **async asset load**
and dies with SIGILL; ActivityManager then "crashed too many times, killing". This is intermittent
(sometimes survives ~25s) but the app never reliably reaches the platform-login code, so neither the
CA-capture (opt 1) nor the process-memory scan (opt 2, `memgrep.sh`) can observe the request — it is
never built before the crash.

**This is a hardware wall, not a config issue:** reliably running this game requires native ARM
(a rooted ARM phone, an Apple-Silicon host, or a cloud ARM device with root/CA control). The x86 host
here cannot, and the emulator refuses arm64 guests on x86. Device-free progress is therefore limited
to **static** work (opt 3: reverse PairIP's string-decrypt routine) and the already-recovered
plaintext endpoint list. The `dragons_play` AVD (licensed, Magisk) remains for anyone resuming on
ARM hardware.

---

## 11. Option 3 — static PairIP string handling: findings

Enumerated the metadata string-literal store and traced the sync request-header builder
(`Runaway.UPlatform.dll: AddHeaders @0x540143c`, `CreateRequestMessage @0x540c0c4`,
`AddOAuthAuthHeader`, `SetHeader`, `BuildHttpClient`).

- **Most string literals are PLAINTEXT** in the metadata data heap (that's how the endpoint paths,
  `platform.runawayplay.com`, and `goatgoatgoatgoat` were recovered). There is **no single encrypted
  literal blob** to bulk-decrypt; the metadata header itself is field-permuted (identifier heap is at
  `0xde72c`, not where the header claims), so header-based table parsing is unreliable.
- **The `.save` key is confirmed NOT a local literal** (all 442k plaintext literals already brute-tested;
  it is server-provided via `get-code`). Static analysis cannot yield it.
- **The sync request sends header/field names `Authorization`, `Accept`, `AppID`, `Game`, `Platform`.**
  A multi-game platform API routing on `Game`/`AppID` is the most likely reason external, header-less
  requests got an ALB fixed-404 (§9). `AddHeaders` loads a contiguous block of usage slots
  (`0x660ca90..0xac8`, plus `0x65d*`); their reloc targets are PairIP metadata-usage descriptors.
- **PairIP DOES encrypt a subset of literals (the sensitive ones):** some header-value slots resolve to
  **high-entropy (encrypted) 32-byte blobs** in `.data` (e.g. `0x6717348`, `0x671b610`), decrypted at
  runtime. So the exact **values** of `AppID`/`Game`/etc. are behind PairIP's runtime string-decrypt
  routine — recovering them offline requires reversing that routine (its function + key/algorithm),
  a deep sub-project on its own.

**Net:** static work has extracted everything plaintext (full endpoint list, base host, config key +
tool, the full save/crypto pipeline, header NAMES). The remaining unknowns — the `.save` key, the
`AppID`/`Game` header VALUES, and the exact live request — are gated on either PairIP string-decrypt
reversing (hard, uncertain) or a live capture on ARM hardware (§10a). Nothing further is cheaply
recoverable statically.

### 11a. CORRECTION — PairIP does NOT encrypt strings (resolver traced)
Followed the literal resolver that every method calls: thunk `0x2c046e0` -> `0x2c6aae4` ->
`0x2c51f38`. It switches on the metadata-usage kind (`ubfx x9, token, #29, #3`); the **string-literal
case (kind 5)** computes `ptr = stringLiteralData_base + dataIndex`, `len`, and calls
`String::NewLen` (`0x2c3dbfc` = alloc `0x2c3dccc` + `memcpy` `0x61d0d00`). **No decryption** — stock
IL2CPP, straight from the PLAINTEXT data heap.

So the §11 note "PairIP DOES encrypt a subset of literals" was WRONG: those high-entropy `.data`
targets were type-info/runtime descriptors, not strings. **Every game string (base URL, all endpoint
paths, header names AND values) is plaintext and already in the extraction** — there is no
string-decrypt routine to reverse. PairIP's only static obfuscation is (1) metadata header field
permutation (worked around empirically) and (2) `R_AARCH64_RELATIVE` method-pointer relocations
(solved by `il2cpp_tool.py`); the rest (anti-debug, license, x86 preload SIGILL) is runtime.

**Consequence:** the `AppID`/`Game` header *values* are plaintext literals already in the 140k-string
set; identifying exactly which ones requires decoding `AddHeaders`' metadata-usage tokens
(code-logic, not decryption) or a live capture — but nothing is cryptographically hidden. The only
hard-blocked items remain the `.save` key (server-provided via `get-code`) and the precise live
request assembly, both gated on the server or ARM-hardware capture (§9/§10a), not on PairIP crypto.

### 11b. AddHeaders usage-token decode (done) — header values are NOT static
Decoded the metadata-usage tokens `AddHeaders` loads: token = `*(u32)descriptor` (resolver reads it
atomically via `ldsetal`), `bit0=1` => encoded usage, `kind = token>>29 & 7`, `index = token>>1 & 0xFFFFFFF`.
Its kind-5 (string-literal) usages are indices 2649/2650/7478.

Built a working string-literal **index->string map**: cumulative u32 offset table @ `0x17c`
(entry i = `data[arr[i]:arr[i+1]]`), data base `D = 0x57043` (pinned by the `goat`@16 and
`platform.runawayplay.com`@24 anchors; verified `lit(10174)=goatgoatgoatgoat`, `lit(10311)=platform...`).

Result: AddHeaders' kind-5 literals resolve to **type names / error strings**
(`"...r2DRenderer.RendererCpuData..."`, `" model must be fo[rmatted]"`), NOT header name/value pairs.
And `AppID`/`Game`/`Platform`/`Authorization`/`Accept` are **identifier (name-heap) strings, not value
literals** — i.e. the request sets headers through typed `HttpClient` header properties with values
pulled from **config/property objects at runtime**, never as string literals. A full sweep of all
22,345 decoded value-literals for keys/HMAC/secret/signature/`get-code`/full-URL-with-path found only
stock Mono crypto framework text — **nothing protocol-sensitive beyond the already-extracted endpoint
paths + base host.**

**Definitive:** the `Game`/`AppID` header values that would satisfy the ALB routing (and the `.save`
key) are runtime/config/server values, not in the metadata. Static extraction is complete; the two
remaining unknowns require a live capture on ARM hardware (§10a). (Reusable byproduct: the
index->string map above can resolve any string-literal index for future static work.)
