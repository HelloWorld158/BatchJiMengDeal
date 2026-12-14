"""Labelled contact sheet for a folder of images: python montage_dir.py <src> <out.png> [cols] [tile_w]"""
import os
import sys
from PIL import Image, ImageDraw

IMG_EXT = (".jpg", ".jpeg", ".png", ".webp", ".bmp")


def key_of(stem):
    return stem.split("_001_")[1].split("_")[0] if "_001_" in stem else stem


def main():
    src, out = sys.argv[1], sys.argv[2]
    cols = int(sys.argv[3]) if len(sys.argv) > 3 else 5
    tile_w = int(sys.argv[4]) if len(sys.argv) > 4 else 640

    files = sorted(f for f in os.listdir(src) if f.lower().endswith(IMG_EXT))
    if not files:
        print("no images in", src)
        return 1
    rows = (len(files) + cols - 1) // cols
    tile_h = int(tile_w * 9 / 16)
    pad = 26
    sheet = Image.new("RGB", (cols * (tile_w + 8) + 8, rows * (tile_h + pad + 8) + 8), (18, 18, 18))
    draw = ImageDraw.Draw(sheet)
    for i, name in enumerate(files):
        im = Image.open(os.path.join(src, name)).convert("RGB")
        im.thumbnail((tile_w, tile_h))
        r, c = divmod(i, cols)
        x = 8 + c * (tile_w + 8)
        y = 8 + r * (tile_h + pad + 8)
        sheet.paste(im, (x, y))
        draw.text((x + 2, y + tile_h + 6), key_of(os.path.splitext(name)[0]), fill=(255, 255, 255))
    sheet.save(out)
    print(out, len(files), "tiles")
    return 0


if __name__ == "__main__":
    sys.exit(main())
