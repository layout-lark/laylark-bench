"""Process-neutral synthetic microbenchmark workloads (abstract layers 1/0-7/0)."""
from __future__ import annotations

from pathlib import Path

M1_LYK = """from __future__ import laylark_0_2

L_WELL = layer(1, 0)
L_ACT = layer(2, 0)
L_GATE = layer(3, 0)
L_CONT = layer(4, 0)
L_M1 = layer(5, 0)
L_VIA1 = layer(6, 0)
L_M2 = layer(7, 0)


class BenchTech(BaseTech):
    dbu = nm
    grid = 5 * nm


@cell(name="MOS_4F_{arg_hash()}", tech=BenchTech)
def mos_4f(w: num, l: num, pitch: num, nf: int, is_p: bool):
    tot_w = nf * pitch + 0.4
    place(box((0, 0), (tot_w, w)), layer=L_ACT)
    if is_p:
        place(box((-0.4, -0.4), (tot_w + 0.4, w + 0.4)), layer=L_WELL)
    for i in range(nf):
        gx = 0.3 + i * pitch
        place(box((gx, -0.2), (gx + l, w + 0.2)), layer=L_GATE)
    for i in range(nf + 1):
        cx = 0.1 + i * pitch
        place(box((cx - 0.08, 0), (cx + 0.08, w)), layer=L_M1)
        nc = floor((w - 0.2) / 0.34)
        for j in range(nc):
            cy = 0.15 + j * 0.34
            place(box((cx - 0.085, cy), (cx + 0.085, cy + 0.17)), layer=L_CONT)


@cell(name="main", tech=BenchTech)
def inv_top():
    place(mos_4f(2.0, 0.18, 0.60, 4, False, name="DEV_N"), x=0, y=0)
    place(mos_4f(4.0, 0.18, 0.60, 4, True, name="DEV_P"), x=0, y=3.2)
    wb = region(L_WELL).bbox()
    place(wb.grow(0.1), layer=L_WELL)
    place(box((0, 2.3), (2.8, 2.7)), layer=L_M1)
    place(box((0, 2.3), (2.8, 2.7)), layer=L_M2)
    for k in range(6):
        vx = 0.2 + k * 0.4
        place(box((vx, 2.4), (vx + 0.18, 2.58)), layer=L_VIA1)


@entry(tech=BenchTech, dbu=nm, grid=5 * nm)
def main():
    place(inv_top())
"""


def make_m2a_lyk(n_side: int = 100) -> str:
    return f"""from __future__ import laylark_0_2

M1 = layer(1, 0)
M2 = layer(2, 0)
VIA = layer(3, 0)


class BenchTech(BaseTech):
    dbu = nm
    grid = nm


@cell(name="CAP_UNIT", tech=BenchTech)
def cap_unit():
    place(box((0, 0), (4, 4)), layer=M1)
    place(box((0.4, 0.4), (3.6, 3.6)), layer=M2)
    place(box((1.5, 1.5), (2.5, 2.5)), layer=VIA)


@cell(name="main", tech=BenchTech)
def array_top():
    u = cap_unit()
    for r in range({n_side}):
        y = r * 5
        for c in range({n_side}):
            place(u, x=c * 5, y=y)


@entry(tech=BenchTech, dbu=nm, grid=nm)
def main():
    place(array_top())
"""


def make_m2b_lyk(n_side: int = 100) -> str:
    return f"""from __future__ import laylark_0_2

M1 = layer(1, 0)
M2 = layer(2, 0)
VIA = layer(3, 0)


class BenchTech(BaseTech):
    dbu = nm
    grid = nm


@cell(name="main", tech=BenchTech)
def flat_top():
    b1 = box((0, 0), (4, 4))
    b2 = box((0.4, 0.4), (3.6, 3.6))
    bv = box((1.5, 1.5), (2.5, 2.5))
    for r in range({n_side}):
        y = r * 5
        for c in range({n_side}):
            x = c * 5
            place(b1, x=x, y=y, layer=M1)
            place(b2, x=x, y=y, layer=M2)
            place(bv, x=x, y=y, layer=VIA)


@entry(tech=BenchTech, dbu=nm, grid=nm)
def main():
    place(flat_top())
"""


def make_m2c_lyk(n_side: int = 1000) -> str:
    return f"""from __future__ import laylark_0_2

M1 = layer(1, 0)
M2 = layer(2, 0)
VIA = layer(3, 0)


class BenchTech(BaseTech):
    dbu = nm
    grid = nm


@cell(name="CAP_UNIT", tech=BenchTech)
def cap_unit():
    place(box((0, 0), (4, 4)), layer=M1)
    place(box((0.4, 0.4), (3.6, 3.6)), layer=M2)
    place(box((1.5, 1.5), (2.5, 2.5)), layer=VIA)


@cell(name="main", tech=BenchTech)
def array_top():
    u = cap_unit()
    place(u, cols={n_side}, rows={n_side}, col_step=(5, 0), row_step=(0, 5))


@entry(tech=BenchTech, dbu=nm, grid=nm)
def main():
    place(array_top())
"""


def make_m3_lyk(n_side: int = 15) -> str:
    return f"""from __future__ import laylark_0_2

TMP_POS = layer(-1, 0)
TMP_NEG = layer(-2, 0)
OUT = layer(3, 0)


class BenchTech(BaseTech):
    dbu = nm
    grid = nm


@cell(name="main", tech=BenchTech)
def bool_top():
    r1 = box((0, 0), (12, 12))
    rc = box((4, 4), (8, 8))
    for r in range({n_side}):
        y = r * 10
        for c in range({n_side}):
            x = c * 10
            place(r1, x=x, y=y, layer=TMP_POS)
            place(rc, x=x, y=y, layer=TMP_NEG)
    merged = region(TMP_POS) - region(TMP_NEG)
    place(merged, layer=OUT)


@entry(tech=BenchTech, dbu=nm, grid=nm)
def main():
    place(bool_top())
"""


def make_m4a_lyk(n_cells: int = 500, shapes_per_cell: int = 4000) -> str:
    per_layer = max(1, shapes_per_cell // 2)
    cols = 50
    return f"""from __future__ import laylark_0_2

M1 = layer(1, 0)
M2 = layer(2, 0)


class BenchTech(BaseTech):
    dbu = nm
    grid = nm


@cell(name="BLK_{{cid}}", tech=BenchTech)
def make_block(cid: int):
    dx = cid
    for lay in [M1, M2]:
        for k in range({per_layer}):
            x = (k % {cols}) * 5 + dx
            y = (k // {cols}) * 5
            place(box((x, y), (x + 3, y + 3)), layer=lay)


@cell(name="main", tech=BenchTech)
def chip_top():
    for cid in range({n_cells}):
        bx = (cid % 25) * 600
        by = (cid // 25) * 600
        place(make_block(cid), x=bx, y=by)


@entry(tech=BenchTech, dbu=nm, grid=nm)
def main():
    place(chip_top())
"""


M4B_LYK = """from __future__ import laylark_0_2

L_WELL = layer(1, 0)
L_ACT = layer(2, 0)
L_GATE = layer(3, 0)
L_CONT = layer(4, 0)
L_M1 = layer(5, 0)


class BenchTech(BaseTech):
    dbu = nm
    grid = 5 * nm


@cell(name="MOS_{arg_hash()}", tech=BenchTech)
def mos_param(w: num, l: num, nf: int, is_p: bool):
    pitch = l + 0.42
    tot_w = nf * pitch + 0.4
    place(box((0, 0), (tot_w, w)), layer=L_ACT)
    if is_p:
        place(box((-0.4, -0.4), (tot_w + 0.4, w + 0.4)), layer=L_WELL)
    for i in range(nf):
        gx = 0.3 + i * pitch
        place(box((gx, -0.2), (gx + l, w + 0.2)), layer=L_GATE)
    for i in range(nf + 1):
        cx = 0.1 + i * pitch
        place(box((cx - 0.08, 0), (cx + 0.08, w)), layer=L_M1)
        nc = floor((w - 0.2) / 0.34)
        for j in range(nc):
            cy = 0.15 + j * 0.34
            place(box((cx - 0.085, cy), (cx + 0.085, cy + 0.17)), layer=L_CONT)


@cell(name="main", tech=BenchTech)
def top_array():
    specs = [
        (1.0, 0.18, 4, False), (2.0, 0.18, 4, False), (4.0, 0.18, 6, False),
        (2.0, 0.36, 4, False), (6.0, 0.18, 8, False), (2.0, 0.18, 4, True),
        (4.0, 0.18, 4, True), (8.0, 0.18, 6, True), (4.0, 0.36, 4, True),
        (10.0, 0.18, 8, True),
    ]
    for k in range(500):
        s = specs[k % 10]
        c = mos_param(s[0], s[1], s[2], s[3])
        place(c, x=(k % 25) * 12, y=(k // 25) * 14)


@entry(tech=BenchTech, dbu=nm, grid=5 * nm)
def main():
    place(top_array())
"""


def write_micro_worker_py(path: Path) -> None:
    src = r'''#!/usr/bin/env python3
"""Open-source tool worker (klayout / gdstk / gdsfactory) for microbenchmarks M2a, M2b, M2c, M3."""
import json
import sys
import time

tool = sys.argv[1]
case = sys.argv[2]
param = int(sys.argv[3])
out_gds = sys.argv[4]

t0 = time.perf_counter()

if tool == "klayout":
    import klayout.db as kdb
    ly = kdb.Layout(); ly.dbu = 0.001
    top = ly.create_cell("main")
    Box = kdb.Box
    if case == "M2a":
        u = ly.create_cell("CAP_UNIT")
        u.shapes(ly.layer(1, 0)).insert(Box(0, 0, 4000, 4000))
        u.shapes(ly.layer(2, 0)).insert(Box(400, 400, 3600, 3600))
        u.shapes(ly.layer(3, 0)).insert(Box(1500, 1500, 2500, 2500))
        idx = u.cell_index()
        for r in range(param):
            for c in range(param):
                top.insert(kdb.CellInstArray(idx, kdb.Trans(c * 5000, r * 5000)))
    elif case == "M2b":
        s1 = top.shapes(ly.layer(1, 0))
        s2 = top.shapes(ly.layer(2, 0))
        s3 = top.shapes(ly.layer(3, 0))
        for r in range(param):
            y = r * 5000
            for c in range(param):
                x = c * 5000
                s1.insert(Box(x, y, x + 4000, y + 4000))
                s2.insert(Box(x + 400, y + 400, x + 3600, y + 3600))
                s3.insert(Box(x + 1500, y + 1500, x + 2500, y + 2500))
    elif case == "M2c":
        u = ly.create_cell("CAP_UNIT")
        u.shapes(ly.layer(1, 0)).insert(Box(0, 0, 4000, 4000))
        u.shapes(ly.layer(2, 0)).insert(Box(400, 400, 3600, 3600))
        u.shapes(ly.layer(3, 0)).insert(Box(1500, 1500, 2500, 2500))
        top.insert(kdb.CellInstArray(u.cell_index(), kdb.Trans(0, 0), kdb.Vector(5000, 0), kdb.Vector(0, 5000), param, param))
    elif case == "M3":
        r_pos = kdb.Region()
        r_neg = kdb.Region()
        for r in range(param):
            y = r * 10000
            for c in range(param):
                x = c * 10000
                r_pos.insert(Box(x, y, x + 12000, y + 12000))
                r_neg.insert(Box(x + 4000, y + 4000, x + 8000, y + 8000))
        top.shapes(ly.layer(3, 0)).insert(r_pos - r_neg)
    else:
        raise SystemExit(f"unsupported case: {case}")
    t_gen = time.perf_counter()
    ly.write(out_gds)
    t_wr = time.perf_counter()

elif tool == "gdstk":
    import gdstk
    lib = gdstk.Library(unit=1e-6, precision=1e-9)
    top = lib.new_cell("main")
    rect = gdstk.rectangle
    if case == "M2a":
        u = lib.new_cell("CAP_UNIT")
        u.add(rect((0, 0), (4, 4), layer=1), rect((0.4, 0.4), (3.6, 3.6), layer=2), rect((1.5, 1.5), (2.5, 2.5), layer=3))
        for r in range(param):
            for c in range(param):
                top.add(gdstk.Reference(u, (c * 5.0, r * 5.0)))
    elif case == "M2b":
        for r in range(param):
            y = r * 5.0
            for c in range(param):
                x = c * 5.0
                top.add(rect((x, y), (x + 4, y + 4), layer=1))
                top.add(rect((x + 0.4, y + 0.4), (x + 3.6, y + 3.6), layer=2))
                top.add(rect((x + 1.5, y + 1.5), (x + 2.5, y + 2.5), layer=3))
    elif case == "M2c":
        u = lib.new_cell("CAP_UNIT")
        u.add(rect((0, 0), (4, 4), layer=1), rect((0.4, 0.4), (3.6, 3.6), layer=2), rect((1.5, 1.5), (2.5, 2.5), layer=3))
        top.add(gdstk.Reference(u, (0, 0), columns=param, rows=param, spacing=(5.0, 5.0)))
    elif case == "M3":
        pos = []; neg = []
        for r in range(param):
            y = r * 10.0
            for c in range(param):
                x = c * 10.0
                pos.append(rect((x, y), (x + 12, y + 12)))
                neg.append(rect((x + 4, y + 4), (x + 8, y + 8)))
        for p in gdstk.boolean(pos, neg, "not", layer=3):
            top.add(p)
    else:
        raise SystemExit(f"unsupported case: {case}")
    t_gen = time.perf_counter()
    lib.write_gds(out_gds)
    t_wr = time.perf_counter()

elif tool == "gdsfactory":
    import gdsfactory as gf
    gf.gpdk.PDK.activate()
    top = gf.Component("main")
    def rpts(x0, y0, x1, y1):
        return ((x0, y0), (x1, y0), (x1, y1), (x0, y1))
    if case == "M2a":
        u = gf.Component("CAP_UNIT")
        u.add_polygon(rpts(0, 0, 4, 4), layer=(1, 0))
        u.add_polygon(rpts(0.4, 0.4, 3.6, 3.6), layer=(2, 0))
        u.add_polygon(rpts(1.5, 1.5, 2.5, 2.5), layer=(3, 0))
        for r in range(param):
            for c in range(param):
                ref = top.add_ref(u); ref.dmove((c * 5.0, r * 5.0))
    elif case == "M2b":
        for r in range(param):
            y = r * 5.0
            for c in range(param):
                x = c * 5.0
                top.add_polygon(rpts(x, y, x + 4, y + 4), layer=(1, 0))
                top.add_polygon(rpts(x + 0.4, y + 0.4, x + 3.6, y + 3.6), layer=(2, 0))
                top.add_polygon(rpts(x + 1.5, y + 1.5, x + 2.5, y + 2.5), layer=(3, 0))
    elif case == "M2c":
        u = gf.Component("CAP_UNIT")
        u.add_polygon(rpts(0, 0, 4, 4), layer=(1, 0))
        u.add_polygon(rpts(0.4, 0.4, 3.6, 3.6), layer=(2, 0))
        u.add_polygon(rpts(1.5, 1.5, 2.5, 2.5), layer=(3, 0))
        top.add_ref(u, columns=param, rows=param, column_pitch=5.0, row_pitch=5.0)
    elif case == "M3":
        a = gf.Component("A"); b = gf.Component("B")
        for r in range(param):
            y = r * 10.0
            for c in range(param):
                x = c * 10.0
                a.add_polygon(rpts(x, y, x + 12, y + 12), layer=(1, 0))
                b.add_polygon(rpts(x + 4, y + 4, x + 8, y + 8), layer=(2, 0))
        top = gf.boolean(a, b, "not", layer1=(1, 0), layer2=(2, 0), layer=(3, 0))
    else:
        raise SystemExit(f"unsupported case: {case}")
    t_gen = time.perf_counter()
    top.write_gds(out_gds)
    t_wr = time.perf_counter()

else:
    raise SystemExit(f"unknown tool: {tool}")

print("STAGE_JSON=" + json.dumps({
    "gen_ms": round((t_gen - t0) * 1000.0, 2),
    "write_ms": round((t_wr - t_gen) * 1000.0, 2),
}), flush=True)
'''
    path.write_text(src, encoding="utf-8", newline="\n")
