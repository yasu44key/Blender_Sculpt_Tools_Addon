"""Strand Curve, and what all guided curves share (Strand, Spiral, Knit Tube):
parameters kept on the object, and following of the guide curve.

The parameters live in Object.sts_bezier_draw, so they stay adjustable after the
Adjust Last Operation panel is gone. Handlers rebuild the points when the guide
changes. The points are ordinary Bezier points: "Make Editable" simply lets go.
"""

import math
from array import array
from typing import Callable, NamedTuple

import bpy
from bpy.app.handlers import persistent

from ...core import curve_utils as cu
from . import guide as gd
from . import patterns

TWO_WAY = {'DIAMOND', 'WOVEN'}      # two groups turning in opposite directions


class StrandProps(patterns.GuideProps):
    """Parameters shared by the operator (F9) and the settings on the object."""

    mode: bpy.props.EnumProperty(
        name="Mode",
        # The numbers are saved in files. 1 was "Braid", a twisted wire; see upgrade().
        items=[('WIRE', "Twisted Wire", "Strands spiral around a common axis", 0),
               ('PLAIT', "Plait / Flat Braid",
                "Strands cross over and under side by side (3 = classic plait, more = flat braid)", 3),
               ('DIAMOND', "Diamond Braid", "Two groups turning in opposite directions", 2),
               ('WOVEN', "Woven Tube",
                "Diamond Braid whose strands pass over and under at every crossing", 4)],
        default='PLAIT',
    )
    strands: bpy.props.IntProperty(name="Strands", default=3, min=2, max=16)
    steps: bpy.props.IntProperty(name="Points", default=128, min=8, max=2048,
                                 description="Points per strand")
    radius: bpy.props.FloatProperty(name="Radius", default=0.5, min=0.01, max=10.0, unit='LENGTH')
    turns: bpy.props.FloatProperty(name="Turns", default=4.0, min=0.1, max=1024.0, soft_max=64.0)
    length: bpy.props.FloatProperty(name="Length", default=3.0, min=0.01, max=200.0, unit='LENGTH',
                                    description="Strand length when no guide curve is used")
    flatten: bpy.props.FloatProperty(name="Flatten", default=1.0, min=0.01, max=1.0,
                                     description="1 = round, small = flat ribbon")
    weave: bpy.props.FloatProperty(name="Weave Height", default=0.05, min=0.0, max=5.0, unit='LENGTH',
                                   description="How far strands move in and out at the crossings")
    cyclic: bpy.props.BoolProperty(
        name="Cyclic", default=False,
        description="Close the strands (with a guide curve, the guide decides)")
    tilt_track: bpy.props.BoolProperty(
        name="Follow Strand Angle", default=False,
        description="Add each strand's rotation to the tilt (keeps Twisted Wire extrude facing outwards)")


def _shared_props(cls):
    return {name: prop for c in reversed(cls.__mro__)
            for name, prop in c.__dict__.get("__annotations__", {}).items()}


# ---------------------------------------------------------------- geometry

def strand_count(p):
    return p.strands + (p.strands % 2 if p.mode in TWO_WAY else 0)


def _offset(p, k, count, t, whole, spread=1.0, thick=1.0):
    """Position of strand k in the cross-section. ``whole`` rounds to complete
    revolutions, so the strands of a closed guide meet at the seam. ``spread``
    scales the distance; the weave needs room for the lines, so it goes with ``thick``."""
    two_way = p.mode in TWO_WAY
    group = count // 2 if two_way else 1
    revs = group * p.turns
    if whole:
        revs = max(1, round(revs))
    if p.mode == 'PLAIT':
        # Figure-eight path: wherever two strands pass, their y is opposite, and
        # it alternates from crossing to crossing (3 strands = classic plait).
        ang = math.tau * (revs * t + k / count)
        wave = math.sin if count % 2 else math.cos
        r = p.radius * spread
        return r * math.sin(ang), r * p.flatten * wave((count - 1) * ang)
    r = p.radius * spread
    if two_way:
        sign = 1 if k < group else -1
        ang = math.tau * (sign * revs * t + (k % group) / group)
        if p.mode == 'WOVEN':
            # The groups cross every 1 / (2 * group * revs): swap over and under each time.
            r += sign * p.weave * thick * math.cos(math.tau * group * revs * t)
    else:
        ang = math.tau * (revs * t + k / count)
    return r * math.cos(ang), r * math.sin(ang) * p.flatten


def build(p, lines):
    """[(coords, tilts, radii, closed)] for every strand; no lines = straight along Z."""
    n, count, out = p.steps, strand_count(p), []
    for line in lines or [None]:
        closed = line.closed if line else p.cyclic
        if line:
            pts, frames, spread, thick = gd.rail(line, n, closed, p)
        else:
            spread = thick = [1.0] * n
        for k in range(count):
            coords, tilts = [], []
            for s in range(n):
                t = s / n if closed else cu.param_t(s, n)
                ox, oy = _offset(p, k, count, t, bool(line) and closed, spread[s], thick[s])
                if line:
                    coords.append(pts[s] + ox * frames[s][0] + oy * frames[s][1])
                else:
                    coords.append((ox, oy, t * p.length - p.length * 0.5))
                tilt = p.tilt_at(cu.param_t(s, n))
                if p.tilt_track:
                    tilt += math.tau * (k / count + t * p.turns)
                tilts.append(tilt)
            out.append((coords, tilts, thick, closed))
    return out


def write(data, strands, use_radii):
    """Put the strands into the curve. Splines are reused when the layout is the
    same (keeps materials, and the point radius unless ``use_radii``), and nothing
    is touched when nothing changed, so following cannot trigger itself."""
    same = len(data.splines) == len(strands) and all(
        sp.type == 'BEZIER' and len(sp.bezier_points) == len(c) and sp.use_cyclic_u == closed
        for sp, (c, _t, _r, closed) in zip(data.splines, strands))
    if not same:
        data.splines.clear()
        for coords, tilts, radii, closed in strands:
            sp = cu.add_bezier_spline(data, coords, tilts, closed)
            if use_radii:
                sp.bezier_points.foreach_set("radius", radii)
        return True
    changed = False
    for sp, (coords, tilts, radii, _closed) in zip(data.splines, strands):
        bps = sp.bezier_points
        new_co = array('f', [x for c in coords for x in c])
        new_tilt = array('f', tilts)
        old_co, old_tilt = array('f', bytes(4 * len(new_co))), array('f', bytes(4 * len(tilts)))
        bps.foreach_get("co", old_co)
        bps.foreach_get("tilt", old_tilt)
        if use_radii:
            new_rad, old_rad = array('f', radii), array('f', bytes(4 * len(radii)))
            bps.foreach_get("radius", old_rad)
            if old_rad != new_rad:
                bps.foreach_set("radius", new_rad)
                bps[-1].radius = new_rad[-1]        # tells Blender about the change
                changed = True
        if old_co == new_co and old_tilt == new_tilt:
            continue
        changed = True
        cu.set_bezier_points(sp, new_co, new_tilt)
    return changed


# ---------------------------------------------------------------- settings on the object

_filling = False


def _on_change(self, context):
    if not _filling:
        rebuild(self.id_data, context.evaluated_depsgraph_get())


def _on_thickness(self, context):
    if not _filling and not self.guide_thickness and self.id_data.data.is_editable:
        for sp in self.id_data.data.splines:
            for bp in sp.bezier_points:
                bp.radius = 1.0
    _on_change(self, context)


def _on_guide(self, context):
    if _filling or not self.enabled:
        return
    if self.guide:
        # Guided strands are built in world space.
        self.id_data.matrix_world.identity()
    _on_change(self, context)


def _depends_on(obj, target):
    """True if obj is target or follows it, directly or through other strands."""
    seen = set()
    while obj is not None and obj not in seen:
        if obj == target:
            return True
        seen.add(obj)
        st = obj.sts_bezier_draw
        obj = st.guide if st.enabled else None
    return False


def _guide_poll(self, obj):
    return cu.is_curve(obj) and not _depends_on(obj, self.id_data)


def _stored(group, cls):
    """Give a property group the parameters of ``cls``; changing one rebuilds the curve."""
    for name, prop in _shared_props(cls).items():
        update = _on_thickness if name == "guide_thickness" else _on_change
        group.__annotations__[name] = prop.function(**prop.keywords, update=update)
    for name in ("draw_tilt", "tilt_at", "draw_influence"):
        setattr(group, name, getattr(cls, name))
    return group


class SpiralSettings(bpy.types.PropertyGroup):
    """Spiral parameters of an object"""
    __annotations__ = {}


class KnitSettings(bpy.types.PropertyGroup):
    """Knit Tube parameters of an object"""
    __annotations__ = {}


_stored(SpiralSettings, patterns.SpiralProps)
_stored(KnitSettings, patterns.KnitProps)


class StrandSettings(bpy.types.PropertyGroup):
    """Parameters of a generated curve. Those of a Strand Curve are stored here
    directly, the other kinds in their own group."""
    enabled: bpy.props.BoolProperty(default=False, options={'HIDDEN'})
    version: bpy.props.IntProperty(default=0, options={'HIDDEN'})
    kind: bpy.props.EnumProperty(
        items=[('STRAND', "Strand Curve", ""), ('SPIRAL', "Spiral", ""), ('KNIT', "Knit Tube", "")],
        default='STRAND', options={'HIDDEN'})
    guide: bpy.props.PointerProperty(
        name="Guide Curve", type=bpy.types.Object, poll=_guide_poll, update=_on_guide,
        description="Curve object to follow (empty = straight along Z)")
    follow: bpy.props.BoolProperty(
        name="Follow Guide", default=True, update=_on_change,
        description="Update the curve whenever the guide curve is moved or edited")
    spiral: bpy.props.PointerProperty(type=SpiralSettings)
    knit: bpy.props.PointerProperty(type=KnitSettings)

    def params(self):
        return {'SPIRAL': self.spiral, 'KNIT': self.knit}.get(self.kind, self)


_stored(StrandSettings, StrandProps)


def settings_of(obj):
    """The strand settings of a generated strand object, else None."""
    if not cu.is_curve(obj):
        return None
    st = obj.sts_bezier_draw
    return st if st.enabled else None


# 1: "Braid" merged into Twisted Wire, which now uses Flatten
# 2: the guide's point radius and tilt can be used
VERSION = 2


def upgrade(st):
    """Bring settings saved by an earlier version up to date, keeping the shape."""
    global _filling
    if st.version >= VERSION:
        return
    _filling = True
    try:
        if st.version < 1 and st.kind == 'STRAND':
            if st.mode == '':           # the removed "Braid" turned once per strand and turn
                st.mode = 'WIRE'
                st.turns *= st.strands
            elif st.mode == 'WIRE':     # had no Flatten, but may hold a leftover value
                st.flatten = 1.0
        params = st.params()
        params.guide_spread = params.guide_twist = params.guide_thickness = False
        st.version = VERSION
    finally:
        _filling = False


ANCHOR = "STS Guide"


def anchor(obj, guide):
    """Tell Blender that obj depends on the guide, with a constraint of zero
    influence. Otherwise a guide hidden from render is not animated in renders."""
    con = obj.constraints.get(ANCHOR)
    if guide is None:
        if con:
            obj.constraints.remove(con)
        return
    if con is None:
        con = obj.constraints.new('COPY_LOCATION')
        con.name = ANCHOR
        con.influence = 0.0
        con.show_expanded = False
    if con.target != guide:
        con.target = guide


def rebuild(obj, depsgraph):
    """Rebuild the points from the settings. False when nothing was changed."""
    st = settings_of(obj)
    if st is None or not obj.data.is_editable or obj.data.is_editmode:
        return False
    upgrade(st)
    lines = None
    if st.guide:
        if not st.guide.users_scene or _depends_on(st.guide, obj):
            return False    # guide deleted, or a loop of guides: leave the strands as they are
    anchor(obj, st.guide)
    if st.guide:
        lines = gd.center_lines(st.guide, depsgraph)
        if not lines:
            return False    # e.g. every point deleted while editing
    params = st.params()
    return write(obj.data, KINDS[st.kind].build(params, lines), params.guide_thickness)


def adopt(obj, kind, source, guide):
    """Store an operator's parameters on the object it created."""
    global _filling
    st = obj.sts_bezier_draw
    _filling = True
    try:
        st.version = VERSION
        st.kind = kind
        params = st.params()
        for name in _shared_props(KINDS[kind].props):
            setattr(params, name, getattr(source, name))
        st.guide = guide
        st.enabled = True
    finally:
        _filling = False
    anchor(obj, guide)


# ---------------------------------------------------------------- following

def _followers(scene):
    for obj in scene.objects:
        if obj.type == 'CURVE':
            st = obj.sts_bezier_draw
            if st.enabled and st.follow and (st.guide or obj.animation_data):
                yield obj, st


@persistent
def _on_depsgraph(scene, depsgraph):
    moved = {u.id.original for u in depsgraph.updates
             if isinstance(u.id, bpy.types.Curve)
             or (isinstance(u.id, bpy.types.Object) and u.id.type == 'CURVE')}
    if not moved:
        return
    for obj, st in list(_followers(scene)):
        if st.guide and (st.guide in moved or st.guide.data in moved):
            rebuild(obj, depsgraph)


@persistent
def _on_frame(scene, depsgraph):
    for obj, _st in list(_followers(scene)):
        rebuild(obj, depsgraph)


@persistent
def _on_load(_path):
    for obj in bpy.data.objects:
        st = settings_of(obj)
        if st is not None and obj.is_editable:
            upgrade(st)


HANDLERS = (("load_post", _on_load), ("depsgraph_update_post", _on_depsgraph), ("frame_change_post", _on_frame))


# ---------------------------------------------------------------- operator and UI

class CURVE_OT_sts_strand_release(bpy.types.Operator):
    """Stop following the guide and keep the result as ordinary Bezier curves"""
    bl_idname = "curve.sts_strand_release"
    bl_label = "Make Editable"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return settings_of(context.object) is not None

    def execute(self, context):
        st = settings_of(context.object)
        st.enabled = False
        st.guide = None
        anchor(context.object, None)
        return {'FINISHED'}


def draw_shape(p, layout, draw_guide, has_guide):
    """Parameter rows shared by the F9 panel and the sidebar."""
    layout.prop(p, "mode")
    col = layout.column(align=True)
    col.prop(p, "strands")
    if p.mode in TWO_WAY and p.strands % 2:
        col.label(text="Rounded up to an even number", icon='INFO')
    col.prop(p, "steps")
    col.prop(p, "radius")
    col.prop(p, "turns")
    col.prop(p, "flatten")
    if p.mode == 'WOVEN':
        col.prop(p, "weave")
    draw_guide(layout)
    if has_guide:
        p.draw_influence(layout)
    else:
        layout.prop(p, "length")
        layout.prop(p, "cyclic")
    p.draw_tilt(layout).prop(p, "tilt_track")


class Kind(NamedTuple):
    props: type
    build: Callable
    draw: Callable


KINDS = {
    'STRAND': Kind(StrandProps, build, draw_shape),
    'SPIRAL': Kind(patterns.SpiralProps, patterns.build_spiral, patterns.draw_spiral),
    'KNIT': Kind(patterns.KnitProps, patterns.build_knit, patterns.draw_knit),
}

classes = (SpiralSettings, KnitSettings, StrandSettings, CURVE_OT_sts_strand_release)


def register():
    bpy.types.Object.sts_bezier_draw = bpy.props.PointerProperty(type=StrandSettings)
    for name, fn in HANDLERS:
        getattr(bpy.app.handlers, name).append(fn)


def unregister():
    for name, fn in HANDLERS:
        handlers = getattr(bpy.app.handlers, name)
        if fn in handlers:
            handlers.remove(fn)
    del bpy.types.Object.sts_bezier_draw
