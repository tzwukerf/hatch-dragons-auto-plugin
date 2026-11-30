"""
bot.py - Step engine: runs the tasks defined in hd_config.json against the screen.

A task is a list of steps. Step types (one key each, plus options):

    {"tap": "egg_ready"}                       tap the best match if it is on screen
    {"tap": "hatch_button", "required": true}  ...abort the task if it is not
    {"wait_tap": "place_button", "timeout": 6} wait up to N s for it to appear, then tap
    {"tap_all": ["gold_bubble", "gold_bubble_big"], "passes": 4}
                                               tap every match, re-screenshot, repeat until none left
    {"swipe": [900, 600, 300, 600], "ms": 400} pan the map
    {"sleep": 1.5}
    {"back": true}                             Android back key
    {"run": "popups"}                          run another task inline

Options for tap / wait_tap / tap_all: "threshold", "region": [x, y, w, h], "offset": [dx, dy].
Steps that name a template that has not been captured yet are skipped (logged once).
"""
import logging
import random
import time

from adb import Device
from vision import Match, Templates

try:
    from tools.alarms import describe as _describe_alarms
    from tools.alarms import next_alarms
except ImportError:  # running from inside plugin/ with tools on a different path
    from alarms import describe as _describe_alarms  # type: ignore
    from alarms import next_alarms  # type: ignore

log = logging.getLogger("hd.bot")


class TaskAborted(Exception):
    pass


class Bot:
    def __init__(self, dev: Device, tpl: Templates, cfg: dict):
        self.dev = dev
        self.tpl = tpl
        self.cfg = cfg
        self.tasks: dict = cfg.get("tasks", {})
        self.jitter = int(cfg.get("tap_jitter_px", 4))
        self.delay = tuple(cfg.get("delay_s", [0.35, 0.8]))
        self.dry_run = False
        self.stats: dict[str, int] = {}
        self._warned: set[str] = set()
        self._screen = None

    # ── primitives ───────────────────────────────────────────────────────────
    def screen(self, fresh: bool = True):
        if fresh or self._screen is None:
            self._screen = self.dev.screenshot()
        return self._screen

    def pause(self, scale: float = 1.0) -> None:
        time.sleep(random.uniform(*self.delay) * scale)

    def tap_match(self, m: Match, offset=(0, 0)) -> None:
        x = m.x + offset[0] + random.randint(-self.jitter, self.jitter)
        y = m.y + offset[1] + random.randint(-self.jitter, self.jitter)
        log.info("tap %-18s (%4d,%4d) score=%.2f%s", m.name, x, y, m.score, " [dry]" if self.dry_run else "")
        self.stats[m.name] = self.stats.get(m.name, 0) + 1
        if not self.dry_run:
            self.dev.tap(x, y)
        self.pause()

    def _names(self, value) -> list[str]:
        names = [value] if isinstance(value, str) else list(value)
        ok = []
        for n in names:
            if self.tpl.has(n):
                ok.append(n)
            elif n not in self._warned:
                self._warned.add(n)
                log.warning("template '%s' not captured yet (plugin/templates/%s.png) - skipping", n, n)
        return ok

    def _find(self, names: list[str], step: dict, screen) -> Match | None:
        best = None
        for n in names:
            m = self.tpl.find(screen, n, threshold=step.get("threshold"), region=_region(step))
            if m and (best is None or m.score > best.score):
                best = m
        return best

    # ── steps ────────────────────────────────────────────────────────────────
    def run_step(self, step: dict) -> None:
        offset = tuple(step.get("offset", (0, 0)))
        if "tap" in step:
            names = self._names(step["tap"])
            m = self._find(names, step, self.screen()) if names else None
            if m:
                self.tap_match(m, offset)
            elif step.get("required"):
                raise TaskAborted(f"required '{step['tap']}' not on screen")
        elif "wait_tap" in step:
            names = self._names(step["wait_tap"])
            deadline = time.time() + float(step.get("timeout", 5))
            while names:
                m = self._find(names, step, self.screen())
                if m:
                    self.tap_match(m, offset)
                    return
                if time.time() > deadline:
                    break
                time.sleep(0.5)
            if step.get("required", True):
                raise TaskAborted(f"'{step['wait_tap']}' never appeared")
        elif "tap_all" in step:
            names = self._names(step["tap_all"])
            for _ in range(int(step.get("passes", 3))):
                screen = self.screen()
                hits = [m for n in names for m in self.tpl.find_all(
                    screen, n, threshold=step.get("threshold"), region=_region(step))]
                if not hits:
                    break
                for m in sorted(hits, key=lambda m: (m.y, m.x)):
                    self.tap_match(m, offset)
                if self.dry_run:
                    break
        elif "swipe" in step:
            x1, y1, x2, y2 = step["swipe"]
            log.info("swipe (%d,%d)->(%d,%d)", x1, y1, x2, y2)
            if not self.dry_run:
                self.dev.swipe(x1, y1, x2, y2, int(step.get("ms", 400)))
            self.pause(1.5)
        elif "sleep" in step:
            time.sleep(float(step["sleep"]))
        elif "back" in step:
            if not self.dry_run:
                self.dev.back()
            self.pause()
        elif "run" in step:
            self.run_task(step["run"])
        else:
            log.warning("unknown step %r", step)

    def run_task(self, name: str) -> bool:
        task = self.tasks.get(name)
        if task is None:
            log.error("no task named '%s' in hd_config.json", name)
            return False
        log.info("── task %s", name)
        try:
            for step in task.get("steps", []):
                self.run_step(step)
            return True
        except TaskAborted as exc:
            log.info("task %s stopped: %s", name, exc)
            return False

    # ── app guard ────────────────────────────────────────────────────────────
    def ensure_game(self) -> None:
        pkg = self.cfg.get("package")
        if not pkg or self.dry_run:
            return
        if self.dev.foreground_package() != pkg:
            log.warning("game not in foreground; launching %s", pkg)
            self.dev.launch(pkg)
            time.sleep(float(self.cfg.get("launch_wait_s", 25)))
            self.run_task("popups")

    # ── scheduler ────────────────────────────────────────────────────────────
    def _plan_wake(self, horizon: float) -> tuple[float, list[float]]:
        """Next wake time = soonest of (now + gold floor) or any game alarm before it."""
        now = time.time()
        wake = now + horizon
        alarms: list[float] = []
        try:
            alarms = next_alarms(self.dev, self.cfg.get("package", "")) if self.cfg.get("package") else []
        except Exception as exc:  # adb hiccup shouldn't kill the loop
            log.warning("could not read alarms: %s", exc)
        for a in alarms:
            if now < a < wake:
                wake = a
        return wake, alarms

    def harvest_once(self) -> None:
        """One full pass: foreground the game, clear popups, run the schedule tasks, background it."""
        self.ensure_game()
        names = self.cfg.get("schedule_tasks") or [n for n, t in self.tasks.items()
                                                   if t.get("enabled", True) and n != "popups"]
        self.run_task("popups")
        for n in names:
            self.run_task(n)
        if not self.dry_run and self.cfg.get("background_after", True):
            log.info("backgrounding game")
            self.dev.home()

    def watch(self, cycles: int | None = None, plan_only: bool = False) -> None:
        """Schedule-driven loop: wake at the next alarm (or the gold floor), harvest, sleep."""
        horizon = float(self.cfg.get("gold_floor_s", 7200))
        n = 0
        while True:
            wake, alarms = self._plan_wake(horizon)
            log.info("alarms:\n%s", _describe_alarms(alarms))
            log.info("next harvest at %s (in %.0fm); gold floor %.0fm",
                     time.strftime("%H:%M:%S", time.localtime(wake)), (wake - time.time()) / 60, horizon / 60)
            if plan_only:
                return
            delay = max(0.0, wake - time.time())
            if self.dry_run:
                log.info("[dry] would sleep %.0fs then harvest", delay)
            else:
                time.sleep(delay)
                self.dev.screen_on()
                self.harvest_once()
            n += 1
            if cycles and n >= cycles:
                return
            if self.dry_run:  # don't spin in dry-run
                return

    def loop(self, only: list[str] | None = None) -> None:
        """Run every enabled task when its interval is due, forever (Ctrl+C to stop)."""
        names = [n for n, t in self.tasks.items()
                 if t.get("enabled", True) and t.get("interval") is not None and (not only or n in only)]
        if not names:
            raise SystemExit("no enabled tasks with an \"interval\" in hd_config.json")
        log.info("looping tasks: %s", ", ".join(names))
        next_due = {n: 0.0 for n in names}
        while True:
            now = time.time()
            for n in names:
                if now >= next_due[n]:
                    self.ensure_game()
                    if n != "popups":
                        self.run_task("popups")
                    self.run_task(n)
                    next_due[n] = time.time() + float(self.tasks[n]["interval"])
            wait = max(1.0, min(next_due.values()) - time.time())
            log.info("idle %.0fs  totals: %s", wait, self.stats)
            time.sleep(wait)


def _region(step: dict):
    r = step.get("region")
    return tuple(r) if r else None
