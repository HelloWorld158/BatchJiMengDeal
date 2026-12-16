"""Composite generated crop results back onto their original frames.

The paste-back half of the small-target loop (crop_stage.py -> jimeng_swap.py -> here).
It reads the manifest crop_stage.py wrote, finds each generated result, and pastes it
back into the exact region of the original frame it was cropped from.

  python paste_back.py g24 [options]

  group            Group name; reads _manifest_g24.json.
  --outdir         Result directory produced by jimeng_swap.py (default output_g24).
  --dest           Where composites are written (default composite_g24). New files only -
                   source frames are never touched.
  --badge W,H      Jimeng stamps an AI badge in a corner of every download; the default
                   0.17,0.10 (fractions of the result's width/height, top-left corner) is
                   masked out so it never lands in the frame. "none" disables the mask.
  --feather        Gaussian blur radius softening the paste edge (default 2).
  --margin         Inner inset of the pasted region in pixels (default 3), so the seam
                   falls inside the crop border instead of on the target.
  --scale          Zoom factor for the 3x review crops (default 3).
  --aspect-tol     A result whose aspect ratio differs from the crop box by more than
                   this (default 0.2) is platform artwork, not the edited crop: reported
                   BAD-ASPECT and never pasted.
  --no-sheet       Skip the before/after QC sheets.

Per manifest entry the result is located by tag, accepting the name shapes the runner
produces (tag.png.png from the download-button path, tag.png / tag.jpg, or any file
containing the tag). Each composite is written as <dest>/<scene>.png, plus a zoomed
review crop _crops/<group>_<tag>_comp.png and 2x2 before/after sheets
_crops/<group>_qc<N>.png. Exits 1 when any entry is MISS, BAD-ASPECT or unreadable.

Run from the workspace directory that holds the manifest.
"""
import argparse
import json
import os
import sys

from PIL import Image, ImageDraw, ImageFilter

IMG_EXT = (".jpg", ".jpeg", ".png", ".webp", ".bmp")


def find_result(src_dir, tag):
    """Locate the generated result for a tag, tolerating the runner's name shapes."""
    if not os.path.isdir(src_dir):
        return None
    for name in (tag + ".png.png", tag + ".png", tag + ".jpg", tag + ".jpeg", tag + ".webp"):
        p = os.path.join(src_dir, name)
        if os.path.exists(p):
            return p
    for name in sorted(os.listdir(src_dir)):
        if tag in name and os.path.splitext(name)[1].lower() in IMG_EXT:
            return os.path.join(src_dir, name)
    return None


def find_source(entry):
    """Original frame for a manifest entry: recorded src first, then images_Bs."""
    src = entry.get("src")
    if src and os.path.exists(src):
        return src
    stem = entry["scene"]
    for folder in ("images_Bs", "."):
        if not os.path.isdir(folder):
            continue
        for name in os.listdir(folder):
            base, ext = os.path.splitext(name)
            if base == stem and ext.lower() in IMG_EXT:
                return os.path.join(folder, name)
    return None


def build_mask(w, h, badge, feather, margin):
    """Paste mask: inset rectangle, AI-badge corner cut out, edges feathered."""
    mask = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(mask)
    d.rectangle([margin, margin, w - margin - 1, h - margin - 1], fill=255)
    if badge:
        bw, bh = badge
        d.rectangle([0, 0, int(bw * w), int(bh * h)], fill=0)
    if feather > 0:
        mask = mask.filter(ImageFilter.GaussianBlur(feather))
    return mask


def parse_badge(text):
    if text.lower() in ("none", "0", ""):
        return None
    parts = text.replace(" ", "").split(",")
    if len(parts) != 2:
        raise SystemExit("--badge must be W,H fractions of the result (e.g. 0.17,0.10) or none")
    return float(parts[0]), float(parts[1])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("group")
    ap.add_argument("--outdir", default=None)
    ap.add_argument("--dest", default=None)
    ap.add_argument("--badge", default="0.17,0.10")
    ap.add_argument("--feather", type=float, default=2.0)
    ap.add_argument("--margin", type=int, default=3)
    ap.add_argument("--scale", type=int, default=3)
    ap.add_argument("--aspect-tol", type=float, default=0.2)
    ap.add_argument("--no-sheet", action="store_true")
    args = ap.parse_args()

    group = args.group
    manifest_path = "_manifest_%s.json" % group
    outdir = args.outdir or ("output_" + group)
    dest = args.dest or ("composite_" + group)
    crops_dir = "_crops"
    badge = parse_badge(args.badge)

    if not os.path.exists(manifest_path):
        print("MISS manifest", manifest_path)
        return 1
    with open(manifest_path, encoding="utf-8") as f:
        manifest = json.load(f)

    os.makedirs(dest, exist_ok=True)
    os.makedirs(crops_dir, exist_ok=True)

    n_ok = n_miss = n_bad = n_err = 0
    qc_tiles = []
    for m in manifest:
        tag, scene = m.get("tag"), m.get("scene")
        box = m.get("box")
        if not tag or not scene or not box:
            print("ERR  manifest entry without tag/scene/box:", m)
            n_err += 1
            continue
        src_result = find_result(outdir, tag)
        if src_result is None:
            print("MISS %s: no result for tag in %s/" % (tag, outdir))
            n_miss += 1
            continue
        src_orig = find_source(m)
        if src_orig is None:
            print("ERR  %s: original frame for scene '%s' not found" % (tag, scene))
            n_err += 1
            continue

        orig = Image.open(src_orig).convert("RGB")
        res = Image.open(src_result).convert("RGB")
        w, h = box[2] - box[0], box[3] - box[1]
        if abs((res.width / float(res.height)) - (w / float(h))) > args.aspect_tol:
            print("BAD-ASPECT %s: result %s vs box %dx%d (%s) - not pasted"
                  % (tag, res.size, w, h, src_result))
            n_bad += 1
            continue

        res = res.resize((w, h), Image.LANCZOS)
        mask = build_mask(w, h, badge, args.feather, args.margin)
        comp = orig.copy()
        comp.paste(res, (box[0], box[1]), mask)
        out_path = os.path.join(dest, scene + ".png")
        comp.save(out_path)

        c = comp.crop(box)
        c = c.resize((c.width * args.scale, c.height * args.scale), Image.LANCZOS)
        c.save(os.path.join(crops_dir, "%s_%s_comp.png" % (group, tag)))

        o = orig.crop(box)
        o = o.resize((o.width * args.scale, o.height * args.scale), Image.LANCZOS)
        tile = Image.new("RGB", (o.width * 2 + 8, o.height), (20, 20, 20))
        tile.paste(o, (0, 0))
        tile.paste(c, (o.width + 8, 0))
        qc_tiles.append((tag, tile))
        n_ok += 1
        print("OK   %s -> %s (result %s)" % (tag, out_path, res.size))

    if qc_tiles and not args.no_sheet:
        tw = max(t.width for _, t in qc_tiles)
        th = max(t.height for _, t in qc_tiles)
        per_sheet = 4
        for si in range(0, len(qc_tiles), per_sheet):
            chunk = qc_tiles[si:si + per_sheet]
            sheet = Image.new("RGB", (2 * (tw + 16) + 16, 2 * (th + 30) + 16), (24, 24, 24))
            d = ImageDraw.Draw(sheet)
            for j, (tag, tile) in enumerate(chunk):
                r, c = divmod(j, 2)
                x, y = 8 + c * (tw + 16), 8 + r * (th + 30)
                sheet.paste(tile, (x, y))
                d.text((x + 2, y + th + 6), tag, fill=(255, 255, 0))
            p = os.path.join(crops_dir, "%s_qc%d.png" % (group, si // per_sheet))
            sheet.save(p)
            print("sheet ->", p)

    print()
    print("group %s: ok=%d miss=%d bad-aspect=%d err=%d" % (group, n_ok, n_miss, n_bad, n_err))
    print("composites in %s/ - review the QC sheets, keepers go to accepted/%s/ as usual"
          % (dest, group))
    return 1 if (n_miss or n_bad or n_err) else 0


if __name__ == "__main__":
    sys.exit(main())
