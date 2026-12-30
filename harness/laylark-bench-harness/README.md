# `laylark-bench-harness`

Standalone Rust headless benchmark binary driving Laylark's native V2 GDSII reader and RGBA renderer (`laylark-serve`, `laylark-raster`, `laylark-record`, `laylark-gds`).

## Building

By default, `Cargo.toml` pins the public [`layout-lark/laylark`](https://github.com/layout-lark/laylark) release tag (`core-v0.2.2`):

```bash
cargo build --manifest-path harness/laylark-bench-harness/Cargo.toml --release
```

### Testing against a local Laylark checkout

To benchmark an unreleased local checkout without modifying `Cargo.toml`, pass Cargo's standard `[patch]` override on the command line or in a local `.cargo/config.toml`:

```toml
[patch."https://github.com/layout-lark/laylark.git"]
laylark-serve = { path = "/path/to/laylark/impl/crates/laylark-serve" }
laylark-raster = { path = "/path/to/laylark/impl/crates/laylark-raster" }
laylark-record = { path = "/path/to/laylark/impl/crates/laylark-record" }
laylark-view = { path = "/path/to/laylark/impl/crates/laylark-view" }
laylark-gds = { path = "/path/to/laylark/impl/crates/laylark-gds" }
```

## Subcommands

- `v2-render <gds> [--workers N] [--width W] [--height H] [--engine auto|direct|cached] [--precision 0|1|2|16|64] [--cache-dir DIR] [--warm-style] [--multi-viewport] [--hash-canvas]`
- `pixel-parity <gds> [--check-threads 1,4,8,16] [--views full,50,10,2] [--precision 1|2]`
- `race-check <gds> [--iters 15] [--workers 8] [--precision 2]`
