"""Tests for Face Sets to Polygons (modules/face_set_tools: quad_fill, polygons,
polygon_ops). Run through tests/run_tests.sh."""

import collections
import itertools
import math
import os
import random
import sys

import bpy
import numpy as np
from mathutils import Matrix, Vector

sys.path.insert(0, os.path.dirname(__file__))
from _testlib import check, run, submodule  # noqa: E402

FS = ".sculpt_face_set"


def poly():
    return submodule("modules.face_set_tools.polygons")


def fill():
    return submodule("modules.face_set_tools.quad_fill")


def wrong(faces, loop, n):
    """What is wrong with these faces as a filling of a loop of n edges, or None."""
    edges = collections.Counter((f[i - 1], f[i]) for f in faces for i in range(len(f)))
    if max(edges.values()) > 1:
        return "an edge is used twice"
    rim = {(a, b) for a, b in edges if (b, a) not in edges}
    if len(loop) != n or rim != {(loop[i - 1], loop[i]) for i in range(n)}:
        return "outline"
    if len({v for f in faces for v in f}) - (len(edges) + n) // 2 + len(faces) != 1:
        return "a hole or loose parts"
    if any(len(f) not in (3, 4) or len(set(f)) != len(f) for f in faces):
        return "not a quad or triangle"
    if sum(len(f) == 3 for f in faces) != n % 2:
        return "triangles"
    return None


def sphere(levels=5):
    bpy.ops.mesh.primitive_cube_add(size=2)
    obj = bpy.context.object
    obj.modifiers.new("s", 'SUBSURF').levels = levels
    bpy.ops.object.modifier_apply(modifier="s")
    for v in obj.data.vertices:
        v.co = v.co.normalized()
    return obj


def plane(n=40):
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=n, y_subdivisions=n, size=2)
    return bpy.context.object


def paint(obj, number):
    attr = obj.data.attributes.get(FS) or obj.data.attributes.new(FS, 'INT', 'FACE')
    attr.data.foreach_set("value", [number(p.center) for p in obj.data.polygons])
    obj.data.update()


def cells(seed, k, gap=0.0):
    """Paint a sphere with k random cells, with unpainted lines between them."""
    rnd = random.Random(seed)
    seeds = [Vector([rnd.uniform(-1, 1) for _ in range(3)]).normalized() for _ in range(k)]

    def number(c):
        d = sorted(((c.normalized() - s).length, i) for i, s in enumerate(seeds))
        return 1 if d[1][0] - d[0][0] < gap else d[0][1] + 2
    return number


def build(obj, numbers=None, size=0.0, join=0.5):
    source = poly().Source(obj.data, obj.matrix_world)
    result, problems = poly().Result(), {}
    for n in numbers or [int(i) for i in np.unique(source.numbers) if i > 1]:
        size = size or poly().reference(source, n) / 6
        try:
            poly().add(source, result, n, size, join)
        except poly().PolygonError as ex:
            problems[n] = str(ex)
    return result, problems


def state(result):
    edges = collections.Counter((f[i - 1], f[i]) for f in result.faces for i in range(len(f)))
    co, up = np.array(result.co), np.array(result.normals)
    folded = 0
    for f in result.faces:
        p = co[list(f)]
        folded += float(sum(np.cross(p[i - 1] - p[0], p[i] - p[0]) for i in range(2, len(f))) @ up[list(f)].mean(0)) <= 0
    return {"open": sum((b, a) not in edges for a, b in edges), "twice": sum(n > 1 for n in edges.values()),
            "folded": folded, "triangles": sum(len(f) == 3 for f in result.faces), "faces": len(result.faces)}


# ---------------------------------------------------------------- counts

def test_fill_four_sides():
    bad, refused = {}, []
    for c in itertools.product(range(1, 9), repeat=4):
        made = fill().fill4(c)
        if made is None:
            refused.append(c)
        else:
            problem = wrong(*made, sum(c))
            if problem:
                bad[c] = problem
    check("4 sides, all counts 1-8: quads, one triangle only for an odd total", not bad, str(list(bad.items())[:3]))
    check("4 sides: refused only for extreme differences", all(min(c) == 1 and max(c) > 3 for c in refused), str(refused[:5]))


def test_fill_rules():
    def inside(c):
        faces, loop = fill().fill4(c)
        near = collections.defaultdict(set)
        for f in faces:
            for i in range(len(f)):
                near[f[i]].add(f[i - 1])
                near[f[i - 1]].add(f[i])
        return sorted(len(n) for v, n in near.items() if v not in loop and len(n) != 4)

    check("equal sides: a plain grid", inside((5, 3, 5, 3)) == [] and len(fill().fill4((5, 3, 5, 3))[0]) == 15)
    check("1 line to 3: one diamond", inside((4, 4, 6, 4)) == [3, 5], str(inside((4, 4, 6, 4))))
    check("2 lines to 4: symmetric", inside((3, 4, 5, 4)) == [3, 3, 5, 5], str(inside((3, 4, 5, 4))))
    check("3 lines to 5: one diamond on the middle line", inside((4, 5, 6, 5)) == [3, 5])
    check("excess on two neighbouring sides: strips turn", inside((6, 4, 4, 6)) == [3, 5], str(inside((6, 4, 4, 6))))


def test_fill_other_sides():
    rnd, bad = random.Random(1), {}
    for _ in range(3000):
        c = [rnd.randint(2, 9) for _ in range(rnd.choice((3, 5, 6, 7, 8)))]
        made = fill().fill(c)
        problem = made and wrong(*made, sum(c))
        if problem:
            bad[tuple(c)] = problem
    check("3 and 5-8 sides", not bad, str(list(bad.items())[:3]))
    check("ladder", all(wrong(*fill().ladder(n, s), n) is None for n in range(3, 12) for s in range(n)))


# ---------------------------------------------------------------- shapes

def test_plane():
    obj = plane()
    paint(obj, lambda c: 2 if c.y > 0.0 and c.x < 0.0 else 3 if c.y > 0.0 else 4 if c.y > -0.3 else 1)
    result, problems = build(obj, size=0.25)
    s = state(result)
    check("plane: made, no faults", not problems and not s["folded"] and not s["twice"], f"{problems} {s}")
    check("plane: quads only", s["triangles"] == 0, str(s))
    count = collections.Counter(result.numbers)
    check("long narrow area: many one way, few the other", count[4] == 8, str(count))
    corner = {tuple(np.round(p, 3)) for p in np.array(result.co)[:, :2]}
    check("corners stay exact", {(-1.0, 1.0), (1.0, 1.0), (-1.0, 0.0), (1.0, 0.0)} <= corner)
    big, _p = build(obj, size=50.0)
    # Area 4 has five points: the other two meet on its long side
    check("huge quads: as few polygons as possible", sorted(big.numbers) == [2, 3, 4, 4], str(big.numbers))


def test_watertight():
    faults = []
    for seed in range(24):
        rnd = random.Random(seed)
        obj = sphere(5 if seed % 6 == 0 else 4)
        paint(obj, cells(seed, rnd.randint(5, 26)))
        numbers = [int(i) for i in np.unique([d.value for d in obj.data.attributes[FS].data])]
        rnd.shuffle(numbers)
        result, problems = build(obj, numbers, size=rnd.choice((0.12, 0.2, 0.35, 0.6)))
        s = state(result)
        if problems or s["open"] or s["twice"] or s["folded"]:
            faults.append((seed, problems, s))
        bpy.data.objects.remove(obj)
    check("fully painted spheres: closed, nothing folded, any order", not faults, str(faults[:3]))


def test_on_surface():
    obj = sphere(5)
    paint(obj, cells(3, 8))
    result, _p = build(obj, size=0.25)
    r = np.linalg.norm(np.array(result.co), axis=1)
    check("the vertices lie on the painted surface", abs(r - 1.0).max() < 0.02, str((r.min(), r.max())))


def test_gap():
    obj = plane(80)
    paint(obj, lambda c: 1 if abs(c.x) < 0.04 else 2 if c.x < 0.0 else 3)
    joined, _p = build(obj, size=0.25, join=0.5)
    apart, _p = build(obj, size=0.25, join=0.0)

    def parts(result):
        return len(result.co)

    s = state(joined)
    check("narrow gap: joined along the whole side", parts(apart) - parts(joined) == 9 and not s["folded"]
          and not s["twice"], f"{parts(apart)} {parts(joined)} {s}")
    paint(obj, lambda c: 1 if abs(c.x) < 0.3 else 2 if c.x < 0.0 else 3)
    wide, _p = build(obj, size=0.25, join=0.5)
    check("wide gap: not joined", parts(wide) == parts(build(obj, size=0.25, join=0.0)[0]))


# The outline of a real case (a screenshot, in pixels) where a notch in the
# paint made the outline fold over
UPPER = [(118, 55), (290, 130), (425, 58), (560, 45), (600, 120), (630, 200), (690, 380), (710, 520), (717, 700),
         (705, 838), (282, 776), (200, 620), (186, 550), (225, 432), (228, 392), (155, 297), (52, 182)]
LOWER = [(282, 776), (705, 838), (700, 920), (680, 1012), (630, 1177), (565, 1322), (160, 1195), (155, 1045),
         (165, 985), (208, 910)]


def inside(x, y, points):
    result = False
    for (a, b), (c, d) in zip(points, points[1:] + points[:1]):
        if (b > y) != (d > y) and x < (c - a) * (y - b) / (d - b) + a:
            result = not result
    return result


def bent(result):
    """Corners of faces that turn the wrong way."""
    count = 0
    for f in result.faces:
        p = [Vector(result.co[v]) for v in f]
        count += sum((p[i - 1] - p[i - 2]).cross(p[i] - p[i - 1]).z <= 0.0 for i in range(len(p)))
    return count


def test_notch():
    obj = plane(200)
    faults, sizes = [], []
    for start, end, width in (((0, 0), (1, 0), 0), ((215, 400), (268, 325), 9), ((215, 405), (275, 425), 14),
                              ((210, 400), (285, 400), 28), ((215, 400), (330, 380), 11)):
        a, b = Vector(start), Vector(end)

        def number(c):
            q = Vector((c.x * 700 + 400, 700 - c.y * 700))
            t = min(max((q - a).dot(b - a) / (b - a).length_squared, 0.0), 1.0)
            if (a.lerp(b, t) - q).length < width * (1.15 - t):
                return 1
            return 2 if inside(*q, UPPER) else 3 if inside(*q, LOWER) else 1

        paint(obj, number)
        for divisions in (3, 5, 8):
            result, problems = build(obj, [3, 2], size=0.75 / divisions)
            s = state(result)
            if problems or bent(result) or s["twice"] or s["folded"]:
                faults.append((start, divisions, bent(result), problems, s))
            sizes.append(s["faces"])
    check("a notch in the paint does not fold the outline", not faults, str(faults[:3]))
    check("smaller quads: more of them", sizes[0] < sizes[1] < sizes[2], str(sizes[:3]))


def test_tail():
    obj = plane(80)
    paint(obj, lambda c: 2 if c.x < 0 and abs(c.y) < 0.6 or c.x < 0.5 and abs(c.y) < 0.03 else 1)
    result, problems = build(obj, size=0.3)
    s = state(result)
    check("a thin tail of paint is left out", not problems and not s["folded"] and not bent(result)
          and max(p[0] for p in result.co) < 0.1, f"{problems} {s}")


def test_two_sides_of_a_plate():
    bpy.ops.mesh.primitive_cube_add(size=2)
    obj = bpy.context.object
    obj.scale = (1.0, 1.0, 0.02)
    obj.modifiers.new("s", 'SUBSURF').subdivision_type = 'SIMPLE'
    obj.modifiers["s"].levels = 4
    bpy.ops.object.modifier_apply(modifier="s")
    bpy.context.view_layer.update()
    attr = obj.data.attributes.new(FS, 'INT', 'FACE')
    attr.data.foreach_set("value", [2 if p.normal.z > 0.9 else 3 if p.normal.z < -0.9 else 1 for p in obj.data.polygons])
    result, _p = build(obj, size=0.5)
    z = np.array(result.co)[:, 2]
    check("front and back of a thin plate are not joined",
          all(np.ptp(z[list(f)]) < 1e-5 for f in result.faces) and state(result)["open"] == 32, str(state(result)))


def test_refuses():
    obj = plane()
    paint(obj, lambda c: 2 if 0.3 < c.length < 0.8 else 1)
    _r, problems = build(obj, [2], size=0.2)
    check("a ring is refused", "ring" in problems.get(2, ""), str(problems))
    obj = sphere(3)
    paint(obj, lambda c: 2)
    _r, problems = build(obj, [2], size=0.2)
    check("a closed area is refused", 2 in problems, str(problems))


def test_specks():
    obj = plane()
    paint(obj, lambda c: 3 if (c - Vector((-0.525, 0.025, 0))).length < 0.06 else 2 if c.x < 0 else 3)
    result, problems = build(obj, size=0.25)
    s = state(result)
    check("a stray face of another face set does not matter", not problems and not s["triangles"]
          and s["open"] == 32, f"{problems} {s}")


# ---------------------------------------------------------------- operator

def test_operator():
    obj = plane()
    paint(obj, lambda c: 1 if c.y < 0 else 2 if c.x < 0 else 3)
    obj.matrix_world = Matrix.Translation((3, 0, 1)) @ Matrix.Rotation(math.radians(30), 4, 'X') @ Matrix.Scale(2, 4)
    bpy.context.view_layer.update()
    before = [tuple(v.co) for v in obj.data.vertices]
    bpy.ops.object.mode_set(mode='SCULPT')
    done = bpy.ops.sculpt.sts_face_set_polygons(picked="2", divisions=4)
    made = obj.get("sts_polygons")
    check("makes an object", done == {'FINISHED'} and made is not None and len(made.data.polygons) == 16,
          str(made and len(made.data.polygons)))
    check("stays in Sculpt Mode on the same object", bpy.context.mode == 'SCULPT' and bpy.context.active_object == obj)
    check("the sculpt is untouched", before == [tuple(v.co) for v in obj.data.vertices])
    inside = [obj.matrix_world.inverted() @ made.matrix_world @ v.co for v in made.data.vertices]
    check("in the right place", max(abs(p.z) for p in inside) < 1e-4 and min(p.x for p in inside) < -0.99)
    check("faces point outwards", all(p.normal.z > 0.9 for p in made.data.polygons))
    objects = len(bpy.data.objects)
    bpy.ops.sculpt.sts_face_set_polygons(picked="3", divisions=4)
    check("the next run goes on with it, same reference", len(bpy.data.objects) == objects
          and len(made.data.polygons) == 32 and len(made.data.vertices) == 45,
          f"{len(made.data.polygons)} {len(made.data.vertices)}")
    bpy.ops.sculpt.sts_face_set_polygons(picked="2")
    check("one that is there is taken away", len(made.data.polygons) == 16
          and {d.value for d in made.data.attributes["sts_face_set"].data} == {3})
    check("nothing picked: cancelled", bpy.ops.sculpt.sts_face_set_polygons() == {'CANCELLED'})
    bpy.ops.object.mode_set(mode='OBJECT')
    bpy.data.objects.remove(made)
    bpy.ops.object.mode_set(mode='SCULPT')
    bpy.ops.sculpt.sts_face_set_polygons(picked="2", divisions=4)
    made = obj.get("sts_polygons")
    check("a new object after the old one was deleted", made is not None and len(made.data.polygons) == 16)


def test_operator_mirrored():
    obj = plane()
    paint(obj, lambda c: 2 if c.x < 0 else 3)
    obj.scale = (-1, 1, 1)
    bpy.context.view_layer.update()
    bpy.ops.object.mode_set(mode='SCULPT')
    bpy.ops.sculpt.sts_face_set_polygons(picked="2 3", divisions=3)
    made = obj.get("sts_polygons")
    check("negative scale", made is not None and len(made.data.polygons) == 16 and len(made.data.vertices) == 25
          and all(p.normal.z > 0.9 for p in made.data.polygons), str(made and len(made.data.polygons)))


run([
    test_fill_four_sides,
    test_fill_rules,
    test_fill_other_sides,
    test_plane,
    test_watertight,
    test_on_surface,
    test_gap,
    test_notch,
    test_tail,
    test_two_sides_of_a_plate,
    test_refuses,
    test_specks,
    test_operator,
    test_operator_mirrored,
])
