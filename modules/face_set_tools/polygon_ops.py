"""Face Sets to Polygons: click face sets one after another; each becomes a
patch of quads joined to those next to it.

New in the Suite (replaces nothing). While clicking, the result is only drawn;
the mesh object is written once at the end, so F9 can change the divisions.
"""

import bpy
import gpu
import numpy as np
from bpy.app.translations import pgettext_iface as iface
from gpu_extras.batch import batch_for_shader

from ...core import view3d
from . import logic, picking, polygons

FILL = (0.2, 0.65, 1.0, 0.35)
LINE = (0.02, 0.1, 0.25, 1.0)
# Custom properties: of the source object, of the result mesh
RESULT, REFERENCE = "sts_polygons", "sts_polygon_reference"


def result_object(obj, scene):
    """The object made earlier from this one, if it is still there."""
    made = obj.get(RESULT)
    if isinstance(made, bpy.types.Object) and made.type == 'MESH' and made.name in scene.objects:
        return made
    return None


def problem(obj):
    if obj.data.shape_keys:
        return "Does not work on a mesh with shape keys"
    if any(m.type == 'MULTIRES' for m in obj.modifiers):
        return "Apply the Multiresolution modifier first"
    if obj.use_dynamic_topology_sculpting:
        return "Turn off Dyntopo first"
    return None


class _Work:
    """The patches for one list of clicks."""

    def __init__(self, obj, scene, divisions, join):
        self.source = polygons.Source(obj.data, obj.matrix_world)
        self.target = result_object(obj, scene)
        self.mesh = self.target.data if self.target else None
        self.before = polygons.made(self.mesh)
        # The same length for every patch, so that the counts of neighbours fit
        self.reference = self.mesh.get(REFERENCE, 0.0) if self.mesh else 0.0
        self.divisions, self.join = divisions, join
        self.picked = []
        self._start()

    def _start(self):
        gone = [n for n in self.picked if n in self.before]
        matrix = self.target.matrix_world if self.target else None
        self.result = polygons.read(self.mesh, matrix, gone)

    def toggle(self, number):
        """A face set to add, or to take away again. PolygonError if it cannot be made."""
        if number in self.picked or number in self.before:
            if number in self.picked:
                self.picked.remove(number)
            else:
                self.picked.append(number)
            self.rebuild()
            return
        self._add(number)
        self.picked.append(number)

    def rebuild(self):
        """Everything again; what could not be made: [message]"""
        self._start()
        problems = []
        for n in self.picked:
            if n not in self.before:
                try:
                    self._add(n)
                except polygons.PolygonError as ex:
                    problems.append(str(ex))
        return problems

    def _add(self, number):
        reference = self.reference or polygons.reference(self.source, number)
        polygons.add(self.source, self.result, number, reference / self.divisions, self.join)
        self.reference = reference


class _Overlay:
    handle = None
    work = None


def _redraw():
    wm = bpy.context.window_manager
    for window in wm.windows if wm else ():
        for area in window.screen.areas:
            if area.type == 'VIEW_3D':
                area.tag_redraw()


def show(work):
    hide()
    _Overlay.work = work
    _Overlay.handle = bpy.types.SpaceView3D.draw_handler_add(_draw, (), 'WINDOW', 'POST_VIEW')
    _redraw()


def hide():
    if _Overlay.handle is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_Overlay.handle, 'WINDOW')
        _redraw()
    _Overlay.handle = _Overlay.work = None


def active():
    return _Overlay.handle is not None


def set_divisions(settings, _context):
    """Update callback of the setting: shown at once while clicking."""
    work = _Overlay.work
    if work is not None and work.divisions != settings.divisions:
        work.divisions = settings.divisions
        work.problems = work.rebuild()
        _redraw()


def _draw():
    """Only the faces turned towards the viewer: the surface itself would hide
    flat quads on a round shape."""
    result = _Overlay.work.result
    if not result.faces:
        return
    co = np.array(result.co, np.float32)
    tris = np.array([(f[0], f[i], f[i + 1]) for f in result.faces for i in range(1, len(f) - 1)])
    owner = np.array([k for k, f in enumerate(result.faces) for _ in range(len(f) - 2)])
    a, b, c = co[tris[:, 0]], co[tris[:, 1]], co[tris[:, 2]]
    rv3d = bpy.context.region_data
    if rv3d.is_perspective:
        to_eye = np.array(rv3d.view_matrix.inverted().translation, np.float32) - a
    else:
        to_eye = np.array(rv3d.view_matrix.inverted().col[2][:3], np.float32)
    front = (np.cross(b - a, c - a) * to_eye).sum(1) > 0.0
    seen = set(owner[front].tolist())
    lines = {(min(f[i - 1], f[i]), max(f[i - 1], f[i])) for k, f in enumerate(result.faces) if k in seen
             for i in range(len(f))}
    if not lines:
        return
    gpu.state.blend_set('ALPHA')
    gpu.state.depth_test_set('NONE')
    shader = gpu.shader.from_builtin('UNIFORM_COLOR')
    fill = batch_for_shader(shader, 'TRIS', {"pos": co[tris[front]].reshape(-1, 3)})
    shader.bind()
    shader.uniform_float("color", FILL)
    fill.draw(shader)
    shader = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')
    line = batch_for_shader(shader, 'LINES', {"pos": co[np.array(sorted(lines)).ravel()]})
    shader.bind()
    shader.uniform_float("viewportSize", gpu.state.viewport_get()[2:])
    shader.uniform_float("lineWidth", 2.0 * bpy.context.preferences.system.ui_scale)
    shader.uniform_float("color", LINE)
    line.draw(shader)
    gpu.state.blend_set('NONE')


class SCULPT_OT_sts_face_set_polygons(bpy.types.Operator):
    """Turn face sets into light polygons: click them one after another in the 3D view, neighbours get joined.
Makes a new object; click again later to go on with it"""
    bl_idname = "sculpt.sts_face_set_polygons"
    bl_label = "Face Sets to Polygons"
    bl_options = {'REGISTER', 'UNDO'}

    divisions: bpy.props.IntProperty(
        name="Quad Divisions", default=6, min=1, max=100, soft_max=30,
        description="Quads across the first area. All areas get quads of that size, "
                    "so longer sides get more",
    )
    join: bpy.props.FloatProperty(
        name="Join Distance", default=0.5, min=0.0, max=1.0, subtype='FACTOR',
        description="Join patches across unpainted gaps up to this share of the quad size",
    )
    # The clicked face sets: numbers with spaces between. Kept here for F9
    picked: bpy.props.StringProperty(options={'HIDDEN', 'SKIP_SAVE'})

    help_lines = (
        "Click face sets to make polygons, again to take them away",
        "Ctrl+wheel: divisions",
        "Ctrl+Z: take back the last click",
        "Enter / Esc / right-click: finish",
    )

    @classmethod
    def poll(cls, context):
        return (context.mode == 'SCULPT' and context.active_object is not None
                and context.active_object.type == 'MESH')

    def draw(self, _context):
        layout = self.layout
        layout.use_property_split = True
        layout.prop(self, "divisions")
        layout.prop(self, "join")

    def invoke(self, context, _event):
        if active():   # the button is a switch: the running one finishes
            _Overlay.work.stop = True
            return {'CANCELLED'}
        picking.stop()
        if self.picked:
            return self.execute(context)
        self.divisions = context.scene.sts_face_set_tools.divisions
        if bpy.app.background or context.area is None:
            return {'CANCELLED'}
        obj = context.active_object
        text = problem(obj)
        if text is None:
            try:
                self.work = _Work(obj, context.scene, self.divisions, self.join)
            except polygons.PolygonError as ex:
                text = str(ex)
        if text:
            self.report({'WARNING'}, iface(text))
            return {'CANCELLED'}
        self.work.stop, self.work.problems = False, []
        self.source_name = obj.name
        show(self.work)
        self._header(context)
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def _header(self, context):
        context.area.header_text_set("   ".join(iface(x) for x in self.help_lines))

    def modal(self, context, event):
        obj = context.active_object
        if not active() or context.mode != 'SCULPT' or obj is None or obj.name != self.source_name:
            self.cancel(context)
            return {'CANCELLED', 'PASS_THROUGH'}
        if self.work.stop:
            return self._finish(context)
        if self.work.problems:   # from set_divisions()
            self.report({'WARNING'}, iface(self.work.problems[0]))
            self.work.problems = []
        if event.value != 'PRESS':
            return {'PASS_THROUGH'}
        if event.type in {'RET', 'NUMPAD_ENTER', 'ESC', 'RIGHTMOUSE'}:
            return self._finish(context)
        if event.type == 'Z' and (event.ctrl or event.oskey):
            if self.work.picked:
                self.work.toggle(self.work.picked[-1])
                _redraw()
            return {'RUNNING_MODAL'}
        if event.type in {'WHEELUPMOUSE', 'WHEELDOWNMOUSE'} and (event.ctrl or event.oskey):
            settings = context.scene.sts_face_set_tools
            step = max(1, settings.divisions // 10)
            settings.divisions += step if event.type == 'WHEELUPMOUSE' else -step  # -> set_divisions()
            return {'RUNNING_MODAL'}
        if event.type != 'LEFTMOUSE':
            return {'PASS_THROUGH'}
        region = view3d.window_region_under_mouse(context.area, event.mouse_x, event.mouse_y)
        if region is None:
            return {'PASS_THROUGH'}  # over the sidebar / header
        origin, direction = view3d.mouse_ray(region, event.mouse_x, event.mouse_y)
        number = logic.face_set_under_ray(obj, origin, direction)
        if number is not None and number > logic.UNPAINTED:
            try:
                self.work.toggle(number)
            except polygons.PolygonError as ex:
                self.report({'WARNING'}, iface(str(ex)))
        elif number is not None:
            self.report({'WARNING'}, iface("No face set painted here"))
        _redraw()
        return {'RUNNING_MODAL'}

    def _finish(self, context):
        self.picked = " ".join(map(str, self.work.picked))
        self.divisions = self.work.divisions
        self.cancel(context)
        if not self.picked:
            return {'CANCELLED'}
        # A stroke has its own kind of undo step (see ops._record_state)
        bpy.ops.ed.undo_push(message="Before Face Set Tool")
        return self.execute(context)

    def cancel(self, context):
        hide()
        if context.area:
            context.area.header_text_set(None)

    def execute(self, context):
        obj = context.active_object
        text = problem(obj)
        if text:
            self.report({'WARNING'}, iface(text))
            return {'CANCELLED'}
        numbers = [int(n) for n in self.picked.split()]
        problems = []
        try:
            work = _Work(obj, context.scene, self.divisions, self.join)
            for number in numbers:
                try:
                    work.toggle(number)
                except polygons.PolygonError as ex:
                    problems.append(str(ex))
        except polygons.PolygonError as ex:
            problems.append(str(ex))
        if problems:
            self.report({'WARNING'}, iface(problems[0]))
        if not numbers or len(problems) >= len(numbers):
            return {'CANCELLED'}

        target = work.target
        if target is None:
            mesh = bpy.data.meshes.new(obj.name + " Polygons")
            target = bpy.data.objects.new(mesh.name, mesh)
            for collection in obj.users_collection:
                collection.objects.link(target)
            target.matrix_world = obj.matrix_world
            target.show_wire = target.show_in_front = True  # it lies in the surface
            obj[RESULT] = target
        polygons.write(work.result, target.data, target.matrix_world)
        target.data[REFERENCE] = work.reference
        if not problems:
            self.report({'INFO'}, iface("Polygons: %d") % len(work.result.faces))
        return {'FINISHED'}


classes = (
    SCULPT_OT_sts_face_set_polygons,
)
