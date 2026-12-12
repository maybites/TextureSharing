"""Spout receiver (Windows).

Two ways to get a frame into the Blender image:

- GPU (default): Spout copies the sender's texture straight into the image's
  OpenGL texture. No pixels pass through Python, so 1080p60 costs well under a
  millisecond a frame. Needs Blender's OpenGL backend (the default on Windows).
- CPU: Spout copies the frame into RAM, then fast_upload's numpy path writes it
  into the image. Used when "GPU receive" is off, or by itself if the GPU path fails.

The GPU path only updates the GPU texture, not the image's pixels in RAM. EEVEE,
the viewport and the Image editor (see the live view in operators.py) show it;
anything that reads the pixels in RAM (Cycles, saving the image) sees an old frame.
Untick "GPU receive" for those.
"""

from typing import Optional
import ctypes
import logging

import numpy as np
import SpoutGL
import bpy
import gpu

from ..FrameBufferSharingClient import FrameBufferSharingClient
from ..fast_upload import (ImageUploader, FrameClock, POLL_INTERVAL, SLOW_CHECK_TICKS,
                           objects_using)


GL_RGBA = SpoutGL.enums.GL_RGBA
GL_TEXTURE_2D = 0x0DE1
GL_FRAMEBUFFER = 0x8D40
GL_COLOR_ATTACHMENT0 = 0x8CE0
GL_FRAMEBUFFER_ATTACHMENT_OBJECT_NAME = 0x8CD1
GL_DRAW_FRAMEBUFFER_BINDING = 0x8CA6
GL_TEXTURE_BINDING_2D = 0x8069
GL_SCISSOR_TEST = 0x0C11
GL_VIEWPORT = 0x0BA2


# ---- raw OpenGL helpers (opengl32.dll through ctypes, nothing to install) ----

_GL = {}


def _gl():
    if _GL:
        return _GL
    lib = ctypes.WinDLL("opengl32")
    lib.glGetIntegerv.argtypes = [ctypes.c_uint, ctypes.POINTER(ctypes.c_int)]
    lib.glBindTexture.argtypes = [ctypes.c_uint, ctypes.c_uint]
    lib.glIsEnabled.argtypes = [ctypes.c_uint]
    lib.glIsEnabled.restype = ctypes.c_ubyte
    lib.glEnable.argtypes = [ctypes.c_uint]
    lib.glDisable.argtypes = [ctypes.c_uint]
    lib.glViewport.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
    lib.wglGetProcAddress.restype = ctypes.c_void_p
    lib.wglGetProcAddress.argtypes = [ctypes.c_char_p]

    def proc(name, *args):
        addr = lib.wglGetProcAddress(name.encode())
        if not addr:
            raise RuntimeError(f"OpenGL function {name} not available")
        return ctypes.WINFUNCTYPE(None, *args)(addr)

    _GL["attach_param"] = proc("glGetFramebufferAttachmentParameteriv",
                               ctypes.c_uint, ctypes.c_uint, ctypes.c_uint,
                               ctypes.POINTER(ctypes.c_int))
    _GL["gen_mipmap"] = proc("glGenerateMipmap", ctypes.c_uint)
    _GL["lib"] = lib            # set last: _GL is only "ready" once everything worked
    return _GL


def _gl_int(pname):
    v = ctypes.c_int()
    _gl()["lib"].glGetIntegerv(pname, ctypes.byref(v))
    return v.value


def _texture_id(image):
    """OpenGL ID of Blender's GPU texture for an image.

    Image.bindcode is gone in Blender 5.x, so attach the texture to a framebuffer
    and ask OpenGL what is attached.
    """
    if gpu.platform.backend_type_get() != "OPENGL":
        raise RuntimeError("GPU receive needs Blender's OpenGL backend")
    tex = gpu.texture.from_image(image)
    fb = gpu.types.GPUFrameBuffer(color_slots=tex)
    v = ctypes.c_int()
    with fb.bind():
        _gl()["attach_param"](GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0,
                              GL_FRAMEBUFFER_ATTACHMENT_OBJECT_NAME, ctypes.byref(v))
    if v.value <= 0:
        raise RuntimeError("could not find the image's OpenGL texture")
    return v.value, tex          # keep tex referenced so Blender doesn't free it


class _FullTextureCopy:
    """Lift Blender's scissor clip and viewport while Spout copies into a texture.

    Blender leaves a scissor rectangle the size of its window active. Spout's copy
    respects it, so a frame taller than the window only got its bottom rows written
    (e.g. 1344 of 2048 on a 2048x2048 dome master). Restored afterwards.
    """
    def __init__(self, width, height):
        self.width, self.height = width, height

    def __enter__(self):
        lib = _gl()["lib"]
        self.scissor = bool(lib.glIsEnabled(GL_SCISSOR_TEST))
        vp = (ctypes.c_int * 4)()
        lib.glGetIntegerv(GL_VIEWPORT, ctypes.cast(vp, ctypes.POINTER(ctypes.c_int)))
        self.viewport = tuple(vp)
        if self.scissor:
            lib.glDisable(GL_SCISSOR_TEST)
        lib.glViewport(0, 0, self.width, self.height)
        return self

    def __exit__(self, *exc):
        lib = _gl()["lib"]
        lib.glViewport(*self.viewport)
        if self.scissor:
            lib.glEnable(GL_SCISSOR_TEST)
        return False


def _rebuild_mipmaps(tex_id):
    # Blender samples mipmaps when a surface is small or at an angle;
    # without this those would keep showing an old frame.
    prev = _gl_int(GL_TEXTURE_BINDING_2D)
    _gl()["lib"].glBindTexture(GL_TEXTURE_2D, tex_id)
    _gl()["gen_mipmap"](GL_TEXTURE_2D)
    _gl()["lib"].glBindTexture(GL_TEXTURE_2D, prev)


class SpoutClient(FrameBufferSharingClient):
    def __init__(self, name: str = "SpoutClient"):
        super().__init__(name)
        self.sender_name = name
        self.receiver: Optional[SpoutGL.SpoutReceiver] = None
        self.size = None
        self.clock = FrameClock()
        self.uploader = ImageUploader()     # CPU path, and the fps count for both paths
        self.tex_id = None
        self._gpu_tex = None
        self.gpu_failed = False
        self._u8 = None
        self.path = "connecting"

    # live numbers for the panel
    @property
    def fps(self):
        return self.uploader.fps

    def setup(self, sources):
        self.receiver = SpoutGL.SpoutReceiver()
        self.receiver.setReceiverName(self.sender_name)

    # The base class's per-frame hooks. timer_call below does all the work for Spout.
    def has_new_frame(self):
        return self.receiver.isFrameNew()

    def new_frame_image(self):
        return True

    def apply_frame_to_image(self, target_image: bpy.types.Image):
        pass

    def _fit(self, image, w, h):
        if tuple(image.size) != (w, h):
            image.scale(w, h)
        self.size = (w, h)
        self.tex_id = None
        self._u8 = None
        self.uploader._users = objects_using(image)

    def _is_new_frame(self):
        # Spout's frame counter tells new frames from repeats. Senders that don't
        # count (e.g. Synesthesia stays at 0) get FrameClock's rate limit instead.
        rx = self.receiver
        fnum = rx.getSenderFrame() if rx.isFrameCountEnabled() else 0
        return self.clock.is_new(fnum if fnum > 0 else None)

    # The receive methods return "resized", "new" (a new frame was written) or None.
    # isUpdated() is read exactly once per receive: Spout clears it when read.

    def _receive_gpu(self, image, flip):
        if self.tex_id is None or self.uploader._ticks % SLOW_CHECK_TICKS == 0:
            # look the texture up again now and then, in case Blender recreated it
            self.tex_id, self._gpu_tex = _texture_id(image)
        with _FullTextureCopy(*self.size):
            ok = self.receiver.receiveTexture(self.tex_id, GL_TEXTURE_2D, flip,
                                              _gl_int(GL_DRAW_FRAMEBUFFER_BINDING))
        if self.receiver.isUpdated():
            return "resized"
        if not ok or not self._is_new_frame():
            return None
        _rebuild_mipmaps(self.tex_id)
        # no image.update() here: it would upload the old RAM pixels over the new frame
        self.uploader.frames += 1
        self.uploader._refresh_views()
        return "new"

    def _receive_cpu(self, image, flip):
        w, h = self.size
        if self._u8 is None:
            self._u8 = np.zeros((h, w, 4), dtype=np.uint8)
        ok = self.receiver.receiveImage(self._u8, GL_RGBA, False, 0)
        if self.receiver.isUpdated():
            return "resized"
        if not ok or not self._is_new_frame():
            return None
        # receiveImage gives the top row first, like NDI and OMT
        self.uploader.upload(image, self._u8, w, h, flip=flip)
        return "new"

    def timer_call(self, item):
        if item.enable != 1:
            return None
        image = item.texs_image
        rx = self.receiver
        self.uploader.tick(image)

        if self.size is None:
            # not connected yet: a null read connects and tells us the sender size
            rx.receiveImage(None, GL_RGBA, False, 0)
            if rx.isUpdated():
                self._fit(image, rx.getSenderWidth(), rx.getSenderHeight())
            return POLL_INTERVAL

        if self.uploader._ticks % SLOW_CHECK_TICKS == 0 and tuple(image.size) != self.size:
            self._fit(image, *self.size)        # image swapped or resized by the user

        use_gpu = item.gpu_receive and not self.gpu_failed
        try:
            if use_gpu:
                self.path = "GPU"
                # receiveTexture keeps the sender's top-row-first order, which is
                # upside down in Blender, so flip unless the user asked for flipped
                result = self._receive_gpu(image, not item.is_flipped)
            else:
                self.path = "CPU"
                result = self._receive_cpu(image, item.is_flipped)
        except Exception as e:
            if not use_gpu:
                raise
            logging.warning(f"TextureSharing: GPU receive failed ({e!r}), using CPU from now on")
            self.gpu_failed = True
            return POLL_INTERVAL

        if result == "resized":
            size = (rx.getSenderWidth(), rx.getSenderHeight())
            if size != self.size:
                self._fit(image, *size)
        return POLL_INTERVAL

    def can_memory_buffer(self):
        return False

    def create_memory_buffer(self, texture_name: str, size: int):
        success = self.receiver.createMemoryBuffer(texture_name, size)
        if not success:
            logging.warning("Could not create memory buffer.")

    def read_memory_buffer(self, texture_name: str, buffer):
        success = self.receiver.readMemoryBuffer(texture_name, buffer, len(buffer))
        if not success:
            logging.warning("Could not write memory buffer.")

    def release(self):
        if self.receiver is not None:
            self.receiver.releaseReceiver()
            self.receiver = None
