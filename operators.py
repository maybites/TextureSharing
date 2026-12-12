from typing import Any
import bpy
import gpu
import time
import functools
from gpu_extras.presets import draw_texture_2d

import json
from dataclasses import dataclass

try:
    from .fbs.FrameBufferSharingServer import FrameBufferSharingServer
    from .fbs.FrameBufferSharingClient import FrameBufferSharingClient
    from .fbs.FrameBufferDirectory import FrameBufferDirectory
except ModuleNotFoundError as ex:
    print(f"Could not load FrameSharingModule: {ex}")

import uuid

fb_directories = dict()
needsRedraw = False

def add_streaming_type_ndi(dirs):
    dir =  FrameBufferDirectory.create("NDI_FrameBufferDirectory", "NDI")
    dir.setup()
    dirs["NDI"] = dir

def add_streaming_type_omt(dirs):
    dir =  FrameBufferDirectory.create("OMT_FrameBufferDirectory", "OMT")
    dir.setup()
    dirs["OMT"] = dir

def add_streaming_type_spout(dirs):
    dir =  FrameBufferDirectory.create("Spout_FrameBufferDirectory", "SPOUT")
    dir.setup()
    dirs["SPOUT"] = dir


#dictionary to store the references to
db_frameHandle = {} # the draw handler 
db_drawHandle = {} # the draw handler 
db_cameraInstances = {} # the server instance

db_writeTimerHandle = {} # the write handler 
db_clientInstances = {} # the client instance

@dataclass
class FrameMetDataBuffer:
    content: str = ""

def frame_metadata(name, frame_metadata_buffer):
    def handler(scene, depsgraph):
        camera = scene.objects.get(name)
        if not camera:
            return

        container = {}
        container['version'] = 1 
        container['frame'] = scene.frame_current
        container['ts'] = 0

        extrinsic = {}
        extrinsic['pos'] = [camera.location[0], camera.location[1], camera.location[2]]
        extrinsic['quat'] = [camera.rotation_quaternion[0], camera.rotation_quaternion[1], camera.rotation_quaternion[2], camera.rotation_quaternion[3]]
        extrinsic['matrix'] = [camera.matrix_world[0][0], camera.matrix_world[0][1], camera.matrix_world[0][2], camera.matrix_world[0][3], camera.matrix_world[1][0], camera.matrix_world[1][1], camera.matrix_world[1][2], camera.matrix_world[1][3], camera.matrix_world[2][0], camera.matrix_world[2][1], camera.matrix_world[2][2], camera.matrix_world[2][3], camera.matrix_world[3][0], camera.matrix_world[3][1], camera.matrix_world[3][2], camera.matrix_world[3][3]]

        container['extrinsic'] = extrinsic

        fraMeDaPro = {}
        fraMeDaPro['freMeDaPro'] = container
        frame_metadata_buffer.content = json.dumps(fraMeDaPro)
    return handler

""" 
Obsolete function. can be removed if not needed

def write_frame(fb_client, guivars):
    global needsRedraw

    def write_frame_handler(scene, depsgraph):
        if fb_client.has_new_frame() == True:
            fb_client.apply_frame_to_image(guivars.texs_image)
            needsRedraw = True
    
    return write_frame_handler
 """
# function for the method the timer thread is calling when it is appropriate
def image_dirty_timer_call(fb_client, guivars):

    if fb_client.has_new_frame() == True:
        fb_client.apply_frame_to_image(guivars.texs_image)
        guivars.texs_image.update_tag()
    
    return guivars.refresh_rate / 1000 if guivars.enable == 1 else None


# function for the draw handler to capture the texture from the perspective of the camera
def texshare_capture(self, context, camera, object, space, region, scene, layer, offscreen, spyphonSender, showPreview, isFlipped, frame_metadata_buffer):
    guivars = camera.TEXS_share

    dWIDTH = guivars.capture_width
    dHEIGHT = guivars.capture_height
    applyCM = guivars.applyColorManagmentSettings

    view_matrix = object.matrix_world.inverted()

    projection_matrix = object.calc_matrix_camera(
        context.evaluated_depsgraph_get(), x=dWIDTH, y=dHEIGHT)

    #bpy.data.screens['3DView'].areas[0].regions[0]

    offscreen.draw_view3d(
        scene,
        layer,
        space,
        context.region,
        view_matrix,
        projection_matrix,
        do_color_management=applyCM,
        draw_background=not guivars.backgroundTransparent)

    if showPreview:
        gpu.state.depth_test_set("NONE")
        spyphonSender.draw_texture(offscreen, (10, 10), dWIDTH / 4, dHEIGHT / 4)

    #if spyphonSender.can_memory_buffer() == True:
    #    spyphonSender.write_memory_buffer(camera.name, buffer, len(buffer))

    spyphonSender.send_texture(offscreen, dWIDTH, dHEIGHT, isFlipped)

          
# main function called when the settings 'enable' property is changed
def texshare_send(self, context):
    global db_drawHandle
    global db_cameraInstances
    
    guivars = context.camera.TEXS_share
    
    # my database ID
    dbID = guivars.dbID
    
    # if streaming has been enabled and no id has yet been stored in the db
    if guivars.enable == 1 and dbID not in db_drawHandle:
        # first we create a unique identifier for the reference db dicts
        dbID = str(uuid.uuid1())
        updateDraw = False
        
        dWIDTH = guivars.capture_width
        dHEIGHT = guivars.capture_height
        
        # create a new spout sender instance
        fbSender = FrameBufferSharingServer.create(context.camera.name, guivars.streaming_type, guivars.steady_stream)
        fbSender.setup()

        #if spyphonSender.can_memory_buffer() == True:
        ##    spyphonSender.create_memory_buffer(context.camera.name, 1024)

        # create a off screen renderer
        offscreen = gpu.types.GPUOffScreen(dWIDTH, dHEIGHT)

        mySpace = context.space_data
        myRegion = context.region
 
        for area in bpy.data.workspaces[guivars.workspace].screens[0].areas:
            if area.type == 'VIEW_3D':
                myRegion = area.regions[0]
                for spaces in area.spaces:
                    if spaces.type == 'VIEW_3D':
                        mySpace = spaces

        myScene = bpy.data.scenes[guivars.scene]
        myLayer = myScene.view_layers[guivars.layer]

        myCurrentScene = bpy.context.window.scene
        myCurrentLayer = bpy.context.window.view_layer

        # quickly open the to be rendered scene and layer to avoid a crash of blender
        bpy.context.window.scene = myScene
        bpy.context.window.view_layer = myLayer

        bpy.context.window.scene = myCurrentScene
        bpy.context.window.view_layer = myCurrentLayer

        frame_metadata_buffer = FrameMetDataBuffer("test")

        # collect all the arguments to pass to the draw handler
        args = (self, context, context.camera, context.object, mySpace, myRegion, myScene, myLayer, offscreen, fbSender, guivars.preview, guivars.isflipped, frame_metadata_buffer)
        
        # frameHandler = frame_metadata(context.camera.name, frame_metadata_buffer)
        # bpy.app.handlers.depsgraph_update_post.append(frameHandler)

        # instantiate the draw handler, 
        # using the texshare_capture function defined above
        drawhandle = bpy.types.SpaceView3D.draw_handler_add(texshare_capture, args, 'WINDOW', 'POST_PIXEL')
        
        # store the references inside the db-dicts
        #db_frameHandle[dbID] = frameHandler
        db_drawHandle[dbID] = drawhandle
        db_cameraInstances[dbID] = fbSender
        
    # if streaming has been disabled and my ID is still stored in the db
    if guivars.enable == 0 and dbID in db_drawHandle:
        #bpy.app.handlers.depsgraph_update_post.remove(db_frameHandle[dbID])
        bpy.types.SpaceView3D.draw_handler_remove(db_drawHandle[dbID], 'WINDOW')
        db_cameraInstances[dbID].release()
        #removing my ID
        db_drawHandle.pop(dbID, None)
        dbID == "off"
    
    # store the database ID again inside the settings
    guivars.dbID = dbID

          
# main function called when the share receive 'enable' property is changed
def texshare_receive(self, context):
    global db_writeTimerHandle
    global db_clientInstances
    
    guivars = self
    
    # my database ID
    dbID = guivars.dbID
  
    # if streaming has been enabled and no id has yet been stored in the db
    if guivars.enable == 1 and dbID not in db_writeTimerHandle:
        # first we create a unique identifier for the reference db dicts
        dbID = str(uuid.uuid1())

        server = guivars.texs_server

        stream_type = guivars.streaming_type
        
        # create a new spout sender instance
        fb_client = FrameBufferSharingClient.create(server, stream_type)
        fb_client.setup(fb_directories.get(stream_type).get_servers())

        """ 
        Obsolete lines. can be removed in future

        create a off screen renderer
        offscreen = gpu.types.GPUOffScreen(dWIDTH, dHEIGHT)

        collect all the arguments to pass to the write handler
        write_handler = None
        following code is not needed anymore and replace by a simple timer down below
        write_handler = write_frame(fb_client, guivars)
        bpy.app.handlers.depsgraph_update_pre.append(write_handler)
        """        

        # register the method to dirty the image
        timer_call = functools.partial(fb_client.timer_call, guivars)
        bpy.app.timers.register(timer_call)

        # store the references inside the db-dicts
        #db_frameHandle[dbID] = frameHandler
        db_writeTimerHandle[dbID] = timer_call
        db_clientInstances[dbID] = fb_client

    # if streaming has been disabled and my ID is still stored in the db
    if guivars.enable == 0 and dbID in db_writeTimerHandle:
        bpy.app.timers.unregister(db_writeTimerHandle[dbID])
        db_clientInstances[dbID].release()
        #removing my ID
        db_writeTimerHandle.pop(dbID, None)
        db_clientInstances.pop(dbID, None)
        dbID == "off"


    # store the database ID again inside the settings
    guivars.dbID = dbID


class TEXS_OT_ItemCreate(bpy.types.Operator):
    """Create new texture receiver"""
    bl_idname = "textureshare.createitem"
    bl_label = "Create"

    type : bpy.props.StringProperty()
    server: bpy.props.StringProperty()

    @classmethod
    def poll(cls, context):
        return context.object is not None

    def execute(self, context):
        return {'FINISHED'}

    def invoke(self, context, event):
        keys = bpy.context.scene.TEXS_imgs
        new_item = keys.add()
        # we assume the new key is added at the end of the collection, so we get the index by:
        index = len(bpy.context.scene.TEXS_imgs.keys()) -1 
        new_item.streaming_type = self.type
        if self.type == 'SPOUT':
            new_item.name = "SpoutReceiver"
        if self.type == 'NDI':
            new_item.name = "NDIReceiver"
        if self.type == 'OMT':
            new_item.name = "OMTReceiver"
        new_item.texs_server = self.server

        return {'RUNNING_MODAL'}


#######################################
#  Delete TEXS Settings               #
#######################################

class TEXS_OT_ItemDelete(bpy.types.Operator):
    """Delete this texture receiver"""
    bl_idname = "textureshare.deleteitem"
    bl_label = "Delete"

    index : bpy.props.IntProperty(default=0)

    @classmethod
    def poll(cls, context):
        return context.object is not None

    def execute(self, context):
        return {'FINISHED'}

    def invoke(self, context, event):
        bpy.context.scene.TEXS_imgs.remove(self.index)
        return {'RUNNING_MODAL'}

def receiver_client(item):
    """The running receiver of a settings item (has .fps, and .path for Spout), or None."""
    return db_clientInstances.get(item.dbID)

#######################################
#   LIVE VIEW IN THE IMAGE/UV EDITOR  #
#######################################
# GPU receive writes frames straight into the image's GPU texture. The Image/UV
# editor draws its own copy made from the CPU pixels, so it would sit still.
# While a receiver runs on the GPU, draw its live texture over the editor's copy,
# then draw the UV edges again so they stay visible.

import bmesh
from gpu_extras.batch import batch_for_shader

_live_view_handle = None
_live_shader = None
_uv_cache = {"time": 0.0, "lines": []}
UV_REFRESH_SECONDS = 0.1

def _live_view_shader():
    global _live_shader
    if _live_shader is None:
        iface = gpu.types.GPUStageInterfaceInfo("texs_live_iface")
        iface.smooth('VEC2', "uv")
        info = gpu.types.GPUShaderCreateInfo()
        info.push_constant('MAT4', "ModelViewProjectionMatrix")
        info.sampler(0, 'FLOAT_2D', "image")
        info.vertex_in(0, 'VEC2', "pos")
        info.vertex_in(1, 'VEC2', "texCoord")
        info.vertex_out(iface)
        info.fragment_out(0, 'VEC4', "fragColor")
        info.vertex_source(
            "void main() { uv = texCoord;"
            " gl_Position = ModelViewProjectionMatrix * vec4(pos, 0.0, 1.0); }")
        # the texture is sampled as linear light; the editor expects display (sRGB) values
        info.fragment_source(
            "vec3 to_srgb(vec3 c) { return mix(c * 12.92, 1.055 * pow(c, vec3(1.0 / 2.4)) - 0.055,"
            " step(vec3(0.0031308), c)); }"
            " void main() { vec4 t = texture(image, uv); fragColor = vec4(to_srgb(t.rgb), 1.0); }")
        _live_shader = gpu.shader.create_from_info(info)
        del iface, info
    return _live_shader

def _gpu_receiving_image_names():
    names = set()
    scene = bpy.context.scene
    for item in getattr(scene, "TEXS_imgs", []):
        if item.enable and item.texs_image is not None:
            client = db_clientInstances.get(item.dbID)
            if getattr(client, "path", "") == "GPU":
                names.add(item.texs_image.name)
    return names

def _uv_edge_lines(context):
    now = time.perf_counter()
    if now - _uv_cache["time"] < UV_REFRESH_SECONDS:
        return _uv_cache["lines"]
    lines = []
    sync = context.scene.tool_settings.use_uv_select_sync
    for ob in context.objects_in_mode_unique_data:
        if ob.type != 'MESH':
            continue
        bm = bmesh.from_edit_mesh(ob.data)
        uv = bm.loops.layers.uv.active
        if uv is None:
            continue
        for face in bm.faces:
            if face.hide or not (sync or face.select):
                continue
            loops = face.loops
            n = len(loops)
            for i in range(n):
                a = loops[i][uv].uv
                b = loops[(i + 1) % n][uv].uv
                lines.append((a.x, a.y))
                lines.append((b.x, b.y))
    _uv_cache["time"], _uv_cache["lines"] = now, lines
    return lines

def _draw_live_view():
    context = bpy.context
    space = context.space_data
    image = getattr(space, "image", None)
    if image is None or image.name not in _gpu_receiving_image_names():
        return
    try:
        texture = gpu.texture.from_image(image)
    except Exception:
        return
    mvp = gpu.matrix.get_projection_matrix() @ gpu.matrix.get_model_view_matrix()
    shader = _live_view_shader()
    quad = ((0, 0), (1, 0), (1, 1), (0, 1))
    batch = batch_for_shader(shader, 'TRI_FAN', {"pos": quad, "texCoord": quad})
    shader.bind()
    shader.uniform_float("ModelViewProjectionMatrix", mvp)
    shader.uniform_sampler("image", texture)
    batch.draw(shader)

    # our picture covers Blender's UV overlay, so draw the UV edges again
    if context.mode == 'EDIT_MESH' and space.mode == 'UV':
        lines = _uv_edge_lines(context)
        if lines:
            line_shader = gpu.shader.from_builtin('UNIFORM_COLOR')
            line_batch = batch_for_shader(line_shader, 'LINES', {"pos": lines})
            gpu.state.blend_set('ALPHA')
            gpu.state.line_width_set(1.5)
            line_shader.bind()
            line_shader.uniform_float("color", (0.05, 0.05, 0.05, 0.9))
            line_batch.draw(line_shader)
            gpu.state.line_width_set(1.0)
            gpu.state.blend_set('NONE')

def _live_view_register():
    global _live_view_handle
    if _live_view_handle is None:
        _live_view_handle = bpy.types.SpaceImageEditor.draw_handler_add(
            _draw_live_view, (), 'WINDOW', 'POST_VIEW')

def _live_view_unregister():
    global _live_view_handle
    if _live_view_handle is not None:
        bpy.types.SpaceImageEditor.draw_handler_remove(_live_view_handle, 'WINDOW')
        _live_view_handle = None

#######################################
#  UPDATE TEXS DIRECTORY              #
#######################################

class TEXS_OT_DirUpdate(bpy.types.Operator):
    """update frame share directory"""
    bl_idname = "textureshare.directoryupdate"
    bl_label = "Update"

    global fb_directories
    type : bpy.props.StringProperty() 

    @classmethod
    def poll(cls, context):
        return context.object is not None

    def execute(self, context):
        return {'FINISHED'}

    def invoke(self, context, event):
        for key, value in fb_directories.items():
            if self.type == key:
                value.update()
        return {'RUNNING_MODAL'}

op_classes = (
    TEXS_OT_ItemCreate,
    TEXS_OT_ItemDelete,
    TEXS_OT_DirUpdate,
)

def register():
    for cls in op_classes:
        bpy.utils.register_class(cls)

    for key, value in fb_directories.items():
        value.register()

    _live_view_register()

def unregister():
    _live_view_unregister()

    for cls in reversed(op_classes):
        bpy.utils.unregister_class(cls)

    for key, value in fb_directories.items():
        value.unregister()
