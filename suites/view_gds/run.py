#!/usr/bin/env python3
"""Generic GDSII open, V2 RGBA render, pixel-parity, and race-check runner."""
from __future__ import annotations

import argparse
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from common.runner import read_loadavg, run_timed_cmd, save_json_atomic


def _dir_size_bytes(path: Path) -> int:
    total = 0
    if path.exists():
        for root, _, files in os.walk(path):
            for name in files:
                try:
                    total += (Path(root) / name).stat().st_size
                except OSError:
                    pass
    return total


def _warm_page_cache(gds_path: Path) -> float:
    t0 = time.perf_counter()
    with gds_path.open("rb") as f:
        while f.read(16 * 1024 * 1024):
            pass
    return round((time.perf_counter() - t0) * 1000.0, 1)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Benchmark GDSII open & V2 rendering on any input GDSII file.")
    ap.add_argument("--harness", type=Path, required=True, help="Path to built laylark-bench-harness binary")
    ap.add_argument("--gds", type=Path, required=True, help="Input .gds file (synthetic or user-supplied)")
    ap.add_argument("--label", default="custom", help="Anonymized dataset label stored in JSON output")
    ap.add_argument("--threads", default="1,4,8", help="Comma-separated worker counts (default: 1,4,8)")
    ap.add_argument("--width", type=int, default=1920)
    ap.add_argument("--height", type=int, default=1080)
    ap.add_argument(
        "--precision",
        type=int,
        default=1,
        choices=(0, 1, 2, 16, 64, 254),
        help="Rendering precision: 1=Fine (<=1px fill, default), 254=HD (UI default <=8px fill), 0=Exact (no fold), 16=Light, 64=Minimal",
    )
    ap.add_argument("--memory-mb", type=int, default=4096)
    ap.add_argument("--direct-threads", default="4,8", help="Comma-separated Direct(p=1) thread counts (empty to skip)")
    ap.add_argument("--llcache", action="store_true", help="Also benchmark cold-write and warm-hit .llcache v5")
    ap.add_argument("--parity", action="store_true", help="Run Cached vs Direct & multi-thread pixel-parity matrix")
    ap.add_argument("--race-iters", type=int, default=0, help="Run N-iteration multi-thread race check if > 0")
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--out", type=Path, help="Optional JSON report path")
    args = ap.parse_args(argv)

    harness = args.harness.resolve()
    gds_path = args.gds.resolve()
    if not harness.is_file():
        raise FileNotFoundError(f"Harness binary not found: {harness}")
    if not gds_path.is_file():
        raise FileNotFoundError(f"GDS file not found: {gds_path}")

    threads = [int(x.strip()) for x in args.threads.split(",") if x.strip()]
    direct_threads = [int(x.strip()) for x in args.direct_threads.split(",") if x.strip()]
    size_bytes = gds_path.stat().st_size

    warm_ms = _warm_page_cache(gds_path)
    report: dict = {
        "suite": "laylark_bench_view_gds",
        "label": args.label,
        "precision_px": args.precision,
        "size_bytes": size_bytes,
        "size_mib": round(size_bytes / (1024 * 1024), 2),
        "page_cache_warm_ms": warm_ms,
        "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "loadavg_start": read_loadavg(),
        "v2_cold_auto": {},
        "v2_cold_direct_p1": {},
    }

    for w in threads:
        r = run_timed_cmd(
            [
                harness, "v2-render", gds_path,
                "--workers", str(w), "--width", str(args.width), "--height", str(args.height),
                "--engine", "auto", "--precision", str(args.precision),
                "--memory-mb", str(args.memory_mb), "--read-policy", "compat",
                "--warm-style", "--multi-viewport",
            ],
            timeout_s=args.timeout,
        )
        report["v2_cold_auto"][f"{w}T"] = r
        b = r.get("bench") or {}
        vp = b.get("multi_viewport") or {}
        print(
            f"  [Auto p={args.precision} {w}T] ok={r['ok']} open={b.get('open_ms')}ms "
            f"render={b.get('render_ms')}ms warm_style={b.get('warm_style_ms')}ms "
            f"p50={vp.get('p50_ms')}ms deg={b.get('degraded_layers')} rss={r.get('exact_rss_mb')}MB",
            flush=True,
        )

    for w in direct_threads:
        r = run_timed_cmd(
            [
                harness, "v2-render", gds_path,
                "--workers", str(w), "--width", str(args.width), "--height", str(args.height),
                "--engine", "direct", "--precision", "1",
                "--memory-mb", str(args.memory_mb), "--read-policy", "compat",
                "--multi-viewport",
            ],
            timeout_s=args.timeout,
        )
        report["v2_cold_direct_p1"][f"{w}T"] = r
        b = r.get("bench") or {}
        vp = b.get("multi_viewport") or {}
        print(
            f"  [Direct p=1 {w}T] ok={r['ok']} open={b.get('open_ms')}ms "
            f"render={b.get('render_ms')}ms p50={vp.get('p50_ms')}ms "
            f"deg={b.get('degraded_layers')} rss={r.get('exact_rss_mb')}MB",
            flush=True,
        )

    if args.llcache:
        with tempfile.TemporaryDirectory(prefix="laylark_bench_llcache_") as ctmp:
            cache_dir = Path(ctmp) / "cache"
            cache_dir.mkdir(parents=True, exist_ok=True)
            w_cold = threads[0] if threads else 4
            r_wr = run_timed_cmd(
                [
                    harness, "v2-render", gds_path,
                    "--workers", str(w_cold), "--width", str(args.width), "--height", str(args.height),
                    "--engine", "auto", "--precision", str(args.precision),
                    "--memory-mb", str(args.memory_mb), "--read-policy", "compat",
                    "--cache-dir", cache_dir, "--wait-cache-after-open",
                ],
                timeout_s=args.timeout,
            )
            r_wr["cache_dir_bytes"] = _dir_size_bytes(cache_dir)
            r_hit = run_timed_cmd(
                [
                    harness, "v2-render", gds_path,
                    "--workers", str(w_cold), "--width", str(args.width), "--height", str(args.height),
                    "--engine", "auto", "--precision", str(args.precision),
                    "--memory-mb", str(args.memory_mb), "--read-policy", "compat",
                    "--cache-dir", cache_dir,
                ],
                timeout_s=args.timeout,
            )
            report["llcache"] = {"cold_write": r_wr, "warm_hit": r_hit}
            shutil.rmtree(cache_dir, ignore_errors=True)
            bw = r_wr.get("bench") or {}
            bh = r_hit.get("bench") or {}
            print(
                f"  [llcache] cold_open={bw.get('open_ms')}ms bg_write={bw.get('bg_cache_write_wait_ms')}ms "
                f"warm_hit={bh.get('cache_hit')} warm_open={bh.get('open_ms')}ms",
                flush=True,
            )

    if args.parity:
        t_str = ",".join(str(t) for t in threads)
        r_par = run_timed_cmd(
            [
                harness, "pixel-parity", gds_path,
                "--check-threads", t_str, "--views", "full,50,10,2",
                "--width", str(args.width), "--height", str(args.height),
                "--precision", str(args.precision), "--memory-mb", str(args.memory_mb),
            ],
            timeout_s=args.timeout,
        )
        report["pixel_parity"] = r_par
        bp = r_par.get("bench") or {}
        print(
            f"  [pixel-parity p={args.precision}] ok={r_par['ok']} "
            f"all_exact={bp.get('all_exact_match')} degraded={bp.get('total_degraded')}",
            flush=True,
        )

    if args.race_iters > 0:
        w_race = max(threads) if threads else 8
        r_race = run_timed_cmd(
            [
                harness, "race-check", gds_path,
                "--iters", str(args.race_iters), "--workers", str(w_race),
                "--precision", str(args.precision), "--memory-mb", str(args.memory_mb),
            ],
            timeout_s=args.timeout,
        )
        report["race_check"] = r_race
        br = r_race.get("bench") or {}
        print(
            f"  [race-check {args.race_iters}x {w_race}T] ok={r_race['ok']} "
            f"pass={br.get('gate_pass')} diff_hits={br.get('diff_hits')}/{args.race_iters}",
            flush=True,
        )

    failures: list[str] = []
    for k, r in report["v2_cold_auto"].items():
        if not r.get("ok") or (r.get("bench") or {}).get("degraded_layers", 0) != 0:
            failures.append(f"v2_cold_auto.{k}")
    for k, r in report["v2_cold_direct_p1"].items():
        if not r.get("ok") or (r.get("bench") or {}).get("degraded_layers", 0) != 0:
            failures.append(f"v2_cold_direct_p1.{k}")
    if "llcache" in report:
        rw = report["llcache"]["cold_write"]
        rh = report["llcache"]["warm_hit"]
        if not rw.get("ok") or not rh.get("ok") or not (rh.get("bench") or {}).get("cache_hit"):
            failures.append("llcache")
    if "pixel_parity" in report:
        rp = report["pixel_parity"]
        bp = rp.get("bench") or {}
        if not rp.get("ok") or not bp.get("all_exact_match") or bp.get("total_degraded", 0) != 0:
            failures.append("pixel_parity")
    if "race_check" in report:
        rr = report["race_check"]
        br = rr.get("bench") or {}
        if not rr.get("ok") or not br.get("gate_pass") or br.get("total_degraded", 0) != 0:
            failures.append("race_check")

    report["ok"] = not failures
    if failures:
        report["failures"] = failures
    report["finished_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    report["loadavg_end"] = read_loadavg()

    if args.out:
        save_json_atomic(args.out, report)
        print(f"\nSaved report -> {args.out}", flush=True)

    if failures:
        print(f"view_gds: FAILED ({', '.join(failures)})", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
