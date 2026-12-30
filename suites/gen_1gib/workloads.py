"""Synthetic, process-neutral G1 / G2 / G3 workload generators for Laylark and open-source tools."""
from __future__ import annotations

import struct
import time
from pathlib import Path

# ============================================================================
# Pure-Python minimal GDSII writer fallback (used for G2 synthetic macros
# when klayout.db is not installed, so Laylark-only runs have zero Python deps)
# ============================================================================


def _gds_rec(header_u16: int, payload: bytes = b"") -> bytes:
    if len(payload) % 2 == 1:
        payload += b"\x00"
    return struct.pack(">HH", 4 + len(payload), header_u16) + payload


def _gds_str(header_u16: int, text: str) -> bytes:
    raw = text.encode("ascii")
    if len(raw) % 2 == 1:
        raw += b"\x00"
    return struct.pack(">HH", 4 + len(raw), header_u16) + raw


def _write_macro_gds_pure_python(out_path: Path, k: int, sub_n: int) -> None:
    """Write the exact synthetic G2 macro GDS structure without external packages."""
    # GDSII REAL8 for 0.001 (user units = dbu/um) and 1e-9 (meters/dbu)
    units_payload = bytes.fromhex("3e4189374bc6a7ef3944b82fa09b5a53")
    ts_zero = b"\x00" * 24

    chunks: list[bytes] = [
        _gds_rec(0x0002, struct.pack(">H", 600)),  # HEADER 600
        _gds_rec(0x0102, ts_zero),  # BGNLIB
        _gds_str(0x0206, f"MACRO_{k}_LIB"),  # LIBNAME
        _gds_rec(0x0305, units_payload),  # UNITS
    ]

    # Pre-encoded common record prefixes for speed
    rec_boundary = _gds_rec(0x0800)
    rec_dt0 = _gds_rec(0x0E02, struct.pack(">h", 0))
    rec_endel = _gds_rec(0x1100)
    pack_xy = struct.Struct(">HH10i").pack

    with out_path.open("wb") as f:
        f.write(b"".join(chunks))
        chunks.clear()

        # 4 sub-blocks
        for q in range(4):
            f.write(_gds_rec(0x0502, ts_zero))  # BGNSTR
            f.write(_gds_str(0x0606, f"MACRO_{k}_SUB_{q}"))  # STRNAME
            for lay_idx in range(6):
                rec_layer = _gds_rec(0x0D02, struct.pack(">h", 10 + lay_idx))
                prefix = rec_boundary + rec_layer + rec_dt0
                off_xy = (lay_idx * 100 + k * 50) % 500
                buf = bytearray()
                for r in range(sub_n):
                    y0 = r * 2000 + off_xy
                    y1 = y0 + 1000
                    for c in range(sub_n):
                        x0 = c * 2000 + off_xy
                        x1 = x0 + 1000
                        buf.extend(prefix)
                        buf.extend(pack_xy(44, 0x1003, x0, y0, x1, y0, x1, y1, x0, y1, x0, y0))
                        buf.extend(rec_endel)
                    if len(buf) >= 1 << 20:
                        f.write(buf)
                        buf.clear()
                if buf:
                    f.write(buf)
            f.write(_gds_rec(0x0700))  # ENDSTR

        # Top cell placing 4 sub-blocks via SREF
        f.write(_gds_rec(0x0502, ts_zero))
        f.write(_gds_str(0x0606, f"MACRO_{k}_TOP"))
        for q in range(4):
            qx = (q % 2) * (sub_n * 2000 + 20000)
            qy = (q // 2) * (sub_n * 2000 + 20000)
            f.write(_gds_rec(0x0A00))  # SREF
            f.write(_gds_str(0x1206, f"MACRO_{k}_SUB_{q}"))  # SNAME
            f.write(_gds_rec(0x1003, struct.pack(">2i", qx, qy)))  # XY
            f.write(rec_endel)
        f.write(_gds_rec(0x0700))  # ENDSTR
        f.write(_gds_rec(0x0400))  # ENDLIB


def ensure_g2_macros(macro_dir: Path, count: int, tiles_side: int) -> dict:
    """Create shared fixed synthetic macro GDS files (klayout.db fast path or pure-Python fallback)."""
    macro_dir.mkdir(parents=True, exist_ok=True)
    sub_n = tiles_side // 2
    t0 = time.perf_counter()

    try:
        import klayout.db as kdb  # type: ignore
    except ImportError:
        kdb = None

    total_bytes = 0
    for k in range(count):
        out_p = macro_dir / f"macro_{k}.gds"
        if not out_p.exists():
            if kdb is not None:
                ly = kdb.Layout()
                ly.dbu = 0.001
                top = ly.create_cell(f"MACRO_{k}_TOP")
                Box = kdb.Box
                for q in range(4):
                    sub = ly.create_cell(f"MACRO_{k}_SUB_{q}")
                    qx = (q % 2) * (sub_n * 2000 + 20000)
                    qy = (q // 2) * (sub_n * 2000 + 20000)
                    for lay_idx in range(6):
                        li = ly.layer(10 + lay_idx, 0)
                        sh = sub.shapes(li)
                        ins = sh.insert
                        off_xy = (lay_idx * 100 + k * 50) % 500
                        for r in range(sub_n):
                            y0 = r * 2000 + off_xy
                            y1 = y0 + 1000
                            for c in range(sub_n):
                                x0 = c * 2000 + off_xy
                                ins(Box(x0, y0, x0 + 1000, y1))
                    top.insert(kdb.CellInstArray(sub.cell_index(), kdb.Trans(qx, qy)))
                ly.write(str(out_p))
            else:
                _write_macro_gds_pure_python(out_p, k, sub_n)
        total_bytes += out_p.stat().st_size

    return {
        "count": count,
        "tiles_side": tiles_side,
        "generator": "klayout.db" if kdb is not None else "pure_python",
        "total_bytes": total_bytes,
        "total_mib": round(total_bytes / (1024 * 1024), 2),
        "total_gib": round(total_bytes / (1024 ** 3), 4),
        "prep_s": round(time.perf_counter() - t0, 2),
    }


# ============================================================================
# G1: Flat Keepout Dummy Fill (8 abstract metal layers, ~5% keepout skip)
# ============================================================================


def g1_keepouts(nx: int, ny: int) -> tuple[int, int, int, int, int, int, int, int]:
    a0, a1 = int(0.15 * nx), int(0.262 * nx)
    b0, b1 = int(0.738 * nx), int(0.85 * nx)
    c0, c1 = int(0.15 * ny), int(0.262 * ny)
    d0, d1 = int(0.738 * ny), int(0.85 * ny)
    return (a0, a1, b0, b1, c0, c1, d0, d1)


def write_g1_lyk(path: Path, nx: int, ny: int) -> None:
    a0, a1, b0, b1, c0, c1, d0, d1 = g1_keepouts(nx, ny)
    src = f"""from __future__ import laylark_0_2


class BenchTech(BaseTech):
    dbu = 1 * nm
    grid = 5 * nm
    m0 = layer(10, 0)
    m1 = layer(11, 0)
    m2 = layer(12, 0)
    m3 = layer(13, 0)
    m4 = layer(14, 0)
    m5 = layer(15, 0)
    m6 = layer(16, 0)
    m7 = layer(17, 0)


@cell(tech=BenchTech, name="G1_FILL_TOP")
def g1_fill() -> Structure:
    t = tech()
    layers = [t.m0, t.m1, t.m2, t.m3, t.m4, t.m5, t.m6, t.m7]
    nx = {nx}
    ny = {ny}
    a0, a1 = {a0}, {a1}
    b0, b1 = {b0}, {b1}
    c0, c1 = {c0}, {c1}
    d0, d1 = {d0}, {d1}
    for lay in layers:
        for r in range(ny):
            y0 = r * 4
            y1 = y0 + 2
            in_y = (r >= c0 and r < c1) or (r >= d0 and r < d1)
            for c in range(nx):
                if in_y and ((c >= a0 and c < a1) or (c >= b0 and c < b1)):
                    continue
                x0 = c * 4
                place(box((x0, y0), (x0 + 2, y1)), layer=lay)
    set_bbox(box((0, 0), (nx * 4, ny * 4)))


@entry(tech=BenchTech, dbu=BenchTech.dbu, grid=BenchTech.grid)
def main():
    place(g1_fill())
"""
    path.write_text(src, encoding="utf-8", newline="\n")


def write_g1_worker_py(path: Path) -> None:
    src = r'''#!/usr/bin/env python3
import json
import sys
import time

tool = sys.argv[1]
nx = int(sys.argv[2])
ny = int(sys.argv[3])
out_gds = sys.argv[4]

a0, a1 = int(0.15 * nx), int(0.262 * nx)
b0, b1 = int(0.738 * nx), int(0.85 * nx)
c0, c1 = int(0.15 * ny), int(0.262 * ny)
d0, d1 = int(0.738 * ny), int(0.85 * ny)
layers = [10, 11, 12, 13, 14, 15, 16, 17]

t0 = time.perf_counter()

if tool == "klayout":
    import klayout.db as kdb
    ly = kdb.Layout()
    ly.dbu = 0.001
    top = ly.create_cell("G1_FILL_TOP")
    Box = kdb.Box
    for lay_num in layers:
        li = ly.layer(lay_num, 0)
        shapes = top.shapes(li)
        insert = shapes.insert
        for r in range(ny):
            y0 = r * 4000
            y1 = y0 + 2000
            in_y = (c0 <= r < c1) or (d0 <= r < d1)
            if not in_y:
                for c in range(nx):
                    x0 = c * 4000
                    insert(Box(x0, y0, x0 + 2000, y1))
            else:
                for c in range(nx):
                    if (a0 <= c < a1) or (b0 <= c < b1):
                        continue
                    x0 = c * 4000
                    insert(Box(x0, y0, x0 + 2000, y1))
    t_gen = time.perf_counter()
    ly.write(out_gds)
    t_wr = time.perf_counter()

elif tool == "gdstk":
    import gdstk
    lib = gdstk.Library(unit=1e-6, precision=1e-9)
    top = lib.new_cell("G1_FILL_TOP")
    rect = gdstk.rectangle
    add = top.add
    for lay_num in layers:
        for r in range(ny):
            y0 = r * 4.0
            y1 = y0 + 2.0
            in_y = (c0 <= r < c1) or (d0 <= r < d1)
            if not in_y:
                for c in range(nx):
                    x0 = c * 4.0
                    add(rect((x0, y0), (x0 + 2.0, y1), layer=lay_num, datatype=0))
            else:
                for c in range(nx):
                    if (a0 <= c < a1) or (b0 <= c < b1):
                        continue
                    x0 = c * 4.0
                    add(rect((x0, y0), (x0 + 2.0, y1), layer=lay_num, datatype=0))
    t_gen = time.perf_counter()
    lib.write_gds(out_gds)
    t_wr = time.perf_counter()

elif tool == "gdsfactory":
    import gdsfactory as gf
    gf.gpdk.PDK.activate()
    c_top = gf.Component("G1_FILL_TOP")
    add_poly = c_top.add_polygon
    for lay_num in layers:
        lspec = (lay_num, 0)
        for r in range(ny):
            y0 = r * 4.0
            y1 = y0 + 2.0
            in_y = (c0 <= r < c1) or (d0 <= r < d1)
            if not in_y:
                for c in range(nx):
                    x0 = c * 4.0
                    x1 = x0 + 2.0
                    add_poly(((x0, y0), (x1, y0), (x1, y1), (x0, y1)), layer=lspec)
            else:
                for c in range(nx):
                    if (a0 <= c < a1) or (b0 <= c < b1):
                        continue
                    x0 = c * 4.0
                    x1 = x0 + 2.0
                    add_poly(((x0, y0), (x1, y0), (x1, y1), (x0, y1)), layer=lspec)
    t_gen = time.perf_counter()
    c_top.write_gds(out_gds)
    t_wr = time.perf_counter()

else:
    raise SystemExit(f"unknown tool: {tool}")

print("STAGE_JSON=" + json.dumps({
    "gen_ms": round((t_gen - t0) * 1000.0, 2),
    "write_ms": round((t_wr - t_gen) * 1000.0, 2),
    "total_py_ms": round((t_wr - t0) * 1000.0, 2),
}), flush=True)
'''
    path.write_text(src, encoding="utf-8", newline="\n")


# ============================================================================
# G2: Top-Level External Macro Assembly (passthrough & 64 KiB re-encode)
# ============================================================================


def write_g2_lyk(path: Path, count: int, pitch_um: int, *, reencode: bool = False) -> None:
    grid_cols = 3 if count >= 4 else count
    grid_rows = (count + grid_cols - 1) // grid_cols
    chip_w = grid_cols * pitch_um + 400
    chip_h = grid_rows * pitch_um + 400
    if not reencode:
        lay_defs = """    m0 = layer(10, 0)
    m1 = layer(11, 0)
    m2 = layer(12, 0)
    m3 = layer(13, 0)
    m4 = layer(14, 0)
    m5 = layer(15, 0)"""
        mount_expr = 'gds_file("macro_" + str(k) + ".gds", root="MACRO_" + str(k) + "_TOP", layers=lmap)'
    else:
        lay_defs = """    m0 = layer(40, 0)
    m1 = layer(41, 0)
    m2 = layer(42, 0)
    m3 = layer(43, 0)
    m4 = layer(44, 0)
    m5 = layer(45, 0)"""
        mount_expr = 'gds_file("macro_" + str(k) + ".gds", root="MACRO_" + str(k) + "_TOP", prefix="R" + str(k) + "_", layers=lmap)'

    src = f"""from __future__ import laylark_0_2


class TopAsmTech(BaseTech):
    dbu = 1 * nm
    grid = 5 * nm
{lay_defs}
    seal0 = layer(30, 0)
    seal1 = layer(31, 0)
    seal2 = layer(32, 0)
    seal3 = layer(33, 0)
    pad = layer(34, 0)
    vdd = layer(35, 0)
    vss = layer(36, 0)


def _draw_ring(lay: Layer, x0: int, y0: int, x1: int, y1: int, w: int):
    place(box((x0, y0), (x1, y0 + w)), layer=lay)
    place(box((x0, y1 - w), (x1, y1)), layer=lay)
    place(box((x0, y0 + w), (x0 + w, y1 - w)), layer=lay)
    place(box((x1 - w, y0 + w), (x1, y1 - w)), layer=lay)


@cell(tech=TopAsmTech, name="G2_ASM_TOP")
def asm_top() -> Structure:
    t = tech()
    lmap = {{
        (10, 0): t.m0,
        (11, 0): t.m1,
        (12, 0): t.m2,
        (13, 0): t.m3,
        (14, 0): t.m4,
        (15, 0): t.m5,
    }}
    count = {count}
    cols = {grid_cols}
    pitch = {pitch_um}
    chip_w = {chip_w}
    chip_h = {chip_h}
    for k in range(count):
        m = {mount_expr}
        gx = 200 + (k % cols) * pitch
        gy = 200 + (k // cols) * pitch
        place(m, x=gx, y=gy)
    seals = [t.seal0, t.seal1, t.seal2, t.seal3]
    for i in range(4):
        ins = i * 10
        _draw_ring(seals[i], ins, ins, chip_w - ins, chip_h - ins, 4)
    _draw_ring(t.vdd, 60, 60, chip_w - 60, chip_h - 60, 12)
    _draw_ring(t.vss, 80, 80, chip_w - 80, chip_h - 80, 12)
    for k in range(1, cols):
        tx = 200 + k * pitch - 30
        place(box((tx, 60), (tx + 10, chip_h - 60)), layer=t.vdd)
        place(box((tx + 14, 80), (tx + 24, chip_h - 80)), layer=t.vss)
    n_side = 40
    step_x = (chip_w - 240) // n_side
    step_y = (chip_h - 240) // n_side
    for i in range(n_side):
        px = 120 + i * step_x
        place(box((px, 105), (px + 40, 145)), layer=t.pad)
        place(box((px, chip_h - 145), (px + 40, chip_h - 105)), layer=t.pad)
        py = 120 + i * step_y
        place(box((105, py), (145, py + 40)), layer=t.pad)
        place(box((chip_w - 145, py), (chip_w - 105, py + 40)), layer=t.pad)
    set_bbox(box((0, 0), (chip_w, chip_h)))


@entry(tech=TopAsmTech, dbu=TopAsmTech.dbu, grid=TopAsmTech.grid)
def main():
    place(asm_top())
"""
    path.write_text(src, encoding="utf-8", newline="\n")


def write_g2_worker_py(path: Path) -> None:
    src = r'''#!/usr/bin/env python3
import json
import sys
import time
from pathlib import Path

tool = sys.argv[1]
macro_dir = Path(sys.argv[2])
count = int(sys.argv[3])
pitch_um = int(sys.argv[4])
out_gds = sys.argv[5]

cols = 3 if count >= 4 else count
rows = (count + cols - 1) // cols
chip_w = cols * pitch_um + 400
chip_h = rows * pitch_um + 400

t0 = time.perf_counter()

if tool == "klayout":
    import klayout.db as kdb
    ly = kdb.Layout()
    ly.dbu = 0.001
    top = ly.create_cell("G2_ASM_TOP")
    for k in range(count):
        ly.read(str(macro_dir / f"macro_{k}.gds"))
        mc = ly.cell(f"MACRO_{k}_TOP")
        gx = (200 + (k % cols) * pitch_um) * 1000
        gy = (200 + (k // cols) * pitch_um) * 1000
        top.insert(kdb.CellInstArray(mc.cell_index(), kdb.Trans(gx, gy)))
    t_load = time.perf_counter()
    Box = kdb.Box

    def draw_ring(lay_num, x0, y0, x1, y1, w):
        sh = top.shapes(ly.layer(lay_num, 0))
        x0 *= 1000; y0 *= 1000; x1 *= 1000; y1 *= 1000; w *= 1000
        sh.insert(Box(x0, y0, x1, y0 + w))
        sh.insert(Box(x0, y1 - w, x1, y1))
        sh.insert(Box(x0, y0 + w, x0 + w, y1 - w))
        sh.insert(Box(x1 - w, y0 + w, x1, y1 - w))

    for i in range(4):
        ins = i * 10
        draw_ring(30 + i, ins, ins, chip_w - ins, chip_h - ins, 4)
    draw_ring(35, 60, 60, chip_w - 60, chip_h - 60, 12)
    draw_ring(36, 80, 80, chip_w - 80, chip_h - 80, 12)
    sh_vdd = top.shapes(ly.layer(35, 0))
    sh_vss = top.shapes(ly.layer(36, 0))
    for k in range(1, cols):
        tx = (200 + k * pitch_um - 30) * 1000
        sh_vdd.insert(Box(tx, 60000, tx + 10000, (chip_h - 60) * 1000))
        sh_vss.insert(Box(tx + 14000, 80000, tx + 24000, (chip_h - 80) * 1000))
    sh_pad = top.shapes(ly.layer(34, 0))
    n_side = 40
    step_x = (chip_w - 240) // n_side
    step_y = (chip_h - 240) // n_side
    for i in range(n_side):
        px = (120 + i * step_x) * 1000
        sh_pad.insert(Box(px, 105000, px + 40000, 145000))
        sh_pad.insert(Box(px, (chip_h - 145) * 1000, px + 40000, (chip_h - 105) * 1000))
        py = (120 + i * step_y) * 1000
        sh_pad.insert(Box(105000, py, 145000, py + 40000))
        sh_pad.insert(Box((chip_w - 145) * 1000, py, (chip_w - 105) * 1000, py + 40000))
    t_asm = time.perf_counter()
    ly.write(out_gds)
    t_wr = time.perf_counter()

elif tool == "gdstk":
    import gdstk
    lib = gdstk.Library(unit=1e-6, precision=1e-9)
    top = lib.new_cell("G2_ASM_TOP")
    for k in range(count):
        sub_lib = gdstk.read_gds(str(macro_dir / f"macro_{k}.gds"))
        lib.add(*sub_lib.cells)
        mc = [c for c in sub_lib.cells if c.name == f"MACRO_{k}_TOP"][0]
        gx = 200.0 + (k % cols) * pitch_um
        gy = 200.0 + (k // cols) * pitch_um
        top.add(gdstk.Reference(mc, (gx, gy)))
    t_load = time.perf_counter()

    def draw_ring(lay_num, x0, y0, x1, y1, w):
        top.add(gdstk.rectangle((x0, y0), (x1, y0 + w), layer=lay_num))
        top.add(gdstk.rectangle((x0, y1 - w), (x1, y1), layer=lay_num))
        top.add(gdstk.rectangle((x0, y0 + w), (x0 + w, y1 - w), layer=lay_num))
        top.add(gdstk.rectangle((x1 - w, y0 + w), (x1, y1 - w), layer=lay_num))

    for i in range(4):
        ins = i * 10
        draw_ring(30 + i, ins, ins, chip_w - ins, chip_h - ins, 4)
    draw_ring(35, 60, 60, chip_w - 60, chip_h - 60, 12)
    draw_ring(36, 80, 80, chip_w - 80, chip_h - 80, 12)
    for k in range(1, cols):
        tx = 200 + k * pitch_um - 30
        top.add(gdstk.rectangle((tx, 60), (tx + 10, chip_h - 60), layer=35))
        top.add(gdstk.rectangle((tx + 14, 80), (tx + 24, chip_h - 80), layer=36))
    n_side = 40
    step_x = (chip_w - 240) // n_side
    step_y = (chip_h - 240) // n_side
    for i in range(n_side):
        px = 120 + i * step_x
        top.add(gdstk.rectangle((px, 105), (px + 40, 145), layer=34))
        top.add(gdstk.rectangle((px, chip_h - 145), (px + 40, chip_h - 105), layer=34))
        py = 120 + i * step_y
        top.add(gdstk.rectangle((105, py), (145, py + 40), layer=34))
        top.add(gdstk.rectangle((chip_w - 145, py), (chip_w - 105, py + 40), layer=34))
    t_asm = time.perf_counter()
    lib.write_gds(out_gds)
    t_wr = time.perf_counter()

elif tool == "gdsfactory":
    import gdsfactory as gf
    gf.gpdk.PDK.activate()
    top = gf.Component("G2_ASM_TOP")
    for k in range(count):
        mc = gf.import_gds(str(macro_dir / f"macro_{k}.gds"), cellname=f"MACRO_{k}_TOP")
        ref = top.add_ref(mc)
        ref.dmove((200.0 + (k % cols) * pitch_um, 200.0 + (k // cols) * pitch_um))
    t_load = time.perf_counter()

    def rect_pts(x0, y0, x1, y1):
        return ((x0, y0), (x1, y0), (x1, y1), (x0, y1))

    def draw_ring(lay_num, x0, y0, x1, y1, w):
        ls = (lay_num, 0)
        top.add_polygon(rect_pts(x0, y0, x1, y0 + w), layer=ls)
        top.add_polygon(rect_pts(x0, y1 - w, x1, y1), layer=ls)
        top.add_polygon(rect_pts(x0, y0 + w, x0 + w, y1 - w), layer=ls)
        top.add_polygon(rect_pts(x1 - w, y0 + w, x1, y1 - w), layer=ls)

    for i in range(4):
        ins = i * 10
        draw_ring(30 + i, ins, ins, chip_w - ins, chip_h - ins, 4)
    draw_ring(35, 60, 60, chip_w - 60, chip_h - 60, 12)
    draw_ring(36, 80, 80, chip_w - 80, chip_h - 80, 12)
    for k in range(1, cols):
        tx = 200 + k * pitch_um - 30
        top.add_polygon(rect_pts(tx, 60, tx + 10, chip_h - 60), layer=(35, 0))
        top.add_polygon(rect_pts(tx + 14, 80, tx + 24, chip_h - 80), layer=(36, 0))
    n_side = 40
    step_x = (chip_w - 240) // n_side
    step_y = (chip_h - 240) // n_side
    for i in range(n_side):
        px = 120 + i * step_x
        top.add_polygon(rect_pts(px, 105, px + 40, 145), layer=(34, 0))
        top.add_polygon(rect_pts(px, chip_h - 145, px + 40, chip_h - 105), layer=(34, 0))
        py = 120 + i * step_y
        top.add_polygon(rect_pts(105, py, 145, py + 40), layer=(34, 0))
        top.add_polygon(rect_pts(chip_w - 145, py, chip_w - 105, py + 40), layer=(34, 0))
    t_asm = time.perf_counter()
    top.write_gds(out_gds)
    t_wr = time.perf_counter()

else:
    raise SystemExit(f"unknown tool: {tool}")

print("STAGE_JSON=" + json.dumps({
    "load_ms": round((t_load - t0) * 1000.0, 2),
    "assemble_ms": round((t_asm - t_load) * 1000.0, 2),
    "write_ms": round((t_wr - t_asm) * 1000.0, 2),
    "total_py_ms": round((t_wr - t0) * 1000.0, 2),
}), flush=True)
'''
    path.write_text(src, encoding="utf-8", newline="\n")


# ============================================================================
# G3: 100% Unique Zero-Reuse Parametric PCell + 2-Level Macro Hierarchy
# ============================================================================


def write_g3_lyk(path: Path, n_banks: int) -> None:
    src = f"""from __future__ import laylark_0_2


class AnalogTech(BaseTech):
    dbu = 1 * nm
    grid = 5 * nm
    od = layer(1, 0)
    poly = layer(2, 0)
    cont = layer(3, 0)
    m1 = layer(4, 0)
    via1 = layer(5, 0)
    m2 = layer(6, 0)
    via2 = layer(7, 0)
    m3 = layer(8, 0)


@cell(tech=AnalogTech, name="MOS_{{uid}}")
def mos_pcell(uid: int, fingers: int, w_nm: int, l_nm: int) -> Structure:
    t = tech()
    w = w_nm * nm
    l = l_nm * nm
    sd = 220 * nm
    pitch = l + sd
    od_w = fingers * pitch + sd
    g_ext = 150 * nm
    place(box((0, 0), (od_w, w)), layer=t.od)
    for f in range(fingers):
        gx0 = sd + f * pitch
        place(box((gx0, -g_ext), (gx0 + l, w + g_ext)), layer=t.poly)
    c_rows = (w_nm - 200) // 160
    if c_rows < 3:
        c_rows = 3
    for i in range(fingers + 1):
        cx0 = i * pitch + 50 * nm
        place(box((cx0, 0), (cx0 + 120 * nm, w)), layer=t.m1)
        for cr in range(c_rows):
            cy0 = 100 * nm + cr * 160 * nm
            place(box((cx0 + 20 * nm, cy0), (cx0 + 100 * nm, cy0 + 80 * nm)), layer=t.cont)
    g_bar = box((sd, w + g_ext), (od_w - sd, w + g_ext + 140 * nm))
    s_bar = box((0, -g_ext - 240 * nm), (od_w, -g_ext - 100 * nm))
    d_bar = box((0, w + g_ext + 220 * nm), (od_w, w + g_ext + 360 * nm))
    for i in range(fingers + 1):
        vx0 = i * pitch + 70 * nm
        if i % 2 == 0:
            place(box((vx0, -g_ext - 200 * nm), (vx0 + 80 * nm, -g_ext - 120 * nm)), layer=t.via1)
        else:
            place(box((vx0, w + g_ext + 240 * nm), (vx0 + 80 * nm, w + g_ext + 320 * nm)), layer=t.via1)
    place(pin("G", layer=t.m1, shape=g_bar))
    place(pin("S", layer=t.m2, shape=s_bar))
    place(pin("D", layer=t.m2, shape=d_bar))
    set_bbox(box((0, -g_ext - 240 * nm), (od_w, w + g_ext + 360 * nm)))


@cell(tech=AnalogTech, name="PASSIVE_{{uid}}")
def passive_pcell(uid: int, bars: int, len_nm: int, pitch_nm: int) -> Structure:
    t = tech()
    length = len_nm * nm
    pitch = pitch_nm * nm
    bar_w = 100 * nm
    total_w = bars * pitch + bar_w
    for i in range(bars):
        x0 = i * pitch
        if i % 2 == 0:
            y0 = 0
            y1 = length - 120 * nm
        else:
            y0 = 120 * nm
            y1 = length
        place(box((x0, y0), (x0 + bar_w, y1)), layer=t.m2)
        place(box((x0, y0), (x0 + bar_w, y1)), layer=t.m3)
        place(box((x0 + 10 * nm, y0 + 20 * nm), (x0 + 90 * nm, y0 + 100 * nm)), layer=t.via2)
        place(box((x0 + 10 * nm, y1 - 100 * nm), (x0 + 90 * nm, y1 - 20 * nm)), layer=t.via2)
    p_bar = box((0, -140 * nm), (total_w, 0))
    n_bar = box((0, length), (total_w, length + 140 * nm))
    place(pin("P", layer=t.m2, shape=p_bar))
    place(pin("N", layer=t.m2, shape=n_bar))
    set_bbox(box((0, -140 * nm), (total_w, length + 140 * nm)))


@cell(tech=AnalogTech, name="STAGE_{{sid}}")
def stage_macro(sid: int) -> Structure:
    t = tech()
    m0_id = sid * 2
    m1_id = sid * 2 + 1
    f0 = 8 + (m0_id % 16)
    w0 = 1000 + ((m0_id // 16) % 64) * 50
    l0 = 100 + ((m0_id // 1024) % 64) * 10
    f1 = 8 + (m1_id % 16)
    w1 = 1000 + ((m1_id // 16) % 64) * 50
    l1 = 100 + ((m1_id // 1024) % 64) * 10

    b0 = 10 + (m0_id % 16)
    ln0 = 2000 + ((m0_id // 16) % 64) * 100
    pt0 = 200 + ((m0_id // 1024) % 64) * 10
    b1 = 10 + (m1_id % 16)
    ln1 = 2000 + ((m1_id // 16) % 64) * 100
    pt1 = 200 + ((m1_id // 1024) % 64) * 10

    pm0 = place(mos_pcell(m0_id, f0, w0, l0), x=0, y=0)
    bm0 = pm0.bbox()
    pm1 = place(mos_pcell(m1_id, f1, w1, l1), x=bm0.x1 + 500 * nm, y=0)
    bm1 = pm1.bbox()
    row_top = bm0.y1 if bm0.y1 >= bm1.y1 else bm1.y1
    pc0 = place(passive_pcell(m0_id, b0, ln0, pt0), x=0, y=row_top + 600 * nm)
    bc0 = pc0.bbox()
    pc1 = place(passive_pcell(m1_id, b1, ln1, pt1), x=bc0.x1 + 500 * nm, y=row_top + 600 * nm)
    bc1 = pc1.bbox()

    s0 = pm0.pins["S"][0].shape.bbox()
    s1 = pm1.pins["S"][0].shape.bbox()
    d0 = pm0.pins["D"][0].shape.bbox()
    d1 = pm1.pins["D"][0].shape.bbox()
    p0 = pc0.pins["P"][0].shape.bbox()
    p1 = pc1.pins["P"][0].shape.bbox()
    n0 = pc0.pins["N"][0].shape.bbox()
    n1 = pc1.pins["N"][0].shape.bbox()

    place(box((s0.x0, s0.y0), (s1.x1, s0.y1)), layer=t.m2)
    place(box((d0.x0, d0.y0), (d0.x0 + 200 * nm, p0.y1)), layer=t.m2)
    place(box((d1.x0, d1.y0), (d1.x0 + 200 * nm, p1.y1)), layer=t.m2)
    max_x = bm1.x1 if bm1.x1 >= bc1.x1 else bc1.x1
    max_y = bc0.y1 if bc0.y1 >= bc1.y1 else bc1.y1
    min_y = bm0.y0 if bm0.y0 <= bm1.y0 else bm1.y0
    vdd_bar = box((0, max_y + 200 * nm), (max_x, max_y + 400 * nm))
    vss_bar = box((0, min_y - 400 * nm), (max_x, min_y - 200 * nm))
    place(box((n0.x0, n0.y0), (n0.x0 + 200 * nm, vdd_bar.y1)), layer=t.m2)
    place(box((n1.x0, n1.y0), (n1.x0 + 200 * nm, vdd_bar.y1)), layer=t.m2)
    place(pin("VDD", layer=t.m3, shape=vdd_bar))
    place(pin("VSS", layer=t.m3, shape=vss_bar))
    place(pin("OUTP", layer=t.m2, shape=d0), render_pin=False)
    place(pin("OUTN", layer=t.m2, shape=d1), render_pin=False)
    set_bbox(box((0, min_y - 400 * nm), (max_x, max_y + 400 * nm)))


@cell(tech=AnalogTech, name="BANK_{{bid}}")
def bank_macro(bid: int) -> Structure:
    t = tech()
    cur_x = 0 * nm
    min_y = 0 * nm
    max_y = 0 * nm
    for k in range(8):
        sid = bid * 8 + k
        ps = place(stage_macro(sid), x=cur_x, y=0)
        bs = ps.bbox()
        if k == 0:
            min_y = bs.y0
            max_y = bs.y1
        else:
            if bs.y0 < min_y:
                min_y = bs.y0
            if bs.y1 > max_y:
                max_y = bs.y1
        cur_x = bs.x1 + 1 * um
    vdd_trunk = box((0, max_y + 300 * nm), (cur_x - 1 * um, max_y + 700 * nm))
    vss_trunk = box((0, min_y - 700 * nm), (cur_x - 1 * um, min_y - 300 * nm))
    place(pin("VDD", layer=t.m3, shape=vdd_trunk))
    place(pin("VSS", layer=t.m3, shape=vss_trunk))
    set_bbox(box((0, min_y - 700 * nm), (cur_x - 1 * um, max_y + 700 * nm)))


@cell(tech=AnalogTech, name="G3_ZERO_REUSE_TOP")
def g3_top() -> Structure:
    n_banks = {n_banks}
    cols = 40
    cur_x = 0 * nm
    cur_y = 0 * nm
    row_h = 0 * nm
    max_x = 0 * nm
    for b in range(n_banks):
        if b > 0 and b % cols == 0:
            cur_x = 0 * nm
            cur_y = cur_y + row_h + 2 * um
            row_h = 0 * nm
        pb = place(bank_macro(b), x=cur_x, y=cur_y)
        bb = pb.bbox()
        bh = bb.y1 - bb.y0
        if bh > row_h:
            row_h = bh
        cur_x = bb.x1 + 2 * um
        if bb.x1 > max_x:
            max_x = bb.x1
    set_bbox(box((0, 0), (max_x, cur_y + row_h)))


@entry(tech=AnalogTech, dbu=AnalogTech.dbu, grid=AnalogTech.grid)
def main():
    place(g3_top())
"""
    path.write_text(src, encoding="utf-8", newline="\n")


def write_g3_worker_py(path: Path) -> None:
    src = r'''#!/usr/bin/env python3
import json
import sys
import time

tool = sys.argv[1]
n_banks = int(sys.argv[2])
out_gds = sys.argv[3]

t0 = time.perf_counter()

if tool in ("klayout", "klayout_tuned"):
    import klayout.db as kdb
    ly = kdb.Layout()
    ly.dbu = 0.001
    tuned = (tool == "klayout_tuned")
    if tuned:
        ly.start_changes()
    L_OD = ly.layer(1, 0); L_PO = ly.layer(2, 0); L_CO = ly.layer(3, 0)
    L_M1 = ly.layer(4, 0); L_V1 = ly.layer(5, 0); L_M2 = ly.layer(6, 0)
    L_V2 = ly.layer(7, 0); L_M3 = ly.layer(8, 0)
    Box = kdb.Box
    Trans = kdb.Trans
    Inst = kdb.CellInstArray

    def build_mos(uid, fingers, w_nm, l_nm):
        c = ly.create_cell(f"MOS_{uid}")
        sd = 220; pitch = l_nm + sd; od_w = fingers * pitch + sd; g_ext = 150
        c.shapes(L_OD).insert(Box(0, 0, od_w, w_nm))
        sh_po = c.shapes(L_PO); sh_m1 = c.shapes(L_M1); sh_co = c.shapes(L_CO)
        sh_m2 = c.shapes(L_M2); sh_v1 = c.shapes(L_V1)
        for f in range(fingers):
            gx0 = sd + f * pitch
            sh_po.insert(Box(gx0, -g_ext, gx0 + l_nm, w_nm + g_ext))
        c_rows = max(3, (w_nm - 200) // 160)
        for i in range(fingers + 1):
            cx0 = i * pitch + 50
            sh_m1.insert(Box(cx0, 0, cx0 + 120, w_nm))
            for cr in range(c_rows):
                cy0 = 100 + cr * 160
                sh_co.insert(Box(cx0 + 20, cy0, cx0 + 100, cy0 + 80))
        g_bar = Box(sd, w_nm + g_ext, od_w - sd, w_nm + g_ext + 140)
        s_bar = Box(0, -g_ext - 240, od_w, -g_ext - 100)
        d_bar = Box(0, w_nm + g_ext + 220, od_w, w_nm + g_ext + 360)
        sh_m1.insert(g_bar); sh_m2.insert(s_bar); sh_m2.insert(d_bar)
        for i in range(fingers + 1):
            vx0 = i * pitch + 70
            if i % 2 == 0:
                sh_v1.insert(Box(vx0, -g_ext - 200, vx0 + 80, -g_ext - 120))
            else:
                sh_v1.insert(Box(vx0, w_nm + g_ext + 240, vx0 + 80, w_nm + g_ext + 320))
        box_local = Box(0, -g_ext - 240, od_w, w_nm + g_ext + 360)
        return c, box_local, {"G": g_bar, "S": s_bar, "D": d_bar}

    def build_passive(uid, bars, len_nm, pitch_nm):
        c = ly.create_cell(f"PASSIVE_{uid}")
        bar_w = 100; total_w = bars * pitch_nm + bar_w
        sh_m2 = c.shapes(L_M2); sh_m3 = c.shapes(L_M3); sh_v2 = c.shapes(L_V2)
        for i in range(bars):
            x0 = i * pitch_nm
            y0, y1 = (0, len_nm - 120) if (i % 2 == 0) else (120, len_nm)
            sh_m2.insert(Box(x0, y0, x0 + bar_w, y1))
            sh_m3.insert(Box(x0, y0, x0 + bar_w, y1))
            sh_v2.insert(Box(x0 + 10, y0 + 20, x0 + 90, y0 + 100))
            sh_v2.insert(Box(x0 + 10, y1 - 100, x0 + 90, y1 - 20))
        p_bar = Box(0, -140, total_w, 0)
        n_bar = Box(0, len_nm, total_w, len_nm + 140)
        sh_m2.insert(p_bar); sh_m2.insert(n_bar)
        box_local = Box(0, -140, total_w, len_nm + 140)
        return c, box_local, {"P": p_bar, "N": n_bar}

    def build_stage(sid):
        c = ly.create_cell(f"STAGE_{sid}")
        m0_id, m1_id = sid * 2, sid * 2 + 1
        cm0, bm0_l, pm0 = build_mos(m0_id, 8 + (m0_id % 16), 1000 + ((m0_id // 16) % 64) * 50, 100 + ((m0_id // 1024) % 64) * 10)
        cm1, bm1_l, pm1 = build_mos(m1_id, 8 + (m1_id % 16), 1000 + ((m1_id // 16) % 64) * 50, 100 + ((m1_id // 1024) % 64) * 10)
        cp0, bc0_l, pp0 = build_passive(m0_id, 10 + (m0_id % 16), 2000 + ((m0_id // 16) % 64) * 100, 200 + ((m0_id // 1024) % 64) * 10)
        cp1, bc1_l, pp1 = build_passive(m1_id, 10 + (m1_id % 16), 2000 + ((m1_id // 16) % 64) * 100, 200 + ((m1_id // 1024) % 64) * 10)

        c.insert(Inst(cm0.cell_index(), Trans(0, 0)))
        bm0 = bm0_l if tuned else cm0.bbox()
        x_m1 = bm0.right + 500
        c.insert(Inst(cm1.cell_index(), Trans(x_m1, 0)))
        bm1 = (bm1_l if tuned else cm1.bbox()).moved(x_m1, 0)
        y_cap = max(bm0.top, bm1.top) + 600
        c.insert(Inst(cp0.cell_index(), Trans(0, y_cap)))
        bc0 = (bc0_l if tuned else cp0.bbox()).moved(0, y_cap)
        x_c1 = bc0.right + 500
        c.insert(Inst(cp1.cell_index(), Trans(x_c1, y_cap)))
        bc1 = (bc1_l if tuned else cp1.bbox()).moved(x_c1, y_cap)

        s0 = pm0["S"]; s1 = pm1["S"].moved(x_m1, 0)
        d0 = pm0["D"]; d1 = pm1["D"].moved(x_m1, 0)
        p0 = pp0["P"].moved(0, y_cap); p1 = pp1["P"].moved(x_c1, y_cap)
        n0 = pp0["N"].moved(0, y_cap); n1 = pp1["N"].moved(x_c1, y_cap)
        sh_m2 = c.shapes(L_M2); sh_m3 = c.shapes(L_M3)
        sh_m2.insert(Box(s0.left, s0.bottom, s1.right, s0.top))
        sh_m2.insert(Box(d0.left, d0.bottom, d0.left + 200, p0.top))
        sh_m2.insert(Box(d1.left, d1.bottom, d1.left + 200, p1.top))
        max_x = max(bm1.right, bc1.right)
        max_y = max(bc0.top, bc1.top)
        min_y = min(bm0.bottom, bm1.bottom)
        vdd_bar = Box(0, max_y + 200, max_x, max_y + 400)
        vss_bar = Box(0, min_y - 400, max_x, min_y - 200)
        sh_m3.insert(vdd_bar); sh_m3.insert(vss_bar)
        sh_m2.insert(Box(n0.left, n0.bottom, n0.left + 200, vdd_bar.top))
        sh_m2.insert(Box(n1.left, n1.bottom, n1.left + 200, vdd_bar.top))
        return c, Box(0, min_y - 400, max_x, max_y + 400)

    def build_bank(bid):
        c = ly.create_cell(f"BANK_{bid}")
        cur_x = 0; min_y = 0; max_y = 0
        for k in range(8):
            cs, bs_l = build_stage(bid * 8 + k)
            c.insert(Inst(cs.cell_index(), Trans(cur_x, 0)))
            bs = (bs_l if tuned else cs.bbox()).moved(cur_x, 0)
            if k == 0:
                min_y, max_y = bs.bottom, bs.top
            else:
                if bs.bottom < min_y: min_y = bs.bottom
                if bs.top > max_y: max_y = bs.top
            cur_x = bs.right + 1000
        sh_m3 = c.shapes(L_M3)
        sh_m3.insert(Box(0, max_y + 300, cur_x - 1000, max_y + 700))
        sh_m3.insert(Box(0, min_y - 700, cur_x - 1000, min_y - 300))
        return c, Box(0, min_y - 700, cur_x - 1000, max_y + 700)

    top = ly.create_cell("G3_ZERO_REUSE_TOP")
    cols = 40; cur_x = 0; cur_y = 0; row_h = 0
    for b in range(n_banks):
        if b > 0 and b % cols == 0:
            cur_x = 0; cur_y += row_h + 2000; row_h = 0
        cb, bb_l = build_bank(b)
        top.insert(Inst(cb.cell_index(), Trans(cur_x, cur_y)))
        bb = (bb_l if tuned else cb.bbox()).moved(cur_x, cur_y)
        bh = bb.top - bb.bottom
        if bh > row_h: row_h = bh
        cur_x = bb.right + 2000
    if tuned:
        ly.end_changes()
    t_gen = time.perf_counter()
    ly.write(out_gds)
    t_wr = time.perf_counter()

elif tool == "gdstk":
    import gdstk
    lib = gdstk.Library(unit=1e-6, precision=1e-9)
    rect = gdstk.rectangle
    Ref = gdstk.Reference

    def build_mos(uid, fingers, w_nm, l_nm):
        c = lib.new_cell(f"MOS_{uid}")
        w = w_nm * 1e-3; l = l_nm * 1e-3; sd = 0.22; pitch = l + sd; od_w = fingers * pitch + sd; g_ext = 0.15
        add = c.add
        add(rect((0, 0), (od_w, w), layer=1))
        for f in range(fingers):
            gx0 = sd + f * pitch
            add(rect((gx0, -g_ext), (gx0 + l, w + g_ext), layer=2))
        c_rows = max(3, (w_nm - 200) // 160)
        for i in range(fingers + 1):
            cx0 = i * pitch + 0.05
            add(rect((cx0, 0), (cx0 + 0.12, w), layer=4))
            for cr in range(c_rows):
                cy0 = 0.10 + cr * 0.16
                add(rect((cx0 + 0.02, cy0), (cx0 + 0.10, cy0 + 0.08), layer=3))
        g_bar = (sd, w + g_ext, od_w - sd, w + g_ext + 0.14)
        s_bar = (0.0, -g_ext - 0.24, od_w, -g_ext - 0.10)
        d_bar = (0.0, w + g_ext + 0.22, od_w, w + g_ext + 0.36)
        add(rect((g_bar[0], g_bar[1]), (g_bar[2], g_bar[3]), layer=4))
        add(rect((s_bar[0], s_bar[1]), (s_bar[2], s_bar[3]), layer=6))
        add(rect((d_bar[0], d_bar[1]), (d_bar[2], d_bar[3]), layer=6))
        for i in range(fingers + 1):
            vx0 = i * pitch + 0.07
            if i % 2 == 0:
                add(rect((vx0, -g_ext - 0.20), (vx0 + 0.08, -g_ext - 0.12), layer=5))
            else:
                add(rect((vx0, w + g_ext + 0.24), (vx0 + 0.08, w + g_ext + 0.32), layer=5))
        return c, {"G": g_bar, "S": s_bar, "D": d_bar}

    def build_passive(uid, bars, len_nm, pitch_nm):
        c = lib.new_cell(f"PASSIVE_{uid}")
        length = len_nm * 1e-3; pitch = pitch_nm * 1e-3; bar_w = 0.10; total_w = bars * pitch + bar_w
        add = c.add
        for i in range(bars):
            x0 = i * pitch
            y0, y1 = (0.0, length - 0.12) if (i % 2 == 0) else (0.12, length)
            add(rect((x0, y0), (x0 + bar_w, y1), layer=6))
            add(rect((x0, y0), (x0 + bar_w, y1), layer=8))
            add(rect((x0 + 0.01, y0 + 0.02), (x0 + 0.09, y0 + 0.10), layer=7))
            add(rect((x0 + 0.01, y1 - 0.10), (x0 + 0.09, y1 - 0.02), layer=7))
        p_bar = (0.0, -0.14, total_w, 0.0)
        n_bar = (0.0, length, total_w, length + 0.14)
        add(rect((p_bar[0], p_bar[1]), (p_bar[2], p_bar[3]), layer=6))
        add(rect((n_bar[0], n_bar[1]), (n_bar[2], n_bar[3]), layer=6))
        return c, {"P": p_bar, "N": n_bar}

    def shift(b, dx, dy):
        return (b[0] + dx, b[1] + dy, b[2] + dx, b[3] + dy)

    def build_stage(sid):
        c = lib.new_cell(f"STAGE_{sid}")
        m0_id, m1_id = sid * 2, sid * 2 + 1
        cm0, pm0 = build_mos(m0_id, 8 + (m0_id % 16), 1000 + ((m0_id // 16) % 64) * 50, 100 + ((m0_id // 1024) % 64) * 10)
        cm1, pm1 = build_mos(m1_id, 8 + (m1_id % 16), 1000 + ((m1_id // 16) % 64) * 50, 100 + ((m1_id // 1024) % 64) * 10)
        cp0, pp0 = build_passive(m0_id, 10 + (m0_id % 16), 2000 + ((m0_id // 16) % 64) * 100, 200 + ((m0_id // 1024) % 64) * 10)
        cp1, pp1 = build_passive(m1_id, 10 + (m1_id % 16), 2000 + ((m1_id // 16) % 64) * 100, 200 + ((m1_id // 1024) % 64) * 10)

        r0 = Ref(cm0, (0.0, 0.0)); c.add(r0); bm0 = r0.bounding_box()
        x_m1 = bm0[1][0] + 0.5
        r1 = Ref(cm1, (x_m1, 0.0)); c.add(r1); bm1 = r1.bounding_box()
        y_cap = max(bm0[1][1], bm1[1][1]) + 0.6
        rc0 = Ref(cp0, (0.0, y_cap)); c.add(rc0); bc0 = rc0.bounding_box()
        x_c1 = bc0[1][0] + 0.5
        rc1 = Ref(cp1, (x_c1, y_cap)); c.add(rc1); bc1 = rc1.bounding_box()

        s0 = pm0["S"]; s1 = shift(pm1["S"], x_m1, 0.0)
        d0 = pm0["D"]; d1 = shift(pm1["D"], x_m1, 0.0)
        p0 = shift(pp0["P"], 0.0, y_cap); p1 = shift(pp1["P"], x_c1, y_cap)
        n0 = shift(pp0["N"], 0.0, y_cap); n1 = shift(pp1["N"], x_c1, y_cap)
        c.add(rect((s0[0], s0[1]), (s1[2], s0[3]), layer=6))
        c.add(rect((d0[0], d0[1]), (d0[0] + 0.2, p0[3]), layer=6))
        c.add(rect((d1[0], d1[1]), (d1[0] + 0.2, p1[3]), layer=6))
        max_x = max(bm1[1][0], bc1[1][0])
        max_y = max(bc0[1][1], bc1[1][1])
        min_y = min(bm0[0][1], bm1[0][1])
        vdd_bar = (0.0, max_y + 0.2, max_x, max_y + 0.4)
        vss_bar = (0.0, min_y - 0.4, max_x, min_y - 0.2)
        c.add(rect((vdd_bar[0], vdd_bar[1]), (vdd_bar[2], vdd_bar[3]), layer=8))
        c.add(rect((vss_bar[0], vss_bar[1]), (vss_bar[2], vss_bar[3]), layer=8))
        c.add(rect((n0[0], n0[1]), (n0[0] + 0.2, vdd_bar[3]), layer=6))
        c.add(rect((n1[0], n1[1]), (n1[0] + 0.2, vdd_bar[3]), layer=6))
        return c

    def build_bank(bid):
        c = lib.new_cell(f"BANK_{bid}")
        cur_x = 0.0; min_y = 0.0; max_y = 0.0
        for k in range(8):
            cs = build_stage(bid * 8 + k)
            rs = Ref(cs, (cur_x, 0.0)); c.add(rs)
            bs = rs.bounding_box()
            if k == 0:
                min_y, max_y = bs[0][1], bs[1][1]
            else:
                if bs[0][1] < min_y: min_y = bs[0][1]
                if bs[1][1] > max_y: max_y = bs[1][1]
            cur_x = bs[1][0] + 1.0
        c.add(rect((0.0, max_y + 0.3), (cur_x - 1.0, max_y + 0.7), layer=8))
        c.add(rect((0.0, min_y - 0.7), (cur_x - 1.0, min_y - 0.3), layer=8))
        return c

    top = lib.new_cell("G3_ZERO_REUSE_TOP")
    cols = 40; cur_x = 0.0; cur_y = 0.0; row_h = 0.0
    for b in range(n_banks):
        if b > 0 and b % cols == 0:
            cur_x = 0.0; cur_y += row_h + 2.0; row_h = 0.0
        cb = build_bank(b)
        rb = Ref(cb, (cur_x, cur_y)); top.add(rb)
        bb = rb.bounding_box()
        bh = bb[1][1] - bb[0][1]
        if bh > row_h: row_h = bh
        cur_x = bb[1][0] + 2.0
    t_gen = time.perf_counter()
    lib.write_gds(out_gds)
    t_wr = time.perf_counter()

elif tool == "gdsfactory":
    import gdsfactory as gf
    gf.gpdk.PDK.activate()

    def rpts(x0, y0, x1, y1):
        return ((x0, y0), (x1, y0), (x1, y1), (x0, y1))

    def build_mos(uid, fingers, w_nm, l_nm):
        c = gf.Component(f"MOS_{uid}")
        w = w_nm * 1e-3; l = l_nm * 1e-3; sd = 0.22; pitch = l + sd; od_w = fingers * pitch + sd; g_ext = 0.15
        ap = c.add_polygon
        ap(rpts(0, 0, od_w, w), layer=(1, 0))
        for f in range(fingers):
            gx0 = sd + f * pitch
            ap(rpts(gx0, -g_ext, gx0 + l, w + g_ext), layer=(2, 0))
        c_rows = max(3, (w_nm - 200) // 160)
        for i in range(fingers + 1):
            cx0 = i * pitch + 0.05
            ap(rpts(cx0, 0, cx0 + 0.12, w), layer=(4, 0))
            for cr in range(c_rows):
                cy0 = 0.10 + cr * 0.16
                ap(rpts(cx0 + 0.02, cy0, cx0 + 0.10, cy0 + 0.08), layer=(3, 0))
        ap(rpts(sd, w + g_ext, od_w - sd, w + g_ext + 0.14), layer=(4, 0))
        ap(rpts(0, -g_ext - 0.24, od_w, -g_ext - 0.10), layer=(6, 0))
        ap(rpts(0, w + g_ext + 0.22, od_w, w + g_ext + 0.36), layer=(6, 0))
        for i in range(fingers + 1):
            vx0 = i * pitch + 0.07
            if i % 2 == 0:
                ap(rpts(vx0, -g_ext - 0.20, vx0 + 0.08, -g_ext - 0.12), layer=(5, 0))
            else:
                ap(rpts(vx0, w + g_ext + 0.24, vx0 + 0.08, w + g_ext + 0.32), layer=(5, 0))
        c.add_port(name="G", center=(od_w * 0.5, w + g_ext + 0.07), width=0.14, orientation=0, layer=(4, 0))
        c.add_port(name="S", center=(0.0, -g_ext - 0.17), width=0.14, orientation=180, layer=(6, 0))
        c.add_port(name="SR", center=(od_w, -g_ext - 0.17), width=0.14, orientation=0, layer=(6, 0))
        c.add_port(name="D", center=(0.1, w + g_ext + 0.29), width=0.20, orientation=90, layer=(6, 0))
        return c

    def build_passive(uid, bars, len_nm, pitch_nm):
        c = gf.Component(f"PASSIVE_{uid}")
        length = len_nm * 1e-3; pitch = pitch_nm * 1e-3; bar_w = 0.10; total_w = bars * pitch + bar_w
        ap = c.add_polygon
        for i in range(bars):
            x0 = i * pitch
            y0, y1 = (0.0, length - 0.12) if (i % 2 == 0) else (0.12, length)
            ap(rpts(x0, y0, x0 + bar_w, y1), layer=(6, 0))
            ap(rpts(x0, y0, x0 + bar_w, y1), layer=(8, 0))
            ap(rpts(x0 + 0.01, y0 + 0.02, x0 + 0.09, y0 + 0.10), layer=(7, 0))
            ap(rpts(x0 + 0.01, y1 - 0.10, x0 + 0.09, y1 - 0.02), layer=(7, 0))
        ap(rpts(0, -0.14, total_w, 0), layer=(6, 0))
        ap(rpts(0, length, total_w, length + 0.14), layer=(6, 0))
        c.add_port(name="P", center=(0.1, -0.07), width=0.20, orientation=270, layer=(6, 0))
        c.add_port(name="N", center=(0.1, length + 0.07), width=0.20, orientation=90, layer=(6, 0))
        return c

    def build_stage(sid):
        c = gf.Component(f"STAGE_{sid}")
        m0_id, m1_id = sid * 2, sid * 2 + 1
        cm0 = build_mos(m0_id, 8 + (m0_id % 16), 1000 + ((m0_id // 16) % 64) * 50, 100 + ((m0_id // 1024) % 64) * 10)
        cm1 = build_mos(m1_id, 8 + (m1_id % 16), 1000 + ((m1_id // 16) % 64) * 50, 100 + ((m1_id // 1024) % 64) * 10)
        cp0 = build_passive(m0_id, 10 + (m0_id % 16), 2000 + ((m0_id // 16) % 64) * 100, 200 + ((m0_id // 1024) % 64) * 10)
        cp1 = build_passive(m1_id, 10 + (m1_id % 16), 2000 + ((m1_id // 16) % 64) * 100, 200 + ((m1_id // 1024) % 64) * 10)

        r0 = c.add_ref(cm0); bm0 = r0.dbbox()
        r1 = c.add_ref(cm1); r1.dmove((bm0.right + 0.5, 0.0)); bm1 = r1.dbbox()
        y_cap = max(bm0.top, bm1.top) + 0.6
        rc0 = c.add_ref(cp0); rc0.dmove((0.0, y_cap)); bc0 = rc0.dbbox()
        rc1 = c.add_ref(cp1); rc1.dmove((bc0.right + 0.5, y_cap)); bc1 = rc1.dbbox()

        s0 = r0.ports["S"].dcenter; s1 = r1.ports["SR"].dcenter
        d0 = r0.ports["D"].dcenter; d1 = r1.ports["D"].dcenter
        p0 = rc0.ports["P"].dcenter; p1 = rc1.ports["P"].dcenter
        n0 = rc0.ports["N"].dcenter; n1 = rc1.ports["N"].dcenter
        c.add_polygon(rpts(s0[0], s0[1] - 0.07, s1[0], s0[1] + 0.07), layer=(6, 0))
        c.add_polygon(rpts(d0[0] - 0.1, d0[1] - 0.07, d0[0] + 0.1, p0[1] + 0.07), layer=(6, 0))
        c.add_polygon(rpts(d1[0] - 0.1, d1[1] - 0.07, d1[0] + 0.1, p1[1] + 0.07), layer=(6, 0))
        max_x = max(bm1.right, bc1.right)
        max_y = max(bc0.top, bc1.top)
        min_y = min(bm0.bottom, bm1.bottom)
        c.add_polygon(rpts(0, max_y + 0.2, max_x, max_y + 0.4), layer=(8, 0))
        c.add_polygon(rpts(0, min_y - 0.4, max_x, min_y - 0.2), layer=(8, 0))
        c.add_polygon(rpts(n0[0] - 0.1, n0[1] - 0.07, n0[0] + 0.1, max_y + 0.4), layer=(6, 0))
        c.add_polygon(rpts(n1[0] - 0.1, n1[1] - 0.07, n1[0] + 0.1, max_y + 0.4), layer=(6, 0))
        c.add_port(name="VDD", center=(max_x * 0.5, max_y + 0.3), width=0.2, orientation=0, layer=(8, 0))
        c.add_port(name="VSS", center=(max_x * 0.5, min_y - 0.3), width=0.2, orientation=0, layer=(8, 0))
        return c

    def build_bank(bid):
        c = gf.Component(f"BANK_{bid}")
        cur_x = 0.0; min_y = 0.0; max_y = 0.0
        for k in range(8):
            cs = build_stage(bid * 8 + k)
            rs = c.add_ref(cs); rs.dmove((cur_x, 0.0))
            bs = rs.dbbox()
            if k == 0:
                min_y, max_y = bs.bottom, bs.top
            else:
                if bs.bottom < min_y: min_y = bs.bottom
                if bs.top > max_y: max_y = bs.top
            cur_x = bs.right + 1.0
        c.add_polygon(rpts(0.0, max_y + 0.3, cur_x - 1.0, max_y + 0.7), layer=(8, 0))
        c.add_polygon(rpts(0.0, min_y - 0.7, cur_x - 1.0, min_y - 0.3), layer=(8, 0))
        return c

    top = gf.Component("G3_ZERO_REUSE_TOP")
    cols = 40; cur_x = 0.0; cur_y = 0.0; row_h = 0.0
    for b in range(n_banks):
        if b > 0 and b % cols == 0:
            cur_x = 0.0; cur_y += row_h + 2.0; row_h = 0.0
        cb = build_bank(b)
        rb = top.add_ref(cb); rb.dmove((cur_x, cur_y))
        bb = rb.dbbox()
        bh = bb.top - bb.bottom
        if bh > row_h: row_h = bh
        cur_x = bb.right + 2.0
    t_gen = time.perf_counter()
    top.write_gds(out_gds)
    t_wr = time.perf_counter()

else:
    raise SystemExit(f"unknown tool: {tool}")

print("STAGE_JSON=" + json.dumps({
    "gen_ms": round((t_gen - t0) * 1000.0, 2),
    "write_ms": round((t_wr - t_gen) * 1000.0, 2),
    "total_py_ms": round((t_wr - t0) * 1000.0, 2),
}), flush=True)
'''
    path.write_text(src, encoding="utf-8", newline="\n")
