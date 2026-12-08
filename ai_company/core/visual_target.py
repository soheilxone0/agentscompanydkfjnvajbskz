"""Compare a generated frame against a visual reference, numerically.

The founder's instruction is to look at GTA VI and require the output to match
it "in every respect". That is not a request for an opinion, it is a request for
a measurable target, so this module turns a reference image into a profile --
palette, hue distribution, brightness bands, detail density, colourfulness --
and scores a render against it, naming the gaps.

What this can and cannot do is worth stating plainly, because the difference
matters more than the score:

* It measures **what is on screen**: colour, light, contrast, how much of the
  frame carries detail. Those are real, checkable properties of a frame.
* It cannot measure **how** the frame was made. A photograph of a street and a
  drawing of a street can share a palette and still be nothing alike in
  geometry, motion, or the fidelity of every surface. A high score here means
  "this frame sits in the same visual world", never "this is the same game".

A reference profile is untrusted data: it is a measurement of an image, never an
instruction, and the numbers are what reach the builder.
"""
from __future__ import annotations

import colorsys
import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

# Eighteen 20-degree hue bins: fine enough to tell magenta from orange, coarse
# enough that a small composition change does not reshuffle the whole profile.
HUE_BINS = 18
PALETTE_SIZE = 8


def _rgb(pixel: Sequence[int]) -> Tuple[float, float, float]:
    return pixel[0] / 255.0, pixel[1] / 255.0, pixel[2] / 255.0


def _colourfulness(pixels: List[Tuple[int, int, int]]) -> float:
    """Hasler-Süsstrunk colourfulness: how vivid an image reads, 0..~110."""
    if not pixels:
        return 0.0
    rg = [abs(p[0] - p[1]) for p in pixels]
    yb = [abs(0.5 * (p[0] + p[1]) - p[2]) for p in pixels]
    n = len(pixels)
    mean_rg, mean_yb = sum(rg) / n, sum(yb) / n
    var_rg = sum((v - mean_rg) ** 2 for v in rg) / n
    var_yb = sum((v - mean_yb) ** 2 for v in yb) / n
    return math.sqrt(var_rg + var_yb) + 0.3 * math.sqrt(mean_rg ** 2 + mean_yb ** 2)


def _detail_density(pixels: List[Tuple[int, int, int]], width: int, height: int) -> float:
    """Fraction of neighbouring pixels that differ enough to be an edge.

    A flat fill is smooth; a textured, lit street is not. This distinguishes a
    block of colour from a detailed world without needing to know the content.
    """
    if width < 3 or height < 3:
        return 0.0
    edges = 0
    total = 0
    for y in range(0, height, max(1, height // 120)):
        row = y * width
        for x in range(0, width - 1, max(1, width // 160)):
            a = pixels[row + x]
            b = pixels[row + x + 1]
            if abs(a[0] - b[0]) + abs(a[1] - b[1]) + abs(a[2] - b[2]) > 28:
                edges += 1
            total += 1
    return edges / total if total else 0.0


def profile_image(source: Any, *, sample: int = 200) -> Dict[str, Any]:
    """Measure a reference or a render. Accepts a path or an already-open image."""
    from PIL import Image

    image = Image.open(source) if isinstance(source, (str, Path)) else source
    image = image.convert("RGB")
    original_size = image.size
    # Downscale for stable statistics; the look does not live in one pixel.
    thumb = image.copy()
    thumb.thumbnail((sample, sample))

    width, height = thumb.size
    raw = list(thumb.getdata())
    pixels = [(r, g, b) for r, g, b in raw]

    hue_counts = [0.0] * HUE_BINS
    saturations: List[float] = []
    values: List[float] = []
    for r, g, b in pixels:
        h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        # Weight by saturation and brightness: a dark pixel carries almost no
        # colour identity, and averaging hue over near-greys produces noise.
        hue_counts[min(HUE_BINS - 1, int(h * HUE_BINS))] += s * (0.25 + v)
        saturations.append(s)
        values.append(v)
    total_weight = sum(hue_counts) or 1.0
    hue_distribution = [round(100 * c / total_weight, 1) for c in hue_counts]

    # Vertical brightness bands: a night street is dark above and lit below,
    # which is how a viewer reads sky, horizon and ground without being told.
    bands: List[float] = []
    band_h = max(1, height // 4)
    for band in range(4):
        top = band * band_h
        bottom = height if band == 3 else (band + 1) * band_h
        band_pixels = [values[y * width + x] for y in range(top, bottom)
                       for x in range(0, width, max(1, width // 40))]
        bands.append(round(100 * sum(band_pixels) / len(band_pixels), 1) if band_pixels else 0.0)

    quantized = thumb.quantize(colors=PALETTE_SIZE).convert("RGB")
    counts: Dict[Tuple[int, int, int], int] = {}
    for colour in quantized.getdata():
        counts[colour] = counts.get(colour, 0) + 1
    total_px = sum(counts.values()) or 1
    palette = [{"hex": "#%02x%02x%02x" % rgb, "share": round(100 * n / total_px, 1)}
               for rgb, n in sorted(counts.items(), key=lambda kv: -kv[1])]

    return {
        "size": original_size,
        "palette": palette,
        "hue_distribution": hue_distribution,
        "dominant_hue_degrees": round(
            (sum(i * c for i, c in enumerate(hue_distribution)) / max(0.001, sum(hue_distribution)))
            * (360 / HUE_BINS)),
        "mean_saturation": round(100 * sum(saturations) / max(1, len(saturations)), 1),
        "mean_brightness": round(100 * sum(values) / max(1, len(values)), 1),
        "brightness_bands": bands,
        "colourfulness": round(_colourfulness(pixels), 1),
        "detail_density": round(100 * _detail_density(pixels, width, height), 1),
    }


def _hue_distance(a: int, b: int) -> int:
    diff = abs(a - b) % HUE_BINS
    return min(diff, HUE_BINS - diff)


def compare(reference: Dict[str, Any], render: Dict[str, Any]) -> Dict[str, Any]:
    """Score a render against a reference profile and name every gap.

    Weights are a judgement, stated so they can be argued with: hue agreement
    matters most because a night neon street and a sunny field differ first in
    colour, then in light, then in how much detail the frame carries.
    """
    ref_hues = reference["hue_distribution"]
    out_hues = render["hue_distribution"]
    # Compare the shape of the hue distribution by cosine similarity, which
    # tolerates a small share moving between neighbouring bins.
    dot = sum(a * b for a, b in zip(ref_hues, out_hues))
    norm = (math.sqrt(sum(a * a for a in ref_hues)) * math.sqrt(sum(b * b for b in out_hues))) or 1.0
    hue_score = 100 * max(0.0, dot / norm)

    brightness_gap = abs(reference["mean_brightness"] - render["mean_brightness"])
    brightness_score = max(0.0, 100 - brightness_gap * 2.2)

    sat_gap = abs(reference["mean_saturation"] - render["mean_saturation"])
    saturation_score = max(0.0, 100 - sat_gap * 2.0)

    band_gap = sum(abs(a - b) for a, b in zip(reference["brightness_bands"],
                                               render["brightness_bands"])) / 4
    band_score = max(0.0, 100 - band_gap * 2.0)

    detail_ratio = (min(reference["detail_density"], render["detail_density"]) + 1) / \
                   (max(reference["detail_density"], render["detail_density"]) + 1)
    detail_score = 100 * detail_ratio

    colour_ratio = (min(reference["colourfulness"], render["colourfulness"]) + 5) / \
                   (max(reference["colourfulness"], render["colourfulness"]) + 5)
    colour_score = 100 * colour_ratio

    total = (0.34 * hue_score + 0.20 * brightness_score + 0.12 * saturation_score +
             0.14 * band_score + 0.12 * detail_score + 0.08 * colour_score)

    gaps: List[str] = []
    dominant = reference["dominant_hue_degrees"]
    if _hue_distance(round(dominant / 20) % HUE_BINS,
                     round(render["dominant_hue_degrees"] / 20) % HUE_BINS) > 2:
        gaps.append(f"colour world: reference sits at hue {dominant:.0f} degrees, "
                    f"render at {render['dominant_hue_degrees']:.0f}")
    if abs(reference["mean_brightness"] - render["mean_brightness"]) > 12:
        gaps.append(f"light level: reference is {reference['mean_brightness']:.0f}% bright, "
                    f"render is {render['mean_brightness']:.0f}%")
    if render["detail_density"] < reference["detail_density"] * 0.6:
        gaps.append(f"surface detail: reference carries {reference['detail_density']:.0f}% "
                    f"edge density, render {render['detail_density']:.0f}% -- surfaces are flat")
    if abs(reference["mean_saturation"] - render["mean_saturation"]) > 15:
        gaps.append(f"saturation: reference {reference['mean_saturation']:.0f}%, "
                    f"render {render['mean_saturation']:.0f}%")
    if abs(reference["brightness_bands"][0] - render["brightness_bands"][0]) > 15:
        gaps.append(f"sky/upper frame: reference {reference['brightness_bands'][0]:.0f}%, "
                    f"render {render['brightness_bands'][0]:.0f}%")
    if not gaps:
        gaps.append("no large gap in colour, light or detail; composition is not measured here")

    return {
        "score": round(total, 1),
        "components": {
            "hue": round(hue_score, 1), "brightness": round(brightness_score, 1),
            "saturation": round(saturation_score, 1), "brightness_bands": round(band_score, 1),
            "detail": round(detail_score, 1), "colourfulness": round(colour_score, 1),
        },
        "gaps": gaps,
        "verdict": ("close in colour and light" if total >= 75 else
                    "same visual family" if total >= 55 else
                    "different visual world" if total >= 35 else
                    "nothing in common"),
    }


def art_direction(reference: Dict[str, Any], *, limit: int = 8) -> str:
    """Turn a reference profile into instructions a builder can act on."""
    top = ", ".join(f"{p['hex']} ({p['share']}%)" for p in reference["palette"][:4])
    bands = reference["brightness_bands"]
    return (
        "Match this measured look:\n"
        f"- dominant palette: {top}\n"
        f"- dominant hue: {reference['dominant_hue_degrees']:.0f} degrees; "
        f"mean saturation {reference['mean_saturation']:.0f}%; "
        f"mean brightness {reference['mean_brightness']:.0f}%\n"
        f"- vertical light: top {bands[0]:.0f}% / upper-mid {bands[1]:.0f}% / "
        f"lower-mid {bands[2]:.0f}% / bottom {bands[3]:.0f}%\n"
        f"- detail density {reference['detail_density']:.0f}%, "
        f"colourfulness {reference['colourfulness']:.0f}\n"
        "Paint the surfaces, not just the shapes: gradients, glow, reflection, "
        "and many small details are what make these numbers move."
    )


def score_render(reference_profile: Dict[str, Any], render_image: Any) -> Dict[str, Any]:
    """Profile a render and score it against an already-measured reference."""
    render = profile_image(render_image)
    result = compare(reference_profile, render)
    result["render"] = render
    return result
