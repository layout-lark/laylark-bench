# Laylark Benchmarks (`laylark-bench`)

Reproducible, 100% synthetic, process-neutral benchmark suites and measurement harnesses for **[Laylark 0.2](https://github.com/layout-lark/laylark)** and open-source GDSII layout toolchains (`klayout.db`, `gdstk`, `gdsfactory`).

All workloads in this repository use abstract layer numbers and self-contained synthetic generators. No proprietary PDKs, foundry rules, or private chip GDSII files are included or referenced.

---

## Suites

| Directory | Scope | Tools / Targets |
| --- | --- | --- |
| [`suites/gen_1gib/`](suites/gen_1gib/) | **>1 GiB GDSII generation** across three distinct structural stress regimes: **G1** flat keepout fill (`1.005 GiB`, `16.87M` rectangles), **G2** external macro assembly (`1.083 GiB`, `9 × 123 MiB` synthetic macros, passthrough + 64 KiB streaming re-encode + `--no-spill` guard), and **G3** 100%-unique zero-reuse parametric PCell hierarchy (`1.308 GiB`, `149,651` unique cells, `21.75M` shapes). Includes byte-for-byte determinism (`C2`) MD5 checks across memory budgets. | `laylark`, `klayout.db` (default & `start_changes()`), `gdstk`, `gdsfactory` |
| [`suites/micro/`](suites/micro/) | **Core evaluation microbenchmarks**: exact fractional coordinates (`M1`), 10K explicit `SREF` (`M2a`), 30K flat rectangles (`M2b`), 1M `AREF` (`M2c`), grid boolean subtraction (`M3`), 1M-shape bounded-memory spill & `@cell` memoization (`M4`), and multi-process parallel throughput (`M5`). | `laylark`, `klayout.db`, `gdstk`, `gdsfactory` |
| [`suites/view_gds/`](suites/view_gds/) & [`harness/laylark-bench-harness/`](harness/laylark-bench-harness/) | **Large GDSII open, V2 RGBA rendering & determinism suite**: cold/warm `.llcache` open, 1080p full-view & 8-viewport pan/zoom latency (`p50`/`p95`) across explicit precision tiers (`--precision 1` Fine `<=1 px` fill and `--precision 254` HD UI default `<=8 px` fill), exact pixel-parity verification across `1/4/8/16` threads and `Cached` vs. `Direct` engines, and multi-run race checks. Includes a synthetic multi-scale GDS generator (`make_synth_gds.py`) and accepts any user-supplied `--gds FILE`. | `laylark-bench-harness` (Rust, builds against `layout-lark/laylark`) |

---

## Methodology & Measurement Discipline

1. **Independent process isolation**: Every timed run executes in a fresh subprocess so allocator state, caches, and page tables never bleed between runs.
2. **Exact peak memory (`exact_rss_mb`)**:
   - On Linux, commands are wrapped with `/usr/bin/time -v` (`Maximum resident set size`, exact kernel `ru_maxrss` independent of the Python driver).
   - On macOS, commands are wrapped with `/usr/bin/time -l` (`maximum resident set size`).
   - On Windows (or when `/usr/bin/time` is unavailable), the runner still measures exact wall-clock latency cleanly and reports `exact_rss_mb: null` unless polled externally.
3. **Output integrity & cleanup**: Every generated GDSII output is checked for valid `HEADER` / `ENDLIB` framing, byte size, MD5 digest, and (when `klayout.db` is installed) full cell/layer/shape counts and G3 zero-reuse (`max_parent_refs <= 1`). Large generated `.gds` files and temporary spill directories are cleaned up immediately after verification by default (`--keep-outputs` preserves them).
4. **Fairness notes**:
   - All tools construct equivalent cell hierarchies, coordinates, and shape counts across G1, G2, G3, and the cross-tool microbenchmarks (`M2a`–`M3`).
   - For G3, both default `klayout.db` (calling `cell.bbox()` dynamically after each placement, matching Laylark's dynamic `.bbox()` calls) and an explicitly tuned `klayout_tuned` variant (`layout.start_changes()` with analytical bounding-box tracking) are provided so both idiomatic and manually tuned behaviors can be measured transparently.
   - Note: JSON reports from failed runs include raw `error_tail` excerpts for local debugging; review or run `scripts/audit_repo.py` before sharing failed-run reports publicly.

---

## Quickstart

### 1. Install `laylark` CLI (and optional Python comparison packages)

Download a prebuilt `laylark` binary from [Laylark Releases](https://github.com/layout-lark/laylark/releases) (or build from source), ensure `laylark` is on `PATH` (or pass `--laylark-bin /path/to/laylark`).

Optionally install open-source Python comparison tools in a virtual environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Run smoke benchmarks (finishes in seconds)

```bash
# >1 GiB generation suite at smoke scale (~10-12 MiB per workload)
python3 -B suites/gen_1gib/run.py --suite all --scale smoke --tools laylark

# Include open-source comparison tools (when installed)
python3 -B suites/gen_1gib/run.py --suite all --scale smoke --tools laylark,klayout,gdstk,gdsfactory

# Microbenchmarks (M1-M4)
python3 -B suites/micro/run.py --tools laylark --rounds 3
```

### 3. Run full `>1 GiB` generation benchmarks

```bash
# Full G1 (1.005 GiB), G2 (1.083 GiB), and G3 (1.308 GiB) with C2 MD5 checks
python3 -B suites/gen_1gib/run.py --suite all --scale full --tools laylark --check-c2 --out results/gen_1gib_laylark.json

# Compare against KLayout (default + start_changes), gdstk, and gdsfactory
python3 -B suites/gen_1gib/run.py --suite all --scale full --tools laylark,klayout,klayout_tuned,gdstk,gdsfactory --out results/gen_1gib_full.json
```

### 4. Build and run the GDSII viewing & V2 rendering harness

```bash
cargo build --manifest-path harness/laylark-bench-harness/Cargo.toml --release

# Generate a 100% synthetic GDS and run open + 8-viewport render + pixel-parity checks
# (--precision 1 = Viewer Fine <=1px fill; --precision 254 = Viewer HD default <=8px fill)
python3 -B suites/view_gds/make_synth_gds.py --scale small --out work/synth_small.gds
python3 -B suites/view_gds/run.py --harness harness/laylark-bench-harness/target/release/laylark-bench-harness --gds work/synth_small.gds --precision 1 --threads 1,4,8 --parity
```

### 5. Self-test & repository hygiene audit

```bash
python3 -B scripts/audit_repo.py
python3 -B -m unittest discover -s tests -p "test_*.py" -v
```

---

## License

MIT — see [`LICENSE`](LICENSE).
