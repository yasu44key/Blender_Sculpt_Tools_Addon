"""GUI test for the eyedropper (sculpt.sts_face_set_pick): real clicks in the 3D
view, then Enter or an edge button. STS_SHOT=file.png saves the window."""
import os
import sys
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


def tap(k, dx=0, dy=0, **mods):
    key('MOUSEMOVE', 'NOTHING', dx, dy)
    key(k, 'PRESS', dx, dy, **mods)
    key(k, 'RELEASE', dx, dy, **mods)


def picking():
    name = bpy.types.VIEW3D_PT_sts_face_set_tools.__module__
    return sys.modules[name.rpartition(".")[0] + ".picking"]


def picked():
    return picking().picked(bpy.context.view_layer.objects.active)


def last():
    return list(bpy.context.view_layer.objects.active.data.get("sts_flattened_last", ()))


def heights():
    return round(sum(v.co.z for v in bpy.context.view_layer.objects.active.data.vertices), 3)


def s_setup():
    for o in list(bpy.data.objects):
        bpy.data.objects.remove(o)
    bpy.ops.mesh.primitive_cube_add(size=2)
    obj = bpy.context.object
    obj.modifiers.new("s", 'SUBSURF').levels = 5
    bpy.ops.object.modifier_apply(modifier="s")
    for v in obj.data.vertices:
        v.co = v.co.normalized()

    def number(c):
        if max(abs(c.x), abs(c.y)) > 0.6 or c.z < 0.0 or min(abs(c.x), abs(c.y)) < 0.05 and c.y > 0.0:
            return 1
        return (2 if c.x > 0 else 3) if c.y < 0 else (4 if c.x > 0 else 5)

    a = obj.data.attributes.new(".sculpt_face_set", 'INT', 'FACE')
    a.data.foreach_set("value", [number(p.center) for p in obj.data.polygons])
    win, area, region = war()
    area.spaces[0].show_region_ui = True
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
    km.keymap_items.new("sculpt.sts_face_set_pick", 'F16', 'PRESS')
    km.keymap_items.new("sculpt.sts_face_set_hard_edge", 'F19', 'PRESS').properties.style = 'CHAMFER'
    km.keymap_items.new("ed.undo_redo", 'F18', 'PRESS')
    # A script cannot switch the sidebar's tab: move the panel to the open one
    panel = bpy.types.VIEW3D_PT_sts_face_set_tools
    bpy.utils.unregister_class(panel)
    panel.bl_category, panel.bl_order = "Item", 0
    bpy.utils.register_class(panel)
    if os.environ.get("STS_SHOT"):
        bpy.context.preferences.view.language = 'ja_JP'
        bpy.context.preferences.view.use_translate_interface = True
    state["start"] = heights()


def s_on():
    tap('F16')


def s_click():
    check("the eyedropper is on", picking().active())
    tap('LEFTMOUSE', 60, -60)


def s_click_two():
    check("a click picks", picked() == [2], str(picked()))
    tap('LEFTMOUSE', -60, -60)
    tap('LEFTMOUSE', 60, 60)


def s_click_off():
    check("more clicks add", picked() == [2, 3, 4], str(picked()))
    check("a click does not sculpt", heights() == state["start"])
    tap('LEFTMOUSE', 60, 60)
    tap('LEFTMOUSE', 0, 330)


def s_shot():
    check("a second click leaves it out, unpainted ones are ignored", picked() == [2, 3], str(picked()))
    war()[1].tag_redraw()


def s_enter():
    if os.environ.get("STS_SHOT"):
        win, area, region = war()
        with bpy.context.temp_override(window=win, area=area, region=region):
            bpy.ops.screen.screenshot(filepath=os.environ["STS_SHOT"])
    tap('RET')


def s_ran():
    op = bpy.context.window_manager.operators[-1]
    check("Enter flattens just the picked ones", last() == [2, 3], str(last()))
    check("the eyedropper is off", not picking().active())
    check("it is the last operator (F9)", op.bl_idname == "SCULPT_OT_sts_face_set_hard_edge"
          and op.picked == "2 3", f"{op.bl_idname}")
    state["flat"] = heights()
    op.bulge = 0.05
    tap('F18')


def s_adjusted():
    check("F9: the same ones, higher", last() == [2, 3] and heights() > state["flat"], f"{last()} {heights()}")
    tap('F16')
    tap('LEFTMOUSE', -60, 60)


def s_button():
    check("picked the next one", picked() == [5], str(picked()))
    tap('F19')


def s_buttoned():
    check("an edge button uses the picked one", last() == [5] and not picking().active(), str(last()))
    tap('Z', ctrl=True)


def s_undone():
    check("Ctrl+Z takes it back", last() == [2, 3], str(last()))
    tap('F16')
    tap('LEFTMOUSE', 60, 60)


def s_esc():
    check("picking again", picked() == [4], str(picked()))
    tap('ESC')


def s_end():
    check("Esc: off, nothing changed", not picking().active() and last() == [2, 3], str(last()))
    tap('F16')
    tap('F16')


def s_switch():
    check("pressing the button again switches it off", not picking().active())


steps = [s_setup, s_on, s_click, s_click_two, s_click_off, s_shot, s_enter, s_ran, s_adjusted,
         s_button, s_buttoned, s_undone, s_esc, s_end, s_switch]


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
