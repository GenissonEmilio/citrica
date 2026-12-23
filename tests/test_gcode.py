"""G-code to STL with a tiny slicer, so results are compared with a known part."""
import hashlib
import math
import threading
import zipfile

import numpy as np
import pytest

from citrica.core import Cancelled, ConversionError, convert, family, formats
from citrica.desktop import request
from citrica.gcode import gcode_to_stl

W, H = 0.4, 0.2  # line width and layer height
NAMES = {
    'prusa': ('External perimeter', 'Perimeter', 'Solid infill', 'Internal infill', 'Skirt/Brim', 'Support material'),
    'cura': ('WALL-OUTER', 'WALL-INNER', 'SKIN', 'FILL', 'SKIRT', 'SUPPORT'),
    'bambu': ('Outer wall', 'Inner wall', 'Internal solid infill', 'Sparse infill', 'Brim', 'Support'),
}


class Slicer:
    """Writes the same 20 × 16 mm block with a 6 × 6 mm hole as different slicers do."""

    def __init__(self, dialect, diameter=1.75):
        self.dialect, self.names = dialect, NAMES.get(dialect)
        self.relative = dialect == 'bambu'
        self.e = 0.0
        section = W * H if dialect == 'cura' else (W - H) * H + math.pi * H * H / 4
        self.flow = section / (math.pi * diameter**2 / 4)
        self.lines = ['G28 ; home', 'G21', 'G90', 'M83' if self.relative else 'M82', 'G92 E0']
        if dialect == 'cura':
            self.lines.insert(0, ';Generated with Cura_SteamEngine 5.0.0')
        if self.names:
            # Priming line of the start G-code, outside of the part.
            self.lines += ['G1 X-30 Y-30 Z0.3 F5000', 'G1 X-30 Y60 E15', 'G92 E0']

    def layer(self, number, z):
        self.z = z
        self.lines += {'prusa': [';LAYER_CHANGE', f';Z:{z:.3f}', f';HEIGHT:{H}'], 'cura': [f';LAYER:{number}'],
                       'bambu': ['; CHANGE_LAYER', f'; Z_HEIGHT: {z:.3f}', f'; LAYER_HEIGHT: {H}']
                       }.get(self.dialect, [])
        self.lines += [f'G1 Z{z:.3f} F600']

    def path(self, kind, points):
        if self.names:
            tag = '; FEATURE: ' if self.dialect == 'bambu' else ';TYPE:'
            self.lines += [tag + self.names[kind]]
            if self.dialect != 'cura':
                self.lines += ['; LINE_WIDTH: 0.4' if self.dialect == 'bambu' else ';WIDTH:0.4']
        (x, y), *rest = points
        self.lines += [f'G1 X{x:.3f} Y{y:.3f} F7800']
        for nx, ny in rest:
            amount = math.hypot(nx - x, ny - y) * self.flow
            self.e += amount
            self.lines += [f'G1 X{nx:.3f} Y{ny:.3f} E{amount if self.relative else self.e:.5f}']
            x, y = nx, ny

    def loop(self, kind, x0, y0, x1, y1):
        # The seam stays open by less than a line, like real slicers leave it.
        self.path(kind, [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0 + 0.06)])

    def block(self, layers=20, solid=3, extras=True, gap=0.0):
        for number in range(layers):
            self.layer(number, H * (number + 1))
            if extras and number == 0:
                self.loop(4, -5, -5, 25, 21)
            if extras and self.names:
                self.path(5, [(30, 0), (30, 10), (32, 10), (32, 0)])
            for ring, kind in [(1, 1), (0, 0)]:
                i = W * (ring + 0.5)
                self.loop(kind, i, i, 20 - i, 16 - i)
                self.loop(kind, 7 - i, 5 - i, 13 + i, 11 + i)
            full = number < solid or number >= layers - solid
            y = 1.0
            while y < 15.1:
                hole = 5 - 2 * W < y + gap and y - gap < 11 + 2 * W
                for a, b in ([(0.9, 6.1), (13.9, 19.1)] if hole else [(0.9, 19.1)]):
                    self.path(2 if full else 3, [(a, y), (b, y)])
                y += W if full else 3.0
        return self

    def text(self):
        return '\n'.join([*self.lines, 'G1 E-2 F2400', 'M84', ''])


def load(path):
    data = path.read_bytes()
    count = int(np.frombuffer(data, '<u4', 1, 80)[0])
    assert len(data) == 84 + 50 * count
    record = np.dtype([('normal', '<f4', 3), ('points', '<f4', (3, 3)), ('extra', '<u2')])
    return np.frombuffer(data, record, count, 84)['points'].astype(float)


def volume(triangles):
    return np.einsum('ij,ij->i', triangles[:, 0], np.cross(triangles[:, 1], triangles[:, 2])).sum() / 6


def size(triangles):
    return np.ptp(triangles.reshape(-1, 3), axis=0)


def assert_closed(triangles):
    """Every edge must be shared by a triangle walking it in the other direction."""
    _, index = np.unique(triangles.reshape(-1, 3), axis=0, return_inverse=True)
    a = index.reshape(-1, 3)
    edges = np.concatenate([a[:, [0, 1]], a[:, [1, 2]], a[:, [2, 0]]])
    forward, backward = (np.unique(pairs, axis=0, return_counts=True) for pairs in (edges, edges[:, ::-1]))
    assert np.array_equal(forward[0], backward[0]) and np.array_equal(forward[1], backward[1])


def solid_volume(layers=20):
    return (20 * 16 - 6 * 6) * H * layers


@pytest.mark.parametrize('dialect', ['prusa', 'cura', 'bambu', 'plain'])
def test_block_with_hole_is_solid_and_exact(tmp_path, dialect):
    source = tmp_path / 'peça com espaços.gcode'
    source.write_text(Slicer(dialect).block().text(), encoding='utf-8')
    before = hashlib.sha256(source.read_bytes()).digest()
    assert formats(source) == ['stl']
    output, = convert(source, 'stl')
    assert output == tmp_path / 'peça com espaços.stl'
    part = load(output)
    assert_closed(part)
    # Infill became solid, the hole stayed open, skirt/support/priming are gone.
    assert size(part) == pytest.approx([20, 16, 4], abs=0.02)
    assert volume(part) == pytest.approx(solid_volume(), rel=0.003)
    assert part[..., 2].min() == 0
    assert hashlib.sha256(source.read_bytes()).digest() == before


@pytest.mark.parametrize('dialect', ['prusa', 'cura', 'bambu'])
def test_slits_between_inner_lines_are_not_holes(tmp_path, dialect):
    # Without gap fill the same thin slit repeats in every layer beside the walls.
    source, target = tmp_path / 'a.gcode', tmp_path / 'a.stl'
    source.write_text(Slicer(dialect).block(gap=0.2).text())
    gcode_to_stl(source, target)
    assert volume(load(target)) == pytest.approx(solid_volume(), rel=0.003)


def test_plain_file_with_thicker_filament(tmp_path):
    source, target = tmp_path / 'a.gcode', tmp_path / 'a.stl'
    source.write_text(Slicer('plain', diameter=2.85).block().text())
    gcode_to_stl(source, target)
    assert size(load(target)) == pytest.approx([20, 16, 4], abs=0.02)


def test_open_top_shows_the_real_infill(tmp_path):
    source, target = tmp_path / 'a.gcode', tmp_path / 'a.stl'
    slicer = Slicer('prusa').block(solid=3, extras=False)
    text = slicer.text()
    source.write_text(text[:text.index(';Z:3.600')])  # Print stopped before the top layers.
    gcode_to_stl(source, target)
    part = load(target)
    assert_closed(part)
    assert volume(part) < 0.7 * solid_volume(17)


def test_arcs_relative_moves_and_inches(tmp_path):
    source, target = tmp_path / 'a.gco', tmp_path / 'a.stl'
    lines = ['G20', 'G90', 'M83']
    for number in range(10):
        lines += [';LAYER_CHANGE', f';Z:{H * (number + 1)}', f';HEIGHT:{H}', f'G1 Z{H * (number + 1) / 25.4:.6f}',
                  ';TYPE:External perimeter', ';WIDTH:0.4']
        r = 9.8 / 25.4
        # One ring as two half circles (I/J and R forms) and one full circle for the hole.
        lines += [f'G1 X{r:.6f} Y0', f'G3 X{-r:.6f} Y0 I{-r:.6f} J0 E1', f'G3 X{r:.6f} Y0 R{r:.6f} E1']
        q = 5.2 / 25.4
        lines += [f'G1 X{q:.6f} Y0', f'G2 X{q:.6f} Y0 I{-q:.6f} J0 E1', ';TYPE:Solid infill', 'G91']
        for ring in np.arange(5.6, 9.5, 0.4):
            lines += ['G90', f'G1 X{ring / 25.4:.6f} Y0', f'G2 X{ring / 25.4:.6f} Y0 I{-ring / 25.4:.6f} J0 E1']
    source.write_text('\n'.join(lines))
    gcode_to_stl(source, target)
    part = load(target)
    assert_closed(part)
    assert size(part) == pytest.approx([20, 20, 2], abs=0.03)
    assert volume(part) == pytest.approx(math.pi * (100 - 25) * 2, rel=0.01)


def test_spiral_vase_keeps_the_printed_shell(tmp_path):
    source, target = tmp_path / 'a.gcode', tmp_path / 'a.stl'
    lines, steps = ['G90', 'M83'], 72
    for number in range(25):
        lines += [f';LAYER:{number}', ';TYPE:WALL-OUTER', ';WIDTH:0.4']
        lines += [f'G1 X9.8 Y0 Z{H * number:.3f}'] if not number else []
        for step in range(1, steps + 1):
            angle = 2 * math.pi * step / steps
            lines += [f'G1 X{9.8 * math.cos(angle):.4f} Y{9.8 * math.sin(angle):.4f} '
                      f'Z{H * (number + step / steps):.4f} E0.02']
    source.write_text('\n'.join(lines))
    gcode_to_stl(source, target)
    part = load(target)
    assert_closed(part)
    assert size(part) == pytest.approx([20, 20, 5], abs=0.1)
    assert volume(part) == pytest.approx(math.pi * (10**2 - 9.6**2) * 5, rel=0.03)


def test_small_clearance_between_moving_parts_stays_open(tmp_path):
    source, target = tmp_path / 'a.gcode', tmp_path / 'a.stl'
    slicer = Slicer('prusa')
    for number in range(15):
        slicer.layer(number, H * (number + 1))
        # Two solid blocks 0.35 mm apart: 2 × 10 mm and 2 × 10 mm.
        for left in (0, 2.35):
            slicer.loop(0, left + 0.2, 0.2, left + 1.8, 9.8)
            slicer.loop(1, left + 0.6, 0.6, left + 1.4, 9.4)
    source.write_text(slicer.text())
    gcode_to_stl(source, target)
    part = load(target)
    assert volume(part) == pytest.approx(2 * 2 * 10 * 3, rel=0.01)
    x = part[..., 0]
    assert not ((x > 2.02) & (x < 2.33)).any()


def test_bambu_plates_become_one_stl_each(tmp_path):
    source = tmp_path / 'Vaso.gcode.3mf'
    text = Slicer('bambu').block(layers=8).text()
    with zipfile.ZipFile(source, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('Metadata/plate_1.gcode', text)
    assert family(source) == 'gcode'
    assert convert(source, 'stl') == [tmp_path / 'Vaso.stl']
    with zipfile.ZipFile(source, 'a') as archive:
        archive.writestr('Metadata/plate_2.gcode', text)
        archive.writestr('Metadata/plate_2.gcode.md5', 'x')
    assert [p.name for p in convert(source, 'stl')] == ['Vaso-placa1.stl', 'Vaso-placa2.stl']
    empty = tmp_path / 'vazio.gcode.3mf'
    with zipfile.ZipFile(empty, 'w') as archive:
        archive.writestr('3D/3dmodel.model', 'x')
    with pytest.raises(ConversionError, match='não foi fatiado'):
        convert(empty, 'stl')


@pytest.mark.parametrize('content, message', [
    (b'G21\nG90\nM3 S1000\nG0 X0 Y0\nG1 Z-1 F100\nG1 X10 Y10 F300\n', 'CNC'),
    (b'GCDE\x01\x00\x00\x00', 'bgcode'),
    (b'not a program', 'Nenhum movimento'),
    (b'G90\nM83\nG1 X99999 Y1 Z0.2 E5\n', 'coordenadas'),
])
def test_unsupported_files_explain_why(tmp_path, content, message):
    source = tmp_path / 'arquivo.gcode'
    source.write_bytes(content)
    with pytest.raises(ConversionError, match=message):
        convert(source, 'stl')
    assert [p.name for p in tmp_path.iterdir()] == ['arquivo.gcode']


def test_cancel_leaves_nothing_behind(tmp_path):
    source = tmp_path / 'longa.gcode'
    source.write_text(Slicer('prusa').block(layers=200).text())
    cancel = threading.Event()
    timer = threading.Timer(0.5, cancel.set)
    timer.start()
    with pytest.raises(Cancelled):
        convert(source, 'stl', cancel=cancel)
    assert [p.name for p in tmp_path.iterdir()] == ['longa.gcode']


def test_wheel_offers_stl(tmp_path):
    source = tmp_path / 'PECA.GCODE'
    source.write_text(Slicer('prusa').block(layers=2).text())
    palette = request({'op': 'palette', 'paths': [str(source)]})
    assert [item['label'] for item in palette['modes']['convert']] == ['STL']
    assert palette['modes']['tools'] == [] and palette['modes']['actions']


def test_closed_cavity_of_the_model_is_kept(tmp_path):
    # Same block, but the hole is covered by solid layers below and above.
    source, target = tmp_path / 'a.gcode', tmp_path / 'a.stl'
    slicer = Slicer('prusa').block(extras=False)
    text = slicer.text().split(';LAYER_CHANGE')
    cover = [f'G1 X6.8 Y{y:.3f}\nG1 X13.2 Y{y:.3f} E9' for y in np.arange(5.0, 11.1, W)]
    for number in (1, 2, 3, 18, 19, 20):
        text[number] += '\nM83\n;TYPE:Solid infill\n' + '\n'.join(cover) + '\nM82\nG92 E%.5f\n' % 0
    source.write_text(';LAYER_CHANGE'.join(text))
    gcode_to_stl(source, target)
    part = load(target)
    assert_closed(part)
    assert volume(part) == pytest.approx(20 * 16 * 4 - 6 * 6 * 14 * H, rel=0.003)
