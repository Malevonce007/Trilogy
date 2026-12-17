"""Turn any picture into assets/background.png for the TrilogyCH window.

    py -m pip install Pillow
    py tools/make_background.py path/to/picture.jpg [--focus-x 0.5]

The left 340 px of the window show the picture sharp; the rest is a dark,
blurred copy that sits behind the panels. --focus-x is the horizontal
position (0..1) of the part you want to keep in view, usually a face.
"""

import argparse
from pathlib import Path

from PIL import Image, ImageEnhance, ImageFilter

ASSETS = Path(__file__).resolve().parent.parent / "assets"
W, H = 1600, 1200
ART_W = 340        # must match ART_W in trilogych/app.py
ART_H = 640        # height of the sharp part; fades to dark below
FADE_START = 380   # bottom fade begins here


def cover(img: Image.Image, w: int, h: int, fx: float = 0.5, fy: float = 0.4) -> Image.Image:
    scale = max(w / img.width, h / img.height)
    img = img.resize((round(img.width * scale), round(img.height * scale)), Image.LANCZOS)
    x = min(max(round(img.width * fx - w / 2), 0), img.width - w)
    y = min(max(round(img.height * fy - h / 2), 0), img.height - h)
    return img.crop((x, y, x + w, y + h))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("picture")
    ap.add_argument("--focus-x", type=float, default=0.5)
    ap.add_argument("--out", default=str(ASSETS / "background.png"))
    a = ap.parse_args()

    src = Image.open(a.picture).convert("RGB")

    base = cover(src, W, H, a.focus_x).filter(ImageFilter.GaussianBlur(40))
    base = ImageEnhance.Brightness(base).enhance(0.22)

    art = cover(src, ART_W, ART_H, a.focus_x, 0.0)
    # alpha: solid on the left, fading out on the right edge and at the bottom
    alpha = Image.new("L", (ART_W, ART_H), 255)
    px = alpha.load()
    for y in range(ART_H):
        fy = 1.0 if y < FADE_START else max(0.0, 1 - (y - FADE_START) / (ART_H - FADE_START))
        for x in range(ART_W):
            fx = 1.0 if x < ART_W - 60 else (ART_W - x) / 60
            px[x, y] = round(255 * fx * fy ** 1.4)
    base.paste(art, (0, 0), alpha)

    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    base.save(a.out, optimize=True)
    print("wrote", a.out)


if __name__ == "__main__":
    main()
