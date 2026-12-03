"""Headless NDI/OMT send tests (loopback on one machine).

    python3 dev/test_send.py --blender PATH [--addon DIR] [--protocols ndi,omt]
                             [--sizes 1920x1080,558x292] [--seconds 4]

For every protocol x size x "Flip texture" (off/on), Blender runs in background
mode, renders a test image into an off-screen buffer (top half red, bottom half
blue, as Blender displays it) and sends it through the add-on's own sender
class, the way the camera sender does. An independent receiver (plain
cyndilib / cyomtlib, not the add-on's receiver) checks:

- frames arrive, at what rate
- the received size matches
- orientation: NDI/OMT send the top row first, so with Flip off the top of the
  received frame must be red; with Flip on it must be blue

--addon defaults to the add-on folder this file lives in; point it at another
checkout (e.g. a review worktree) to test that code.
"""

import json
import sys
import time

SOURCE = "texshare_send_test"


def _user_site():
    # The add-on's pip installs can land in the user site-packages
    # (e.g. %APPDATA%\Python\Python313\site-packages on Windows)
    import site
    p = site.getusersitepackages()
    if p not in sys.path:
        sys.path.append(p)


# ------------------------------------------------------------ inside Blender: send

def send(addon, kind, w, h, flip, secs):
    import bpy
    import gpu
    import mathutils
    from gpu_extras.batch import batch_for_shader

    _user_site()
    sys.path.insert(0, addon)
    from fbs.FrameBufferSharingServer import FrameBufferSharingServer

    if bpy.app.background:
        gpu.init()
    off = gpu.types.GPUOffScreen(w, h)
    shader = gpu.shader.from_builtin("UNIFORM_COLOR")
    with off.bind():
        gpu.state.active_framebuffer_get().clear(color=(0.0, 0.0, 1.0, 1.0))     # blue
        with gpu.matrix.push_pop(), gpu.matrix.push_pop_projection():
            gpu.matrix.load_identity()
            gpu.matrix.load_projection_matrix(mathutils.Matrix.Identity(4))
            top = [(-1, 0), (1, 0), (1, 1), (-1, 0), (1, 1), (-1, 1)]           # upper half
            batch = batch_for_shader(shader, "TRIS", {"pos": top})
            shader.uniform_float("color", (1.0, 0.0, 0.0, 1.0))                  # red
            batch.draw(shader)

    # the senders send at the scene frame rate (Blender's default is 24)
    bpy.context.scene.render.fps, bpy.context.scene.render.fps_base = 60, 1.0
    server = FrameBufferSharingServer.create(SOURCE, kind.upper())
    server.setup()
    sent = 0
    t_end = time.time() + secs
    try:
        while time.time() < t_end:
            server.send_texture(off, w, h, flip)
            sent += 1
            time.sleep(1 / 120)        # the send thread drops frames it can't send in time
    finally:
        server.release()
        off.free()
    print(f"SENT {sent}", flush=True)


# ------------------------------------------------------------ independent receiver

def probe(kind, secs):
    import numpy as np

    _user_site()
    frames, size, top, bottom = 0, None, None, None
    t0 = time.time()

    if kind == "ndi":
        from cyndilib.finder import Finder
        from cyndilib.receiver import Receiver
        from cyndilib.video_frame import VideoFrameSync
        from cyndilib.wrapper.ndi_recv import RecvBandwidth, RecvColorFormat

        finder = Finder()
        finder.open()
        src = None
        while time.time() - t0 < 15 and src is None:
            finder.wait_for_sources(1)
            src = next((s for s in finder if SOURCE in s.name), None)
        if src is None:
            return {"error": "source not found"}
        rx = Receiver(color_format=RecvColorFormat.RGBX_RGBA, bandwidth=RecvBandwidth.highest)
        vf = VideoFrameSync()
        rx.frame_sync.set_video_frame(vf)
        rx.set_source(src)
        last_ts = None
        t0 = time.time()
        while time.time() - t0 < secs:
            rx.frame_sync.capture_video()
            v = rx.frame_sync.video_frame
            if v is not None and v.get_data_size() > 0:
                ts = v.get_timestamp_posix()
                if ts != last_ts:
                    last_ts = ts
                    frames += 1
                    w, h = v.get_resolution()
                    stride = v.get_line_stride()
                    a = v.get_array()
                    rows = a[: h * stride].reshape(h, stride)[:, : w * 4].reshape(h, w, 4)
                    size = [w, h]
                    top = rows[h // 8, w // 2, :3].tolist()
                    bottom = rows[h - 1 - h // 8, w // 2, :3].tolist()
                    del a, rows                  # release the view before the next capture
            time.sleep(0.002)
        rx.disconnect()
    else:
        import cyomtlib as omt

        name = None
        while time.time() - t0 < 15 and name is None:
            name = next((s for s in omt.discover(wait=1.0) if SOURCE in s), None)
        if name is None:
            return {"error": "source not found"}
        with omt.Receiver(name, video_format=omt.PreferredVideoFormat.BGRA) as rx:
            t0 = time.time()
            while time.time() - t0 < secs:
                f = rx.receive(omt.FrameType.VIDEO, timeout_ms=50)
                if isinstance(f, omt.VideoFrame):
                    frames += 1
                    p = f.packed()
                    h, w = p.shape[:2]
                    size = [w, h]
                    top = p[h // 8, w // 2, [2, 1, 0]].tolist()
                    bottom = p[h - 1 - h // 8, w // 2, [2, 1, 0]].tolist()
    return {"frames": frames, "fps": round(frames / secs, 1), "size": size,
            "top_rgb": top, "bottom_rgb": bottom}


# ------------------------------------------------------------ driver

def drive():
    import argparse
    import subprocess
    from pathlib import Path

    here = Path(__file__).resolve()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--blender", required=True)
    ap.add_argument("--addon", default=str(here.parent.parent))
    ap.add_argument("--protocols", default="ndi,omt")
    ap.add_argument("--sizes", default="1920x1080,558x292")
    ap.add_argument("--seconds", type=float, default=4)
    args = ap.parse_args()

    r = subprocess.run([args.blender, "-b", "--factory-startup", "--python-expr",
                        "import sys; print('PYEXE=' + sys.executable)"],
                       capture_output=True, text=True)
    pyexe = next(l[6:] for l in r.stdout.splitlines() if l.startswith("PYEXE="))

    def color(rgb):
        if not rgb:
            return "?"
        r_, g_, b_ = rgb
        return "red" if r_ > 128 and b_ < 128 else "blue" if b_ > 128 and r_ < 128 else str(rgb)

    failed = 0
    print(f"add-on: {args.addon}")
    print(f"{'case':<22} {'result':<6} {'fps':>5} {'size':>10}  top/bottom   notes")
    for kind in args.protocols.split(","):
        for size in args.sizes.split(","):
            w, h = (int(v) for v in size.split("x"))
            for flip in (False, True):
                sender = subprocess.Popen(
                    [args.blender, "-b", "--factory-startup", "--python", str(here), "--",
                     "send", args.addon, kind, str(w), str(h), str(int(flip)), str(args.seconds + 20)],
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
                try:
                    time.sleep(3)
                    out = subprocess.run([pyexe, str(here), "probe", kind, str(args.seconds)],
                                         capture_output=True, text=True, timeout=args.seconds + 60)
                finally:
                    sender.terminate()
                    try:
                        s_out = sender.communicate(timeout=10)[0]
                    except subprocess.TimeoutExpired:
                        sender.kill()
                        s_out = sender.communicate()[0]
                line = next((l for l in out.stdout.splitlines() if l.startswith("RESULT ")), None)
                res = json.loads(line[7:]) if line else {"error": "probe failed:\n" + out.stderr[-1500:]}

                notes = []
                if res.get("error"):
                    notes.append(res["error"])
                if "Traceback" in s_out:
                    notes.append("sender: " + s_out.strip().splitlines()[-1])
                if res.get("size") and res["size"] != [w, h]:
                    notes.append(f"size {res['size']}")
                if not res.get("frames"):
                    notes.append("no frames")
                want = ("blue", "red") if flip else ("red", "blue")
                got = (color(res.get("top_rgb")), color(res.get("bottom_rgb")))
                if res.get("frames") and got != want:
                    notes.append(f"expected {want[0]} on top")
                ok = not notes
                failed += not ok
                case = f"{kind} {size} flip={'on' if flip else 'off'}"
                fps = f"{res['fps']:.1f}" if res.get("fps") is not None else "-"
                print(f"{case:<22} {'PASS' if ok else 'FAIL':<6} {fps:>5} "
                      f"{'x'.join(map(str, res.get('size') or [])):>10}  {got[0]}/{got[1]:<6}  {'; '.join(notes)}",
                      flush=True)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    if "--" in sys.argv and sys.argv[sys.argv.index("--") + 1] == "send":
        _, addon, kind, w, h, flip, secs = sys.argv[sys.argv.index("--") + 1:]
        send(addon, kind, int(w), int(h), flip == "1", float(secs))
    elif len(sys.argv) > 1 and sys.argv[1] == "probe":
        print("RESULT " + json.dumps(probe(sys.argv[2], float(sys.argv[3]))), flush=True)
    else:
        drive()
