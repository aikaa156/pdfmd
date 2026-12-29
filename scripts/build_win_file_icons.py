#!/usr/bin/env python3
"""The icons of the file types for Windows: gui/win/Resources/filetypes/NAME.ico from the Mac's drawings (gui/mac/Resources/filetypes/svg, made by build_file_icons.py).
    python3 scripts/build_win_file_icons.py [--sheet FILE.png]
One for each type of gui/web/fileicons.json but `.bak`: a backup opens in whatever made it. 64 pixels and up are the large drawing, below it the small one. It needs Pillow and Edge or
Chrome (CHROME=FILE names another), as build_win_icon.py does. `--sheet` also writes all of them on a white and on a dark ground, to look at."""
import argparse, json, os, shutil, subprocess, sys, tempfile
from pathlib import Path

from PIL import Image

from build_win_icon import PROGRAMS, ROOT, write_ico

SVG, OUT = ROOT / "gui/mac/Resources/filetypes/svg", ROOT / "gui/win/Resources/filetypes"
SIZES = (256, 64, 48, 32, 24, 20, 16)
GAP = 8


def names():
    return [name for name in json.loads((ROOT / "gui/web/fileicons.json").read_text(encoding="utf-8"))["types"] if name != "bak"]


def render(browser, types):
    """Every type a row, every size a column in one picture, then cut apart."""
    at = {size: sum(s + GAP for s in SIZES[:k]) for k, size in enumerate(SIZES)}
    row = max(SIZES) + GAP
    body = "".join(f'<img src="{(SVG / (name + ("" if size >= 64 else "-small") + ".svg")).as_uri()}" width="{size}" height="{size}" style="position:absolute;left:{at[size]}px;top:{k * row}px">'
                   for k, name in enumerate(types) for size in SIZES)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        page, shot = Path(folder, "page.html"), Path(folder, "shot.png")
        page.write_text(f'<!doctype html><meta charset="utf-8"><style>html,body{{margin:0;background:transparent;overflow:hidden}}</style>{body}', encoding="utf-8")
        subprocess.run([browser, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={Path(folder, 'profile')}", "--hide-scrollbars", "--allow-file-access-from-files",
                        "--force-device-scale-factor=1", "--default-background-color=00000000", f"--window-size=600,{row * len(types)}", f"--screenshot={shot}", page.as_uri()],
                       check=True, timeout=60, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        sprite = Image.open(shot).convert("RGBA")
    return {name: {s: sprite.crop((at[s], k * row, at[s] + s, k * row + s)) for s in SIZES} for k, name in enumerate(types)}


def write_sheet(icons, path):
    small = [s for s in SIZES if s <= 64]
    wide, high, across = sum(s + GAP for s in small) + GAP, max(small) + GAP, 4
    rows = -(-len(icons) // across)
    sheet = Image.new("RGB", (wide * across, high * rows * 2), "#FFFFFF")
    sheet.paste("#1B1B1B", (0, high * rows, wide * across, high * rows * 2))
    for half in (0, 1):
        for k, sizes in enumerate(icons.values()):
            x, y = (k % across) * wide + GAP, (k // across + half * rows) * high + high - GAP
            for s in small:
                sheet.paste(sizes[s], (x, y - s), sizes[s])
                x += s + GAP
    sheet.save(path)


if __name__ == "__main__":
    ask = argparse.ArgumentParser()
    ask.add_argument("--sheet")
    given = ask.parse_args()
    browser = os.environ.get("CHROME") or next((p for q in PROGRAMS for p in [shutil.which(q)] if p), None)
    if not browser:
        sys.exit("no Edge or Chrome found: name one with CHROME=FILE")
    icons = render(browser, names())
    for name, sizes in icons.items():
        if any(p.getchannel("A").getextrema() != (0, 255) for p in sizes.values()):
            sys.exit(f"the browser drew no {name}, or without clear corners")
        write_ico(sizes, OUT / f"{name}.ico")
    if given.sheet:
        write_sheet(icons, given.sheet)
    print(f"{OUT.relative_to(ROOT)}: {len(icons)} icons, {sum((OUT / (n + '.ico')).stat().st_size for n in icons) // 1024} kB")
