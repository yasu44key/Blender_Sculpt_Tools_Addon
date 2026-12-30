"""Functional tests for modules/face_set_tools. Run through tests/run_tests.sh.

logic.py (GUI-free):
  face_set_ids(mesh) -> sorted list of int
  face_set_under_ray(obj, origin, direction) -> int or None   (world space)
  apply_mask(mesh, ids, mode='REPLACE', invert=False) -> number of target vertices
Operator: sculpt.sts_face_set_to_mask (face_set, mode, invert)

Note: built-in sculpt operators (e.g. sculpt.face_sets_create) crash Blender
in background mode, so the tests only read / write mesh attributes.
"""

import math
import os
import sys

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector, kdtree

sys.path.insert(0, os.path.dirname(__file__))
from _testlib import check, package, run, submodule  # noqa: E402


def logic():
    return submodule("modules.face_set_tools.logic")


def grid(location=(0.0, 0.0, 0.0), face_sets=True):
    """4x4-face grid, size 2 (x and y from -1 to 1). Face set 1 = x<0, 2 = x>0."""
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=4, y_subdivisions=4, size=2.0, location=location)
    obj = bpy.context.object
    if face_sets:
        attr = obj.data.attributes.new(".sculpt_face_set", 'INT', 'FACE')
        attr.data.foreach_set("value", [2 if p.center.x > 0 else 1 for p in obj.data.polygons])
    return obj


def mask(obj):
    a = obj.data.attributes.get(".sculpt_mask")
    return [d.value for d in a.data] if a else None


def xs(obj):
    return [v.co.x for v in obj.data.vertices]


# ---------------------------------------------------------------- registration

def test_registered():
    check("module listed in MODULES", "face_set_tools" in sys.modules[package()].MODULES)
    check("META tabs is ('Sculpt',)", submodule("modules.face_set_tools").META["tabs"] == ("Sculpt",))
    op = getattr(bpy.types, "SCULPT_OT_sts_face_set_to_mask", None)
    check("operator registered", op is not None)
    check("operator idname", op is not None and op.bl_idname == "sculpt.sts_face_set_to_mask")
    p = getattr(bpy.types, "VIEW3D_PT_sts_face_set_tools", None)
    check("panel in the Sculpt tab", p is not None and p.bl_category == submodule("core.tabs").SCULPT)
    pkg = package() + ".modules.face_set_tools"
    ops = [c.bl_idname for c in bpy.types.Operator.__subclasses__() if c.__module__.startswith(pkg)]
    check("operators: clear + hard edge + pick + polygons + to mask + smooth (the old deformer = built-in Mesh Filter)",
          sorted(ops) == ["sculpt.sts_face_set_clear", "sculpt.sts_face_set_hard_edge", "sculpt.sts_face_set_pick",
                          "sculpt.sts_face_set_polygons", "sculpt.sts_face_set_smooth", "sculpt.sts_face_set_to_mask"], str(ops))
    s = getattr(bpy.context.scene, "sts_face_set_tools", None)
    check("settings on Scene.sts_face_set_tools", s is not None)
    if s is not None:
        modes = {i.identifier for i in s.bl_rna.properties["mode"].enum_items}
        check("settings mode REPLACE/ADD/SUBTRACT", modes == {'REPLACE', 'ADD', 'SUBTRACT'}, str(modes))
        check("settings invert bool", s.bl_rna.properties["invert"].type == 'BOOLEAN')


# ---------------------------------------------------------------- logic

def test_face_set_ids():
    obj = grid()
    check("face_set_ids", logic().face_set_ids(obj.data) == [1, 2], str(logic().face_set_ids(obj.data)))
    plain = grid(location=(5, 0, 0), face_sets=False)
    check("no face sets -> []", logic().face_set_ids(plain.data) == [])


def test_apply_mask_replace():
    obj = grid()
    n = logic().apply_mask(obj.data, {2}, 'REPLACE')
    m, x = mask(obj), xs(obj)
    check("mask attribute created", m is not None)
    check("right side verts masked (x >= 0)", all(v == 1.0 for v, xx in zip(m, x) if xx > -1e-6))
    check("left-only verts unmasked (x < 0)", all(v == 0.0 for v, xx in zip(m, x) if xx < -1e-6))
    check("returns target count (3 columns x 5 = 15)", n == 15, str(n))


def test_apply_mask_invert():
    obj = grid()
    n = logic().apply_mask(obj.data, {2}, 'REPLACE', invert=True)
    m, x = mask(obj), xs(obj)
    check("invert: left-only verts masked", all(v == 1.0 for v, xx in zip(m, x) if xx < -1e-6))
    check("invert: face set 2 verts unmasked", all(v == 0.0 for v, xx in zip(m, x) if xx > -1e-6))
    check("invert count (2 columns x 5 = 10)", n == 10, str(n))


def test_apply_mask_add_subtract():
    obj = grid()
    me = obj.data
    a = me.attributes.new(".sculpt_mask", 'FLOAT', 'POINT')
    a.data.foreach_set("value", [0.5 if v.co.y > 0.9 else 0.0 for v in me.vertices])  # top row = 0.5
    logic().apply_mask(me, {2}, 'ADD')
    m, x = mask(obj), xs(obj)
    top_left = [v for v, vert in zip(m, me.vertices) if vert.co.y > 0.9 and vert.co.x < -1e-6]
    check("ADD keeps existing mask outside the set", top_left and all(abs(v - 0.5) < 1e-6 for v in top_left),
          str(top_left))
    check("ADD sets the face set to 1", all(v == 1.0 for v, xx in zip(m, x) if xx > -1e-6))
    logic().apply_mask(me, {1}, 'SUBTRACT')
    m = mask(obj)
    check("SUBTRACT clears face set 1 (incl. shared column)",
          all(v == 0.0 for v, xx in zip(m, x) if xx < 1e-6), str([v for v, xx in zip(m, x) if xx < 1e-6]))
    check("SUBTRACT leaves the rest", all(v == 1.0 for v, xx in zip(m, x) if xx > 1e-6))


def test_apply_mask_keeps_hidden_state():
    obj = grid()
    me = obj.data
    me.polygons[0].hide = True
    me.polygons[5].hide = True
    before = [p.hide for p in me.polygons]
    logic().apply_mask(me, {1}, 'REPLACE')
    check("hidden faces untouched", [p.hide for p in me.polygons] == before)


def test_face_set_under_ray():
    obj = grid(location=(10.0, 0.0, 0.0))
    obj.scale = (2.0, 2.0, 2.0)            # grid spans x 8..12 in world space
    bpy.context.view_layer.update()
    f = logic().face_set_under_ray
    down = Vector((0, 0, -1))
    check("ray on the right half -> 2", f(obj, Vector((11.0, 0.3, 5.0)), down) == 2,
          str(f(obj, Vector((11.0, 0.3, 5.0)), down)))
    check("ray on the left half -> 1", f(obj, Vector((9.0, 0.3, 5.0)), down) == 1)
    check("miss -> None", f(obj, Vector((20.0, 0.0, 5.0)), down) is None)
    plain = grid(location=(30, 0, 0), face_sets=False)
    check("mesh without face sets -> None", f(plain, Vector((30.5, 0, 5)), down) is None)


# ---------------------------------------------------------------- operator

def test_operator():
    obj = grid()
    check("poll fails outside Sculpt Mode", not bpy.ops.sculpt.sts_face_set_to_mask.poll())
    bpy.ops.object.mode_set(mode='SCULPT')
    check("poll ok in Sculpt Mode", bpy.ops.sculpt.sts_face_set_to_mask.poll())
    r = bpy.ops.sculpt.sts_face_set_to_mask(face_set=2, mode='REPLACE')
    check("exec with face_set=2", r == {'FINISHED'}, str(r))
    check("still in Sculpt Mode", bpy.context.mode == 'SCULPT', bpy.context.mode)
    bpy.ops.object.mode_set(mode='OBJECT')
    m, x = mask(obj), xs(obj)
    check("operator wrote the mask", m is not None and all(v == 1.0 for v, xx in zip(m, x) if xx > -1e-6)
          and all(v == 0.0 for v, xx in zip(m, x) if xx < -1e-6))

    bpy.ops.object.mode_set(mode='SCULPT')
    r = bpy.ops.sculpt.sts_face_set_to_mask(face_set=9)
    check("unknown face set -> CANCELLED", r == {'CANCELLED'}, str(r))
    r = bpy.ops.sculpt.sts_face_set_to_mask(face_set=0)
    check("face_set=0 in exec -> CANCELLED", r == {'CANCELLED'}, str(r))
    bpy.ops.object.mode_set(mode='OBJECT')


def test_smooth_face_set():
    import random
    obj = grid()
    rng = random.Random(2)
    for v in obj.data.vertices:
        if v.co.x > 0.01 and abs(v.co.y) < 0.99 and v.co.x < 0.99:
            v.co.z = rng.uniform(-0.3, 0.3)
    before = [v.co.copy() for v in obj.data.vertices]
    bumpy = max(abs(v.co.z) for v in obj.data.vertices)
    bpy.ops.object.mode_set(mode='SCULPT')
    r = bpy.ops.sculpt.sts_face_set_smooth(face_set=2, iterations=20, strength=0.5)
    check("smooth face set: finished, still Sculpt Mode", r == {'FINISHED'} and bpy.context.mode == 'SCULPT', str(r))
    bpy.ops.object.mode_set(mode='OBJECT')
    after = [v.co.copy() for v in obj.data.vertices]
    left = [i for i, p in enumerate(before) if p.x < 0.01]
    outline = [i for i, p in enumerate(before) if p.x > 0.01 and (abs(p.y) > 0.99 or p.x > 0.99)]
    check("smooth face set: the other face set and the shared seam stay",
          all((after[i] - before[i]).length < 1e-6 for i in left))
    check("smooth face set: its outline (mesh border) stays", all((after[i] - before[i]).length < 1e-6 for i in outline))
    check("smooth face set: the bumps inside are relaxed", max(abs(p.z) for p in after) < bumpy * 0.6,
          f"{bumpy} -> {max(abs(p.z) for p in after)}")
    bpy.ops.object.mode_set(mode='SCULPT')
    check("smooth: unknown face set -> CANCELLED", bpy.ops.sculpt.sts_face_set_smooth(face_set=9) == {'CANCELLED'})
    bpy.ops.object.mode_set(mode='OBJECT')


def test_operator_no_face_sets():
    grid(face_sets=False)
    bpy.ops.object.mode_set(mode='SCULPT')
    r = bpy.ops.sculpt.sts_face_set_to_mask(face_set=1)
    check("mesh without face sets -> CANCELLED", r == {'CANCELLED'}, str(r))
    bpy.ops.object.mode_set(mode='OBJECT')


def test_face_set_not_remembered():
    """STS-002: a number used once must not make the next call skip the click."""
    for op in (bpy.ops.sculpt.sts_face_set_to_mask, bpy.ops.sculpt.sts_face_set_smooth,
               bpy.ops.sculpt.sts_face_set_clear):
        prop = op.get_rna_type().properties["face_set"]
        check(f"{op.idname_py()}.face_set is SKIP_SAVE", prop.is_skip_save)
    grid()
    bpy.ops.object.mode_set(mode='SCULPT')
    r = bpy.ops.sculpt.sts_face_set_to_mask(face_set=2)
    check("first call with face_set=2", r == {'FINISHED'}, str(r))
    # Background: no 3D view to click in, so a fresh invoke must cancel
    # instead of re-applying face set 2.
    r = bpy.ops.sculpt.sts_face_set_to_mask('INVOKE_DEFAULT')
    check("next invoke does not reuse face_set=2", r == {'CANCELLED'}, str(r))
    r = bpy.ops.sculpt.sts_face_set_smooth(face_set=2)
    r = bpy.ops.sculpt.sts_face_set_smooth('INVOKE_DEFAULT')
    check("smooth: next invoke does not reuse face_set=2", r == {'CANCELLED'}, str(r))
    bpy.ops.object.mode_set(mode='OBJECT')


# ---------------------------------------------------------------- flatten / hard edge

def ball(paint, levels=5, radius=1.0, scale=1.0):
    """A dense quad ball in Sculpt Mode; paint(unit direction) -> face-set number."""
    for o in list(bpy.data.objects):
        bpy.data.objects.remove(o)
    bpy.ops.mesh.primitive_cube_add(size=2)
    obj = bpy.context.object
    obj.modifiers.new("s", 'SUBSURF').levels = levels
    bpy.ops.object.modifier_apply(modifier="s")
    for v in obj.data.vertices:
        v.co = v.co.normalized() * radius
    attr = obj.data.attributes.new(".sculpt_face_set", 'INT', 'FACE')
    attr.data.foreach_set("value", [paint(p.center.normalized()) for p in obj.data.polygons])
    obj.scale = (scale,) * 3
    bpy.context.view_layer.update()
    bpy.ops.object.mode_set(mode='SCULPT')
    return obj


def two_sides(c):
    """Two areas with a zigzag border between them; the rest is unpainted."""
    if c.dot(Vector((1, -1, 1)).normalized()) < 0.62:
        return 1
    wobble = 0.06 * math.sin(c.x * 23) + 0.05 * math.sin(c.y * 31 + c.z * 17)
    return 2 if c.z - (c.x - c.y) / 2 ** 0.5 * 0.7 + wobble > 0.05 else 3


def inner(e, layer):
    """A hard edge between painted areas (the smoothed outline is hard too)."""
    return not e.smooth and all(f[layer] > 1 for f in e.link_faces)


def measure(obj):
    """Flat share of each face set, hard edges, and mesh health."""
    bpy.ops.object.mode_set(mode='OBJECT')
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.normal_update()
    layer = bm.faces.layers.int[".sculpt_face_set"]
    m = {"sound": (all(e.is_manifold for e in bm.edges)
                   and all(f.calc_area() > 1e-9 for f in bm.faces)
                   and all(f.normal.dot(f.calc_center_median()) > 0 for f in bm.faces)
                   and max(len(f.verts) for f in bm.faces) <= 4),
         "normals": {}, "hard": [e for e in bm.edges if inner(e, layer)],
         "tmp": [a.name for a in obj.data.attributes if "sts" in a.name]}
    m["lines"] = [[v.co.copy() for v in e.verts] for e in m["hard"]]
    m["angles"] = [math.degrees(e.calc_face_angle()) for e in m["hard"]]
    m["bend"] = max((math.degrees(e.calc_face_angle()) for e in bm.edges
                     if all(f[layer] in (2, 3) for f in e.link_faces)), default=0.0)
    for n in (2, 3):
        m["normals"][n] = [(f.normal.copy(), f.calc_area()) for f in bm.faces if f[layer] == n]
    bm.free()
    return m


def flat_share(faces):
    """Largest share of the area that faces one direction (within 0.1 degree)."""
    total = sum(a for _n, a in faces)
    limit = math.cos(math.radians(0.1))
    return max(sum(a for n, a in faces if n.dot(ref) > limit) / total
               for ref, _a in faces[::max(len(faces) // 40, 1)])


def line_error(points):
    a = points[0]
    b = max(points, key=lambda p: (p - a).length)
    a = max(points, key=lambda p: (p - b).length)
    axis = (b - a).normalized()
    return max((p - a - axis * (p - a).dot(axis)).length for p in points)


def test_hard_edge_sharp():
    obj = ball(two_sides)
    r = bpy.ops.sculpt.sts_face_set_hard_edge(style='SHARP')
    check("sharp: FINISHED, still in Sculpt Mode", r == {'FINISHED'} and obj.mode == 'SCULPT', str(r))
    m = measure(obj)
    # two_sides leaves one stray painted face outside the areas: not flattened
    check("sharp: both areas completely flat", min(flat_share(f) for f in m["normals"].values()) > 0.998)
    pts = [p for line in m["lines"] for p in line]
    check("sharp: the zigzag border became one straight line", pts and line_error(pts) < 1e-5)
    check("sharp: mesh is sound", m["sound"])
    check("sharp: no temporary layer left", m["tmp"] == [], str(m["tmp"]))


def test_hard_edge_specks():
    """Gaps and stray dabs left by a hand-painted stroke must not leave bumps."""
    obj = ball(lambda c: 2 if c.z > 0.6 else 1)
    values = obj.data.attributes[".sculpt_face_set"].data
    top = sorted(obj.data.polygons, key=lambda p: -p.center.z)
    values[top[0].index].value = 1
    values[top[40].index].value = 7
    bpy.ops.sculpt.sts_face_set_hard_edge()
    m = measure(obj)
    check("specks: joined to the area around them",
          {d.value for d in obj.data.attributes[".sculpt_face_set"].data} == {1, 2})
    check("specks: flat all over", flat_share(m["normals"][2]) > 0.9999)


def test_hard_edge_chamfer():
    obj = ball(two_sides)
    bpy.ops.sculpt.sts_face_set_hard_edge(style='CHAMFER', width=0.2)
    m = measure(obj)
    pts = [p for line in m["lines"] for p in line]
    a = pts[0]
    # Two parallel border lines, 0.2 apart
    line = max(m["lines"], key=lambda x: (x[1] - x[0]).length)
    axis = (line[1] - line[0]).normalized()
    off = [((p - a) - axis * (p - a).dot(axis)).length for p in pts]
    check("chamfer: two border lines 0.2 apart",
          all(o < 1e-4 or abs(o - 0.2) < 1e-4 for o in off) and max(off) > 0.19, f"{min(off)} {max(off)}")
    check("chamfer: each border turns by half the angle", max(m["angles"]) - min(m["angles"]) < 0.1)
    check("chamfer: mesh is sound", m["sound"])


def test_hard_edge_round():
    obj = ball(two_sides)
    bpy.ops.sculpt.sts_face_set_hard_edge(style='ROUND', width=0.3)
    m = measure(obj)
    check("round: no hard edges", m["hard"] == [])
    check("round: turns gradually", m["bend"] < 20, str(m["bend"]))
    check("round: mesh is sound", m["sound"])


def test_hard_edge_again():
    """Pressing again must keep the planes: an old bevel must not tilt them."""
    obj = ball(two_sides)
    bpy.ops.sculpt.sts_face_set_hard_edge(style='CHAMFER', width=0.2, blend=0.0)
    before = [v.co.copy() for v in obj.data.vertices]
    bpy.ops.sculpt.sts_face_set_hard_edge(style='CHAMFER', width=0.2, blend=0.0)
    tree = kdtree.KDTree(len(before))
    for i, co in enumerate(before):
        tree.insert(co, i)
    tree.balance()
    moved = max(tree.find(v.co)[2] for v in obj.data.vertices)
    check("again: same shape", moved < 1e-3, str(moved))
    m = measure(obj)
    check("again: mesh is sound", m["sound"])
    bpy.ops.object.mode_set(mode='SCULPT')
    bpy.ops.sculpt.sts_face_set_hard_edge(style='SHARP')
    m = measure(obj)
    check("again: a bevel can go back to a sharp edge",
          m["lines"] and line_error([p for line in m["lines"] for p in line]) < 1e-5)


def test_hard_edge_width():
    obj = ball(two_sides, scale=2.0)
    bpy.ops.sculpt.sts_face_set_hard_edge(style='CHAMFER', width=0.4)
    m = measure(obj)
    pts = [p for line in m["lines"] for p in line]
    line = max(m["lines"], key=lambda x: (x[1] - x[0]).length)
    axis = (line[1] - line[0]).normalized()
    off = max(((p - pts[0]) - axis * (p - pts[0]).dot(axis)).length for p in pts)
    check("width: in world units on a scaled object", abs(off * 2.0 - 0.4) < 1e-3, str(off * 2))
    obj = ball(two_sides)
    r = bpy.ops.sculpt.sts_face_set_hard_edge(style='CHAMFER', width=50.0)
    check("width: too wide is limited, mesh sound", r == {'FINISHED'} and measure(obj)["sound"])
    for style in ('CHAMFER', 'ROUND'):
        obj = ball(two_sides)
        r = bpy.ops.sculpt.sts_face_set_hard_edge(style=style, width=0.004)
        check(f"width: {style} thinner than the faces, mesh sound", r == {'FINISHED'} and measure(obj)["sound"])


def test_hard_edge_symmetry():
    """Mirrored strokes give one number on two islands: two separate planes."""
    side = Vector((1, -0.6, 0.5)).normalized()
    obj = ball(lambda c: 2 if Vector((abs(c.x), c.y, c.z)).dot(side) > 0.8 else 1)
    bpy.ops.sculpt.sts_face_set_hard_edge()
    m = measure(obj)
    left = [f for f in m["normals"][2] if f[0].x < 0]
    right = [f for f in m["normals"][2] if f[0].x > 0]
    check("symmetry: each side flat on its own", flat_share(left) > 0.9999 and flat_share(right) > 0.9999)
    l, r = left[0][0], right[0][0]
    check("symmetry: the planes mirror each other", (Vector((-l.x, l.y, l.z)) - r).length < 1e-3)


def test_hard_edge_valley():
    """Two painted walls of a groove: the edge lies at the bottom."""
    for style in ('SHARP', 'CHAMFER', 'ROUND'):
        for o in list(bpy.data.objects):
            bpy.data.objects.remove(o)
        bpy.ops.mesh.primitive_grid_add(x_subdivisions=40, y_subdivisions=40, size=2.0)
        obj = bpy.context.object
        for v in obj.data.vertices:
            v.co.z = abs(v.co.x) * 0.7 + 0.02 * math.sin(v.co.y * 9 + v.co.x * 5)
        attr = obj.data.attributes.new(".sculpt_face_set", 'INT', 'FACE')
        attr.data.foreach_set("value", [2 if p.center.x > 0.04 * math.sin(p.center.y * 20) else 3
                                        for p in obj.data.polygons])
        bpy.ops.object.mode_set(mode='SCULPT')
        r = bpy.ops.sculpt.sts_face_set_hard_edge(style=style, width=0.3)
        low = min(v.co.z for v in obj.data.vertices)
        up = all(p.normal.z > 0.5 for p in obj.data.polygons)
        check(f"valley {style}: finished, nothing flipped", r == {'FINISHED'} and up)
        want = {'SHARP': 0.0, 'CHAMFER': 0.105, 'ROUND': 0.05}[style]
        check(f"valley {style}: bottom height", abs(low - want) < 0.02, str(low))
        bpy.ops.object.mode_set(mode='OBJECT')


def test_hard_edge_last_two():
    """Only the two highest numbers = the last two strokes; the rest stays put."""
    def paint(c):  # 2 (older) sits close to the new pair 3 | 4, with a gap
        if c.z > 0.6:
            return 3 if c.x > 0 else 4
        return 2 if c.z < 0.5 and c.x > 0.6 else 1

    def old_area(obj):
        fs = obj.data.attributes[".sculpt_face_set"].data
        vs = {v for p in obj.data.polygons if fs[p.index].value == 2 for v in p.vertices}
        return sorted(tuple(round(x, 6) for x in obj.data.vertices[v].co) for v in vs)

    obj = ball(paint)
    before = old_area(obj)
    r = bpy.ops.sculpt.sts_face_set_hard_edge(blend=1.0, areas=2)
    m = measure(obj)
    check("last two: made the edge", r == {'FINISHED'} and len(m["hard"]) > 0, str(r))
    check("last two: the older face set did not move", old_area(obj) == before)
    check("last two: mesh is sound", m["sound"])

    obj = ball(three)
    r = bpy.ops.sculpt.sts_face_set_hard_edge(areas=2)
    m = measure(obj)
    check("last two: works next to a third area", r == {'FINISHED'} and len(m["hard"]) > 0, str(r))


def three(c):
    """A box corner painted on the ball."""
    if c.dot(Vector((1, -1, 1)).normalized()) < 0.6:
        return 1
    wobble = 0.05 * math.sin(c.x * 19 + c.y * 11)
    return 2 + max(range(3), key=lambda i: (c.x + wobble, -c.y, c.z - wobble)[i])


def four(c):
    """Four sides around the top, not symmetric: their planes miss each other."""
    if c.z < 0.35:
        return 1
    return 2 + int(((math.atan2(c.y, c.x * 0.7) + 0.3) % (2 * math.pi)) / (math.pi / 2))


def hard_corners(obj):
    """Vertices where three or more hard edges meet -> number of those edges."""
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    layer = bm.faces.layers.int[".sculpt_face_set"]
    found = [(v.co.copy(), n) for v in bm.verts if (n := sum(inner(e, layer) for e in v.link_edges)) >= 3]
    bm.free()
    return found


def test_hard_edge_corners():
    for name, paint, count, edges in (("three", three, 3, 3), ("four", four, 4, 5)):
        for style in ('SHARP', 'CHAMFER', 'ROUND'):
            obj = ball(paint)
            r = bpy.ops.sculpt.sts_face_set_hard_edge(style=style, width=0.12, areas=count)
            m = measure(obj)
            check(f"{name} {style}: finished, mesh sound", r == {'FINISHED'} and m["sound"], str(r))
            if style == 'SHARP':
                flat = min(flat_share(f) for f in areas_of(obj, range(2, 2 + count)))
                check(f"{name}: every area is flat", flat > 0.995, str(flat))
                corners = hard_corners(obj)
                # Three planes: one corner. Four: two corners joined by a short edge.
                check(f"{name}: corners", [n for _c, n in corners] == [3] * (count - 2), str(corners))
            if style == 'ROUND':
                check(f"{name} ROUND: no hard edges", m["hard"] == [])


def areas_of(obj, numbers):
    fs = obj.data.attributes[".sculpt_face_set"].data
    result = {n: [] for n in numbers}
    for p in obj.data.polygons:
        if fs[p.index].value in result:
            result[fs[p.index].value].append((p.normal.copy(), p.area))
    return list(result.values())


def test_hard_edge_ball_corner():
    """Rounding a box corner: every point is one radius from the inner box."""
    obj = ball(three)
    bpy.ops.sculpt.sts_face_set_hard_edge(style='SHARP', areas=3)
    corner = hard_corners(obj)[0][0]
    normals = [max(f, key=lambda x: x[1])[0] for f in areas_of(obj, (2, 3, 4))]
    obj = ball(three)
    bpy.ops.sculpt.sts_face_set_hard_edge(style='ROUND', width=0.3, areas=3)
    fs = obj.data.attributes[".sculpt_face_set"].data
    verts = {v for p in obj.data.polygons if fs[p.index].value > 1 for v in p.vertices}
    widest = max(math.sqrt(max(1 - a.dot(b), 0) / 2) for a in normals for b in normals)
    radius = 0.15 / widest
    a = Matrix(normals)
    center = corner - a.inverted() @ Vector((radius,) * 3)
    near = [obj.data.vertices[v].co - center for v in verts]
    # Directions inside the cone of the three normals touch the ball itself
    cone = a.transposed().inverted()
    ball_part = [d.length for d in near if min(cone @ d) > 1e-4]
    check("ball corner: has points", len(ball_part) > 3, str(len(ball_part)))
    check("ball corner: a true ball", ball_part and max(abs(x - radius) for x in ball_part) < 1e-3,
          f"{radius} {min(ball_part, default=0)} {max(ball_part, default=0)}")


def test_hard_edge_step():
    """Floor, wall and top: a valley and a ridge in one go."""
    for style in ('SHARP', 'CHAMFER'):
        for o in list(bpy.data.objects):
            bpy.data.objects.remove(o)
        bpy.ops.mesh.primitive_grid_add(x_subdivisions=60, y_subdivisions=40, size=2.0)
        obj = bpy.context.object
        for v in obj.data.vertices:
            v.co.z = min(max(v.co.x * 1.5, -0.4), 0.4) + 0.01 * math.sin(v.co.y * 9 + v.co.x * 5)
        attr = obj.data.attributes.new(".sculpt_face_set", 'INT', 'FACE')
        attr.data.foreach_set("value", [2 if (x := p.center.x + 0.03 * math.sin(p.center.y * 20)) < -0.27
                                        else 3 if x < 0.27 else 4 for p in obj.data.polygons])
        bpy.ops.object.mode_set(mode='SCULPT')
        r = bpy.ops.sculpt.sts_face_set_hard_edge(style=style, areas=3)
        if style == 'SHARP':
            flat = min(flat_share(f) for f in areas_of(obj, (2, 3, 4)))
            check("step: floor, wall and top are flat", r == {'FINISHED'} and flat > 0.999, f"{r} {flat}")
        else:
            check("step: bevels are refused", r == {'CANCELLED'}, str(r))
        bpy.ops.object.mode_set(mode='OBJECT')


def test_hard_edge_counts():
    """Without a number: what was painted since the last run."""
    def last(obj):
        return logic().flattened(obj.data)["again"]

    def repaint(obj, number, inside):
        bpy.ops.object.mode_set(mode='OBJECT')
        fs = obj.data.attributes[".sculpt_face_set"].data
        for p in obj.data.polygons:
            if inside(p.center.normalized()):
                fs[p.index].value = number
        bpy.ops.object.mode_set(mode='SCULPT')

    obj = ball(three)
    run_it = bpy.ops.sculpt.sts_face_set_hard_edge
    check("count: first run takes all three", run_it() == {'FINISHED'} and last(obj) == [2, 3, 4], str(last(obj)))
    check("count: again = the same three", run_it(style='CHAMFER') == {'FINISHED'} and last(obj) == [2, 3, 4])
    away = Vector((-1, 1, -1)).normalized()
    repaint(obj, 5, lambda c: c.dot(away) > 0.8 and c.x > -0.55)
    repaint(obj, 6, lambda c: c.dot(away) > 0.8 and c.x <= -0.55)
    check("count: then only the two new ones", run_it() == {'FINISHED'} and last(obj) == [5, 6], str(last(obj)))
    # One more next to a finished one: an edge with it
    obj = ball(lambda c: 2 if c.z > 0.5 and c.x < 0 else 1)
    run_it()
    repaint(obj, 3, lambda c: c.z > 0.5 and c.x >= 0)
    r = run_it()
    m = measure(obj)
    check("count: a single new one takes its neighbour",
          r == {'FINISHED'} and last(obj) == [2, 3] and len(m["hard"]) > 0, str(last(obj)))
    # A cleared number that the brush uses again is new
    obj = ball(lambda c: 2 if c.z > 0.7 else 3 if c.z < -0.7 else 1)
    run_it()
    bpy.ops.sculpt.sts_face_set_clear(face_set=3)
    check("count: clearing forgets the number", logic().flattened(obj.data)["done"] == [2])
    repaint(obj, 3, lambda c: c.x > 0.8)
    run_it()
    check("count: the number used again is new", last(obj) == [3], str(last(obj)))
    # Picked with the eyedropper: these instead of new ones
    obj = ball(lambda c: 2 if c.z > 0.5 and c.x < 0 else 3 if c.z > 0.5 else 4 if c.z < -0.7 else 1)
    r = run_it(picked="4")
    check("pick: only the picked one", r == {'FINISHED'} and last(obj) == [4], f"{r} {last(obj)}")
    r = run_it(picked="2")
    check("pick: a painted neighbour is left alone", r == {'FINISHED'} and last(obj) == [2], f"{r} {last(obj)}")
    r = run_it(picked="3", bulge=0.05)
    done = logic().flattened(obj.data)
    check("pick: a finished neighbour gets an edge, keeps its height", r == {'FINISHED'} and last(obj) == [2, 3]
          and done["main"] == [3] and list(done["bulges"]) == [3], f"{r} {done}")
    check("pick: starts from the height it has", abs(logic().next_bulge(obj.data, [3]) - 0.05) < 1e-4
          and logic().next_bulge(obj.data, [2]) == 0.0)
    r = run_it(picked="2 3", style='CHAMFER')
    check("pick: two", r == {'FINISHED'} and last(obj) == [2, 3] and logic().flattened(obj.data)["main"] == [2, 3], str(r))
    # What the 3D view shows of them
    picking = submodule("modules.face_set_tools.picking")
    bpy.ops.object.mode_set(mode='OBJECT')
    faces, lines = picking.outline(obj.data, [4])
    check("pick: shown where it is", len(faces) > 0 and faces[:, 2].max() < -0.4 and len(lines) > 0
          and np.ptp(lines[:, 2]) < 0.2, f"{len(faces)} {len(lines)}")
    check("pick: nothing picked, nothing shown", len(picking.outline(obj.data, [])[0]) == 0)
    prop = run_it.get_rna_type().properties["areas"]
    check("count: a number set in F9 is not kept", prop.default == 0 and prop.is_skip_save)
    bpy.ops.object.mode_set(mode='OBJECT')


def sphere_error(obj, number):
    """Fit a sphere to one face set: (radius, largest distance from it, middle)."""
    fs = obj.data.attributes[".sculpt_face_set"].data
    verts = {v for p in obj.data.polygons if fs[p.index].value == number for v in p.vertices}
    co = [obj.data.vertices[v].co for v in verts]
    a = np.array([[c.x, c.y, c.z, 1.0] for c in co])
    x = np.linalg.lstsq(a, np.array([c.length_squared for c in co]), rcond=None)[0]
    middle = Vector(x[:3] / 2)
    r = math.sqrt(x[3] + middle.length_squared)
    return r, max(abs((c - middle).length - r) for c in co), middle


def surface_error(obj, run):
    """run(), then: how far vertices are from the surface of their own face set.

    Corners and edges belong to several and must lie on all of them.
    """
    shape_class = submodule("modules.face_set_tools.hard_edge").Shape
    original, seen = shape_class.height, []

    def height(self, *args):
        seen.append(self)
        return original(self, *args)

    shape_class.height = height
    try:
        result = run()
    finally:
        shape_class.height = original
    shape, fs = seen[-1], obj.data.attributes[".sculpt_face_set"].data
    owner = {}
    for p in obj.data.polygons:
        if fs[p.index].value > 1:
            owner.setdefault(fs[p.index].value, set()).update(p.vertices)
    worst = 0.0
    for verts in owner.values():
        co = np.array([obj.data.vertices[v].co[:] for v in verts])
        off = np.abs(shape.values(shape.flat(co)) - ((co - shape.origin) @ shape.up)[:, None])
        worst = max(worst, off[:, np.argmin(np.median(off, axis=0))].max())
    return result, float(worst)


def test_bulge_long():
    """A long area gets a long bulge: the rim stays level all around."""
    turn = math.radians(30)
    far, near = Vector((math.cos(turn), math.sin(turn))), Vector((-math.sin(turn), math.cos(turn)))
    for a, b in ((0.9, 0.3), (0.6, 0.6)):
        for bulge in (0.1, -0.1, 9.0):
            bpy.ops.mesh.primitive_grid_add(x_subdivisions=100, y_subdivisions=100, size=2.4)
            obj = bpy.context.object
            fs = obj.data.attributes.new(".sculpt_face_set", 'INT', 'FACE').data
            for p in obj.data.polygons:
                c = p.center.xy
                fs[p.index].value = 2 if (c.dot(far) / a) ** 2 + (c.dot(near) / b) ** 2 < 1 else 1
            bpy.ops.object.mode_set(mode='SCULPT')
            r = bpy.ops.sculpt.sts_face_set_hard_edge(bulge=bulge, blend=0.0)

            def height(u, v):
                spot = far * (u * a) + near * (v * b)
                return min(obj.data.vertices, key=lambda w: (w.co.xy - spot).length).co.z

            middle, ends, sides = height(0, 0), height(0.7, 0), height(0, 0.7)
            name = f"area {a} x {b}, bulge {bulge}"
            check(f"{name}: mesh sound", r == {'FINISHED'} and min(p.area for p in obj.data.polygons) > 1e-9, str(r))
            check(f"{name}: middle", b * 0.7 < middle < b * 1.3 if bulge > 1 else abs(middle - bulge) < 1e-3, str(middle))
            check(f"{name}: falls off alike along and across", abs(ends - sides) < abs(middle) * 0.08
                  and 0.3 < ends / middle < 0.7, f"{middle} {ends} {sides}")
            check(f"{name}: level rim", bulge > 1 or abs(height(0.98, 0)) < abs(middle) * 0.15
                  and abs(height(0, 0.95)) < abs(middle) * 0.2, f"{height(0.98, 0)} {height(0, 0.95)}")
            bpy.ops.object.mode_set(mode='OBJECT')


def test_bulge_one():
    cap = lambda c: 2 if c.z > 0.8 else 1  # noqa: E731
    run_it = bpy.ops.sculpt.sts_face_set_hard_edge

    def top(obj):
        return max(obj.data.vertices, key=lambda v: -v.co.xy.length + 10 * (v.co.z > 0)).co.z

    tops = {}
    for bulge in (0.0, 0.05, 0.1, 0.2, 0.5, 0.6, 9.0, 99.0, -0.1, -0.2, -9.0):
        obj = ball(cap)
        r = run_it(bulge=bulge, blend=0.0)
        tops[bulge] = top(obj)
        # (the wall around a very deep hollow faces inwards: sound does not apply)
        check(f"bulge {bulge}: finished, mesh sound", r == {'FINISHED'} and
              (measure(obj)["sound"] or bulge < -1 and min(p.area for p in obj.data.polygons) > 1e-9), str(r))
        if 0 < abs(bulge) < 0.3:    # higher ones are stretched upwards
            _r, error, middle = sphere_error(obj, 2)
            check(f"bulge {bulge}: a true sphere", error < 1e-4 and (middle.z < tops[bulge]) == (bulge > 0),
                  f"{error} {middle}")
        if 0 < abs(bulge) < 1:
            check(f"bulge {bulge}: the middle moved by exactly that", abs(tops[bulge] - tops[0.0] - bulge) < 2e-3,
                  str(tops))
    check("bulge: more is always more", tops[-9.0] < tops[-0.2] and tops[9.0] > tops[0.2], str(tops))
    check("bulge: too much stops at the largest possible", abs(tops[9.0] - tops[99.0]) < 1e-5
          and 0.55 < tops[9.0] - tops[0.0] < 0.8, str(tops))
    obj = ball(cap)
    run_it(bulge=1e-7, blend=0.0)
    check("bulge: next to nothing is flat", flat_share(areas_of(obj, (2,))[0]) > 0.999)
    obj = ball(cap, scale=2.0)
    run_it(bulge=0.2, blend=0.0)
    check("bulge: in world units", abs(top(obj) - tops[0.1]) < 1e-3, f"{top(obj)} {tops}")
    bpy.ops.object.mode_set(mode='OBJECT')


def test_bulge_again():
    """Running again must not lift the dome; the bulge is remembered."""
    obj = ball(lambda c: 2 if c.z > 0.8 else 1)
    run_it = bpy.ops.sculpt.sts_face_set_hard_edge
    run_it(bulge=0.125, blend=0.0)
    top = max(v.co.z for v in obj.data.vertices)
    check("again: bulge remembered", abs(logic().next_bulge(obj.data) - 0.125) < 1e-5)
    for _ in range(3):
        run_it(bulge=0.125, blend=0.0)
    now = max(v.co.z for v in obj.data.vertices)
    check("again: the dome stays where it is", abs(now - top) < 2e-3, f"{top} {now}")
    for bulge in (0.6, 0.3, -0.4):
        obj = ball(lambda c: 2 if c.z > 0.8 else 1)
        spots = []
        for _ in range(4):
            run_it(bulge=bulge, blend=0.0)
            spots.append(min(obj.data.vertices, key=lambda v: v.co.xy.length - 10 * (v.co.z > -0.5)).co.z)
        check(f"again: a tall one ({bulge}) stays too", max(spots) - min(spots) < 0.03, str(spots))
    run_it(bulge=0.0, blend=0.0)
    check("again: 0 makes it flat", flat_share(areas_of(obj, (2,))[0]) > 0.999)
    check("again: 0 is remembered", logic().next_bulge(obj.data) == 0.0)
    bpy.ops.object.mode_set(mode='OBJECT')


def test_bulge_edges():
    run_it = bpy.ops.sculpt.sts_face_set_hard_edge
    for name, paint, count in (("two", two_sides, 2), ("three", three, 3), ("four", four, 4)):
        for bulge in (0.03, -0.05):
            obj = ball(paint)
            r, worst = surface_error(obj, lambda: run_it(bulge=bulge))  # noqa: B023
            m = measure(obj)
            check(f"{name} bulge {bulge}: finished, mesh sound", r == {'FINISHED'} and m["sound"], str(r))
            check(f"{name} bulge {bulge}: all vertices on the surfaces", worst < 1e-4, str(worst))
            check(f"{name} bulge {bulge}: corners", [n for _c, n in hard_corners(obj)] == [3] * (count - 2),
                  str(hard_corners(obj)))
    for name, paint, least in (("two", two_sides, 0.27), ("three", three, 0.25), ("four", four, 0.15)):
        obj = ball(paint)
        r, worst = surface_error(obj, lambda: run_it(bulge=9.0, outline=0.0))
        used = max(logic().flattened(obj.data)["bulges"].values())
        check(f"{name}: the highest bulge", r == {'FINISHED'} and used > least and worst < 1e-4, f"{r} {used} {worst}")
    for bulge in [k * 0.02 for k in range(-6, 7)]:    # also near the roundness of the ball itself
        obj = ball(three)
        painted = [len(f) for f in areas_of(obj, (2, 3, 4))]
        r = run_it(bulge=bulge)
        now = [len(f) for f in areas_of(obj, (2, 3, 4))]
        check(f"three bulge {bulge:.2f}: done", r == {'FINISHED'}, str(r))
        # A second line between two areas would add corners and cut them apart
        check(f"three bulge {bulge:.2f}: one corner, areas as painted", [n for _c, n in hard_corners(obj)] == [3]
              and all(0.8 < b / a < 1.35 for a, b in zip(painted, now)), f"{hard_corners(obj)} {painted} {now}")
    bpy.ops.object.mode_set(mode='OBJECT')


def test_bulge_bevel():
    """Bevels along edges between curved areas."""
    run_it = bpy.ops.sculpt.sts_face_set_hard_edge

    def turns(obj):
        """Angles between neighbouring faces inside the painted areas."""
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        layer = bm.faces.layers.int[".sculpt_face_set"]
        # Slivers at a corner, too small to be seen, can stand at any angle
        tiny = float(np.median([f.calc_area() for f in bm.faces])) * 0.02
        found = [e.calc_face_angle(0.0) for e in bm.edges
                 if len(e.link_faces) == 2 and min(f.calc_area() for f in e.link_faces) > tiny and all(f[layer] > 1 for v in e.verts for f in v.link_faces)]
        bm.free()
        return max(found)

    for name, paint in (("two", two_sides), ("three", three)):
        for bulge in (0.1, 0.23, -0.06):
            obj = ball(paint)
            run_it(bulge=bulge)
            sharp = turns(obj)
            for style in ('ROUND', 'CHAMFER'):
                what = f"{name} {style} {bulge}"
                obj = ball(paint)
                r = run_it(style=style, width=0.2, bulge=bulge)
                m = measure(obj)
                check(f"{what}: finished, mesh sound", r == {'FINISHED'} and m["sound"], str(r))
                turn = turns(obj)
                check(f"{what}: softer than the sharp edge", turn < sharp * (0.6 if style == 'ROUND' else 0.8),
                      f"{turn} {sharp}")
                used = logic().flattened(obj.data)["bulges"]
                check(f"{what}: the areas keep their height", all(abs(b - bulge) < 1e-3 for b in used.values()),
                      str(used))
    # Areas that nearly continue each other: no grooves away from the edges
    obj = ball(three)
    run_it(style='ROUND', width=0.2, bulge=0.12)
    check("nearly one sphere: no grooves", turns(obj) < 0.5, str(turns(obj)))
    # Limited by a hollow: kept wide enough for the next try, see execute()
    he = submodule("modules.face_set_tools.hard_edge")
    obj = ball(three)
    bpy.ops.object.mode_set(mode='OBJECT')
    info = he.harden_mesh(obj.data, style='CHAMFER', width=0.2, bulge=-0.12)
    check("limited: both widths are told", 0.0 < info["width"] < info["wanted"] == 0.2, str(info))


def test_outline():
    """The zigzag of the painted rim is evened out."""
    middle = Vector((1, -1, 1)).normalized()

    def rough(c):
        return 2 if c.dot(middle) + 0.03 * math.sin(c.x * 41) * math.sin(c.z * 37) > 0.75 else 1

    def rim(obj):
        """(length of the rim, spread of its distance from the middle, painted area, sharp part)"""
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        layer = bm.faces.layers.int[".sculpt_face_set"]
        edges = [e for e in bm.edges if len({f[layer] for f in e.link_faces}) > 1]
        far = [(v.co - middle * v.co.dot(middle)).length for e in edges for v in e.verts]
        area = sum(f.calc_area() for f in bm.faces if f[layer] > 1)
        found = (sum(e.calc_length() for e in edges), max(far) - min(far), area,
                 sum(not e.smooth for e in edges) / len(edges))
        bm.free()
        return found

    run_it = bpy.ops.sculpt.sts_face_set_hard_edge
    obj = ball(rough)
    run_it(outline=0.0)
    before = rim(obj)
    obj = ball(rough)
    r = run_it()
    after, m = rim(obj), measure(obj)
    check("outline: done, mesh sound", r == {'FINISHED'} and m["sound"], str(r))
    check("outline: shorter and rounder", after[0] < before[0] * 0.88 and after[1] < before[1] * 0.5,
          f"{before} {after}")
    check("outline: the area keeps its size", abs(after[2] / before[2] - 1.0) < 0.02, f"{before} {after}")
    check("outline: sharp all around", after[3] == 1.0, str(after))
    bpy.ops.object.mode_set(mode='SCULPT')
    run_it()
    again = rim(obj)
    check("outline: pressing again does not round it more", abs(again[0] - after[0]) < 1e-3, f"{after} {again}")
    obj = ball(rough)
    run_it(outline=0.0)
    r = run_it(picked="2")
    check("outline: picked ones too", r == {'FINISHED'} and rim(obj)[1] < before[1] * 0.6, str(rim(obj)))
    # A finished neighbour keeps its faces; a tiny area is not lost
    obj = ball(lambda c: 2 if c.z > 0.5 and c.x < 0 else 3 if c.z < -0.985 else 1)
    r = run_it(picked="3")
    check("outline: tiny areas stay", r == {'FINISHED'} and len(areas_of(obj, (3,))[0]) > 4, str(r))
    check("outline: others stay as painted", all(len(f.vertices) == 4 for f in obj.data.polygons
          if f.center.z > 0.3))
    obj = ball(lambda c: 1 if c.z < 0.5 or abs(c.x) < 0.05 else 2 if c.x > 0 else 3)
    r = run_it()
    m = measure(obj)
    check("outline: a narrow gap stays open", r == {'FINISHED'} and m["sound"] and not m["hard"], f"{r} {len(m['hard'])}")
    obj = ball(three)
    r = run_it(style='ROUND', bulge=0.1)
    m = measure(obj)
    check("outline: with edges, bevels and a bulge", r == {'FINISHED'} and m["sound"], str(r))


def test_bulge_neighbour():
    """A flat one painted next to a dome: the dome keeps its bulge."""
    obj = ball(lambda c: 2 if c.z > 0.5 and c.x < 0 else 1)
    run_it = bpy.ops.sculpt.sts_face_set_hard_edge
    run_it(bulge=0.08)
    bpy.ops.object.mode_set(mode='OBJECT')
    fs = obj.data.attributes[".sculpt_face_set"].data
    for p in obj.data.polygons:
        c = p.center.normalized()
        if c.z > 0.5 and c.x >= 0:
            fs[p.index].value = 3
    bpy.ops.object.mode_set(mode='SCULPT')
    # (the paint above also leaves two single faces apart from the area: 0.98)
    check("neighbour: starts flat", logic().next_bulge(obj.data) == 0.0)
    r, worst = surface_error(obj, run_it)
    check("neighbour: dome kept, new one flat", r == {'FINISHED'} and worst < 1e-4
          and abs(logic().flattened(obj.data)["bulges"][2] - 0.08) < 1e-5 and flat_share(areas_of(obj, (2,))[0]) < 0.5
          and flat_share(areas_of(obj, (3,))[0]) > 0.97, f"{r} {worst} {flat_share(areas_of(obj, (3,))[0])} {logic().flattened(obj.data)}")
    bpy.ops.sculpt.sts_face_set_clear(face_set=2)
    check("neighbour: clearing forgets the bulge", logic().flattened(obj.data)["bulges"] == {})
    bpy.ops.object.mode_set(mode='OBJECT')


def test_clear_face_set():
    obj = grid()
    fs = obj.data.attributes[".sculpt_face_set"].data
    fs[0].value = 5
    shape = [v.co.copy() for v in obj.data.vertices]
    bpy.ops.object.mode_set(mode='SCULPT')
    r = bpy.ops.sculpt.sts_face_set_clear(face_set=2)
    check("clear: FINISHED, still in Sculpt Mode", r == {'FINISHED'} and obj.mode == 'SCULPT', str(r))
    r = bpy.ops.sculpt.sts_face_set_clear(face_set=1)
    check("clear: unpainted -> CANCELLED", r == {'CANCELLED'}, str(r))
    bpy.ops.object.mode_set(mode='OBJECT')
    check("clear: only that face set", logic().face_set_ids(obj.data) == [1, 5], str(logic().face_set_ids(obj.data)))
    check("clear: shape unchanged", shape == [v.co for v in obj.data.vertices])


def test_hard_edge_refuses():
    """Nothing to do / not supported: CANCELLED, the mesh untouched, mode kept."""
    def box(c):  # all six sides: no single direction sees them all
        axis = max(range(3), key=lambda i: abs(c[i]))
        return 2 + axis * 2 + (c[axis] > 0)

    for name, paint in (("six sides", box), ("unpainted", lambda c: 1), ("whole ball", lambda c: 2)):
        obj = ball(paint, levels=4)
        before = [v.co.copy() for v in obj.data.vertices]
        r = bpy.ops.sculpt.sts_face_set_hard_edge(areas=12)
        same = before == [v.co for v in obj.data.vertices]
        check(f"refuse {name}: CANCELLED, untouched", r == {'CANCELLED'} and same and obj.mode == 'SCULPT', str(r))
        bpy.ops.object.mode_set(mode='OBJECT')
    obj = ball(two_sides, levels=4)
    obj.shape_key_add(name="Basis")
    check("refuse shape keys", bpy.ops.sculpt.sts_face_set_hard_edge() == {'CANCELLED'})
    bpy.ops.object.mode_set(mode='OBJECT')
    obj = ball(two_sides, levels=4)
    obj.modifiers.new("m", 'MULTIRES')
    check("refuse Multires", bpy.ops.sculpt.sts_face_set_hard_edge() == {'CANCELLED'})
    bpy.ops.object.mode_set(mode='OBJECT')


run([
    test_registered,
    test_face_set_ids,
    test_apply_mask_replace,
    test_apply_mask_invert,
    test_apply_mask_add_subtract,
    test_apply_mask_keeps_hidden_state,
    test_face_set_under_ray,
    test_operator,
    test_operator_no_face_sets,
    test_smooth_face_set,
    test_face_set_not_remembered,
    test_hard_edge_sharp,
    test_hard_edge_specks,
    test_hard_edge_chamfer,
    test_hard_edge_round,
    test_hard_edge_again,
    test_hard_edge_width,
    test_hard_edge_symmetry,
    test_hard_edge_valley,
    test_hard_edge_refuses,
    test_hard_edge_last_two,
    test_hard_edge_corners,
    test_hard_edge_ball_corner,
    test_hard_edge_step,
    test_hard_edge_counts,
    test_bulge_long,
    test_bulge_one,
    test_bulge_again,
    test_bulge_edges,
    test_bulge_bevel,
    test_outline,
    test_bulge_neighbour,
    test_clear_face_set,
])
