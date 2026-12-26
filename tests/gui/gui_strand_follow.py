"""GUI acceptance test: a Strand Curve follows its guide while it is dragged,
and through undo / redo (event simulation).

Run: TESTS=gui_strand_follow.py bash tests/run_gui_tests.sh
"""
import os
import traceback

import bpy
from mathutils import Quaternion

OUT = os.environ["STS_GUI_OUT"]
log = []
state = {}


def check(name, cond, detail=""):
    log.append(("PASS " if cond else "FAIL ") + name + (f"  -- {detail}" if detail and not cond else ""))


def war():
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    return win, area, next(r for r in area.regions if r.type == 'WINDOW')


def ev(t, v, dx=0, ctrl=False, shift=False, alt=False):
    win, _a, r = war()
    win.event_simulate(type=t, value=v, x=r.x + r.width // 3 + dx, y=r.y + r.height // 2,
                       ctrl=ctrl, shift=shift, alt=alt)


def key(k, **mods):
    ev(k, 'PRESS', **mods)
    ev(k, 'RELEASE', **mods)


def gap():
    """Distance between the strand's end and the guide's end (world space)."""
    g, s = bpy.data.objects["Guide"], bpy.data.objects["Strand"]
    return (g.matrix_world @ g.data.splines[0].bezier_points[-1].co
            - s.data.splines[0].bezier_points[-1].co).length


def guide_x():
    g = bpy.data.objects["Guide"]
    return (g.matrix_world @ g.data.splines[0].bezier_points[-1].co).x


def s_setup():
    for o in list(bpy.data.objects):
        bpy.data.objects.remove(o)
    win, area, region = war()
    rv3d = region.data
    rv3d.view_perspective = 'ORTHO'
    rv3d.view_rotation = Quaternion((1, 0, 0, 0))
    rv3d.view_location = (0, 0, 0)
    rv3d.view_distance = 15.0
    d = bpy.data.curves.new("Guide", 'CURVE')
    d.dimensions = '3D'
    d.bevel_depth = 0.05
    sp = d.splines.new('BEZIER')
    sp.bezier_points.add(2)
    for p, co in zip(sp.bezier_points, [(-4, 0, 0), (0, 2, 0), (3, 0, 0)]):
        p.co = co
        p.handle_left_type = p.handle_right_type = 'AUTO'
    g = bpy.data.objects.new("Guide", d)
    bpy.context.scene.collection.objects.link(g)
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.curve.sts_strand_add('EXEC_DEFAULT', guide_name="Guide", radius=0.2, steps=64)
        bpy.ops.object.select_all(action='DESELECT')
        g.select_set(True)
        bpy.context.view_layer.objects.active = g
        bpy.ops.ed.undo_push(message="setup")
    ev('MOUSEMOVE', 'NOTHING')


def s_grab():
    state["x0"] = guide_x()
    key('G')


def s_drag():
    for i in range(1, 11):
        ev('MOUSEMOVE', 'NOTHING', dx=i * 15)


def s_during():
    check("guide really moves", guide_x() > state["x0"] + 0.5, str(guide_x()))
    check("strand follows during the drag", gap() < 0.3, str(gap()))
    ev('LEFTMOUSE', 'PRESS', dx=150)
    ev('LEFTMOUSE', 'RELEASE', dx=150)


def s_undo():
    state["x1"] = guide_x()
    check("strand on the guide after the drag", gap() < 0.3, str(gap()))
    key('Z', ctrl=True)


def s_after_undo():
    check("undo: guide back", abs(guide_x() - state["x0"]) < 1e-3, str(guide_x()))
    check("undo: strand back with it", gap() < 0.3, str(gap()))
    key('Z', ctrl=True, shift=True)


def s_after_redo():
    check("redo: both forward", abs(guide_x() - state["x1"]) < 1e-3 and gap() < 0.3, f"{guide_x()} {gap()}")
    key('TAB')


def s_edit_grab():
    check("guide in Edit Mode", bpy.context.mode == 'EDIT_CURVE', bpy.context.mode)
    key('A')
    key('G')
    for i in range(1, 11):
        ev('MOUSEMOVE', 'NOTHING', dx=-i * 15)


def s_edit_during():
    check("points really move", guide_x() < state["x1"] - 0.5, str(guide_x()))
    check("strand follows points dragged in Edit Mode", gap() < 0.3, str(gap()))
    ev('LEFTMOUSE', 'PRESS', dx=-150)
    ev('LEFTMOUSE', 'RELEASE', dx=-150)


def s_edit_undo():
    key('Z', ctrl=True)


def s_edit_after_undo():
    check("undo in Edit Mode: both back", abs(guide_x() - state["x1"]) < 1e-3 and gap() < 0.3,
          f"{guide_x()} {state['x1']} {gap()}")


def widths():
    """Distance of each strand point from the guide's nearest sample."""
    g, s = bpy.data.objects["Guide"], bpy.data.objects["Strand"]
    ev_g = g.data.splines[0].bezier_points
    pts = [p.co for p in s.data.splines[0].bezier_points]
    ends = [g.matrix_world @ p.co for p in ev_g]
    return [min((c - e).length for c in pts) for e in ends]


def s_radius():
    g = bpy.data.objects["Guide"]
    for i, p in enumerate(g.data.splines[0].bezier_points):
        p.select_control_point = p.select_left_handle = p.select_right_handle = i == 1
    ts = bpy.context.scene.tool_settings
    ts.use_proportional_edit = True
    ts.proportional_size = 8.0
    state["w0"] = widths()
    ev('MOUSEMOVE', 'NOTHING', dx=60)
    ev('S', 'PRESS', dx=60, alt=True)
    ev('S', 'RELEASE', dx=60, alt=True)


def typed(text):
    win, _a, r = war()
    for ch, name in zip(text, [{'2': 'TWO', '9': 'NINE', '0': 'ZERO'}[c] for c in text]):
        for value in ('PRESS', 'RELEASE'):
            kw = {"unicode": ch} if value == 'PRESS' else {}
            win.event_simulate(type=name, value=value, x=r.x + r.width // 3, y=r.y + r.height // 2, **kw)


def s_radius_type():
    typed("2")


def s_radius_check():
    r = [p.radius for p in bpy.data.objects["Guide"].data.splines[0].bezier_points]
    w = widths()
    check("Alt+S 2 doubles the radius of the selected guide point", abs(r[1] - 2.0) < 1e-3, str(r))
    check("proportional editing gives the other points a part of it",
          all(1.05 < x < 1.95 for x in (r[0], r[2])), str(r))
    check("the strand widens before the operation is confirmed", w[1] > state["w0"][1] * 1.7,
          f"{state['w0']} {w}")
    key('RET')


def s_twist():
    state["p0"] = [p.co.copy() for p in bpy.data.objects["Strand"].data.splines[0].bezier_points]
    key('T', ctrl=True)


def s_twist_type():
    typed("90")


def s_twist_check():
    t = [p.tilt for p in bpy.data.objects["Guide"].data.splines[0].bezier_points]
    now = [p.co for p in bpy.data.objects["Strand"].data.splines[0].bezier_points]
    check("Ctrl+T 90 tilts the guide point", abs(abs(t[1]) - 1.5708) < 1e-3, str(t))
    check("the strand twists with it", max((a - b).length for a, b in zip(state["p0"], now)) > 0.1)
    key('RET')


steps = [s_setup, s_grab, s_drag, s_during, s_undo, s_after_undo, s_after_redo,
         s_edit_grab, s_edit_during, s_edit_undo, s_edit_after_undo,
         s_radius, s_radius_type, s_radius_check, s_twist, s_twist_type, s_twist_check]


def tick():
    try:
        if steps:
            steps.pop(0)()
            return 0.6
        with open(OUT, "w", encoding="utf-8") as f:
            f.write("\n".join(log) + "\n")
            f.write(f"RESULT {sum(l.startswith('PASS') for l in log)}/{len(log)} passed\n")
    except Exception:
        with open(OUT, "w", encoding="utf-8") as f:
            f.write("\n".join(log) + "\nEXCEPTION\n" + traceback.format_exc())
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(tick, first_interval=2.0)
