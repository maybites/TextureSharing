#!/usr/bin/env python3
"""Set up (and clean up) an isolated Blender profile for reviewing a pull request.

    python3 dev/review_pr.py setup 70 [--blender PATH] [--prefs-from PATH/userpref.blend]
    python3 dev/review_pr.py clean 70 [--force]
    python3 dev/review_pr.py list

See dev/README.md for the whole workflow.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
MARKER = ".review_profile"          # only folders containing this are ever deleted


def git(*args, cwd=None, check=True):
    return subprocess.run(["git", *args], cwd=cwd, check=check, text=True,
                          capture_output=True)


def repo_root() -> Path:
    return Path(git("rev-parse", "--show-toplevel", cwd=HERE).stdout.strip())


def pr_dir(args) -> Path:
    return Path(args.root).expanduser().resolve() / f"pr-{args.number}"


def fail(msg):
    sys.exit(f"error: {msg}")


# ---------------------------------------------------------------- setup

def setup(args):
    repo = repo_root()
    module = args.module or repo.name
    root = pr_dir(args)
    wt = root / module
    branch = f"review/pr-{args.number}"

    # 1. worktree of the PR branch
    if wt.exists():
        print(f"updating existing worktree {wt}")
        git("fetch", args.remote, f"pull/{args.number}/head", cwd=wt)
        r = git("merge", "--ff-only", "FETCH_HEAD", cwd=wt, check=False)
        if r.returncode != 0:
            fail(f"cannot fast-forward {wt} (local changes or force-push?):\n{r.stderr}")
    else:
        root.mkdir(parents=True, exist_ok=True)
        git("fetch", args.remote, f"+pull/{args.number}/head:{branch}", cwd=repo)
        git("worktree", "add", str(wt), branch, cwd=repo)
        print(f"worktree {wt}  (branch {branch})")

    # 2. profile folders (created before the first Blender start, so Blender
    #    never falls back to your normal preferences)
    for sub in ("config", "scripts/startup", "scripts/addons", "review"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    (root / MARKER).write_text(f"review profile for PR #{args.number}\n")

    # 3. review hook, always refreshed so changes to dev/review_hook.py apply
    shutil.copy2(HERE / "review_hook.py", root / "scripts/startup/review_hook.py")

    # 4. optional: your normal preferences (theme, keymap), without script directories
    if args.prefs_from:
        src = Path(args.prefs_from).expanduser()
        if not src.is_file():
            fail(f"--prefs-from: {src} is not a file")
        shutil.copy2(src, root / "config/userpref.blend")
        if args.blender:
            clear_script_dirs(args.blender, root)
        else:
            print("WARNING: copied preferences may still list your script directories, which can\n"
                  "         load a second copy of the add-on. Pass --blender to clear them.")

    # 5. VS Code workspace for the Blender Development extension
    ws = root / f"pr-{args.number}.code-workspace"
    ws.write_text(json.dumps({
        "folders": [{"path": module}],
        "settings": {
            "blender.environmentVariables": {"BLENDER_USER_RESOURCES": str(root)},
            "blender.addon.moduleName": module,
            "blender.addon.reloadOnSave": True,
        },
    }, indent=2) + "\n")

    print(f"""
Review profile ready: {root}

  1. Open the workspace:   code "{ws}"
  2. Run "Blender: Start" and pick a Blender version.
  3. Test. Status and log are written to {root / 'review'}
     (status.json, blender.log; create screenshot.request for a screenshot)
  4. Clean up:             python3 {Path(__file__).relative_to(repo)} clean {args.number}

Without VS Code:  BLENDER_USER_RESOURCES="{root}" <blender>
                  (then enable the add-on once in Preferences > Add-ons)""")


def clear_script_dirs(blender, root):
    expr = (
        "import bpy\n"
        "dirs = bpy.context.preferences.filepaths.script_directories\n"
        "n = len(dirs)\n"
        "while len(dirs): dirs.remove(dirs[0])\n"
        "bpy.ops.wm.save_userpref()\n"
        "print('REVIEW cleared', n, 'script directories')\n"
    )
    env = dict(os.environ, BLENDER_USER_RESOURCES=str(root))
    r = subprocess.run([blender, "-b", "--python-expr", expr], env=env,
                       text=True, capture_output=True)
    line = next((l for l in r.stdout.splitlines() if l.startswith("REVIEW")), None)
    if not line:
        fail(f"could not clear script directories:\n{r.stdout[-2000:]}\n{r.stderr[-2000:]}")
    print(line[7:])


# ---------------------------------------------------------------- clean

def clean(args):
    repo = repo_root()
    root = pr_dir(args)
    if not (root / MARKER).exists():
        fail(f"{root} is not a review profile (no {MARKER}); not touching it")
    for wt in [p for p in root.iterdir() if (p / ".git").is_file()]:
        r = git("worktree", "remove", *(["--force"] if args.force else []), str(wt),
                cwd=repo, check=False)
        if r.returncode != 0:
            fail(f"{r.stderr.strip()}\n(commit/stash your changes, or use --force to discard them)")
        print(f"removed worktree {wt}")
    git("branch", "-D", f"review/pr-{args.number}", cwd=repo, check=False)
    shutil.rmtree(root)
    print(f"removed {root}")


def list_profiles(args):
    base = Path(args.root).expanduser()
    for p in sorted(base.glob("pr-*")):
        if (p / MARKER).exists():
            print(p)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=os.environ.get("REVIEW_ROOT", "~/BlenderReview"),
                    help="where review profiles live (default ~/BlenderReview or $REVIEW_ROOT)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("setup", help="create or update the review profile for a PR")
    s.add_argument("number", type=int)
    s.add_argument("--remote", default="origin")
    s.add_argument("--module", help="add-on folder/module name (default: this repo's folder name)")
    s.add_argument("--blender", help="Blender executable (used to clean copied preferences)")
    s.add_argument("--prefs-from", help="userpref.blend to copy (theme, keymap)")
    s.set_defaults(func=setup)

    c = sub.add_parser("clean", help="remove the worktree, branch and profile of a PR")
    c.add_argument("number", type=int)
    c.add_argument("--force", action="store_true", help="discard local changes in the worktree")
    c.set_defaults(func=clean)

    l = sub.add_parser("list", help="list review profiles")
    l.set_defaults(func=list_profiles)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
