"""Measured checks on a generated image, so a review is about pixels, not prose.

Why this exists
---------------
A text reviewer only ever sees ``artifact.content``. When the deliverable is an
image, that reviewer can approve a blank canvas, because nothing in the system
looks at the file. This module closes that specific hole: it opens the produced
file and reports facts that can be checked rather than described.

What it does and does not do
----------------------------
It measures geometry, flatness, colour variety, contrast and edge density. That
is enough to refuse a solid rectangle with prompt text drawn on it, and enough to
say a picture has structure. It is *not* a model of taste: it cannot say a
photograph is beautiful, that a composition follows a brief, or that Persian
lettering is legible. Those need a vision model looking at the image, and this
module says so in its own output instead of implying otherwise.

Deliberately stdlib-light: Pillow is already a project dependency for image
validation, and is imported lazily so a host without it degrades to "not
measured" rather than crashing a generation job.
"""
from __future__ import annotations

import io
from typing import Any, Dict, List, Optional

# A real photograph or illustration changes shade constantly. A generated
# placeholder is a flat fill with a border and some text, which collapses to a
# handful of colours. These are deliberately loose so a legitimate minimal
# design is not rejected; they only catch the degenerate case.
MIN_DISTINCT_COLORS = 200
MIN_EDGE_DENSITY = 0.004
MIN_LUMINANCE_RANGE = 40
FLAT_DOMINANCE = 0.90
MAX_ANALYSIS_PIXELS = 4_000_000


def _lazy_pillow():
    try:
        from PIL import Image
    except ImportError:  # pragma: no cover - Pillow is a declared dependency
        return None
    return Image


def _luminance(pixel) -> float:
    r, g, b = pixel[:3]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def inspect_image(data: bytes, *, expected_size: Optional[tuple[int, int]] = None) -> Dict[str, Any]:
    """Return measured facts about an image, and a verdict on the degenerate case.

    ``usable`` answers one narrow question: does this file contain a picture at
    all, or is it a flat rectangle? ``looks_correct`` additionally asks whether
    the dimensions match what the job asked for.
    """
    Image = _lazy_pillow()
    if Image is None:
        return {"measured": False, "reason": "Pillow is not installed on this host",
                "usable": None, "looks_correct": None}
    try:
        image = Image.open(io.BytesIO(data))
        image.load()
    except Exception as exc:  # noqa: BLE001 - any decode failure means unusable
        return {"measured": False, "reason": f"the file could not be decoded ({type(exc).__name__})",
                "usable": False, "looks_correct": False}

    width, height = image.size
    rgb = image.convert("RGB")
    if width * height > MAX_ANALYSIS_PIXELS:
        scale = (MAX_ANALYSIS_PIXELS / float(width * height)) ** 0.5
        rgb = rgb.resize((max(1, int(width * scale)), max(1, int(height * scale))))
    small = rgb.copy()

    colors = small.getcolors(maxcolors=1 << 20) or []
    distinct = len(colors)
    total = sum(count for count, _ in colors) or 1
    dominant_share = round(max((count for count, _ in colors), default=total) / total, 4)

    # Luminance spread: a flat fill has none, a picture has a lot.
    grey = small.convert("L")
    histogram = grey.histogram()
    seen = [value for value, count in enumerate(histogram) if count]
    luminance_range = (seen[-1] - seen[0]) if seen else 0

    # Edge density: fraction of neighbouring pixels that differ materially.
    pixels = list(rgb.getdata())
    w, h = rgb.size
    edges = 0
    compared = 0
    if w > 1 and h > 1:
        for y in range(0, h - 1, max(1, h // 200)):
            row = y * w
            for x in range(0, w - 1, max(1, w // 200)):
                a = pixels[row + x]
                b = pixels[row + x + 1]
                c = pixels[row + w + x]
                compared += 2
                if abs(a[0] - b[0]) + abs(a[1] - b[1]) + abs(a[2] - b[2]) > 24:
                    edges += 1
                if abs(a[0] - c[0]) + abs(a[1] - c[1]) + abs(a[2] - c[2]) > 24:
                    edges += 1
    edge_density = round(edges / compared, 5) if compared else 0.0

    findings: List[str] = []
    if dominant_share >= FLAT_DOMINANCE:
        findings.append(
            f"{round(dominant_share * 100)}% of the canvas is a single colour, "
            f"which is a fill rather than a picture")
    if distinct < MIN_DISTINCT_COLORS:
        findings.append(
            f"only {distinct} distinct colours were found (a photograph or "
            f"illustration normally has hundreds)")
    if edge_density < MIN_EDGE_DENSITY:
        findings.append(
            f"edge density is {edge_density} (below {MIN_EDGE_DENSITY}); the image has "
            f"almost no internal structure")
    if luminance_range < MIN_LUMINANCE_RANGE:
        findings.append(
            f"luminance spans only {luminance_range} levels, so there is no light-to-dark "
            f"modelling")
    usable = not findings

    size_ok: Optional[bool] = None
    if expected_size:
        size_ok = (width, height) == tuple(expected_size)
        if not size_ok:
            findings.append(
                f"the image is {width}x{height} but the job asked for "
                f"{expected_size[0]}x{expected_size[1]}")

    return {
        "measured": True,
        "width": width,
        "height": height,
        "distinct_colors": distinct,
        "dominant_share": dominant_share,
        "edge_density": edge_density,
        "luminance_range": luminance_range,
        "usable": usable,
        "looks_correct": (usable and size_ok) if size_ok is not None else usable,
        "findings": findings,
        # State the limit once, where the numbers are, so nobody reads "usable"
        # as "good".
        "limit": ("These are structural measurements. Taste, composition, brand fit "
                  "and legibility of lettering are not assessed here and need a vision model."),
    }


def summarise(report: Dict[str, Any]) -> str:
    """One line a reviewer or founder can act on."""
    if not report.get("measured"):
        return f"Image not measured: {report.get('reason')}"
    if report.get("usable"):
        return (f"{report['width']}x{report['height']}, {report['distinct_colors']} colours, "
                f"edge density {report['edge_density']}: contains a picture")
    return "Rejected: " + "; ".join(report.get("findings") or ["no structure found"])
