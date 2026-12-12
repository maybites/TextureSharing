import bpy
from bpy.types import Panel
from sys import platform
import textwrap
from . import operators

# helper method to render long texts in multiple lines inside a GUI panel
def _label_multiline(context, text, parent):
    chars = int(context.region.width / 7)   # 7 pix on 1 character
    wrapper = textwrap.TextWrapper(width=chars)
    text_lines = wrapper.wrap(text=text)
    for text_line in text_lines:
        parent.label(text=text_line)

# Read-only string property
def get_server_name():
    data = bpy.context.scene.TEXS_servers
    return data

class CameraButtonsPanel:
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = "data"

    @classmethod
    def poll(cls, context):
        engine = context.engine
        return context.camera and (engine in cls.COMPAT_ENGINES)

class TEXS_PT_camera_texshare( CameraButtonsPanel, Panel ):
    bl_label = "Share Texture"
    bl_options = {'DEFAULT_CLOSED'}
    COMPAT_ENGINES = {'BLENDER_RENDER', 'BLENDER_EEVEE', 'BLENDER_WORKBENCH', 'CYCLES', 'BLENDER_EEVEE_NEXT'}

    def draw_header(self, context):
        camera = context.camera
        settings = camera.TEXS_share
        
        if settings.streaming_type != '':
            self.layout.prop(settings, "enable", text="")
            
    def draw(self, context):
        layout = self.layout
        ob = context.object
        camera = context.camera
        settings = camera.TEXS_share

        layout.use_property_split = True

        layout.active = 1 - settings.enable

 
        if settings.streaming_type == '' or settings.streaming_type == None:
            row = layout.row(align=True)
            row.label(text='Addon TextureSharing misses libraries', text_ctxt='', translate=True, icon='ERROR', icon_value=0)
        else:

            row = layout.row(align=True)
            row.prop(settings, "streaming_type", text="Streaming Type")

            row = layout.row(align=True)
            row.prop(ob.data, "name", text="Sender name")

            row = layout.row(align=True)
            row.prop(settings, "backgroundTransparent", text="Transparency")

            row = layout.row(align=True)
            row.prop(settings, "applyColorManagmentSettings", text="Apply color managment")

            row = layout.row(align=True)
            row.prop(settings, "isflipped", text="Flip texture")

            row = layout.row(align=True)
            row.prop(settings, "preview", text="Show Preview")

            if settings.streaming_type in {'NDI', 'OMT'}:
                row = layout.row(align=True)
                row.prop(settings, "steady_stream", text="Steady stream")

            col = layout.column()

            sub = col.column(align=True)
            sub.prop(settings, "capture_width", slider=True)
            sub.prop(settings, "capture_height", slider=True)

            row = layout.row(align=True)
            row.prop_search(settings,'workspace',bpy.data,'workspaces',text='Shading')

            col = layout.column()

            sub = col.column(align=True)
            sub.prop_search(settings,'scene',bpy.data,'scenes',text='Scene')
            sub.prop_search(settings,'layer',bpy.data.scenes[settings.scene],'view_layers',text='Layer')

            
#######################################
#  TEXSHARE RX PANEL                  #
#######################################

class TEXS_PT_Receiving(bpy.types.Panel):
    bl_category = "Share Texture"
    bl_label = "Receive Textures"
    bl_space_type = "IMAGE_EDITOR"
    bl_region_type = "UI"

    def draw(self, context):
        layout = self.layout
        texture_type = context.scene.TEXS_streaming_type
        
        generate = layout.column()

        if texture_type.streaming_type == '' or texture_type.streaming_type == None:
            gen_type = generate.row(align=True)
            gen_type.label(text='Addon TextureSharing misses libraries', text_ctxt='', translate=True, icon='ERROR', icon_value=0)
        else:
            gen_type = generate.row(align=True)
            gen_type.prop(texture_type, 'streaming_type', text='Type')

            dataSplit = generate.split(factor = 0.7)

            gen_server = dataSplit.column(align = True)
            gen_server.prop(context.scene, "TEXS_servers", text='')

            gen_refresh = dataSplit.column(align = True)
            gen_refresh.operator("textureshare.directoryupdate", text='Update').type = texture_type.streaming_type

            selected_server = context.scene.TEXS_servers

            if selected_server != "OFF":
                gen_create = generate.row(align = True)
                create =gen_create.operator("textureshare.createitem", icon='PRESET_NEW', text='Create new texture receiver')
                create.type = texture_type.streaming_type
                create.server = get_server_name()

            col = layout.column()

            index = 0
            for item in bpy.context.scene.TEXS_imgs:
                col_box = col.column()
                box = col_box.box()
                #box.enabled = not envars.isServerRunning
                colsub = box.column()
                row = colsub.row(align=True)

                row.prop(item, "ui_expanded", text = "", 
                            icon='DISCLOSURE_TRI_DOWN' if item.ui_expanded else 'DISCLOSURE_TRI_RIGHT', 
                            emboss = False)

                sub1 = row.row()

                if item.texs_server != "OFF" and item.texs_image != None:
                    sub1.prop(item, "enable", text = "", 
                            icon='CHECKBOX_HLT' if item.enable else 'CHECKBOX_DEHLT', 
                            emboss = False)
                
                    sub1.label(icon='IMPORT')
                    sub2 = row.row()
                    sub2.label(text=item.texs_server)

                else:
                    sub2 = row.row()
                    sub2.label(text="image required", icon='ERROR')

                            
                if not item.enable:
                    subsub = sub2.row(align=True)
                    subsub.operator("textureshare.deleteitem", icon='PANEL_CLOSE', text = "").index = index

                if item.ui_expanded:
                    dataColumn = colsub.column(align=True)
                    dataSplit = dataColumn.split(factor = 0.2)

                    dataColumn.active = not item.enable

                    colLabel = dataSplit.column(align = True)
                    colData = dataSplit.column(align = True)
                            
                    colLabel.label(text='Server')
                    datapath_row = colData.row(align = True)
                    datapath_row.prop(item, 'texs_server',text='')

                    colLabel.label(text='Image')
                    image_row = colData.row(align = True)
                    image_row.prop(item, 'texs_image',text='')

                    # NDI, OMT and Spout check for new frames on their own (see
                    # fbs/fast_upload.py), so Rate only applies to Syphon
                    if item.streaming_type == 'SPOUT' and platform.startswith("darwin"):
                        colLabel.label(text='Rate')
                        image_row = colData.row(align = True)
                        image_row.prop(item, 'refresh_rate', text='')

                    colLabel.label(text='Type')
                    image_row = colData.row(align = True)
                    image_row.prop(item, 'streaming_type', text='')
                    image_row.active = 0

                    # these work while receiving, so they stay active
                    liveSplit = colsub.column(align=True).split(factor = 0.2)
                    liveLabel = liveSplit.column(align = True)
                    liveData = liveSplit.column(align = True)

                    liveLabel.label(text='Flip')
                    liveData.prop(item, 'is_flipped', text='Flip vertically')

                    if item.streaming_type == 'SPOUT' and platform.startswith("win"):
                        liveLabel.label(text='GPU')
                        liveData.prop(item, 'gpu_receive', text='GPU receive')

                    client = operators.receiver_client(item) if item.enable else None
                    if client is not None and hasattr(client, 'fps'):
                        path = getattr(client, 'path', '')
                        liveLabel.label(text='')
                        liveData.label(text=f"Receiving {client.fps:.0f} fps" + (f" | {path}" if path else ''))

                index = index + 1


classes = (
    TEXS_PT_camera_texshare,
    TEXS_PT_Receiving
)

def register():
    bpy.utils.register_class(TEXS_PT_camera_texshare)
    bpy.utils.register_class(TEXS_PT_Receiving)
    #if platform.startswith("darwin"):
    #    bpy.utils.register_class(TEXS_PT_Receiving)


def unregister():
    bpy.utils.unregister_class(TEXS_PT_camera_texshare)
    bpy.utils.unregister_class(TEXS_PT_Receiving)
    #if platform.startswith("darwin"):
    #    bpy.utils.unregister_class(TEXS_PT_Receiving)

