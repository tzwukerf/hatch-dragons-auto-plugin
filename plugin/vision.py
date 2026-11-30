"""
vision.py - Template matching on screenshots (OpenCV).

Templates are PNG crops in plugin/templates/, captured from the same device
(use `python plugin/main.py crop ...`). Name = file stem, e.g. templates/gold_bubble.png -> "gold_bubble".

    from vision import Templates
    tpl = Templates()
    hits = tpl.find_all(screen, "gold_bubble")     # [Match(x, y, w, h, score), ...] centres
"""
import dataclasses
import logging
import pathlib

import cv2
import numpy as np

log = logging.getLogger("hd.vision")

TEMPLATE_DIR = pathlib.Path(__file__).parent / "templates"


@dataclasses.dataclass
class Match:
    x: int          # centre x in screen pixels
    y: int          # centre y
    w: int
    h: int
    score: float
    name: str = ""


class Templates:
    def __init__(self, directory: pathlib.Path = TEMPLATE_DIR, threshold: float = 0.85,
                 scales: list[float] | None = None):
        self.dir = pathlib.Path(directory)
        self.threshold = threshold
        self.scales = scales or [1.0]
        self._cache: dict[str, np.ndarray] = {}

    def path(self, name: str) -> pathlib.Path:
        return self.dir / f"{name}.png"

    def has(self, name: str) -> bool:
        return self.path(name).exists()

    def available(self) -> list[str]:
        return sorted(p.stem for p in self.dir.glob("*.png"))

    def load(self, name: str) -> np.ndarray:
        if name not in self._cache:
            img = cv2.imread(str(self.path(name)), cv2.IMREAD_COLOR)
            if img is None:
                raise FileNotFoundError(f"template missing: {self.path(name)}")
            self._cache[name] = img
        return self._cache[name]

    # ── matching ─────────────────────────────────────────────────────────────
    def find_all(self, screen: np.ndarray, name: str, threshold: float | None = None,
                 region: tuple[int, int, int, int] | None = None, limit: int = 50) -> list[Match]:
        """Every non-overlapping match above threshold, best first. region = (x, y, w, h)."""
        thr = self.threshold if threshold is None else threshold
        ox, oy = 0, 0
        if region:
            ox, oy, rw, rh = region
            screen = screen[oy:oy + rh, ox:ox + rw]
        base = self.load(name)
        found: list[Match] = []
        for s in self.scales:
            tpl = base if s == 1.0 else cv2.resize(base, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
            th, tw = tpl.shape[:2]
            if th > screen.shape[0] or tw > screen.shape[1]:
                continue
            res = cv2.matchTemplate(screen, tpl, cv2.TM_CCOEFF_NORMED)
            ys, xs = np.where(res >= thr)
            for y, x in zip(ys, xs):
                found.append(Match(int(x + tw // 2 + ox), int(y + th // 2 + oy), tw, th, float(res[y, x]), name))
        return _nms(found, limit)

    def find(self, screen: np.ndarray, name: str, **kw) -> Match | None:
        hits = self.find_all(screen, name, limit=1, **kw)
        return hits[0] if hits else None

    def best_score(self, screen: np.ndarray, name: str) -> float:
        """Highest score anywhere (for tuning thresholds)."""
        res = cv2.matchTemplate(screen, self.load(name), cv2.TM_CCOEFF_NORMED)
        return float(res.max())


def _nms(matches: list[Match], limit: int) -> list[Match]:
    """Keep the best match in each cluster (centres closer than half a template)."""
    matches.sort(key=lambda m: m.score, reverse=True)
    kept: list[Match] = []
    for m in matches:
        if all(abs(m.x - k.x) > k.w // 2 or abs(m.y - k.y) > k.h // 2 for k in kept):
            kept.append(m)
            if len(kept) >= limit:
                break
    return kept


def draw_matches(screen: np.ndarray, matches: list[Match]) -> np.ndarray:
    out = screen.copy()
    for m in matches:
        tl = (m.x - m.w // 2, m.y - m.h // 2)
        br = (m.x + m.w // 2, m.y + m.h // 2)
        cv2.rectangle(out, tl, br, (0, 0, 255), 3)
        cv2.putText(out, f"{m.name} {m.score:.2f}", (tl[0], max(tl[1] - 6, 12)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 255), 2)
    return out
