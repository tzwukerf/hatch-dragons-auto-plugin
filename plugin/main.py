"""
main.py - Hatch Dragons auto harvester CLI.

    python plugin/main.py devices                       # what adb can see
    python plugin/main.py packages dragon --save        # find the game's package name, store it
    python plugin/main.py grab                          # screenshot -> plugin/screenshots/<time>.png
    python plugin/main.py crop SHOT.png gold_ready X Y W H   # cut a template out of a screenshot
    python plugin/main.py templates                     # which templates the tasks need / have
    python plugin/main.py match gold_ready              # test a template on the live screen (writes annotated png)
    python plugin/main.py once gold [--dry-run]         # run one task once
    python plugin/main.py run [gold fruit ...] [--dry-run]   # loop all enabled tasks on their intervals
"""
import argparse
import logging
import pathlib
import sys
import time

import cv2

sys.path.insert(0, str(pathlib.Path(__file__).parent))

from adb import Device  # noqa: E402
from bot import Bot  # noqa: E402
from config import load_config, save_config  # noqa: E402
from vision import TEMPLATE_DIR, Templates, draw_matches  # noqa: E402

SHOT_DIR = pathlib.Path(__file__).parent / "screenshots"


def _device(cfg: dict, connect: bool = True) -> Device:
    dev = Device(cfg.get("serial"), cfg.get("adb_path"))
    if connect:
        dev.connect()
    return dev


def _templates(cfg: dict) -> Templates:
    return Templates(threshold=float(cfg.get("threshold", 0.85)), scales=cfg.get("scales"))


def _needed(cfg: dict) -> dict[str, set[str]]:
    """template name -> tasks that use it"""
    need: dict[str, set[str]] = {}
    for tname, task in cfg.get("tasks", {}).items():
        for step in task.get("steps", []):
            for key in ("tap", "wait_tap", "tap_all"):
                if key in step:
                    v = step[key]
                    for n in ([v] if isinstance(v, str) else v):
                        need.setdefault(n, set()).add(tname)
    return need


def main() -> None:
    ap = argparse.ArgumentParser(description="Hatch Dragons auto harvester")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("devices")
    p = sub.add_parser("packages"); p.add_argument("needle", nargs="?", default="dragon"); p.add_argument("--save", action="store_true")
    p = sub.add_parser("grab"); p.add_argument("name", nargs="?")
    p = sub.add_parser("crop"); p.add_argument("shot"); p.add_argument("name"); p.add_argument("box", nargs=4, type=int, metavar=("X", "Y", "W", "H"))
    sub.add_parser("templates")
    p = sub.add_parser("match"); p.add_argument("name"); p.add_argument("--shot", help="use a saved screenshot instead of the live screen"); p.add_argument("--threshold", type=float)
    p = sub.add_parser("once"); p.add_argument("task"); p.add_argument("--dry-run", action="store_true")
    p = sub.add_parser("run"); p.add_argument("only", nargs="*"); p.add_argument("--dry-run", action="store_true")
    p = sub.add_parser("watch"); p.add_argument("--dry-run", action="store_true"); p.add_argument("--plan", action="store_true", help="print the wake schedule and exit"); p.add_argument("--cycles", type=int, help="stop after N harvests")
    sub.add_parser("alarms")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S")
    cfg = load_config()

    if args.cmd == "devices":
        dev = _device(cfg, connect=False)
        print(f"adb: {dev.adb}")
        print(dev.devices())

    elif args.cmd == "packages":
        dev = _device(cfg)
        pkgs = dev.packages(args.needle)
        print("\n".join(pkgs) or f"no package matching '{args.needle}'")
        print(f"foreground: {dev.foreground_package()}")
        if args.save:
            if len(pkgs) != 1:
                raise SystemExit(f"--save needs exactly one match, got {len(pkgs)}; narrow the search")
            cfg["package"] = pkgs[0]
            save_config(cfg)
            print(f"saved package = {pkgs[0]}")

    elif args.cmd == "grab":
        SHOT_DIR.mkdir(exist_ok=True)
        img = _device(cfg).screenshot()
        out = SHOT_DIR / f"{args.name or time.strftime('%Y%m%d_%H%M%S')}.png"
        cv2.imwrite(str(out), img)
        print(f"{out}  ({img.shape[1]}x{img.shape[0]})")

    elif args.cmd == "crop":
        img = cv2.imread(args.shot)
        if img is None:
            raise SystemExit(f"cannot read {args.shot}")
        x, y, w, h = args.box
        TEMPLATE_DIR.mkdir(exist_ok=True)
        out = TEMPLATE_DIR / f"{args.name}.png"
        cv2.imwrite(str(out), img[y:y + h, x:x + w])
        print(f"{out}  ({w}x{h})")

    elif args.cmd == "templates":
        tpl = _templates(cfg)
        need = _needed(cfg)
        for n in sorted(need):
            mark = "ok     " if tpl.has(n) else "MISSING"
            print(f"  {mark} {n:<20} used by: {', '.join(sorted(need[n]))}")
        extra = set(tpl.available()) - set(need)
        if extra:
            print(f"  unused captures: {', '.join(sorted(extra))}")

    elif args.cmd == "match":
        tpl = _templates(cfg)
        img = cv2.imread(args.shot) if args.shot else _device(cfg).screenshot()
        hits = tpl.find_all(img, args.name, threshold=args.threshold)
        print(f"best score anywhere: {tpl.best_score(img, args.name):.3f}   threshold: {args.threshold or tpl.threshold}")
        for m in hits:
            print(f"  ({m.x},{m.y}) score={m.score:.3f}")
        SHOT_DIR.mkdir(exist_ok=True)
        out = SHOT_DIR / f"match_{args.name}.png"
        cv2.imwrite(str(out), draw_matches(img, hits))
        print(f"{len(hits)} match(es); annotated: {out}")

    elif args.cmd == "alarms":
        from tools.alarms import describe, next_alarms
        dev = _device(cfg)
        ts = next_alarms(dev, cfg.get("package", ""))
        print(f"{len(ts)} upcoming alarm(s):")
        print(describe(ts))

    elif args.cmd in ("once", "run", "watch"):
        bot = Bot(_device(cfg), _templates(cfg), cfg)
        bot.dry_run = args.dry_run
        try:
            if args.cmd == "once":
                bot.run_task(args.task)
            elif args.cmd == "run":
                bot.loop(args.only or None)
            else:
                bot.watch(cycles=args.cycles, plan_only=args.plan)
        except KeyboardInterrupt:
            pass
        print(f"totals: {bot.stats}")


if __name__ == "__main__":
    main()
