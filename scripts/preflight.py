"""Check a workspace before generating anything, and say exactly what the user must supply.

python preflight.py [workspace_dir] [--profile DIR]

Reports one line per prerequisite with OK or MISS, plus the concrete ask for anything
missing. Exits non-zero when something is missing, so a run never starts half-equipped.

The profile check matters most: jimeng_swap.py needs a persistent browser profile that
is already signed in to 即梦, and that folder belongs to the person running the job. If
it is absent, stop and ask the user for it instead of guessing or borrowing one.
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
        report("OK", "images_As", "%d reference images" % refs, "")
    else:
        report("MISS", "images_As", "no reference images found",
               "ask the user for the reference set: images that already show the effect")

    scenes = count_images(os.path.join(ws, "images_Bs"))
    if scenes:
        report("OK", "images_Bs", "%d scene images" % scenes, "")
    else:
        report("MISS", "images_Bs", "no scene images found",
               "ask the user for the scene set: the frames to be modified")

    if os.path.isdir(profile):
        if looks_like_profile(profile):
            report("OK", "profile", profile)
        else:
            report("MISS", "profile", "folder exists but is not a browser profile: %s" % profile,
               "point --profile at a real browser user data dir (Windows: "
               "%LOCALAPPDATA%\\Microsoft\\Edge\\User Data or ...\\Google\\Chrome\\User Data), "
               "or open this folder with: start msedge --user-data-dir \"<profile>\" "
               "https://jimeng.jianying.com/ and sign in once")
    else:
        report("MISS", "profile", "no profile folder in the workspace: %s" % profile,
               "ask the user to provide their own browser profile folder that is already "
               "signed in to Jimeng. Easiest: create an empty one here, then "
               "'start msedge --user-data-dir \"<profile>\" https://jimeng.jianying.com/' and "
               "sign in once, or point at their existing Edge/Chrome user data dir. "
               "Never reuse another person's profile.")

    try:
        import playwright  # noqa: F401
        report("OK", "playwright", "importable")
    except ImportError:
        report("MISS", "playwright", "not installed",
               "pip install -r requirements.txt, then python -m playwright install msedge")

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
    print("workspace ready to run")
    return 0


if __name__ == "__main__":
    sys.exit(main())
