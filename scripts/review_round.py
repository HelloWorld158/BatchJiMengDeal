"""One-shot review of a generation round.

python review_round.py <output_dir> <tag> [montage_dir] [scene_dir]

Prints one line per scene:

  slug  drift=%  lower=%  box=WxH  w/W=  at(x,y)

drift  share of pixels that changed - background preservation
lower  share of changed pixels in the bottom 60% - floor/foreground rebuild
box    bounding box of the largest changed blob below the top 40%, i.e. the injected object
w/W    box width over frame width - the cross-batch size comparison
at     box centre - tells you whether the object landed far away or in the foreground

Writes <tag>_close.png (fixed-window close-ups, sizes directly comparable) and
<tag>_full.png (full frames) into montage_dir, defaulting to the current directory.

Numbers rank a batch; they do not decide it. Open the montages before accepting.
"""
import glob
import os
import re
import sys

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage

IMG_EXT = (".jpg", ".jpeg", ".png", ".webp", ".bmp")
CLOSE_WINDOW = 300


def key_of(stem):
    m = re.search(r"_001_([A-Za-z0-9]+)_", stem)
    return m.group(1) if m else stem


def analyse(out_path, scene_path):
    stem = os.path.splitext(os.path.basename(out_path))[0]
    src = Image.open(scene_path).convert("RGB")
    out = Image.open(out_path).convert("RGB")
    if src.size != out.size:
        src = src.resize(out.size, Image.LANCZOS)
    diff = np.abs(np.asarray(src, dtype=np.int16) - np.asarray(out, dtype=np.int16)).max(axis=2)
    mask = diff > 40
    h, w = mask.shape
    lower = mask.copy()
    lower[: int(0.4 * h)] = False
    labels, n = ndimage.label(lower)
    if n == 0:
        return key_of(stem), stem, 0.0, 0.0, None
    sizes = ndimage.sum(lower, labels, index=np.arange(1, n + 1))
    ys, xs = np.where(labels == int(np.argmax(sizes)) + 1)
    box = (int(xs.mean()), int(ys.mean()), xs.max() - xs.min() + 1, ys.max() - ys.min() + 1)
    return key_of(stem), stem, mask.mean() * 100, lower.mean() * 100, box


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        return 1
    out_dir, tag = sys.argv[1], sys.argv[2]
    vis = os.path.abspath(sys.argv[3]) if len(sys.argv) > 3 else os.getcwd()
    scene_dir = sys.argv[4] if len(sys.argv) > 4 else "images_B"
    os.makedirs(vis, exist_ok=True)

    files = sorted(glob.glob(os.path.join(out_dir, "*.png")))
    if not files:
        print("no results in", out_dir)
        return 1

    rows = []
    for f in files:
        # Results are named <scene file>.png, so the stem may already end in .jpg.
        base = os.path.basename(f)
        stem = base[:-4] if base.lower().endswith(".png") else os.path.splitext(base)[0]
        scene = None
        for candidate in (stem, stem + ".jpg", stem + ".png"):
            path = os.path.join(scene_dir, candidate)
            if os.path.exists(path):
                scene = path
                break
        if scene is None:
            print("%-12s NO SOURCE SCENE (%s)" % (key_of(stem), stem))
            continue
        key, _, total, lower, box = analyse(f, scene)
        if box:
            cx, cy, bw, bh = box
            frame_w = Image.open(f).size[0]
            rows.append((key, stem, cx, cy))
            print("%-12s drift=%.2f%% lower=%.2f%% box=%dx%d w/W=%.3f at(%d,%d)"
                  % (key, total, lower, bw, bh, bw / float(frame_w), cx, cy))
        else:
            rows.append((key, stem, None, None))
            print("%-12s drift=%.2f%% lower=%.2f%% NO OBJECT" % (key, total, lower))

    cols = 5
    n_rows = (len(rows) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * (CLOSE_WINDOW + 10) + 10,
                              n_rows * (CLOSE_WINDOW + 24) + 10), (235, 235, 235))
    draw = ImageDraw.Draw(sheet)
    for i, (key, stem, cx, cy) in enumerate(rows):
        if cx is None:
            continue
        im = Image.open(os.path.join(out_dir, "%s.png" % stem))
        crop = im.crop((max(0, cx - CLOSE_WINDOW // 2), max(0, cy - CLOSE_WINDOW // 2),
                        cx + CLOSE_WINDOW // 2, cy + CLOSE_WINDOW // 2))
        crop = crop.resize((CLOSE_WINDOW, CLOSE_WINDOW), Image.LANCZOS)
        x, y = (i % cols) * (CLOSE_WINDOW + 10), (i // cols) * (CLOSE_WINDOW + 24)
        sheet.paste(crop, (x, y))
        draw.text((x, y + CLOSE_WINDOW + 4), key, fill=(0, 0, 0))
    close_path = os.path.join(vis, "%s_close.png" % tag)
    sheet.save(close_path)

    cell, cell_h, pad = 620, 349, 18
    cols2 = 2
    n_rows2 = (len(files) + cols2 - 1) // cols2
    big = Image.new("RGB", (cols2 * (cell + pad) + pad, n_rows2 * (cell_h + 22 + pad) + pad),
                    (235, 235, 235))
    bd = ImageDraw.Draw(big)
    for i, f in enumerate(files):
        r, c = divmod(i, cols2)
        x = pad + c * (cell + pad)
        y = pad + r * (cell_h + 22 + pad)
        im = Image.open(f).convert("RGB")
        im.thumbnail((cell, cell_h))
        big.paste(im, (x + (cell - im.width) // 2, y + (cell_h - im.height) // 2))
        bd.text((x, y + cell_h + 3), os.path.basename(f)[:70], fill=(0, 0, 0))
    full_path = os.path.join(vis, "%s_full.png" % tag)
    big.save(full_path)
    print("saved", close_path, "and", full_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
