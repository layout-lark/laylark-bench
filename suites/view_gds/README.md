# GDSII Open, V2 RGBA Render & Determinism Suite (`view_gds`)

Measures standalone GDSII cold/warm `.llcache` opening, 1080p full-die & 8-viewport pan/zoom rendering (`p50`/`p95`), exact pixel-parity across thread counts (`1/4/8/16`) and engines (`Cached` vs. `Direct`), and multi-run race checks using `laylark-bench-harness`.

Because proprietary chip GDSII files cannot be redistributed, this suite provides:
1. **`make_synth_gds.py`**: Generates 100% synthetic, multi-hierarchy, multi-layer GDSII files locally (`tiny` ~2.7 MiB, `small` ~12 MiB, `medium` ~106 MiB, `large` ~1.0 GiB) using abstract layers `10/0`–`21/0` with zero external dependencies (uses `klayout.db` when installed, or falls back to a pure-Python GDSII writer).
2. **`run.py`**: Accepts any `--gds FILE` (synthetic or your own local layout) and outputs anonymized timing, exact Peak RSS, and pixel-parity reports.

## Usage

```bash
# 1. Build the Rust harness against Laylark Core 0.2.2
cargo build --manifest-path harness/laylark-bench-harness/Cargo.toml --release

# 2. Generate a synthetic multi-layer GDS locally
python3 -B suites/view_gds/make_synth_gds.py --scale small --out work/synth_small.gds

# 3. Run cold/warm open, 8-viewport render, pixel-parity, and race checks
#    (on Windows, append .exe to the harness binary path)
python3 -B suites/view_gds/run.py \
  --harness harness/laylark-bench-harness/target/release/laylark-bench-harness \
  --gds work/synth_small.gds \
  --threads 1,4,8 \
  --llcache --parity --race-iters 5 \
  --out results/view_synth_small.json
```
