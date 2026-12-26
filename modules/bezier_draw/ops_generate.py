"""Parametric Bezier curve generators (Add > Curve, and the Generate tab).

All options stay adjustable afterwards in the Adjust Last Operation panel (F9);
those of Spiral, Strand Curve and Knit Tube also later, in the sidebar (strand.py).
"""

import math

import bpy

from ...core import curve_utils as cu
from . import guide as gd
from . import patterns, strand


class _Generator(cu.CurveGeometryProps, cu.PointTiltProps):
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT'

    def new_curve(self, name):
        data = bpy.data.curves.new(name, type='CURVE')
        self.apply_geometry(data)
        return data


# ---------------------------------------------------------------------------

class CURVE_OT_sts_lissajous_add(_Generator, bpy.types.Operator):
    """Add a 3D Lissajous curve at the 3D cursor"""
    bl_idname = "curve.sts_lissajous_add"
    bl_label = "3D Lissajous"

    steps: bpy.props.IntProperty(name="Points", default=128, min=8, max=2048)
    freq_a: bpy.props.FloatProperty(name="Frequency X", default=3.0, min=0.1, max=32.0, step=10)
    freq_b: bpy.props.FloatProperty(name="Frequency Y", default=4.0, min=0.1, max=32.0, step=10)
    freq_c: bpy.props.FloatProperty(name="Frequency Z", default=5.0, min=0.1, max=32.0, step=10)
    amp_x: bpy.props.FloatProperty(name="Size X", default=1.0, min=0.01, max=10.0, unit='LENGTH')
    amp_y: bpy.props.FloatProperty(name="Size Y", default=1.0, min=0.01, max=10.0, unit='LENGTH')
    amp_z: bpy.props.FloatProperty(name="Size Z", default=1.0, min=0.01, max=10.0, unit='LENGTH')
    phase_x: bpy.props.FloatProperty(name="Phase X", default=0.0, subtype='ANGLE')
    phase_y: bpy.props.FloatProperty(name="Phase Y", default=math.pi / 4, subtype='ANGLE')
    phase_z: bpy.props.FloatProperty(name="Phase Z", default=math.pi / 2, subtype='ANGLE')
    cyclic: bpy.props.BoolProperty(
        name="Cyclic", default=True,
        description="Close the curve (seamless only for integer frequencies)")

    def execute(self, context):
        n = self.steps
        coords, tilts = [], []
        for i in range(n):
            u = i / n if self.cyclic else cu.param_t(i, n)
            t = u * math.tau
            coords.append((self.amp_x * math.sin(self.freq_a * t + self.phase_x),
                           self.amp_y * math.sin(self.freq_b * t + self.phase_y),
                           self.amp_z * math.sin(self.freq_c * t + self.phase_z)))
            tilts.append(self.tilt_at(cu.param_t(i, n)))
        data = self.new_curve("Lissajous")
        cu.add_bezier_spline(data, coords, tilts, self.cyclic)
        cu.link_new_object(context, "Lissajous", data)
        return {'FINISHED'}

    def draw(self, _context):
        layout = self.layout
        layout.use_property_split = True
        layout.prop(self, "steps")
        col = layout.column(align=True)
        col.prop(self, "freq_a")
        col.prop(self, "freq_b")
        col.prop(self, "freq_c")
        col = layout.column(align=True)
        col.prop(self, "amp_x")
        col.prop(self, "amp_y")
        col.prop(self, "amp_z")
        col = layout.column(align=True)
        col.prop(self, "phase_x")
        col.prop(self, "phase_y")
        col.prop(self, "phase_z")
        layout.prop(self, "cyclic")
        self.draw_tilt(layout)
        self.draw_geometry(layout)


# ---------------------------------------------------------------------------

class _Guided(_Generator):
    """A generator that can follow a guide curve and stays adjustable (see strand.py)."""

    kind = ''
    object_name = ''

    guide_name: bpy.props.StringProperty(
        name="Guide Curve", default="",
        description="Curve object to follow (empty = straight along Z)")

    def execute(self, context):
        guide = context.scene.objects.get(self.guide_name)
        lines = None
        if cu.is_curve(guide):
            lines = gd.center_lines(guide, context.evaluated_depsgraph_get())
        if not lines:
            if self.guide_name:
                self.report({'WARNING'}, "Guide curve not usable; using a straight axis")
            guide = None

        data = self.new_curve(self.object_name)
        strand.write(data, strand.KINDS[self.kind].build(self, lines), self.guide_thickness)
        # A guided curve is built in world space.
        obj = cu.link_new_object(context, self.object_name, data,
                                 location=(0.0, 0.0, 0.0) if guide else None)
        strand.adopt(obj, self.kind, self, guide)
        return {'FINISHED'}

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        guide = context.scene.objects.get(self.guide_name)

        def draw_guide(col):
            col.prop_search(self, "guide_name", context.scene, "objects", icon='CURVE_DATA')
            if self.guide_name and not cu.is_curve(guide):
                col.label(text="Pick a curve object", icon='ERROR')

        strand.KINDS[self.kind].draw(self, layout, draw_guide, cu.is_curve(guide))
        self.draw_geometry(layout)


class CURVE_OT_sts_strand_add(_Guided, strand.StrandProps, bpy.types.Operator):
    """Add twisted wire / braid strands, optionally following a guide curve"""
    bl_idname = "curve.sts_strand_add"
    bl_label = "Strand Curve"
    kind = 'STRAND'
    object_name = "Strand"


class CURVE_OT_sts_spiral_add(_Guided, patterns.SpiralProps, bpy.types.Operator):
    """Add a flat spiral or a spring, optionally winding around a guide curve"""
    bl_idname = "curve.sts_spiral_add"
    bl_label = "Spiral"
    kind = 'SPIRAL'
    object_name = "Spiral"


class CURVE_OT_sts_knit_add(_Guided, patterns.KnitProps, bpy.types.Operator):
    """Add a knitted tube made of one yarn, optionally following a guide curve"""
    bl_idname = "curve.sts_knit_add"
    bl_label = "Knit Tube"
    kind = 'KNIT'
    object_name = "Knit"


# ---------------------------------------------------------------------------

class CURVE_OT_sts_crossnet_add(_Generator, bpy.types.Operator):
    """Add a woven net: two sets of strands crossing over and under"""
    bl_idname = "curve.sts_crossnet_add"
    bl_label = "Cross Net"

    strands_a: bpy.props.IntProperty(name="Strands (vertical)", default=5, min=2, max=32)
    strands_b: bpy.props.IntProperty(name="Strands (horizontal)", default=5, min=2, max=32)
    spacing: bpy.props.FloatProperty(name="Spacing", default=0.5, min=0.01, max=20.0, unit='LENGTH')
    amplitude: bpy.props.FloatProperty(name="Weave Height", default=0.05, min=0.001, max=5.0,
                                       unit='LENGTH')
    freq_mult: bpy.props.FloatProperty(name="Weave Frequency", default=1.0, min=0.1, max=8.0,
                                       description="1 = one over/under per crossing")
    steps: bpy.props.IntProperty(name="Points", default=128, min=8, max=2048)

    def execute(self, context):
        na, nb, sp, amp, n = (self.strands_a, self.strands_b, self.spacing,
                              self.amplitude, self.steps)
        width, height = (na - 1) * sp, (nb - 1) * sp
        freq_a = (nb - 1) * 0.5 * self.freq_mult
        freq_b = (na - 1) * 0.5 * self.freq_mult
        tilts = [self.tilt_at(cu.param_t(s, n)) for s in range(n)]
        data = self.new_curve("CrossNet")

        # Neighbouring strands are in opposite phase, and the two directions
        # are offset by pi, so every crossing alternates over / under.
        for i in range(na):
            x0, phase = i * sp - width * 0.5, (0.0 if i % 2 == 0 else math.pi)
            coords = [(x0, amp * math.sin(freq_a * cu.param_t(s, n) * math.tau + phase),
                       cu.param_t(s, n) * height - height * 0.5) for s in range(n)]
            cu.add_bezier_spline(data, coords, tilts)
        for j in range(nb):
            z0, phase = j * sp - height * 0.5, (math.pi if j % 2 == 0 else 0.0)
            coords = [(cu.param_t(s, n) * width - width * 0.5,
                       amp * math.sin(freq_b * cu.param_t(s, n) * math.tau + phase), z0)
                      for s in range(n)]
            cu.add_bezier_spline(data, coords, tilts)

        cu.link_new_object(context, "CrossNet", data)
        return {'FINISHED'}

    def draw(self, _context):
        layout = self.layout
        layout.use_property_split = True
        col = layout.column(align=True)
        for name in ("strands_a", "strands_b", "spacing", "amplitude", "freq_mult", "steps"):
            col.prop(self, name)
        self.draw_tilt(layout)
        self.draw_geometry(layout)


GENERATORS = (
    (CURVE_OT_sts_spiral_add, 'FORCE_VORTEX'),
    (CURVE_OT_sts_lissajous_add, 'FORCE_MAGNETIC'),
    (CURVE_OT_sts_strand_add, 'FORCE_CURVE'),
    (CURVE_OT_sts_crossnet_add, 'MESH_GRID'),
    (CURVE_OT_sts_knit_add, 'MOD_CLOTH'),
)


def add_menu(self, _context):
    layout = self.layout
    layout.separator()
    for op, icon in GENERATORS:
        layout.operator(op.bl_idname, icon=icon)


classes = tuple(op for op, _icon in GENERATORS)
