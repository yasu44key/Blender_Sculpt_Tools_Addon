"""Flatten painted face sets and turn the borders between them into clean edges.

GUI-free. New in the Suite (replaces nothing).

Moving vertices alone cannot straighten a painted border: it zigzags along the
faces. So a plane is fitted to every painted area, the mesh is cut where the
finished surface has its edges (see Shape), and then every vertex is moved onto
that surface along one common direction, so nothing can fold over.
"""

import heapq
import itertools
import math

import bmesh
import numpy as np
from mathutils import Vector

FACE_SET = ".sculpt_face_set"
TMP = "sts_hard_edge"           # face layer: region number from 1, 0 = none, KEEP
KEEP = -1                        # painted, but not to be changed this time
MIN_FACES = 4                    # smaller islands are stray dabs: ignored
MIN_ANGLE = math.radians(5.0)    # flatter than this, the meeting line is undefined
AUTO_WIDTH = 0.1                 # width 0 = this part of the painted size
SPHERE_END = 0.985               # use a sphere up to this part of its radius
SPHERE_FIT = 0.95                # the painted area must lie within this part
OUTLINE = 6.0                    # outline 1.0 blurs the painting over this many faces
FOLDED = math.radians(150.0)     # a sharper turn between two faces is a fault
TALLER = 1.5                     # a bulge (not a hollow) can be this much taller than a sphere


class HardEdgeError(Exception):
    """The painted areas cannot be processed; the message is for the user."""


def _sphere_radius(bulge, rim):
    """Radius of the sphere that rises by `bulge` over a disc of radius `rim`."""
    return (rim * rim + bulge * bulge) / (2.0 * bulge)


def _bulge(r, rim):
    return rim * rim / (r + math.sqrt(r * r - rim * rim))


class Region:
    """One connected painted island and the plane fitted to it.

    was_bulge: the bulge it got from an earlier run (0 = flat).
    """

    def __init__(self, faces, was_bulge=0.0):
        areas = np.array([f.calc_area() for f in faces])
        normals = np.array([f.normal[:] for f in faces])
        centers = np.array([f.calc_center_median()[:] for f in faces])
        self.area = float(areas.sum())
        if self.area <= 0.0:
            raise HardEdgeError("The painted area is empty")
        self.points, all_areas, all_normals = centers, areas, normals
        # Mostly flat already (the tool was used before): fit the flat part
        # only, so that an existing bevel does not tilt the plane.
        middle = np.array([_weighted_median(normals[:, k], areas) for k in range(3)])
        flat = normals @ middle > math.cos(math.radians(1.0)) * max(np.linalg.norm(middle), 1e-12)
        if areas[flat].sum() > self.area * 0.5:
            areas, normals, centers = areas[flat], normals[flat], centers[flat]
        normal = (normals * areas[:, None]).sum(axis=0)
        length = np.linalg.norm(normal)
        if length < areas.sum() * 0.05:
            raise HardEdgeError("A painted area wraps around too far to be flattened")
        self.normal = normal / length
        self.center = (centers * areas[:, None]).sum(axis=0) / areas.sum()
        self.weights = all_areas * np.clip(all_normals @ self.normal, 0.0, None)
        if was_bulge:
            # The middle of a dome lies above its base plane: go back down,
            # or the area would rise with every run.
            self.center = (self.points * self.weights[:, None]).sum(axis=0) / self.weights.sum()
            rho, rim, _long, _stretch = self.spread()
            r, tall = max(rim * 1.02, rho.max() / SPHERE_FIT), 1.0
            if abs(was_bulge) < _bulge(r, rim):
                r = _sphere_radius(abs(was_bulge), rim)
            else:
                tall = abs(was_bulge) / _bulge(r, rim)    # see Shape.curve()
            rise = np.sqrt(r * r - rho ** 2) - math.sqrt(r * r - rim * rim)
            self.center = self.center - self.normal * (
                math.copysign(tall, was_bulge) * (rise @ self.weights) / self.weights.sum())

    def spread(self):
        """Ellipse of the size, direction and proportions of the area.

        Returns (distance of every face from the middle, half the short side,
        long direction, long / short). The distances along the long direction
        are divided by long / short: the ellipse seen as a circle.
        """
        x = self.points - self.center
        x = x - np.outer(x @ self.normal, self.normal)
        size, axes = np.linalg.eigh((x * self.weights[:, None]).T @ x / self.weights.sum())
        # size[0] belongs to the normal; a filled ellipse has (half side)^2 / 4
        rim, stretch = 2.0 * math.sqrt(size[1]), math.sqrt(size[2] / size[1])
        along = x @ axes[:, 2]
        rho = np.sqrt(np.clip((x ** 2).sum(axis=1) - along ** 2 * (1.0 - stretch ** -2), 0.0, None))
        return rho, rim, axes[:, 2], stretch


def _weighted_median(values, weights):
    order = np.argsort(values)
    total = np.cumsum(weights[order])
    return values[order][np.searchsorted(total, total[-1] * 0.5)]


class Shape:
    """The finished surface of touching regions, as heights over a base plane.

    Seen along one common direction, every plane is a linear height a.p + c
    over 2D points p. The surface takes the lowest plane at a ridge and the
    highest in a valley, so where three planes meet there is a corner by
    itself, and four planes that miss each other get a short edge.

    A "cell" is where one plane is used. Cells 0..n-1 are the regions; a bevel
    adds one cell for the strip of each edge (`strips`: cell -> (i, j)).

    A region with a bulge uses a sphere, stretched along the area if that is
    long, instead of its plane (`curves`: see curve()). Everything else stays the same,
    only that the borders are then curved.
    """

    def __init__(self, regions):
        self.n = len(regions)
        self.normals = np.array([r.normal for r in regions])
        self.up = self._common_direction()
        side = np.eye(3)[np.argmin(np.abs(self.up))]
        x = np.cross(self.up, side)
        x /= np.linalg.norm(x)
        self.base = np.array([x, np.cross(self.up, x)])
        self.origin = np.mean([r.center for r in regions], axis=0)
        self.centers = np.array([r.center - self.origin for r in regions])
        self.planes = np.array([self._heights(n, n @ c) for n, c in zip(self.normals, self.centers)])
        self.tree = [(None, 0)]
        self.strips, self.levels, self.curves = {}, {}, {}
        self.edges = {}    # region -> (points along its edges, its slopes there)
        self.tracks = {}    # (region, region) -> points along the edge between them
        self.bends, self.soft = {}, {}    # radius of each curved region; strips between those
        self.radius, self.half = 0.0, 0.0
        self._last, self.spacing = None, 0.0
        self.style = 'SHARP'

    def _common_direction(self):
        up = self.normals.sum(axis=0)
        best, best_low = None, 0.0
        for i in range(400):
            length = np.linalg.norm(up)
            if length > 1e-9:
                up = up / length
                low = (self.normals @ up).min()
                if low > best_low + 1e-9:
                    best, best_low = up, low
            up = up + self.normals[np.argmin(self.normals @ up)] / (i + 2.0)
        if best_low < 0.1:
            raise HardEdgeError("The painted areas wrap around too far: paint fewer at a time")
        return best

    def _heights(self, normal, d):
        """Plane normal.x = d as (a0, a1, c): height a.p + c."""
        return np.append(-(self.base @ normal), d) / (normal @ self.up)

    def flat(self, co):
        return (co - self.origin) @ self.base.T

    def solid(self, p, height):
        return self.origin + p @ self.base + height[:, None] * self.up

    # -- which plane is used where

    def values(self, p):
        """Height of every cell at the points."""
        z = p @ self.planes[:, :2].T + self.planes[:, 2]
        for k in (*self.curves, *self.soft):
            z[:, k] = self.value(p, k)
        return z

    def value(self, p, k):
        """Height of one cell at the points."""
        if k in self.soft:
            return self._soft_strip(p, k)[0]
        if k not in self.curves:
            return p @ self.planes[k, :2] + self.planes[k, 2]
        q, top, deep, tilt, metric = self.curves[k]
        d = p - q
        rho = np.sqrt(((d @ metric) * d).sum(axis=1))
        end = math.sqrt(1.0 - SPHERE_END ** 2)
        # Straight on beyond the usable part, so that it is defined everywhere
        return top + d @ tilt + deep * np.where(
            rho < SPHERE_END, np.sqrt(np.clip(1.0 - rho ** 2, 0.0, None)),
            end - (rho - SPHERE_END) * SPHERE_END / end)

    def slopes(self, p, cell):
        """Gradient of the height of the given cell (one, or one per point)."""
        if np.ndim(cell) == 0:
            return self._slope(p, int(cell))
        g = self.planes[cell, :2].copy()
        for k in (*self.curves, *self.soft):
            mine = cell == k
            if mine.any():
                g[mine] = self._slope(p[mine], k)
        return g

    def _slope(self, p, k):
        if k in self.soft:
            return self._soft_strip(p, k, True)[0]
        if k not in self.curves:
            return np.broadcast_to(self.planes[k, :2], (len(p), 2))
        q, _top, deep, tilt, metric = self.curves[k]
        d = (p - q) @ metric
        rho = np.sqrt((d * (p - q)).sum(axis=1))
        used = np.minimum(rho, SPHERE_END)
        return tilt - d * (deep * used / np.sqrt(1.0 - used ** 2) / np.maximum(rho, 1e-12))[:, None]

    def curve(self, k, region, bulge, share=1.0):
        """Give region k a rounded surface; its middle is `bulge` above the plane (< 0: below).

        It is a sphere for a round area. For a long one the sphere is
        stretched along it, so that the rim stays at the height of the plane
        all around. Higher than the smallest sphere that covers the area, it
        is stretched along `up`, up to TALLER; hollows are not, their rims
        would become ragged. Returns the bulge really used.
        share: 1 = stretched as much as the area
        is, 0 = always a sphere.

        Seen along `up`, with d = point - q, the height is
        top + tilt.d + deep * sqrt(1 - d.metric.d); stored in `curves`.
        """
        rho, rim, along, long = region.spread()
        stretch = long ** share
        # This keeps the average height, so that Region(was_bulge) stays right
        rim *= math.sqrt((long * long / (stretch * stretch) + 1.0) / 2.0)
        size = abs(bulge)
        if size < rim * 1e-5:
            return 0.0
        sign, points = math.copysign(1.0, bulge), self.flat(region.points)
        form = np.eye(3) - np.outer(along, along) * (1.0 - stretch ** -2)

        def reach(r):
            """From radius r on, the first that covers the area: (radius, its curve)."""
            for _ in range(400):
                middle = self.centers[k] - region.normal * sign * math.sqrt(r * r - rim * rim)
                q = self.base @ middle
                fu = form @ self.up
                uu = self.up @ fu
                side = self.base @ fu
                metric = (self.base @ form @ self.base.T - np.outer(side, side) / uu) / (r * r)
                d = points - q
                if np.einsum('ij,jk,ik->i', d, metric, d).max() <= SPHERE_FIT ** 2:
                    return r, (q, middle @ self.up, sign * r / math.sqrt(uu), -side / uu, metric)
                r *= 1.02
            raise HardEdgeError("The painted areas wrap around too far: paint fewer at a time")

        # the smallest sphere = the highest one
        r, curve = reach(max(rim * 1.02, rho.max() / SPHERE_FIT if share == 1.0 else 0.0))
        found, tall = _bulge(r, rim), 1.0
        if size < found:
            r, curve = reach(max(r, _sphere_radius(size, rim)))
            found = _bulge(r, rim)
        elif bulge > 0.0:
            # Multiply the height over the plane
            tall = min(size / found, TALLER)
            q, top, deep, tilt, metric = curve
            slope, level = self.planes[k, :2], self.planes[k, :2] @ q + self.planes[k, 2]
            curve = (q, level + tall * (top - level), tall * deep, slope + tall * (tilt - slope), metric)
            found *= tall
        self.curves[k] = curve
        self.bends[k] = sign * r / tall ** 2
        return sign * found

    @staticmethod
    def _use(op, z, cell, other, k):
        take = other < z if op == 'MIN' else other > z
        return np.where(take, other, z), np.where(take, k, cell)

    def cells(self, p, tree=None):
        """(cell, height) at the points."""
        z = self.values(p)
        tree = tree or self.tree
        k = tree[0][1]
        height, cell = z[:, k], np.full(len(p), k)
        for op, k in tree[1:]:
            height, cell = self._use(op, height, cell, z[:, k], k)
        return cell, height

    def fit(self, p, painted, area, touching):
        """Find the ridges and valleys that agree best with the painting.

        Returns the part of the area that keeps its painted owner (0..1).
        """
        if self.n == 1:
            return 1.0
        z = self.values(p)
        states = [([(None, i)], z[:, i], np.full(len(p), i)) for i in range(self.n)]
        for _ in range(self.n - 1):
            found = []
            for tree, height, cell in states:
                used = {k for _op, k in tree}
                for k in range(self.n):
                    if k in used or not any((min(k, u), max(k, u)) in touching for u in used):
                        continue
                    known = np.isin(painted, list(used | {k}))
                    for op in ('MIN', 'MAX'):
                        h, c = self._use(op, height, cell, z[:, k], k)
                        found.append((area[known & (c == painted)].sum() / area[known].sum(),
                                      tree + [(op, k)], h, c))
            found.sort(key=lambda s: -s[0])
            states = [s[1:] for s in found[:40]]
        self.tree, _height, cell = states[0]
        for i in range(self.n):
            mine = painted == i
            if area[mine & (cell == i)].sum() < area[mine].sum() * 0.4:
                raise HardEdgeError("The finished areas do not meet near the painted borders")
        return float(area[cell == painted].sum() / area.sum())

    # -- bevels

    def bevel(self, style, width, pairs):
        """Add the strips; `pairs`: regions that share an edge -> points along it."""
        if style == 'SHARP' or not pairs or width <= 0.0:
            return
        ops = {op for op, _k in self.tree[1:]}
        if len(ops) > 1:
            raise HardEdgeError("Ridges and valleys meet here: only Sharp Edge can be used")
        op = ops.pop()
        if self.curves:
            self._soft_bevel(style, width * 0.5, pairs, op)
            return
        sine = {}
        half = width * 0.5
        rooms = {}
        for i, j in pairs:
            ni, nj = self.normals[i], self.normals[j]
            split = (ni - nj) / np.linalg.norm(ni - nj)
            point = self._line_point(i, j)
            sine[i, j] = math.sqrt(max((1.0 - ni @ nj) / 2.0, 1e-12))
            rooms[i, j] = 0.9 * min(abs(split @ (self.centers[i] - point)),
                                    abs(split @ (self.centers[j] - point)))
        if style == 'CHAMFER':
            half = min(half, min(rooms.values()))
            halves = dict.fromkeys(pairs, half)
        else:
            # One ball radius for all edges, so that corners become part of a ball
            widest = max(sine.values())
            self.radius = min(half / widest, min(rooms[e] / sine[e] for e in pairs))
            halves = {e: self.radius * sine[e] for e in pairs}
            half = self.radius * widest
        self.half, self.style = half, style
        planes, tree = list(self.planes), list(self.tree)
        inward = -1.0 if op == 'MIN' else 1.0
        for (i, j), h in halves.items():
            normal = self.normals[i] + self.normals[j]
            normal /= np.linalg.norm(normal)
            depth = h * sine[i, j] / math.sqrt(1.0 - sine[i, j] ** 2)
            k = len(planes)
            planes.append(self._heights(normal, normal @ self._line_point(i, j) + inward * depth))
            tree.append((op, k))
            self.strips[k] = (i, j)
            # Lines along the strip, as values of (height i - height j)
            line = self.planes[i] - self.planes[j]
            edge = self._level_at(planes[i], planes[k], line)
            cuts = [0.0]
            if style == 'ROUND':
                top = math.asin(sine[i, j])
                t = math.sin(top * 0.5) / math.sin(top)
                cuts = [-edge * t, 0.0, edge * t]
            self.levels[k] = (line, cuts)
        self.planes, self.tree = np.array(planes), tree

    def _soft_bevel(self, style, half, pairs, op):
        """bevel() where areas are curved: the angle changes along the edge."""
        sine, rooms = {}, {}
        tops = self.solid(self.flat(self.centers + self.origin),
                          self.values(self.flat(self.centers + self.origin))[np.arange(self.n), np.arange(self.n)])
        for (i, j), p in pairs.items():
            ni, nj = self._normals(p, i), self._normals(p, j)
            s = np.sqrt(np.clip((1.0 - np.einsum('ij,ij->i', ni, nj)) / 2.0, 1e-12, 1.0))
            sine[i, j] = float(np.percentile(s, 90))
            co = self.solid(p, self.values(p)[:, i])
            rooms[i, j] = 0.9 * min(float((np.linalg.norm(co - tops[k], axis=1) * np.sqrt(1.0 - s ** 2)).min())
                                    for k in (i, j))
        if style == 'CHAMFER':
            half = min(half, min(rooms.values()))
        else:
            widest = max(sine.values())
            self.radius = min(half / widest, min(rooms[e] / sine[e] for e in pairs))
            # The ball must be rounder than the areas on the side where it rolls
            inside = 1.0 if op == 'MIN' else -1.0
            for k in {k for pair in pairs for k in pair} & set(self.bends):
                if self.bends[k] * inside > 0.0:
                    self.radius = min(self.radius, abs(self.bends[k]) * 0.6)
            half = self.radius * widest
        # Where hollows stand almost upright at a ridge (seen along `up`) there is
        # little room; between bulges the strip gets narrow there by itself
        steep = np.inf
        for pair, p in pairs.items():
            for k in set(pair) & set(self.curves):
                if op == 'MAX' or self.bends[k] > 0.0:
                    continue
                q, _top, _deep, _tilt, metric = self.curves[k]
                d = p - q
                rho = np.sqrt(((d @ metric) * d).sum(axis=1))
                room = (1.0 - rho) * rho / np.maximum(np.linalg.norm(d @ metric, axis=1), 1e-12)
                steep = min(steep, float(np.percentile(room, 10)))
        if steep < max(np.ptp(p, axis=0).max() for p in pairs.values()) * 0.004:
            self.radius = 0.0    # no room worth a bevel: stays sharp
            return
        if steep < half:
            self.radius, half = self.radius * steep / half, steep
        self.half, self.style = half, style
        self._find_edges(pairs)
        inward = -1.0 if op == 'MIN' else 1.0
        for i, j in pairs:
            k = len(self.planes)
            self.planes = np.vstack([self.planes, np.zeros(3)])
            self.tree = self.tree + [(op, k)]
            self.strips[k] = self.soft[k] = (i, j, inward)
            self.levels[k] = (None, [0.0] if style == 'CHAMFER' else [-1.0, 0.0, 1.0])

    def _normals(self, p, k):
        """Upward normals of region k, as (base, base, up)."""
        n = np.column_stack([-self.slopes(p, k), np.ones(len(p))])
        return n / np.linalg.norm(n, axis=1)[:, None]

    def _find_edges(self, pairs):
        """Points along the edges of every region, with its slopes there."""
        found = {k: [] for k in range(self.n)}
        # Areas turn slowly: a narrow strip does not need more points
        self.spacing = max(self.half * 0.3, max(np.ptp(p, axis=0).max() for p in pairs.values()) / 40.0)
        for (i, j), p in pairs.items():
            for _ in range(6):
                gap = self.value(p, i) - self.value(p, j)
                slope = self._slope(p, i) - self._slope(p, j)
                step = slope * (-gap / np.maximum((slope ** 2).sum(axis=1), 1e-9))[:, None]
                size = np.linalg.norm(step, axis=1)
                p = p + step * np.minimum(1.0, self.spacing / np.maximum(size, 1e-12))[:, None]
            left, track = p, []
            while len(left):    # evenly spaced
                found[i].append(left[0])
                found[j].append(left[0])
                track.append(left[0])
                left = left[np.linalg.norm(left - left[0], axis=1) > self.spacing]
            self.tracks[i, j] = np.array(track)
        for k, points in found.items():
            if points:
                points = np.array(points)
                self.edges[k] = points, self._slope(points, k)

    def _near(self, p, points, values):
        """Average of the values at the points closest to p."""
        far = (p ** 2).sum(axis=1)[:, None] + (points ** 2).sum(axis=1) - 2.0 * p @ points.T
        weight = np.exp((far.min(axis=1)[:, None] - far) / (self.spacing * 2.0) ** 2)
        return weight @ values / weight.sum(axis=1)[:, None]

    def _away(self, p, points):
        """How much farther than a bevel reaches the points are from the edge."""
        far = (p ** 2).sum(axis=1)[:, None] + (points ** 2).sum(axis=1) - 2.0 * p @ points.T
        return np.maximum(np.sqrt(np.maximum(far.min(axis=1), 0.0)) - self.half * 2.5 - self.spacing * 1.5, 0.0)

    def _facing(self, p):
        """(heights, normals) of all regions at the points, for the strips.

        The normals are those on the closest part of the edges: beyond its
        edge a curved area can get very steep, and strips would appear
        elsewhere. One facing all across a strip also keeps it smooth. All
        regions are looked at from the same place on the edges: where two meet
        at a small angle, facings from different places would spoil it.
        """
        if self._last is not None and np.array_equal(self._last[0], p):
            return self._last[1:]
        z = np.stack([self.value(p, k) for k in range(self.n)], axis=1)
        normals = np.empty((len(p), self.n, 3))
        every = np.concatenate([points for points, _slopes in self.edges.values()])
        foot = self._near(p, every, every)
        for k in range(self.n):
            if k in self.curves and k in self.edges:
                slope = self._near(foot, *self.edges[k])
                size = np.sqrt((slope ** 2).sum(axis=1) + 1.0)
                normals[:, k] = np.column_stack([-slope, np.ones(len(p))]) / size[:, None]
            else:
                normals[:, k] = self._normals(p, k)
        self._last = p.copy(), z, normals
        return z, normals

    def _soft_strip(self, p, k, slope=False):
        """(height, level) of the strip between two regions that may be curved.

        The height equals that of region i or j just where a ball rolling
        along both touches it. Level: 0 in the middle, +-1 at the lines
        that divide a round bevel. For planes both are linear.
        slope=True: the gradients of both, taking the facing as constant.
        """
        i, j, inward = self.soft[k]
        z, normals = self._facing(p)
        zi, zj, ni, nj = z[:, i], z[:, j], normals[:, i], normals[:, j]
        li, lj = 1.0 / ni[:, 2], 1.0 / nj[:, 2]
        half_sine = np.sqrt(np.clip((1.0 - np.einsum('ij,ij->i', ni, nj)) / 2.0, 1e-12, 1.0))
        radius = self.radius if self.style == 'ROUND' else self.half / half_sine
        touch = radius * 2.0 * half_sine ** 2    # height difference there: touch * lj or li
        height = (lj * zi + li * zj + inward * touch * li * lj) / (li + lj)
        # Areas that nearly continue each other: no strip away from the edge
        height = height - inward * self._away(p, self.tracks[i, j])
        gap = (zi - zj) * -inward
        top = np.arcsin(half_sine)
        scale = np.sin(top) / np.sin(top * 0.5) / (touch * np.where(gap > 0.0, li, lj))
        if slope:
            gi, gj = self._slope(p, i), self._slope(p, j)
            return ((lj[:, None] * gi + li[:, None] * gj) / (li + lj)[:, None],
                    (gi - gj) * (-inward * scale)[:, None])
        return height, gap * scale

    def level(self, k, p, slope=True):
        """What `levels` divides strip k by, at the points: value, or (value, gradient)."""
        line = self.levels[k][0]
        if line is not None:
            value = p @ line[:2] + line[2]
            return (value, np.broadcast_to(line[:2], (len(p), 2))) if slope else value
        value = self._soft_strip(p, k)[1]
        return (value, self._soft_strip(p, k, True)[1]) if slope else value

    def _line_point(self, i, j):
        """A point (relative to origin) on the line where two planes meet."""
        a = self.normals[[i, j]]
        return np.linalg.lstsq(a, np.array([self.normals[i] @ self.centers[i],
                                            self.normals[j] @ self.centers[j]]), rcond=None)[0]

    @staticmethod
    def _level_at(plane, strip, line):
        """Value of `line` where the strip meets the plane (they are parallel)."""
        d = plane - strip
        k = np.argmax(np.abs(d[:2]))
        p = np.zeros(2)
        p[k] = -d[2] / d[k]
        return abs(line[:2] @ p + line[2])

    def height(self, p, cell, height):
        """Final heights: those of the cells, except on a round bevel."""
        if self.style != 'ROUND':
            return height
        height = height.copy()
        todo = np.isin(cell, list(self.strips))
        if todo.any():
            height[todo] = self._soft_ball(p[todo]) if self.soft else self._ball(p[todo])
        return height

    def _soft_ball(self, p):
        """_ball() where areas may be curved: with planes facing as _facing() says."""
        sign = 1.0 if self.tree[1][0] == 'MIN' else -1.0
        z, normals = self._facing(p)
        z = z * sign
        # The ball only touches regions with an edge nearby. At small angles it
        # is large, and the facing of the others is not known well enough.
        for k, (points, _slopes) in self.edges.items():
            z[:, k] += self._away(p, points)
        # Upside down for a valley: the part across `up` turns around
        normals = normals * np.array([sign, sign, 1.0])
        size = 1.0 / normals[:, :, 2]
        high, low = z.min(axis=1), (z - self.radius * size).min(axis=1)
        solvers = []
        for count in (1, 2, 3):
            for group in map(list, itertools.combinations(range(self.n), count)):
                a = normals[:, group]
                gram = a @ a.transpose(0, 2, 1)
                good = np.linalg.det(gram) > 1e-7
                gram[~good] = np.eye(count)
                # From the distances to the group to the way back onto all of its planes
                solvers.append((group, good, np.linalg.inv(gram) @ a))
        eps = self.radius * 1e-7
        for _ in range(45):
            mid = (low + high) * 0.5
            over = (mid[:, None] - z) / size + self.radius    # above the planes moved inwards
            best = np.full(len(p), np.inf)
            for group, good, back in solvers:
                way = np.einsum('ij,ijk->ik', over[:, group], back)
                inside = good & (over - np.einsum('ijk,ik->ij', normals, way) <= eps).all(axis=1)
                best = np.where(inside, np.minimum(best, np.linalg.norm(way, axis=1)), best)
            outside = best > self.radius
            high, low = np.where(outside, mid, high), np.where(outside, low, mid)
        return (low + high) * 0.5 * sign

    def _ball(self, p):
        """Height of a ball rolled along the inside of the planes.

        = the points at distance `radius` from the planes moved inwards by it.
        """
        sign = 1.0 if self.tree[1][0] == 'MIN' else -1.0    # a valley: upside down
        normals = self.normals * sign
        d = np.einsum('ij,ij->i', normals, self.centers) - self.radius
        flat, up = p @ self.base, self.up * sign
        sharp = (d + self.radius - flat @ normals.T) / (normals @ up)
        high = sharp.min(axis=1)
        low = ((d - flat @ normals.T) / (normals @ up)).min(axis=1)
        solvers = []
        for size in (1, 2, 3):
            for group in itertools.combinations(range(self.n), size):
                a = normals[list(group)]
                if np.linalg.matrix_rank(a, tol=1e-6) == size:
                    solvers.append((a, np.linalg.pinv(a), d[list(group)]))
        eps = self.radius * 1e-7
        for _ in range(45):
            mid = (low + high) * 0.5
            x = flat + mid[:, None] * up
            best = np.full(len(x), np.inf)
            for a, inverse, b in solvers:
                foot = x - (x @ a.T - b) @ inverse.T
                inside = (foot @ normals.T <= d + eps).all(axis=1)
                best = np.where(inside, np.minimum(best, np.linalg.norm(x - foot, axis=1)), best)
            outside = best > self.radius
            high, low = np.where(outside, mid, high), np.where(outside, low, mid)
        return (low + high) * 0.5 * sign

    # -- borders

    def near(self, p, tolerance):
        """For each point: the set of cells within `tolerance`, own cell first."""
        cell, _height = self.cells(p)
        result = [[int(c)] for c in cell]
        z, own = self.values(p), self.slopes(p, cell)
        for k in range(len(self.planes)):
            grad = self.slopes(p, k) - own
            size = np.linalg.norm(grad, axis=1)
            gap = z[:, k] - z[np.arange(len(p)), cell]
            close = (size > 1e-9) & (np.abs(gap) <= tolerance * size) & (cell != k)
            idx = np.nonzero(close)[0]
            if not len(idx):
                continue
            # Planes also cross where neither is used: look across the line
            step = grad[idx] * (-gap[idx] / size[idx] ** 2)[:, None]
            across = grad[idx] / size[idx][:, None] * tolerance * 0.05
            hit = np.zeros(len(idx), dtype=bool)
            for s in (-1.0, 1.0):
                hit |= self.cells(p[idx] + step + across * s)[0] == k
            for i in idx[hit]:
                result[i].append(k)
        return result

    def border(self, a, b):
        """Function: distance of points from the line where two cells meet.

        With exact=False something of the same sign, which is faster.
        """
        def distance(p, exact=True):
            gap = self.value(p, a) - self.value(p, b)
            return gap / np.maximum(np.linalg.norm(self.slopes(p, a) - self.slopes(p, b), axis=1), 1e-9) if exact else gap
        return distance


def _bisect(shape, faces, distance, tolerance):
    """Cut faces where distance(points) = 0; return all resulting faces.

    Not bmesh.ops.bisect_plane: every call of it costs time for the whole
    mesh, and one corner takes dozens of cuts of a few faces each.
    """
    verts = list({v for f in faces for v in f.verts})
    points = _points(shape, verts)
    side, spot = dict(zip(verts, distance(points).tolist())), dict(zip(verts, points))
    cut = [e for e in {e for f in faces for e in f.edges}
           if min(side[v] for v in e.verts) < -tolerance and max(side[v] for v in e.verts) > tolerance]
    if cut:
        a, b = (np.array([spot[e.verts[i]] for e in cut]) for i in (0, 1))
        da, db = (np.array([side[e.verts[i]] for e in cut]) for i in (0, 1))
        t = da / (da - db)
        if shape.curves:
            low, high = np.zeros(len(cut)), np.ones(len(cut))
            for _ in range(20):
                t = (low + high) * 0.5
                same = distance(a + (b - a) * t[:, None], False) * da > 0.0
                low, high = np.where(same, t, low), np.where(same, high, t)
        for e, x in zip(cut, t.tolist()):
            _edge, v = bmesh.utils.edge_split(e, e.verts[0], x)
            side[v] = 0.0
    return _divide(faces, side, tolerance)


def _divide(faces, side, tolerance):
    """Split the faces along their vertices with side = 0; return all resulting faces."""
    result = set(faces)
    for f in faces:
        loop = list(f.verts)
        d = [side[v] for v in loop]
        if min(d) >= -tolerance or max(d) <= tolerance:
            continue
        on = [i for i, x in enumerate(d) if abs(x) <= tolerance]
        for i, j in itertools.combinations(on, 2):
            one, two = d[i + 1:j], d[j + 1:] + d[:i]
            # Only where the line really separates the two parts
            if one and two and (max(one) > tolerance and min(two) < -tolerance
                                or min(one) < -tolerance and max(two) > tolerance):
                new, _loop = bmesh.utils.face_split(f, loop[i], loop[j])
                result.add(new)
                break
    return result


def _points(shape, verts):
    return shape.flat(np.array([v.co[:] for v in verts]).reshape(-1, 3))


def _cut_cells(shape, faces, tolerance):
    """Cut the faces along the borders between cells and along the strips."""
    verts = list({v for f in faces for v in f.verts})
    cell = dict(zip(verts, shape.cells(_points(shape, verts))[0]))
    work = {f for f in faces if len({cell[v] for v in f.verts}) > 1}
    for _ in range(12):
        verts = list({v for f in work for v in f.verts})
        if not verts:
            break
        near = dict(zip(verts, shape.near(_points(shape, verts), tolerance * 1.001)))
        groups, again = {}, set()
        for f in work:
            sets = [near[v] for v in f.verts]
            if set.intersection(*map(set, sets)):
                continue
            again.add(f)
            pair = next(((a[0], b[0]) for a, b in itertools.combinations(sets, 2)
                         if a[0] not in b and b[0] not in a), None)
            if pair is None:
                pair = next((a[0], b[0]) for a, b in itertools.combinations(sets, 2) if a[0] != b[0])
            groups.setdefault((min(pair), max(pair)), []).append(f)
        work = set()
        for (a, b), group in groups.items():
            work |= _bisect(shape, group, shape.border(a, b), tolerance)
        if not again:
            break


def _cut_levels(shape, faces, tolerance):
    """Cut every strip along its lines."""
    if not shape.levels:
        return
    middle = shape.flat(np.array([f.calc_center_median()[:] for f in faces]))
    cell = shape.cells(middle)[0]
    for k, (_line, cuts) in shape.levels.items():
        strip = {f for f, c in zip(faces, cell) if c == k}
        for level in cuts:
            def distance(p, exact=True, k=k, level=level):
                if not exact:
                    return shape.level(k, p, False) - level
                value, slope = shape.level(k, p)
                return (value - level) / np.maximum(np.linalg.norm(slope, axis=1), 1e-9)

            verts = list({v for f in strip for v in f.verts})
            if not verts:
                break
            side = dict(zip(verts, distance(_points(shape, verts))))
            hit = [f for f in strip if min(side[v] for v in f.verts) < -tolerance
                   and max(side[v] for v in f.verts) > tolerance]
            if hit:
                strip |= _bisect(shape, hit, distance, tolerance)


def _snap(shape, p, tolerance):
    """Move points that lie close to borders exactly onto them.

    Returns the points and how many borders each one is on.
    """
    p = p.copy()
    rank = np.zeros(len(p), dtype=int)
    # Which lines each point belongs on: (cell, cell) or (strip, level)
    near = shape.near(p, tolerance * 1.001)
    wanted = {i: [(cells[0], k, None) for k in cells[1:]] for i, cells in enumerate(near) if len(cells) > 1}
    for k, (_line, cuts) in shape.levels.items():
        mine = np.array([i for i, cells in enumerate(near) if k in cells], dtype=int)
        if not len(mine):
            continue
        value, slope = shape.level(k, p[mine])
        level = np.array(cuts)[np.argmin(np.abs(value[:, None] - np.array(cuts)), axis=1)]
        close = np.abs(value - level) <= tolerance * 1.001 * np.linalg.norm(slope, axis=1)
        for i, x in zip(mine[close].tolist(), level[close].tolist()):
            wanted.setdefault(i, []).append((k, None, x))
    if not wanted:
        return p, rank

    for i, lines in wanted.items():
        rank[i] = len(lines)
    for turn in range(5 if shape.curves else 1):    # curved borders: a few more steps
        rows = _lines_at(shape, p, wanted)
        for i in list(wanted):
            line = np.array(rows[i])
            step = np.linalg.lstsq(line[:, :2], -line[:, 2], rcond=1e-3)[0]
            if turn == 0 and np.linalg.norm(step) > tolerance * 2.5:    # the corner itself is farther away
                k = np.argmin(np.abs(line[:, 2]))
                step = line[k, :2] * -line[k, 2]
                wanted[i] = [wanted[i][k]]
            elif turn and np.linalg.norm(step) > tolerance:
                del wanted[i]
                continue
            p[i] += step
    if shape.curves and shape.n > 2:
        _snap_corners(shape, p, rank, tolerance)
    return p, rank


def _lines_at(shape, p, wanted):
    """The wanted lines near each point: point -> rows (direction, signed distance)."""
    groups = {}
    for i, lines in wanted.items():
        for place, line in enumerate(lines):
            groups.setdefault(line, []).append((i, place))
    rows = {i: [None] * len(lines) for i, lines in wanted.items()}
    for (a, b, level), members in groups.items():
        q = p[[i for i, _place in members]]
        if level is None:
            value, slope = shape.value(q, a) - shape.value(q, b), shape.slopes(q, a) - shape.slopes(q, b)
        else:
            value, slope = shape.level(a, q)
            value = value - level
        size = np.maximum(np.linalg.norm(slope, axis=1), 1e-12)
        for (i, place), row in zip(members, np.column_stack([slope / size[:, None], value / size])):
            rows[i][place] = row
    return rows


def _snap_corners(shape, p, rank, tolerance):
    """Curved borders are cut in straight pieces, which can miss the corner
    where three of them meet. Move the nearest border point onto each."""
    border = np.nonzero(rank == 1)[0]
    if not len(border):
        return
    gap = np.abs(shape.values(p[border]) - shape.cells(p[border])[1][:, None]) < tolerance * 5.0
    there = p[rank > 1]
    for three in itertools.combinations(range(gap.shape[1]), 3):
        mine = border[gap[:, three].all(axis=1)]
        if not len(mine):
            continue
        start = q = p[mine]
        for _ in range(8):
            z = [shape.value(q, k) for k in three]
            g = [shape.slopes(q, k) for k in three]
            a = np.stack([g[0] - g[1], g[0] - g[2]], axis=1)
            good = np.abs(np.linalg.det(a)) > 1e-9
            rest = np.stack([z[1] - z[0], z[2] - z[0]], axis=1)
            q = q[good] + np.linalg.solve(a[good], rest[good][:, :, None])[:, :, 0]
            mine, start = mine[good], start[good]
            close = np.linalg.norm(q - start, axis=1) <= tolerance
            mine, start, q = mine[close], start[close], q[close]
            if not len(mine):
                break
        if not len(mine):
            continue
        off = np.abs(shape.values(q)[:, three] - shape.cells(q)[1][:, None]).max(axis=1)
        far = np.where(off < tolerance * 1e-3, np.linalg.norm(q - start, axis=1), np.inf)
        k = np.argmin(far)
        if np.isfinite(far[k]) and (not len(there) or
                                    np.linalg.norm(there - q[k], axis=1).min() > tolerance * 0.01):
            p[mine[k]], rank[mine[k]] = q[k], 2


def _unfold(faces, spot, rank, reach, limit, thin):
    """Repair faces that snapping folded or squashed (next to corners).

    Moves one of their vertices onto a neighbour, which _weld() then joins,
    if that makes no other face around it worse.
    """
    def quality(f, moved=None, to=None):
        """Smallest corner turn: negative where the outline folds back.

        Threadlike faces count as bad too: on a round bevel they would stand up.
        """
        q = []
        for v in f.verts:
            x, y = spot[to if v is moved else v]
            if not q or q[-1] != (x, y):
                q.append((x, y))
        if len(q) > 1 and q[0] == q[-1]:
            q.pop()
        if len(q) < 3:
            return 0.0    # collapsed: disappears in _weld()
        turns = [(b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])
                 for a, b, c in zip(q[-1:] + q[:-1], q, q[1:] + q[:1])]
        return min(turns) if max(turns) > thin else -math.inf

    inside = set(faces)
    bad = [f for f in faces if any(rank[v] for v in f.verts) and quality(f) < -limit]
    for _ in range(6):
        left = []
        for f in bad:
            now = quality(f)
            if now >= -limit:
                continue
            options = []
            for e in f.edges:
                length = np.linalg.norm(spot[e.verts[0]] - spot[e.verts[1]])
                if 0.0 < length < reach:
                    a, b = e.verts
                    options += [(length, a, b)] if rank[a] <= rank[b] else []
                    options += [(length, b, a)] if rank[b] <= rank[a] else []
            for _length, a, b in sorted(options, key=lambda o: o[0]):
                if quality(f, a, b) > now and all(
                        (x := quality(g, a, b)) >= -limit or x >= quality(g)
                        for g in a.link_faces if g in inside):
                    spot[a], rank[a] = spot[b], rank[b]
                    break
            if quality(f) < -limit:
                left.append(f)
        if not left:
            break
        bad = left


def _weld(bm, rank, distance):
    """Join vertices that ended up on the same spot (at corners)."""
    root = {}

    def find(v):
        while v in root:
            v = root[v]
        return v

    for e in {e for v in rank for e in v.link_edges}:
        a, b = e.verts
        if a in rank and b in rank and (a.co - b.co).length < distance:
            a, b = find(a), find(b)
            if a != b:
                if rank[a] > rank[b]:    # the one at the corner stays
                    a, b = b, a
                root[a] = b
    if root:
        bmesh.ops.weld_verts(bm, targetmap={v: find(v) for v in root})


def _islands(bm, layer, unpainted):
    """Connected painted areas of one face set (mirrored strokes give two)."""
    seen = set()
    islands = []
    for seed in bm.faces:
        number = seed[layer]
        if number == unpainted or number <= 0 or seed in seen:
            continue
        seen.add(seed)
        faces, stack = [], [seed]
        while stack:
            f = stack.pop()
            faces.append(f)
            for e in f.edges:
                for g in e.link_faces:
                    if g not in seen and g[layer] == number:
                        seen.add(g)
                        stack.append(g)
        if len(faces) >= MIN_FACES:
            islands.append(faces)
    return islands


def _spread(outer, start, rim, fade=False):
    """Smoothest values on `outer` that meet the fixed ones in `rim`.

    start / rim: {vertex: Vector}. With fade, everything beyond `outer` is
    fixed at zero; otherwise the outer end is free.

    Solves the graph Laplace equation (conjugate gradients). Copying the
    nearest offset, or a few rounds of averaging, leaves radial streaks.
    """
    index = {v: i for i, v in enumerate(outer)}
    n = len(outer)
    src, dst = [], []
    degree, rhs = np.zeros(n), np.zeros((n, 3))
    for v, i in index.items():
        for e in v.link_edges:
            o = e.other_vert(v)
            if o in index:
                src.append(i)
                dst.append(index[o])
            elif o in rim:
                rhs[i] += rim[o]
            elif not fade:
                continue
            degree[i] += 1.0
    src, dst = np.array(src, dtype=int), np.array(dst, dtype=int)

    def apply(x):
        return x * degree[:, None] - np.stack(
            [np.bincount(src, x[dst, k], n) for k in range(3)], axis=1)

    x = np.array([start[v][:] for v in outer])
    r = rhs - apply(x)
    z = r / degree[:, None]
    p, rz = z, (r * z).sum()
    stop = max((rhs * rhs).sum(), 1e-30) * 1e-8
    for _ in range(1000):
        if (r * r).sum() <= stop:
            break
        ap = apply(p)
        step = rz / (p * ap).sum()
        x, r = x + step * p, r - step * ap
        z = r / degree[:, None]
        rz, old = (r * z).sum(), rz
        p = z + p * (rz / old)
    return {v: Vector(x[i]) for v, i in index.items()}


def _sorted_faces(bm, tmp, layer, numbers, unpainted):
    """Faces of every region; also writes the face-set numbers to match."""
    islands = [[] for _ in numbers]
    for f in bm.faces:
        if f[tmp] > 0:
            islands[f[tmp] - 1].append(f)
            f[layer] = numbers[f[tmp] - 1]
        elif not f[tmp] and f[layer] in numbers:
            f[layer] = unpainted
    return islands


def _absorb_specks(bm, tmp, painted):
    """Give tiny gaps and stray dabs inside a painted area to that area."""
    limit = max(8, painted // 500)
    seen = set()
    for seed in bm.faces:
        if seed[tmp] or seed in seen:
            continue
        seen.add(seed)
        faces, stack, around = [], [seed], {}
        while stack:
            f = stack.pop()
            faces.append(f)
            for e in f.edges:
                for g in e.link_faces:
                    if g[tmp] > 0:
                        around[g[tmp]] = around.get(g[tmp], 0) + 1
                    elif not g[tmp] and g not in seen:
                        seen.add(g)
                        stack.append(g)
        if around and len(faces) <= limit:
            owner = max(around, key=around.get)
            for f in faces:
                f[tmp] = owner


def _smooth_outline(tmp, layer, islands, which, strength):
    """Even out the zigzag between painted regions and the unpainted faces.

    islands: {region number: faces} of regions that touch; which: those of them
    whose outline may change. The painting is blurred over a few faces and its
    middle value is the new outline: the faces are cut there, so none get
    distorted. That value is chosen so that the painted area keeps its size.
    """
    count = {k: len(islands[k]) for k in which}
    seeds, beside = set(), set()
    for k in which:
        for f in islands[k]:
            seeds.update(v for v in f.verts if any(not g[tmp] for g in v.link_faces))
            beside.update(g[layer] for e in f.edges for g in e.link_faces if g[tmp] == KEEP)
    if not seeds or strength <= 0.0:
        return

    def other(f):
        """Painted, belongs to the same whole, and stays as it is."""
        return f[tmp] in islands and f[tmp] not in which or f[tmp] == KEEP and f[layer] in beside

    # In faces: how far the blur reaches. Less for areas of few faces
    sigma = min(strength * OUTLINE, math.sqrt(min(count.values())) * 0.12)

    band = list(seeds)
    index = {v: i for i, v in enumerate(band)}
    ring = band
    for _ in range(math.ceil(sigma * 3.0) + 2):
        ring = list({o for v in ring for e in v.link_edges for o in e.verts if o not in index})
        index.update((v, len(band) + i) for i, v in enumerate(ring))
        band += ring
    area = np.array([sum(f.calc_area() for f in v.link_faces) for v in band])
    values = np.array([[sum(f[tmp] in which for f in v.link_faces), sum(map(other, v.link_faces))]
                       for v in band]) / np.array([[max(len(v.link_faces), 1)] for v in band])
    target = (values.sum(axis=1) * area).sum()
    links = [(i, index[o]) for v, i in index.items() for e in v.link_edges
             for o in (e.other_vert(v),) if o in index]
    src, dst = np.array(links).T
    degree = np.bincount(src, minlength=len(band))
    for _ in range(max(round(4.0 * sigma ** 2), 1)):
        values = 0.5 * (values + np.stack([np.bincount(src, x[dst], len(band)) / degree for x in values.T], axis=1))
    value = values.sum(axis=1)
    order = np.argsort(-value)
    middle = value[order][min(np.searchsorted(np.cumsum(area[order]), target), len(band) - 1)]
    side = dict(zip(band, (value - min(max(middle, 0.35), 0.65)).tolist()))

    # Only where the outline is that of `which`
    own = dict(zip(band, (values[:, 0] - values[:, 1]).tolist()))
    faces = {f for v in band for f in v.link_faces if (not f[tmp] or f[tmp] in which)
             and all(o in side for o in f.verts) and sum(own[o] for o in f.verts) >= 0.0}
    left = {}
    for f in faces:
        if f[tmp] and sum(side[v] for v in f.verts) < 0.0:
            left[f[tmp]] = left.get(f[tmp], 0) + 1
    if any(n > count[k] * 0.3 for k, n in left.items()):
        return    # too thin to be blurred

    def crossing():
        found = {e for f in faces for e in f.edges if side[e.verts[0]] * side[e.verts[1]] < 0.0}
        return [e for e in found if all(g in faces for g in e.link_faces)]

    # The closer end of every edge moves onto the line: hardly any new faces
    move = {}
    for e in crossing():
        a, b = e.verts
        t = side[a] / (side[a] - side[b])
        for v, o, x in ((a, b, t), (b, a, 1.0 - t)):
            if x <= 0.5 and x < move.get(v, (1.0,))[0] and not v.is_boundary and all(g in faces for g in v.link_faces):
                move[v] = x, v.co.lerp(o.co, x)
    for v, (_x, co) in move.items():
        v.co, side[v] = co, 0.0
    for e in crossing():
        a, b = e.verts
        _edge, v = bmesh.utils.edge_split(e, a, side[a] / (side[a] - side[b]))
        side[v] = 0.0
    faces = _divide(faces, side, 0.0)

    for f in faces:    # marks of an earlier outline
        for e in f.edges:
            if len({g[tmp] for g in e.link_faces}) > 1 and all(g in faces for g in e.link_faces):
                e.smooth = True
    # The new owners: added faces get that of a painted neighbour
    inside = {f: sum(side[v] for v in f.verts) > 0.0 for f in faces}
    for f, mine in inside.items():
        if not mine:
            f[tmp] = 0
    todo = {f for f, mine in inside.items() if mine and not f[tmp]}
    while todo:
        found = {}
        for f in todo:
            around = [g[tmp] for e in f.edges for g in e.link_faces if g[tmp] in which]
            if around:
                found[f] = max(sorted(set(around)), key=around.count)
        if not found:
            break
        for f, k in found.items():
            f[tmp] = k
        todo -= found.keys()
    # Smooth shading across the rim would show the faces as a zigzag again
    for f in inside:
        if f[tmp]:
            for e in f.edges:
                if any(not g[tmp] for g in e.link_faces):
                    e.smooth = False


def _blend_outside(moved, width, keep):
    """Offsets for the unpainted surroundings, fading out over `width`."""
    if width <= 0.0:
        return {}
    dist, offset, heap = {}, {}, []
    for i, (v, d) in enumerate(moved.items()):
        if any(e.other_vert(v) not in moved for e in v.link_edges):
            dist[v], offset[v] = 0.0, d
            heap.append((0.0, i, v))
    heapq.heapify(heap)
    count = len(moved)
    while heap:
        d0, _, v = heapq.heappop(heap)
        if d0 > dist[v]:
            continue
        for e in v.link_edges:
            o = e.other_vert(v)
            if o in moved or o in keep:
                continue
            d = d0 + e.calc_length()
            if d < width and d < dist.get(o, math.inf):
                dist[o], offset[o] = d, offset[v]
                count += 1
                heapq.heappush(heap, (d, count, o))
    outer = [v for v in dist if v not in moved]
    if not outer:
        return {}
    rim = {v: offset[v] for v in dist if v in moved}
    value = _spread(outer, offset, rim)
    # Fading by the distance itself would copy the zigzag of the painted rim
    # into the surroundings: let the weight even out in the same way.
    one = Vector((1.0, 0.0, 0.0))
    weight = _spread(outer, {v: one * (1.0 - dist[v] / width) for v in outer},
                     dict.fromkeys(rim, one), fade=True)
    result = {}
    for v in outer:
        t = min(max(weight[v].x, 0.0), 1.0)
        result[v] = value[v] * (t * t * (3.0 - 2.0 * t))
    return result


def _pairs(regions_faces, tmp):
    pairs = set()
    for i, faces in enumerate(regions_faces):
        for f in faces:
            for e in f.edges:
                for g in e.link_faces:
                    j = g[tmp] - 1
                    if j >= 0 and j != i:
                        pairs.add((min(i, j), max(i, j)))
    return sorted(pairs)


def _clusters(count, pairs):
    """Groups of regions that touch, directly or through others."""
    group = list(range(count))
    for a, b in pairs:
        old, new = group[b], group[a]
        group = [new if g == old else g for g in group]
    return [[i for i in range(count) if group[i] == g] for g in sorted(set(group))]


def _form(bm, layer, tmp, members, regions, numbers, pairs, style, width, bulges):
    """Cut one group of touching regions; return
    (moves, hard edges, number of edges, bevel width, corner ranks, welding distance, up).

    bulges: {face-set number: bulge}, updated to the values really used.
    """
    shape = Shape([regions[i] for i in members])
    place = {i: k for k, i in enumerate(members)}
    ids = {i + 1 for i in members}
    faces = [f for f in bm.faces if f[tmp] in ids]
    middle = shape.flat(np.array([f.calc_center_median()[:] for f in faces]))
    area = np.array([f.calc_area() for f in faces])
    facing = np.array([f.normal[:] for f in faces]) @ shape.up
    if shape.n > 1 and area[facing < 0.0].sum() > area.sum() * 0.02:
        raise HardEdgeError("The painted areas wrap around too far: paint fewer at a time")
    painted = np.array([place[f[tmp] - 1] for f in faces])
    touching = {(place[a], place[b]) for a, b in pairs if a in place}
    curved = {place[i]: bulges[numbers[i]] for i in members if bulges.get(numbers[i])}
    for a, b in touching:
        angle = math.acos(max(-1.0, min(1.0, float(shape.normals[a] @ shape.normals[b]))))
        if angle < MIN_ANGLE and not {a, b} & set(curved) or angle > math.pi - MIN_ANGLE:
            raise HardEdgeError("The two areas are nearly parallel: no edge to form between them")
    step = max(len(faces) // 5000, 1)
    sample = middle[::step], painted[::step], area[::step], touching
    real = {}
    if shape.n == 1 or not curved:
        shape.fit(*sample)
    else:
        # Two stretched spheres can meet in a second line, which would cut an
        # area apart. The flat areas show how well the painting can be met;
        # where the curved ones do much worse, take rounder ones (two spheres
        # always meet in a single line).
        try:
            goal = shape.fit(*sample)
        except HardEdgeError:
            goal = 0.0
        tried = []
        for share in (1.0, 0.6, 0.3, 0.0):
            for k, bulge in curved.items():
                shape.curve(k, regions[members[k]], bulge, share)
            try:
                tried.append((shape.fit(*sample), share))
            except HardEdgeError:
                continue
            if tried[-1][0] >= goal - 0.03:
                break
        good, share = max(tried, default=(0.0, 0.0))
        if not tried or good < goal - 0.08:
            raise HardEdgeError("At this height the areas run into each other without an edge")
    if curved:
        for k, bulge in curved.items():
            size = shape.curve(k, regions[members[k]], bulge, share if shape.n > 1 else 1.0)
            number = numbers[members[k]]
            real[number] = max(real.get(number, 0.0), size, key=abs)
        shape.fit(*sample)
    sharp = list(shape.tree)

    edges = list({e for f in faces for e in f.edges})
    count = {}
    verts = list({v for f in faces for v in f.verts})
    cell = dict(zip(verts, shape.cells(_points(shape, verts))[0]))
    for e in edges:
        a, b = sorted(int(cell[v]) for v in e.verts)
        if a != b:
            count.setdefault((a, b), []).append(e)
    meeting = {}
    for pair in sorted(count):
        if len(count[pair]) > 1:
            ends = [_points(shape, [e.verts[k] for e in count[pair]]) for k in (0, 1)]
            meeting[pair] = (ends[0] + ends[1]) / 2.0
    shape.bevel(style, width, meeting)

    reach = float(np.median([e.calc_length() for e in edges]))
    tolerance = reach * 0.2
    if shape.half > 0.0:
        tolerance = min(tolerance, shape.half * (0.25 if style == 'CHAMFER' else 0.1))
    if shape.n > 1:
        _cut_cells(shape, faces, tolerance)
        _cut_levels(shape, [f for f in bm.faces if f[tmp] in ids], tolerance)

    faces = [f for f in bm.faces if f[tmp] in ids]
    verts = list({v for f in faces for v in f.verts})
    p, rank = _snap(shape, _points(shape, verts), tolerance)
    spot, rank = dict(zip(verts, p)), dict(zip(verts, rank.tolist()))
    if shape.n > 1:
        _unfold(faces, spot, rank, reach, tolerance ** 2 * 0.01, reach * tolerance * 0.05)
        p = np.array([spot[v] for v in verts])
    middle = np.array([sum(spot[v] for v in f.verts) / len(f.verts) for f in faces])
    owner = shape.cells(middle, sharp)[0]
    used = dict(zip(faces, shape.cells(middle)[0]))
    for f, k in zip(faces, owner):
        f[tmp], f[layer] = members[k] + 1, numbers[members[k]]
    hard = {}
    for e in {e for f in faces for e in f.edges}:
        cells = [used.get(f) for f in e.link_faces]
        if None not in cells:
            hard[e] = shape.style != 'ROUND' and len(set(cells)) > 1
    solid = shape.solid(p, shape.height(p, *shape.cells(p)))
    moves = {v: Vector(x) - v.co for v, x in zip(verts, solid)}
    bulges.update(real)
    return (moves, hard, len(meeting), shape.half * 2.0,
            {v: r for v, r in rank.items() if r}, tolerance * 0.1, Vector(shape.up))


def _turn_up(faces, up):
    """Re-divide faces that ended up facing away from `up` with a neighbour.

    A thin triangle next to a corner can lie the right way up in the flat
    layout and still stand on its side on a round bevel. Each change is
    checked before it is made.
    """
    def lowest(loop):
        """Smallest corner turn of the outline, seen from `up`."""
        co = [v.co for v in loop]
        return min((b - a).cross(c - b).dot(up)
                   for a, b, c in zip(co[-1:] + co[:-1], co, co[1:] + co[:1]))

    result = set(faces)
    for f in [f for f in result if f.normal.dot(up) <= 0.0]:
        if not f.is_valid or f.normal.dot(up) > 0.0:
            continue
        best = None
        for e in f.edges:
            if not e.smooth or len(e.link_faces) != 2:
                continue
            g = next(x for x in e.link_faces if x is not f)
            if g not in result or len(set(f.verts) & set(g.verts)) != 2:
                continue
            # Outline of both faces together
            one, two = list(f.verts), list(g.verts)
            i = next(i for i, v in enumerate(one) if v in e.verts and one[(i + 1) % len(one)] in e.verts)
            j = next(j for j, v in enumerate(two) if v in e.verts and two[(j + 1) % len(two)] in e.verts)
            loop = [one[(i + 1 + k) % len(one)] for k in range(len(one))]
            loop += [two[(j + 2 + k) % len(two)] for k in range(len(two) - 2)]
            n = len(loop)
            choices = [(lowest(loop), None)] if n == 4 else []
            for x in range(n):
                for y in range(x + 2, n):
                    if x == 0 and y == n - 1 or {loop[x], loop[y]} == set(e.verts):
                        continue
                    choices.append((min(lowest(loop[x:y + 1]), lowest(loop[y:] + loop[:x + 1])), (loop[x], loop[y])))
            for low, cut in choices:
                if low > 0.0 and (best is None or low > best[0]):
                    best = (low, cut, g)
        if best is None:
            continue
        _low, cut, g = best
        joined = bmesh.utils.face_join([g, f], True)
        if joined is None:
            continue
        result = {x for x in result if x.is_valid} | {joined}
        if cut:
            result.add(bmesh.utils.face_split(joined, *cut)[0])
        for x in result:
            x.normal_update()
    return result


def _tidy(bm, tmp, moved, ups, distance):
    """No faces of more than four sides, no faces without area."""
    faces = [f for f in bm.faces if f[tmp] > 0 or any(v in moved for v in f.verts)]
    for _ in range(4):
        ngons = [f for f in faces if len(f.verts) > 4]
        if ngons:
            # The triangles of an n-gon keep its layer values
            out = bmesh.ops.triangulate(bm, faces=ngons)
            faces = list({f for f in faces if f.is_valid} | set(out["faces"]))
        flat = [f for f in faces if f.calc_area() < distance * distance * 1e-2]
        if not flat:
            break
        around = {g for f in flat for e in f.edges for g in e.link_faces}
        verts = {v for f in around for v in f.verts}
        bmesh.ops.dissolve_degenerate(bm, dist=distance * 0.2, edges=list({e for f in flat for e in f.edges}))
        faces = list({f for v in verts if v.is_valid for f in v.link_faces})
    bm.normal_update()
    groups = {}
    for f in bm.faces:
        if f[tmp] > 0 and f.normal.dot(ups[f[tmp]]) <= 0.0:
            groups.setdefault(f[tmp], set()).update(g for v in f.verts for g in v.link_faces)
    for number, near in groups.items():
        _turn_up({f for f in near if f.is_valid and f[tmp] == number}, ups[number])


def _choose(islands, layer, last, done, again, main, picked):
    """(face-set numbers to work on, those of them that get the new bulge).

    last > 0: that many highest numbers. The face-set brush gives every new
    stroke the next number, so these were painted last.
    last = 0: those not in `done` (flattened before). A single new one also
    takes the areas it touches, to get edges with them; these keep their
    bulge. Nothing new: `again` and `main`, the result of the previous run.
    picked: chosen by hand, used like new ones. A single one takes only the
    areas it touches that were flattened before: the others were not asked for.
    """
    numbers = sorted({faces[0][layer] for faces in islands})
    if last:
        return set(numbers[-last:]), set(numbers[-last:])
    if picked and not picked & set(numbers):
        raise HardEdgeError("The painted area is empty")    # only stray dabs
    new = set(numbers) & picked or set(numbers) - done
    if not new:
        chosen = set(numbers) & again or set(numbers)
        return chosen, chosen & main or chosen
    chosen = set(new)
    if len(new) == 1:
        for faces in islands:
            if faces[0][layer] in new:
                chosen |= {g[layer] for f in faces for e in f.edges for g in e.link_faces}
        chosen &= set(numbers) & done | new if picked else set(numbers)
    return chosen, new


def harden(bm, unpainted=1, style='SHARP', width=0.0, blend=0.3, bulge=0.0, outline=0.0,
           last=0, done=(), again=(), main=(), bulges=None, picked=()):
    """Flatten the painted face sets of a BMesh and form the edges between them.

    Which painted areas are used, see _choose(); the others are left as they are.

    outline: 0..1, how much the zigzag of the outer rim is evened out. Only of
    areas that are new or picked: repeating it would round their corners more and more.
    bulge: height of the middle over the flat area, < 0 is hollow. bulges: {number: bulge}
    from earlier runs, for areas that keep theirs.

    Returns {"regions", "creases", "width", "wanted", "numbers", "main", "bulges", "bulge"};
    "width" is the bevel really made, "wanted" the one asked for.
    raises HardEdgeError, in which case the BMesh must be thrown away.
    """
    if bm.faces.layers.int.get(FACE_SET) is None:
        raise HardEdgeError("Paint the areas to flatten with face sets first")
    bm.normal_update()
    # Add the layer before collecting faces: adding one invalidates them.
    bm.faces.layers.int.new(TMP)
    tmp, layer = bm.faces.layers.int[TMP], bm.faces.layers.int[FACE_SET]

    islands = _islands(bm, layer, unpainted)
    if not islands:
        raise HardEdgeError("Paint the areas to flatten with face sets first")
    chosen, main = _choose(islands, layer, last, set(done), set(again), set(main), set(picked))
    was = dict(bulges or {})
    for faces in islands:
        if faces[0][layer] not in chosen:
            for f in faces:
                f[tmp] = KEEP
    islands = [faces for faces in islands if faces[0][layer] in chosen]
    numbers = [faces[0][layer] for faces in islands]
    bulges = {n: bulge if n in main else was.get(n, 0.0) for n in chosen}
    for i, faces in enumerate(islands):
        for f in faces:
            f[tmp] = i + 1
    _absorb_specks(bm, tmp, sum(len(faces) for faces in islands))
    fresh = {n for n in main if n in picked or n not in done}
    islands = _sorted_faces(bm, tmp, layer, numbers, unpainted)
    if outline > 0.0 and fresh:
        for members in _clusters(len(numbers), _pairs(islands, tmp)):
            _smooth_outline(tmp, layer, {i + 1: islands[i] for i in members},
                            {i + 1 for i in members if numbers[i] in fresh}, outline)
        islands = _sorted_faces(bm, tmp, layer, numbers, unpainted)
        bm.normal_update()
    regions = [Region(faces, was.get(number, 0.0)) for faces, number in zip(islands, numbers)]

    size = math.sqrt(sum(r.area for r in regions) / len(regions))
    pairs = _pairs(islands, tmp)
    del islands  # the cuts invalidate these faces
    wanted = width or size * AUTO_WIDTH
    moved, hard, creases, used_width, welds, ups = {}, {}, 0, 0.0, [], {}
    for members in _clusters(len(regions), pairs):
        moves, marks, count, real, rank, distance, up = _form(bm, layer, tmp, members, regions, numbers,
                                                              pairs, style, wanted, bulges)
        moved.update(moves)
        hard.update(marks)
        creases += count
        welds.append((rank, distance))
        ups.update(dict.fromkeys((i + 1 for i in members), up))
        used_width = max(used_width, real)
    for e, mark in hard.items():
        e.smooth = not mark

    keep = {v for f in bm.faces if f[tmp] == KEEP for v in f.verts}
    outside = _blend_outside(moved, size * blend, keep)
    for offsets in (moved, outside):
        for v, d in offsets.items():
            v.co += d
    for rank, distance in welds:
        _weld(bm, rank, distance)

    _tidy(bm, tmp, {v for v in moved if v.is_valid}, ups,
          min(d for _rank, d in welds))
    bm.normal_update()
    bm.faces.layers.int.remove(bm.faces.layers.int[TMP])
    return {"regions": len(regions), "creases": creases, "width": used_width, "wanted": wanted,
            "numbers": sorted(chosen), "main": sorted(main), "bulges": bulges,
            "bulge": max((bulges[n] for n in main), key=abs)}


def _damage(bm, unpainted):
    """How much is folded over inside the painted areas."""
    layer = bm.faces.layers.int[FACE_SET]
    bad = 0
    for e in bm.edges:
        faces = e.link_faces
        if len(faces) > 2:
            bad += 1
        elif len(faces) == 2 and e.calc_face_angle(0.0) > FOLDED:
            # Tiny ones where a groove runs out at the rim do no harm
            bad += all(f[layer] != unpainted for v in e.verts for f in v.link_faces)
    return bad


def _hardened(mesh, options):
    """(new BMesh, info) of harden() on a copy of the mesh data."""
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        return bm, harden(bm, **options)
    except BaseException:
        bm.free()
        raise


def harden_mesh(mesh, **options):
    """harden() on mesh data. The mesh is untouched when it raises.

    A bevel between curved areas can be too wide for them in places, which
    folds the surface. Then narrower ones are tried and the best is used;
    "width" is the one really used.
    """
    unpainted = options.get("unpainted", 1)
    bm, info = _hardened(mesh, options)
    try:
        if info["width"] > 0.0 and any(info["bulges"].values()):
            bad, wide = _damage(bm, unpainted), info["width"]
            for part in (0.5, 0.25):
                if not bad:
                    break
                try:
                    other, found = _hardened(mesh, {**options, "width": wide * part})
                except HardEdgeError:
                    continue
                count = _damage(other, unpainted)
                if count < bad:
                    bm, other, bad = other, bm, count
                    info = {**found, "wanted": info["wanted"]}
                other.free()
        bm.to_mesh(mesh)
        mesh.update()
    finally:
        bm.free()
    return info
