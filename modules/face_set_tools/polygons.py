"""Turn painted face sets into a light quad mesh, one patch per face set.

New in the Suite (replaces nothing). GUI-free. Each patch: outline -> corners
-> edge counts from the wanted quad size -> quad_fill -> positions on the
painted surface. Patches made earlier never move: a new one takes over the
vertices along the outline they share.
"""

import math

import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from . import logic, quad_fill

CORNER = math.radians(50.0)   # the outline turns by more: a corner
MERGE = 0.4                   # points of the outline closer than this * size are one
MEET = 0.25                   # places where three face sets meet closer than this * size are one
SLIT = 0.5                    # a notch in the paint with a mouth narrower than this * size is closed
TAIL = 0.3                    # a thin tail of paint narrower than this * size is cut off
EVEN = 1.5                    # opposite sides get equal counts up to this ratio
ALIKE = 0.15                  # five corners: one is dropped if opposite sides then differ by less in all
MAX_VERTS = 20000             # per patch
FACE_SET_ATTR = "sts_face_set"  # on the result: which face set a face came from


class PolygonError(Exception):
    """Message for the user."""


def _get(data, name, count, kind=np.int32):
    out = np.empty(count, kind)
    data.foreach_get(name, out)
    return out


def _unit(v):
    return v / np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1e-20)


class Source:
    """The painted mesh, in world space."""

    def __init__(self, mesh, matrix):
        attr = mesh.attributes.get(logic.FACE_SET)
        if attr is None or not len(mesh.polygons):
            raise PolygonError("No face set painted here")
        m = np.array(matrix)
        co = _get(mesh.vertices, "co", len(mesh.vertices) * 3, np.float32).reshape(-1, 3)
        self.co = co @ m[:3, :3].T + m[:3, 3]
        normals = _get(mesh.vertex_normals, "vector", len(co) * 3, np.float32).reshape(-1, 3)
        self.normals = _unit(normals @ np.linalg.inv(m[:3, :3]))
        self.flip = np.linalg.det(m[:3, :3]) < 0.0
        self.numbers = _get(attr.data, "value", len(mesh.polygons))
        self.start = _get(mesh.polygons, "loop_start", len(mesh.polygons))
        self.sides = _get(mesh.polygons, "loop_total", len(mesh.polygons))
        self.vert = _get(mesh.loops, "vertex_index", len(mesh.loops))
        self.edge = _get(mesh.loops, "edge_index", len(mesh.loops))
        self.owner = np.repeat(np.arange(len(mesh.polygons)), self.sides)
        self.after = np.arange(len(mesh.loops)) + 1
        self.after[self.start + self.sides - 1] = self.start
        self.tris = _get(mesh.loop_triangles, "vertices", len(mesh.loop_triangles) * 3).reshape(-1, 3)
        self.tri_owner = _get(mesh.loop_triangles, "polygon_index", len(mesh.loop_triangles))
        # The face on the other side of each face corner's edge, -1 = none
        order = np.argsort(self.edge, kind='stable')
        e = self.edge[order]
        same = np.flatnonzero(e[1:] == e[:-1])
        self.other = np.full(len(e), -1)
        self.other[order[same]] = self.owner[order[same + 1]]
        self.other[order[same + 1]] = self.owner[order[same]]
        p = self.co[self.tris]
        tri = np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1) / 2
        self.size = np.bincount(self.tri_owner, tri, len(self.numbers))
        self._absorb_specks()
        self._areas, self._meets = {}, {}

    def meets(self, size):
        """{vertex where three or more face sets meet: the vertex to use
        instead}. Close ones become one, the same for every patch."""
        if size not in self._meets:
            pairs = np.unique(np.stack([self.vert, self.numbers[self.owner]], 1), axis=0)
            rim = np.flatnonzero(self.other < 0)   # nothing beyond counts as one more
            rim = np.unique(np.concatenate([self.vert[rim], self.vert[self.after[rim]]]))
            count = np.bincount(np.concatenate([pairs[:, 0], rim]), minlength=len(self.co))
            _n, which = np.unique(self.numbers, return_inverse=True)
            reach = MEET * min(size, math.sqrt(np.median(np.bincount(which.ravel(), self.size))))
            # Chains of close ones stay together: every patch must see the
            # points in the same order
            meets, left = {}, np.flatnonzero(count > 2).tolist()
            while left:
                group, todo = [], [left.pop()]
                while todo:
                    v = todo.pop()
                    group.append(v)
                    near = {w for w in left if np.linalg.norm(self.co[w] - self.co[v]) < reach}
                    todo += near
                    left = [w for w in left if w not in near]
                middle = self.co[group].mean(0)
                best = min(group, key=lambda v: (np.linalg.norm(self.co[v] - middle), v))
                meets.update(dict.fromkeys(group, best))
            self._meets[size] = meets
        return self._meets[size]

    def areas(self, number):
        """The connected areas of a face set, largest first."""
        if number not in self._areas:
            faces = np.flatnonzero(self.numbers == number)
            order = np.argsort(self.island[faces], kind='stable')
            groups = np.split(faces[order], np.flatnonzero(np.diff(self.island[faces][order])) + 1)
            groups.sort(key=lambda g: -self.size[g].sum())
            self._areas[number] = [Area(self, g, number) for g in groups if len(g)]
        return self._areas[number]

    def _islands(self):
        """Number the connected areas; every face gets the number of its area."""
        links = np.flatnonzero(self.other >= 0)
        a, b = self.owner[links], self.other[links]
        same = self.numbers[a] == self.numbers[b]
        a, b = a[same], b[same]
        label = np.arange(len(self.numbers))
        while True:
            low = label.copy()
            np.minimum.at(low, label[a], label[b])
            while True:   # follow to the end
                nxt = low[low]
                if np.array_equal(nxt, low):
                    break
                low = nxt
            low = low[label]
            if np.array_equal(low, label):
                return label
            label = low

    def _absorb_specks(self):
        """Stray faces, far smaller than the rest of their face set, take the
        number they touch most."""
        for _ in range(3):
            self.island = self._islands()
            size = np.bincount(self.island, self.size, len(self.numbers))
            _n, which = np.unique(self.numbers, return_inverse=True)
            largest = np.zeros(which.max() + 1)
            np.maximum.at(largest, which.ravel(), size[self.island])
            speck = size[self.island] < 0.05 * largest[which.ravel()]
            rim = np.flatnonzero(speck[self.owner] & (self.other >= 0))
            rim = rim[self.island[self.owner[rim]] != self.island[self.other[rim]]]
            if not len(rim):
                return
            votes = {}
            for i, n, solid in zip(self.island[self.owner[rim]].tolist(), self.numbers[self.other[rim]].tolist(),
                                   (~speck[self.other[rim]]).tolist()):
                votes.setdefault(i, {}).setdefault(n, 0)
                votes[i][n] += 1000 if solid else 1
            new = np.full(len(self.numbers), -1)
            for i, count in votes.items():
                new[i] = max(count, key=count.get)
            change = np.flatnonzero(speck & (new[self.island] >= 0))
            self.numbers[change] = new[self.island[change]]
        self.island = self._islands()


class Area:
    """One connected painted area: its outline, and a flat map of it."""

    def __init__(self, source, faces, number):
        self.number = number
        mine = np.zeros(len(source.numbers), bool)
        mine[faces] = True
        tris = source.tris[mine[source.tri_owner]]
        if source.flip:
            tris = tris[:, ::-1]
        p = source.co[tris]
        cross = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
        self.area = float(np.linalg.norm(cross, axis=1).sum() / 2)

        inside = np.flatnonzero(mine[source.owner])
        rim = inside[(source.other[inside] < 0) | ~mine[source.other[inside]]]
        if not len(rim) or self.area <= 0.0:
            raise PolygonError("A closed or empty area cannot be turned into polygons")
        a, b = source.vert[rim], source.vert[source.after[rim]]
        if source.flip:
            a, b = b, a
        beyond = np.where(source.other[rim] < 0, -1, source.numbers[source.other[rim]])
        loops = self._loops(a.tolist(), b.tolist(), beyond.tolist())

        def length(loop):
            q = source.co[[v for v, _n in loop]]
            return float(np.linalg.norm(q - np.roll(q, 1, 0), axis=1).sum())

        lengths = [length(loop) for loop in loops]
        longest = max(range(len(loops)), key=lambda i: lengths[i])
        # A ring cannot be one patch. Small holes are painted over.
        if any(n > 0.25 * lengths[longest] for i, n in enumerate(lengths) if i != longest):
            raise PolygonError("A ring-shaped area cannot be one patch: split it into two or more face sets")
        loop = loops[longest]
        # As painted; fit() makes the outline that is used from it
        self.painted = np.array([v for v, _n in loop])
        self.painted_co = source.co[self.painted]
        self.painted_normals = source.normals[self.painted]
        labels = [n for _v, n in loop]
        self.painted_beyond = labels   # the number on the other side of each edge, -1 = nothing
        self.painted_junctions = np.array([labels[i - 1] != labels[i] for i in range(len(labels))])
        self._fitted = None

        self.used, flat = np.unique(tris, return_inverse=True)
        self.tris = flat.reshape(-1, 3)
        self.co = source.co[self.used]
        self.surface = BVHTree.FromPolygons(self.co.tolist(), self.tris.tolist(), all_triangles=True)
        self._map = None

    def fit(self, size):
        """Make the outline for this quad size."""
        if self._fitted == size:
            return
        self._fitted = size
        keep = self._without_detours(size)
        if self._map is not None and not np.array_equal(keep, self.kept):
            self._map = None
        self.kept = keep
        self.rim = self.painted[keep]
        self.rim_normals = self.painted_normals[keep]
        self.junctions = self.painted_junctions[keep]
        self._outline(self.painted_co[keep], size)

    def _without_detours(self, size):
        """The points of the painted rim to use: without notches and thin
        tails too small for the quads, where the outline would fold over."""
        n = len(self.painted)
        co = self.painted_co
        steps = np.linalg.norm(np.roll(co, -1, 0) - co, axis=1)
        length = steps.sum()
        s = np.concatenate(([0.0], np.cumsum(steps)[:-1]))
        pick = np.unique(np.linspace(0, n - 1, min(n, 1200)).astype(int))
        p, t = co[pick], s[pick]
        far = np.sqrt(np.maximum((p * p).sum(1)[:, None] + (p * p).sum(1)[None] - 2.0 * p @ p.T, 0.0))
        along = (t[None] - t[:, None]) % length
        a, b = np.nonzero((far < SLIT * size) & (along > 2.0 * far) & (along > 0.3 * size) & (along < length / 2))
        up = self.painted_normals.mean(0)
        up = up / max(np.linalg.norm(up), 1e-20)
        gone = np.zeros(n, bool)
        # The largest first; of about equal ones that with the narrowest mouth
        for k in np.argsort(-(along[a, b] - 2.0 * far[a, b]), kind='stable')[:20000]:
            i, j = int(pick[a[k]]), int(pick[b[k]])
            if gone[i] or gone[j]:
                continue
            inner = np.arange(i + 1, j if j > i else j + n) % n
            if not len(inner) or gone[inner].any() or self.painted_junctions[inner].any():
                continue
            q = co[np.concatenate(([i], inner, [j]))] - co[i]
            area = float(np.cross(q[:-1], q[1:]).sum(0) @ up) / 2.0
            mouth, way = far[a[k], b[k]], along[a[k], b[k]]
            if -size * size < area <= 0.0 or \
                    0.0 < area < 0.5 * size * size and mouth < TAIL * size and way > 4.0 * mouth:
                gone[inner] = True
        return np.flatnonzero(~gone) if n - gone.sum() > 8 else np.arange(n)

    @staticmethod
    def _loops(a, b, beyond):
        """Closed loops [(vertex, number beyond the edge that starts there)],
        without passing any vertex twice."""
        out = {}
        for u, v, n in zip(a, b, beyond):
            out.setdefault(u, []).append((v, n))
        loops = []
        while out:
            at = next(iter(out))
            path, seen = [], {}
            while True:
                if at in seen:   # cut the closed part off
                    k = seen[at]
                    loops.append(path[k:])
                    for v, _n in path[k:]:
                        del seen[v]
                    del path[k:]
                if at not in out:
                    break
                v, n = out[at].pop()
                if not out[at]:
                    del out[at]
                seen[at] = len(path)
                path.append((at, n))
                at = v
        return [loop for loop in loops if len(loop) > 2] or loops

    def _outline(self, raw, size):
        """Smooth the zigzag of the painted rim; keep corners and the points
        where three face sets meet."""
        def smooth(pin):
            q = raw.copy()
            for _ in range(10):
                for step in (0.5, -0.53):
                    move = (np.roll(q, 1, 0) + np.roll(q, -1, 0)) / 2 - q
                    move[pin] = 0.0
                    q += step * move
            return q

        n = len(raw)
        self._measure(smooth(self.junctions) if n > 12 else raw)
        corners = self._find_corners(size)
        pin = self.junctions.copy()
        pin[[i for i, _t in corners]] = True
        self._measure(smooth(pin) if n > 12 else raw)
        self.corners = corners

    def _measure(self, line):
        self.line = line
        steps = np.linalg.norm(np.roll(line, -1, 0) - line, axis=1)
        self.length = float(steps.sum())
        self.s = np.concatenate(([0.0], np.cumsum(steps)[:-1]))

    def at(self, s):
        """Points of the outline at these lengths along it."""
        x = np.append(self.s, self.length)
        s = np.mod(s, self.length)
        return np.stack([np.interp(s, x, np.append(self.line[:, k], self.line[0, k])) for k in range(3)], -1)

    def _find_corners(self, size):
        """[(index, turn)], turn > 0 = the area is convex there."""
        n = len(self.line)
        w = min(max(0.025 * self.length, 3.0 * self.length / n, min(0.25 * size, 0.06 * self.length)), 0.12 * self.length)
        before, after = self.at(self.s - w), self.at(self.s + w)
        a, b = self.line - before, after - self.line
        turn = np.arctan2(np.linalg.norm(np.cross(a, b), axis=1), (a * b).sum(1))
        turn *= np.where((np.cross(a, b) * self.rim_normals).sum(1) < 0.0, -1.0, 1.0)
        found = []
        for i in np.argsort(-np.abs(turn), kind='stable'):
            if abs(turn[i]) < CORNER:
                break
            if all(self.gap(self.s[i], self.s[j]) > w for j, _t in found):
                found.append((int(i), float(turn[i])))
        return found

    def gap(self, a, b):
        d = abs(a - b) % self.length
        return min(d, self.length - d)

    def four(self):
        """Four places for corners on an outline without enough of its own:
        the ends of the two diagonals of the box around it."""
        q = self.line - self.line.mean(0)
        axes = np.linalg.svd(q, full_matrices=False)[2][:2]
        q = q @ axes.T
        q = q / np.maximum(np.abs(q).max(0), 1e-20)
        return sorted({float(self.s[np.argmax(q[:, 0] * x + q[:, 1] * y)])
                       for x, y in ((1, 1), (-1, 1), (-1, -1), (1, -1))})

    def flat_map(self):
        """The area spread out on a disc, its outline on the circle by length."""
        if self._map is None:
            n = len(self.used)
            pos = np.zeros((n, 2))
            rim = np.searchsorted(self.used, self.rim)
            angle = self.s / self.length * 2.0 * math.pi
            q = self.co - self.line.mean(0)
            e = np.sort(np.concatenate([self.tris[:, [0, 1]], self.tris[:, [1, 2]], self.tris[:, [2, 0]]]), 1)
            e = np.unique(e, axis=0)
            # Start from the fitting straight projection
            target = np.stack([np.cos(angle), np.sin(angle)], 1)
            fit = np.linalg.lstsq(np.c_[q[rim], np.ones(len(rim))], target, rcond=None)[0]
            pos = np.c_[q, np.ones(n)] @ fit
            pos[rim] = target
            free = np.ones(n, bool)
            free[rim] = False
            self._relax(pos, e, free)
            tree = BVHTree.FromPolygons(np.c_[pos, np.zeros(n)].tolist(), self.tris.tolist(), all_triangles=True)
            self._map = pos, tree
        return self._map

    @staticmethod
    def _relax(pos, e, free):
        """Every free point to the average of its neighbours (conjugate gradients)."""
        n = len(pos)
        degree = np.maximum(np.bincount(e.ravel(), minlength=n), 1).astype(float)

        def apply(x):
            out = degree * x
            out -= np.bincount(e[:, 0], x[e[:, 1]], n) + np.bincount(e[:, 1], x[e[:, 0]], n)
            return np.where(free, out, 0.0)

        for k in range(2):
            x = pos[:, k]
            r = -apply(x)
            d = z = r / degree
            rz = r @ z
            stop = 1e-12 * max(rz, 1e-30)
            for _ in range(600):
                if rz <= stop or rz < 1e-14:
                    break
                q = apply(d)
                step = rz / (d @ q)
                x = x + step * d
                r = r - step * q
                z = r / degree
                rz, old = r @ z, rz
                d = z + rz / old * d
            pos[:, k] = x

    def lift(self, points):
        """From the disc back to the painted surface."""
        pos, tree = self.flat_map()
        out = []
        for x, y in points:
            hit, _n, t, _d = tree.find_nearest((x, y, 0.0))
            ids = self.tris[t]
            (a, b), (c, d) = pos[ids[1]] - pos[ids[0]], pos[ids[2]] - pos[ids[0]]
            u, v = np.array(hit[:2]) - pos[ids[0]]
            det = a * d - b * c
            q = self.co[ids]
            if abs(det) < 1e-16:
                out.append(q.mean(0))
                continue
            s, t = (u * d - v * c) / det, (a * v - b * u) / det
            out.append(q[0] + s * (q[1] - q[0]) + t * (q[2] - q[0]))
        return np.array(out).reshape(-1, 3)


class Result:
    """The mesh being made. All positions in world space."""

    def __init__(self):
        self.co, self.normals = [], []
        self.faces, self.numbers = [], []
        # Made since read(): the vertex for each meeting point and the vertices
        # along each border, by the names _borders() gives them
        self.meets, self.borders = {}, {}
        self.before = set()   # face sets already there at read()

    def open_edges(self):
        edges = {(f[i - 1], f[i]) for f in self.faces for i in range(len(f))}
        return [(a, b) for a, b in edges if (b, a) not in edges]

    def fits(self, faces):
        """No edge would get a third face, and none would be turned over."""
        edges = {(f[i - 1], f[i]) for f in self.faces for i in range(len(f))}
        new = [(f[i - 1], f[i]) for f in faces for i in range(len(f))]
        return len(set(new)) == len(new) and not edges.intersection(new) and \
            all(len(set(f)) == len(f) for f in faces)


def _place(area, points):
    """Nearest places on the outline: (length along it, distance)."""
    a, step = area.line, np.roll(area.line, -1, 0) - area.line
    square = np.maximum((step * step).sum(1), 1e-20)
    where, far = [], []
    for p in points:
        t = np.clip(((p - a) * step).sum(1) / square, 0.0, 1.0)
        d = np.linalg.norm(a + t[:, None] * step - p, axis=1)
        i = int(np.argmin(d))
        where.append((area.s[i] + t[i] * math.sqrt(square[i])) % area.length)
        far.append(d[i])
    return where, far


def _borders(area, source, size):
    """The outline cut where three or more face sets meet.
    (meeting points [(length along, vertex of the source)],
     pieces [(name, from, along, (first, last meeting point), number beyond)]):
    both sides of a border give it the same name."""
    meets = source.meets(size)
    # Names and lengths from the rim as painted: the outline can differ
    # between the two sides
    at = np.flatnonzero(area.painted_junctions).tolist()
    n = len(area.painted)
    if not at:
        return [], [((int(area.painted.min()),), 0.0, area.length, None, area.painted_beyond[0])]
    where = dict(zip(area.kept.tolist(), area.s.tolist()))
    raw = area.painted_co
    steps = np.linalg.norm(np.roll(raw, -1, 0) - raw, axis=1)
    parts = []
    for a, b in zip(at, at[1:] + at[:1]):
        inner = [(a + k) % n for k in range((b - a) % n or n)]
        v, w = int(area.painted[a]), int(area.painted[b])
        short = len(at) > 1 and meets.get(v, v) == meets.get(w, w) and \
            steps[inner].sum() < 2.0 * np.linalg.norm(raw[a] - raw[b]) + 1e-9
        parts.append((a, b, v, w, min(area.painted[inner[1:]].tolist(), default=-1), short))
    # A short piece shrinks to a point: its ends are one meeting point, which
    # stands where the first of them is
    first = next((i for i, part in enumerate(parts) if not parts[i - 1][-1]), None)
    if first is None:
        return [(where[at[0]], meets.get(parts[0][2], parts[0][2]))], []
    points, pieces = [], []
    for k in range(len(parts)):
        a, b, v, w, low, short = parts[(first + k) % len(parts)]
        if not parts[(first + k) % len(parts) - 1][-1]:
            here = where[a]
            if all(meets.get(v, v) != other for _s, other in points):
                points.append((here, meets.get(v, v)))
        if not short:
            along = (where[b] - here) % area.length or area.length
            pieces.append(((min(v, w), max(v, w), low), here, along,
                           (meets.get(v, v), meets.get(w, w)), area.painted_beyond[a]))
    return points, pieces


class _Taken:
    """Vertices of earlier patches used on this outline."""

    def __init__(self, area):
        self.length = area.length
        self.at = {}       # vertex: length along the outline
        self.edges = set()  # (from, to) that are already there
        self.solid = set()  # those on borders shared exactly

    def covered(self, s):
        return any(0.0 < (s - self.at[a]) % self.length < ((self.at[b] - self.at[a]) % self.length or self.length)
                   for a, b in self.edges)


def _shared(area, result, size, join, singles, points, pieces):
    """What this outline shares with earlier patches: first the borders between
    painted face sets, exactly; then whatever lies close enough."""
    taken = _Taken(area)
    size = min(size, area.length / 4)
    for s, v in points:
        if v in result.meets:
            taken.at[result.meets[v]] = s
    done = []
    for name, start, along, _ends, beyond in pieces:
        chain = result.borders.get(name)
        if chain is None:
            # A painted neighbour still to come: nothing there can be its border
            if beyond > logic.UNPAINTED and beyond not in result.before:
                done.append((start, along))
            continue
        chain = chain[::-1]
        done.append((start, along))
        steps = [float(np.linalg.norm(result.co[a] - result.co[b])) for a, b in zip(chain, chain[1:])]
        total, way = max(sum(steps), 1e-20), 0.0
        for a, b, step in zip(chain, chain[1:], steps):
            taken.at.setdefault(a, (start + along * way / total) % area.length)
            way += step
            taken.edges.add((a, b))
        taken.at.setdefault(chain[-1], (start + along) % area.length)
    taken.solid = set(taken.at)
    if join <= 0.0:
        return taken

    reach = join * size
    edges = result.open_edges()
    ids = sorted({v for e in edges for v in e} - set(taken.at))
    if not ids:
        return taken
    co = np.array([result.co[v] for v in ids])
    low, high = area.line.min(0) - reach, area.line.max(0) + reach
    ids = [v for v, near in zip(ids, ((co >= low) & (co <= high)).all(1)) if near]
    where, far = _place(area, [result.co[v] for v in ids])
    spot = {v: (s, 0.0) for v, s in taken.at.items()}
    for v, s, d in zip(ids, where, far):
        i = np.searchsorted(area.s, s, side='right') - 1
        if d <= reach and np.dot(area.rim_normals[i], result.normals[v]) > 0.2 and \
                not any((s - a) % area.length <= b for a, b in done):
            spot[v] = s, d
    # An edge the outline runs along the other way round
    found = []
    for u, v in edges:
        if u in spot and v in spot and (v, u) not in taken.edges:
            real = float(np.linalg.norm(result.co[u] - result.co[v]))
            along = (spot[u][0] - spot[v][0]) % area.length
            if 0.3 * real < along < 2.0 * real + reach:
                middle = _place(area, [(result.co[u] + result.co[v]) / 2])[1][0]
                if middle <= reach + 0.25 * real:
                    found.append((spot[u][1] + spot[v][1], v, u))

    tiny = 1e-7 * area.length
    for _d, v, u in sorted(found):
        s, e = taken.at.get(v, spot[v][0]), taken.at.get(u, spot[u][0])
        along = (e - s) % area.length
        if along > area.length / 2 or taken.covered(s + along / 2):
            continue
        # The ends of two patches can meet in slightly the wrong order: push
        # the other one just outside
        inner = [(w, (t - s) % area.length) for w, t in taken.at.items() if w not in (u, v)]
        inner = [(w, x) for w, x in inner if 0.0 < x < along]
        slack = min(0.4 * along, reach)
        if all(min(x, along - x) <= slack and w not in taken.solid for w, x in inner):
            for w, x in inner:
                taken.at[w] = (s - tiny if x < along / 2 else e + tiny) % area.length
            taken.edges.add((v, u))
            taken.at[v], taken.at[u] = s, e
    if singles:
        for v, (s, _d) in sorted(spot.items(), key=lambda x: x[1][1]):
            if v not in taken.at and all(area.gap(s, t) > 0.7 * size for t in taken.at.values()) and \
                    not taken.covered(s):
                taken.at[v] = s
    there = set(edges)
    order = sorted(taken.at, key=taken.at.get)
    for a, b in zip(order, order[1:] + order[:1]):
        if (b, a) in there and a != b:
            taken.edges.add((a, b))
    return taken


def _share_out(total, lengths):
    """`total` edges over segments of these lengths, at least one each."""
    counts = [1] * len(lengths)
    for _ in range(total - len(lengths)):
        i = max(range(len(lengths)), key=lambda k: lengths[k] / counts[k])
        counts[i] += 1
    return counts


class _Side:
    """The outline between two corners: fixed segments (one edge that is
    already there) and free ones."""

    def __init__(self, segments, size):
        self.fixed = sum(length is None for length in segments)
        self.lengths = [length for length in segments if length is not None]
        self.count = self.fixed + sum(max(1, round(length / size)) for length in self.lengths)
        self.least = self.fixed + len(self.lengths)

    def set(self, count):
        if self.lengths:
            self.count = max(self.least, count)

    def spread(self):
        return iter(_share_out(self.count - self.fixed, self.lengths))


def _match(sides):
    """Choose counts that fill well: opposite sides alike unless their lengths
    differ much, and an even total so that quads are enough."""
    if len(sides) == 4:
        for p, q in ((sides[0], sides[2]), (sides[1], sides[3])):
            if max(p.count, q.count) <= max(EVEN * min(p.count, q.count), min(p.count, q.count) + 1):
                if p.lengths and q.lengths:
                    mean = max(math.floor((p.count + q.count) / 2 + 0.5), p.least, q.least)
                    p.set(mean)
                    q.set(mean)
                elif p.lengths:
                    p.set(q.count)
                else:
                    q.set(p.count)
    else:
        for side in sides:
            side.set(max(2, side.count))
    if sum(side.count for side in sides) % 2:
        options = []
        for i, side in enumerate(sides):
            for step in (1, -1):
                count = side.count + step
                if side.lengths and count >= max(side.least, 1 if len(sides) == 4 else 2):
                    now = [s.count for s in sides]
                    now[i] = count
                    uneven = abs(now[0] - now[2]) + abs(now[1] - now[3]) if len(sides) == 4 else 0
                    options.append((uneven, 1.0 / side.count, -step, i, count))
        if options:
            _u, _r, _s, i, count = min(options)
            sides[i].set(count)


def _outline_points(area, source, result, size, join, taken, meeting):
    """The outline as points that must be vertices, and which are corners.
    ([[length along, vertex or None, corner, position or None]],
     {meeting point (vertex of the source): its place in that list})"""
    points = [[s, v, False, None] for v, s in taken.at.items()]
    size = min(size, area.length / 4)

    def add(s, corner):
        near = min(points, key=lambda p: area.gap(p[0], s), default=None)
        if near is not None and (taken.covered(s) or area.gap(near[0], s) < MERGE * size):
            near[2] = near[2] or corner
        else:
            points.append([s, None, corner, None])

    named = {}
    old = [p for p in points if p[1] not in taken.solid]
    for s, v in meeting:
        co = source.co[v]
        near = min(old, key=lambda p: np.linalg.norm(result.co[p[1]] - co), default=None)
        if v in result.meets:
            continue
        if near is not None and not any(near is p for p in named.values()) and \
                np.linalg.norm(result.co[near[1]] - co) <= join * size:
            named[v] = near   # joined across a gap
        elif not taken.covered(s):
            points.append([s, None, False, co])
            named[v] = points[-1]
    convex = [area.s[i] for i, turn in area.corners if turn > 0.0]
    for s in convex:
        add(s, True)
    if sum(p[2] for p in points) < 3:
        extra = area.four()
        for s in convex:   # its own corners replace the nearest of the four
            if extra:
                extra.remove(min(extra, key=lambda x: area.gap(x, s)))
        for s in extra:
            add(s, True)
    for i, turn in area.corners:
        if turn < 0.0:
            add(area.s[i], False)
    points.sort(key=lambda p: p[0])
    # Two vertices that are already joined by an edge elsewhere: this side
    # needs a vertex of its own between them
    joined = {frozenset((f[i - 1], f[i])) for f in result.faces for i in range(len(f))}
    for p, q in zip(list(points), points[1:] + points[:1]):
        if p[1] is not None and q[1] is not None and (p[1], q[1]) not in taken.edges and \
                frozenset((p[1], q[1])) in joined:
            along = (q[0] - p[0]) % area.length or area.length
            points.append([(p[0] + along / 2) % area.length, None, False, None])
    points.sort(key=lambda p: p[0])
    return points, {v: next(i for i, q in enumerate(points) if q is p) for v, p in named.items()}


def _patch(area, source, result, size, join, singles):
    """(new vertices, their normals, faces, meeting points, borders) for one area."""
    area.fit(size)
    meeting, pieces = _borders(area, source, size)
    taken = _shared(area, result, size, join or 0.0, singles, meeting, pieces) if join is not None else _Taken(area)
    points, named = _outline_points(area, source, result, size, join or 0.0, taken, meeting)
    n = len(points)
    segments = []
    for i, (s, v, _c, _p) in enumerate(points):
        t, w, _c, _p = points[(i + 1) % n]
        segments.append(None if (v, w) in taken.edges else (t - s) % area.length or area.length)
    corners = [i for i in range(n) if points[i][2]]

    def sides():
        """Segment numbers of each side"""
        return [[(a + k) % n for k in range((b - a) % n or n)]
                for a, b in zip(corners, corners[1:] + corners[:1])]

    def make():
        return [_Side([segments[k] for k in side], size) for side in sides()]

    if len(corners) >= 5:   # too short a side: the corner there is not worth a patch of its own
        turns = {}
        for i, turn in area.corners:
            near = min(corners, key=lambda c: area.gap(points[c][0], area.s[i]))
            turns[near] = max(turn, turns.get(near, 0.0))
        while len(corners) > 5 and (len(corners) > 8 or min(s.count for s in make()) < 2) and \
                max(s.count for s in make()) > 1:
            corners.remove(min(corners, key=lambda c: turns.get(c, 0.0)))
        if len(corners) == 5 and max(s.count for s in make()) > 1:
            # A plain grid flows best: use the four that leave opposite sides
            # most alike, if they are alike enough
            full, short, best = corners, min(s.count for s in make()) < 2, None
            for c in full:
                corners = [k for k in full if k != c]
                now = [s.count for s in make()]
                uneven = (abs(now[0] - now[2]) + abs(now[1] - now[3])) / sum(now)
                if best is None or (uneven, turns.get(c, 0.0)) < best[:2]:
                    best = uneven, turns.get(c, 0.0), corners
            corners = best[2] if short or best[0] <= ALIKE else full
    made = make() if len(corners) >= 3 else []
    if made and max(s.count for s in made) > 1:
        _match(made)

    # Put the vertices of the outline in order, starting at the first corner
    first = corners[0] if corners else 0
    order = [(first + k) % n for k in range(n)]
    shares = [s.spread() for s in made] or [iter(_share_out(
        sum(max(1, round(x / size)) for x in segments if x is not None), [x for x in segments if x is not None]))]
    which = {k: i for i, side in enumerate(sides()) for k in side} if made else dict.fromkeys(order, 0)
    ring, places, exact, start = [], [], {}, {}   # (existing vertex or None), length along, fixed positions
    for k in order:
        s, v, _c, co = points[k]
        if co is not None:
            exact[len(ring)] = co
        start[k] = len(ring)
        ring.append(v)
        places.append(s)
        if segments[k] is not None:
            count = next(shares[which[k]])
            for j in range(1, count):
                ring.append(None)
                places.append((s + segments[k] * j / count) % area.length)
    total = len(ring)
    if total < 3:
        raise PolygonError("The quads are larger than the painted area: use more divisions")
    line = area.at(np.array(places))
    for i, v in enumerate(ring):
        if v is not None:
            line[i] = result.co[v]
    for i, co in exact.items():
        line[i] = co

    plan = None
    counts = [s.count for s in made]
    if len(counts) == 3 and min(counts) == 1 and max(counts) > 1:
        # A wedge: its tip becomes a short fourth side
        i = counts.index(1)
        long = (i + 1) % 3 if counts[(i + 1) % 3] > counts[(i + 2) % 3] else (i + 2) % 3
        four = []
        for j, c in enumerate(counts):
            four += ([c - 1, 1] if long == (i + 1) % 3 else [1, c - 1]) if j == long else [c]
        plan = quad_fill.fill(four)
    elif counts:
        plan = quad_fill.fill(counts)
    if plan is None:   # a very uneven outline: join both halves directly
        def rungs(start):
            return sum(np.linalg.norm(line[(start + k) % total] - line[(start - 1 - k) % total])
                       for k in range(total // 2))
        plan = quad_fill.ladder(total, min(range(total), key=rungs))
    faces, loop = plan
    if max(v for f in faces for v in f) > MAX_VERTS:
        raise PolygonError("Too many quads: use fewer divisions")

    names = {v: i for i, v in enumerate(loop)}
    for f in faces:
        for v in f:
            names.setdefault(v, len(names))
    faces = [tuple(names[v] for v in f) for f in faces]
    co, normals = _positions(area, faces, line, places, len(names))
    base = len(result.co)
    ids, new = [], []
    for i in range(len(names)):
        v = ring[i] if i < total else None
        ids.append(base + len(new) if v is None else v)
        if v is None:
            new.append(i)
    meets = {v: ids[start[k]] for v, k in named.items()}
    borders = {}
    spots = {i: k for k, i in enumerate(ids[:total])}
    for name, s, _along, ends, _beyond in pieces:
        if name in result.borders:
            continue
        if ends is None:
            a = b = min(range(total), key=lambda i: area.gap(places[i], s))
        else:
            a, b = (spots.get(meets.get(v, result.meets.get(v))) for v in ends)
            if a is None or b is None:
                continue
        borders[name] = [ids[(a + k) % total] for k in range(((b - a) % total or total) + 1)]
    return co[new], normals[new], [tuple(ids[v] for v in f) for f in faces], meets, borders


def _positions(area, faces, line, places, count):
    total = len(line)
    at = np.searchsorted(area.s, places, side='right') - 1
    normals = np.concatenate([area.rim_normals[at], np.zeros((count - total, 3))])
    if count == total:
        return line, normals
    e = np.array(sorted({(min(f[i - 1], f[i]), max(f[i - 1], f[i])) for f in faces for i in range(len(f))}))
    angle = np.array(places) / area.length * 2.0 * math.pi
    flat = np.zeros((count, 2))
    flat[:total] = np.stack([np.cos(angle), np.sin(angle)], 1)
    free = np.arange(count) >= total
    area._relax(flat, e, free)
    co = np.concatenate([line, area.lift(flat[total:])])

    corners = np.array([(f[i - 1], f[i], f[(i + 1) % len(f)]) for f in faces for i in range(len(f))])
    degree = np.bincount(e.ravel(), minlength=count)[:, None]

    def settle(p):
        """Onto the surface; its normals there."""
        out, up = p.copy(), normals.copy()
        for i in range(total, count):
            hit, n, _t, _d = area.surface.find_nearest(Vector(p[i]))
            out[i], up[i] = hit, n
        return out, up

    def folded(p, up):
        a, b, c = p[corners[:, 0]], p[corners[:, 1]], p[corners[:, 2]]
        return int((( np.cross(b - a, c - b)) * up[corners[:, 1]]).sum(1).__le__(0.0).sum())

    # Even out the spacing on the surface, as long as nothing folds over
    co, normals = settle(co)
    worst = folded(co, normals)
    for _ in range(40 if count < 1500 else 12):
        mean = np.zeros_like(co)
        for k in range(3):
            mean[:, k] = np.bincount(e[:, 0], co[e[:, 1], k], count) + np.bincount(e[:, 1], co[e[:, 0], k], count)
        moved = co.copy()
        moved[free] += 0.6 * (mean / degree - co)[free]
        moved, up = settle(moved)
        now = folded(moved, up)
        if now > worst:
            break
        done = np.abs(moved - co).max() < 1e-4 * area.length
        co, normals, worst = moved, up, now
        if done:
            break
    return co, normals


def reference(source, number):
    """Length to divide for the size of the quads: that of a square as large
    as the first area."""
    return math.sqrt(source.areas(number)[0].area)


def add(source, result, number, size, join):
    """Add the patches of a face set to the result."""
    for area in source.areas(number):
        if area.area / size ** 2 > MAX_VERTS:
            raise PolygonError("Too many quads: use fewer divisions")
        for how, singles in ((join, True), (join, False), (0.0, False), (None, False)):
            co, normals, faces, meets, borders = _patch(area, source, result, size, how, singles)
            if result.fits(faces):
                break
        result.meets.update(meets)
        result.borders.update(borders)
        result.co += list(co)
        result.normals += list(normals)
        result.faces += faces
        result.numbers += [number] * len(faces)


def read(mesh, matrix, without=()):
    """A result made earlier, to go on with; `without` = face sets to leave out."""
    result = Result()
    if mesh is None:
        return result
    m = matrix
    turn = m.to_3x3().inverted_safe().transposed()
    attr = mesh.attributes.get(FACE_SET_ATTR)
    names, mirrored = {}, m.determinant() < 0.0
    for poly in mesh.polygons:
        number = attr.data[poly.index].value if attr is not None else 0
        if number in without:
            continue
        face = []
        for v in poly.vertices:
            if v not in names:
                names[v] = len(names)
                result.co.append(np.array(m @ mesh.vertices[v].co))
                result.normals.append(np.array((turn @ mesh.vertices[v].normal).normalized()))
            face.append(names[v])
        if mirrored:
            face.reverse()
        result.faces.append(tuple(face))
        result.numbers.append(number)
    result.before = set(result.numbers)
    return result


def made(mesh):
    """Face sets that already have polygons in this result."""
    attr = mesh.attributes.get(FACE_SET_ATTR) if mesh is not None else None
    return {d.value for d in attr.data} if attr is not None else set()


def write(result, mesh, matrix):
    """Replace the geometry of `mesh`, an object with this world matrix."""
    inverse = np.array(matrix.inverted())
    co = np.array(result.co).reshape(-1, 3) @ inverse[:3, :3].T + inverse[:3, 3]
    faces = result.faces
    if matrix.determinant() < 0.0:
        faces = [f[::-1] for f in faces]
    mesh.clear_geometry()
    mesh.from_pydata(co.tolist(), [], faces)
    attr = mesh.attributes.new(FACE_SET_ATTR, 'INT', 'FACE')
    attr.data.foreach_set("value", result.numbers)
    mesh.update()
