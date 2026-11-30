"""
adb.py - Thin wrapper around adb for one Android device (emulator or phone).

Works from WSL with the Windows adb.exe (auto-detected) or a native Linux adb.

    from adb import Device
    dev = Device("localhost:6520")
    img = dev.screenshot()          # numpy BGR image
    dev.tap(540, 960)
    dev.swipe(800, 1000, 300, 1000, ms=400)
"""
import logging
import pathlib
import shutil
import subprocess

import cv2
import numpy as np

log = logging.getLogger("hd.adb")

_WIN_ADB_CANDIDATES = [
    "/mnt/c/Users/*/AppData/Local/Android/Sdk/platform-tools/adb.exe",
    "/mnt/c/Program Files/Google/Play Games Developer Emulator/current/emulator/adb.exe",
    "/mnt/c/Program Files/BlueStacks_nxt/HD-Adb.exe",
    "/mnt/c/LDPlayer/LDPlayer9/adb.exe",
]


class AdbError(RuntimeError):
    pass


def find_adb(explicit: str | None = None) -> str:
    """Return a usable adb path: explicit > adb on PATH > known Windows install locations."""
    if explicit:
        return explicit
    on_path = shutil.which("adb")
    if on_path:
        return on_path
    for pattern in _WIN_ADB_CANDIDATES:
        root = pathlib.Path("/")
        for hit in sorted(root.glob(pattern.lstrip("/"))):
            return str(hit)
    raise AdbError("adb not found; set \"adb_path\" in plugin/hd_config.json")


class Device:
    def __init__(self, serial: str | None = None, adb_path: str | None = None, timeout: float = 20):
        self.adb = find_adb(adb_path)
        self.serial = serial
        self.timeout = timeout

    # ── low level ────────────────────────────────────────────────────────────
    def _cmd(self, *args: str) -> list[str]:
        base = [self.adb]
        if self.serial:
            base += ["-s", self.serial]
        return base + list(args)

    def run(self, *args: str, binary: bool = False) -> bytes | str:
        proc = subprocess.run(self._cmd(*args), capture_output=True, timeout=self.timeout)
        if proc.returncode != 0:
            raise AdbError(f"adb {' '.join(args)} failed: {proc.stderr.decode(errors='replace').strip()}")
        return proc.stdout if binary else proc.stdout.decode(errors="replace")

    def shell(self, cmd: str) -> str:
        return self.run("shell", cmd)

    # ── connection ───────────────────────────────────────────────────────────
    def devices(self) -> str:
        return subprocess.run([self.adb, "devices", "-l"], capture_output=True, text=True,
                              timeout=self.timeout).stdout

    def connect(self) -> None:
        """`adb connect` for network serials (host:port); no-op for USB serials."""
        if self.serial and ":" in self.serial:
            out = subprocess.run([self.adb, "connect", self.serial], capture_output=True, text=True,
                                 timeout=self.timeout).stdout.strip()
            log.info("adb connect %s -> %s", self.serial, out)
        state = subprocess.run(self._cmd("get-state"), capture_output=True, text=True,
                               timeout=self.timeout).stdout.strip()
        if state != "device":
            raise AdbError(f"device {self.serial or '(default)'} is not ready (state={state or 'missing'}).\n"
                           f"Is the emulator running? `adb devices -l` says:\n{self.devices()}")

    # ── screen ───────────────────────────────────────────────────────────────
    def screenshot(self) -> np.ndarray:
        raw = self.run("exec-out", "screencap", "-p", binary=True)
        img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            # some Windows adb builds mangle \n -> \r\n on stdout; undo it
            img = cv2.imdecode(np.frombuffer(raw.replace(b"\r\n", b"\n"), np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            raise AdbError(f"could not decode screenshot ({len(raw)} bytes)")
        return img

    # ── input ────────────────────────────────────────────────────────────────
    def tap(self, x: int, y: int) -> None:
        self.shell(f"input tap {int(x)} {int(y)}")

    def swipe(self, x1: int, y1: int, x2: int, y2: int, ms: int = 300) -> None:
        self.shell(f"input swipe {int(x1)} {int(y1)} {int(x2)} {int(y2)} {int(ms)}")

    def back(self) -> None:
        self.shell("input keyevent 4")

    def home(self) -> None:
        self.shell("input keyevent 3")

    def screen_on(self) -> bool:
        """True if the display is on (wake it if not)."""
        out = self.shell("dumpsys power | grep -E 'mWakefulness=|Display Power'")
        awake = "Awake" in out or "state=ON" in out
        if not awake:
            self.shell("input keyevent 224")  # KEYCODE_WAKEUP
        return awake

    # ── apps ─────────────────────────────────────────────────────────────────
    def packages(self, needle: str = "") -> list[str]:
        out = self.shell("pm list packages")
        pkgs = [line.split(":", 1)[1].strip() for line in out.splitlines() if line.startswith("package:")]
        return sorted(p for p in pkgs if needle.lower() in p.lower())

    def foreground_package(self) -> str:
        out = self.shell("dumpsys window | grep -E 'mCurrentFocus|mFocusedApp'")
        for token in out.replace("}", " ").split():
            if "/" in token and "." in token:
                return token.split("/", 1)[0]
        return ""

    def launch(self, package: str) -> None:
        self.shell(f"monkey -p {package} -c android.intent.category.LAUNCHER 1")
