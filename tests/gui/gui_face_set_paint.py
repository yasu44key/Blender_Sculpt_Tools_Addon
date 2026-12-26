"""GUI test with the real face-set brush: numbers grow with each stroke (what
"Last Two Only" relies on), and Clear / Smooth + Ctrl+Z keep the last stroke."""
import os
import traceback

import bpy
import mathutils

OUT = os.environ["STS_GUI_OUT"]
log = []
state = {}


def check(name, cond, detail=""):
    log.append(("PASS " if cond else "FAIL ") + name + (f"  -- {detail}" if detail and not cond else ""))


def war():
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    return win, area, next(r for r in area.regions if r.type == 'WINDOW')


def key(k, value='PRESS', dx=0, dy=0, **mods):
    win, _area, r = war()
    win.event_simulate(type=k, value=value, x=r.x + r.width // 2 + dx, y=r.y + r.height // 2 + dy, **mods)


def tap(k, dx=0, **mods):
    key('MOUSEMOVE', 'NOTHING', dx)
    key(k, 'PRESS', dx, **mods)
    key(k, 'RELEASE', dx, **mods)


def stroke(dx):
    key('MOUSEMOVE', 'NOTHING', dx, -40)
    key('LEFTMOUSE', 'PRESS', dx, -40)
    for dy in range(-30, 41, 10):
        key('MOUSEMOVE', 'NOTHING', dx, dy)
    key('LEFTMOUSE', 'RELEASE', dx, 40)


def paint():
    fs = bpy.context.object.data.attributes.get(".sculpt_face_set")
    count = {}
    for d in (fs.data if fs else ()):
        count[d.value] = count.get(d.value, 0) + 1
    return count


def shape():
    return round(sum(v.co.length for v in bpy.context.object.data.vertices), 2)


def s_setup():
    for o in list(bpy.data.objects):
        bpy.data.objects.remove(o)
    bpy.ops.mesh.primitive_cube_add(size=2)
    obj = bpy.context.object
    obj.modifiers.new("s", 'SUBSURF').levels = 5
    bpy.ops.object.modifier_apply(modifier="s")
    win, area, region = war()
    rv3d = region.data
    rv3d.view_perspective = 'ORTHO'
    rv3d.view_rotation = mathutils.Quaternion((1, 0, 0, 0))
    rv3d.view_location = (0, 0, 0)
    rv3d.view_distance = 4.0
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.ed.undo_push(message="setup")
        bpy.ops.object.mode_set(mode='SCULPT')
        bpy.ops.ed.undo_push(message="sculpt mode")
        r = bpy.ops.brush.asset_activate(
            asset_library_type='ESSENTIALS',
            relative_asset_identifier="brushes/essentials_brushes-mesh_sculpt.blend/Brush/Face Set Paint")
    check("face-set brush active", r == {'FINISHED'}, str(r))
    km = bpy.context.window_manager.keyconfigs.addon.keymaps.new(name="Sculpt", space_type='EMPTY')
    km.keymap_items.new("sculpt.sts_face_set_clear", 'F19', 'PRESS')
    km.keymap_items.new("sculpt.sts_face_set_smooth", 'F18', 'PRESS')


def s_paint_a():
    stroke(-90)


def s_paint_b():
    state["a"] = set(paint()) - {0, 1}
    stroke(90)


def s_painted():
    new = set(paint()) - {0, 1} - state["a"]
    check("each stroke is a new face set with a higher number",
          len(state["a"]) == 1 and len(new) == 1 and min(new) > max(state["a"]), f"{state['a']} {new}")
    state["b"] = new
    state["both"] = paint()
    tap('F19', 90)


def s_click():
    check("Clear waits for a click", paint() == state["both"])
    tap('LEFTMOUSE', 90)


def s_cleared():
    check("Clear removes the clicked face set only", set(paint()) - {0, 1} == state["a"], str(paint()))
    tap('LEFTMOUSE', 0)      # unpainted: nothing happens, goes on
    tap('LEFTMOUSE', -90)    # the next one, without pressing the button again


def s_cleared_both():
    check("a second click clears the next one", set(paint()) - {0, 1} == set(), str(paint()))
    tap('Z', ctrl=True)


def s_undone_one():
    check("Ctrl+Z while clearing brings back the last one", set(paint()) - {0, 1} == state["a"], str(paint()))
    tap('LEFTMOUSE', -90)


def s_cleared_again():
    check("still clearing after Ctrl+Z", set(paint()) - {0, 1} == set(), str(paint()))
    tap('ESC')
    tap('Z', ctrl=True)


def s_undo_rest():
    if paint() != state["both"]:
        tap('Z', ctrl=True)


def s_undone():
    check("Ctrl+Z after Clear: both strokes are back", paint() == state["both"], f"{paint()} {state['both']}")
    state["shape"] = shape()
    tap('F18', 90)


def s_click_smooth():
    tap('LEFTMOUSE', 90)


def s_smoothed():
    check("Smooth changed the shape", shape() != state["shape"])
    tap('Z', ctrl=True)


def s_end():
    check("Ctrl+Z after Smooth: shape and strokes as before",
          shape() == state["shape"] and paint() == state["both"], f"{paint()} {state['both']}")


steps = [s_setup, s_paint_a, s_paint_b, s_painted, s_click, s_cleared, s_cleared_both,
         s_undone_one, s_cleared_again, s_undo_rest, s_undo_rest, s_undo_rest, s_undone, s_click_smooth, s_smoothed, s_end]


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
