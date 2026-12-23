"""Rebuild a printable solid from sliced 3D-printing G-code.

G-code only stores the path of the nozzle, so the part is recovered in two steps:

1. Every layer is rasterized and its empty areas are followed through the layers
   above and below. Areas that reach the outside are real holes, and so are the
   closed ones surrounded by outer walls. The rest are just the gaps of the
   infill and become solid.
2. The outline itself never comes from pixels. It is the exact edge of the
   printed lines that touch the outside, extruded by the layer height.
"""
from __future__ import annotations

import math
import os
import re
import zipfile
import zlib
from array import array
from pathlib import Path

from citrica.core import ConversionError

MAX_TEXT = 2 * 1024**3
PIXEL = 0.05  # mm; larger parts use a coarser grid, limited to MAX_GRID per side.
MAX_GRID = 2000
# Slits up to twice this size (mm) between lines are not openings of the part.
# Moving parts are printed with gaps from 0.3 mm, always between outer walls.
SEAL = 0.05
SEAL_UNNAMED = 0.1  # The file does not tell which lines are outer walls.
SEAL_INSIDE = 0.25
SAME_OUTLINE = 0.02  # mm; layers closer than this share one straight wall.
# Two or more tops/bottoms this close are the same layer boundary.
Z_TOLERANCE = 0.02
MAX_LAYER = 1.2

# Printed material that is not part of the model, in the vocabulary of
# PrusaSlicer/Slic3r, Orca/Bambu, Cura, ideaMaker, Simplify3D and KISSlicer.
NOT_MODEL = re.compile(r'support|skirt|brim|raft|tower|custom|prime|purge|pillar|ooze|wipe|flush|ironing', re.I)
# Bridges are thicker than the layer they belong to; their own height is ignored.
BRIDGE = re.compile(r'bridge|overhang', re.I)
OUTER = re.compile(r'external|outer|overhang', re.I)
FEATURE = re.compile(r"\s*(?:(?:TYPE|FEATURE)\s*:\s*|feature\s+)(.+)|\s*'(.+?) Path'", re.I)
LAYER = re.compile(r'\s*(?:LAYER_CHANGE|CHANGE_LAYER|LAYER:\s*-?\d+|layer \d+, Z\s*=|BEGIN_LAYER_OBJECT)', re.I)
SIZE = re.compile(r'\s*(LAYER_HEIGHT|HEIGHT|LINE_WIDTH|WIDTH)\s*:\s*(\d*\.?\d+)', re.I)
S3D_SIZE = re.compile(r'\s*tool H(\d*\.?\d+) W(\d*\.?\d+)')
PURGE = re.compile(r'\s*(?:CP TOOLCHANGE|WIPE_TOWER|FLUSH)[ _](START|END)', re.I)
DIAMETER = re.compile(r'\s*filament_diameter\s*[=:]\s*(\d*\.?\d+)', re.I)
WORD = re.compile(r'([A-Z])\s*([-+]?(?:\d+\.?\d*|\.\d+))')

COLUMNS = 12
X0, Y0, X1, Y1, Z0, Z1, VOLUME, WIDTH, HEIGHT, INSIDE, PATH, CHUNK = range(COLUMNS)


def _parse(lines):
    """Return model beads (one row per straight extrusion) and file properties."""
    beads = array('d')
    x = y = z = e = 0.0
    unit = 1.0
    # M83 stays valid after a G91/G90 pair, as slicers and most firmwares expect.
    absolute, relative_e = True, False
    volumetric = False
    diameter = 0.0
    width = height = 0.0  # 0: not informed by the slicer
    skip = purging = bridge = inside = typed = cura = False
    path = chunk = 0
    layers = 0
    moves = 0
    loop, coasted, loops = None, 0.0, set()

    def bead(nx, ny, nz, volume):
        beads.extend((x, y, nx, ny, z, nz, volume, width, 0.0 if bridge else height, inside, path, chunk))

    for line in lines:
        code, _, comment = line.partition(';')
        if comment:
            if match := FEATURE.match(comment):
                name = match[1] or match[2]
                typed = True
                skip, bridge = bool(NOT_MODEL.search(name)), bool(BRIDGE.search(name))
                inside = not OUTER.search(name)
            elif match := SIZE.match(comment):
                if match[1].upper().endswith('WIDTH'):
                    width = float(match[2])
                else:
                    height = float(match[2])
            elif LAYER.match(comment):
                if not layers:
                    beads = array('d')  # Priming lines of the start G-code.
                layers += 1
                chunk += 1
                path += 1
            elif match := PURGE.match(comment):
                purging = match[1].upper() == 'START'
            elif match := S3D_SIZE.match(comment):
                height, width = float(match[1]), float(match[2])
            elif match := DIAMETER.match(comment):
                diameter = float(match[1])
            elif 'Cura_SteamEngine' in comment:
                cura = True
            elif 'FLAVOR:UltiGCode' in comment:
                volumetric = True
        code = code.strip()
        if not code:
            continue
        words = WORD.findall(code.upper().partition('*')[0])
        if words and words[0][0] == 'N':
            words = words[1:]
        if not words:
            continue
        letter, number = words[0]
        command = letter + number.lstrip('0') if letter in 'GM' else letter
        if command in ('G', 'G1', 'G2', 'G3'):  # G0 becomes 'G' without zeros.
            nx, ny, nz, extruded = x, y, z, 0.0
            i = j = radius = 0.0
            for axis, value in words[1:]:
                value = float(value) * unit
                if axis == 'X':
                    nx = value if absolute else x + value
                elif axis == 'Y':
                    ny = value if absolute else y + value
                elif axis == 'Z':
                    nz = value if absolute else z + value
                elif axis == 'E':
                    if relative_e or not absolute:
                        extruded = value
                        e += value
                    else:
                        extruded = value - e
                        e = value
                elif axis == 'I':
                    i = value
                elif axis == 'J':
                    j = value
                elif axis == 'R':
                    radius = value
            arc = command in ('G2', 'G3')
            moved = arc or abs(nx - x) + abs(ny - y) > 1e-4
            if moved:
                moves += 1
            if moved and extruded > 0:
                # Slic3r's verbose G-code names the feature on the move itself.
                if not (skip or purging or (comment and not typed and NOT_MODEL.search(comment))):
                    if arc:
                        points = _arc(x, y, nx, ny, i, j, radius, command == 'G2')
                    else:
                        points = [(nx, ny)]
                    if loop is None or loop[0] != path:
                        loop, coasted = (path, x, y), 0.0
                    count, start = len(points), z
                    for index, (px, py) in enumerate(points, 1):
                        pz = start + (nz - start) * index / count
                        bead(px, py, pz, extruded / count)
                        x, y, z = px, py, pz
            elif moved:
                # Coasting: the nozzle finishes the loop on leftover pressure alone.
                if loop:
                    coasted += math.hypot(nx - x, ny - y)
                    if coasted > 3:
                        loop = None
                    elif math.hypot(nx - loop[1], ny - loop[2]) < 0.05:
                        loops.add(loop[0])
                        loop = None
                path += 1
            if nz != z and not moved and not layers:
                chunk += 1  # Without layer comments, a Z move starts a layer.
            x, y, z = nx, ny, nz
        elif command == 'G92':
            for axis, value in words[1:]:
                value = float(value) * unit
                if axis == 'X':
                    x = value
                elif axis == 'Y':
                    y = value
                elif axis == 'Z':
                    z = value
                elif axis == 'E':
                    e = value
        elif command == 'G28':
            axes = {axis for axis, _ in words[1:]} or set('XYZ')
            x, y, z = (0.0 if axis in axes else value for axis, value in zip('XYZ', (x, y, z)))
            path += 1
        elif command == 'G20':
            unit = 25.4
        elif command == 'G21':
            unit = 1.0
        elif command == 'G90':
            absolute = True
        elif command == 'G91':
            absolute = False
        elif command == 'M82':
            relative_e = False
        elif command == 'M83':
            relative_e = True
        elif command == 'M200':
            volumetric = next((float(v) > 0 for a, v in words[1:] if a == 'D'), volumetric)
    return beads, {'diameter': diameter, 'volumetric': volumetric, 'cura': cura, 'typed': typed,
                   'layers': layers, 'moves': moves, 'loops': loops}


def _arc(x, y, nx, ny, i, j, radius, clockwise):
    if radius:
        # The R form keeps the shorter arc for positive and the longer for negative.
        dx, dy = nx - x, ny - y
        chord = math.hypot(dx, dy)
        if not chord:
            return [(nx, ny)]
        height = math.sqrt(max(0.0, radius * radius - chord * chord / 4))
        side = -1 if clockwise != (radius < 0) else 1
        i, j = dx / 2 - side * height * dy / chord, dy / 2 + side * height * dx / chord
    cx, cy, r = x + i, y + j, math.hypot(i, j)
    if r < 1e-6:
        return [(nx, ny)]
    start = math.atan2(y - cy, x - cx)
    sweep = math.atan2(ny - cy, nx - cx) - start
    if clockwise:
        sweep = sweep if sweep < -1e-9 else sweep - 2 * math.pi
    else:
        sweep = sweep if sweep > 1e-9 else sweep + 2 * math.pi
    # 0.01 mm is finer than any nozzle and keeps the number of faces sensible.
    step = max(2 * math.acos(max(0.0, 1 - 0.01 / max(r, 0.02))), 1e-3)
    count = max(1, math.ceil(abs(sweep) / step))
    return [(cx + r * math.cos(start + sweep * k / count), cy + r * math.sin(start + sweep * k / count))
            for k in range(1, count)] + [(nx, ny)]


def _layer_tops(beads):
    """One Z per bead, also for spiral vases and ramped seams that climb while printing."""
    import numpy as np
    top = np.maximum(beads[:, Z0], beads[:, Z1])
    ramped = np.abs(beads[:, Z1] - beads[:, Z0]) > 1e-6
    if ramped.any():
        chunk = beads[:, CHUNK].astype(np.int64)
        highest = np.full(chunk.max() + 1, -np.inf)
        np.maximum.at(highest, chunk, top)
        # Seam ramps also leave short flat pieces, so whole chunks are leveled.
        near = np.zeros(len(highest), bool)
        near[chunk[ramped]] = True
        near = near[chunk] & (highest[chunk] - top <= MAX_LAYER)
        top[near] = highest[chunk][near]
        loose = ramped & ~near
        if loose.any():
            step = np.median(beads[loose, HEIGHT]) or 0.2
            top[loose] = np.ceil(top[loose] / step - 1e-6) * step
    return np.round(top, 3)


def _slabs(beads):
    """Split the height at every layer boundary and find the span of each bead."""
    import numpy as np
    top = _layer_tops(beads)
    levels, level = np.unique(top, return_inverse=True)
    gaps = np.diff(levels, prepend=0.0)
    usual = np.median(gaps[1:]) if len(gaps) > 1 else 0.2
    usual = min(usual, MAX_LAYER)
    # The first model layer may sit on a raft or supports that were left out.
    # Cura also squeezes the first layer into a raft, a few hundredths off the next.
    gaps[(gaps > max(2.5 * usual, 0.4)) | (gaps > MAX_LAYER) | (gaps < 0.035)] = usual
    informed = beads[:, HEIGHT] > 0
    layer_height = np.full(len(levels), np.inf)
    np.minimum.at(layer_height, level[informed], beads[informed, HEIGHT])
    layer_height = np.where(np.isfinite(layer_height), layer_height, gaps)
    height = np.maximum(np.where(informed, beads[:, HEIGHT], layer_height[level]), 0.02)
    bottom = top - height
    # Bottoms normally repeat the previous top; the exceptions are parts printed
    # together with different layer heights.
    at = np.searchsorted(levels, bottom)
    before, after = levels[np.maximum(at - 1, 0)], levels[np.minimum(at, len(levels) - 1)]
    nearest = np.where(np.abs(bottom - before) <= np.abs(bottom - after), before, after)
    bottom = np.where(np.abs(nearest - bottom) <= Z_TOLERANCE, nearest, np.round(bottom, 3))
    edges = np.unique(np.concatenate([levels, bottom]))
    keep = np.concatenate([[True], np.diff(edges) > 1.5e-3])
    edges = edges[keep]
    first = np.clip(np.searchsorted(edges, bottom + 1.6e-3) - 1, 0, None)
    last = np.clip(np.searchsorted(edges, top + 1.6e-3) - 1, first + 1, None)
    return edges, first, last, height


def _widths(beads, height, info):
    """Line width from the comments or, without them, from the extruded volume."""
    import numpy as np
    length = np.hypot(beads[:, X1] - beads[:, X0], beads[:, Y1] - beads[:, Y0])
    width = beads[:, WIDTH].copy()
    missing = width <= 0
    if missing.any():
        def measure(diameter):
            area = 1.0 if info['volumetric'] else math.pi * diameter**2 / 4
            section = beads[:, VOLUME] * area / np.maximum(length, 1e-6)
            # Cura models a line as a rectangle, the Slic3r family with round sides.
            return section / height + (0 if info['cura'] else height * (1 - math.pi / 4))
        measured = measure(info['diameter'] or 1.75)
        typical = np.average(measured[missing], weights=length[missing])
        if not info['diameter'] and not info['volumetric'] and typical < 0.24:
            measured = measure(2.85)  # A line that thin means the thicker filament.
        path = np.unique(beads[:, PATH], return_inverse=True)[1]
        average = np.bincount(path, measured * length) / np.maximum(np.bincount(path, length), 1e-9)
        average = average[path]
        # Rounded coordinates make short moves noisy; use the average of their line.
        noisy = (length < 0.3) | (np.abs(measured - average) < 0.1 * average)
        width[missing] = np.where(noisy, average, measured)[missing]
    return np.clip(width, 0.1, 3.0), length


def _close_loops(beads, width, length, coasted):
    """Slicers stop a loop just before its start; find the seams that need closing.

    Returns the order of the beads, with the last line of an unfinished loop
    repeated to become its seam, and which bead follows each one (-1: none).
    """
    import numpy as np
    starts = np.flatnonzero(np.diff(beads[:, PATH], prepend=-1))
    ends = np.append(starts[1:], len(beads)) - 1
    total = np.add.reduceat(length, starts)
    gap = beads[starts][:, [X0, Y0]] - beads[ends][:, [X1, Y1]]
    distance = np.hypot(*gap.T)
    ahead = (gap * (beads[ends][:, [X1, Y1]] - beads[ends][:, [X0, Y0]])).sum(axis=1) >= 0
    finished = np.isin(beads[starts, PATH], list(coasted))
    closed = ((distance < width[ends]) | finished) & (total > 6 * width[ends]) & (ends > starts + 1)
    seam = closed & ahead & (distance > 0.005)
    order = np.insert(np.arange(len(beads)), ends[seam] + 1, ends[seam])
    shift = np.cumsum(seam)
    starts, ends = starts + shift - seam, ends + shift
    following = np.append(np.arange(1, len(order)), -1)
    following[ends] = np.where(closed, starts, -1)
    return order, following, ends[seam], starts[seam]


class _Groups:
    """Union-find over the empty areas of all layers."""

    def __init__(self):
        self.parent = [0]  # 0 is the outside.
        self.infill = set()

    def add(self, count):
        first = len(self.parent)
        self.parent.extend(range(first, first + count))
        return first

    def find(self, node):
        parent = self.parent
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    def join(self, a, b):
        a, b = self.find(a), self.find(b)
        self.parent[max(a, b)] = min(a, b)

    def openings(self, everything):
        """Areas of the part itself: outside, plus cavities when lines have names."""
        filled = {self.find(node) for node in self.infill}
        roots = [self.find(node) for node in range(len(self.parent))]
        return [root == 0 or (everything and root not in filled) for root in roots]


class _Grid:
    def __init__(self, beads, named):
        import numpy as np
        self.seal = SEAL if named else SEAL_UNNAMED
        self.inside = beads[:, INSIDE] > 0
        width = beads[:, WIDTH]
        margin = 1.0 + width.max()
        self.x = min(beads[:, X0].min(), beads[:, X1].min()) - margin
        self.y = min(beads[:, Y0].min(), beads[:, Y1].min()) - margin
        extent_x = max(beads[:, X0].max(), beads[:, X1].max()) + margin - self.x
        extent_y = max(beads[:, Y0].max(), beads[:, Y1].max()) + margin - self.y
        self.pixel = max(PIXEL, max(extent_x, extent_y) / MAX_GRID)
        self.shape = (math.ceil(extent_y / self.pixel) + 1, math.ceil(extent_x / self.pixel) + 1)
        self.points = np.stack([(beads[:, [X0, X1]] - self.x) / self.pixel,
                                (beads[:, [Y0, Y1]] - self.y) / self.pixel], axis=2)
        # Fixed-point coordinates for OpenCV, 1/16 pixel.
        self.fixed = np.round(self.points * 16).astype(np.int32)
        # OpenCV draws even thicknesses one pixel wider and odd ones two.
        self.thickness = np.maximum(2, 2 * np.round((width / self.pixel - 1) / 2)).astype(np.int32)

    def around(self, distance):
        """Structuring element that reaches the distance on every side."""
        import cv2
        size = 2 * max(1, round(distance / self.pixel)) + 1
        return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size))

    def draw(self, index):
        import cv2
        import numpy as np
        image = np.zeros(self.shape, np.uint8)
        for thickness in np.unique(self.thickness[index]):
            cv2.polylines(image, self.fixed[index[self.thickness[index] == thickness]], False, 255,
                          int(thickness), cv2.LINE_8, 4)
        return image


def _voids(grid, index):
    """Label empty areas, ignoring slits and specks between neighbouring lines."""
    import cv2
    import numpy as np
    raw = grid.draw(index)
    sealed = cv2.morphologyEx(raw, cv2.MORPH_CLOSE, grid.around(grid.seal))
    inside, reach = index[grid.inside[index]], None
    if len(inside):
        # Beside an inner line even a wider slit is only imperfect filling.
        square = np.ones((2 * max(1, round(SEAL_INSIDE / grid.pixel)) + 1,) * 2, np.uint8)
        reach = cv2.dilate(grid.draw(inside), square)
        sealed |= cv2.morphologyEx(raw, cv2.MORPH_CLOSE, square) & reach
    count, labels, stats, _ = cv2.connectedComponentsWithStats(cv2.bitwise_not(sealed), connectivity=4)
    # Renumber so that 0 is solid, 1 is the outside and the rest are enclosed.
    mapping = np.zeros(count, np.uint16)
    outside = labels[0, 0]
    area = stats[:, cv2.CC_STAT_AREA]
    real = np.flatnonzero(area * grid.pixel**2 >= 0.25)
    real = real[(real != 0) & (real != outside)]
    real = real[np.argsort(-area[real])][:65000]
    mapping[real] = np.arange(2, len(real) + 2)
    mapping[outside] = 1
    labels = mapping[labels]
    infill = np.flatnonzero(np.bincount(labels[reach > 0], minlength=2)[2:]) if reach is not None else []
    return labels, len(real), infill


def _exterior(grid, members, pool):
    """Follow empty areas between layers to learn which ones reach the outside."""
    import numpy as np
    groups = _Groups()
    enough = max(4, round(0.1 / grid.pixel**2))  # 0.1 mm² of shared opening

    def prepare(index):
        labels, count, infill = _voids(grid, index)
        return labels, count, infill, zlib.compress(labels, 1)

    stored, previous, previous_nodes = [], None, None
    for labels, count, infill, packed in _parallel(pool, prepare, members):
        first = groups.add(count)
        groups.infill.update(first + int(area) for area in infill)
        # Position = label: solid, outside, then the enclosed areas.
        nodes = np.concatenate([[-1, 0], np.arange(first, first + count)])
        if previous is None:
            # Openings on the build plate are the bottom of a hole.
            for node in nodes[2:]:
                groups.join(0, int(node))
        else:
            above, below = labels.ravel(), previous.ravel()
            at = np.flatnonzero((above > 1) | (below > 1))
            above, below = above[at], below[at]
            both = (above > 0) & (below > 0)
            code = below[both].astype(np.int64) * len(nodes) + above[both]
            if len(code):
                if len(nodes) * len(previous_nodes) < 5_000_000:
                    amount = np.bincount(code)
                    pairs = np.flatnonzero(amount >= enough)
                else:
                    pairs, amount = np.unique(code, return_counts=True)
                    pairs = pairs[amount >= enough]
                for pair in pairs:
                    groups.join(int(previous_nodes[pair // len(nodes)]), int(nodes[pair % len(nodes)]))
        previous, previous_nodes = labels, nodes
        stored.append((packed, nodes))
    for node in previous_nodes[2:]:
        groups.join(0, int(node))
    return groups, stored


def _parallel(pool, function, items):
    """Ordered results from a few layers at a time, so memory use stays flat."""
    size = 2 * pool._max_workers
    for start in range(0, len(items), size):
        yield from pool.map(function, items[start:start + size])


def _outline(grid, index, outside, beads, following):
    """Exact 2D section: printed lines touching the outside plus everything they enclose."""
    import cv2
    import numpy as np
    from manifold3d import CrossSection
    raw = grid.draw(index)
    # Closing the slits also moved the edge of the outside; bring it back.
    outside = cv2.bitwise_and(cv2.dilate(outside, grid.around(grid.seal + grid.pixel)), cv2.bitwise_not(raw))
    solid = cv2.bitwise_not(outside)
    distance = cv2.distanceTransform(solid, cv2.DIST_L2, 3)  # In pixels.

    points, reach = grid.points[index], (beads[index, WIDTH] / 2 + 0.2) / grid.pixel
    vector = points[:, 1] - points[:, 0]
    span = np.hypot(*vector.T)
    column, row = np.round(points.mean(axis=1)).astype(np.int64).T
    near = np.flatnonzero(distance[row, column] <= reach + span / 2 + 2)
    # Look for the outside along each remaining line, every two pixels.
    steps = np.ceil(span[near] / 2).astype(np.int64) + 1
    owner = np.repeat(near, steps)
    offset = np.arange(len(owner)) - np.repeat(np.cumsum(steps) - steps, steps)
    sample = points[owner, 0] + vector[owner] * (offset / np.repeat(np.maximum(steps - 1, 1), steps))[:, None]
    column, row = np.round(sample).astype(np.int64).T
    touching = np.zeros(len(index), bool)
    touching[owner[distance[row, column] <= reach[owner]]] = True

    polygons = _lines(index[touching], beads, following)
    section = CrossSection.non_zero(polygons) if polygons else CrossSection()
    # This far inside is still under the outer line, so the pixels of the filling
    # never show in the result.
    core = (distance > 0.2 / grid.pixel + 0.5).astype(np.uint8)
    contours, _ = cv2.findContours(core, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    contours = [cv2.approxPolyDP(c, 0.5, True)[:, 0] * grid.pixel + (grid.x, grid.y) for c in contours]
    contours = [c.astype(np.float64) for c in contours if len(c) > 2]
    if contours:
        section += CrossSection.even_odd(contours)
    # Specks left where several lines meet are not holes of the part.
    outline = section.simplify(0.004).to_polygons()
    return CrossSection([c for c in outline if len(c) > 2 and not -0.1 < _area(c) < 0.01])


def _area(contour):
    import numpy as np
    return _cross(contour, np.roll(contour, -1, axis=0)).sum() / 2


def _cross(a, b):
    return a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]


def _lines(index, beads, following):
    """Rectangles for the lines and sharp corners where two of them meet."""
    import numpy as np
    if not len(index):
        return []
    start, end = beads[index][:, [X0, Y0]], beads[index][:, [X1, Y1]]
    half = beads[index, WIDTH][:, None] / 2
    direction = end - start
    direction /= np.maximum(np.hypot(*direction.T), 1e-9)[:, None]
    normal = np.stack([-direction[:, 1], direction[:, 0]], axis=1)
    # Free ends reach half a width further, as the slicer planned them.
    preceded = np.zeros(len(beads), bool)
    preceded[following[following >= 0]] = True
    first, last = start - direction * half * ~preceded[index][:, None], end.copy()
    last += direction * half * (following[index] < 0)[:, None]
    side = normal * half
    shapes = [np.stack([first - side, last - side, last + side, first + side], axis=1)]

    position = np.full(len(beads) + 1, -1)
    position[index] = np.arange(len(index))
    b = position[following[index]]  # Position -1 is always empty.
    a = np.flatnonzero(b >= 0)
    b = b[a]
    turn = _cross(direction[a], direction[b])
    a, b = a[np.abs(turn) > 1e-4], b[np.abs(turn) > 1e-4]
    if len(a):
        outer = -np.sign(_cross(direction[a], direction[b]))[:, None]
        cosine = (direction[a] * direction[b]).sum(axis=1)[:, None]
        point, reach = start[b], (half[a] + half[b]) / 2
        # Up to a right angle the corner is sharp; tighter turns are flattened.
        tip = np.where(cosine > -0.05, outer * (normal[a] + normal[b]) / np.maximum(1 + cosine, 0.5),
                       (direction[a] - direction[b]) * 0.7)
        shapes.append(np.stack([point, point + outer * side[a], point + tip * reach,
                                point + outer * side[b]], axis=1))
    shapes = np.concatenate(shapes)
    clockwise = _cross(shapes[:, 2] - shapes[:, 0], shapes[:, 3] - shapes[:, 1]) < 0
    shapes[clockwise] = shapes[clockwise][:, ::-1]
    return list(shapes)


def _solid(beads, info):
    import numpy as np
    from concurrent.futures import ThreadPoolExecutor
    from manifold3d import CrossSection, Manifold, OpType
    edges, first, last, height = _slabs(beads)
    width, length = _widths(beads, height, info)
    order, following, seams, starts = _close_loops(beads, width, length, info['loops'])
    beads, first, last = beads[order], first[order], last[order]
    beads[:, WIDTH] = width[order]
    beads[seams, X0], beads[seams, Y0] = beads[seams, X1], beads[seams, Y1]
    beads[seams, X1], beads[seams, Y1] = beads[starts, X0], beads[starts, Y0]

    grid = _Grid(beads, info['typed'])
    span = last - first
    owner = np.repeat(np.arange(len(beads)), span)
    slab = np.repeat(first, span) + np.arange(len(owner)) - np.repeat(np.cumsum(span) - span, span)
    order = np.argsort(slab, kind='stable')
    limits = np.searchsorted(slab[order], np.arange(len(edges)))
    members = [owner[order[limits[k]:limits[k + 1]]] for k in range(len(edges) - 1)]
    # Binary fractions make stacked layers share exactly the same plane.
    levels = np.round((edges - edges[0]) * 1024) / 1024
    parts, current, start = [], CrossSection(), 0

    def finish(k):
        if not current.is_empty():
            parts.append(current.extrude(levels[k] - levels[start]).translate((0, 0, levels[start])))

    # OpenCV and Manifold release the interpreter, so threads do run in parallel.
    with ThreadPoolExecutor(max(1, min(4, os.cpu_count() or 1))) as pool:
        groups, stored = _exterior(grid, members, pool)
        # The last position answers for solid material, which has node -1.
        openings = np.array(groups.openings(info['typed']) + [False])

        def outline(k):
            if not len(members[k]):
                return CrossSection()
            packed, nodes = stored[k]
            stored[k] = None
            labels = np.frombuffer(zlib.decompress(packed), np.uint16).reshape(grid.shape)
            outside = (openings[nodes] * 255).astype(np.uint8)[labels]
            return _outline(grid, members[k], outside, beads, following)

        for k, section in enumerate(_parallel(pool, outline, range(len(members)))):
            if not _same(section, current):
                finish(k)
                current, start = section, k
    finish(len(members))
    solid = Manifold.batch_boolean(parts, OpType.Add)
    if not info['typed']:
        # Without names, a skirt or priming line is a separate piece one layer tall.
        pieces = solid.decompose()
        tall = [p for p in pieces if p.bounding_box()[5] - p.bounding_box()[2] > 2.5 * height.max()]
        if tall and len(tall) < len(pieces):
            solid = Manifold.batch_boolean(tall, OpType.Add)
    return solid.simplify(0.01)


def _same(a, b):
    if a.is_empty() or b.is_empty():
        return a.is_empty() and b.is_empty()
    return (a - b.offset(SAME_OUTLINE)).is_empty() and (b - a.offset(SAME_OUTLINE)).is_empty()


def write_stl(solid, target: Path):
    import numpy as np
    mesh = solid.to_mesh()
    points = np.asarray(mesh.vert_properties, np.float32)[:, :3]
    corners = points[np.asarray(mesh.tri_verts)]
    # Vertices that merge in single precision leave empty triangles behind.
    a, b, c = corners[:, 0], corners[:, 1], corners[:, 2]
    valid = ~((a == b).all(axis=1) | (b == c).all(axis=1) | (a == c).all(axis=1))
    corners = corners[valid]
    normal = np.cross((corners[:, 1] - corners[:, 0]).astype(np.float64), corners[:, 2] - corners[:, 0])
    normal /= np.maximum(np.linalg.norm(normal, axis=1), 1e-30)[:, None]
    record = np.zeros(len(corners), np.dtype([('normal', '<f4', 3), ('points', '<f4', (3, 3)), ('extra', '<u2')]))
    record['normal'], record['points'] = normal, corners
    with target.open('wb') as stream:
        stream.write(b'Citrica G-code to STL'.ljust(80, b' ') + np.uint32(len(record)).tobytes())
        stream.write(record.tobytes())


def _convert(lines, target: Path):
    import numpy as np
    raw, info = _parse(lines)
    if not len(raw):
        raise ConversionError(
            'Este G-code não tem material impresso; parece ser de corte, laser ou CNC. '
            'A conversão para STL funciona com G-code de impressora 3D.' if info['moves'] else
            'Nenhum movimento de impressão 3D foi encontrado neste arquivo.')
    beads = np.frombuffer(raw, np.float64).reshape(-1, COLUMNS)
    if not np.isfinite(beads).all() or np.abs(beads[:, :Z1 + 1]).max() > 10000:
        raise ConversionError('O G-code contém coordenadas inválidas.')
    solid = _solid(beads, info)
    if solid.is_empty():
        raise ConversionError('Não foi possível reconstruir a peça a partir deste G-code.')
    write_stl(solid, target)


def gcode_to_stl(source: Path, target: Path):
    """Called in a cancellable child process by the shared conversion engine."""
    with source.open('rb') as stream:
        magic = stream.read(4)
    if magic == b'GCDE':
        raise ConversionError('Este é um G-code binário (bgcode). Exporte novamente com a opção '
                              '"G-code binário" desligada no PrusaSlicer.')
    if magic != b'PK\x03\x04':
        with source.open(encoding='latin-1') as lines:
            _convert(lines, target)
        return
    # Bambu Studio and OrcaSlicer: one G-code for each sliced plate.
    import io
    with zipfile.ZipFile(source) as archive:
        plates = sorted((m for m in archive.infolist() if re.fullmatch(r'Metadata/plate_\d+\.gcode', m.filename)),
                        key=lambda m: int(re.search(r'\d+', m.filename)[0]))
        if not plates:
            raise ConversionError('Este projeto 3MF não foi fatiado. Fatie e exporte o arquivo da placa antes.')
        if sum(m.file_size for m in plates) > MAX_TEXT:
            raise ConversionError('O G-code excede o limite de 2 GiB.')
        for plate in plates:
            number = re.search(r'\d+', plate.filename)[0]
            output = target if len(plates) == 1 else target.with_stem(f'{target.stem}-placa{number}')
            with archive.open(plate) as stream:
                _convert(io.TextIOWrapper(stream, encoding='latin-1'), output)
