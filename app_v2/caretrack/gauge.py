"""Goal gauge maths: the browser only draws the numbers computed here."""
from __future__ import annotations

import math

from .display import plain_decimal

GAUGE_H = 180
BAND_LABEL_MIN = 170
WIDE_W, NARROW_W = 480, 340
EDGE = 4
TICK_GAP = 6
MARKER_CHAR_W = 0.55 * 26
MARKER_DIGIT_W = 0.66 * 26
TICK_EDGE = 2
TICK_CHAR_W = 0.62 * 18


def marker_width(text: str) -> float:
    """Estimated width of the marker label."""
    digits = sum(c.isdigit() for c in text)
    return digits * MARKER_DIGIT_W + (len(text) - digits) * MARKER_CHAR_W


def nice_step(span: float, target: int = 5) -> float:
    """A round tick step (1, 2 or 5 times a power of ten) that gives about `target` ticks."""
    raw = max(span, 1e-9) / target
    mag = 10 ** math.floor(math.log10(raw))
    return next(m * mag for m in (1, 2, 5, 10) if raw <= m * mag)


def nice_ticks(lo: float, hi: float, target: int = 5) -> list:
    """Round tick values that cover [lo, hi]."""
    step = nice_step(hi - lo, target)
    first = math.ceil(lo / step - 1e-9)
    ticks, i = [], first
    while i * step <= hi + 1e-9:
        ticks.append(round(i * step, 10))
        i += 1
    return ticks


def gauge_geometry(lower, upper, value, x0: float = 24, x1: float = 456) -> dict:
    """x positions on a 0..width axis. lower/upper may be None (no goal)."""
    v = float(value)
    if lower is None:
        pad = max(abs(v) * 0.3, 1.0)
        dmin, dmax = v - pad, v + pad
    else:
        lo, hi = float(lower), float(upper)
        dmin, dmax = min(lo, v), max(hi, v)
        pad = max((dmax - dmin) * 0.15, 1.0)
        dmin, dmax = dmin - pad, dmax + pad

    def x_of(n):
        return x0 + (n - dmin) / (dmax - dmin) * (x1 - x0)

    geo = {"domain": (dmin, dmax), "marker_x": x_of(v), "ticks": [(t, x_of(t)) for t in nice_ticks(dmin, dmax)]}
    if lower is not None:
        geo.update(band_x1=x_of(lo), band_x2=x_of(hi), inside=lo <= v <= hi)
    return geo


def _r(n: float) -> float:
    return round(n, 1)


def _marker_label(value, unit: str, inside: bool, width: int) -> str:
    """The longest wording whose estimated width fits the drawing (the colour and the alt text carry the rest)."""
    number = plain_decimal(value)
    wordings = [f"{number} {unit}" + ("" if inside else ", outside goal"),
                f"{number} {unit}" + ("" if inside else ", outside"), f"{number} {unit}", number]
    return next((w for w in wordings if marker_width(w) <= width - 2 * EDGE), number)


def _thin_ticks(ticks: list) -> list:
    """(label, x) pairs: drop every second tick until no two labels collide; the end ticks stay."""
    def collides(items):
        boxes = [(x - len(label) * TICK_CHAR_W / 2, x + len(label) * TICK_CHAR_W / 2) for label, x in items]
        return any(b[0] - a[1] < TICK_GAP for a, b in zip(boxes, boxes[1:]))

    while len(ticks) > 2 and collides(ticks):
        kept = ticks[::2]
        kept[-1] = ticks[-1]
        ticks = kept
    return ticks


def _anchor_ticks(ticks: list, width: int) -> list:
    """(label, x) pairs -> (label, x, anchor, left, right): start- or end-anchor a label that would leave the
    drawing, and drop the neighbour of an anchored label that now overlaps it. When only two ticks remain and
    they still collide, the last one is dropped: for absurdly long values one tick label is accepted."""
    anchored = []
    for label, x in ticks:
        w = len(label) * TICK_CHAR_W
        if x - w / 2 < TICK_EDGE:
            anchored.append((label, x, "start", x, x + w))
        elif x + w / 2 > width - TICK_EDGE:
            anchored.append((label, x, "end", x - w, x))
        else:
            anchored.append((label, x, "middle", x - w / 2, x + w / 2))
    while len(anchored) > 2 and anchored[0][2] == "start" and anchored[1][3] - anchored[0][4] < TICK_GAP:
        del anchored[1]
    while len(anchored) > 2 and anchored[-1][2] == "end" and anchored[-1][3] - anchored[-2][4] < TICK_GAP:
        del anchored[-2]

    if len(anchored) == 2 and anchored[1][3] - anchored[0][4] < TICK_GAP:
        del anchored[1]
    return anchored


def gauge_spec(lower, upper, value, unit: str, width: int = WIDE_W) -> dict:
    """One drawing variant: every coordinate and label the browser needs."""
    x0 = 24 if width >= WIDE_W else 16
    x1 = width - x0
    has_goal = lower is not None
    geo = gauge_geometry(lower, upper, value, x0, x1)
    mx = geo["marker_x"]
    inside = geo.get("inside", True)
    marker_text = _marker_label(value, unit, inside, width)
    box = marker_width(marker_text)
    left = min(max(mx - box / 2, EDGE), width - EDGE - box)
    centered = abs(left - (mx - box / 2)) < 1e-9
    anchor, text_x = ("middle", mx) if centered else ("start", left)
    band = None
    if has_goal:
        bx1, bx2 = geo["band_x1"], geo["band_x2"]
        label = f"Goal {plain_decimal(lower)}–{plain_decimal(upper)} {unit}"
        fits = bx2 - bx1 >= BAND_LABEL_MIN
        cx = (bx1 + bx2) / 2 if fits else min(max((bx1 + bx2) / 2, 96), width - 96)
        band = {"x": _r(bx1), "w": _r(max(bx2 - bx1, 2)), "label": label, "label_x": _r(cx),
                "label_y": 98 if fits else 138, "inside": fits}
    return {"width": width, "height": GAUGE_H, "axis": {"x1": x0, "x2": x1, "y": 148},
            "ticks": [{"x": _r(x), "label": label, "anchor": anchor}
                      for label, x, anchor, _, _ in _anchor_ticks(
                          _thin_ticks([(plain_decimal(t), x) for t, x in geo["ticks"]]), width)],
            "band": band,
            "marker": {"x": _r(mx), "outside": not inside, "text": marker_text,
                       "text_x": _r(text_x), "anchor": anchor}}


def gauge_variants(lower, upper, value, unit: str) -> dict:
    """The wide (480) and narrow (340) drawings plus a text alternative."""
    inside = lower is None or float(lower) <= float(value) <= float(upper)
    text = f"Value {plain_decimal(value)} {unit}" + ("" if inside else ", outside goal") + "."
    text += (f" Goal range {plain_decimal(lower)} to {plain_decimal(upper)} {unit}."
             if lower is not None else " No goal covers this time.")
    return {"type": "gauge", "alt": text,
            "wide": gauge_spec(lower, upper, value, unit, WIDE_W),
            "narrow": gauge_spec(lower, upper, value, unit, NARROW_W)}
