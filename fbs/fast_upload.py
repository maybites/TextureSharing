"""Fast CPU path from a received frame (8-bit pixels in RAM) into a Blender image.

Shared by receivers that hand over frames in RAM (NDI, OMT). Compared to
`image.pixels = array` it:
- reuses one float buffer instead of building a new list every frame,
- converts and flips the frame with numpy straight into that buffer,
- writes it with `pixels.foreach_set` (much faster than assigning `pixels`),
- tags the objects that use the image, so EEVEE re-renders the new frame,
- keeps a live fps count for the panel.
"""

import time

import bpy
import numpy as np

# Blender starts a timer's wait only after the call (and any redraw) has finished,
# so waiting 1/60 s really gives ~38 checks a second. Poll fast instead; a check
# with no new frame costs almost nothing.
POLL_INTERVAL = 1.0 / 250
# senders without usable frame numbers or timestamps are read at most this often.
# A bit above 60 on purpose: with Blender's 60 Hz loop a 1/60 s limit skips
# every other redraw.
UNCOUNTED_MAX_FPS = 75
# how often (in ticks) to re-check things that rarely change
SLOW_CHECK_TICKS = 120

# float32 on purpose: a Python float (float64) makes numpy convert every pixel in
# double precision and back, about 1.7x slower
_SCALE = np.float32(1.0 / 255.0)


def _tree_uses(tree, image, seen):
    """True if a node tree, or a node group inside it, uses the image."""
    if tree is None or tree.name in seen:
        return False
    seen.add(tree.name)
    for node in tree.nodes:
        if getattr(node, "image", None) == image:
            return True
        if _tree_uses(getattr(node, "node_tree", None), image, seen):
            return True
    return False


def objects_using(image):
    """Objects whose materials use the image, also inside node groups.

    Not covered: images used by the world or by geometry nodes.
    """
    names = []
    for ob in bpy.data.objects:
        for slot in getattr(ob, "material_slots", []):
            mat = slot.material
            if mat and _tree_uses(mat.node_tree, image, set()):
                names.append(ob.name)
                break
    return names


class FrameClock:
    """Decides whether a frame is new, from a frame id (timestamp/number) if the
    sender provides one, otherwise by limiting the rate."""

    def __init__(self):
        self.last_id = None
        self._last_t = 0.0

    def is_new(self, frame_id=None):
        if frame_id:                       # 0 / None: sender gives nothing usable
            if frame_id == self.last_id:
                return False
            self.last_id = frame_id
            return True
        now = time.perf_counter()
        if now - self._last_t < 1.0 / UNCOUNTED_MAX_FPS:
            return False
        self._last_t = now
        return True


class ImageUploader:
    def __init__(self):
        self.size = None
        self._f32 = None
        self._u8 = None
        self._users = []
        self._ticks = 0
        # live numbers (not shown in the panel yet; handy for testing and a future readout)
        self.path = "CPU"
        self.frames = 0
        self.fps = 0.0
        self._fps_t = time.perf_counter()
        self._fps_f = 0

    def tick(self, image):
        """Call once per timer tick."""
        self._ticks += 1
        now = time.perf_counter()
        if now - self._fps_t >= 1.0:
            self.fps = (self.frames - self._fps_f) / (now - self._fps_t)
            self._fps_t, self._fps_f = now, self.frames
        if self._ticks % SLOW_CHECK_TICKS == 0:
            self._users = objects_using(image)

    def upload(self, image, pixels, width, height, flip=False, bgra=False):
        """Write one frame into the image.

        pixels: 8-bit RGBA (or BGRA with bgra=True) holding width*height*4 values,
        flat or as rows, top row first (how NDI and OMT deliver frames). The image comes out the
        right way up; flip=True turns it upside down.
        """
        if tuple(image.size) != (width, height):
            image.scale(width, height)
        if self.size != (width, height) or self._f32 is None:
            self.size = (width, height)
            self._f32 = np.empty((height, width, 4), dtype=np.float32)
            self._u8 = np.empty((height, width, 4), dtype=np.uint8)
            self._users = objects_using(image)

        src = np.asarray(pixels).reshape(height, width, 4)
        if not flip:
            src = src[::-1]                # Blender images store the bottom row first
        out = self._f32
        if bgra:
            # swap B and R on the 8-bit values first, then one contiguous conversion
            # (swapping while converting to float is ~2x slower)
            rgba = self._u8
            rgba[..., 0] = src[..., 2]
            rgba[..., 1] = src[..., 1]
            rgba[..., 2] = src[..., 0]
            rgba[..., 3] = src[..., 3]
            src = rgba
        np.multiply(src, _SCALE, out=out, casting="unsafe")

        image.pixels.foreach_set(out.reshape(-1))
        image.update()
        self.frames += 1
        self._refresh_views()

    def _refresh_views(self):
        # EEVEE keeps showing its finished image until something in the scene
        # changes, so tag the objects that use this image as changed.
        for name in self._users:
            ob = bpy.data.objects.get(name)
            if ob:
                ob.update_tag(refresh={"OBJECT"})
        for win in bpy.context.window_manager.windows:
            for area in win.screen.areas:
                if area.type in {"VIEW_3D", "IMAGE_EDITOR"}:
                    area.tag_redraw()
