#!/usr/bin/env python3
"""Draw the animated mark of the README: three floating sheets on a transparent background.

    python3 scripts/brand_gif.py [OUT.gif]      # docs/brand/logo.gif by default

The sheet colours and lettering come from scripts/build_brand.py; the blue
gradient tile is reserved for the macOS app icon (mark.svg / .icns).  Needs
fontTools (as that script does), rsvg-convert and ffmpeg.
"""
from __future__ import annotations

import math
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import build_brand as brand

SIDE, FPS, SECONDS = 256, 25, 4.4
# per page, back to front: angle and top left corner at rest, and what the fan adds
REST = [(-16, 45.517, 58.027), (-6, 58.919, 44.764), (6, 77.739, 32.224)]
FAN = [(-14, -12.0, 14.0), (-5, 0.5, 6.0), (4, 15.0, 4.0)]


def part(t, a, b):
    return max(0.0, min(1.0, (t - a) / (b - a)))


def pose(t):
    """How far the pile is fanned out and lifted, t seconds in."""
    if t < 2.2:
        u = part(t, 0.9, 1.45) - 1
        fan = 1 + 2.5 * u**3 + 1.5 * u**2 if t > 0.9 else 0.0
    else:
        fan = 0.5 + 0.5 * math.cos(math.pi * part(t, 2.8, 3.65))
    bob = -3.0 * math.sin(math.pi * part(t, 0.9, 3.65))
    return fan, bob


def sheet_defs():
    return (f"<defs>{brand.fade('a', brand.TEAL)}{brand.fade('b', brand.ROSE)}"
            f"{brand.fade('w', brand.SHEET)}{brand.fade('k', brand.HASH)}</defs>")


def pages(fan, bob, front_art):
    out = []
    for (r0, x0, y0), (dr, dx, dy), fill in zip(REST, FAN, "abw"):
        # subtle edge so the light front sheet reads clearly on both light and dark pages
        stroke = "#22304A" if fill == "w" else "#FFFFFF"
        opacity = ".18" if fill == "w" else ".35"
        body = f'<g transform="translate(-68 -38)">{front_art}</g>' if fill == "w" else ""
        dy_bob = bob * (1.2 if fill == "w" else 0.8 if fill == "b" else 0.4)
        out.append(f'<g transform="translate({x0 + dx * fan:.3f} {y0 + dy * fan + dy_bob:.3f}) '
                   f'rotate({r0 + dr * fan:.3f})">'
                   f'<rect width="120" height="168" rx="11" fill="url(#{fill})"/>'
                   f'<rect x=".6" y=".6" width="118.8" height="166.8" rx="10.4" fill="none" stroke="{stroke}" '
                   f'stroke-opacity="{opacity}" stroke-width="1.4"/>{body}</g>')
    return "".join(out)


def main():
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else brand.OUT / "logo.gif"
    front_art = brand.front(heading=True)
    defs = sheet_defs()
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)

        def draw(i):
            body = defs + pages(*pose(i / FPS), front_art)
            drawing = brand.svg(body, 240, 240, vb="8 4 240 240")
            (folder / f"{i:03d}.svg").write_text(drawing, encoding="utf-8")
            subprocess.run(["rsvg-convert", "-w", str(2 * SIDE), "-h", str(2 * SIDE), str(folder / f"{i:03d}.svg"),
                            "-o", str(folder / f"{i:03d}.png")], check=True)

        with ThreadPoolExecutor(4) as pool:
            list(pool.map(draw, range(int(SECONDS * FPS))))
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-framerate", str(FPS), "-i", str(folder / "%03d.png"), "-vf",
                        f"scale={SIDE}:{SIDE}:flags=lanczos,split[a][b];"
                        "[a]palettegen=max_colors=256:reserve_transparent=1:stats_mode=diff[p];"
                        "[b][p]paletteuse=dither=none:alpha_threshold=128:diff_mode=rectangle",
                        "-loop", "0", str(target)], check=True)


if __name__ == "__main__":
    main()
