"""Crop fractional regions of one image at native resolution and stack them, for reading small overlay text.

python crop2.py <image.jpg> <out.png> x0,y0,x1,y1 [x0,y0,x1,y1 ...]

Coordinates are fractions of width and height, so they survive image resizing.
Use this when osd_strip.py shows a label but not clearly enough to quote verbatim.
"""
import sys
from PIL import Image


def main():
    if len(sys.argv) < 4:
        print(__doc__)
        return 1
    src, out = sys.argv[1], sys.argv[2]
    boxes = [tuple(float(v) for v in b.split(",")) for b in sys.argv[3:]]

    im = Image.open(src).convert("RGB")
    w, h = im.size
    print("size", w, h)
    parts = []
    for (x0, y0, x1, y1) in boxes:
        c = im.crop((int(x0 * w), int(y0 * h), int(x1 * w), int(y1 * h)))
        c = c.resize((c.size[0] * 2, c.size[1] * 2), Image.LANCZOS)
        parts.append(c)

    height = max(p.size[1] for p in parts)
    sheet = Image.new("RGB", (sum(p.size[0] for p in parts) + 20 * len(parts), height), (0, 0, 0))
    x = 0
    for p in parts:
        sheet.paste(p, (x, 0))
        x += p.size[0] + 20
    sheet.save(out)
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
