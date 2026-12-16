"""Create a runnable 即梦 swap workspace in a target folder.

python bootstrap.py <target_dir> [--profile DIR] [--force]

Copies the runner and every helper script into <target_dir> and creates the folder
layout they expect, including the browser profile directory that jimeng_swap.py needs
in order to reach 即梦 already signed in.

Needed because jimeng_swap.py resolves images_A, images_B and output relative to its
own file location, not the current directory.

A profile is login state, not source data. This script never copies one: it either
points at an existing profile you name, or creates an empty one for a first sign-in.

Never overwrites an existing file unless --force is given, so re-running it on a
workspace that already has prompts or results is safe.
"""
import argparse
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = ["jimeng_swap.py", "next_group.py", "montage_dir.py", "osd_strip.py",
           "crop2.py", "review_round.py", "preflight.py", "crop_stage.py", "paste_back.py"]
DIRS = ["images_A", "images_As", "images_B", os.path.join("images_B", "_prev"),
        "images_Bs", "accepted", "output"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("target")
    ap.add_argument("--profile", default=None,
                    help="existing browser profile dir to reuse; omit to create an empty profile/")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()

    target = os.path.abspath(args.target)
    os.makedirs(target, exist_ok=True)
    for d in DIRS:
        os.makedirs(os.path.join(target, d), exist_ok=True)

    if args.profile:
        profile = os.path.abspath(args.profile)
        if not os.path.isdir(profile):
            print("profile directory not found:", profile)
            return 1
        print("using existing profile:", profile)
        fresh = False
    else:
        profile = os.path.join(target, "profile")
        fresh = not os.path.isdir(profile)
        os.makedirs(profile, exist_ok=True)
        print("created empty profile/" if fresh else "kept existing profile/")

    for name in SCRIPTS:
        src = os.path.join(HERE, name)
        dst = os.path.join(target, name)
        if os.path.exists(dst) and not args.force:
            print("kept existing", name)
            continue
        shutil.copy2(src, dst)
        print("installed", name)

    req = os.path.join(HERE, "requirements.txt")
    if os.path.exists(req):
        shutil.copy2(req, os.path.join(target, "requirements.txt"))
        print("installed requirements.txt")

    print()
    print("workspace ready:", target)
    print("  reference set (images that already show the effect) -> images_As/")
    print("  scene set     (frames to inject into)              -> images_Bs/")
    print("Keep the two sets separate and consume both in filename order.")
    print("then, from inside the workspace:")
    print("  pip install -r requirements.txt")
    print("  python -m playwright install msedge   # or chromium")
    print("  python jimeng_swap.py --profile \"%s\" --prompt \"...\"" % profile)
    print("defaults: --workers 3 (three browser windows, profile cloned per window),")
    print("          --group-size 12, --new-chat boundary (one new conversation per group,")
    print("          none inside a group), --gen-count 1 (forces the page's 「N张」 switch down")
    print("          to 1 image per submission), and a 积分 pre-check that prints 积分不足 and")
    print("          submits nothing when the balance cannot cover the planned rounds.")
    print("          Use --workers 1 for a single serial window, --no-credit-check to skip the gate.")
    print("generation mode is fixed to image-generation; pick the model with --model")
    print("(default Seedream 4.7, or --model \"\" to keep whatever the page already has)")
    print("check any of it with: python preflight.py .")
    if fresh:
        print("to make this profile usable, sign in once:")
        print("  start msedge --user-data-dir \"%s\" https://jimeng.jianying.com/" % profile)
        print("or point --profile at an existing browser user data dir, e.g.")
        print("  %LOCALAPPDATA%\\Microsoft\\Edge\\User Data")
    print("a profile is one person's login state; never copy or share one between people")
    print("  python next_group.py 12 --ref <one file from images_As>")
    print("One group = one reference + N scenes (N defaults to 12).")
    print("Keep --group-size equal to N so the runner's conversation boundaries match the group you review.")
    print("Run one group unless the user asks for a number of consecutive groups.")
    print("Retry a rejected scene up to 3 times by default; the user can set a different limit.")
    print("Re-running the same group is a new pass in a new output dir; accepted/ only ever grows.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
