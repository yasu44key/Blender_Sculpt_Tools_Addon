"""Read a guide curve as center lines, and carry frames along them.

The evaluated mesh of a curve is only its center line while the curve has no
thickness. With bevel / extrude it is the tube's surface, and with a Mirror
modifier both halves: joining those vertices in order made strands run along the
guide and back again. So each spline is read on its own, without thickness.
"""

import math

from mathutils import Matrix, Vector
from mathutils.geometry import interpolate_bezier


def center_lines(guide, depsgraph):
    """[(world points, closed)], one entry per spline of the guide."""
    lines = _evaluated_lines(guide, depsgraph)
    if lines is None:
        ev = guide.evaluated_get(depsgraph)
        mw = ev.matrix_world if ev.is_evaluated else guide.matrix_world
        lines = [([mw @ p for p in pts], closed)
                 for pts, closed in map(spline_points, guide.data.splines)]
    return [(pts, closed) for pts, closed in lines
            if sum((b - a).length for a, b in zip(pts, pts[1:])) > 1e-9]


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
    """(local points along the spline without thickness, closed)"""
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
        return pts, closed
    if spline.type == 'NURBS':
        return _nurbs_points(spline, res), closed
    return [p.co.to_3d() for p in spline.points], closed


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


def _nurbs_points(spline, res):
    ctrl = [(p.co.to_3d() * p.co.w, p.co.w) for p in spline.points]
    n, order, closed = len(ctrl), spline.order_u, spline.use_cyclic_u
    order = min(order, n)
    bezier = spline.use_bezier_u
    if (order < 2 or (bezier and not spline.use_endpoint_u and n <= order)
            or (bezier and closed and n % (order - 1))):
        # Blender draws the control polygon when the point count does not fit.
        return [p.co.to_3d() for p in spline.points]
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
        # de Boor, on (weighted position, weight)
        d = [ctrl[(k - deg + j) % n] for j in range(order)]
        for r in range(1, order):
            for j in range(deg, r - 1, -1):
                a, b = knots[k - deg + j], knots[k + 1 + j - r]
                f = (u - a) / (b - a) if b > a else 0.0
                d[j] = (d[j - 1][0] * (1 - f) + d[j][0] * f, d[j - 1][1] * (1 - f) + d[j][1] * f)
        co, w = d[deg]
        out.append(co / w if w else co)
    return out


def resample(points, n, closed=False):
    """n points evenly spaced by arc length. A closed line does not repeat its start."""
    points = list(points)
    if closed:
        points.append(points[0])
    arcs = [0.0]
    for a, b in zip(points, points[1:]):
        arcs.append(arcs[-1] + (b - a).length)
    total = arcs[-1]
    if total < 1e-10:
        return [points[0].copy() for _ in range(n)]
    out, j = [], 0
    for k in range(n):
        target = total * k / (n if closed else n - 1)
        while j < len(arcs) - 2 and arcs[j + 1] < target:
            j += 1
        seg = arcs[j + 1] - arcs[j]
        out.append(points[j].lerp(points[j + 1], (target - arcs[j]) / seg if seg > 1e-10 else 0.0))
    return out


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
