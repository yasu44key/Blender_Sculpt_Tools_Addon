"""The Face Set to Mask operator and its scene settings.

Replaces: CFS2.py, FaceToMaskTest43.py (SCULPT_OT_face_set_to_mask*)

Smooth Face Set replaces ★archive/SmoothNomal/smooth_faceset_*.py (which did
not load: a syntax error and a misspelled BVHTree).

FaceSetDeformer_fixed.py is not replaced: its job is what Blender's built-in
Mesh Filter (Smooth / Inflate, mask-aware) already does, so the panel just
links to those.
"""

import bpy
from bpy.app.translations import pgettext_iface as iface

from ...core import view3d
from . import hard_edge, logic, picking, polygon_ops

MODE_ITEMS = (
    ('REPLACE', "Replace", "Mask the face set, clear the rest"),
    ('ADD', "Add", "Mask the face set, keep the rest"),
    ('SUBTRACT', "Subtract", "Unmask the face set, keep the rest"),
)

HELP_LINES = (
    "Click a face set",
    "Esc / right-click: cancel",
)


class FaceSetToolsSettings(bpy.types.PropertyGroup):
    """Settings for the next Face Set to Mask call."""

    mode: bpy.props.EnumProperty(
        name="Mode",
        items=MODE_ITEMS,
        default='REPLACE',
    )
    invert: bpy.props.BoolProperty(
        name="Invert", default=False,
        description="Mask everything except the face set",
    )
    divisions: bpy.props.IntProperty(
        name="Quad Divisions", default=6, min=1, max=100, soft_max=30, update=polygon_ops.set_divisions,
        description="Face Sets to Polygons: quads across the first area. All areas get quads of that size, "
                    "so longer sides get more. Can be changed while clicking",
    )


def _record_state():
    """Call before execute(), from invoke() or modal().

    A brush stroke has its own kind of undo step: undoing an operator that
    ran right after one would lose the stroke too, so record the state first.
    Not in execute(): F9 repeats that, one step per change.
    """
    bpy.ops.ed.undo_push(message="Before Face Set Tool")


class _PickFaceSet:
    """Shared by the face-set operators: a face_set number, or click one."""

    @classmethod
    def poll(cls, context):
        return (context.mode == 'SCULPT' and context.active_object is not None
                and context.active_object.type == 'MESH')

    def invoke(self, context, _event):
        picking.stop()  # one tool at a time waits for clicks
        if self.face_set > 0:
            _record_state()
            return self.execute(context)
        if bpy.app.background or context.area is None:
            self.report({'WARNING'}, "No 3D view to click in: set a Face Set number")
            return {'CANCELLED'}
        self._header(context, True)
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    help_lines = HELP_LINES

    def _header(self, context, show):
        if context.area:
            context.area.header_text_set("   ".join(iface(x) for x in self.help_lines) if show else None)

    def _check(self, context):
        obj = context.active_object
        if obj is None or obj.type != 'MESH':
            self.report({'WARNING'}, "No active mesh object")
            return None
        if self.face_set <= 0 or self.face_set not in logic.face_set_ids(obj.data):
            self.report({'WARNING'}, f"No face set {self.face_set} on this mesh")
            return None
        return obj

    def modal(self, context, event):
        if event.value != 'PRESS':
            return {'PASS_THROUGH'}
        if event.type in {'ESC', 'RIGHTMOUSE'}:
            self._header(context, False)
            return {'CANCELLED'}
        if event.type == 'LEFTMOUSE':
            region = view3d.window_region_under_mouse(context.area, event.mouse_x, event.mouse_y)
            if region is None:
                return {'PASS_THROUGH'}  # over the sidebar / header
            origin, direction = view3d.mouse_ray(region, event.mouse_x, event.mouse_y)
            face_set = logic.face_set_under_ray(context.active_object, origin, direction)
            if face_set is None:
                return {'RUNNING_MODAL'}  # keep waiting
            self.face_set = face_set
            self._header(context, False)
            _record_state()
            return self.execute(context)
        return {'PASS_THROUGH'}

    def cancel(self, context):
        self._header(context, False)


class SCULPT_OT_sts_face_set_to_mask(_PickFaceSet, bpy.types.Operator):
    """Mask the vertices of a face set: set its number, or click one in the 3D view"""
    bl_idname = "sculpt.sts_face_set_to_mask"
    bl_label = "Face Set to Mask"
    bl_options = {'REGISTER', 'UNDO'}

    face_set: bpy.props.IntProperty(
        name="Face Set", default=0, min=0,
        description="Face-set number to mask (0 = click one in the 3D view)",
        options={'SKIP_SAVE'},  # each new call waits for a click again
    )
    mode: bpy.props.EnumProperty(
        name="Mode",
        items=MODE_ITEMS,
        default='REPLACE',
    )
    invert: bpy.props.BoolProperty(
        name="Invert", default=False,
        description="Mask everything except the face set",
    )

    def execute(self, context):
        obj = self._check(context)
        if obj is None:
            return {'CANCELLED'}
        # Writing mesh attributes in Sculpt Mode does not always reach the
        # viewport: switch to Object Mode, write, switch back.
        bpy.ops.object.mode_set(mode='OBJECT')
        logic.apply_mask(obj.data, {self.face_set}, mode=self.mode, invert=self.invert)
        bpy.ops.object.mode_set(mode='SCULPT')
        return {'FINISHED'}


class SCULPT_OT_sts_face_set_smooth(_PickFaceSet, bpy.types.Operator):
    """Smooth the shape of one face set: set its number, or click one in the 3D view.
Its outline (shared with other face sets) stays put"""
    bl_idname = "sculpt.sts_face_set_smooth"
    bl_label = "Smooth Face Set"
    bl_options = {'REGISTER', 'UNDO'}

    face_set: bpy.props.IntProperty(
        name="Face Set", default=0, min=0,
        description="Face-set number to smooth (0 = click one in the 3D view)",
        options={'SKIP_SAVE'},  # each new call waits for a click again
    )
    strength: bpy.props.FloatProperty(
        name="Strength", default=0.5, min=0.0, max=1.0, subtype='FACTOR')
    iterations: bpy.props.IntProperty(name="Iterations", default=10, min=1, max=200)
    keep_border: bpy.props.BoolProperty(
        name="Keep Outline", default=True,
        description="Keep the vertices shared with other face sets (and the mesh border)")

    def execute(self, context):
        obj = self._check(context)
        if obj is None:
            return {'CANCELLED'}
        mode = obj.mode
        if mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        logic.smooth_face_set(obj.data, {self.face_set}, self.iterations, self.strength, self.keep_border)
        if mode != 'OBJECT':
            bpy.ops.object.mode_set(mode=mode)
        return {'FINISHED'}


class SCULPT_OT_sts_face_set_clear(_PickFaceSet, bpy.types.Operator):
    """Remove face sets (their faces become unpainted): click one after another in the 3D view, Esc to finish.
The shape stays as it is"""
    bl_idname = "sculpt.sts_face_set_clear"
    bl_label = "Clear Face Set"
    bl_options = {'REGISTER', 'UNDO'}

    face_set: bpy.props.IntProperty(
        name="Face Set", default=0, min=0,
        description="Face-set number to clear (0 = click one in the 3D view)",
        options={'SKIP_SAVE'},  # each new call waits for a click again
    )

    help_lines = (
        "Click face sets to clear them",
        "Esc / Enter / right-click: finish",
    )

    def modal(self, context, event):
        if context.mode != 'SCULPT':
            self._header(context, False)
            return {'CANCELLED'}
        if event.value != 'PRESS':
            return {'PASS_THROUGH'}
        if event.type in {'ESC', 'RIGHTMOUSE', 'RET', 'NUMPAD_ENTER'}:
            self._header(context, False)
            return {'CANCELLED'}  # every click has made its own undo step
        if event.type != 'LEFTMOUSE':
            return {'PASS_THROUGH'}  # view navigation, Ctrl+Z
        region = view3d.window_region_under_mouse(context.area, event.mouse_x, event.mouse_y)
        if region is None:
            return {'PASS_THROUGH'}  # over the sidebar / header
        origin, direction = view3d.mouse_ray(region, event.mouse_x, event.mouse_y)
        self.face_set = logic.face_set_under_ray(context.active_object, origin, direction) or 0
        if self.face_set > logic.UNPAINTED:
            _record_state()
            self.execute(context)
            bpy.ops.ed.undo_push(message=self.bl_label)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        obj = self._check(context)
        if obj is None:
            return {'CANCELLED'}
        if self.face_set == logic.UNPAINTED:
            self.report({'WARNING'}, iface("No face set painted here"))
            return {'CANCELLED'}
        bpy.ops.object.mode_set(mode='OBJECT')
        logic.clear_face_set(obj.data, {self.face_set})
        bpy.ops.object.mode_set(mode='SCULPT')
        return {'FINISHED'}


class SCULPT_OT_sts_face_set_pick(bpy.types.Operator):
    """Pick painted face sets to flatten instead of those painted last: click them in the 3D view,
then press one of the edge buttons"""
    bl_idname = "sculpt.sts_face_set_pick"
    bl_label = "Pick Face Sets"
    # No UNDO: the flattening it starts must get its own F9 panel

    help_lines = (
        "Click face sets to pick them, again to leave them out",
        "Enter or an edge button: flatten them",
        "Esc / right-click: cancel",
    )

    @classmethod
    def poll(cls, context):
        return SCULPT_OT_sts_face_set_hard_edge.poll(context)

    def invoke(self, context, _event):
        if picking.active():    # the button is a switch
            picking.stop()
            return {'CANCELLED'}
        if bpy.app.background or context.area is None:
            return {'CANCELLED'}
        picking.start(context.active_object)
        context.area.header_text_set("   ".join(iface(x) for x in self.help_lines))
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        if not picking.active() or context.mode != 'SCULPT':
            self.cancel(context)
            return {'CANCELLED', 'PASS_THROUGH'}
        if event.value != 'PRESS':
            return {'PASS_THROUGH'}
        if event.type in {'ESC', 'RIGHTMOUSE'}:
            self.cancel(context)
            return {'CANCELLED'}
        if event.type in {'RET', 'NUMPAD_ENTER'}:
            if picking.picked(context.active_object):
                bpy.ops.sculpt.sts_face_set_hard_edge('INVOKE_DEFAULT', True)
            return {'RUNNING_MODAL'}
        if event.type != 'LEFTMOUSE':
            if event.type not in {'MIDDLEMOUSE', 'WHEELUPMOUSE', 'WHEELDOWNMOUSE'}:
                picking.changed()  # perhaps Ctrl+Z
            return {'PASS_THROUGH'}
        region = view3d.window_region_under_mouse(context.area, event.mouse_x, event.mouse_y)
        if region is None:
            return {'PASS_THROUGH'}  # over the sidebar / header
        origin, direction = view3d.mouse_ray(region, event.mouse_x, event.mouse_y)
        number = logic.face_set_under_ray(context.active_object, origin, direction)
        if number is not None and number > logic.UNPAINTED:
            picking.toggle(number)
        elif number is not None:
            self.report({'WARNING'}, iface("No face set painted here"))
        return {'RUNNING_MODAL'}

    def cancel(self, context):
        picking.stop()
        if context.area:
            context.area.header_text_set(None)


class SCULPT_OT_sts_face_set_hard_edge(bpy.types.Operator):
    """Flatten the picked face sets, or those painted last. Where they touch, form clean edges and corners"""
    bl_idname = "sculpt.sts_face_set_hard_edge"
    bl_label = "Flatten Face Sets"
    bl_options = {'REGISTER', 'UNDO'}

    style: bpy.props.EnumProperty(
        name="Edge",
        items=(
            ('SHARP', "Sharp Edge", "The two planes meet in a sharp edge"),
            ('CHAMFER', "Flat Bevel", "A flat strip between the two planes"),
            ('ROUND', "Round Bevel", "A rounded strip between the two planes"),
        ),
        default='SHARP',
    )
    width: bpy.props.FloatProperty(
        name="Bevel Size", default=0.0, min=0.0, unit='LENGTH',
        description="Width of the bevel (0 = chosen from the size of the painted areas)",
    )
    bulge: bpy.props.FloatProperty(
        name="Bulge Height", default=0.0, unit='LENGTH', step=1, precision=3,
        description="How far the middle of the areas stands out from flat. "
                    "0 = flat, below 0 = hollow",
        options={'SKIP_SAVE'},  # invoke() starts from what the areas have
    )
    # Really used, shown in F9
    # Picked with the eyedropper: numbers with spaces between. Kept here for F9
    picked: bpy.props.StringProperty(options={'HIDDEN', 'SKIP_SAVE'})
    used_width: bpy.props.FloatProperty(options={'HIDDEN', 'SKIP_SAVE'})
    used_bulge: bpy.props.FloatProperty(options={'HIDDEN', 'SKIP_SAVE'})
    blend: bpy.props.FloatProperty(
        name="Blend Around", default=0.3, min=0.0, max=1.0, subtype='FACTOR',
        description="How far the unpainted surroundings follow, relative to the painted size",
    )
    outline: bpy.props.FloatProperty(
        name="Smooth Outline", default=0.5, min=0.0, max=1.0, subtype='FACTOR',
        description="Even out the zigzag of the painted rim. For areas painted or picked now",
    )

    areas: bpy.props.IntProperty(
        name="Last Painted", default=0, min=0, max=12,
        description="0 = the face sets painted since the last time. "
                    "Otherwise: how many face sets to use, counted back from the one painted last",
        options={'SKIP_SAVE'},  # every new call counts by itself again
    )

    @classmethod
    def poll(cls, context):
        return (context.mode == 'SCULPT' and context.active_object is not None
                and context.active_object.type == 'MESH')

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.prop(self, "style")
        row = layout.row()
        row.active = self.style != 'SHARP'
        row.prop(self, "width")
        # These lines stay even without text: the panel must not jump during a drag
        if self.style != 'SHARP':
            self._limit(context, self.width, self.used_width)
        layout.prop(self, "bulge")
        self._limit(context, self.bulge, self.used_bulge)
        layout.prop(self, "blend")
        layout.prop(self, "outline")
        layout.prop(self, "areas")

    def _limit(self, context, wanted, used):
        text = ""
        if abs(used) < abs(wanted) * 0.999:
            unit = context.scene.unit_settings
            text = iface("Largest possible: %s") % bpy.utils.units.to_string(
                unit.system, 'LENGTH', used * unit.scale_length, precision=3)
        self.layout.label(text=text, translate=False)

    def invoke(self, context, _event):
        _record_state()
        obj = context.active_object
        if not self.properties.is_property_set("picked"):
            self.picked = " ".join(map(str, picking.picked(obj)))
        if not self.properties.is_property_set("bulge"):
            self.bulge = logic.next_bulge(obj.data, self._numbers()) * self._scale(obj)
        return self.execute(context)

    def _numbers(self):
        return [int(n) for n in self.picked.split()]

    @staticmethod
    def _scale(obj):
        return sum(abs(x) for x in obj.matrix_world.to_scale()) / 3.0 or 1.0

    def execute(self, context):
        obj = context.active_object
        problem = None
        if obj.data.shape_keys:
            problem = "Does not work on a mesh with shape keys"
        elif any(m.type == 'MULTIRES' for m in obj.modifiers):
            problem = "Apply the Multiresolution modifier first"
        elif obj.use_dynamic_topology_sculpting:
            problem = "Turn off Dyntopo first"
        if problem:
            self.report({'WARNING'}, iface(problem))
            return {'CANCELLED'}

        scale = self._scale(obj)
        bpy.ops.object.mode_set(mode='OBJECT')
        try:
            info = hard_edge.harden_mesh(
                obj.data, style=self.style, width=self.width / scale, blend=self.blend,
                outline=self.outline,
                bulge=self.bulge / scale, last=self.areas, picked=self._numbers(),
                **logic.flattened(obj.data))
            logic.remember_flattened(obj.data, info)
        except hard_edge.HardEdgeError as ex:
            self.report({'WARNING'}, iface(str(ex)))
            return {'CANCELLED'}
        finally:
            bpy.ops.object.mode_set(mode='SCULPT')
        if info["width"] > 0.0 and not self.width:
            self.width = info["wanted"] * scale  # show in F9 what was chosen
        picking.stop()  # used; after a refusal the choice stays, to be changed
        # Never write limited values to self.width or self.bulge: F9 drags start
        # from them, and they would stay limited after another change.
        self.used_width = info["width"] * scale if info["creases"] else self.width
        self.used_bulge = info["bulge"] * scale
        self.report({'INFO'}, iface("Flattened face sets: %d") % len(info["numbers"]))
        return {'FINISHED'}


classes = (
    FaceSetToolsSettings,
    SCULPT_OT_sts_face_set_clear,
    SCULPT_OT_sts_face_set_pick,
    SCULPT_OT_sts_face_set_hard_edge,
    SCULPT_OT_sts_face_set_to_mask,
    SCULPT_OT_sts_face_set_smooth,
)
