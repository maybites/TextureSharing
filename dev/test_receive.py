"""Headless NDI/OMT receive tests (loopback on one machine).

    python3 dev/test_receive.py --blender PATH [--addon DIR] [--protocols ndi,omt]
                                [--sizes 1920x1080,558x292] [--seconds 5]

For every protocol x size it starts dev/sender.py with Blender's bundled
Python, then runs Blender in background mode with this same file, which
receives through the add-on's own client classes (calling timer_call the way
bpy.app.timers would) and checks:

- no exception, frames arrive
- image size matches the sender
- orientation: the sender's top half (red) is at the top of the Blender image

--addon defaults to the add-on folder this file lives in; point it at another
checkout (e.g. a review worktree) to test that code.
"""

import json
import sys


def _user_site():
    # The add-on's pip installs can land in the user site-packages
    # (e.g. %APPDATA%\\Python\\Python313\\site-packages on Windows)
    import site
    p = site.getusersitepackages()
    if p not in sys.path:
        sys.path.append(p)


# ------------------------------------------------------------ inside Blender

def receive(addon, kind, secs):
    import time
    import types
    import bpy
    import numpy as np

    _user_site()
    sys.path.insert(0, addon)
    from fbs.FrameBufferSharingClient import FrameBufferSharingClient

    img = bpy.data.images.new("rx", 64, 64, alpha=True)
    item = types.SimpleNamespace(enable=1, texs_image=img, is_flipped=False, refresh_rate=100)
    want = f"texshare_test_{kind}"

    t0 = time.time()
    if kind == "ndi":
        from cyndilib.finder import Finder
        finder = Finder()
        finder.open()
        servers = []
        while time.time() - t0 < 15 and not servers:
            finder.wait_for_sources(1)
            servers = [s for s in finder if want in s.name]
        name = servers[0].name if servers else None
    else:
        import cyomtlib as omt
        servers = []
        while time.time() - t0 < 15 and not servers:
            servers = [s for s in omt.discover(wait=1.0) if want in s]
        name = servers[0] if servers else None
    if not name:
        return {"error": f"source {want} not found"}

    client = FrameBufferSharingClient.create(name, kind.upper())
    client.setup(servers)

    calls, times, error = 0, [], None
    t0 = time.time()
    try:
        while time.time() - t0 < secs:
            a = time.perf_counter()
            r = client.timer_call(item)
            times.append(time.perf_counter() - a)
            calls += 1
            time.sleep(r or 0)
    except Exception as e:
        import traceback
        error = "".join(traceback.format_exception_only(type(e), e)).strip()
        traceback.print_exc()
    dur = time.time() - t0

    w, h = img.size
    px = np.empty(w * h * 4, np.float32)
    img.pixels.foreach_get(px)
    px = px.reshape(h, w, 4)
    top, bottom = px[h - 1 - h // 8, w // 2, :3], px[h // 8, w // 2, :3]
    up = getattr(client, "uploader", None)
    try:
        client.release()
        released = True
    except Exception as e:
        released = f"{type(e).__name__}: {e}"
    times = np.array(times) if times else np.zeros(1)
    return {
        "error": error, "size": [w, h], "calls": calls,
        "frames": up.frames if up else None,
        "fps": round(up.frames / dur, 1) if up else None,
        "call_median_ms": round(float(np.median(times)) * 1e3, 2),
        "call_max_ms": round(float(times.max()) * 1e3, 1),
        "top_rgb": [round(float(v), 2) for v in top],
        "bottom_rgb": [round(float(v), 2) for v in bottom],
        "released": released,
    }


# ------------------------------------------------------------ driver

def drive():
    import argparse
    import os
    import subprocess
    import time
    from pathlib import Path

    here = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--blender", required=True)
    ap.add_argument("--addon", default=str(here.parent))
    ap.add_argument("--protocols", default="ndi,omt")
    ap.add_argument("--sizes", default="1920x1080,558x292")
    ap.add_argument("--seconds", type=float, default=5)
    args = ap.parse_args()

    r = subprocess.run([args.blender, "-b", "--factory-startup", "--python-expr",
                        "import sys; print('PYEXE=' + sys.executable)"],
                       capture_output=True, text=True)
    pyexe = next(l[6:] for l in r.stdout.splitlines() if l.startswith("PYEXE="))

    failed = 0
    print(f"add-on: {args.addon}")
    print(f"{'case':<16} {'result':<6} {'fps':>6} {'size':>10}  orientation   notes")
    for kind in args.protocols.split(","):
        for size in args.sizes.split(","):
            w, h = (int(v) for v in size.split("x"))
            sender = subprocess.Popen([pyexe, str(here / "sender.py"), kind,
                                       str(args.seconds + 30), str(w), str(h)],
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                time.sleep(2)
                out = subprocess.run(
                    [args.blender, "-b", "--factory-startup", "--python", __file__, "--",
                     "receive", args.addon, kind, str(args.seconds)],
                    capture_output=True, text=True, timeout=args.seconds + 60)
            finally:
                sender.terminate()
                sender.wait()
            line = next((l for l in out.stdout.splitlines() if l.startswith("RESULT ")), None)
            res = json.loads(line[7:]) if line else {"error": "no result:\n" + out.stderr[-1500:]}

            notes = []
            if res.get("error"):
                notes.append(res["error"])
            if res.get("size") and res["size"] != [w, h]:
                notes.append(f"size {res['size']}")
            top, bottom = res.get("top_rgb"), res.get("bottom_rgb")
            orient = "?"
            if top and bottom:
                if top[0] > 0.5 and bottom[2] > 0.5:
                    orient = "ok"
                elif top[2] > 0.5 and bottom[0] > 0.5:
                    orient = "UPSIDE DOWN"
                else:
                    orient = f"{top}/{bottom}"
            if orient != "ok":
                notes.append("orientation")
            if res.get("released") not in (True, None):
                notes.append(f"release: {res['released']}")
            if res.get("frames") == 0:
                notes.append("no frames")
            ok = not notes
            failed += not ok
            # the add-on before PR #70 has no frame counter: estimate from call time
            fps = res.get("fps")
            if fps is not None:
                fps = f"{fps:.1f}"
            elif res.get("error") or not res.get("call_median_ms"):
                fps = "-"
            else:
                fps = f"~{1000 / res['call_median_ms']:.1f}"
            print(f"{kind + ' ' + size:<16} {'PASS' if ok else 'FAIL':<6} {fps:>6} "
                  f"{'x'.join(map(str, res.get('size') or [])):>10}  {orient:<12}  {'; '.join(notes)}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    if "--" in sys.argv and sys.argv[sys.argv.index("--") + 1] == "receive":
        _, addon, kind, secs = sys.argv[sys.argv.index("--") + 1:]
        print("RESULT " + json.dumps(receive(addon, kind, float(secs))), flush=True)
    else:
        drive()
