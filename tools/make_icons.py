#!/usr/bin/env python3
"""Generate PocketDex PWA icons with Pillow (no external assets required).

Drawing happens at 4x supersampling and is downscaled with LANCZOS so the
rounded strokes stay smooth at small sizes.

Usage:
    python tools/make_icons.py            # writes web/icons/* and assets/icon.png
"""
from __future__ import annotations

from pathlib import Path

try:
    from PIL import Image, ImageDraw
except ImportError as exc:  # pragma: no cover
    raise SystemExit("Pillow is required: pip install pillow") from exc

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "web" / "icons"
ASSETS_DIR = ROOT / "assets"

BG = (11, 12, 14, 255)
BG_TOP = (24, 28, 34, 255)
BORDER = (43, 51, 62, 255)
INK = (245, 247, 250, 255)
ACCENT = (255, 90, 60, 255)

SS = 4  # supersampling factor


def _round_caps(draw, points, width, fill):
    radius = width / 2.0
    for x, y in points:
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=fill)


def render(size: int, *, rounded: bool = True, glyph_scale: float = 1.0, border: bool = True) -> Image.Image:
    canvas = size * SS
    img = Image.new("RGBA", (canvas, canvas), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    radius = int(canvas * (116.0 / 512.0)) if rounded else 0

    # Vertical background gradient: a slightly lighter top fading to near-black.
    for y in range(canvas):
        t = y / max(1, canvas - 1)
        color = tuple(int(BG_TOP[i] * (1 - t) + BG[i] * t) for i in range(3)) + (255,)
        draw.line([(0, y), (canvas, y)], fill=color)
    if rounded:
        mask = Image.new("L", (canvas, canvas), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, canvas - 1, canvas - 1), radius=radius, fill=255)
        img.putalpha(mask)
    elif not border:
        img.putalpha(Image.new("L", (canvas, canvas), 255))

    overlay = Image.new("RGBA", (canvas, canvas), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)

    if rounded and border:
        inset = canvas * (10.0 / 512.0)
        odraw.rounded_rectangle(
            (inset, inset, canvas - inset - 1, canvas - inset - 1),
            radius=int(canvas * (108.0 / 512.0)),
            outline=BORDER,
            width=max(1, int(canvas * (4.0 / 512.0))),
        )

    def scale(value: float) -> float:
        return (canvas / 512.0) * glyph_scale * value

    def px(x: float, y: float) -> tuple[float, float]:
        return (canvas / 2.0 + (x - 256.0) * scale(1.0), canvas / 2.0 + (y - 256.0) * scale(1.0))

    def lw(value: float) -> int:
        return max(1, int(round(scale(value))))

    # Pocket: a U shape built from two vertical strokes plus a clean semicircular
    # arc (a single wide polyline leaves hairline artifacts on the curve).
    pocket_w = lw(44.0)
    cx, cy = px(256.0, 268.0)
    r_outer = scale(142.0)
    odraw.arc((cx - r_outer, cy - r_outer, cx + r_outer, cy + r_outer), start=0, end=180, fill=INK, width=pocket_w)
    for x in (136.0, 376.0):
        odraw.line([px(x, 140.0), px(x, 276.0)], fill=INK, width=pocket_w)
        _round_caps(odraw, [px(x, 140.0)], pocket_w, INK)

    # Terminal prompt chevron in the accent colour.
    chev_w = lw(36.0)
    chevron = [px(204.0, 212.0), px(244.0, 252.0), px(204.0, 292.0)]
    odraw.line(chevron, fill=ACCENT, width=chev_w, joint="curve")
    _round_caps(odraw, chevron, chev_w, ACCENT)

    # Block cursor.
    cur_w = lw(36.0)
    cursor = [px(286.0, 292.0), px(322.0, 292.0)]
    odraw.line(cursor, fill=INK, width=cur_w)
    _round_caps(odraw, cursor, cur_w, INK)

    img = Image.alpha_composite(img, overlay)
    return img.resize((size, size), Image.LANCZOS)


def save(img: Image.Image, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, format="PNG", optimize=True)
    print(f"wrote {path.relative_to(ROOT)} ({img.size[0]}x{img.size[1]})")


def main() -> None:
    targets = [
        (render(192), OUT_DIR / "icon-192.png"),
        (render(512), OUT_DIR / "icon-512.png"),
        (render(32), OUT_DIR / "favicon-32.png"),
        (render(512, rounded=False, glyph_scale=0.8, border=False), OUT_DIR / "maskable-512.png"),
        (render(192, rounded=False, glyph_scale=0.8, border=False), OUT_DIR / "maskable-192.png"),
        (render(180, rounded=False, glyph_scale=0.92, border=False), OUT_DIR / "apple-touch-icon.png"),
        (render(512), ASSETS_DIR / "icon.png"),
    ]
    for img, path in targets:
        save(img, path)
    (ASSETS_DIR / "icon.svg").parent.mkdir(parents=True, exist_ok=True)
    (ASSETS_DIR / "icon.svg").write_text((OUT_DIR / "icon.svg").read_text(encoding="utf-8"), encoding="utf-8")


if __name__ == "__main__":
    main()