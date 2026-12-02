#!/usr/bin/env python3
"""Agent side of the review chat (the Blender side is the "Review" sidebar tab
added by review_hook.py). Messages live in <profile>/review/chat.jsonl.

    python3 dev/chat.py <nr> say "text"        post a message to the Blender panel
    python3 dev/chat.py <nr> wait [--timeout S] block until the user sends something,
                                                then print it (exit 0), or exit 2 on timeout
    python3 dev/chat.py <nr> read               print unread user messages (no waiting)
    python3 dev/chat.py <nr> log                print the whole conversation

<nr> is the PR number (profile ~/BlenderReview/pr-<nr>, or $REVIEW_ROOT) or a
profile path. "Unread" is tracked in review/chat.cursor.
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path


def profile(arg):
    p = Path(arg).expanduser()
    if p.is_dir():
        return p
    root = Path(os.environ.get("REVIEW_ROOT", "~/BlenderReview")).expanduser()
    return root / f"pr-{arg}"


def load(chat):
    if not chat.exists():
        return []
    out = []
    for line in chat.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def unread(review):
    cursor = review / "chat.cursor"
    seen = int(cursor.read_text()) if cursor.exists() else 0
    msgs = load(review / "chat.jsonl")
    new = [m for m in msgs[seen:] if m.get("from") == "user"]
    cursor.write_text(str(len(msgs)))
    return new


def show(msgs):
    for m in msgs:
        shot = f"\n  [screenshot: {m['screenshot']}]" if m.get("screenshot") else ""
        print(f"[{m.get('time', '')}] {m.get('from')}: {m.get('text', '')}{shot}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pr")
    ap.add_argument("cmd", choices=["say", "wait", "read", "log"])
    ap.add_argument("text", nargs="?")
    ap.add_argument("--timeout", type=float, default=1800)
    a = ap.parse_args()

    review = profile(a.pr) / "review"
    if not review.is_dir():
        sys.exit(f"no review folder at {review} (run review_pr.py setup first)")
    chat = review / "chat.jsonl"

    if a.cmd == "say":
        if not a.text:
            sys.exit("say needs a text")
        with open(chat, "a", encoding="utf-8") as f:
            f.write(json.dumps({"time": time.strftime("%H:%M:%S"), "from": "agent", "text": a.text}) + "\n")
        # our own message counts as read
        (review / "chat.cursor").write_text(str(len(load(chat))))
    elif a.cmd == "read":
        show(unread(review))
    elif a.cmd == "log":
        show(load(chat))
    elif a.cmd == "wait":
        end = time.time() + a.timeout
        while time.time() < end:
            new = unread(review)
            if new:
                show(new)
                return
            time.sleep(0.5)
        print("timeout: no message")
        sys.exit(2)


if __name__ == "__main__":
    main()
