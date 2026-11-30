"""
alarms.py - Read the game's scheduled Android alarms over adb (no root).

Unity's notification plugin schedules an OS alarm (AlarmManager) for each pending
in-game notification when the app goes to the background, so `dumpsys alarm` lists
the times the game thinks something will be ready. We can't see *which* event each
one is (the title is in the pending-intent payload, and this account has the game's
notification channel muted), only *when* — the bot wakes at those times and reads
the screen to decide what to collect.

    from tools.alarms import next_alarms
    for t in next_alarms(dev, "com.runawayplay.dragons"):
        print(t)          # epoch seconds, future only, sorted

CLI:
    python plugin/tools/alarms.py           # list upcoming game alarms
"""
import re
import time

_ORIGWHEN = re.compile(r"origWhen (1\d{12})")


def next_alarms(dev, package: str, now: float | None = None) -> list[float]:
    """Future alarm fire times (epoch seconds), sorted, de-duped, for `package`."""
    now = time.time() if now is None else now
    out = dev.shell("dumpsys alarm")
    times = set()
    # each game alarm block ends with "... <package>}"; grab origWhen on lines mentioning it
    for line in out.splitlines():
        if package in line:
            m = _ORIGWHEN.search(line)
            if m:
                t = int(m.group(1)) / 1000.0
                if t > now:
                    times.add(t)
    return sorted(times)


def describe(times: list[float], now: float | None = None) -> str:
    now = time.time() if now is None else now
    if not times:
        return "no upcoming game alarms"
    lines = []
    for t in times:
        dt = t - now
        h, rem = divmod(int(dt), 3600)
        m, s = divmod(rem, 60)
        lines.append(f"  {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(t))}  (+{h}h{m:02d}m)")
    return "\n".join(lines)


if __name__ == "__main__":
    import pathlib
    import sys
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
    from adb import Device
    from config import load_config
    cfg = load_config()
    dev = Device(cfg.get("serial"), cfg.get("adb_path"))
    pkg = cfg.get("package") or "com.runawayplay.dragons"
    ts = next_alarms(dev, pkg)
    print(f"{len(ts)} upcoming alarm(s) for {pkg}:")
    print(describe(ts))
