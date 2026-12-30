# >1 GiB GDSII Generation Benchmark Suite (`G1` / `G2` / `G3`)

Three 100% synthetic, process-neutral workloads exercising distinct bottlenecks in chip-scale GDSII generation:

| Workload | Structural Regime | Full Scale Parameters | Full GDS Output |
| --- | --- | --- | --- |
| **G1** | Flat keepout dummy fill across 8 abstract metal layers (`10/0`–`17/0`), ~5% keepout skip | `nx=1490, ny=1490` (`16,868,352` rectangles) | `~1.005 GiB` |
| **G2** | Top-level external macro assembly (`gds_file(...)`) with 4 concentric seal rings, VDD/VSS power rings & trunks, and 160 perimeter pads; includes passthrough, 64 KiB streaming re-encode (`prefix` + layer remap `10..15 -> 40..45`), and `--no-spill` guard | `count=9` synthetic macros (`tiles_side=580`, `~123.2 MiB` each, `46` cells / `18.17M` shapes) | `~1.083 GiB` |
| **G3** | 100% unique zero-reuse parametric PCell hierarchy (2-level `BANK` → `STAGE` → `MOS`/`PASSIVE` leaves on abstract layers `1/0`–`8/0`), dynamic `.bbox()` relative placement and `.pins[...]` routing | `n_banks=3650` (`149,651` unique cells, `21,745,400` shapes, verified `max_parent_refs <= 1`) | `~1.308 GiB` |

## Usage

```bash
# Fast smoke run (~10-12 MiB per workload)
python3 -B suites/gen_1gib/run.py --suite all --scale smoke --tools laylark

# Full >1 GiB run for Laylark with C2 byte-for-byte MD5 parity across memory budgets
python3 -B suites/gen_1gib/run.py --suite all --scale full --tools laylark --check-c2 --out results/gen_1gib_laylark.json

# Full cross-tool comparison (requires optional packages from requirements.txt)
python3 -B suites/gen_1gib/run.py --suite all --scale full --tools laylark,klayout,klayout_tuned,gdstk,gdsfactory --out results/gen_1gib_all.json
```

Scale presets:
- `smoke`: G1 `nx=148`, G2 `4 × ~3 MiB` (`tiles_side=90`), G3 `n_banks=32` (`1,313` unique cells)
- `100m`: G1 `nx=468`, G2 `1 × ~123 MiB` (`tiles_side=580`), G3 `n_banks=360` (`14,761` unique cells)
- `full`: G1 `nx=1490`, G2 `9 × ~123 MiB` (`tiles_side=580`), G3 `n_banks=3650` (`149,651` unique cells)
