#!/usr/bin/env python3
"""Colophon's icon for Windows: gui/win/Resources/colophon.ico from the drawings in docs/brand/.
    python3 scripts/build_win_icon.py [--sheet FILE.png]
The Mac's three sheets without the tile behind them, as large as the square allows: on a dark taskbar the tile only made them small.
At 40 pixels and below the page has a grey edge, so that it does not melt into a white window, and a bolder `#`: Windows shrinks the 32-pixel
picture for the taskbar. 16 pixels has a drawing of its own here (P16). It needs Pillow and Edge or Chrome, which draws the SVGs
(CHROME=FILE names another). `--sheet` also writes every size on a dark and on a light ground, to look at."""
import argparse, io, os, re, shutil, struct, subprocess, sys, tempfile
from pathlib import Path
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
BRAND, OUT = ROOT / "docs" / "brand", ROOT / "gui" / "win" / "Resources" / "colophon.ico"
EDGE = "#8E98AB"
VIEW = {"mark": "187 172 650 650", "mark-small": "4.2 4.2 23.6 23.6", "mark-24": "2.6 2.6 18.8 18.8"}  # the square round the sheets
P16 = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" width="16" height="16"><rect x="0" y="3" width="3" height="10" fill="#67C2C0"/>
<rect x="13" y="4" width="3" height="10" fill="#67C2C0"/><rect x="1" y="1" width="9" height="13" fill="#E7879C"/><rect x="2" y="0" width="12" height="16" rx="1"
fill="#8E98AB"/><rect x="3" y="1" width="10" height="14" fill="#fff"/><path d="M5 3h2v10h-2zM9 3h2v10h-2zM4 5h8v2h-8zM4 9h8v2h-8z" fill="#3563B0"/></svg>"""
SIZES = {256: "mark", 128: "mark", 96: "mark", 64: "mark", 48: "mark", 40: "mark-small", 32: "mark-small", 24: "mark-24", 20: "mark-24", 16: "mark-16"}
PROGRAMS = ("msedge", "google-chrome", "chromium", "chrome", r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Google\Chrome\Application\chrome.exe", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge")


def swap(pattern, new, text):
    text, n = re.subn(pattern, new, text)
    return text if n == 1 else sys.exit(f"docs/brand has changed: {n} places instead of one for {pattern}")


def drawing(name, size):
    """The SVG without its tile, cut to the sheets, its ids made its own, as one page holds them all."""
    text = P16 if name == "mark-16" else (BRAND / f"{name}.svg").read_text(encoding="utf-8")
    if name == "mark":
        text = swap(r'<g clip-path="url\(#c\)"><path d="[^"]*" fill="url\(#t\)"/>', "<g>", text)
        text = swap(r'<path d="[^"]*" fill="none" stroke="url\(#r\)" stroke-width="14"/>', "", text)
    elif name != "mark-16":
        text = swap(r'<rect [^>]*fill="url\(#t\)"/>', "", text)
        text = swap(r'fill="url\(#w\)"', f'fill="url(#w)" stroke="{EDGE}" stroke-width=".7"', text)
    if name == "mark-small":
        text = swap(r'fill="url\(#k\)"', 'fill="url(#k)" stroke="#3563B0" stroke-width="4" stroke-linejoin="round"', text)
    if name in VIEW:
        text = swap(r'viewBox="[^"]*"', f'viewBox="{VIEW[name]}"', text)
    text = swap(r'(<svg [^>]*?)width="\d+" height="\d+"', rf'\1width="{size}" height="{size}"', text)
    return re.sub(r'(id="|url\(#)(\w+)', rf"\g<1>s{size}\2", text)


def render(browser):
    """Every size in one picture, side by side, then cut apart."""
    spots, x = {}, 0
    for size in SIZES:
        spots[size], x = x, x + size + 8
    body = "".join(f'<div style="position:absolute;left:{spots[s]}px;top:0;line-height:0">{drawing(n, s)}</div>' for s, n in SIZES.items())
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        page, shot = Path(folder, "page.html"), Path(folder, "shot.png")
        page.write_text(f'<!doctype html><meta charset="utf-8"><style>html,body{{margin:0;background:transparent;overflow:hidden}}</style>{body}', encoding="utf-8")
        subprocess.run([browser, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={Path(folder, 'profile')}", "--hide-scrollbars",
                        "--force-device-scale-factor=1", "--default-background-color=00000000", f"--window-size={max(x, 600)},400",
                        f"--screenshot={shot}", page.as_uri()], check=True, timeout=60, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        sprite = Image.open(shot).convert("RGBA")
    return {s: sprite.crop((spots[s], 0, spots[s] + s, s)) for s in SIZES}


def write_ico(images, path):
    parts = []
    for image in images.values():
        out = io.BytesIO()
        image.save(out, "PNG", optimize=True)
        parts.append(out.getvalue())
    at, head = 6 + 16 * len(parts), struct.pack("<HHH", 0, 1, len(parts))
    for size, part in zip(images, parts):
        head += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(part), at)
        at += len(part)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(head + b"".join(parts))


def write_sheet(images, path):
    width = sum(s + 16 for s in images) + 16
    sheet = Image.new("RGB", (width, 2 * 288), "#1B2733")
    sheet.paste("#F3F3F3", (0, 288, width, 576))
    for row in (0, 288):
        x = 16
        for size, image in images.items():
            sheet.paste(image, (x, row + 272 - size), image)
            x += size + 16
    sheet.save(path)


if __name__ == "__main__":
    ask = argparse.ArgumentParser()
    ask.add_argument("--sheet")
    given = ask.parse_args()
    browser = os.environ.get("CHROME") or next((p for q in PROGRAMS for p in [shutil.which(q)] if p), None)
    if not browser:
        sys.exit("no Edge or Chrome found: name one with CHROME=FILE")
    pictures = render(browser)
    if any(p.getpixel((p.width // 2, p.height // 2))[3] != 255 or p.getpixel((0, 0))[3] > 100 for p in pictures.values()):
        sys.exit("the browser drew no icon with clear corners")
    write_ico(pictures, OUT)
    if given.sheet:
        write_sheet(pictures, given.sheet)
    print(f"{OUT.relative_to(ROOT)}: {len(pictures)} sizes, {OUT.stat().st_size} bytes")
