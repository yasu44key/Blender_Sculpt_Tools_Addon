"""GUI test: the Join & Remesh dialog starts from the panel's voxel size (event simulation).

Run: bash tests/run_gui_tests.sh
"""
import os
import traceback

import bpy

OUT = os.environ["STS_GUI_OUT"]
log = []
state = {}


def check(name, cond, detail=""):
    log.append(("PASS " if cond else "FAIL ") + name + (f"  -- {detail}" if detail and not cond else ""))


def war():
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    return win, area, next(r for r in area.regions if r.type == 'WINDOW')


def open_dialog(size):
    def step():
        for o in list(bpy.data.objects):
            bpy.data.objects.remove(o)
        bpy.ops.mesh.primitive_cube_add(size=4.0)
        bpy.context.object.data.remesh_voxel_size = size
        win, area, region = war()
        x, y = region.x + region.width // 3, region.y + region.height // 2
        win.event_simulate(type='MOUSEMOVE', value='NOTHING', x=x, y=y)
        with bpy.context.temp_override(window=win, area=area, region=region):
            bpy.ops.object.sts_voxel_join_remesh('INVOKE_DEFAULT')
    return step


def press_ok():
    win, _a, region = war()
    x, y = region.x + region.width // 3, region.y + region.height // 2
    win.event_simulate(type='RET', value='PRESS', x=x, y=y)
    win.event_simulate(type='RET', value='RELEASE', x=x, y=y)


def result_is(size):
    def step():
        res = next((o for o in bpy.data.objects if o.name.endswith("_Remesh")), None)
        got = res.data.remesh_voxel_size if res else None
        check(f"panel {size} -> remeshed with {size}", got is not None and abs(got - size) < 1e-5, str(got))
    return step


steps = []
for s in (0.1, 0.4, 1.5):     # 0.4: not the last run's 0.1; 1.5: not clamped
    steps += [open_dialog(s), press_ok, result_is(s)]


def tick():
    try:
        if steps:
            steps.pop(0)()
            return 0.7
        with open(OUT, "w", encoding="utf-8") as f:
            f.write("\n".join(log) + "\n")
            f.write(f"RESULT {sum(l.startswith('PASS') for l in log)}/{len(log)} passed\n")
    except Exception:
        with open(OUT, "w", encoding="utf-8") as f:
            f.write("\n".join(log) + "\nEXCEPTION\n" + traceback.format_exc())
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(tick, first_interval=2.0)
