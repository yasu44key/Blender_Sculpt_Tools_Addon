"""The face sets picked with the eyedropper, and how they are shown.

New in the Suite (replaces nothing). One choice at a time, kept only while the
eyedropper is on: Flatten Face Sets uses it instead of what was painted last.
"""

import bpy
import gpu
import numpy as np
from gpu_extras.batch import batch_for_shader

from . import logic

FILL = (1.0, 0.55, 0.1, 0.35)
LINE = (1.0, 0.65, 0.2, 1.0)


class _State:
    handle = None       # draw handler; None = the eyedropper is off
    object = ""
    numbers = []
    batches = None      # None = make them at the next redraw


def active():
    return _State.handle is not None


def picked(obj):
    """Numbers picked on this object, in the order of picking."""
    if not active() or obj is None or obj.name != _State.object:
        return []
    present = set(logic.face_set_ids(obj.data))
    return [n for n in _State.numbers if n in present]


def start(obj):
    stop()
    _State.object = obj.name
    _State.handle = bpy.types.SpaceView3D.draw_handler_add(_draw, (), 'WINDOW', 'POST_VIEW')
    _redraw()


def stop():
    if _State.handle is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_State.handle, 'WINDOW')
    _State.handle, _State.object, _State.numbers, _State.batches = None, "", [], None
    _redraw()


def toggle(number):
    if number in _State.numbers:
        _State.numbers.remove(number)
    else:
        _State.numbers.append(number)
    changed()


def changed():
    """The mesh or the choice may be different now."""
    _State.batches = None
    _redraw()


def _redraw():
    wm = bpy.context.window_manager
    for window in wm.windows if wm else ():
        for area in window.screen.areas:
            if area.type == 'VIEW_3D':
                area.tag_redraw()


def outline(mesh, numbers):
    """(triangle corners, border line ends) of the face sets, just above the surface."""
    attr = mesh.attributes.get(logic.FACE_SET)
    empty = np.empty((0, 3), np.float32)
    if attr is None or not numbers:
        return empty, empty
    values = np.empty(len(mesh.polygons), np.int32)
    attr.data.foreach_get("value", values)
    co = np.empty(len(mesh.vertices) * 3, np.float32)
    mesh.vertices.foreach_get("co", co)
    normals = np.empty_like(co)
    mesh.vertex_normals.foreach_get("vector", normals)
    co, normals = co.reshape(-1, 3), normals.reshape(-1, 3)
    co = co + normals * float(np.ptp(co, axis=0).max()) * 0.002

    count = len(mesh.loop_triangles)
    corners, owner = np.empty(count * 3, np.int32), np.empty(count, np.int32)
    mesh.loop_triangles.foreach_get("vertices", corners)
    mesh.loop_triangles.foreach_get("polygon_index", owner)
    mine = np.isin(values[owner], numbers)

    # Edges where the face set changes: sort the edges of all face corners
    edges, sides = np.empty(len(mesh.loops), np.int32), np.empty(len(mesh.polygons), np.int32)
    mesh.loops.foreach_get("edge_index", edges)
    mesh.polygons.foreach_get("loop_total", sides)
    number = np.repeat(values, sides)
    low = np.full(len(mesh.edges), np.iinfo(np.int32).max, np.int32)
    high = np.full(len(mesh.edges), -1, np.int32)
    np.minimum.at(low, edges, number)
    np.maximum.at(high, edges, number)
    ends = np.empty(len(mesh.edges) * 2, np.int32)
    mesh.edges.foreach_get("vertices", ends)
    border = (low != high) & (np.isin(low, numbers) | np.isin(high, numbers))
    return co[corners.reshape(-1, 3)[mine].ravel()], co[ends.reshape(-1, 2)[border].ravel()]


def _draw():
    obj = bpy.context.active_object
    if obj is None or obj.name != _State.object or not _State.numbers:
        return
    if _State.batches is None:
        faces, lines = outline(obj.data, _State.numbers)
        _State.batches = (
            batch_for_shader(gpu.shader.from_builtin('UNIFORM_COLOR'), 'TRIS', {"pos": faces}),
            batch_for_shader(gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR'), 'LINES', {"pos": lines}))
    fill, line = _State.batches
    gpu.state.blend_set('ALPHA')
    gpu.state.depth_test_set('LESS_EQUAL')
    with gpu.matrix.push_pop():
        gpu.matrix.multiply_matrix(obj.matrix_world)
        shader = gpu.shader.from_builtin('UNIFORM_COLOR')
        shader.uniform_float("color", FILL)
        fill.draw(shader)
        shader = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')
        shader.uniform_float("viewportSize", gpu.state.viewport_get()[2:])
        shader.uniform_float("lineWidth", 2.5 * bpy.context.preferences.system.ui_scale)
        shader.uniform_float("color", LINE)
        line.draw(shader)
    gpu.state.depth_test_set('NONE')
    gpu.state.blend_set('NONE')
