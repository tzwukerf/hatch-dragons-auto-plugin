"""
netwatch.py - No-root network monitor for one Android app over adb.

Polls /proc/net/{tcp,tcp6,udp,udp6} on the phone, keeps only sockets owned by the
app's uid, and logs every connection that opens or closes (with reverse DNS),
so you can line up "I tapped X" with "the game talked to Y". It can't see payloads.
BYTES lines are phone-wide Wi-Fi/mobile traffic per poll: they catch requests sent over
connections that were already open (keep-alive), but include other apps, so keep the phone quiet.

    python plugin/tools/netwatch.py                 # until Ctrl+C
    python plugin/tools/netwatch.py --minutes 10 --log plugin/responses/netwatch.log
"""
import argparse
import ipaddress
import pathlib
import socket
import subprocess
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from config import load_config  # noqa: E402
from adb import Device  # noqa: E402

TCP_STATES = {"01": "ESTABLISHED", "02": "SYN_SENT", "06": "TIME_WAIT", "08": "CLOSE_WAIT",
              "04": "FIN_WAIT1", "05": "FIN_WAIT2", "07": "CLOSE", "09": "LAST_ACK", "0A": "LISTEN"}
_dns: dict[str, str] = {}


def hex_ip(h: str) -> str:
    b = bytes.fromhex(h)
    if len(b) == 4:
        return str(ipaddress.IPv4Address(b[::-1]))
    # tcp6: four little-endian 32-bit words
    ip = ipaddress.IPv6Address(b"".join(b[i:i + 4][::-1] for i in range(0, 16, 4)))
    return str(ip.ipv4_mapped) if ip.ipv4_mapped else str(ip)


def rdns(ip: str) -> str:
    if ip not in _dns:
        try:
            socket.setdefaulttimeout(2)
            _dns[ip] = socket.gethostbyaddr(ip)[0]
        except OSError:
            _dns[ip] = "?"
    return _dns[ip]


def snapshot(dev: Device, uid: str) -> tuple[dict[tuple, str], tuple[int, int]]:
    """Game sockets {(ip, rport, lport): state} and phone-wide (rx, tx) bytes on non-loopback interfaces."""
    out = dev.shell("cat /proc/net/dev /proc/net/tcp /proc/net/tcp6 /proc/net/udp /proc/net/udp6 2>/dev/null")
    socks = {}
    rx = tx = 0
    for line in out.splitlines():
        if ":" in line and "|" not in line and line.split(":", 1)[0].strip().isidentifier():
            name, data = line.split(":", 1)
            nums = data.split()
            if name.strip() != "lo" and len(nums) >= 9:
                rx += int(nums[0])
                tx += int(nums[8])
            continue
        f = line.split()
        if not f or f[0] == "sl":
            continue
        if len(f) < 8 or f[7] != uid:
            continue
        lip, lport = f[1].split(":")
        rip, rport = f[2].split(":")
        if int(rport, 16) == 0:
            continue
        key = (hex_ip(rip), int(rport, 16), int(lport, 16))
        socks[key] = TCP_STATES.get(f[3], f[3])
    return socks, (rx, tx)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--package", default=None)
    ap.add_argument("--minutes", type=float, default=0)
    ap.add_argument("--interval", type=float, default=0.5)
    ap.add_argument("--log")
    ap.add_argument("--min-bytes", type=int, default=400,
                    help="log phone-wide traffic per poll above this (catches requests on already-open connections)")
    args = ap.parse_args()

    cfg = load_config()
    dev = Device(cfg.get("serial"), cfg.get("adb_path"))
    pkg = args.package or cfg.get("package") or "com.runawayplay.dragons"
    uid = ""
    for line in dev.shell(f"dumpsys package {pkg}").splitlines():
        line = line.strip()
        if line.startswith(("userId=", "appId=")):
            uid = line.split("=", 1)[1].split()[0]
            break
    if not uid:
        raise SystemExit(f"package {pkg} not installed")
    logf = open(args.log, "a", encoding="utf-8") if args.log else None

    def emit(msg: str) -> None:
        line = f"{time.strftime('%H:%M:%S')} {msg}"
        print(line, flush=True)
        if logf:
            logf.write(line + "\n")
            logf.flush()

    emit(f"watching {pkg} uid={uid}")
    seen: dict[tuple, str] = {}
    last_counters = None
    hosts: dict[str, int] = {}
    end = time.time() + args.minutes * 60 if args.minutes else float("inf")
    try:
        while time.time() < end:
            try:
                now, counters = snapshot(dev, uid)
            except (RuntimeError, subprocess.TimeoutExpired) as exc:
                emit(f"adb error: {exc}")
                time.sleep(2)
                continue
            for k, st in now.items():
                if k not in seen:
                    ip, rport, lport = k
                    hosts[ip] = hosts.get(ip, 0) + 1
                    emit(f"OPEN  {ip}:{rport:<5} ({rdns(ip)})  lport={lport} {st}")
            for k in seen.keys() - now.keys():
                ip, rport, lport = k
                emit(f"CLOSE {ip}:{rport:<5} ({rdns(ip)})  lport={lport}")
            seen = now
            if last_counters:
                drx, dtx = counters[0] - last_counters[0], counters[1] - last_counters[1]
                if drx + dtx >= args.min_bytes:
                    emit(f"BYTES rx={drx:>7} tx={dtx:>7}  (phone-wide; {len(now)} game sockets open)")
            last_counters = counters
            time.sleep(args.interval)
    except KeyboardInterrupt:
        pass
    emit("summary (connections per remote): " + ", ".join(f"{ip} {rdns(ip)} x{n}" for ip, n in
                                                          sorted(hosts.items(), key=lambda x: -x[1])))


if __name__ == "__main__":
    main()
