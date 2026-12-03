"""Test source for NDI/OMT receiving.

Run with a Python that has cyndilib / cyomtlib (e.g. Blender's bundled Python):

    <blender-python> dev/sender.py ndi|omt [seconds] [width] [height]

Sends at 60 fps: top half red, bottom half blue (top row first, as NDI/OMT
expect), so a receiver can check orientation and colour order. The source
name is texshare_test_ndi / texshare_test_omt.
"""

import site
import sys
import time
from fractions import Fraction

# the add-on's pip installs can land in the user site-packages (e.g. on Windows)
if site.getusersitepackages() not in sys.path:
    sys.path.append(site.getusersitepackages())

import numpy as np

kind = sys.argv[1]
secs = float(sys.argv[2]) if len(sys.argv) > 2 else 3600
W = int(sys.argv[3]) if len(sys.argv) > 3 else 1920
H = int(sys.argv[4]) if len(sys.argv) > 4 else 1080

rgba = np.zeros((H, W, 4), np.uint8)
rgba[..., 3] = 255
rgba[: H // 2, :, 0] = 255     # top half red
rgba[H // 2 :, :, 2] = 255     # bottom half blue

t_end = time.time() + secs
n = 0
print(f"sending {kind} texshare_test_{kind} {W}x{H}", flush=True)
try:
    if kind == "ndi":
        from cyndilib.sender import Sender
        from cyndilib.video_frame import VideoSendFrame
        from cyndilib.wrapper.ndi_structs import FourCC

        sender = Sender("texshare_test_ndi")
        vf = VideoSendFrame()
        vf.set_fourcc(FourCC.RGBA)
        vf.set_resolution(W, H)
        vf.set_frame_rate(Fraction(60))
        sender.set_video_frame(vf)
        flat = rgba.ravel()
        with sender:
            while time.time() < t_end:
                sender.write_video(flat)       # blocks for one frame period
                n += 1
    elif kind == "omt":
        import cyomtlib as omt

        bgra = np.ascontiguousarray(rgba[..., [2, 1, 0, 3]])
        with omt.Sender("texshare_test_omt") as sender:
            while time.time() < t_end:
                sender.send_video(bgra, omt.Codec.BGRA, frame_rate=60, flags=omt.VideoFlags.ALPHA)
                n += 1
    else:
        sys.exit(f"unknown kind {kind!r} (ndi or omt)")
except KeyboardInterrupt:
    pass
print(f"sent {n} frames", flush=True)
