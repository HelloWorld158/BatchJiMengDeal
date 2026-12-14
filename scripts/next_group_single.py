"""Stage the next N scenes for a single-image (background + prompt) job.

Run from the directory that holds jimeng_swap.py.

  python next_group_single.py [N] [--dry]

Same staging contract as next_group.py, minus the reference: single-image mode
sends only the scene image per round, so there is nothing to place in images_A.
Leftovers in images_A from a pair job are reported and left untouched -
jimeng_swap.py --mode single ignores them; clear them yourself before switching
back to pair mode.

The pools are never emptied: scenes are copied into images_B, and the previous
batch is moved into images_B/_prev together with its .txt prompts. Usage is
tracked by filename, so an interrupted run cannot desynchronise a counter.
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
    ap.add_argument("--dry", action="store_true", help="report only, change nothing")
    args = ap.parse_args()

    leftovers = images_in("images_A")
    if leftovers:
        print("WARNING images_A is not empty (%d file(s)); single mode ignores it, "
              "but clear it before a pair job: %s" % (len(leftovers), ", ".join(leftovers)))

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

    for f in sorted(images_in("images_B")):
        stem = os.path.splitext(f)[0]
        print(stem, f)
    return 0


if __name__ == "__main__":
    sys.exit(main())
