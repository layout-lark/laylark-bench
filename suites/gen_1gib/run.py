#!/usr/bin/env python3
"""Runner for the >1 GiB GDSII generation benchmark suite (G1 / G2 / G3)."""
from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from common.gds_verify import validate_gds
from common.runner import (
    detect_tool_versions,
    read_loadavg,
    resolve_laylark_bin,
    run_timed_cmd,
    save_json_atomic,
)
from suites.gen_1gib.workloads import (
    ensure_g2_macros,
    write_g1_lyk,
    write_g1_worker_py,
    write_g2_lyk,
    write_g2_worker_py,
    write_g3_lyk,
    write_g3_worker_py,
)

SCALE_PRESETS = {
    "smoke": {
        "g1": {"nx": 148, "ny": 148},
        "g2": {"count": 4, "tiles_side": 90, "pitch_um": 250},
        "g3": {"n_banks": 32},
    },
    "100m": {
        "g1": {"nx": 468, "ny": 468},
        "g2": {"count": 1, "tiles_side": 580, "pitch_um": 1400},
        "g3": {"n_banks": 360},
    },
    "full": {
        "g1": {"nx": 1490, "ny": 1490},
        "g2": {"count": 9, "tiles_side": 580, "pitch_um": 1400},
        "g3": {"n_banks": 3650},
    },
}


VALID_TOOLS = ("laylark", "klayout", "klayout_tuned", "gdstk", "gdsfactory")


def _prep_fresh_dir(path: Path, *, allow_existing_clean: bool = False) -> Path:
    if path.exists():
        if any(path.iterdir()):
            if not allow_existing_clean:
                raise RuntimeError(
                    f"Refusing to overwrite non-empty directory: {path} "
                    "(pass an empty --work-dir or remove previous outputs first)"
                )
            shutil.rmtree(path)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _count_files(path: Path) -> int:
    if not path.exists():
        return 0
    return sum(1 for p in path.rglob("*") if p.is_file())


def run_g1(
    *,
    work_dir: Path,
    spill_dir: Path,
    nx: int,
    ny: int,
    tools: list[str],
    laylark_bin: Path | None,
    python_bin: str,
    timeout_s: int,
    check_c2: bool,
    keep_outputs: bool,
) -> dict:
    wdir = _prep_fresh_dir(work_dir / "g1")
    lyk_p = wdir / "g1_fill.lyk"
    worker_p = wdir / "g1_worker.py"
    write_g1_lyk(lyk_p, nx, ny)
    write_g1_worker_py(worker_p)

    result: dict = {"nx": nx, "ny": ny, "runs": {}}

    def _run_laylark(tag: str, max_mem: str | None) -> None:
        assert laylark_bin is not None
        out_gds = wdir / f"out_{tag}.gds"
        sdir = _prep_fresh_dir(spill_dir / f"g1_{tag}", allow_existing_clean=True)
        cmd: list[str | Path] = [
            laylark_bin, "build", lyk_p, "-o", out_gds,
            "--no-cache", "--force", "--max-steps", "4000000000", "--spill-dir", sdir,
        ]
        if max_mem is not None:
            cmd += ["--max-memory", max_mem]
        res = run_timed_cmd(cmd, cwd=wdir, timeout_s=timeout_s)
        res["max_memory_arg"] = max_mem or "default(256MiB)"
        res["residual_spill_files"] = _count_files(sdir)
        if res["ok"] and out_gds.is_file():
            res["gds"] = validate_gds(out_gds, check_zero_reuse=False)
        if not keep_outputs and out_gds.exists():
            out_gds.unlink()
        shutil.rmtree(sdir, ignore_errors=True)
        result["runs"][tag] = res
        g = res.get("gds") or {}
        print(
            f"  [G1 | {tag}] status={res['status']} wall={res['wall_s']}s "
            f"rss={res.get('exact_rss_mb')}MB size={g.get('size_mib')}MiB md5={(g.get('md5') or '')[:12]} "
            f"spill_left={res['residual_spill_files']}",
            flush=True,
        )

    for tool in tools:
        if tool == "laylark":
            _run_laylark("laylark_default_256MiB", None)
            if check_c2:
                _run_laylark("laylark_1GiB", "1073741824")
                m1 = (result["runs"]["laylark_default_256MiB"].get("gds") or {}).get("md5")
                m2 = (result["runs"]["laylark_1GiB"].get("gds") or {}).get("md5")
                result["c2_md5_exact_match"] = bool(m1 and m1 == m2)
        elif tool in ("klayout", "gdstk", "gdsfactory"):
            out_gds = wdir / f"out_{tool}.gds"
            res = run_timed_cmd([python_bin, worker_p, tool, str(nx), str(ny), out_gds], cwd=wdir, timeout_s=timeout_s)
            if res["ok"] and out_gds.is_file():
                res["gds"] = validate_gds(out_gds, check_zero_reuse=False)
            if not keep_outputs and out_gds.exists():
                out_gds.unlink()
            result["runs"][tool] = res
            g = res.get("gds") or {}
            print(
                f"  [G1 | {tool}] status={res['status']} wall={res['wall_s']}s "
                f"rss={res.get('exact_rss_mb')}MB size={g.get('size_mib')}MiB",
                flush=True,
            )

    return result


def run_g2(
    *,
    work_dir: Path,
    spill_dir: Path,
    count: int,
    tiles_side: int,
    pitch_um: int,
    tools: list[str],
    laylark_bin: Path | None,
    python_bin: str,
    timeout_s: int,
    check_c2: bool,
    keep_outputs: bool,
) -> dict:
    wdir = _prep_fresh_dir(work_dir / "g2")
    macro_dir = wdir / "macros"
    macro_info = ensure_g2_macros(macro_dir, count, tiles_side)
    print(
        f"  [G2] prepared {count} synthetic macros ({macro_info['total_mib']} MiB, "
        f"gen={macro_info['generator']}, {macro_info['prep_s']}s)",
        flush=True,
    )

    lyk_pass = wdir / "g2_passthrough.lyk"
    lyk_reenc = wdir / "g2_reencode.lyk"
    worker_p = wdir / "g2_worker.py"
    write_g2_lyk(lyk_pass, count, pitch_um, reencode=False)
    write_g2_lyk(lyk_reenc, count, pitch_um, reencode=True)
    write_g2_worker_py(worker_p)

    result: dict = {"macros": macro_info, "runs": {}}

    def _run_laylark(tag: str, lyk_file: Path, max_mem: str | None, *, no_spill: bool = False) -> None:
        assert laylark_bin is not None
        out_gds = wdir / f"out_{tag}.gds"
        sdir = _prep_fresh_dir(spill_dir / f"g2_{tag}", allow_existing_clean=True)
        cmd: list[str | Path] = [
            laylark_bin, "build", lyk_file, "-o", out_gds,
            "--gds-path", macro_dir, "--no-cache", "--force",
        ]
        if no_spill:
            cmd.append("--no-spill")
        else:
            cmd += ["--spill-dir", sdir]
        if max_mem is not None:
            cmd += ["--max-memory", max_mem]
        res = run_timed_cmd(cmd, cwd=wdir, timeout_s=timeout_s)
        res["max_memory_arg"] = max_mem or "default(256MiB)"
        res["residual_spill_files"] = _count_files(sdir)
        if no_spill:
            res["expected_abort"] = True
            res["guard_ok"] = res.get("rc") == 2 and "limit:memory" in (res.get("error_tail") or "")
        if res["ok"] and out_gds.is_file():
            res["gds"] = validate_gds(out_gds, check_zero_reuse=False)
        if not keep_outputs and out_gds.exists():
            out_gds.unlink()
        shutil.rmtree(sdir, ignore_errors=True)
        result["runs"][tag] = res
        g = res.get("gds") or {}
        print(
            f"  [G2 | {tag}] status={res['status']} wall={res['wall_s']}s "
            f"rss={res.get('exact_rss_mb')}MB size={g.get('size_mib')}MiB md5={(g.get('md5') or '')[:12]}",
            flush=True,
        )

    try:
        for tool in tools:
            if tool == "laylark":
                _run_laylark("laylark_passthrough_256MiB", lyk_pass, None)
                _run_laylark("laylark_reencode_256MiB", lyk_reenc, None)
                if check_c2:
                    _run_laylark("laylark_passthrough_1GiB", lyk_pass, "1073741824")
                    m1 = (result["runs"]["laylark_passthrough_256MiB"].get("gds") or {}).get("md5")
                    m2 = (result["runs"]["laylark_passthrough_1GiB"].get("gds") or {}).get("md5")
                    result["c2_md5_exact_match"] = bool(m1 and m1 == m2)
                    if macro_info["total_mib"] > 300:
                        _run_laylark("laylark_no_spill_guard", lyk_pass, None, no_spill=True)
            elif tool in ("klayout", "gdstk", "gdsfactory"):
                out_gds = wdir / f"out_{tool}.gds"
                res = run_timed_cmd(
                    [python_bin, worker_p, tool, macro_dir, str(count), str(pitch_um), out_gds],
                    cwd=wdir,
                    timeout_s=timeout_s,
                )
                if res["ok"] and out_gds.is_file():
                    res["gds"] = validate_gds(out_gds, check_zero_reuse=False)
                if not keep_outputs and out_gds.exists():
                    out_gds.unlink()
                result["runs"][tool] = res
                g = res.get("gds") or {}
                print(
                    f"  [G2 | {tool}] status={res['status']} wall={res['wall_s']}s "
                    f"rss={res.get('exact_rss_mb')}MB size={g.get('size_mib')}MiB",
                    flush=True,
                )
    finally:
        if not keep_outputs:
            shutil.rmtree(macro_dir, ignore_errors=True)

    return result


def run_g3(
    *,
    work_dir: Path,
    spill_dir: Path,
    n_banks: int,
    tools: list[str],
    laylark_bin: Path | None,
    python_bin: str,
    timeout_s: int,
    check_c2: bool,
    keep_outputs: bool,
) -> dict:
    wdir = _prep_fresh_dir(work_dir / "g3")
    lyk_p = wdir / "g3_zero_reuse.lyk"
    worker_p = wdir / "g3_worker.py"
    write_g3_lyk(lyk_p, n_banks)
    write_g3_worker_py(worker_p)

    expected_cells = 1 + 41 * n_banks
    result: dict = {"n_banks": n_banks, "expected_unique_cells": expected_cells, "runs": {}}

    def _run_laylark(tag: str, max_mem: str | None) -> None:
        assert laylark_bin is not None
        out_gds = wdir / f"out_{tag}.gds"
        sdir = _prep_fresh_dir(spill_dir / f"g3_{tag}", allow_existing_clean=True)
        cmd: list[str | Path] = [
            laylark_bin, "build", lyk_p, "-o", out_gds,
            "--no-cache", "--force", "--max-steps", "4000000000", "--spill-dir", sdir,
        ]
        if max_mem is not None:
            cmd += ["--max-memory", max_mem]
        res = run_timed_cmd(cmd, cwd=wdir, timeout_s=timeout_s)
        res["max_memory_arg"] = max_mem or "default(256MiB)"
        res["residual_spill_files"] = _count_files(sdir)
        if res.get("exact_rss_mb") is not None:
            res["kib_per_cell"] = round(res["exact_rss_mb"] * 1024.0 / expected_cells, 2)
        if res["ok"] and out_gds.is_file():
            res["gds"] = validate_gds(out_gds, check_zero_reuse=True)
        if not keep_outputs and out_gds.exists():
            out_gds.unlink()
        shutil.rmtree(sdir, ignore_errors=True)
        result["runs"][tag] = res
        g = res.get("gds") or {}
        st = g.get("struct") or {}
        print(
            f"  [G3 | {tag}] status={res['status']} wall={res['wall_s']}s "
            f"rss={res.get('exact_rss_mb')}MB ({res.get('kib_per_cell')} KiB/cell) "
            f"size={g.get('size_mib')}MiB zero_reuse={st.get('zero_reuse_verified')}",
            flush=True,
        )

    for tool in tools:
        if tool == "laylark":
            if n_banks >= 1000:
                _run_laylark("laylark_512MiB", "536870912")
                if check_c2:
                    _run_laylark("laylark_1GiB", "1073741824")
                    m1 = (result["runs"]["laylark_512MiB"].get("gds") or {}).get("md5")
                    m2 = (result["runs"]["laylark_1GiB"].get("gds") or {}).get("md5")
                    result["c2_md5_exact_match"] = bool(m1 and m1 == m2)
            else:
                _run_laylark("laylark_default_256MiB", None)
                if check_c2:
                    _run_laylark("laylark_1GiB", "1073741824")
                    m1 = (result["runs"]["laylark_default_256MiB"].get("gds") or {}).get("md5")
                    m2 = (result["runs"]["laylark_1GiB"].get("gds") or {}).get("md5")
                    result["c2_md5_exact_match"] = bool(m1 and m1 == m2)
        elif tool in ("klayout", "klayout_tuned", "gdstk", "gdsfactory"):
            out_gds = wdir / f"out_{tool}.gds"
            res = run_timed_cmd([python_bin, worker_p, tool, str(n_banks), out_gds], cwd=wdir, timeout_s=timeout_s)
            if res["ok"] and out_gds.is_file():
                res["gds"] = validate_gds(out_gds, check_zero_reuse=True)
            if not keep_outputs and out_gds.exists():
                out_gds.unlink()
            result["runs"][tool] = res
            g = res.get("gds") or {}
            print(
                f"  [G3 | {tool}] status={res['status']} wall={res['wall_s']}s "
                f"rss={res.get('exact_rss_mb')}MB size={g.get('size_mib')}MiB",
                flush=True,
            )

    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run >1 GiB GDSII generation benchmarks (G1/G2/G3).")
    ap.add_argument("--suite", choices=("g1", "g2", "g3", "all"), default="all")
    ap.add_argument("--scale", choices=("smoke", "100m", "full"), default="smoke")
    ap.add_argument(
        "--tools",
        default="laylark",
        help="Comma-separated tools: laylark,klayout,klayout_tuned,gdstk,gdsfactory",
    )
    ap.add_argument("--laylark-bin", help="Path to laylark CLI binary (or set LAYLARK_BIN / PATH)")
    ap.add_argument("--python-bin", default=sys.executable, help="Python executable for open-source tool workers")
    ap.add_argument("--work-dir", type=Path, help="Working directory (default: temporary directory)")
    ap.add_argument("--spill-dir", type=Path, help="Spill directory for Laylark (default: <work-dir>/spill)")
    ap.add_argument("--out", type=Path, help="Optional JSON output report path")
    ap.add_argument("--timeout", type=int, default=600, help="Per-run timeout in seconds (default: 600)")
    ap.add_argument("--check-c2", action="store_true", help="Also run multi-budget C2 MD5 determinism checks")
    ap.add_argument("--keep-outputs", action="store_true", help="Keep generated GDS and macro files after verification")
    args = ap.parse_args(argv)

    tools = [t.strip() for t in args.tools.split(",") if t.strip()]
    if not tools:
        ap.error("--tools must specify at least one tool")
    unknown = [t for t in tools if t not in VALID_TOOLS]
    if unknown:
        ap.error(f"Unknown tool(s): {', '.join(unknown)} (valid: {', '.join(VALID_TOOLS)})")
    if args.keep_outputs and args.work_dir is None:
        ap.error("--keep-outputs requires an explicit --work-dir so retained outputs are not deleted")
    laylark_bin = resolve_laylark_bin(args.laylark_bin) if "laylark" in tools else None
    preset = SCALE_PRESETS[args.scale]

    temp_ctx = tempfile.TemporaryDirectory(prefix="laylark_bench_gen1gib_") if args.work_dir is None else None
    try:
        work_dir = Path(temp_ctx.name) if temp_ctx is not None else args.work_dir.resolve()
        work_dir.mkdir(parents=True, exist_ok=True)
        spill_dir = args.spill_dir.resolve() if args.spill_dir else (work_dir / "spill")
        spill_dir.mkdir(parents=True, exist_ok=True)

        report: dict = {
            "suite": "laylark_bench_gen_1gib",
            "scale": args.scale,
            "tools": tools,
            "versions": detect_tool_versions(laylark_bin, args.python_bin),
            "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "loadavg_start": read_loadavg(),
            "results": {},
        }

        if args.suite in ("g1", "all"):
            print(f"\n=== G1 ({args.scale}) ===", flush=True)
            report["results"]["G1"] = run_g1(
                work_dir=work_dir,
                spill_dir=spill_dir,
                nx=preset["g1"]["nx"],
                ny=preset["g1"]["ny"],
                tools=tools,
                laylark_bin=laylark_bin,
                python_bin=args.python_bin,
                timeout_s=args.timeout,
                check_c2=args.check_c2,
                keep_outputs=args.keep_outputs,
            )

        if args.suite in ("g2", "all"):
            print(f"\n=== G2 ({args.scale}) ===", flush=True)
            report["results"]["G2"] = run_g2(
                work_dir=work_dir,
                spill_dir=spill_dir,
                count=preset["g2"]["count"],
                tiles_side=preset["g2"]["tiles_side"],
                pitch_um=preset["g2"]["pitch_um"],
                tools=tools,
                laylark_bin=laylark_bin,
                python_bin=args.python_bin,
                timeout_s=args.timeout,
                check_c2=args.check_c2,
                keep_outputs=args.keep_outputs,
            )

        if args.suite in ("g3", "all"):
            print(f"\n=== G3 ({args.scale}) ===", flush=True)
            report["results"]["G3"] = run_g3(
                work_dir=work_dir,
                spill_dir=spill_dir,
                n_banks=preset["g3"]["n_banks"],
                tools=tools,
                laylark_bin=laylark_bin,
                python_bin=args.python_bin,
                timeout_s=args.timeout,
                check_c2=args.check_c2,
                keep_outputs=args.keep_outputs,
            )

        failures: list[str] = []
        for suite_name, sres in report["results"].items():
            if not sres.get("runs"):
                failures.append(f"{suite_name}: no runs executed")
            if args.check_c2 and "laylark" in tools and not sres.get("c2_md5_exact_match"):
                failures.append(f"{suite_name}: C2 MD5 parity mismatch")
            for rname, r in (sres.get("runs") or {}).items():
                if r.get("residual_spill_files", 0) != 0:
                    failures.append(f"{suite_name}.{rname}: residual spill files={r['residual_spill_files']}")
                if r.get("expected_abort"):
                    if not r.get("guard_ok"):
                        failures.append(f"{suite_name}.{rname}: expected limit:memory guard failed")
                    continue
                if not r.get("ok"):
                    failures.append(f"{suite_name}.{rname}: status={r.get('status')} rc={r.get('rc')}")
                    continue
                g = r.get("gds") or {}
                if not g.get("valid"):
                    failures.append(f"{suite_name}.{rname}: invalid GDS output")
                st = g.get("struct") or {}
                if suite_name == "G3" and st and not st.get("zero_reuse_verified"):
                    failures.append(f"{suite_name}.{rname}: zero-reuse invariant failed")

        report["ok"] = not failures
        if failures:
            report["failures"] = failures
        report["finished_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        report["loadavg_end"] = read_loadavg()

        if args.out:
            save_json_atomic(args.out, report)
            print(f"\nSaved report -> {args.out}", flush=True)

        if failures:
            print("gen_1gib: FAILED:", file=sys.stderr)
            for item in failures:
                print(f"  - {item}", file=sys.stderr)
            return 1
    finally:
        if temp_ctx is not None:
            temp_ctx.cleanup()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
