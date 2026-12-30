"""GDSII framing, MD5, and optional klayout.db structural/zero-reuse verification."""
from __future__ import annotations

import hashlib
import time
from pathlib import Path

GDS_HEADER_PREFIX = b"\x00\x06\x00\x02"
GDS_ENDLIB_TAIL = b"\x00\x04\x04\x00"


def gds_digest_and_framing(path: Path) -> dict:
    """Stream-hash a GDSII file and validate HEADER and ENDLIB markers."""
    if not path.is_file():
        return {"valid": False, "error": "file_missing"}
    size_bytes = path.stat().st_size
    if size_bytes < 28:
        return {"valid": False, "size_bytes": size_bytes, "error": "file_too_small"}

    h = hashlib.md5()
    hdr = b""
    tail = b""
    with path.open("rb") as f:
        first = True
        while True:
            chunk = f.read(8 * 1024 * 1024)
            if not chunk:
                break
            if first:
                hdr = chunk[:6]
                first = False
            tail = (tail + chunk)[-4:]
            h.update(chunk)

    header_ok = hdr[:4] == GDS_HEADER_PREFIX
    endlib_ok = tail == GDS_ENDLIB_TAIL
    return {
        "valid": header_ok and endlib_ok,
        "size_bytes": size_bytes,
        "size_mib": round(size_bytes / (1024 * 1024), 2),
        "size_gib": round(size_bytes / (1024 ** 3), 4),
        "md5": h.hexdigest(),
        "header_ok": header_ok,
        "endlib_ok": endlib_ok,
        "tail_hex": tail.hex(),
    }


def validate_gds(
    path: Path,
    *,
    check_zero_reuse: bool = False,
    structural: bool = True,
) -> dict:
    """Validate framing + MD5, and optionally structural stats via klayout.db."""
    info = gds_digest_and_framing(path)
    if not info.get("valid") or not structural:
        return info

    try:
        import klayout.db as kdb  # type: ignore
    except ImportError:
        info["structural_verifier"] = "skipped (klayout.db not installed)"
        return info

    t0 = time.perf_counter()
    ly = kdb.Layout()
    ly.read(str(path))
    cells = ly.cells()
    top_cells = [c.name for c in ly.top_cells()]
    layer_list = sorted((ly.get_info(li).layer, ly.get_info(li).datatype) for li in ly.layer_indices())
    total_shapes = 0
    total_insts = 0
    max_parent_refs = 0
    ref_counts: dict[int, int] = {}

    if check_zero_reuse or cells <= 200_000:
        for ci in range(cells):
            cell = ly.cell(ci)
            total_insts += cell.child_instances()
            if check_zero_reuse:
                for inst in cell.each_inst():
                    tid = inst.cell_index
                    mult = max(1, int(inst.size())) if hasattr(inst, "size") else 1
                    cnt = ref_counts.get(tid, 0) + mult
                    ref_counts[tid] = cnt
                    if cnt > max_parent_refs:
                        max_parent_refs = cnt
            for li in ly.layer_indices():
                total_shapes += cell.shapes(li).size()

    struct_info: dict = {
        "cells": cells,
        "top_cells_count": len(top_cells),
        "layers_count": len(layer_list),
        "layers": [list(x) for x in layer_list],
        "shapes": total_shapes,
        "instances": total_insts,
        "validate_ms": round((time.perf_counter() - t0) * 1000.0, 1),
    }
    if check_zero_reuse:
        struct_info["max_parent_refs"] = max_parent_refs
        struct_info["zero_reuse_verified"] = max_parent_refs <= 1 and len(top_cells) == 1

    info["struct"] = struct_info
    return info
