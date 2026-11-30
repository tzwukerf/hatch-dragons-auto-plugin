# Hatch Dragons — APK reverse engineering notes

Static analysis of `com.runawayplay.dragons` **v1.7.1** (pulled from the phone with adb into `apk/`,
git-ignored). It's a **Unity IL2CPP** build: C# is compiled into `lib/arm64-v8a/libil2cpp.so`
(≈113 MB) with all names/strings in `assets/bin/Data/Managed/Metadata/global-metadata.dat` (≈15 MB).
Everything below comes from strings in that metadata — no running the game, no decryption.

## Bottom line

**The idle sim is local. There is no server API to harvest gold / fruit / eggs.**

The only Dragon-specific server classes are `Data/Server/DragonAccountProvider.cs` and
`Data/Server/DragonPublicData.cs` (account linking + the public profile friends see). Game state is
held on-device:

| Evidence (count in metadata) | Meaning |
|---|---|
| `LocalSave` ×20, `SaveData` ×16, `PersistenceManager` ×8, `SaveGameAsync` ×5 | On-device save system |
| `TimeCheated` ×8, `GetCheatedDateTime` ×1 | **Client-side** anti-clock-cheat (detects time skips locally, not server-verified) |
| no `/save` `/state` `/inventory` `/progress` `/sync` `/economy` endpoints | No server call carries the sim state |

So gold, fruit, eggs, habitats and breeding are simulated and saved on the device. Collecting them
sends **nothing** to a server — unlike the isekai game, where every action was a websocket RPC.

## The backend that *does* exist

Base URLs (from metadata): `https://platform.runawayplay.com` (prod),
`https://platform-staging.runawayplay.com`, `https://portal.runawayplay.com` (account web).
This is Runaway's shared platform — the same host serves `/catcafe/`, `/flutter/`, `/splash/`,
`/starlight/api/store` for their other games. Auth is token-based: `/api/loginNative` →
`accessToken` + `refreshToken` + `tokenExpireTime`, device-bound (`findByDeviceId`, `deviceId`),
sent back as an `Authorization` / `AuthenticationToken` header.

### Endpoint templates (`{0}` = base URL)

```
/api/loginNative/                     login, returns access/refresh tokens
/api/session/                         session
/api/user/                            user record
/api/user/findByDeviceId/             device-bound account lookup
/api/account/add/                     link account
/api/account/delete-personal-data/    GDPR delete
/api/hc/initialise/  /hc/earn/  /hc/spend/   HARD CURRENCY (gems) — server-authoritative ledger
/api/counter/increment/  /api/counter/value/ server counters (events / milestones)
/api/coupon/redeem/                   promo codes
/api/mailbox/  /mailbox/create/  /mailbox/read/   gifts / mail
/api/social/  /social/code/  /social/friends/  /social/friends/link/  /social/remove-friend/  /social/set-display-details/
/api/subscribe/                       push / newsletter
/api/news/   /api/v2/game-info/global-news/   /api/settings/
/api/v2/iap/check-transaction/  /iap/close/  /iap/confirm/{android,apple,amazon}/   store purchase validation
/api/v2/help_center/{1}/categories/{2}/{3}    Helpshift
```

**What's server-side:** login, gems (hard currency), IAP, mailbox, friends, coupon codes, event
counters, news/settings. **What's not:** the actual farm — gold, fruit, eggs, habitats.

Note gems go through `/api/hc/*`, so they're validated server-side — you can't mint them by editing
the local save, and `earn` almost certainly needs a server-issued reason token.

## Why we can't decrypt the traffic (and why it wouldn't help the harvester)

- **No stored TLS keys to patch.** Keys are negotiated per-connection (ephemeral ECDHE); nothing
  static to extract/replace.
- Decrypting needs code **inside** the process: Frida to dump session keys or defeat a MITM cert
  check. Unity bundles BoringSSL in `libil2cpp.so` and ignores `SSLKEYLOGFILE`.
- The app ships **PairIP** (`libpairipcore.so`) anti-tamper, so a re-signed/patched APK likely
  won't launch.
- The phone (S24U, unrootable) and the Google Play Games PC build (crosvm, no root/adb) both block
  injection. Only a **rooted Android Studio emulator + Frida** could do it.
- Even if decrypted: the traffic is login + gems + mail + IAP, **not** harvest commands. It can't
  drive the idle sim.

## Save file format (what "playing offline" would have to edit)

Files in `/sdcard/Android/data/com.runawayplay.dragons/files/` (adb-readable on this Samsung, no root):

| File | Format | Holds |
|---|---|---|
| `localSaveData.json` | **plaintext JSON** | account id, username, `access_token`/`refresh_token` (login only — no gameplay) |
| `FoundationUserData.json`, `NurtureLocalSettingsData.json` | plaintext JSON | settings (graphics, zoom, notif toggles) |
| `*.save` | decimal-encoded bytes → **AES ciphertext** (entropy 7.99) | the real farm state (gold, gems, creatures, rates, timers, eggs, bond) |
| `Misc.json`, `_manifest.json` | `:<16-digit salt>:<base64 AES>` | misc state + the **MD5 tamper manifest** of the encrypted saves |

Crypto confirmed in metadata: `RijndaelManaged` / `AesManaged`, `Rfc2898`/`DeriveBytes` (PBKDF2),
`CreateEncryptor`/`GenerateIV`, wrapped by the game's `NewEncryptor` / `FinalEncrypt` / `FinalDecrypt`
/ `LoadAndDecryptToBytes`, with `CalculateLocalFileMD5Encrypted` / `DoesFileMD5MatchEncrypted` as the
tamper check. Each save has a random per-file salt; the key/IV derivation lives in native code.

**Static key extraction is not viable here:** metadata is **v39** (newer than public Il2CppDumper
supports), the app ships **PairIP**, and the binary holds ~4,600 decoy hex/base64 constants with no
way to tell a key from an asset hash without the code path. Confirmed attempted.

**The only reliable way to get the key + format is dynamic:** run the game where code injection is
possible (a rooted Android emulator — the phone is an unrootable S24U) and hook `FinalDecrypt` /
`NewEncryptor` with Frida. Then the game's own functions decrypt/encrypt for you and the key never
has to be reverse-engineered by hand. PairIP may resist on an emulator but there are known bypasses
and full device control.

## Dynamic attempt: rooted emulator + Frida (blocked by PairIP)

Set up and tried (all working except the last mile):
- API 34 `google_apis` x86_64 AVD, booted headless in WSL via KVM; `adb root` works (uid 0).
- frida-server 17.28.1 (x86_64) running as root; host Frida connects and lists processes.
- Game installed from the pulled split APKs; **runs without Frida**, loads `libil2cpp.so` /
  `libunity.so` / `libpairipcore.so`.

Two PairIP walls stop the hook:
1. **License check** (`com.pairip.licensecheck`) fails on a non-Play image → dialog *"Check that
   Google Play is enabled"*, then the process **exits in ~2 s**. The rootable `google_apis` image
   has no Play Store, so there's no live process to attach to.
2. **Anti-Frida**: spawning under Frida **SIGSEGVs early** in an anonymous code region (libpairipcore
   anti-tamper), before `libil2cpp.so` even loads. (Compounded by arm64-on-x86_64 translation, which
   makes Frida instrumentation fragile.)

The catch-22: the rootable image has no Play Store (license fails); the Play Store image can't be
`adb root`-ed (no frida-server). Breaking through needs a full PairIP bypass — Magisk-rooting a Play
image + Zygisk stealth Frida (and still likely failing Play Integrity on an emulator), or statically
patching `libpairipcore` + re-signing (which PairIP's own integrity check is built to catch). That is
a serious, uncertain project, not a configuration step. A **real rooted ARM phone** would avoid the
translation issue and the Play-integrity problem, but this account's phone is an unrootable S24U.

## Rooted Play emulator — how far it got (and the real blocker)

Second, much deeper attempt (all of this now works):
- **API 34 google_apis_playstore x86_64 AVD, Magisk-rooted** (rootAVD; su granted by tapping GRANT
  on the WSLg window — injected taps are filtered by Magisk, a real tap is required).
- **PairIP license check PASSES** — installed from the Play Store under the owning Google account
  (`LicenseClient: License check succeeded`). The license wall is beaten.
- **frida-server runs as root**, spawn works, host connects (incl. a hand-patched "stealth" server
  with the frida detection strings renamed).

Two anti-tamper walls remain, and the second is fatal for this host:
1. **PairIP anti-debug** — the instant frida's agent is in the process it SIGSEGVs (code init,
   before `libil2cpp`). Renaming frida's strings/port did **nothing** → detection is the **ptrace
   injection itself** (`TracerPid`), not names. Beating it needs gadget injection (repackage →
   breaks PairIP integrity) or patching obfuscated `libpairipcore` — out of scope.
2. **arm64→x86_64 translation crash** — even with **no** frida, the game self-SIGILLs ~5 s in, in
   `libunity.so` via `libnative_bridge_vdso.so`, on the `Loading.Preload` / `Loading.AsyncRe`
   thread. That is **Unity's engine asset-preload, which runs before any game C# code**. The save
   type is `NurtureGamePlatform.Data.NurtureGameSaveData`, loaded by the game bootstrap that runs
   *after* preload — so **the game dies before it ever loads or decrypts a save.**

### Stealth memory-read channel (works) vs. the dead end

Reading a **SIGSTOP-frozen** game's `/proc/<pid>/mem` as root is invisible to PairIP (no ptrace, no
`TracerPid`) — `plugin/tools/frida/memscan.py` does this. But there is nothing to read: the process
is frozen mid-Unity-preload, the save-load code never runs, and the account id / token / decrypted
state never appear in memory (confirmed across freezes at il2cpp+0.6s … +3.8s). Pushing the full
phone save set in makes no difference — the crash precedes the loader.

**Conclusion of the dynamic route:** on an **x86_64** host the game can't survive Unity preload, so
it never decrypts a save, so neither frida nor the stealth memory-read can capture the key. The only
way the game runs far enough is a **native arm64 emulator** (no translation) — which on an x86_64 PC
means slow full-software (QEMU TCG) emulation, uncertain but not yet tried. Failing that, the
**static crack** (metadata v39 + PairIP) is the remaining option. A real rooted arm64 phone would
make all of this straightforward; this account's phone is an unrootable S24U.

## Static crack attempt (Ghidra) — findings

- Built and ran **GhidraMCP** headless against Ghidra 12.0.4 (extension compiled, PyGhidra + MCP
  server working, serves MCP on 127.0.0.1:8081). Tooling is fully set up and reusable.
- **The crypto is standard managed AES** (`RijndaelManaged`, `Rfc2898`/PBKDF2) with wrappers
  `NewEncryptor` / `FinalEncrypt` / `FinalDecrypt` / `LoadAndDecryptToBytes`; the AES S-box
  (metadata 0x79b928), inverse S-box (0x80a708) and base64 alphabet (0x51dc8) are all in the
  **metadata**, not the `.so`.
- The on-disk `.text` is PairIP-encrypted (entropy 7.94), but the **55 MB `il2cpp` section is
  plaintext ARM64** — the real code, analysable.
- **Blocker — no symbols.** `global-metadata.dat` reports version 39 and its header is obfuscated:
  the table (offset,size) values are present but shuffled, and they do **not** reconstruct by
  permutation or consecutive-chaining. So Il2CppDumper can't label functions, and in Ghidra the
  crypto is unnamed code among thousands of functions with no constant to anchor on.
- Offline brute of `Misc.json` with common .NET AES password patterns (bundle id, "runawayplay",
  SHA256/PBKDF2 variants, salt-as-IV) — **no hit**. The PBKDF2 password must be read from code.

### Two viable ways to get the symbol (either needs more than 8 GB WSL RAM)

1. **Dynamic** (most promising, reuses our stealth channel): the IL2CPP runtime de-obfuscates the
   metadata and resolves method pointers in memory. From a SIGSTOP-frozen game, parse the
   `Il2CppClass` → `MethodInfo` tables in `/proc/<pid>/mem` to get `FinalDecrypt`'s address (name +
   `methodPointer` are both resident), then decompile just that function in Ghidra. Needs the
   emulator running alongside analysis — fits once WSL has 16 GB.
2. **Static**: reverse PairIP's metadata-header transform to rebuild a clean `global-metadata.dat`,
   then Il2CppDumper → symbols → targeted Ghidra decompile. Open-ended.

WSL currently caps at **8 GB** and the full 113 MB binary OOMs on load; raising `.wslconfig`
`memory=16GB` (then `wsl --shutdown`) unblocks both the emulator+Ghidra combo and loading the whole
binary. The 55 MB `il2cpp` section alone is extracted at `ghidra_work/il2cpp_section.bin`.

## How the game runs offline (why there's no free lunch)

It's a local idle sim. The `.save` stores every creature's production rate and a last-played
timestamp. On launch the game computes elapsed time, credits offline production **up to a cap**, and
advances egg/plant timers. So "offline progress" already happens on its own — opening the game banks
it. Automating *without the screen* means editing the save: decrypt → bump timestamp / set resources
/ complete eggs → recompute the `_manifest.json` MD5 → re-encrypt → write back, on a timer. That
needs the key (dynamic extraction above) and still has to satisfy `TimeCheated` and the server gem
ledger (`/api/hc/*`).

## Conclusion for this project

Automating "collect gold / fruit / hatch eggs" has to be done by **driving the screen** (adb
screenshot → OpenCV template match → tap), which is what `plugin/` does. There is no isekai-style
server API for it, and this is now confirmed by RE rather than guessed from traffic.

Platform APIs (login/gems/mailbox/counters) *are* reachable, but they're account/economy calls, not
gameplay, and gems are server-validated — out of scope for an auto-harvester.
