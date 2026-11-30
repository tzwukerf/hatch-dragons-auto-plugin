# hatch-dragons-auto-plugin


An automatic dragon hatcher, gold collector, and fruit harvester. Events are covered as well.

> **ToS notice:** Automating a live game account may violate Google Play's or the game's terms of service. Use at your own risk.

## How it works

Unlike the isekai plugin, this one doesn't talk to the game server. There's no traffic capture for Hatch Dragons yet, and the Android build would need TLS and pinning work first. Instead it drives the game through **adb**: it takes a screenshot, finds known icons with OpenCV template matching, and taps them. This works the same on an emulator or a USB phone.

| File | Purpose |
|------|---------|
| `plugin/main.py` | CLI entry point (all commands below) |
| `plugin/adb.py` | adb wrapper: screenshot, tap, swipe, launch app (finds Windows `adb.exe` from WSL) |
| `plugin/vision.py` | Template matching (`find`, `find_all`, multi-scale, region limit) |
| `plugin/bot.py` | Step engine + scheduler that runs the tasks in `hd_config.json` |
| `plugin/hd_config.json` | Device serial, package, thresholds, and the **task definitions** |
| `plugin/templates/` | PNG crops of the things to tap (you capture these, see below) |

## Setup

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
```

You need an Android device that adb can see:

* **Google Play Games Developer Emulator** (the consumer Google Play Games app has no adb): serial `localhost:6520`, the default
* **BlueStacks / LDPlayer**: turn on ADB in their settings, then set `"serial"` (e.g. `127.0.0.1:5555`)
* **Phone over USB**: turn on USB debugging, then set `"serial"` to the id from `devices` (or `null` if it's the only device)

```bash
.venv/bin/python plugin/main.py devices                 # must say "device", not "offline"
.venv/bin/python plugin/main.py packages dragon --save  # store the game's package name (auto-relaunch)
```

## Capturing templates (one-time)

The tasks look for these images. Check what's missing with `templates`.

| Template | What to crop |
|----------|--------------|
| `gold_ready` | the coin bubble above a habitat when gold can be collected |
| `fruit_ready` | the ripe-fruit indicator on a farm/tree |
| `egg_ready` | an egg in the hatchery that's done incubating |
| `hatch_button`, `place_button` | buttons in the hatch, then place-dragon flow |
| `collect_button`, `ok_button`, `claim_button`, `close_x` | popups to dismiss (offline earnings, level up, ads offers...) |
| `event_icon`, `event_claim` | event button on the main screen, claim button inside it |

```bash
.venv/bin/python plugin/main.py grab                                   # -> plugin/screenshots/<time>.png
# open it in Paint, note the box of the icon (x, y, width, height), then:
.venv/bin/python plugin/main.py crop plugin/screenshots/<time>.png gold_ready 412 280 48 48
.venv/bin/python plugin/main.py match gold_ready                       # check it's found on the live screen
```

Tips: crop tight, around the unique part of the icon (not a timer or number that changes). If `match` finds false hits, raise `threshold`. If it misses real ones, lower it or capture a second variant (e.g. `gold_ready_2`) and add it to the step's list.

## Running

```bash
.venv/bin/python plugin/main.py once gold --dry-run   # log what it would tap, tap nothing
.venv/bin/python plugin/main.py once hatch
.venv/bin/python plugin/main.py run                   # loop every enabled task on its interval (Ctrl+C stops)
.venv/bin/python plugin/main.py run gold fruit        # only these
```

Before each task the `popups` task runs to clear dialogs. If `package` is set and the game isn't in the foreground, the bot relaunches it.

## Scheduled (windowless) mode — `watch`

The game schedules an Android alarm (via Unity's notification plugin) for each pending
in-game notification — eggs finishing, the farm bushes being ready, etc. (the categories are
in `NurtureLocalSettingsData.json`: `EggNotif`, `SproutsNotif`, `FlowerNotif`, `CoreNotif`).
We can read those alarm **times** over adb with no root:

```bash
.venv/bin/python plugin/main.py alarms        # list the game's upcoming scheduled alarms
```

`watch` uses them: it sleeps until the soonest alarm (or the `gold_floor_s` fallback, whichever is
first), wakes the screen, brings the game to the foreground, collects whatever's on screen, then
sends the game to the background and sleeps again. You set the cadence and walk away — the phone
does the work with the screen on; you don't watch it.

```bash
.venv/bin/python plugin/main.py watch --plan          # print the next wake time and exit
.venv/bin/python plugin/main.py watch --dry-run        # one cycle, log only
.venv/bin/python plugin/main.py watch                  # run for real (Ctrl+C stops)
```

Why alarm-driven and not a save editor: the game state (`*.save`) is **AES-encrypted** with a
`_manifest.json` MD5 tamper check, the key is only in native code, and editing the save is
cheating the `TimeCheated` / `/api/hc` server checks — see `plugin/reverse_engineering.md`.
The alarm times tell us *when*; the screen tells us *what* (the alarm entry doesn't name the
category, and this account has the game's notifications muted so nothing posts to read). So `watch`
wakes on the schedule and decides actions from the screen.

| Config key | Meaning |
|---|---|
| `gold_floor_s` | Harvest at least this often even with no alarm (gold accrues continuously), default 2h |
| `schedule_tasks` | Tasks `watch` runs each wake, in order (default `gold`, `fruit`, `hatch`) |
| `background_after` | Press Home after each harvest so the game re-schedules its alarms |

## Tasks (`hd_config.json`)

Each task has an `interval` (seconds, `null` = only when called) and a list of `steps`. Step types are `tap`, `wait_tap`, `tap_all`, `swipe`, `sleep`, `back`, and `run`; the full reference is in `plugin/bot.py`. If your habitats don't all fit on one screen, add `swipe` steps between `tap_all` steps to pan across the map. For example:

```json
"gold": {"interval": 60, "steps": [
    {"tap_all": ["gold_ready"]},
    {"swipe": [900, 600, 200, 600], "ms": 500},
    {"tap_all": ["gold_ready"]},
    {"swipe": [200, 600, 900, 600], "ms": 500}
]}
```
