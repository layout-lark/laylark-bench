#!/usr/bin/env python3
"""Generate 100% synthetic, multi-hierarchy, multi-layer GDSII files for viewing benchmarks."""
from __future__ import annotations

import argparse
import struct
import time
from pathlib import Path

SCALE_SPECS = {
    "tiny": {"blocks": 4, "tiles_side": 40, "layers": 8},       # ~2.7 MiB (unit-test scale)
    "small": {"blocks": 4, "tiles_side": 85, "layers": 8},      # ~12 MiB
    "medium": {"blocks": 9, "tiles_side": 150, "layers": 10},   # ~106 MiB
    "large": {"blocks": 16, "tiles_side": 320, "layers": 12},   # ~1.0 GiB
}


def _gds_rec(header_u16: int, payload: bytes = b"") -> bytes:
    if len(payload) % 2 == 1:
        payload += b"\x00"
    return struct.pack(">HH", 4 + len(payload), header_u16) + payload


def _gds_str(header_u16: int, text: str) -> bytes:
    raw = text.encode("ascii")
    if len(raw) % 2 == 1:
        raw += b"\x00"
    return struct.pack(">HH", 4 + len(raw), header_u16) + raw


def generate_synthetic_gds(out_path: Path, *, blocks: int, tiles_side: int, layers: int) -> dict:
    """Create a synthetic multi-layer hierarchical GDSII stream on abstract layers 10..10+layers-1."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    cols = max(1, int(blocks ** 0.5))
    pitch_dbu = tiles_side * 2000 + 40_000

    try:
        import klayout.db as kdb  # type: ignore
    except ImportError:
        kdb = None

    if kdb is not None:
        ly = kdb.Layout()
        ly.dbu = 0.001
        top = ly.create_cell("SYNTH_CHIP_TOP")
        Box = kdb.Box
        for b in range(blocks):
            blk = ly.create_cell(f"SYNTH_BLK_{b}")
            for li_idx in range(layers):
                li = ly.layer(10 + li_idx, 0)
                sh = blk.shapes(li)
                ins = sh.insert
                off = (li_idx * 120 + b * 70) % 700
                w = 800 + (li_idx % 4) * 150
                for r in range(tiles_side):
                    y0 = r * 2000 + off
                    y1 = y0 + w
                    for c in range(tiles_side):
                        if (r + c + li_idx) % 7 == 0:
                            continue
                        x0 = c * 2000 + off
                        ins(Box(x0, y0, x0 + w, y1))
            gx = (b % cols) * pitch_dbu
            gy = (b // cols) * pitch_dbu
            top.insert(kdb.CellInstArray(blk.cell_index(), kdb.Trans(gx, gy)))
        ly.write(str(out_path))
        gen = "klayout.db"
    else:
        units_payload = bytes.fromhex("3e4189374bc6a7ef3944b82fa09b5a53")
        ts_zero = b"\x00" * 24
        rec_boundary = _gds_rec(0x0800)
        rec_dt0 = _gds_rec(0x0E02, struct.pack(">h", 0))
        rec_endel = _gds_rec(0x1100)
        pack_xy = struct.Struct(">HH10i").pack

        with out_path.open("wb") as f:
            f.write(_gds_rec(0x0002, struct.pack(">H", 600)))
            f.write(_gds_rec(0x0102, ts_zero))
            f.write(_gds_str(0x0206, "SYNTH_BENCH_LIB"))
            f.write(_gds_rec(0x0305, units_payload))

            for b in range(blocks):
                f.write(_gds_rec(0x0502, ts_zero))
                f.write(_gds_str(0x0606, f"SYNTH_BLK_{b}"))
                for li_idx in range(layers):
                    prefix = rec_boundary + _gds_rec(0x0D02, struct.pack(">h", 10 + li_idx)) + rec_dt0
                    off = (li_idx * 120 + b * 70) % 700
                    w = 800 + (li_idx % 4) * 150
                    buf = bytearray()
                    for r in range(tiles_side):
                        y0 = r * 2000 + off
                        y1 = y0 + w
                        for c in range(tiles_side):
                            if (r + c + li_idx) % 7 == 0:
                                continue
                            x0 = c * 2000 + off
                            x1 = x0 + w
                            buf.extend(prefix)
                            buf.extend(pack_xy(44, 0x1003, x0, y0, x1, y0, x1, y1, x0, y1, x0, y0))
                            buf.extend(rec_endel)
                        if len(buf) >= 1 << 20:
                            f.write(buf)
                            buf.clear()
                    if buf:
                        f.write(buf)
                f.write(_gds_rec(0x0700))

            f.write(_gds_rec(0x0502, ts_zero))
            f.write(_gds_str(0x0606, "SYNTH_CHIP_TOP"))
            for b in range(blocks):
                gx = (b % cols) * pitch_dbu
                gy = (b // cols) * pitch_dbu
                f.write(_gds_rec(0x0A00))
                f.write(_gds_str(0x1206, f"SYNTH_BLK_{b}"))
                f.write(_gds_rec(0x1003, struct.pack(">2i", gx, gy)))
                f.write(rec_endel)
            f.write(_gds_rec(0x0700))
            f.write(_gds_rec(0x0400))
        gen = "pure_python"

    size_bytes = out_path.stat().st_size
    return {
        "path": str(out_path),
        "generator": gen,
        "blocks": blocks,
        "tiles_side": tiles_side,
        "layers": layers,
        "size_bytes": size_bytes,
        "size_mib": round(size_bytes / (1024 * 1024), 2),
        "elapsed_s": round(time.perf_counter() - t0, 2),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Generate a synthetic multi-layer GDSII file for view benchmarks.")
    ap.add_argument("--scale", choices=tuple(SCALE_SPECS.keys()), default="small")
    ap.add_argument("--out", type=Path, required=True, help="Output .gds path")
    args = ap.parse_args(argv)

    spec = SCALE_SPECS[args.scale]
    info = generate_synthetic_gds(args.out, **spec)
    print(
        f"Generated {info['path']} ({info['size_mib']} MiB, {info['blocks']} blocks, "
        f"{info['layers']} layers, gen={info['generator']}, {info['elapsed_s']}s)",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
