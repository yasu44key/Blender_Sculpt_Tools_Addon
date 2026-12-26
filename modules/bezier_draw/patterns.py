"""Spiral and Knit Tube: parameters and shapes (Strand Curve is in strand.py).

build_*(p, lines) returns [(coords, tilts, radii, closed)], one entry per spline.
``lines`` are the guide's center lines in world space; None = straight along Z.
"""

import math

import bpy
from mathutils import Vector

from ...core import curve_utils as cu
from . import guide as gd


class GuideProps(cu.PointTiltProps):
    """What the point radius (Alt+S) and tilt (Ctrl+T) of the guide control."""

    guide_spread: bpy.props.BoolProperty(
        name="Distance from Guide", default=True,
        description="The guide's point radius (Alt+S) widens and narrows the shape")
    guide_thickness: bpy.props.BoolProperty(
        name="Yarn Thickness", default=False,
        description="The guide's point radius (Alt+S) makes the lines thicker and thinner")
    guide_twist: bpy.props.BoolProperty(
        name="Twist the Shape", default=True,
        description="The guide's point tilt (Ctrl+T) twists the shape")

    def draw_influence(self, layout):
        col = layout.column(heading="Guide Radius", align=True)
        col.prop(self, "guide_spread")
        col.prop(self, "guide_thickness")
        layout.column(heading="Guide Tilt").prop(self, "guide_twist")


class SpiralProps(GuideProps):
    radius_start: bpy.props.FloatProperty(name="Start Radius", default=1.0, min=0.0, unit='LENGTH')
    radius_end: bpy.props.FloatProperty(name="End Radius", default=5.0, min=0.0, unit='LENGTH')
    height: bpy.props.FloatProperty(name="Height", default=0.0, unit='LENGTH',
                                    description="0 = flat spiral, other values = spring")
    turns: bpy.props.FloatProperty(name="Turns", default=3.0, min=0.1, max=200.0)
    steps: bpy.props.IntProperty(name="Points", default=128, min=8, max=4096)


class KnitProps(GuideProps):
    stitches: bpy.props.IntProperty(name="Stitches Around", default=8, min=3, max=48,
                                    description="Loops in one round")
    rows: bpy.props.IntProperty(name="Rows", default=12, min=2, max=200,
                                description="Rounds along the length")
    stitch_points: bpy.props.IntProperty(name="Points per Stitch", default=12, min=8, max=16)
    radius: bpy.props.FloatProperty(name="Radius", default=0.5, min=0.01, max=10.0, unit='LENGTH')
    length: bpy.props.FloatProperty(name="Length", default=3.0, min=0.01, max=200.0, unit='LENGTH',
                                    description="Length when no guide curve is used")
    loop_height: bpy.props.FloatProperty(
        name="Loop Overlap", default=0.8, min=0.65, max=0.95,
        description="How far each loop reaches through the row above")
    loop_depth: bpy.props.FloatProperty(
        name="Loop Depth", default=0.06, min=0.001, max=5.0, unit='LENGTH',
        description="How far the yarn moves in and out where loops cross")


def build_spiral(p, lines):
    n, out = p.steps, []
    for line in lines or [None]:
        closed = False
        if line:
            # Different radii cannot meet, so the spiral stays open on a closed guide.
            closed = line.closed and abs(p.radius_start - p.radius_end) < 1e-6
            rail = gd.rail(line, n, closed, p)
        turns = max(1, round(p.turns)) if closed else p.turns
        coords, tilts = [], []
        for i in range(n):
            t = i / n if closed else cu.param_t(i, n)
            ang = t * turns * math.tau
            r = p.radius_start + (p.radius_end - p.radius_start) * t
            if line:
                r *= rail.spread[i]
            x, y = r * math.cos(ang), r * math.sin(ang)
            coords.append(rail.points[i] + x * rail.frames[i][0] + y * rail.frames[i][1] if line
                          else Vector((x, y, t * p.height)))
            tilts.append(p.tilt_at(cu.param_t(i, n)))
        out.append((coords, tilts, rail.thick if line else [1.0] * n, closed))
    return out


LOOP_WIDTH = 0.2    # sideways swing in stitches: makes the loops omega-shaped


def build_knit(p, lines):
    """One yarn winding round the tube. Legs lie outside (the V of plain
    knitting), loop heads and feet inside, so each loop passes through the one a row below (stockinette)."""
    out = []
    total = p.stitches * p.rows * p.stitch_points
    for line in lines or [None]:
        closed = bool(line and line.closed)
        if line:
            m = max(64, p.rows * 4)
            pts, frames, spread, thick = gd.rail(line, m, closed, p)
        # An open tube keeps room for the loops sticking out of the end rows.
        span = p.rows if closed else p.rows + 2.0 * p.loop_height
        coords, tilts, radii = [], [], []
        for i in range(total):
            s = i / p.stitch_points                      # position in stitches
            ang = math.tau * (s + LOOP_WIDTH * math.sin(2 * math.tau * s)) / p.stitches
            along = s / p.stitches + p.loop_height * math.cos(math.tau * s)
            t = (along if closed else along + p.loop_height) / span
            r, depth = p.radius, p.loop_depth * math.cos(2 * math.tau * s)
            radii.append(1.0)
            if line:
                f = (t % 1.0) * m if closed else min(max(t, 0.0), 1.0) * (m - 1)
                a = min(int(f), m - 1)
                b = (a + 1) % m if closed else min(a + 1, m - 1)
                f -= a
                # The loops need room for the yarn: their depth goes with its thickness.
                radii[-1] = thick[a] + (thick[b] - thick[a]) * f
                r *= spread[a] + (spread[b] - spread[a]) * f
                depth *= radii[-1]
                nv = frames[a][0].lerp(frames[b][0], f).normalized()
                bv = frames[a][1].lerp(frames[b][1], f).normalized()
                x, y = (r - depth) * math.cos(ang), (r - depth) * math.sin(ang)
                coords.append(pts[a].lerp(pts[b], f) + x * nv + y * bv)
            else:
                x, y = (r - depth) * math.cos(ang), (r - depth) * math.sin(ang)
                coords.append(Vector((x, y, (t - 0.5) * p.length)))
            tilts.append(p.tilt_at(cu.param_t(i, total)))
        out.append((coords, tilts, radii, closed))
    return out


def draw_spiral(p, layout, draw_guide, has_guide):
    col = layout.column(align=True)
    names = ("radius_start", "radius_end") + (() if has_guide else ("height",)) + ("turns", "steps")
    for name in names:
        col.prop(p, name)
    draw_guide(layout)
    if has_guide:
        p.draw_influence(layout)
    p.draw_tilt(layout)


def draw_knit(p, layout, draw_guide, has_guide):
    col = layout.column(align=True)
    for name in ("stitches", "rows", "stitch_points", "radius", "loop_height", "loop_depth"):
        col.prop(p, name)
    draw_guide(layout)
    if has_guide:
        p.draw_influence(layout)
    else:
        layout.prop(p, "length")
    p.draw_tilt(layout)
