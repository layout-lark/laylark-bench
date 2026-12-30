# Core Evaluation Microbenchmarks (`M1`–`M5`)

Process-neutral, 100% synthetic microbenchmarks using abstract layers (`1/0`–`7/0`) to measure specific core behaviors:

| Case | Scope | Description |
| --- | --- | --- |
| **M1** | Laylark | 4-finger MOS inverter with fractional micron coordinates and `region().bbox().grow()` |
| **M2a** | All tools | 10,000 explicit `SREF` placements (`100 × 100` unit capacitor array) |
| **M2b** | All tools | 30,000 flat rectangles (`100 × 100 × 3` layers) |
| **M2c** | All tools | 1,000,000-instance `AREF` array (`1000 × 1000`) |
| **M3** | All tools | Grid boolean hole subtraction (`region(A) - region(B)`, default `15 × 15`; `--bool-side 40` for `1,600` holes) |
| **M4a** | Laylark | Bounded-memory streaming spill benchmark (spills cleanly under tight `--max-memory` while `--no-spill` aborts) |
| **M4b** | Laylark | Repeated `@cell` memoization (`500` placements across `10` distinct parameter tuples) |
| **M5** | Laylark | Optional multi-process parallel throughput pool (`--parallel-workers 1,4,8`) |

## Usage

```bash
python3 -B suites/micro/run.py --tools laylark --rounds 3 --out results/micro_laylark.json
python3 -B suites/micro/run.py --tools laylark,klayout,gdstk,gdsfactory --rounds 5 --parallel-workers 1,4,8 --out results/micro_all.json
```
