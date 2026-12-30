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
#    Fine tier (<=1 px filled, zero hiding):
python3 -B suites/view_gds/run.py \
  --harness harness/laylark-bench-harness/target/release/laylark-bench-harness \
  --gds work/synth_small.gds \
  --precision 1 \
  --threads 1,4,8 \
  --llcache --parity --race-iters 5 \
  --out results/view_synth_small_fine.json

#    HD tier (Viewer UI default, <=8 px filled, zero hiding):
python3 -B suites/view_gds/run.py \
  --harness harness/laylark-bench-harness/target/release/laylark-bench-harness \
  --gds work/synth_small.gds \
  --precision 254 \
  --threads 1,4,8 \
  --llcache --parity \
  --out results/view_synth_small_hd.json
```

## Rendering Precision Tiers

Always record the exact rendering precision alongside timing and memory numbers:

| Tier | `--precision` | Visual Semantics | Cross-Tool Alignment |
| --- | --- | --- | --- |
| **Fine** (Viewer UI "Fine") | `1` | Folds cells/arrays `<= 1` physical px into per-layer filled color; zero shape hiding. | Aligns with `Calibre DESIGNrev` Fine (`minPixels=0, refDetailSize=1`) and `KLayout` default (`drop-small-cells=false`, `0 px` full detail, `drawing-workers=16`). |
| **HD** (Viewer UI default) | `254` | Folds cells/arrays `<= 8` logical px into per-layer filled color; zero shape hiding; enables `4×4` subpixel-phase cell stamps for faster pan/zoom. | Compares against `Calibre DESIGNrev` default Normal (`minPixels=2, refDetailSize=10`) and `KLayout` (`drop-small-cells=false` default, or `drop-small-cells=true, value=8`, which hides small cells to background). |
| **CLI Exact** | `0` | Disables all cell folding and cell stamps (offline static CLI export default; not exposed in interactive Viewer UI). | Pure zero-folding lower bound for exact offline export regression checks. |
