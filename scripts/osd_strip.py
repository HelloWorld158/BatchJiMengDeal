"""Stack the top strip and the bottom-right label of every image in a folder so overlay text is readable.

python osd_strip.py <src_dir> <out.png>

Surveillance frames usually carry the camera name bottom-right and the timestamp top-left.
Read both before writing a prompt: quoting them verbatim is what keeps them intact.
"""
import os
import sys
from PIL import Image, ImageDraw

IMG_EXT = (".jpg", ".jpeg", ".png", ".webp", ".bmp")


def main():
    src, out = sys.argv[1], sys.argv[2]
    files = sorted(f for f in os.listdir(src) if f.lower().endswith(IMG_EXT))
    if not files:
        print("no images in", src)
        return 1

    tiles = []
    width = 1100
    for name in files:
        im = Image.open(os.path.join(src, name)).convert("RGB")
        w, h = im.size
        top = im.crop((0, 0, w, int(h * 0.13)))
        bottom = im.crop((int(w * 0.55), int(h * 0.80), w, h))
        top.thumbnail((width, 200))
        bottom.thumbnail((width, 200))
        tile_h = top.size[1] + bottom.size[1] + 34
        tile = Image.new("RGB", (width, tile_h), (10, 10, 10))
        y = 0
        tile.paste(top, (0, y)); y += top.size[1] + 4
        tile.paste(bottom, (0, y)); y += bottom.size[1] + 4
        stem = os.path.splitext(name)[0]
        key = stem.split("_001_")[1].split("_")[0] if "_001_" in stem else stem
        ImageDraw.Draw(tile).text((2, y + 2), key, fill=(255, 255, 0))
        tiles.append(tile)

    cols = 2
    rows = (len(tiles) + cols - 1) // cols
    tw = max(t.size[0] for t in tiles)
    th = max(t.size[1] for t in tiles)
    sheet = Image.new("RGB", (cols * (tw + 10) + 10, rows * (th + 10) + 10), (0, 0, 0))
    for i, t in enumerate(tiles):
        r, c = divmod(i, cols)
        sheet.paste(t, (10 + c * (tw + 10), 10 + r * (th + 10)))
    sheet.save(out)
    print(out, sheet.size)
    return 0


if __name__ == "__main__":
    sys.exit(main())
