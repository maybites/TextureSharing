"""Review hook for a TextureSharing review profile.

dev/review_pr.py copies this file into <profile>/scripts/startup/, so Blender
loads it on every start of that profile (and only there). It writes to
<profile>/review/:

- blender.log     everything Blender's Python prints, tracebacks included
- status.json     once a second: Blender version, which add-on copy is loaded,
                  all receivers and active clients (fps, frames, image size)
- screenshot.png  taken when a file named screenshot.request appears
- chat.jsonl      the review chat: a "Review" tab in the 3D viewport sidebar
                  (N panel) to exchange messages with the agent (dev/chat.py)
"""

import json
import sys
import textwrap
import time
from pathlib import Path

import bpy

OUT = Path(bpy.utils.user_resource("SCRIPTS")).parent / "review"
INTERVAL = 0.5


class _Tee:
    def __init__(self, stream, file):
        self._stream, self._file = stream, file

    def write(self, text):
        self._file.write(text)
        return self._stream.write(text)

    def flush(self):
        self._file.flush()
        self._stream.flush()

    def __getattr__(self, name):
        return getattr(self._stream, name)


def _addon():
    """The loaded add-on package and its operators module (holds the live clients)."""
    for name, mod in list(sys.modules.items()):
        if name.endswith(".operators") and hasattr(mod, "db_clientInstances"):
            pkg = sys.modules.get(name.rsplit(".", 1)[0])
            return pkg, mod
    return None, None


def _receivers():
    out = []
    for scene in bpy.data.scenes:
        for item in getattr(scene, "TEXS_imgs", []):
            img = item.texs_image
            out.append({
                "scene": scene.name, "name": item.name, "server": item.texs_server,
                "type": item.streaming_type, "enable": bool(item.enable),
                "is_flipped": bool(item.is_flipped), "refresh_rate_ms": item.refresh_rate,
                "image": img.name if img else None,
                "image_size": list(img.size) if img else None,
            })
    return out


def _clients(ops):
    out = []
    for db_id, client in getattr(ops, "db_clientInstances", {}).items():
        up = getattr(client, "uploader", None)
        out.append({
            "id": db_id, "class": type(client).__name__, "source": getattr(client, "name", None),
            "connected": getattr(client, "receiver", None) is not None,
            "fps": round(getattr(client, "fps", 0.0) or 0.0, 1) if hasattr(client, "fps") else None,
            "frames": up.frames if up else None,
        })
    return out


def _screenshot():
    req = OUT / "screenshot.request"
    if not req.exists():
        return None
    req.unlink()
    wm = bpy.context.window_manager
    if not wm.windows:
        return "no window (background mode)"
    win = wm.windows[0]
    path = OUT / "screenshot.png"
    try:
        with bpy.context.temp_override(window=win, screen=win.screen, area=win.screen.areas[0]):
            bpy.ops.screen.screenshot(filepath=str(path), check_existing=False)
        return str(path)
    except Exception as e:                       # never let the hook break Blender
        return f"screenshot failed: {e}"


def _tick():
    try:
        pkg, ops = _addon()
        status = {
            "time": time.strftime("%H:%M:%S"),
            "blender": bpy.app.version_string,
            "file": bpy.data.filepath or None,
            "addon": getattr(pkg, "__file__", None),
            "receivers": _receivers(),
            "clients": _clients(ops) if ops else [],
        }
        shot = _screenshot()
        if shot:
            status["screenshot"] = shot
        if _chat_reload():
            _redraw()
        tmp = OUT / "status.json.tmp"
        tmp.write_text(json.dumps(status, indent=2))
        tmp.replace(OUT / "status.json")
    except Exception as e:
        print(f"[review_hook] {e}", file=sys.stderr)
    return INTERVAL


# ---------------------------------------------------------------- review chat

CHAT = OUT / "chat.jsonl"
SHOTS = OUT / "shots"
_chat = {"mtime": None, "msgs": []}


def _chat_reload():
    """Re-read chat.jsonl if it changed; returns True when there is something new."""
    try:
        mtime = CHAT.stat().st_mtime
    except FileNotFoundError:
        return False
    if mtime == _chat["mtime"]:
        return False
    msgs = []
    for line in CHAT.read_text(encoding="utf-8").splitlines():
        try:
            msgs.append(json.loads(line))
        except ValueError:
            pass
    _chat["mtime"], _chat["msgs"] = mtime, msgs
    return True


def _redraw():
    for win in bpy.context.window_manager.windows:
        for area in win.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


def _chat_send(context, text, with_shot):
    text = text.strip()
    if not text:
        return
    msg = {"time": time.strftime("%H:%M:%S"), "from": "user", "text": text}
    if with_shot:
        SHOTS.mkdir(exist_ok=True)
        path = SHOTS / f"{time.strftime('%H%M%S')}.png"
        try:
            win = context.window or context.window_manager.windows[0]
            with context.temp_override(window=win, screen=win.screen, area=win.screen.areas[0]):
                bpy.ops.screen.screenshot(filepath=str(path), check_existing=False)
            msg["screenshot"] = str(path)
        except Exception as e:
            msg["text"] += f"  [screenshot failed: {e}]"
    with open(CHAT, "a", encoding="utf-8") as f:
        f.write(json.dumps(msg) + "\n")
    _chat_reload()


def _on_input(self, context):
    # Enter in the text field sends; clearing the field calls this again with ""
    text = self.review_chat_input
    if text.strip():
        self.review_chat_input = ""
        _chat_send(context, text, self.review_chat_shot)


class REVIEW_OT_chat_send(bpy.types.Operator):
    """Send the message to the review agent"""
    bl_idname = "review.chat_send"
    bl_label = "Send"

    def execute(self, context):
        wm = context.window_manager
        text = wm.review_chat_input
        wm.review_chat_input = ""          # triggers _on_input with "" -> ignored
        _chat_send(context, text, wm.review_chat_shot)
        return {"FINISHED"}


class REVIEW_PT_chat(bpy.types.Panel):
    bl_label = "Review Chat"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Review"

    def draw(self, context):
        layout = self.layout
        wm = context.window_manager
        # region width is in pixels; a character is ~10 px at UI scale 1
        scale = context.preferences.system.ui_scale
        chars = max(20, int((context.region.width - 40 * scale) / (9.5 * scale)))
        msgs = _chat["msgs"][-12:]
        if not msgs:
            layout.label(text="No messages yet.", icon="INFO")
        box = layout.box() if msgs else None
        for m in msgs:
            col = box.column(align=True)
            agent = m.get("from") == "agent"
            lines = textwrap.wrap(m.get("text", ""), chars) or [""]
            col.label(text=f"{'Agent' if agent else 'You'}  {m.get('time', '')}",
                      icon="LIGHT" if agent else "USER")
            for line in lines:
                col.label(text=line)
            if m.get("screenshot"):
                col.label(text="(screenshot attached)", icon="IMAGE_DATA")
            box.separator()
        if msgs and msgs[-1].get("from") == "user":
            layout.label(text="Waiting for the agent...", icon="TIME")
        layout.prop(wm, "review_chat_input", text="")
        row = layout.row()
        row.prop(wm, "review_chat_shot", text="With screenshot")
        row.operator(REVIEW_OT_chat_send.bl_idname, icon="FORWARD")


_classes = (REVIEW_OT_chat_send, REVIEW_PT_chat)


def register():
    OUT.mkdir(parents=True, exist_ok=True)
    log = open(OUT / "blender.log", "a", buffering=1, encoding="utf-8")
    log.write(f"\n===== Blender {bpy.app.version_string} started {time.ctime()} =====\n")
    sys.stdout = _Tee(sys.stdout, log)
    sys.stderr = _Tee(sys.stderr, log)
    bpy.types.WindowManager.review_chat_input = bpy.props.StringProperty(
        name="Message", description="Message to the review agent (Enter sends)", update=_on_input)
    bpy.types.WindowManager.review_chat_shot = bpy.props.BoolProperty(
        name="With screenshot", description="Attach a screenshot of the Blender window", default=False)
    for cls in _classes:
        bpy.utils.register_class(cls)
    _chat_reload()
    if not bpy.app.timers.is_registered(_tick):
        bpy.app.timers.register(_tick, first_interval=INTERVAL, persistent=True)
    print(f"[review_hook] writing to {OUT}")


def unregister():
    if bpy.app.timers.is_registered(_tick):
        bpy.app.timers.unregister(_tick)
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
    del bpy.types.WindowManager.review_chat_input
    del bpy.types.WindowManager.review_chat_shot
