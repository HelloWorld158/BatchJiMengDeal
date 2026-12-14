"""Preflight for the single-image (background + prompt) workflow.

python preflight_single.py [workspace_dir] [--profile DIR]

Identical to preflight.py except the reference set is optional: single-image
mode ships jobs with no 引用图 at all, so an empty images_As/ is reported as
OK, never MISS. Scenes, profile and Python dependencies stay mandatory.
"""
import argparse
import os
import sys

IMG_EXT = (".jpg", ".jpeg", ".png", ".webp", ".bmp")


def count_images(folder):
    if not os.path.isdir(folder):
        return None
    return sum(1 for f in os.listdir(folder)
               if f.lower().endswith(IMG_EXT) and os.path.isfile(os.path.join(folder, f)))


def looks_like_profile(folder):
    """A Chromium/Edge user data directory has a Default/ subfolder."""
    return os.path.isdir(folder) and os.path.isdir(os.path.join(folder, "Default"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("workspace", nargs="?", default=".")
    ap.add_argument("--profile", default=None)
    args = ap.parse_args()

    ws = os.path.abspath(args.workspace)
    profile = os.path.abspath(args.profile) if args.profile else os.path.join(ws, "profile")
    missing = []

    def report(state, name, detail, ask=""):
        print("%-5s %-12s %s" % (state, name, detail))
        if state == "MISS":
            print("      ask: %s" % ask)
            missing.append(name)

    if not os.path.isdir(ws):
        print("MISS workspace  no such directory:", ws)
        return 1

    refs = count_images(os.path.join(ws, "images_As"))
    if refs:
        report("OK", "images_As", "%d reference images (optional in single mode)" % refs, "")
    else:
        report("OK", "images_As", "no reference images - fine for single-image mode", "")

    scenes = count_images(os.path.join(ws, "images_Bs"))
    if scenes:
        report("OK", "images_Bs", "%d scene images" % scenes, "")
    else:
        report("MISS", "images_Bs", "no scene images found",
               "copy the user's background folder into images_Bs/")

    if os.path.isdir(profile):
        if looks_like_profile(profile):
            report("OK", "profile", profile)
        else:
            report("MISS", "profile", "folder exists but is not a browser profile: %s" % profile,
                   "sign in once: start msedge --user-data-dir \"%s\" https://jimeng.jianying.com/"
                   % profile)
    else:
        report("MISS", "profile", "no profile folder in the workspace: %s" % profile,
               "create it and sign in once (the runner waits for the first sign-in)")

    try:
        import playwright  # noqa: F401
        report("OK", "playwright", "importable")
    except ImportError:
        report("MISS", "playwright", "not installed", "pip install -r requirements.txt")

    for mod in ("PIL", "numpy", "scipy"):
        try:
            __import__(mod)
            report("OK", mod, "importable")
        except ImportError:
            report("MISS", mod, "not installed", "pip install -r requirements.txt")

    print()
    if missing:
        print("blocked on:", ", ".join(missing))
        return 1
    print("workspace ready for single-image mode")
    return 0


if __name__ == "__main__":
    sys.exit(main())
