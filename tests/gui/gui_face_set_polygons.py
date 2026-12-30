"""GUI test for Face Sets to Polygons (sculpt.sts_face_set_polygons): real clicks in
the 3D view, undo while clicking, F9 and Ctrl+Z. STS_SHOT=file.png saves the window."""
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


def ops():
    name = bpy.types.VIEW3D_PT_sts_face_set_tools.__module__
    return sys.modules[name.rpartition(".")[0] + ".polygon_ops"]


def picked():
    work = ops()._Overlay.work
    return list(work.picked) if work else None


def made():
    return bpy.context.view_layer.objects.active.get("sts_polygons")


def faces():
    obj = made()
    return len(obj.data.polygons) if obj else 0


def sets():
    return sorted({d.value for d in made().data.attributes["sts_face_set"].data}) if made() else []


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
    km.keymap_items.new("sculpt.sts_face_set_polygons", 'F16', 'PRESS')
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
    check("clicking is on", ops().active())
    tap('LEFTMOUSE', 60, -60)
    tap('LEFTMOUSE', -60, -60)
    tap('LEFTMOUSE', 60, 60)


def s_undo_click():
    check("clicks add", picked() == [2, 3, 4], str(picked()))
    check("nothing is written yet, no sculpting", made() is None and heights() == state["start"])
    tap('Z', ctrl=True)


def s_click_off():
    check("Ctrl+Z takes the last click back", picked() == [2, 3], str(picked()))
    tap('LEFTMOUSE', 60, -60)
    tap('LEFTMOUSE', 0, 330)


def s_again():
    check("a second click takes one away, unpainted ones are ignored", picked() == [3], str(picked()))
    tap('LEFTMOUSE', 60, -60)
    tap('LEFTMOUSE', 60, 60)


def s_shot():
    check("three again", picked() == [3, 2, 4], str(picked()))
    war()[1].tag_redraw()


def s_wheel():
    state["before"] = len(ops()._Overlay.work.result.faces)
    key('WHEELUPMOUSE', ctrl=True)
    key('WHEELUPMOUSE', ctrl=True)


def s_wheeled():
    settings, now = bpy.context.scene.sts_face_set_tools, len(ops()._Overlay.work.result.faces)
    check("Ctrl+wheel: more divisions at once", settings.divisions == 8 and now > state["before"],
          f"{settings.divisions} {state['before']} {now}")
    settings.divisions = 4   # as in the panel
    check("the panel setting works while clicking", len(ops()._Overlay.work.result.faces) < state["before"]
          and picked() == [3, 2, 4])


def s_enter():
    if os.environ.get("STS_SHOT"):
        win, area, region = war()
        with bpy.context.temp_override(window=win, area=area, region=region):
            bpy.ops.screen.screenshot(filepath=os.environ["STS_SHOT"])
    tap('RET')


def s_ran():
    op = bpy.context.window_manager.operators[-1]
    check("Enter makes the object", sets() == [2, 3, 4], str(sets()))
    check("clicking is off, still in Sculpt Mode", not ops().active() and bpy.context.mode == 'SCULPT')
    check("it is the last operator (F9)", op.bl_idname == "SCULPT_OT_sts_face_set_polygons", op.bl_idname)
    state["faces"], state["objects"] = faces(), len(bpy.data.objects)
    op.divisions *= 2
    tap('F18')


def s_adjusted():
    check("F9: more divisions, no second object", faces() > 2 * state["faces"] and sets() == [2, 3, 4]
          and len(bpy.context.scene.objects) == state["objects"], f"{state['faces']} {faces()} {sets()}")
    state["faces"] = faces()
    tap('F16')
    tap('LEFTMOUSE', -60, 60)
    tap('ESC')


def s_more():
    check("a later run adds to the same object", sets() == [2, 3, 4, 5]
          and len(bpy.context.scene.objects) == state["objects"], str(sets()))
    tap('Z', ctrl=True)


def s_undone():
    check("Ctrl+Z takes that run back", faces() == state["faces"] and sets() == [2, 3, 4], f"{faces()} {sets()}")
    tap('F16')
    tap('F16')


def s_switch():
    key('MOUSEMOVE', 'NOTHING')


def s_end():
    check("the button again: off, nothing changed", not ops().active() and faces() == state["faces"])
    check("the sculpt is untouched", heights() == state["start"])


steps = [s_setup, s_on, s_click, s_undo_click, s_click_off, s_again, s_shot, s_wheel, s_wheeled, s_enter, s_ran, s_adjusted,
         s_more, s_undone, s_switch, s_end]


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
