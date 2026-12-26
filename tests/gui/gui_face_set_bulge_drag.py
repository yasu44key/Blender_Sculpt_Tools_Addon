"""GUI test: drag "Bulge Height" in the F9 panel with the mouse. Every value must
be reachable from every other one: up, down, back to flat, and to a hollow."""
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


def panel():
    area = war()[1]
    return next(r for r in area.regions if r.type == 'HUD')


def mouse(k, value, x, y):
    war()[0].event_simulate(type=k, value=value, x=int(x), y=int(y))


def last():
    return bpy.context.window_manager.operators[-1]


def top():
    """Height of the shape in the middle of one area."""
    me = bpy.context.object.data
    return min(me.vertices, key=lambda v: (v.co.xy - mathutils.Vector((0.4, 0))).length - (v.co.z > 0) * 10).co.z


def s_open(value):
    r = panel()
    if value == 'PRESS':
        mouse('MOUSEMOVE', 'NOTHING', r.x + 57, r.y + r.height / 2)
        mouse('MOUSEMOVE', 'NOTHING', r.x + 60, r.y + r.height / 2)
    mouse('LEFTMOUSE', value, r.x + 60, r.y + r.height / 2)


def s_opened():
    r = panel()
    check("the F9 panel is open", r.height > 150, str(r.height))
    state["row"] = r.height * 122 / 248    # from the top: the third of six rows
    state["top"] = {0: top()}


def grab():
    r = panel()
    state["x"], state["y"] = r.x + r.width * 0.72, r.y + r.height - state["row"]
    mouse('MOUSEMOVE', 'NOTHING', state["x"] - 3, state["y"])
    mouse('MOUSEMOVE', 'NOTHING', state["x"], state["y"])
    mouse('LEFTMOUSE', 'PRESS', state["x"], state["y"])


def move(dx):
    state["x"] += dx
    mouse('MOUSEMOVE', 'NOTHING', state["x"], state["y"])
    state.setdefault("seen", []).append(round(last().bulge, 3))


def release():
    mouse('LEFTMOUSE', 'RELEASE', state["x"], state["y"])


def drag(name, dx, test):
    def done():
        op = last()
        ok = test(op.bulge, op.used_bulge, top())
        check(name, ok, f"bulge {op.bulge} used {op.used_bulge} height {top()} {state['top']} {state['seen']}")
        state["seen"] = []
        state["top"][name] = top()
    return [grab] + [lambda: move(dx)] * 6 + [release, done]


steps = [s_setup, lambda: tap('F17'), lambda: None, lambda: s_open('PRESS'), lambda: s_open('RELEASE'),
         lambda: None, s_opened,
         *drag("a short drag gives a small bulge", 3,
               lambda h, used, z: 0.0 < h < 0.35 and abs(used - h) < 1e-4 and abs(z - state["top"][0] - h) < 0.03),
         *drag("dragging on: more bulge, up to the largest possible", 60,
               lambda h, used, z: h > 1.0 and 0.25 < used < 0.7 and z > state["top"][0] + 0.15),
         *drag("back down through 0 to a hollow", -70,
               lambda h, used, z: h < 0 and used < 0 and z < state["top"][0] - 0.01),
         lambda: tap('F17'), lambda: None,
         *drag("after pressing again it still goes up", 60,
               lambda h, used, z: h > 0.1 and used > 0.1 and z > state["top"][0] + 0.05)]


def tick():
    try:
        if steps:
            steps.pop(0)()
            return 0.25
        with open(OUT, "w", encoding="utf-8") as f:
            f.write("\n".join(log) + "\n")
            f.write(f"RESULT {sum(l.startswith('PASS') for l in log)}/{len(log)} passed\n")
    except Exception:
        with open(OUT, "w", encoding="utf-8") as f:
            f.write("\n".join(log) + "\nEXCEPTION\n" + traceback.format_exc())
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(tick, first_interval=2.0)
