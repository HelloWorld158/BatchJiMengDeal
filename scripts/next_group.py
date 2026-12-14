"""Archive the current images_B batch and stage the next N unused scenes from images_Bs.

Run from the directory that holds jimeng_swap.py.

  python next_group.py [N] [--ref NAME] [--dry]

Pools are never emptied: scenes are copied into images_B, and the previous batch is
moved into images_B/_prev together with its .txt prompts. Usage is tracked by filename,
so an interrupted run cannot desynchronise a counter.
"""
import argparse
import os
import shutil
import sys

IMG_EXT = (".jpg", ".jpeg", ".png", ".webp", ".bmp")


def images_in(folder):
    if not os.path.isdir(folder):
        return []
    return [f for f in os.listdir(folder)
            if os.path.isfile(os.path.join(folder, f)) and f.lower().endswith(IMG_EXT)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("n", nargs="?", type=int, default=12)
    ap.add_argument("--ref", default=None, help="file in images_As to place into images_A")
    ap.add_argument("--dry", action="store_true", help="report only, change nothing")
    args = ap.parse_args()

    prev_dir = os.path.join("images_B", "_prev")
    pool = sorted(images_in("images_Bs"))
    used = set(images_in(prev_dir)) | set(images_in("images_B"))
    todo = [f for f in pool if f not in used]
    print("pool=%d used=%d remaining=%d" % (len(pool), len(used), len(todo)))
    if not todo:
        print("NO SCENES LEFT")
        return 1

    take = todo[: args.n]
    if args.dry:
        for f in take:
            print("would stage", f)
        return 0

    os.makedirs(prev_dir, exist_ok=True)
    for f in os.listdir("images_B"):
        src = os.path.join("images_B", f)
        if os.path.isfile(src):
            shutil.move(src, os.path.join(prev_dir, f))

    for f in take:
        shutil.copy2(os.path.join("images_Bs", f), os.path.join("images_B", f))

    if args.ref:
        for f in os.listdir("images_A"):
            os.remove(os.path.join("images_A", f))
        shutil.copy2(os.path.join("images_As", args.ref), os.path.join("images_A", args.ref))
        print("ref ->", args.ref)

    for f in sorted(images_in("images_B")):
        stem = os.path.splitext(f)[0]
        key = stem.split("_001_")[1].split("_")[0] if "_001_" in stem else stem
        print(key, f)
    return 0


if __name__ == "__main__":
    sys.exit(main())
