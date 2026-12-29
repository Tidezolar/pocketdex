#!/usr/bin/env python3
"""Generate Android launcher icons from the PocketDex brand mark (Pillow required).

Writes:
    android/app/src/main/res/mipmap-*/ic_launcher.png           legacy launcher icon
    android/app/src/main/res/mipmap-*/ic_launcher_round.png     round variant
    android/app/src/main/res/mipmap-*/ic_launcher_foreground.png adaptive foreground layer
    android/app/src/main/res/drawable-nodpi/splash_icon.png     splash screen mark

Usage:
    python tools/make_android_icons.py
"""
from __future__ import annotations

from pathlib import Path
import sys

try:
    from PIL import Image, ImageDraw
except ImportError as exc:  # pragma: no cover
    raise SystemExit("Pillow is required: pip install pillow") from exc

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
from make_icons import render  # noqa: E402

RES = ROOT / "android" / "app" / "src" / "main" / "res"

# density name -> scale factor (mdpi is 1x)
DENSITIES = {"mdpi": 1.0, "hdpi": 1.5, "xhdpi": 2.0, "xxhdpi": 3.0, "xxxhdpi": 4.0}

LEGACY_DP = 48       # legacy ic_launcher.png size
FOREGROUND_DP = 108  # adaptive icon foreground layer size


def circle_mask(size: int) -> Image.Image:
    mask = Image.new("L", (size * 4, size * 4), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size * 4 - 1, size * 4 - 1), fill=255)
    return mask.resize((size, size), Image.LANCZOS)


def round_variant(img: Image.Image) -> Image.Image:
    out = img.copy()
    out.putalpha(Image.composite(out.getchannel("A"), Image.new("L", img.size, 0), circle_mask(img.size[0])))
    return out


def save(img: Image.Image, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, format="PNG", optimize=True)
    print(f"wrote {path.relative_to(ROOT)} ({img.size[0]}x{img.size[1]})")


def main() -> None:
    for density, scale in DENSITIES.items():
        folder = RES / f"mipmap-{density}"
        legacy_px = int(round(LEGACY_DP * scale))
        legacy = render(legacy_px)
        save(legacy, folder / "ic_launcher.png")
        save(round_variant(legacy), folder / "ic_launcher_round.png")

        fg_px = int(round(FOREGROUND_DP * scale))
        # Same artwork as the PWA maskable icon: full-bleed background, glyph inside the safe zone.
        foreground = render(fg_px, rounded=False, glyph_scale=0.8, border=False)
        save(foreground, folder / "ic_launcher_foreground.png")

    splash = render(512)
    save(splash, RES / "drawable-nodpi" / "splash_icon.png")


if __name__ == "__main__":
    main()