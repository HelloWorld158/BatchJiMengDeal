"""Crop small-target regions out of scene frames, upscale them, and record a manifest.

A "small target" is an object that covers less than a threshold fraction of the frame
area (default 10%). Generating on the whole frame spends the model's resolution on
background it must not touch and renders the target mushy; the fix is geometric - crop
the target region, upscale it so the model sees it large, generate on the crop, then
paste the result back onto the full frame (see paste_back.py).

This is the crop side of that loop. The agent decides the target boxes by looking at
the frames (visually, or with a job-specific detector such as wheel_detect.py) and hands
them to this script as a draft box list. The script classifies each scene, crops and
upscales the small targets into the pool, and writes the manifest paste_back.py reads.

  python crop_stage.py --group g24 --boxes draft.json [options]

  --boxes draft.json  JSON list of {tag, scene, box, force?, skip?, ...extra}.
                      box is [x0, y0, x1, y1]; every value <= 1.0 is read as a fraction
                      of width/height, larger values as pixels. scene is the source
                      frame's stem (extension optional) inside --src-dir. Extra keys
                      (night, prompt, ...) ride through into the manifest.
  --group g24         Group name; the manifest is written to _manifest_g24.json.
  --src-dir           Folder holding the full frames (default images_Bs).
  --dest              Folder the crops are written to (default images_Bs).
  --scale             Upscale factor for each crop, LANCZOS (default 4).
  --threshold         Small-target area fraction (default 0.10). Below it = crop.
  --sheet out.png     Also render a verification contact sheet: every source frame with
                      its box drawn in red and an area-ratio label. Read it before
                      trusting a batch - a wrong box is a wasted generation.
  --dry               Classify and report only; write no crops and no manifest.
  --stage             Also copy this group's crops into images_B (moving the previous
                      images_B batch into images_B/_prev), so the group is ready to
                      generate without relying on images_Bs name order.

Classification rule: a scene is a small target when box_area / frame_area < threshold,
OR the entry carries "force": true (the client or the prompt said 小目标 / asked for a
zoomed local treatment - wording outranks geometry). "skip": true excludes a scene even
when it is under the threshold. Scenes that are neither are reported as full-frame and
left out of the manifest; they go through the normal whole-frame flow.

The manifest is the single source of truth for paste-back. Run from the workspace
directory that holds images_Bs/.
"""
import argparse
import json
import os
import shutil
import sys

from PIL import Image, ImageDraw

IMG_EXT = (".jpg", ".jpeg", ".png", ".webp", ".bmp")


def find_frame(src_dir, scene):
    """Resolve a scene stem to an existing file inside src_dir."""
    stem = os.path.splitext(scene)[0]
    if not os.path.isdir(src_dir):
        return None
    for name in os.listdir(src_dir):
        base, ext = os.path.splitext(name)
        if base == stem and ext.lower() in IMG_EXT:
            return os.path.join(src_dir, name)
    return None


def to_pixels(box, w, h):
    """Normalise a box to integer pixels. Fractions when every value <= 1."""
    vals = [float(v) for v in box]
    if max(abs(v) for v in vals) <= 1.0:
        x0, y0, x1, y1 = vals
        return (int(round(x0 * w)), int(round(y0 * h)),
                int(round(x1 * w)), int(round(y1 * h)))
    x0, y0, x1, y1 = vals
    return (int(round(x0)), int(round(y0)), int(round(x1)), int(round(y1)))


def classify(entry, ratio, threshold):
    """Return (is_small, reason). reason explains the decision for the report."""
    if entry.get("skip"):
        return False, "skip flag"
    if entry.get("force"):
        return True, "force (client/prompt wording)"
    if ratio < threshold:
        return True, "area %.2f%% < %.0f%%" % (ratio * 100, threshold * 100)
    return False, "area %.2f%% >= %.0f%% (full frame)" % (ratio * 100, threshold * 100)


def load_draft(path):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, list):
        raise SystemExit("draft must be a JSON list of {tag, scene, box, ...}")
    return data


def render_sheet(rows, out_path, cols=3, tile_w=320):
    """Contact sheet: each source frame with its box in red + a ratio label."""
    tiles = []
    for r in rows:
        im = Image.open(r["path"]).convert("RGB")
        w, h = im.size
        th = int(tile_w * h / float(w))
        tile = im.resize((tile_w, th), Image.LANCZOS)
        d = ImageDraw.Draw(tile)
        x0, y0, x1, y1 = r["box_px"]
        sx, sy = tile_w / float(w), th / float(h)
        d.rectangle([x0 * sx, y0 * sy, x1 * sx, y1 * sy], outline=(255, 0, 0), width=2)
        d.rectangle([0, 0, tile_w, 16], fill=(0, 0, 0))
        d.text((3, 3), "%s  %.1f%%  %s" % (r["tag"], r["ratio"] * 100,
                                           "CROP" if r["small"] else "full"),
               fill=(255, 255, 0))
        tiles.append(tile)
    if not tiles:
        return
    th = max(t.size[1] for t in tiles)
    rows_n = (len(tiles) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * (tile_w + 8) + 8, rows_n * (th + 8) + 8), (24, 24, 24))
    for i, t in enumerate(tiles):
        rr, cc = divmod(i, cols)
        sheet.paste(t, (8 + cc * (tile_w + 8), 8 + rr * (th + 8)))
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    sheet.save(out_path)
    print("sheet ->", out_path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--group", required=True)
    ap.add_argument("--boxes", required=True)
    ap.add_argument("--src-dir", default="images_Bs")
    ap.add_argument("--dest", default="images_Bs")
    ap.add_argument("--scale", type=int, default=4)
    ap.add_argument("--threshold", type=float, default=0.10)
    ap.add_argument("--sheet", default=None)
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--stage", action="store_true")
    args = ap.parse_args()

    draft = load_draft(args.boxes)
    manifest_path = "_manifest_%s.json" % args.group
    if os.path.exists(manifest_path) and not args.dry:
        raise SystemExit("manifest %s already exists; remove it or pick another group "
                         "(it is paste-back's source of truth)" % manifest_path)

    seen_tags = set()
    entries, sheet_rows = [], []
    n_crop = n_full = n_skip = n_err = 0

    for e in draft:
        tag = e.get("tag")
        scene = e.get("scene")
        box = e.get("box")
        if not tag or not scene or not box or len(box) != 4:
            print("ERR  %s: needs tag, scene, box=[x0,y0,x1,y1]" % tag)
            n_err += 1
            continue
        if tag in seen_tags:
            print("ERR  %s: duplicate tag" % tag)
            n_err += 1
            continue
        seen_tags.add(tag)

        path = find_frame(args.src_dir, scene)
        if path is None:
            print("ERR  %s: source frame for '%s' not found in %s/" % (tag, scene, args.src_dir))
            n_err += 1
            continue
        with Image.open(path) as im:
            w, h = im.size
        box_px = to_pixels(box, w, h)
        x0, y0, x1, y1 = box_px
        bw, bh = x1 - x0, y1 - y0
        if bw < 8 or bh < 8 or x0 < 0 or y0 < 0 or x1 > w or y1 > h:
            print("ERR  %s: box %s outside frame %dx%d" % (tag, box_px, w, h))
            n_err += 1
            continue
        ratio = (bw * bh) / float(w * h)
        small, reason = classify(e, ratio, args.threshold)

        entry = dict(e)
        entry.update({"scene": os.path.splitext(os.path.basename(path))[0],
                      "box": [x0, y0, x1, y1], "scale": args.scale,
                      "ratio": round(ratio, 5), "src": path.replace("\\", "/"),
                      "small": small, "reason": reason})
        sheet_rows.append({"tag": tag, "path": path, "box_px": box_px,
                           "ratio": ratio, "small": small})

        if not small:
            if e.get("skip"):
                n_skip += 1
            else:
                n_full += 1
            print("FULL %s  %s  (%s)" % (tag, scene, reason))
            continue

        n_crop += 1
        if args.dry:
            print("CROP %s  %s  box %dx%d  (%s)  [dry]" % (tag, scene, bw, bh, reason))
            continue
        with Image.open(path) as im:
            crop = im.crop((x0, y0, x1, y1)).convert("RGB")
            crop = crop.resize((crop.width * args.scale, crop.height * args.scale), Image.LANCZOS)
        os.makedirs(args.dest, exist_ok=True)
        out = os.path.join(args.dest, tag + ".png")
        crop.save(out)
        print("CROP %s  %s  %dx%d -> %dx%d  (%s)" % (tag, scene, bw, bh,
                                                     crop.width, crop.height, reason))
        entries.append(entry)

    if args.sheet:
        render_sheet(sheet_rows, args.sheet)

    print()
    print("group %s: crop=%d full=%d skip=%d err=%d  (threshold %.0f%%, scale x%d)"
          % (args.group, n_crop, n_full, n_skip, n_err, args.threshold * 100, args.scale))

    if args.dry:
        print("dry run: nothing written")
        return 1 if n_err else 0

    if not entries:
        print("no small targets to crop; manifest not written")
        return 1 if n_err else 0

    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(entries, f, ensure_ascii=False, indent=1)
    print("manifest ->", manifest_path, "(%d entries)" % len(entries))

    if args.stage:
        prev = os.path.join("images_B", "_prev")
        os.makedirs(prev, exist_ok=True)
        for name in os.listdir("images_B"):
            src = os.path.join("images_B", name)
            if os.path.isfile(src):
                shutil.move(src, os.path.join(prev, name))
        for ent in entries:
            shutil.copy2(os.path.join(args.dest, ent["tag"] + ".png"),
                         os.path.join("images_B", ent["tag"] + ".png"))
        print("staged %d crops into images_B/" % len(entries))

    print()
    print("next: write a <tag>.txt prompt beside each crop for what is visible in the")
    print("zoomed crop, run jimeng_swap.py --save-dir output_%s, then paste_back.py %s"
          % (args.group, args.group))
    return 1 if n_err else 0


if __name__ == "__main__":
    sys.exit(main())
