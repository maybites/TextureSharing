# PR review process (instructions for the agent)

This file is written for an AI coding agent. The maintainer starts a review with
something like:

> Review PR #71. Follow dev/README.md.

and does **not** read this file. You lead the review: you do the work, you tell
the maintainer at every step what you are doing, and you tell them exactly what
you need from them. This folder is not part of the release zip
(`.github/workflows/release.yml` excludes `/dev/`).

## Rules

- **Announce each phase** with one short line: `Step 2/5 – automated tests: …`.
- **When you need the maintainer, say so clearly** under a heading `Your turn:`
  with numbered, copy-pasteable actions. Then stop and wait.
- Keep messages short. Don't explain the tooling unless asked.
- **Never** commit, push, or post anything on GitHub without explicit approval.
- **Never** change the maintainer's own checkout (branch or files). All PR code
  lives in the review worktree. If you patch something there to keep testing,
  say so and list it in the review.
- Results only count if you ran them. Say what you did not test.

## Step 1/5 – Understand the PR

1. Read the PR: `gh pr view <nr>`, `gh pr diff <nr>`, and the files it touches.
2. Check prerequisites silently; only report what is missing:
   - `dev/` exists in this checkout (otherwise the maintainer is on the wrong branch).
   - A Blender executable. On macOS: `mdfind "kMDItemCFBundleIdentifier == 'org.blenderfoundation.blender'"`.
     If there are several, ask once which version to use.
   - Blender's Python has `cyndilib` and `cyomtlib` (needed for NDI/OMT).
3. Tell the maintainer, in at most ~8 lines: what the PR changes, the claims it
   makes (numbered, so you can refer to them later), and your test plan.
   `Your turn:` confirm or adjust the plan.

## Step 2/5 – Automated tests

1. Create the review profile (isolated Blender user folder + git worktree):
   ```sh
   python3 dev/review_pr.py setup <nr> --blender "<blender>" \
       --prefs-from "<user config dir>/<version>/config/userpref.blend"
   ```
   macOS user config dir: `~/Library/Application Support/Blender`. Skip
   `--prefs-from` if the file does not exist.
2. Run both matrices on master and on the PR, and compare:
   ```sh
   python3 dev/test_receive.py --blender "<blender>"                                  # master
   python3 dev/test_receive.py --blender "<blender>" --addon ~/BlenderReview/pr-<nr>/<module>
   python3 dev/test_send.py    --blender "<blender>"                                  # master
   python3 dev/test_send.py    --blender "<blender>" --addon ~/BlenderReview/pr-<nr>/<module>
   ```
   Add cases where the PR needs them (`--sizes`, `--protocols`, `--seconds`), or
   write an extra test next to them if the PR touches something they can't reach.
3. Report a short table: claim → result (with numbers), plus anything that failed.

## Step 3/5 – Live test in Blender

The maintainer tests by hand in a real Blender; you guide them through the
**Review chat** inside Blender, not the terminal.

1. `Your turn:` (give exactly these steps, with real paths filled in)
   1. Open the workspace: `code ~/BlenderReview/pr-<nr>/pr-<nr>.code-workspace`
   2. In VS Code run **Blender: Start** (command palette) and pick Blender <version>.
   3. In the 3D viewport press **N**, open the **Review** tab, write `ready` and press Enter.
2. Wait for the message in the background, so the maintainer can type in Blender
   while you are idle:
   ```sh
   python3 dev/chat.py <nr> wait          # run in the background; exits when a message arrives
   ```
   When it returns, read the message (and its screenshot, if any), act, answer
   with `python3 dev/chat.py <nr> say "…"`, and start `wait` again.
3. First check `~/BlenderReview/pr-<nr>/review/status.json`: `"addon"` must point
   into the review profile. If it is `null` or points elsewhere, stop and sort
   that out first (wrong workspace, add-on not enabled, …).
4. Start test sources yourself when needed (in the background, with Blender's
   Python, see *Tools*). Tell the maintainer which source name to pick.
5. Walk through a checklist **one item per chat message**: what to do, what they
   should see, how to answer (e.g. "reply ok / not ok, tick *With screenshot* if
   something looks wrong"). Build the checklist from the PR's claims plus the
   usual suspects: enable/disable, changing size, Flip, Rate, the image used in
   an EEVEE material, Blender→Blender, errors in `review/blender.log`.
6. You can look yourself at any time: `review/status.json` (live receivers and
   fps), `review/blender.log` (all output and tracebacks), and a screenshot by
   creating `review/screenshot.request` (result: `review/screenshot.png`).
7. If something breaks, find the cause before moving on. A local fix in the
   review worktree is fine to continue testing (VS Code reloads on save); tell
   the maintainer and note it for the review.
8. When done, say in the chat that the live test is finished and continue in the terminal.

## Step 4/5 – Review

1. Show the full draft in the terminal: what was tested and how, a claim/result
   table, must-fix items (with suggested code where you have it), smaller
   points, and what was not tested.
2. `Your turn:` approve or ask for changes, and choose the verdict (comment /
   request changes / approve).
3. Only then post it (with line comments where they help).

## Step 5/5 – Clean up

Stop any test sources you started. Ask whether to keep the profile. If not:
```sh
python3 dev/review_pr.py clean <nr>      # refuses if the worktree has changes; ask before --force
```

---

## Tools

| File | Use |
|---|---|
| `review_pr.py` | `setup <nr>` creates/updates `~/BlenderReview/pr-<nr>/` (`--root` or `$REVIEW_ROOT` to change), `clean <nr>`, `list` |
| `review_hook.py` | Copied into the profile's `scripts/startup/` by `setup`; writes `review/status.json`, `review/blender.log`, screenshots, and adds the **Review** chat tab |
| `chat.py` | Agent side of the chat: `<nr> say "…"`, `<nr> wait [--timeout s]` (exit 2 on timeout), `<nr> read`, `<nr> log` |
| `sender.py` | NDI/OMT test source, 60 fps, top half red / bottom half blue: `<blender-python> dev/sender.py ndi|omt [seconds] [w] [h]`, source name `texshare_test_ndi|omt` |
| `test_receive.py` | Headless NDI/OMT **receive** matrix (protocol × size): the add-on's receivers against `sender.py`; exceptions, frames, size, orientation; exit 1 on failure |
| `test_send.py` | Headless NDI/OMT **send** matrix (protocol × size × Flip texture): the add-on's senders render a test image off-screen, an independent receiver checks frames, size, orientation; exit 1 on failure |

`<blender-python>`: `"<blender>" -b --python-expr "import sys; print(sys.executable)"`.

### Review profile layout

```
~/BlenderReview/pr-<nr>/            BLENDER_USER_RESOURCES points here
  pr-<nr>.code-workspace            sets BLENDER_USER_RESOURCES for the VS Code extension
  <module>/                         git worktree of the PR (branch review/pr-<nr>)
  config/                           preferences of this profile only
  scripts/startup/review_hook.py
  scripts/addons/<module>           symlink, created by the VS Code extension
  review/                           status.json, blender.log, screenshot.png, chat.jsonl, shots/
```

### Why the isolated profile

Blender finds add-ons in its user folder and in the script directories set in
Preferences. The maintainer's normal checkout lives in such a script directory;
if the VS Code *Blender Development* extension linked a PR worktree into the
normal user folder, Blender would see two add-ons with the same name.
`BLENDER_USER_RESOURCES` gives the review its own user folder, so only the PR's
code is visible.

### Pitfalls

- Copied preferences contain the script directories; `setup` removes them only
  when `--blender` is given.
- Two Blenders sending at once (normal + review) need different source names.
- `cyndilib`/`cyomtlib` live in Blender's own Python and are shared by all profiles.
- NDI pads image rows to a multiple of 32 bytes; always test a width that is not
  a multiple of 8 (the matrix includes 558×292).
- Background Blender has no viewport: EEVEE refresh and UI only show in the live test.
  Off-screen GPU rendering works in background mode after `gpu.init()` (used by `test_send.py`).
- The add-on's pip installs can land in the user site-packages (Windows); the
  test scripts add it to `sys.path`. Don't start them with `python -I`.
- Blender does not let scripts switch the active sidebar tab; the maintainer
  has to click **Review** once.
- Tested on macOS with Blender 5.2. `review_pr.py` and `chat.py` are plain Python
  and should work on Windows/Linux, but that is untested.
