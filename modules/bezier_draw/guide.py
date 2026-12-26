"""Read a guide curve as center lines, and carry frames along them.

The evaluated mesh of a curve is only its center line while the curve has no
thickness. With bevel / extrude it is the tube's surface, and with a Mirror
modifier both halves: joining those vertices in order made strands run along the
guide and back again. So each spline is read on its own, without thickness.
"""

import math
from typing import NamedTuple

from mathutils import Matrix, Vector
from mathutils.geometry import interpolate_bezier


class Line(NamedTuple):
    points: list
    closed: bool
    radii: list     # the guide's point radius and tilt, blended smoothly between its points
    tilts: list


def center_lines(guide, depsgraph):
    """One Line in world space per spline of the guide."""
    ev = guide.evaluated_get(depsgraph)
    data, mw = guide.data, guide.matrix_world
    if ev.is_evaluated:
        mw = ev.matrix_world
        if len(ev.data.splines) == len(data.splines):
            data = ev.data          # with animated radius / tilt
    own = [spline_points(sp) for sp in data.splines]
    lines = [ln._replace(points=[mw @ p for p in ln.points]) for ln in own]
    exact = _evaluated_lines(guide, depsgraph)
    if exact is not None and len(exact) == len(own):
        lines = [_with_points(ln, pts, closed) for ln, (pts, closed) in zip(lines, exact)]
    return [ln for ln in lines
            if sum((b - a).length for a, b in zip(ln.points, ln.points[1:])) > 1e-9]


def _with_points(line, points, closed):
    """The same radii and tilts on Blender's own points for that spline."""
    if len(points) == len(line.points):
        return line._replace(points=points, closed=closed)
    _p, radii, tilts = resample(line, len(points), closed)
    return Line(points, closed, radii, tilts)


def _smooth(xs, ys, closed, total):
    """Function through the points (xs, ys): smooth, and never beyond the values
    of the neighbouring points (monotone cubic), so a radius cannot go negative."""
    pairs = [(x, y) for i, (x, y) in enumerate(zip(xs, ys)) if i == 0 or x > xs[i - 1] + 1e-9]
    if closed and len(pairs) > 1:       # one more point on each side, across the seam
        pairs = ([(pairs[-1][0] - total, pairs[-1][1])] + pairs
                 + [(x + total, y) for x, y in pairs[:2]])
    if len(pairs) < 2:
        return lambda x: ys[0]
    xs, ys = zip(*pairs)
    n = len(xs)
    d = [(ys[i + 1] - ys[i]) / (xs[i + 1] - xs[i]) for i in range(n - 1)]
    m = [d[0]] + [2 * a * b / (a + b) if a * b > 0 else 0.0 for a, b in zip(d, d[1:])] + [d[-1]]

    def at(x):
        i = 0
        while i < n - 2 and x > xs[i + 1]:
            i += 1
        h = xs[i + 1] - xs[i]
        t = min(max((x - xs[i]) / h, 0.0), 1.0)
        return ((1 + 2 * t) * (1 - t) ** 2 * ys[i] + t * (1 - t) ** 2 * h * m[i]
                + t * t * (3 - 2 * t) * ys[i + 1] + t * t * (t - 1) * h * m[i + 1])
    return at


def _blend(pts, ctrl, step, closed):
    """Radius and tilt of every sample; control point i is sample i * step."""
    arcs = [0.0]
    for a, b in zip(pts, pts[1:]):
        arcs.append(arcs[-1] + (b - a).length)
    total = arcs[-1] + ((pts[0] - pts[-1]).length if closed and pts else 0.0)
    xs = [arcs[i * step] for i in range(len(ctrl))]
    out = []
    for name in ("radius", "tilt"):
        at = _smooth(xs, [getattr(p, name) for p in ctrl], closed, total)
        out.append([at(x) for x in arcs])
    return out


def _evaluated_lines(guide, depsgraph):
    """Center lines including hooks and shape keys; None when the evaluated
    guide is a surface (thickness, Mirror, ...) or is not evaluated at all."""
    ev = guide.evaluated_get(depsgraph)
    if not ev.is_evaluated:
        return None
    try:
        geo = ev.evaluated_geometry()
    except TypeError:       # no geometry here, e.g. rendering with the guide hidden from render
        return None
    if geo.curves is None or (geo.mesh is not None and len(geo.mesh.vertices)):
        return None
    mesh = ev.to_mesh()
    try:
        if mesh is None or not len(mesh.vertices) or len(mesh.polygons):
            return None
        mw = ev.matrix_world
        cos = [mw @ v.co for v in mesh.vertices]
        edges = {tuple(sorted(e.vertices)) for e in mesh.edges}
    finally:
        ev.to_mesh_clear()
    lines, start = [], 0
    for i in range(1, len(cos) + 1):
        if i == len(cos) or (i - 1, i) not in edges:
            closed = i - start > 2 and (start, i - 1) in edges
            lines.append((cos[start:i], closed))
            start = i
    return lines


def spline_points(spline):
    """The spline as a Line in local space, without thickness."""
    closed = spline.use_cyclic_u
    res = max(spline.resolution_u, 1)
    if spline.type == 'BEZIER':
        bps = spline.bezier_points
        pairs = list(zip(bps, bps[1:]))
        if closed and len(bps) > 1:
            pairs.append((bps[-1], bps[0]))
        pts = [bps[0].co.copy()] if len(bps) else []
        for a, b in pairs:
            pts += interpolate_bezier(a.co, a.handle_right, b.handle_left, b.co, res + 1)[1:]
        if closed and len(pts) > 1:
            pts.pop()
        return Line(pts, closed, *_blend(pts, bps, res, closed))
    if spline.type == 'NURBS':
        return _nurbs_line(spline, res)
    pts = [p.co.to_3d() for p in spline.points]
    return Line(pts, closed, *_blend(pts, spline.points, 1, closed))


def _nurbs_knots(n, order, closed, endpoint, bezier):
    """Same knot vector as Blender's calculate_knots()."""
    total = n + order + (order - 1 if closed else 0)
    inner = order - 1 if bezier else 1
    head = order - (1 if closed else 0) if endpoint else (min(2, inner) if bezier else 1)
    tail = 2 * order - 1 if closed else (order if endpoint else 0)
    knots, cur, left = [], 0.0, head
    if endpoint and closed:
        knots.append(cur)
        cur += 1.0
    while len(knots) < total - tail:
        knots.append(cur)
        left -= 1
        if left == 0:
            cur += 1.0
            left = inner
    return knots + [cur + knots[i] - knots[0] for i in range(tail)]


def _nurbs_line(spline, res):
    # x, y, z, radius and tilt times weight, then the weight itself
    ctrl = [Vector((*(c * p.co.w for c in (*p.co.xyz, p.radius, p.tilt)), p.co.w))
            for p in spline.points]
    n, order, closed = len(ctrl), spline.order_u, spline.use_cyclic_u
    order = min(order, n)
    bezier = spline.use_bezier_u
    if (order < 2 or (bezier and not spline.use_endpoint_u and n <= order)
            or (bezier and closed and n % (order - 1))):
        # Blender draws the control polygon when the point count does not fit.
        pts = [p.co.to_3d() for p in spline.points]
        return Line(pts, closed, *_blend(pts, spline.points, 1, closed))
    deg = order - 1
    knots = _nurbs_knots(n, order, closed, spline.use_endpoint_u, bezier)
    last = n + deg if closed else n
    lo, hi = knots[deg], knots[last]
    count = res * (n if closed else n - 1)
    out = []
    for s in range(count if closed else count + 1):
        u = lo + (hi - lo) * s / count
        k = deg
        while k < last - 1 and knots[k + 1] <= u:
            k += 1
        # de Boor
        d = [ctrl[(k - deg + j) % n] for j in range(order)]
        for r in range(1, order):
            for j in range(deg, r - 1, -1):
                a, b = knots[k - deg + j], knots[k + 1 + j - r]
                f = (u - a) / (b - a) if b > a else 0.0
                d[j] = d[j - 1] * (1 - f) + d[j] * f
        out.append(d[deg] / (d[deg][5] or 1.0))
    return Line([Vector(v[:3]) for v in out], closed, [v[3] for v in out], [v[4] for v in out])


def resample(line, n, closed):
    """(points, radii, tilts) at n places evenly spaced by arc length. ``closed``:
    without repeating the start; a closed line can also be walked open, back to its start."""
    points, radii, tilts = list(line.points), list(line.radii), list(line.tilts)
    if closed or line.closed:
        for seq in (points, radii, tilts):
            seq.append(seq[0])
    arcs = [0.0]
    for a, b in zip(points, points[1:]):
        arcs.append(arcs[-1] + (b - a).length)
    total = arcs[-1]
    if total < 1e-10:
        return [points[0].copy() for _ in range(n)], radii[:1] * n, tilts[:1] * n
    out, out_r, out_t, j = [], [], [], 0
    for k in range(n):
        target = total * k / (n if closed else n - 1)
        while j < len(arcs) - 2 and arcs[j + 1] < target:
            j += 1
        seg = arcs[j + 1] - arcs[j]
        f = (target - arcs[j]) / seg if seg > 1e-10 else 0.0
        out.append(points[j].lerp(points[j + 1], f))
        out_r.append(radii[j] + (radii[j + 1] - radii[j]) * f)
        out_t.append(tilts[j] + (tilts[j + 1] - tilts[j]) * f)
    return out, out_r, out_t


class Rail(NamedTuple):
    """What a generated curve needs to know about the guide at each of its steps."""
    points: list
    frames: list    # (normal, binormal)
    spread: list    # factor for the distance from the guide
    thick: list     # factor for the line thickness


def rail(line, n, closed, p):
    """Sample the guide for the settings p (GuideProps)."""
    points, radii, tilts = resample(line, n, closed)
    fr = frames(points, closed)
    if p.guide_twist:
        fr = [(nv * math.cos(a) + bv * math.sin(a), bv * math.cos(a) - nv * math.sin(a))
              for (nv, bv), a in zip(fr, tilts)]
    ones = [1.0] * n
    return Rail(points, fr, radii if p.guide_spread else ones, radii if p.guide_thickness else ones)


def _turn(a, b):
    """Rotation taking direction a to direction b."""
    axis = a.cross(b)
    if axis.length_squared < 1e-12:
        return Matrix.Identity(3)
    return Matrix.Rotation(a.angle(b), 3, axis.normalized())


def frames(points, closed=False):
    """(normal, binormal) per point with the least twist along the line. On a
    closed line the leftover twist is spread out, so the last meets the first."""
    n = len(points)
    tangents = []
    for i in range(n):
        if closed:
            v = points[(i + 1) % n] - points[i - 1]
        else:
            v = points[min(i + 1, n - 1)] - points[max(i - 1, 0)]
        tangents.append(v.normalized() if v.length_squared > 1e-12
                        else (tangents[-1] if tangents else Vector((0, 0, 1))))
    t = tangents[0]
    seed = Vector((1, 0, 0)) if abs(t.z) > 0.98 else Vector((0, 0, 1))
    normals = [t.cross(seed).cross(t).normalized()]
    for a, b in zip(tangents, tangents[1:]):
        normals.append((_turn(a, b) @ normals[-1]).normalized())
    if closed:
        end = _turn(tangents[-1], t) @ normals[-1]
        gap = math.atan2(end.cross(normals[0]).dot(t), end.dot(normals[0]))
        normals = [Matrix.Rotation(gap * i / n, 3, tangents[i]) @ nv
                   for i, nv in enumerate(normals)]
    return [(nv, tangents[i].cross(nv).normalized()) for i, nv in enumerate(normals)]
