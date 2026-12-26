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


def ev(t, v, dx=0, ctrl=False, shift=False):
    win, _a, r = war()
    win.event_simulate(type=t, value=v, x=r.x + r.width // 3 + dx, y=r.y + r.height // 2,
                       ctrl=ctrl, shift=shift)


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


steps = [s_setup, s_grab, s_drag, s_during, s_undo, s_after_undo, s_after_redo,
         s_edit_grab, s_edit_during, s_edit_undo, s_edit_after_undo]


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
