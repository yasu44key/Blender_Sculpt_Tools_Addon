"""Functional tests for modules/bezier_draw. Run through tests/run_tests.sh."""

import math
import os
import sys

import bpy
from mathutils import Vector

sys.path.insert(0, os.path.dirname(__file__))
from _testlib import check, prefs, run, submodule  # noqa: E402


# ---------------------------------------------------------------- helpers

def make_curve(coords, name="TestCurve", cyclic=False, handle='AUTO', extra=None):
    data = bpy.data.curves.new(name, 'CURVE')
    data.dimensions = '3D'
    for cs in [coords] + list(extra or []):
        sp = data.splines.new('BEZIER')
        sp.bezier_points.add(len(cs) - 1)
        sp.use_cyclic_u = cyclic
        for bp, co in zip(sp.bezier_points, cs):
            bp.handle_left_type = bp.handle_right_type = handle
            bp.co = co
            bp.handle_left = Vector(co) + Vector((-0.1, 0, 0))
            bp.handle_right = Vector(co) + Vector((0.1, 0, 0))
    obj = bpy.data.objects.new(name, data)
    bpy.context.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    return obj


def line(n, y=0.0, length=10.0):
    return [(length * i / (n - 1), y, 0.0) for i in range(n)]


def select_points(obj, spline_idx, indices):
    for si, sp in enumerate(obj.data.splines):
        for i, p in enumerate(sp.bezier_points):
            s = si == spline_idx and i in indices
            p.select_control_point = p.select_left_handle = p.select_right_handle = s


def coords(obj, si=0):
    return [p.co.copy() for p in obj.data.splines[si].bezier_points]


def min_pair_dist(cs):
    return min((a - b).length for i, a in enumerate(cs) for b in cs[i + 1:])


# ---------------------------------------------------------------- tests

def test_module_toggle():
    p = prefs()
    check("module registered by default", hasattr(bpy.types, "CURVE_OT_sts_spiral"))
    p.use_bezier_draw = False
    check("toggle off unregisters operators", not hasattr(bpy.types, "CURVE_OT_sts_spiral"))
    check("toggle off unregisters panels", not hasattr(bpy.types, "VIEW3D_PT_sts_bezier_draw"))
    check("toggle off removes scene property", not hasattr(bpy.types.Scene, "sts_bezier_draw"))
    p.use_bezier_draw = True
    check("toggle on registers again", hasattr(bpy.types, "CURVE_OT_sts_spiral"))


def test_draw_start_finish():
    ds = bpy.context.scene.sts_bezier_draw
    ds.bevel_depth = 0.25
    ds.mirror_x = True
    bpy.ops.curve.sts_draw_start()
    obj = bpy.context.object
    check("start: in curve edit mode", bpy.context.mode == 'EDIT_CURVE', bpy.context.mode)
    check("start: empty curve", len(obj.data.splines) == 0)
    check("start: thickness applied", abs(obj.data.bevel_depth - 0.25) < 1e-6)
    mod = obj.modifiers.get("STS Mirror")
    check("start: mirror modifier X", mod is not None and tuple(mod.use_axis) == (True, False, False))
    name = obj.name
    bpy.ops.curve.sts_draw_finish()
    check("finish: object mode", bpy.context.mode == 'OBJECT')
    check("finish: empty curve removed", name not in bpy.data.objects)


def test_finish_keeps_drawn_curve():
    bpy.ops.curve.sts_draw_start()
    obj = bpy.context.object
    sp = obj.data.splines.new('BEZIER')  # stands in for a drawn stroke
    sp.bezier_points.add(2)
    name = obj.name
    bpy.ops.curve.sts_draw_finish()
    check("finish: drawn curve kept", name in bpy.data.objects)
    check("finish: no duplicate objects", len(bpy.data.objects) == 1, str(len(bpy.data.objects)))


def test_spiral_flat_curve_object_mode():
    obj = make_curve(line(10), handle='FREE')
    r = bpy.ops.curve.sts_spiral(turns=0.75, r_min=1.0, r_max=1.0)  # 1.0 would put both ends together
    cs = coords(obj)
    check("spiral object mode runs", r == {'FINISHED'})
    check("spiral: flat curve does not collapse", min_pair_dist(cs) > 1e-3, f"{min_pair_dist(cs):.5f}")
    p = obj.data.splines[0].bezier_points[3]
    check("spiral: handles travel with points",
          abs((p.handle_right - p.co).length - 0.1) < 1e-4, f"{(p.handle_right - p.co).length:.4f}")
    center = Vector((5.0, 0.0))  # centroid of line(10)
    check("spiral: points on radius 1", all(abs((c.xy - center).length - 1.0) < 1e-4 for c in cs))


def test_spiral_edit_selected_only():
    obj = make_curve(line(10))
    before = coords(obj)
    bpy.ops.object.mode_set(mode='EDIT')
    select_points(obj, 0, {3, 4, 5, 6})
    bpy.ops.curve.sts_spiral(turns=1.0, r_min=1.0, r_max=1.0)
    bpy.ops.object.mode_set(mode='OBJECT')
    after = coords(obj)
    unchanged = all((before[i] - after[i]).length < 1e-6 for i in (0, 1, 2, 7, 8, 9))
    changed = any((before[i] - after[i]).length > 1e-3 for i in (3, 4, 5, 6))
    check("spiral edit: unselected points untouched", unchanged)
    check("spiral edit: selected points moved", changed)


def test_effect_without_selection_cancels():
    obj = make_curve(line(5))
    bpy.ops.object.mode_set(mode='EDIT')
    select_points(obj, 0, set())
    r = bpy.ops.curve.sts_radius_profile()
    check("edit mode, nothing selected -> CANCELLED", r == {'CANCELLED'}, str(r))


def test_radius_profile_and_twist():
    obj = make_curve(line(5))
    bpy.ops.curve.sts_radius_profile(mode='LINEAR', min_value=0.5, max_value=2.0)
    radii = [p.radius for p in obj.data.splines[0].bezier_points]
    check("radius profile linear ends", abs(radii[0] - 0.5) < 1e-6 and abs(radii[-1] - 2.0) < 1e-6,
          str(radii))
    bpy.ops.curve.sts_tilt_step(base_angle=0.0, angle_step=0.1)
    tilts = [p.tilt for p in obj.data.splines[0].bezier_points]
    check("twist steps", all(abs(t - 0.1 * i) < 1e-5 for i, t in enumerate(tilts)), str(tilts))


def test_smooth_handles_vector():
    obj = make_curve(line(5), handle='FREE')
    bpy.ops.curve.sts_smooth_handles(handle_mode='VECTOR')
    types = {p.handle_left_type for p in obj.data.splines[0].bezier_points}
    check("handles set to vector", types == {'VECTOR'}, str(types))


def test_decimate_selection_only_and_preserves_spline():
    obj = make_curve(line(50), extra=[line(50, y=2.0)], handle='FREE')
    obj.data.splines[1].use_cyclic_u = True
    bpy.ops.object.mode_set(mode='EDIT')
    select_points(obj, 0, set(range(10, 31)))
    r = bpy.ops.curve.sts_decimate(error=0.01)
    s0, s1 = obj.data.splines[0], obj.data.splines[1]
    check("decimate runs", r == {'FINISHED'}, str(r))
    check("decimate: selected run reduced to its ends", len(s0.bezier_points) == 31,
          str(len(s0.bezier_points)))
    check("decimate: other spline untouched", len(s1.bezier_points) == 50, str(len(s1.bezier_points)))
    check("decimate: cyclic kept", s1.use_cyclic_u)
    check("decimate: handle type kept", s1.bezier_points[5].handle_left_type == 'FREE')
    sel = [i for i, p in enumerate(s0.bezier_points) if p.select_control_point]
    check("decimate: remaining selection restored", sel == [10, 11], str(sel))

    select_points(obj, -1, set())
    bpy.ops.curve.sts_decimate(error=0.01)
    check("decimate without selection: whole curve",
          len(obj.data.splines[0].bezier_points) == 2, str(len(obj.data.splines[0].bezier_points)))
    check("decimate: still two splines", len(obj.data.splines) == 2)
    bpy.ops.object.mode_set(mode='OBJECT')


def test_rdp_long_stroke():
    cu = submodule("core.curve_utils")
    pts = [Vector((i * 0.001, math.sin(i * 0.01), 0)) for i in range(5000)]
    keep = cu.rdp_indices(pts, 0.0001)
    check("rdp handles 5000 points", keep[0] == 0 and keep[-1] == 4999 and len(keep) < 5000)


def test_subdivide_whole_curve():
    obj = make_curve(line(4))
    bpy.ops.object.mode_set(mode='EDIT')
    select_points(obj, 0, set())
    bpy.ops.curve.sts_subdivide(cuts=1)
    bpy.ops.object.mode_set(mode='OBJECT')
    check("subdivide whole curve 4 -> 7", len(obj.data.splines[0].bezier_points) == 7)


def test_points_to_metaballs():
    obj = make_curve(line(6))
    bpy.ops.curve.sts_points_to_metaballs('EXEC_DEFAULT')
    mb = bpy.context.object
    check("metaballs: one per point", mb.type == 'META' and len(mb.data.elements) == 6)

    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode='EDIT')
    select_points(obj, 0, {0, 1})
    bpy.ops.curve.sts_points_to_metaballs('EXEC_DEFAULT')
    mb2 = bpy.context.object
    check("metaballs from edit mode: selected only", len(mb2.data.elements) == 2)
    check("metaballs from edit mode: back in object mode", bpy.context.mode == 'OBJECT')


def test_generators():
    keep = make_curve(line(3), name="Spiral")   # must survive
    cases = [
        ("sts_spiral_add", {}, 1),
        ("sts_lissajous_add", {}, 1),
        ("sts_strand_add", {"mode": 'PLAIT', "strands": 3}, 3),
        ("sts_strand_add", {"mode": 'DIAMOND', "strands": 3}, 4),
        ("sts_strand_add", {"mode": 'WIRE', "strands": 2, "tilt_track": True}, 2),
        ("sts_knit_add", {}, 1),
        ("sts_crossnet_add", {"strands_a": 4, "strands_b": 6}, 10),
        ("sts_lissajous_add", {"bevel_depth": 0.1, "tilt_mode": 'PROGRESSIVE'}, 1),
    ]
    for op, kw, n_splines in cases:
        bpy.ops.object.select_all(action='DESELECT')
        r = getattr(bpy.ops.curve, op)(**kw)
        obj = bpy.context.object
        check(f"{op} {kw}", r == {'FINISHED'} and obj.type == 'CURVE'
              and len(obj.data.splines) == n_splines, f"{r} {len(obj.data.splines)}")
    check("existing object named Spiral kept", keep.name in bpy.data.objects)
    check("bevel option applied", abs(bpy.context.object.data.bevel_depth - 0.1) < 1e-6)

    bpy.ops.object.select_all(action='DESELECT')
    guide = make_curve([(0, 0, 0), (2, 0, 1), (4, 0, 0)], name="Guide")
    bpy.ops.curve.sts_strand_add(guide_name="Guide", steps=32, length=99.0)
    obj = bpy.context.object
    end = obj.data.splines[0].bezier_points[-1].co
    check("strand follows guide curve", (end - Vector((4, 0, 0))).length < 1.0, str(end))


def dist_to_line(p, pts):
    best = 1e9
    for a, b in zip(pts, pts[1:]):
        d = b - a
        u = max(0.0, min(1.0, (p - a).dot(d) / d.length_squared)) if d.length_squared else 0.0
        best = min(best, (p - a - d * u).length)
    return best


def upd():
    bpy.context.view_layer.update()


ARCH = [(0, 0, 0), (5, 0, 2), (10, 0, 0)]


def add_strand(guide="Guide", **kw):
    kw = {"steps": 48, "radius": 0.2, "turns": 1.0, **kw}
    bpy.ops.object.select_all(action='DESELECT')
    bpy.ops.curve.sts_strand_add(guide_name=guide, **kw)
    return bpy.context.object


def test_strand_guide_runs_once():
    """Thickness, extrude or a Mirror on the guide used to make strands run back to the start."""
    def bevel(o): o.data.bevel_depth = 0.1
    def extrude(o): o.data.extrude = 0.1
    def mirror(o): o.modifiers.new("m", 'MIRROR')
    ref = None
    for label, change in (("plain", None), ("bevel", bevel), ("extrude", extrude), ("mirror", mirror)):
        g = make_curve(ARCH, name="Guide_" + label)
        if change:
            change(g)
        upd()
        cs = coords(add_strand(g.name))
        xs = [c.x for c in cs]
        check(f"guide {label}: start to end once", all(b > a - 0.05 for a, b in zip(xs, xs[1:]))
              and xs[0] < 0.3 and xs[-1] > 9.7, str([round(x, 1) for x in xs]))
        ref = ref or cs
        check(f"guide {label}: same strand as plain guide",
              max((a - b).length for a, b in zip(ref, cs)) < 1e-3)
    g = make_curve(ARCH, name="Guide_cyc")
    obj = add_strand(g.name, cyclic=True)
    check("open guide: strands stay open", not any(s.use_cyclic_u for s in obj.data.splines))


def test_strand_guide_closed_and_multi():
    ring = [(3, 0, 0), (0, 3, 1), (-3, 0, 0), (0, -3, 1)]
    make_curve(ring, name="Guide", cyclic=True)
    for mode in ('WIRE', 'DIAMOND', 'PLAIT', 'WOVEN'):
        obj = add_strand(mode=mode, steps=256, turns=1.3)
        check(f"closed guide {mode}: strands closed", all(s.use_cyclic_u for s in obj.data.splines))
        for s in obj.data.splines:
            cs = [p.co.copy() for p in s.bezier_points]
            steps = [(b - a).length for a, b in zip(cs, cs[1:])]
            seam = (cs[0] - cs[-1]).length
            if seam > max(steps) * 1.1:
                check(f"closed guide {mode}: no jump at the seam", False, f"{seam} {max(steps)}")
                break
        else:
            check(f"closed guide {mode}: no jump at the seam", True)
    make_curve(line(4), name="Two", extra=[line(4, y=5.0)])
    obj = add_strand("Two")
    check("two splines in the guide: a set of strands on each", len(obj.data.splines) == 6)
    check("two splines: no strand jumps across", all(
        max(p.co.y for p in s.bezier_points) - min(p.co.y for p in s.bezier_points) < 0.5
        for s in obj.data.splines))


def test_guide_nurbs_matches_blender():
    """Our own NURBS evaluation (used for thick guides) = Blender's."""
    gd = submodule("modules.bezier_draw.guide")
    pts = [(0, 0, 0), (1, 2, 0), (3, 2, 1), (4, 0, 0), (6, -1, 0), (7, 1, 2), (8, 0, 0)]
    full = pts + [(8, -3, 0), (6, -4, 1), (4, -5, 0), (2, -4, 0), (0, -2, 0)]    # 12: fits cyclic + bezier
    for order in (3, 4):
        for cyc in (False, True):
            for end in (False, True):
                for bez, pts in ((False, full[:7]), (True, full[:7]), (True, full)):
                    d = bpy.data.curves.new("N", 'CURVE')
                    d.dimensions = '3D'
                    sp = d.splines.new('NURBS')
                    sp.points.add(len(pts) - 1)
                    for i, (p, c) in enumerate(zip(sp.points, pts)):
                        p.co = (*c, 2.0 if i == 2 else 1.0)
                    sp.order_u = order
                    sp.use_cyclic_u, sp.use_endpoint_u, sp.use_bezier_u = cyc, end, bez
                    o = bpy.data.objects.new("N", d)
                    bpy.context.collection.objects.link(o)
                    upd()
                    a = gd.center_lines(o, bpy.context.evaluated_depsgraph_get())[0][0]
                    b = gd.spline_points(sp)[0]
                    err = max(dist_to_line(p, b + b[:1] if cyc else b) for p in a)
                    err = max(err, max(dist_to_line(p, a + a[:1] if cyc else a) for p in b))
                    check(f"nurbs order {order} cyclic {cyc} endpoint {end} bezier {bez} points {len(pts)}", err < 0.05,
                          f"{err:.3f} {len(a)} {len(b)}")


def test_strand_follows_guide():
    g = make_curve(ARCH, name="Guide")
    obj = add_strand()
    st = obj.sts_bezier_draw
    check("parameters kept on the object", st.enabled and st.guide == g and st.steps == 48
          and abs(st.radius - 0.2) < 1e-6)
    before = coords(obj)

    g.location.z = 3.0
    upd()
    check("follows the guide object being moved",
          max((b + Vector((0, 0, 3)) - a).length for a, b in zip(coords(obj), before)) < 1e-3)

    for b in obj.data.splines[0].bezier_points:
        b.radius = 0.5
    obj.select_set(False)
    bpy.context.view_layer.objects.active = g
    bpy.ops.object.mode_set(mode='EDIT')
    g.data.splines[0].bezier_points[-1].co = (10, 6, 0)
    g.data.update_tag()
    upd()
    end = coords(obj)[-1]
    check("follows point edits while the guide is in Edit Mode",
          (end - Vector((10, 6, 3))).length < 0.3, str(end))
    bpy.ops.object.mode_set(mode='OBJECT')
    check("point radius survives following", abs(obj.data.splines[0].bezier_points[0].radius - 0.5) < 1e-6)

    obj.select_set(True)     # Tab with both selected edits both
    bpy.ops.object.mode_set(mode='EDIT')
    g.data.splines[0].bezier_points[-1].co = (10, -6, 0)
    g.data.update_tag()
    upd()
    bpy.ops.object.mode_set(mode='OBJECT')
    upd()
    end = coords(obj)[-1]
    check("both in Edit Mode: catches up on leaving it", (end - Vector((10, -6, 3))).length < 0.3, str(end))

    g.name = "Renamed"
    g.location.z = 0.0
    upd()
    check("follows after renaming the guide", abs(coords(obj)[-1].z) < 0.3)

    st.follow = False
    held = coords(obj)
    g.location.x = 50.0
    upd()
    check("Follow Guide off: stays", coords(obj) == held)
    st.follow = True
    check("Follow Guide on again: catches up", coords(obj)[0].x > 49)

    ev = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh()
    fresh = add_strand(g.name)
    fv = fresh.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh()
    check("updated strand = freshly made strand (handles too)", len(ev.vertices) == len(fv.vertices)
          and max((a.co - b.co).length for a, b in zip(ev.vertices, fv.vertices)) < 1e-3)


def test_strand_parameters_later():
    make_curve(ARCH, name="Guide")
    obj = add_strand()
    st = obj.sts_bezier_draw
    make_curve(line(3), name="Other")      # something else done since: F9 is gone
    st.strands, st.steps = 5, 20
    check("parameters change the strand later", len(obj.data.splines) == 5
          and len(obj.data.splines[0].bezier_points) == 20)
    check("guide dependency has no influence", [c.influence for c in obj.constraints] == [0.0])
    st.guide = None
    check("guide removed: dependency removed", not obj.constraints)
    zs = [c.z for c in coords(obj)]
    check("guide removed: straight", abs(max(zs) - min(zs) - st.length) < 1e-4)
    obj.location = (5, 5, 5)
    st.guide = bpy.data.objects["Guide"]
    upd()
    first = obj.matrix_world @ coords(obj)[0]
    check("guide set later: lies on the guide", first.length < 0.3, str(first))

    st.guide = obj
    check("a strand cannot follow itself", not submodule("modules.bezier_draw.strand").rebuild(
        obj, bpy.context.evaluated_depsgraph_get()))
    st.guide = bpy.data.objects["Guide"]
    held = coords(obj)
    bpy.data.objects.remove(bpy.data.objects["Other"])
    bpy.context.collection.objects.unlink(st.guide)
    st.radius = 0.4
    check("deleted guide: strand kept as it is", coords(obj) == held)

    bpy.context.view_layer.objects.active = obj
    r = bpy.ops.curve.sts_strand_release()
    check("Make Editable lets go", r == {'FINISHED'} and not st.enabled and st.guide is None
          and coords(obj) == held and not obj.constraints)


def test_strand_animated_guide_and_reload():
    g = make_curve(ARCH, name="Guide")
    obj = add_strand()
    g.location.z = 0.0
    g.keyframe_insert("location", frame=1)
    g.location.z = 8.0
    g.keyframe_insert("location", frame=20)
    bpy.context.scene.frame_set(20)
    ev = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    check("animated guide: strand follows on that frame (evaluated, as rendered)",
          ev.data.splines[0].bezier_points[0].co.z > 7.5)
    path = os.path.join(bpy.app.tempdir, "strand.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path)
    bpy.ops.wm.open_mainfile(filepath=path)
    g, obj = bpy.data.objects["Guide"], bpy.data.objects["Strand"]
    g.animation_data_clear()
    g.location.z = -4.0
    upd()
    check("still follows after saving and reopening", coords(obj)[0].z < -3.5, str(coords(obj)[0]))


def test_guide_radius_and_tilt():
    gd = submodule("modules.bezier_draw.guide")
    ends = [(0, 0, 0), (0, 0, 5), (0, 0, 10)]       # along Z

    def width(obj, i):       # distance of point i from the straight guide
        return coords(obj)[i].xy.length
    for label, thick in (("thin", 0.0), ("thick", 0.1)):
        g = make_curve(ends, name="Guide_" + label)
        g.data.bevel_depth = thick
        pts = g.data.splines[0].bezier_points
        obj = add_strand(g.name, mode='WIRE', steps=101)
        st = obj.sts_bezier_draw
        plain = coords(obj)
        pts[1].radius = 3.0
        g.data.update_tag()
        upd()
        w = [width(obj, i) for i in range(101)]
        check(f"{label} guide: radius widens around that point only", abs(w[50] - 0.6) < 1e-3
              and abs(w[0] - 0.2) < 1e-3 and abs(w[100] - 0.2) < 1e-3, f"{w[0]} {w[50]} {w[100]}")
        check(f"{label} guide: spreads smoothly to both sides", all(b >= a - 1e-6 for a, b in zip(w[:50], w[1:51]))
              and max(abs(w[i - 1] - 2 * w[i] + w[i + 1]) for i in range(1, 100)) < 0.003 and max(w) < 0.601)
        check(f"{label} guide: line thickness untouched", all(
            abs(p.radius - 1.0) < 1e-6 for p in obj.data.splines[0].bezier_points))
        st.guide_thickness, st.guide_spread = True, False
        r = [p.radius for p in obj.data.splines[0].bezier_points]
        check(f"{label} guide: thickness only", abs(r[50] - 3.0) < 1e-3 and abs(r[0] - 1.0) < 1e-3
              and abs(width(obj, 50) - 0.2) < 1e-3, f"{r[50]}")
        st.guide_thickness = False
        check(f"{label} guide: thickness off again", all(
            abs(p.radius - 1.0) < 1e-6 for p in obj.data.splines[0].bezier_points)
            and max((a - b).length for a, b in zip(coords(obj), plain)) < 1e-4)

    for p in pts:
        p.radius = 1.0
    pts[2].tilt = math.pi / 2
    g.data.update_tag()
    upd()
    now = coords(obj)
    turn = [a.xy.angle_signed(b.xy) for a, b in zip(plain, now)]
    check("tilt twists towards the tilted end", abs(turn[0]) < 1e-3
          and abs(abs(turn[100]) - math.pi / 2) < 1e-3 and 0.1 < abs(turn[75]) < 1.5, str(turn[::25]))
    # Same direction as Blender's own tilt: compare with a ribbon along the same line.
    rib = make_curve(ends, name="Ribbon")
    rib.data.extrude = 0.5
    upd()

    def edge():
        dg = bpy.context.evaluated_depsgraph_get()
        me = rib.evaluated_get(dg).to_mesh()
        top = max(v.co.z for v in me.vertices)
        return next(v.co.xy.copy() for v in me.vertices if v.co.z > top - 1e-4)
    e0 = edge()
    rib.data.splines[0].bezier_points[2].tilt = 0.5
    rib.data.update_tag()
    upd()
    check("tilt turns the same way as in Blender", e0.angle_signed(edge()) * turn[100] > 0)
    st.guide_twist = False
    check("twist off", max((a - b).length for a, b in zip(coords(obj), plain)) < 1e-4)

    # Every kind, a closed guide, NURBS and poly guides
    ring = make_curve([(3, 0, 0), (0, 3, 0), (-3, 0, 0), (0, -3, 0)], name="Ring", cyclic=True)
    for i, p in enumerate(ring.data.splines[0].bezier_points):
        p.radius, p.tilt = 1.0 + i, 0.4 * i
    upd()
    for op, kw in (("sts_knit_add", {"rows": 40}), ("sts_spiral_add", {"radius_start": 0.3, "radius_end": 0.3}),
                   ("sts_strand_add", {"mode": 'WOVEN', "strands": 6, "radius": 0.2})):
        getattr(bpy.ops.curve, op)(guide_name="Ring", guide_thickness=True, **kw)
        cs = coords(bpy.context.object)
        rs = [p.radius for p in bpy.context.object.data.splines[0].bezier_points]
        big = max((a - b).length for a, b in zip(cs, cs[1:]))
        check(f"{op} on a closed guide: no jump at the seam", (cs[0] - cs[-1]).length < big * 1.1
              and abs(rs[0] - rs[-1]) < 0.3 and max(rs) > 3.9, f"{(cs[0] - cs[-1]).length} {big} {rs[0]} {rs[-1]}")
    for kind in ('NURBS', 'POLY'):
        d = bpy.data.curves.new(kind, 'CURVE')
        d.dimensions = '3D'
        sp = d.splines.new(kind)
        sp.points.add(4)
        for i, p in enumerate(sp.points):
            p.co, p.radius = (i, 0, 0, 1), 1.0 + i
        if kind == 'NURBS':
            sp.use_endpoint_u = True
        o = bpy.data.objects.new(kind, d)
        bpy.context.collection.objects.link(o)
        upd()
        r = gd.center_lines(o, bpy.context.evaluated_depsgraph_get())[0].radii
        check(f"{kind} guide: radius read", abs(r[0] - 1) < 1e-3 and abs(r[-1] - 5) < 1e-3
              and all(b >= a for a, b in zip(r, r[1:])), str(r[:3]))


def test_old_files_ignore_guide_radius():
    """Curves made before 2.5.7 must keep their shape on a guide with varying radius."""
    bpy.ops.wm.open_mainfile(filepath=os.path.join(os.path.dirname(__file__), "data",
                                                   "strand_before_merge.blend"))
    obj, g = bpy.data.objects["BraidGuided"], bpy.data.objects["Guide"]
    saved = coords(obj)
    for p in g.data.splines[0].bezier_points:
        p.radius, p.tilt = 2.0, 1.0
    g.data.update_tag()
    upd()
    check("old file: guide radius and tilt stay unused", max(
        (a - b).length for a, b in zip(saved, coords(obj))) < 1e-3
        and not obj.sts_bezier_draw.guide_spread)
    bpy.ops.curve.sts_strand_add(guide_name="Guide")
    check("new curve in an old file uses them", bpy.context.object.sts_bezier_draw.guide_spread)


def test_old_braid_becomes_wire():
    """A file from before "Braid" was merged into Twisted Wire keeps its shapes."""
    bpy.ops.wm.open_mainfile(filepath=os.path.join(os.path.dirname(__file__), "data",
                                                   "strand_before_merge.blend"))
    strand = submodule("modules.bezier_draw.strand")
    for name, mode, turns in (("BraidGuided", 'WIRE', 4.5), ("BraidMax", 'WIRE', 1024.0),
                              ("WireHiddenFlatten", 'WIRE', 2.0), ("Diamond", 'DIAMOND', 0.5)):
        obj = bpy.data.objects[name]
        st = obj.sts_bezier_draw
        saved = [coords(obj, i) for i in range(len(obj.data.splines))]
        check(f"old file {name}: settings", st.mode == mode and abs(st.turns - turns) < 1e-4,
              f"{st.mode} {st.turns}")
        strand.rebuild(obj, bpy.context.evaluated_depsgraph_get())
        err = max((a - b).length for i, cs in enumerate(saved) for a, b in zip(cs, coords(obj, i)))
        check(f"old file {name}: same shape when rebuilt", err < 1e-3, f"{err}")
    st = bpy.data.objects["BraidGuided"].sts_bezier_draw
    strand.upgrade(st)
    check("upgraded only once", abs(st.turns - 4.5) < 1e-4)


def test_render_with_hidden_guide():
    """The usual setup: guide animated and hidden from render."""
    g = make_curve([(-4, 0, 0), (0, 0, 0), (4, 0, 0)], name="Guide")
    g.hide_render = True
    for frame, z in ((1, -2.0), (10, 2.0)):
        g.location.z = z
        g.keyframe_insert("location", frame=frame)
    bpy.context.scene.frame_set(1)
    add_strand(bevel_depth=0.2)
    sc = bpy.context.scene
    cam = bpy.data.objects.new("Cam", bpy.data.cameras.new("Cam"))
    cam.data.type, cam.data.ortho_scale = 'ORTHO', 8.0
    cam.location, cam.rotation_euler = (0, -10, 0), (math.pi / 2, 0, 0)
    sc.collection.objects.link(cam)
    sc.camera = cam
    sc.render.engine = 'BLENDER_WORKBENCH'
    sc.render.film_transparent = True
    sc.render.resolution_x = sc.render.resolution_y = 64
    sc.render.image_settings.file_format = 'PNG'
    sc.frame_start, sc.frame_end, sc.frame_step = 1, 10, 9
    sc.render.filepath = os.path.join(bpy.app.tempdir, "hidden_")
    bpy.ops.render.render(animation=True)
    rows = []
    for frame in (1, 10):
        img = bpy.data.images.load(f"{sc.render.filepath}{frame:04d}.png")
        px = img.pixels[:]
        ys = [i // 64 for i in range(64 * 64) if px[i * 4 + 3] > 0.5]
        rows.append(sum(ys) / len(ys) if ys else -1)
    check("render: strand is on the animated, render-hidden guide", abs(rows[0] - 16) < 3
          and abs(rows[1] - 48) < 3, str(rows))


def test_big_curves_are_fast():
    import time
    g = make_curve(ARCH, name="Guide")
    bpy.ops.curve.sts_knit_add(guide_name="Guide", stitches=24, rows=80)
    t = time.time()
    g.location.z = 1.0
    upd()
    check("23,000 points follow within 2 s", time.time() - t < 2.0, f"{time.time() - t:.2f}")
    p = bpy.context.object.data.splines[0].bezier_points[500]
    check("handles belong to the moved points", (p.handle_left - p.co).length < 0.1
          and p.handle_left_type == 'AUTO', f"{p.handle_left} {p.co}")


def test_spiral_follows_guide():
    g = make_curve(ARCH, name="Guide")
    g.data.bevel_depth = 0.1
    upd()
    r = bpy.ops.curve.sts_spiral_add(guide_name="Guide", radius_start=0.2, radius_end=1.0, turns=5.0)
    obj = bpy.context.object
    st = obj.sts_bezier_draw
    axis = submodule("modules.bezier_draw.guide").center_lines(
        g, bpy.context.evaluated_depsgraph_get())[0][0]
    cs = coords(obj)
    check("spiral on a guide: radius goes from start to end", r == {'FINISHED'}
          and abs((cs[0] - axis[0]).length - 0.2) < 1e-3 and abs((cs[-1] - axis[-1]).length - 1.0) < 1e-3)
    g.location.z = 3.0
    upd()
    check("spiral follows the guide",
          max((b + Vector((0, 0, 3)) - a).length for a, b in zip(coords(obj), cs)) < 1e-3)
    st.spiral.radius_end = 0.2
    check("spiral: parameters adjustable later", abs((coords(obj)[-1] - axis[-1]
                                                      - Vector((0, 0, 3))).length - 0.2) < 1e-3)
    st.guide = None
    st.spiral.height = 7.0
    check("spiral without guide: spring", abs(coords(obj)[-1].z - 7.0) < 1e-4)
    make_curve([(3, 0, 0), (0, 3, 0), (-3, 0, 0), (0, -3, 0)], name="Ring", cyclic=True)
    st.guide = bpy.data.objects["Ring"]
    check("closed guide, equal radii: closed spiral", obj.data.splines[0].use_cyclic_u)
    st.spiral.radius_end = 0.5
    check("closed guide, different radii: open spiral", not obj.data.splines[0].use_cyclic_u)


def sampled(obj, per=8):
    gd = submodule("modules.bezier_draw.guide")
    for s in obj.data.splines:
        s.resolution_u = per
    lines = gd.center_lines(obj, bpy.context.evaluated_depsgraph_get())
    return [ln.points for ln in lines]


def test_flat_braid_and_woven_tube():
    for n in (3, 4, 5):
        obj = add_strand("", mode='PLAIT', strands=n, steps=128, length=4.0)
        cs = [coords(obj, i) for i in range(n)]
        gap = min((a - b).length for i in range(n) for j in range(i) for a, b in zip(cs[i], cs[j]))
        check(f"flat braid {n}: strands never meet", gap > 0.05, f"{gap}")
        ups = []       # who is in front where strand 0 passes the others
        for s in range(127):
            for j in range(1, n):
                d0, d1 = cs[0][s].x - cs[j][s].x, cs[0][s + 1].x - cs[j][s + 1].x
                if d0 * d1 < 0:
                    ups.append(cs[0][s].y > cs[j][s].y)
        check(f"flat braid {n}: over and under in turn", len(ups) > 2
              and all(a != b for a, b in zip(ups, ups[1:])), str(ups))
    obj = add_strand("", mode='WOVEN', strands=8, steps=257, turns=0.5, radius=0.5, weave=0.05)
    cs = [coords(obj, i) for i in range(8)]
    ups = []
    for s in range(1, 256):
        for j in range(4, 8):
            a, b = cs[0][s], cs[j][s]
            if a.xy.angle(b.xy) < 0.01:
                ups.append(a.xy.length - b.xy.length)
    check("woven tube: over and under in turn", len(ups) > 5
          and all(a * b < 0 for a, b in zip(ups, ups[1:])) and min(map(abs, ups)) > 0.08, str(ups))


def test_knit_tube():
    from mathutils.kdtree import KDTree
    r = bpy.ops.curve.sts_knit_add(stitches=8, rows=6, radius=0.5, length=1.8, loop_depth=0.06)
    obj = bpy.context.object
    st = obj.sts_bezier_draw
    check("knit: one yarn", r == {'FINISHED'} and len(obj.data.splines) == 1
          and len(obj.data.splines[0].bezier_points) == 8 * 6 * 12)
    zs = [c.z for c in coords(obj)]
    check("knit: keeps the length", max(zs) - min(zs) < 1.8 + 1e-4 and max(zs) - min(zs) > 1.5)
    pts = sampled(obj)[0]
    per = 12 * 8                     # samples per stitch
    kd = KDTree(len(pts))
    for i, c in enumerate(pts):
        kd.insert(c, i)
    kd.balance()
    near = min(d for i, c in enumerate(pts) for _co, j, d in kd.find_range(c, 0.08) or [(0, 0, 9)]
               if abs(i - j) > per // 3) if any(
        abs(i - j) > per // 3 for i, c in enumerate(pts) for _co, j, _d in kd.find_range(c, 0.08)) else 0.08
    check("knit: the yarn does not touch itself", near > 0.04, f"{near}")

    # Unrolled, one loop against the row above: over, under, under, over.
    def flat(i):
        c = pts[i]
        return math.atan2(c.y, c.x) * 0.5, c.z, c.xy.length
    mid = 8 * 3 * per
    low = [flat(i) for i in range(mid + per, mid + 2 * per + 1)]
    up = [flat(i) for i in range(mid + 9 * per - per // 4, mid + 10 * per + per // 4)]
    signs = []
    for (ax, ay, ar), (bx, by, _b) in zip(low, low[1:]):
        for (cx, cy, cr), (dx, dy, _d) in zip(up, up[1:]):
            den = (bx - ax) * (dy - cy) - (by - ay) * (dx - cx)
            if abs(den) < 1e-15:
                continue
            t = ((cx - ax) * (dy - cy) - (cy - ay) * (dx - cx)) / den
            u = ((cx - ax) * (by - ay) - (cy - ay) * (bx - ax)) / den
            if 0 <= t < 1 and 0 <= u < 1:
                signs.append(ar > cr)
    check("knit: loops are really interlocked", len(signs) == 4 and signs[0] == signs[3]
          and signs[1] == signs[2] and signs[0] != signs[1], str(signs))

    g = make_curve([(3, 0, 0), (0, 3, 1), (-3, 0, 0), (0, -3, 1)], name="Ring", cyclic=True)
    upd()
    st.guide = g
    st.knit.rows = 40
    cs = coords(obj)
    big = max((a - b).length for a, b in zip(cs, cs[1:]))
    check("knit on a closed guide: closed without a jump", obj.data.splines[0].use_cyclic_u
          and (cs[0] - cs[-1]).length < big * 1.1, f"{(cs[0] - cs[-1]).length} {big}")
    g.location.z = 5.0
    upd()
    check("knit follows the guide", min(c.z for c in coords(obj)) > 4.0)


def test_connect_g1():
    a = make_curve([(0, 0, 0), (1, 0, 0), (2, 1, 0)], name="A", handle='FREE')
    pa = a.data.splines[0].bezier_points[-1]
    pa.handle_left, pa.handle_right = Vector((1.7, 0.6, 0)), Vector((2.3, 1.4, 0))   # outward along (1, 1.33)
    # B is moved and turned; its start is the end closest to A's end (its other end is far away)
    b = make_curve([(0, 0, 0), (0, -2, 0), (0, -4, 0)], name="B", handle='FREE')
    b.location = (2.2, 1.3, 0.0)
    b.rotation_euler = (0.0, 0.0, 0.6)
    bpy.context.view_layer.update()
    for o in bpy.context.selected_objects:
        o.select_set(False)
    a.select_set(True)
    b.select_set(True)
    bpy.context.view_layer.objects.active = a
    r = bpy.ops.curve.sts_connect_g1()
    check("G1: finished", r == {'FINISHED'}, str(r))
    bpy.context.view_layer.update()
    wa = a.matrix_world @ pa.co
    pb = b.data.splines[0].bezier_points[0]
    wb = b.matrix_world @ pb.co
    check("G1: the other curve's nearest end sits on the active end (world space)", (wa - wb).length < 1e-5,
          f"{wa} {wb}")
    out_a = ((a.matrix_world @ pa.handle_right) - wa).normalized()
    out_b = ((b.matrix_world @ pb.handle_left) - wb).normalized()
    in_b = ((b.matrix_world @ pb.handle_right) - wb).normalized()
    check("G1: handles line up (tangent continuity)", out_a.dot(out_b) < -0.9999 and out_a.dot(in_b) > 0.9999,
          f"{out_a.dot(out_b)} {out_a.dot(in_b)}")
    check("G1: the far end did not move", (b.data.splines[0].bezier_points[-1].co - Vector((0, -4, 0))).length < 1e-6)
    b.select_set(False)
    check("G1: only one curve -> CANCELLED", bpy.ops.curve.sts_connect_g1() == {'CANCELLED'})


run([
    test_module_toggle,
    test_draw_start_finish,
    test_finish_keeps_drawn_curve,
    test_spiral_flat_curve_object_mode,
    test_spiral_edit_selected_only,
    test_effect_without_selection_cancels,
    test_radius_profile_and_twist,
    test_smooth_handles_vector,
    test_decimate_selection_only_and_preserves_spline,
    test_rdp_long_stroke,
    test_subdivide_whole_curve,
    test_points_to_metaballs,
    test_generators,
    test_strand_guide_runs_once,
    test_strand_guide_closed_and_multi,
    test_guide_nurbs_matches_blender,
    test_strand_follows_guide,
    test_strand_parameters_later,
    test_strand_animated_guide_and_reload,
    test_guide_radius_and_tilt,
    test_old_files_ignore_guide_radius,
    test_old_braid_becomes_wire,
    test_render_with_hidden_guide,
    test_big_curves_are_fast,
    test_spiral_follows_guide,
    test_flat_braid_and_woven_tube,
    test_knit_tube,
    test_connect_g1,
])
