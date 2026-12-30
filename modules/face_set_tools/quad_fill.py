"""Fill a loop with quads when the edge counts of its sides do not match.

New in the Suite (replaces nothing). Only connectivity: no positions, no bpy.
All faces and loops run counter-clockwise.

How the counts are brought together:
  - excess on two neighbouring sides: strips that turn from one to the other
  - two more edges on one side: one line becomes three around a diamond, or
    one column becomes three where there is no line or no room
  - one more edge: one line becomes two around a triangle. Only when the total
    is odd, where quads alone cannot fill a loop
"""


class _Mesh:
    def __init__(self):
        self.count, self.faces = 0, []

    def new(self, n):
        self.count += n
        return list(range(self.count - n, self.count))


def _spread(t, n):
    """t of the n places 0..n-1, evenly and symmetric where possible."""
    first = [int((2 * i + 1) * n / (2 * t)) for i in range(t)]
    half = [int((2 * i + 1) * n / (2 * t) - 0.5) for i in range(t // 2)]
    both = half + ([n // 2] if t % 2 else []) + [n - 1 - i for i in half]
    return set(both) if len(set(both)) == t else set(first)


def _plan(n, pairs, odd, rows):
    """Bands that turn n columns into n + 2 * pairs + odd, in at most `rows` rows.
    [(kind, places)] or None."""
    if not pairs and not odd:
        return []
    if rows < 1:
        return None
    if not pairs:
        return [('SPLIT', _spread(1, n - 1))] if n > 1 else [('BLOCK', {0: 2})]
    options = []
    if n > 1 and rows > 1:
        options.append(('DIAMOND', min(pairs, n - 1), 2))
    options.append(('BLOCK', min(pairs, n), 1))
    if pairs % 2 and n % 2:
        options.reverse()  # the middle is a column, not a line
    for kind, t, cost in options:
        if kind == 'DIAMOND':
            places, left = _spread(t, n - 1), odd
        else:
            places, left = {i: 3 for i in _spread(t, n)}, odd
            if odd and t == pairs and t < n and rows == 1:
                places[next(i for i in range(n) if i not in places)] = 2
                left = 0
        rest = _plan(n + 2 * t + odd - left, pairs - t, left, rows - cost)
        if rest is not None:
            return [(kind, places)] + rest
    return None


def _band(mesh, line, kind, places):
    """Add a band below `line` (left to right); returns its lowest line."""
    faces = mesh.faces
    if kind == 'BLOCK':
        below = mesh.new(1)
        for i, (a, b) in enumerate(zip(line, line[1:])):
            n = places.get(i, 1)
            new = mesh.new(n)
            d = [below[-1]] + new
            below += new
            if n == 1:
                faces.append((a, d[0], d[1], b))
            elif n == 2:
                faces += [(a, d[0], d[1], b), (b, d[1], d[2])]
            else:
                p, q = mesh.new(2)
                faces += [(a, p, q, b), (a, d[0], d[1], p), (p, d[1], d[2], q), (q, d[2], d[3], b)]
        return below
    # Lines i + 1 for i in places open into two; a diamond closes them again
    parts = [mesh.new(2 if 0 < i < len(line) - 1 and i - 1 in places else 1) for i in range(len(line))]
    for i in range(len(line) - 1):
        faces.append((line[i], parts[i][-1], parts[i + 1][0], line[i + 1]))
    for top, part in zip(line, parts):
        if len(part) == 2:
            if kind == 'SPLIT':
                faces.append((top, part[0], part[1]))
            else:
                low, = mesh.new(1)
                faces.append((top, part[0], low, part[1]))
                part.insert(1, low)
    upper = [v for part in parts for v in part]
    return upper if kind == 'SPLIT' else _band(mesh, upper, 'BLOCK', {})


def _fill(bottom, right, top, left):
    """bottom >= top, left >= right, and the bottom has at least as much excess."""
    turns = left - right
    wide = bottom - turns
    bands = _plan(top, (wide - top) // 2, (wide - top) % 2, right)
    if bands is None:
        return None
    mesh = _Mesh()
    spare = right - sum(2 if kind == 'DIAMOND' else 1 for kind, _p in bands)
    low = spare - spare // 2
    line = first = mesh.new(top + 1)
    rights = [line[-1]]
    for kind, places in [('BLOCK', {})] * (spare // 2) + bands:
        before = mesh.count
        line = _band(mesh, line, kind, places)
        if kind == 'DIAMOND':  # two rows: find the right end of the middle one
            rights.append(next(f[2] for f in mesh.faces if f[3] == rights[-1] and f[2] >= before))
        rights.append(line[-1])
    lines, cells = [line], []
    for _ in range(low):
        cells.append(range(len(mesh.faces), len(mesh.faces) + wide))
        lines.append(_band(mesh, lines[-1], 'BLOCK', {}))
        rights.append(lines[-1][-1])
    if turns:
        if low:
            row, col = low - max(1, low // 2), max(1, wide // 2)
            path = [ln[col] for ln in lines[:row - 1 if row else None:-1]] + lines[row][:col][::-1]
            inner = [f for r in range(row, low) for f in list(cells[r])[:col]]
        else:
            path, inner = rights[::-1] + first[:-1][::-1], range(len(mesh.faces))
        for _ in range(turns):
            copy = mesh.new(len(path))
            swap = dict(zip(path, copy))
            for f in inner:
                mesh.faces[f] = tuple(swap.get(v, v) for v in mesh.faces[f])
            mesh.faces += [(path[i], path[i + 1], copy[i + 1], copy[i]) for i in range(len(path) - 1)]
            path = copy
    return mesh.faces, border(mesh.faces, lines[-1][0])


def border(faces, start):
    """The outer loop of a disc of faces, from vertex `start`."""
    edges = {(f[i - 1], f[i]) for f in faces for i in range(len(f))}
    after = {a: b for a, b in edges if (b, a) not in edges}
    loop = [start]
    while after[loop[-1]] != start:
        loop.append(after[loop[-1]])
    return loop


def fill4(counts):
    """(faces, loop) for a four-sided patch; loop starts at the corner before
    side 0. None if a side is too short for so large a difference."""
    a, b, c, d = counts
    # Turn it so that the sides with more edges are side 0 and side 3
    turn = (1 if b > d else 0) if a >= c else (2 if b >= d else 3)
    s = [counts[(i + turn) % 4] for i in range(4)]
    if s[0] - s[2] >= s[3] - s[1]:
        made = _fill(*s)
        if made is None:
            return None
        faces, loop = made
    else:
        made = _fill(*s[::-1])
        if made is None:
            return None
        faces = [f[::-1] for f in made[0]]
        loop = [made[1][0]] + made[1][:0:-1]
    at = -sum(counts[:turn]) % len(loop)
    return faces, loop[at:] + loop[:at]


def ladder(n, start=0):
    """Join both halves of a loop of n vertices with rungs: always possible."""
    faces, i, j = [], start, start + n - 1
    while j - i >= 3:
        faces.append((i % n, (i + 1) % n, (j - 1) % n, j % n))
        i, j = i + 1, j - 1
    if j - i == 2:
        faces.append((i % n, (i + 1) % n, j % n))
    return faces, list(range(n))


def _spokes(sides):
    """How a patch with other than four corners is cut into one four-sided
    patch per corner: (edges before the cut on each side, edges of each spoke)."""
    n = len(sides)
    odd = sum(sides) % 2

    def spokes(cut):
        ideal = [(sides[i - 1] - cut[i - 1] + cut[(i + 1) % n]) / 2 for i in range(n)]
        best = None
        for start in (0, 1):
            t, parity = [], start
            for i in range(n):
                if i:
                    parity = (parity + cut[i] + sides[i - 1] - cut[i - 1]) % 2
                near = [k for k in range(max(1, int(ideal[i]) - 2), int(ideal[i]) + 4) if k % 2 == parity]
                t.append(min(near, key=lambda k: abs(k - ideal[i])))
            cost = sum(abs(cut[i] - t[i - 1]) + abs(sides[i - 1] - cut[i - 1] - t[i]) for i in range(n))
            if best is None or cost < best[0]:
                best = cost, t
        return best

    cut = [c // 2 for c in sides]
    cost, t = spokes(cut)
    better = True
    while better:
        better = False
        for i in range(n):
            for step in (-1, 1):
                other = list(cut)
                other[i] += step
                if 0 < other[i] < sides[i]:
                    new = spokes(other)
                    if new[0] < cost:
                        cut, (cost, t), better = other, new, True
    assert odd or all((cut[i] + t[i] + t[i - 1] + sides[i - 1] - cut[i - 1]) % 2 == 0 for i in range(n))
    return cut, t


def fill(sides):
    """(faces, loop) for a patch with these edge counts per side; the loop
    starts at the corner before side 0. None if it cannot be done nicely."""
    total = sum(sides)
    if total <= 4:
        return [tuple(range(total))], list(range(total))
    if len(sides) == 4:
        return fill4(sides)
    if len(sides) < 3 or min(sides) < 2:
        return None
    n = len(sides)
    cut, t = _spokes(sides)
    starts = [sum(sides[:i]) for i in range(n)]
    count = total + 1
    spoke = []
    for i in range(n):  # from the outside to the centre
        spoke.append([starts[i] + cut[i]] + list(range(count, count + t[i] - 1)) + [total])
        count += t[i] - 1
    faces = []
    for i in range(n):
        rest = sides[i - 1] - cut[i - 1]
        made = fill4((cut[i], t[i], t[i - 1], rest))
        if made is None:
            return None
        edge = ([starts[i] + k for k in range(cut[i])] + spoke[i][:-1] + spoke[i - 1][:0:-1]
                + [starts[i - 1] + cut[i - 1] + k for k in range(rest)])
        names = dict(zip(made[1], edge))
        for f in made[0]:
            for v in f:
                if v not in names:
                    names[v] = count
                    count += 1
            faces.append(tuple(names[v] for v in f))
    return faces, list(range(total))
