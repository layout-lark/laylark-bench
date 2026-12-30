#!/usr/bin/env python3
"""Runner for core evaluation microbenchmarks (M1-M5)."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import shutil
import statistics
import subprocess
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
from suites.micro.workloads import (
    M1_LYK,
    M4B_LYK,
    make_m2a_lyk,
    make_m2b_lyk,
    make_m2c_lyk,
    make_m3_lyk,
    make_m4a_lyk,
    write_micro_worker_py,
)

VALID_TOOLS = ("laylark", "klayout", "gdstk", "gdsfactory")


def _count_files(path: Path) -> int:
    if not path.exists():
        return 0
    return sum(1 for p in path.rglob("*") if p.is_file())


def _bench_rounds(cmd: list[str | Path], cwd: Path, rounds: int, timeout_s: int) -> dict:
    # 1 warmup + N measured rounds
    warm = run_timed_cmd(cmd, cwd=cwd, timeout_s=timeout_s)
    if not warm["ok"]:
        return warm
    samples = [run_timed_cmd(cmd, cwd=cwd, timeout_s=timeout_s) for _ in range(rounds)]
    failed = next((s for s in samples if not s["ok"]), None)
    if failed is not None:
        return failed
    walls = sorted(s["wall_ms"] for s in samples)
    rss_vals = [s["exact_rss_mb"] for s in samples if s.get("exact_rss_mb") is not None]
    return {
        "ok": True,
        "rounds": rounds,
        "wall_ms_median": round(statistics.median(walls), 2),
        "wall_ms_min": round(walls[0], 2),
        "wall_ms_max": round(walls[-1], 2),
        "exact_rss_mb_max": max(rss_vals) if rss_vals else None,
    }


def _run_parallel_pool(
    laylark_bin: Path,
    lyk_file: Path,
    work_dir: Path,
    workers: int,
    n_jobs: int,
    timeout_s: int,
) -> dict:
    t0 = time.perf_counter()

    def _one(idx: int) -> int:
        out_gds = work_dir / f"par_{workers}_{idx}.gds"
        try:
            proc = subprocess.run(
                [str(laylark_bin), "build", str(lyk_file), "-o", str(out_gds), "--no-cache", "--force"],
                cwd=str(work_dir),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=timeout_s,
                check=False,
            )
            rc = proc.returncode
        except subprocess.TimeoutExpired:
            rc = -9
        finally:
            if out_gds.exists():
                out_gds.unlink()
        return rc

    with ThreadPoolExecutor(max_workers=workers) as ex:
        rcs = list(ex.map(_one, range(n_jobs)))
    dt = time.perf_counter() - t0
    failed = sum(1 for rc in rcs if rc != 0)
    succeeded = n_jobs - failed
    return {
        "ok": failed == 0,
        "workers": workers,
        "jobs": n_jobs,
        "succeeded": succeeded,
        "failed": failed,
        "wall_s": round(dt, 3),
        "builds_per_sec": round(succeeded / dt, 2) if (dt > 0 and succeeded > 0) else 0.0,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run Laylark core evaluation microbenchmarks (M1-M5).")
    ap.add_argument("--tools", default="laylark", help="Comma-separated: laylark,klayout,gdstk,gdsfactory")
    ap.add_argument("--rounds", type=int, default=3, help="Measured rounds per case (default: 3)")
    ap.add_argument("--bool-side", type=int, default=15, help="M3 boolean grid side (default: 15 -> 225 holes)")
    ap.add_argument("--m4-cells", type=int, default=500, help="M4a unique cell count (default: 500)")
    ap.add_argument("--m4-shapes", type=int, default=4000, help="M4a shapes per cell (default: 4000 -> 2M shapes)")
    ap.add_argument("--m4-memory-mb", type=int, default=24, help="M4a --max-memory limit in MiB (default: 24)")
    ap.add_argument("--parallel-workers", default="", help="Optional M5 worker list, e.g. 1,4,8")
    ap.add_argument("--parallel-jobs", type=int, default=32, help="Jobs per M5 worker tier (default: 32)")
    ap.add_argument("--laylark-bin", help="Path to laylark CLI binary")
    ap.add_argument("--python-bin", default=sys.executable)
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--out", type=Path, help="Optional JSON report output path")
    args = ap.parse_args(argv)

    tools = [t.strip() for t in args.tools.split(",") if t.strip()]
    if not tools:
        ap.error("--tools must specify at least one tool")
    unknown = [t for t in tools if t not in VALID_TOOLS]
    if unknown:
        ap.error(f"Unknown tool(s): {', '.join(unknown)} (valid: {', '.join(VALID_TOOLS)})")

    laylark_bin = resolve_laylark_bin(args.laylark_bin) if "laylark" in tools else None

    with tempfile.TemporaryDirectory(prefix="laylark_bench_micro_") as tmp:
        wdir = Path(tmp)
        worker_py = wdir / "micro_worker.py"
        write_micro_worker_py(worker_py)

        files = {
            "M1": wdir / "m1.lyk",
            "M2a": wdir / "m2a.lyk",
            "M2b": wdir / "m2b.lyk",
            "M2c": wdir / "m2c.lyk",
            "M3": wdir / "m3.lyk",
            "M4a": wdir / "m4a.lyk",
            "M4b": wdir / "m4b.lyk",
        }
        files["M1"].write_text(M1_LYK, encoding="utf-8", newline="\n")
        files["M2a"].write_text(make_m2a_lyk(100), encoding="utf-8", newline="\n")
        files["M2b"].write_text(make_m2b_lyk(100), encoding="utf-8", newline="\n")
        files["M2c"].write_text(make_m2c_lyk(1000), encoding="utf-8", newline="\n")
        files["M3"].write_text(make_m3_lyk(args.bool_side), encoding="utf-8", newline="\n")
        files["M4a"].write_text(make_m4a_lyk(args.m4_cells, args.m4_shapes), encoding="utf-8", newline="\n")
        files["M4b"].write_text(M4B_LYK, encoding="utf-8", newline="\n")

        report: dict = {
            "suite": "laylark_bench_micro",
            "tools": tools,
            "rounds": args.rounds,
            "versions": detect_tool_versions(laylark_bin, args.python_bin),
            "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "loadavg_start": read_loadavg(),
            "cases": {},
        }

        worker_params = {"M2a": 100, "M2b": 100, "M2c": 1000, "M3": args.bool_side}
        failures: list[str] = []

        for case_id in ("M1", "M2a", "M2b", "M2c", "M3", "M4a", "M4b"):
            bucket: dict = {}
            for tool in tools:
                out_gds = wdir / f"{case_id}_{tool}.gds"
                if tool == "laylark":
                    assert laylark_bin is not None
                    cmd: list[str | Path] = [
                        laylark_bin, "build", files[case_id], "-o", out_gds, "--no-cache", "--force",
                    ]
                    spill_d: Path | None = None
                    if case_id == "M4a":
                        spill_d = wdir / "spill_m4a"
                        if spill_d.exists():
                            shutil.rmtree(spill_d)
                        spill_d.mkdir(exist_ok=True)
                        mem_bytes = str(args.m4_memory_mb * 1024 * 1024)
                        cmd += ["--max-steps", "400000000", "--max-memory", mem_bytes, "--spill-dir", spill_d]
                    res = _bench_rounds(cmd, wdir, args.rounds, args.timeout)
                    if spill_d is not None:
                        res["residual_spill_files"] = _count_files(spill_d)
                        shutil.rmtree(spill_d, ignore_errors=True)
                    if res.get("ok") and out_gds.is_file():
                        res["gds"] = validate_gds(out_gds, structural=False)
                        out_gds.unlink()
                    bucket["laylark"] = res
                    if not res.get("ok") or not (res.get("gds") or {}).get("valid") or res.get("residual_spill_files", 0) != 0:
                        failures.append(f"{case_id}.laylark")
                    print(
                        f"  [{case_id} | laylark] ok={res.get('ok')} med={res.get('wall_ms_median')}ms "
                        f"rss={res.get('exact_rss_mb_max')}MB",
                        flush=True,
                    )
                elif tool in ("klayout", "gdstk", "gdsfactory") and case_id in worker_params:
                    cmd = [args.python_bin, worker_py, tool, case_id, str(worker_params[case_id]), out_gds]
                    res = _bench_rounds(cmd, wdir, args.rounds, args.timeout)
                    if res.get("ok") and out_gds.is_file():
                        res["gds"] = validate_gds(out_gds, structural=False)
                        out_gds.unlink()
                    bucket[tool] = res
                    if not res.get("ok") or not (res.get("gds") or {}).get("valid"):
                        failures.append(f"{case_id}.{tool}")
                    print(
                        f"  [{case_id} | {tool}] ok={res.get('ok')} med={res.get('wall_ms_median')}ms "
                        f"rss={res.get('exact_rss_mb_max')}MB",
                        flush=True,
                    )
            if bucket:
                report["cases"][case_id] = bucket

        if args.parallel_workers and laylark_bin is not None:
            tiers = [int(x.strip()) for x in args.parallel_workers.split(",") if x.strip()]
            par_out: dict = {}
            for w in tiers:
                r = _run_parallel_pool(laylark_bin, files["M1"], wdir, w, args.parallel_jobs, args.timeout)
                par_out[f"{w}T"] = r
                if not r.get("ok"):
                    failures.append(f"M5_parallel_m1.{w}T")
                print(
                    f"  [M5 | {w}T] {r['builds_per_sec']} builds/s ({r['wall_s']}s, "
                    f"succeeded={r['succeeded']}/{r['jobs']}, failed={r['failed']})",
                    flush=True,
                )
            report["cases"]["M5_parallel_m1"] = par_out

        report["ok"] = not failures
        if failures:
            report["failures"] = failures
        report["finished_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        report["loadavg_end"] = read_loadavg()

        if args.out:
            save_json_atomic(args.out, report)
            print(f"\nSaved report -> {args.out}", flush=True)

        if failures:
            print(f"micro: FAILED ({', '.join(failures)})", file=sys.stderr)
            return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
