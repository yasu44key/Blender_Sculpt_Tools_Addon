"""GUI test for sculpt.sts_face_set_hard_edge: undo, redo and F9 after a real
brush stroke. Sculpt strokes have their own undo steps, so mixing them with an
operator that rebuilds the mesh can only be checked with real events."""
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


def tap(k, **mods):
    key('MOUSEMOVE', 'NOTHING')
    key(k, 'PRESS', **mods)
    key(k, 'RELEASE', **mods)


def shape():
    me = bpy.context.object.data
    fs = me.attributes.get(".sculpt_face_set")
    return (len(me.polygons), round(sum(v.co.length for v in me.vertices), 2),
            sum(d.value for d in fs.data) if fs else None, bpy.context.mode)


def s_setup():
    for o in list(bpy.data.objects):
        bpy.data.objects.remove(o)
    bpy.ops.mesh.primitive_cube_add(size=2)
    obj = bpy.context.object
    obj.modifiers.new("s", 'SUBSURF').levels = 5
    bpy.ops.object.modifier_apply(modifier="s")
    for v in obj.data.vertices:
        v.co = v.co.normalized()
    a = obj.data.attributes.new(".sculpt_face_set", 'INT', 'FACE')
    a.data.foreach_set("value", [1 if p.center.z < 0.6 else 2 if p.center.x > 0 else 3
                                 for p in obj.data.polygons])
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
    km = bpy.context.window_manager.keyconfigs.addon.keymaps.new(name="Sculpt", space_type='EMPTY')
    kmi = km.keymap_items.new("sculpt.sts_face_set_hard_edge", 'F19', 'PRESS')
    kmi.properties.style = 'CHAMFER'
    km.keymap_items.new("sculpt.sts_face_set_hard_edge", 'F17', 'PRESS').properties.style = 'SHARP'
    # Called from a script, ed.undo_redo would not add its undo step: use a key.
    km.keymap_items.new("ed.undo_redo", 'F18', 'PRESS')
    state["start"] = shape()


def s_stroke():
    key('MOUSEMOVE', 'NOTHING', -60)
    key('LEFTMOUSE', 'PRESS', -60)
    for i in range(-50, 61, 10):
        key('MOUSEMOVE', 'NOTHING', i)
    key('LEFTMOUSE', 'RELEASE', 60)


def s_run():
    state["stroke"] = shape()
    check("the brush stroke changed the shape", state["stroke"] != state["start"])
    tap('F19')


def s_ran():
    state["hard"] = shape()
    check("ran, still in Sculpt Mode", state["hard"][0] > state["start"][0] and state["hard"][3] == 'SCULPT',
          str(state["hard"]))
    op = bpy.context.window_manager.operators[-1]
    check("last operator (F9 target)", op.bl_idname == "SCULPT_OT_sts_face_set_hard_edge", op.bl_idname)
    state["width"] = op.width
    check("F9 shows the width really used", op.width > 0.0, str(op.width))


def s_adjust():
    # What the F9 panel does when a value is changed
    bpy.context.window_manager.operators[-1].width = state["width"] * 2.0
    tap('F18')


def s_adjusted():
    wide = shape()
    check("F9: wider bevel, rebuilt from the original", wide != state["hard"] and wide[3] == 'SCULPT', str(wide))
    bpy.context.window_manager.operators[-1].width = state["width"]
    tap('F18')


def s_adjusted_back():
    check("F9: back to the first width = the first result", shape() == state["hard"],
          f"{shape()} {state['hard']}")
    tap('Z', ctrl=True)


def s_undone():
    check("Ctrl+Z once: the stroked shape and paint are back, Sculpt Mode", shape() == state["stroke"],
          f"{shape()} {state['stroke']}")
    tap('Z', ctrl=True)


def s_undone_marker():
    # The operator records the state before it as a step of its own, which
    # looks the same as the stroke: one extra Ctrl+Z.
    check("Ctrl+Z twice: nothing lost", shape() == state["stroke"], f"{shape()} {state['stroke']}")
    tap('Z', ctrl=True)


def s_undone_stroke():
    check("Ctrl+Z three times: before the stroke", shape() == state["start"], f"{shape()} {state['start']}")
    tap('Z', ctrl=True, shift=True)


def s_redone_stroke():
    check("redo: the stroke", shape() == state["stroke"], f"{shape()} {state['stroke']}")
    tap('Z', ctrl=True, shift=True)


def s_redone_marker():
    tap('Z', ctrl=True, shift=True)


def s_redone():
    check("redo: the bevel", shape() == state["hard"], f"{shape()} {state['hard']}")


def s_stroke_after():
    s_stroke()


def s_after():
    state["after"] = shape()
    check("sculpting goes on afterwards", state["after"] != state["hard"] and state["after"][0] == state["hard"][0])
    tap('Z', ctrl=True)


def s_end():
    check("Ctrl+Z on that stroke keeps the bevel", shape() == state["hard"], f"{shape()} {state['hard']}")
    tap('F17')


def s_sharp():
    op = bpy.context.window_manager.operators[-1]
    check("a new press starts flat", op.bulge == 0.0, str(op.bulge))
    state["flat"] = shape()
    op.bulge = 0.1
    tap('F18')


def s_curved():
    op = bpy.context.window_manager.operators[-1]
    state["curved"] = shape()
    check("F9: a height bulges the areas", state["curved"][1] > state["flat"][1] and abs(op.bulge - 0.1) < 1e-5,
          f"{state['curved']} {state['flat']} {op.bulge}")
    tap('F17')


def s_curved_again():
    op = bpy.context.window_manager.operators[-1]
    check("pressing again keeps the bulge", abs(op.bulge - 0.1) < 1e-4
          and abs(shape()[1] - state["curved"][1]) < 2.0, f"{op.bulge} {shape()} {state['curved']}")
    tap('F19')


def s_curved_bevel():
    op = bpy.context.window_manager.operators[-1]
    check("a bevel between curved areas", op.style != 'SHARP' and op.used_width > 0.0
          and shape()[3] == 'SCULPT' and shape() != state["curved"], f"{op.style} {op.used_width} {shape()}")


steps = [s_setup, s_stroke, s_run, s_ran, s_adjust, s_adjusted, s_adjusted_back, s_undone,
         s_undone_marker, s_undone_stroke, s_redone_stroke, s_redone_marker, s_redone, s_stroke_after, s_after, s_end,
         s_sharp, s_curved, s_curved_again, s_curved_bevel]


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
