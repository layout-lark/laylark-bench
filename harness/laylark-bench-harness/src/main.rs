#[cfg(all(target_os = "linux", not(target_arch = "wasm32")))]
#[global_allocator]
static GLOBAL: mimalloc::MiMalloc = mimalloc::MiMalloc;

use std::{
    env,
    hint::black_box,
    io,
    path::PathBuf,
    sync::{
        Arc, Mutex,
        atomic::{AtomicBool, AtomicU64, Ordering},
    },
    time::Instant,
};

use laylark_gds::ReadPolicy;
use laylark_raster::Budget;
use laylark_record::{Bounds, Layer, graph::Extent};
use laylark_serve::{
    EngineMode, Fill, GdsCacheConfig, GdsDesign, GdsOptions, ObjectFilter, OpenProgress,
    OpenStage, PreparedGds, Ratio, ResolvedPass, RgbaCacheStats, RgbaEngines, RgbaRenderRequest,
    RgbaStage, Scene, StyleSnapshot, wait_pending_gds_cache_writes,
};
use laylark_view::budget::Usage;

fn usage_and_exit() -> ! {
    eprintln!("Usage:");
    eprintln!("  laylark-bench-harness v2-render <gds> [--workers N] [--width W] [--height H] [--bbox x0,y0,x1,y1] [--engine auto|direct|cached] [--precision 0|1|2|16|64|254] [--memory-mb M] [--page-cache-mb M] [--cache-dir DIR] [--wait-cache-after-open] [--read-policy compat|strict] [--warm-style] [--multi-viewport] [--hash-canvas]");
    eprintln!("  laylark-bench-harness pixel-parity <gds> [--check-threads 1,4,8,16] [--views full,50,10,2] [--width W] [--height H] [--precision 1|2|254] [--memory-mb M]");
    eprintln!("  laylark-bench-harness race-check <gds> [--iters 15] [--workers 8] [--precision 1|2|254] [--memory-mb M]");
    std::process::exit(2);
}

fn palette_color(idx: usize) -> [u8; 3] {
    const PALETTE: [[u8; 3]; 16] = [
        [230, 85, 85],
        [75, 165, 240],
        [80, 200, 120],
        [240, 185, 65],
        [185, 115, 235],
        [70, 205, 205],
        [245, 130, 70],
        [235, 100, 175],
        [145, 205, 70],
        [120, 140, 245],
        [210, 160, 110],
        [100, 185, 165],
        [220, 115, 125],
        [165, 185, 235],
        [195, 195, 90],
        [195, 135, 195],
    ];
    PALETTE[idx % PALETTE.len()]
}

fn make_fill(c: [u8; 3], a: f64) -> Fill {
    Fill::new(c, a.to_bits(), |src, dst| {
        (a * f64::from(src) + (1.0 - a) * f64::from(dst)).round() as u8
    })
}

fn parse_dbu_um(evidence_json: &str) -> f64 {
    if let Some(pos) = evidence_json.find("\"effective_dbu_um\"") {
        let tail = &evidence_json[pos..];
        let extract = |key: &str| -> Option<f64> {
            let k = format!("\"{key}\":\"");
            let p = tail.find(&k)? + k.len();
            let end = tail[p..].find('"')?;
            tail[p..p + end].parse::<f64>().ok()
        };
        if let (Some(n), Some(d)) = (extract("num"), extract("den")) {
            if d > 0.0 && n > 0.0 {
                return n / d;
            }
        }
    }
    0.001
}

fn format_cache_stats(s: &RgbaCacheStats) -> String {
    let total = s.hits + s.misses;
    let hit_pct = if total > 0 {
        (s.hits as f64) * 100.0 / (total as f64)
    } else {
        0.0
    };
    format!(
        r#"{{"capacity":{},"entries_bytes":{},"chunks_bytes":{},"refs_bytes":{},"mask_bytes":{},"hits":{},"misses":{},"rebuilds":{},"hit_rate_pct":{hit_pct:.2}}}"#,
        s.capacity, s.entries_bytes, s.chunks_bytes, s.refs_bytes, s.mask_bytes, s.hits, s.misses, s.rebuilds
    )
}

fn make_request_for_box(
    target_dbu: [i64; 4],
    width: u32,
    height: u32,
    precision_px: u8,
    engine_mode: EngineMode,
    passes: Vec<ResolvedPass>,
    token: u64,
    style_revision: u64,
) -> RgbaRenderRequest {
    let dx = (target_dbu[2] - target_dbu[0]).max(1);
    let dy = (target_dbu[3] - target_dbu[1]).max(1);
    let (num, den) = if i128::from(width) * i128::from(dy) <= i128::from(height) * i128::from(dx) {
        (dx, width)
    } else {
        (dy, height)
    };
    let anchor_dbu = [target_dbu[0] + dx / 2, target_dbu[1] + dy / 2];
    let hw = (width / 2) as i32;
    let hh = (height / 2) as i32;
    let rect_rel_px = [-hw, -hh, (width as i32) - hw, (height as i32) - hh];
    RgbaRenderRequest {
        root: None,
        max_depth: None,
        generation: "1".to_string(),
        token,
        attempt: 1,
        dbu_per_px: Ratio { num, den },
        anchor_dbu,
        anchor_world_px: [0, 0],
        rect_rel_px,
        ks: 1,
        precision_px,
        stage: RgbaStage::Center,
        engine_mode,
        exact_strict: false,
        viewport_override: None,
        object_filter: ObjectFilter::default(),
        style: StyleSnapshot {
            style_revision,
            background: [15, 17, 21],
            transparent_bg: false,
            passes,
            draw_text_origins: false,
            suppress_vertices: false,
            cell_frames: None,
        },
    }
}

fn render_to_canvas(
    design: &mut GdsDesign<'_>,
    engines: &RgbaEngines,
    req: &RgbaRenderRequest,
    memory_bytes: u64,
    workers: usize,
    width: u32,
    height: u32,
) -> io::Result<(laylark_serve::RgbaStreamSummary, Vec<u8>, f64)> {
    let cancel = AtomicBool::new(false);
    let canvas: Mutex<Vec<u8>> = Mutex::new(vec![0u8; (width as usize) * (height as usize) * 4]);
    let [rx0, ry0, _, _] = req.rect_rel_px;
    let t0 = Instant::now();
    let summary = design.render_rgba(engines, req, memory_bytes, workers, &cancel, &|patch| {
        if patch.complete && !patch.rgba.is_empty() {
            let [px0, py0, px1, py1] = patch.rect_rel_px;
            let pw = (px1 - px0) as usize;
            let ph = (py1 - py0) as usize;
            let ox = (px0 - rx0) as usize;
            let oy = (py0 - ry0) as usize;
            let mut dst = canvas.lock().unwrap();
            for row in 0..ph {
                let dst_y = oy + row;
                if dst_y >= height as usize {
                    continue;
                }
                let src_row = &patch.rgba[row * pw..(row + 1) * pw];
                let base = (dst_y * (width as usize) + ox) * 4;
                for (col, px) in src_row.iter().enumerate() {
                    let off = base + col * 4;
                    dst[off..off + 4].copy_from_slice(px);
                }
            }
        }
    })?;
    let ms = t0.elapsed().as_secs_f64() * 1000.0;
    Ok((summary, canvas.into_inner().unwrap(), ms))
}

fn diff_canvases(a: &[u8], b: &[u8]) -> (u64, u8) {
    let mut diff_px: u64 = 0;
    let mut max_ch_diff: u8 = 0;
    for (pa, pb) in a.chunks_exact(4).zip(b.chunks_exact(4)) {
        if pa != pb {
            diff_px += 1;
            for k in 0..4 {
                let d = pa[k].abs_diff(pb[k]);
                if d > max_ch_diff {
                    max_ch_diff = d;
                }
            }
        }
    }
    (diff_px, max_ch_diff)
}

fn extract_layers_bounds(design: &GdsDesign<'_>) -> (Vec<Layer>, usize, Bounds) {
    let phys = design.physical_scene();
    let graph = phys.graph();
    let layers: Vec<Layer> = graph.layers().to_vec();
    let cells_count = graph.node_count().saturating_sub(1);
    let mut union_b: Option<Bounds> = None;
    for &r in graph.roots() {
        if let Some(node) = graph.node(r) {
            if let Extent::Known(b) = node.extent {
                union_b = Some(match union_b {
                    None => b,
                    Some(prev) => Bounds {
                        min: [prev.min[0].min(b.min[0]), prev.min[1].min(b.min[1])],
                        max: [prev.max[0].max(b.max[0]), prev.max[1].max(b.max[1])],
                    },
                });
            }
        }
    }
    (
        layers,
        cells_count,
        union_b.unwrap_or(Bounds {
            min: [0, 0],
            max: [1000, 1000],
        }),
    )
}

fn build_passes(layers: &[Layer]) -> Vec<ResolvedPass> {
    layers
        .iter()
        .enumerate()
        .map(|(idx, &layer)| {
            let c = palette_color(idx);
            ResolvedPass {
                layers: vec![layer],
                fill: Some(make_fill(c, 0.5)),
                frame: Some(c),
                cross: None,
                text: None,
                pattern: Vec::new(),
                dash: Vec::new(),
                dash_scale: false,
                width: 1,
            }
        })
        .collect()
}

fn next_arg<'a>(args: &'a [String], i: &mut usize, flag: &str) -> &'a str {
    *i += 1;
    if *i >= args.len() {
        eprintln!("Missing value for {flag}");
        usage_and_exit();
    }
    &args[*i]
}

fn run_v2_render(args: &[String]) -> io::Result<()> {
    if args.is_empty() {
        usage_and_exit();
    }
    let gds_path = PathBuf::from(&args[0]);
    let mut workers: usize = 4;
    let mut width: u32 = 1920;
    let mut height: u32 = 1080;
    let mut bbox_um: Option<[f64; 4]> = None;
    let mut engine_mode = EngineMode::Auto;
    let mut precision_px: u8 = 2;
    let mut memory_mb: u64 = 4096;
    let mut page_cache_mb: Option<u64> = None;
    let mut cache_dir: Option<PathBuf> = None;
    let mut wait_cache_after_open = false;
    let mut read_policy = ReadPolicy::TapeoutCompat;
    let mut warm_style = false;
    let mut multi_viewport = false;
    let mut hash_canvas = false;

    let mut i = 1;
    while i < args.len() {
        match args[i].as_str() {
            "--workers" => workers = next_arg(args, &mut i, "--workers").parse().expect("workers"),
            "--width" => width = next_arg(args, &mut i, "--width").parse().expect("width"),
            "--height" => height = next_arg(args, &mut i, "--height").parse().expect("height"),
            "--bbox" => {
                let raw = next_arg(args, &mut i, "--bbox");
                let parts: Vec<f64> = raw
                    .split(',')
                    .map(|s| s.parse::<f64>().expect("bbox"))
                    .collect();
                assert_eq!(parts.len(), 4);
                bbox_um = Some([parts[0], parts[1], parts[2], parts[3]]);
            }
            "--engine" => {
                engine_mode = match next_arg(args, &mut i, "--engine") {
                    "auto" => EngineMode::Auto,
                    "direct" => EngineMode::Direct,
                    "cached" => EngineMode::Cached,
                    other => {
                        eprintln!("Unknown engine: {other}");
                        usage_and_exit();
                    }
                };
            }
            "--precision" => precision_px = next_arg(args, &mut i, "--precision").parse().expect("precision"),
            "--memory-mb" => memory_mb = next_arg(args, &mut i, "--memory-mb").parse().expect("memory-mb"),
            "--page-cache-mb" => page_cache_mb = Some(next_arg(args, &mut i, "--page-cache-mb").parse().expect("page-cache-mb")),
            "--cache-dir" => cache_dir = Some(PathBuf::from(next_arg(args, &mut i, "--cache-dir"))),
            "--wait-cache-after-open" => wait_cache_after_open = true,
            "--read-policy" => {
                read_policy = match next_arg(args, &mut i, "--read-policy") {
                    "compat" => ReadPolicy::TapeoutCompat,
                    "strict" => ReadPolicy::Strict,
                    other => {
                        eprintln!("Unknown read-policy: {other}");
                        usage_and_exit();
                    }
                };
            }
            "--warm-style" => warm_style = true,
            "--multi-viewport" => multi_viewport = true,
            "--hash-canvas" => hash_canvas = true,
            other => {
                eprintln!("Unknown argument: {other}");
                usage_and_exit();
            }
        }
        i += 1;
    }

    let has_cache_dir = cache_dir.is_some();
    let memory_bytes = memory_mb << 20;
    let t_start = Instant::now();
    let stage_times: Arc<Mutex<Vec<(String, f64, bool)>>> = Arc::new(Mutex::new(Vec::new()));
    let stage_times_cb = stage_times.clone();
    let t_open0 = Instant::now();
    let options = GdsOptions {
        workers: Some(workers),
        page_cache_bytes: page_cache_mb.map(|mb| mb << 20),
        cache: cache_dir.map(|dir| GdsCacheConfig {
            dir,
            max_bytes: 8u64 << 30,
        }),
        read_policy,
        cancel: None,
        progress: Some(Arc::new(move |p: OpenProgress| {
            let ms = t_open0.elapsed().as_secs_f64() * 1000.0;
            let name = match p.stage {
                OpenStage::CheckingCache => "CheckingCache",
                OpenStage::Digesting => "Digesting",
                OpenStage::Indexing => "Indexing",
                OpenStage::Scanning => "Scanning",
                OpenStage::BuildingGraph => "BuildingGraph",
                OpenStage::WritingCache => "WritingCache",
                OpenStage::Ready => "Ready",
            };
            let mut g = stage_times_cb.lock().unwrap();
            if g.last().map(|(n, _, _)| n.as_str()) != Some(name) {
                g.push((name.to_string(), ms, p.cache_hit));
            }
        })),
    };

    let prepared = PreparedGds::prepare(gds_path, options, memory_bytes)?;
    let open_ms = t_open0.elapsed().as_secs_f64() * 1000.0;

    let mut bg_cache_write_wait_ms: Option<f64> = None;
    if wait_cache_after_open {
        let tw = Instant::now();
        prepared.wait_cache_write();
        wait_pending_gds_cache_writes();
        bg_cache_write_wait_ms = Some(tw.elapsed().as_secs_f64() * 1000.0);
    }

    let budget = Budget::new(
        Usage {
            limit: memory_bytes,
            ..Default::default()
        },
        None,
    )
    .map_err(|e| io::Error::other(format!("{e:?}")))?;
    let mut design = GdsDesign::from_prepared(&budget, prepared)?;

    let evidence_str = match design.request("/evidence", b"") {
        Ok(laylark_serve::Response::Json(s)) => s,
        _ => String::new(),
    };
    let dbu_um = parse_dbu_um(&evidence_str);
    let (_, page_limit) = design.page_cache_usage();
    let (layers, cells_count, root_bounds) = extract_layers_bounds(&design);

    let target_dbu = match bbox_um {
        Some([x0, y0, x1, y1]) => [
            (x0 / dbu_um).round() as i64,
            (y0 / dbu_um).round() as i64,
            (x1 / dbu_um).round() as i64,
            (y1 / dbu_um).round() as i64,
        ],
        None => [
            root_bounds.min[0],
            root_bounds.min[1],
            root_bounds.max[0],
            root_bounds.max[1],
        ],
    };

    let passes = build_passes(&layers);
    let req = make_request_for_box(
        target_dbu,
        width,
        height,
        precision_px,
        engine_mode,
        passes.clone(),
        1,
        1,
    );

    let engines = RgbaEngines::default();
    let cancel = AtomicBool::new(false);
    let bands_published = AtomicU64::new(0);
    let pixels_published = AtomicU64::new(0);

    let (summary, render_ms, full_hash_hex) = if hash_canvas {
        let (s, buf, ms) =
            render_to_canvas(&mut design, &engines, &req, memory_bytes, workers, width, height)?;
        bands_published.store(1, Ordering::Relaxed);
        pixels_published.store(u64::from(width) * u64::from(height), Ordering::Relaxed);
        let h = blake3::hash(&buf).to_hex().to_string();
        (s, ms, Some(h))
    } else {
        let t_r0 = Instant::now();
        let s = design.render_rgba(&engines, &req, memory_bytes, workers, &cancel, &|patch| {
            if !patch.rgba.is_empty() {
                bands_published.fetch_add(1, Ordering::Relaxed);
                pixels_published.fetch_add(patch.rgba.len() as u64, Ordering::Relaxed);
                black_box(patch.rgba[0]);
            }
        })?;
        let ms = t_r0.elapsed().as_secs_f64() * 1000.0;
        (s, ms, None)
    };
    let full_cache_stats = engines.cache_stats();

    let mut warm_style_ms: Option<f64> = None;
    let mut warm_engine: Option<&'static str> = None;
    if warm_style {
        let mut req2 = req;
        req2.token = 2;
        req2.style.style_revision = 2;
        for (idx, p) in req2.style.passes.iter_mut().enumerate() {
            let c = palette_color(idx + 3);
            p.fill = Some(make_fill(c, 0.45));
            p.frame = Some(c);
        }
        let t_w0 = Instant::now();
        let sum2 = design.render_rgba(&engines, &req2, memory_bytes, workers, &cancel, &|patch| {
            if !patch.rgba.is_empty() {
                black_box(patch.rgba[0]);
            }
        })?;
        warm_style_ms = Some(t_w0.elapsed().as_secs_f64() * 1000.0);
        warm_engine = Some(sum2.active_engine);
    }

    let mut viewports_json = String::new();
    if multi_viewport {
        let bx0 = root_bounds.min[0] as f64;
        let by0 = root_bounds.min[1] as f64;
        let bdx = (root_bounds.max[0] - root_bounds.min[0]).max(1) as f64;
        let bdy = (root_bounds.max[1] - root_bounds.min[1]).max(1) as f64;
        let specs: [(&str, f64, f64, f64); 8] = [
            ("zoom_50pct_center", 0.50, 0.50, 0.50),
            ("zoom_25pct_center", 0.50, 0.50, 0.25),
            ("zoom_10pct_center", 0.50, 0.50, 0.10),
            ("pan_10pct_q1_bl", 0.25, 0.25, 0.10),
            ("pan_10pct_q2_br", 0.75, 0.25, 0.10),
            ("pan_10pct_q3_tl", 0.25, 0.75, 0.10),
            ("pan_10pct_q4_tr", 0.75, 0.75, 0.10),
            ("zoom_2pct_deep", 0.50, 0.50, 0.02),
        ];
        let mut vp_items = Vec::new();
        let mut vp_times = Vec::new();
        for (idx, (name, cx_f, cy_f, frac)) in specs.iter().enumerate() {
            let cx = bx0 + bdx * cx_f;
            let cy = by0 + bdy * cy_f;
            let hw = (bdx * frac * 0.5).max(1.0);
            let hh = (bdy * frac * 0.5).max(1.0);
            let sub_box = [
                (cx - hw).round() as i64,
                (cy - hh).round() as i64,
                (cx + hw).round() as i64,
                (cy + hh).round() as i64,
            ];
            let vreq = make_request_for_box(
                sub_box,
                width,
                height,
                precision_px,
                engine_mode,
                passes.clone(),
                10 + idx as u64,
                1,
            );
            let tv0 = Instant::now();
            let vsum =
                design.render_rgba(&engines, &vreq, memory_bytes, workers, &cancel, &|patch| {
                    if !patch.rgba.is_empty() {
                        black_box(patch.rgba[0]);
                    }
                })?;
            let vms = tv0.elapsed().as_secs_f64() * 1000.0;
            vp_times.push(vms);
            vp_items.push(format!(
                r#"{{"name":"{name}","render_ms":{vms:.2},"engine":"{}","folded":{},"degraded":{}}}"#,
                vsum.active_engine,
                vsum.folded_count,
                vsum.degraded_layers.len()
            ));
        }
        vp_times.sort_by(|a, b| a.total_cmp(b));
        let n = vp_times.len();
        let p50 = (vp_times[(n - 1) / 2] + vp_times[n / 2]) * 0.5;
        let p95 = vp_times[((n as f64) * 0.95).ceil() as usize - 1];
        let vmax = vp_times[n - 1];
        viewports_json = format!(
            r#","multi_viewport":{{"p50_ms":{p50:.2},"p95_ms":{p95:.2},"max_ms":{vmax:.2},"cases":[{}]}}"#,
            vp_items.join(",")
        );
    }

    let final_cache_stats = engines.cache_stats();
    let mut bg_cache_tail_wait_ms: Option<f64> = None;
    if has_cache_dir {
        let tw = Instant::now();
        wait_pending_gds_cache_writes();
        bg_cache_tail_wait_ms = Some(tw.elapsed().as_secs_f64() * 1000.0);
    }

    let total_ms = t_start.elapsed().as_secs_f64() * 1000.0;
    let st = stage_times.lock().unwrap();
    let stages_json: Vec<String> = st
        .iter()
        .map(|(n, ms, hit)| format!(r#"{{"stage":"{n}","at_ms":{ms:.2},"cache_hit":{hit}}}"#))
        .collect();
    let cache_hit = st.iter().any(|(_, _, h)| *h);
    let warm_json = match (warm_style_ms, warm_engine) {
        (Some(ms), Some(eng)) => format!(r#","warm_style_ms":{ms:.2},"warm_engine":"{eng}""#),
        _ => String::new(),
    };
    let hash_json = match full_hash_hex {
        Some(h) => format!(r#","canvas_blake3":"{h}""#),
        None => String::new(),
    };
    let bg_wait_json = match bg_cache_write_wait_ms {
        Some(ms) => format!(r#","bg_cache_write_wait_ms":{ms:.2}"#),
        None => String::new(),
    };
    let bg_tail_json = match bg_cache_tail_wait_ms {
        Some(ms) => format!(r#","bg_cache_tail_wait_ms":{ms:.2}"#),
        None => String::new(),
    };
    println!(
        r#"BENCH_JSON={{"open_ms":{open_ms:.2},"render_ms":{render_ms:.2},"total_ms":{total_ms:.2},"active_engine":"{}","workers":{workers},"width":{width},"height":{height},"precision_px":{precision_px},"page_limit_bytes":{page_limit},"cells":{cells_count},"layers":{},"dbu_um":{dbu_um},"bbox_um":[{:.3},{:.3},{:.3},{:.3}],"folded_count":{},"mask_cache_bytes":{},"degraded_layers":{},"bands":{},"pixels":{},"cache_hit":{cache_hit},"full_cache_stats":{},"final_cache_stats":{},"stages":[{}]{warm_json}{hash_json}{bg_wait_json}{bg_tail_json}{viewports_json}}}"#,
        summary.active_engine,
        layers.len(),
        root_bounds.min[0] as f64 * dbu_um,
        root_bounds.min[1] as f64 * dbu_um,
        root_bounds.max[0] as f64 * dbu_um,
        root_bounds.max[1] as f64 * dbu_um,
        summary.folded_count,
        summary.mask_cache_bytes,
        summary.degraded_layers.len(),
        bands_published.load(Ordering::Relaxed),
        pixels_published.load(Ordering::Relaxed),
        format_cache_stats(&full_cache_stats),
        format_cache_stats(&final_cache_stats),
        stages_json.join(","),
    );
    Ok(())
}

fn run_pixel_parity(args: &[String]) -> io::Result<()> {
    if args.is_empty() {
        usage_and_exit();
    }
    let gds_path = PathBuf::from(&args[0]);
    let mut thread_list: Vec<usize> = vec![1, 4, 8];
    let mut view_tags: Vec<String> = vec!["full".into(), "50".into(), "10".into(), "2".into()];
    let mut width: u32 = 1920;
    let mut height: u32 = 1080;
    let mut precision_px: u8 = 2;
    let mut memory_mb: u64 = 4096;

    let mut i = 1;
    while i < args.len() {
        match args[i].as_str() {
            "--check-threads" => {
                thread_list = next_arg(args, &mut i, "--check-threads")
                    .split(',')
                    .map(|s| s.parse::<usize>().expect("thread"))
                    .collect();
            }
            "--views" => {
                view_tags = next_arg(args, &mut i, "--views")
                    .split(',')
                    .map(|s| s.to_string())
                    .collect();
            }
            "--width" => width = next_arg(args, &mut i, "--width").parse().expect("width"),
            "--height" => height = next_arg(args, &mut i, "--height").parse().expect("height"),
            "--precision" => precision_px = next_arg(args, &mut i, "--precision").parse().expect("precision"),
            "--memory-mb" => memory_mb = next_arg(args, &mut i, "--memory-mb").parse().expect("memory-mb"),
            other => {
                eprintln!("Unknown argument: {other}");
                usage_and_exit();
            }
        }
        i += 1;
    }

    let memory_bytes = memory_mb << 20;
    let options = GdsOptions {
        workers: Some(*thread_list.iter().max().unwrap_or(&4)),
        page_cache_bytes: None,
        read_policy: ReadPolicy::TapeoutCompat,
        ..Default::default()
    };
    let prepared = PreparedGds::prepare(gds_path, options, memory_bytes)?;
    let budget = Budget::new(
        Usage {
            limit: memory_bytes,
            ..Default::default()
        },
        None,
    )
    .map_err(|e| io::Error::other(format!("{e:?}")))?;
    let mut design = GdsDesign::from_prepared(&budget, prepared)?;
    let (layers, _, root_bounds) = extract_layers_bounds(&design);
    let passes = build_passes(&layers);

    let bx0 = root_bounds.min[0] as f64;
    let by0 = root_bounds.min[1] as f64;
    let bdx = (root_bounds.max[0] - root_bounds.min[0]).max(1) as f64;
    let bdy = (root_bounds.max[1] - root_bounds.min[1]).max(1) as f64;
    let make_sub = |frac: f64| -> [i64; 4] {
        let cx = bx0 + bdx * 0.5;
        let cy = by0 + bdy * 0.5;
        let hw = (bdx * frac * 0.5).max(1.0);
        let hh = (bdy * frac * 0.5).max(1.0);
        [
            (cx - hw).round() as i64,
            (cy - hh).round() as i64,
            (cx + hw).round() as i64,
            (cy + hh).round() as i64,
        ]
    };

    let mut views: Vec<(&str, [i64; 4])> = Vec::new();
    for tag in &view_tags {
        match tag.as_str() {
            "full" => views.push((
                "full",
                [
                    root_bounds.min[0],
                    root_bounds.min[1],
                    root_bounds.max[0],
                    root_bounds.max[1],
                ],
            )),
            "50" => views.push(("zoom_50pct_center", make_sub(0.50))),
            "10" => views.push(("zoom_10pct_center", make_sub(0.10))),
            "2" => views.push(("zoom_2pct_deep", make_sub(0.02))),
            other => panic!("unknown view tag: {other}"),
        }
    }

    let mut rows = Vec::new();
    let mut all_ok = true;
    let mut total_degraded = 0usize;
    for (vidx, (name, vbox)) in views.iter().enumerate() {
        let mut ref_buf: Option<Vec<u8>> = None;
        let mut ref_hash = String::new();
        let mut per_run = Vec::new();
        let mut view_exact = true;
        let mut max_diff_px: u64 = 0;
        let mut max_ch: u8 = 0;

        for &w in &thread_list {
            for (ename, emode) in [("cached", EngineMode::Cached), ("direct", EngineMode::Direct)] {
                let eng = RgbaEngines::default();
                let req = make_request_for_box(
                    *vbox,
                    width,
                    height,
                    precision_px,
                    emode,
                    passes.clone(),
                    (vidx as u64) * 100 + (w as u64) * 2 + u64::from(ename == "direct"),
                    1,
                );
                let (sum, buf, ms) =
                    render_to_canvas(&mut design, &eng, &req, memory_bytes, w, width, height)?;
                let h = blake3::hash(&buf).to_hex().to_string();
                let deg = sum.degraded_layers.len();
                total_degraded += deg;
                let (dp, mc) = match &ref_buf {
                    None => {
                        ref_hash = h.clone();
                        ref_buf = Some(buf);
                        (0u64, 0u8)
                    }
                    Some(rb) => diff_canvases(rb, &buf),
                };
                if dp > 0 || deg > 0 {
                    view_exact = false;
                    all_ok = false;
                }
                max_diff_px = max_diff_px.max(dp);
                max_ch = max_ch.max(mc);
                per_run.push(format!(
                    r#"{{"mode":"{ename}","workers":{w},"engine":"{}","ms":{ms:.2},"degraded":{deg},"diff_pixels":{dp},"max_ch_diff":{mc},"blake3":"{}"}}"#,
                    sum.active_engine,
                    &h[..16]
                ));
            }
        }
        rows.push(format!(
            r#"{{"view":"{name}","exact_match_all":{view_exact},"max_diff_pixels":{max_diff_px},"max_channel_diff":{max_ch},"ref_blake3":"{}","runs":[{}]}}"#,
            &ref_hash[..16],
            per_run.join(",")
        ));
    }
    println!(
        r#"BENCH_JSON={{"precision_px":{precision_px},"threads":[{}],"width":{width},"height":{height},"all_exact_match":{all_ok},"total_degraded":{total_degraded},"views":[{}]}}"#,
        thread_list
            .iter()
            .map(ToString::to_string)
            .collect::<Vec<_>>()
            .join(","),
        rows.join(",")
    );
    if !all_ok || total_degraded > 0 {
        return Err(io::Error::other("pixel-parity failed"));
    }
    Ok(())
}

fn run_race_check(args: &[String]) -> io::Result<()> {
    if args.is_empty() {
        usage_and_exit();
    }
    let gds_path = PathBuf::from(&args[0]);
    let mut iters: usize = 15;
    let mut workers: usize = 8;
    let mut precision_px: u8 = 2;
    let mut memory_mb: u64 = 4096;
    let mut i = 1;
    while i < args.len() {
        match args[i].as_str() {
            "--iters" => iters = next_arg(args, &mut i, "--iters").parse().expect("iters"),
            "--workers" => workers = next_arg(args, &mut i, "--workers").parse().expect("workers"),
            "--precision" => precision_px = next_arg(args, &mut i, "--precision").parse().expect("precision"),
            "--memory-mb" => memory_mb = next_arg(args, &mut i, "--memory-mb").parse().expect("memory-mb"),
            other => {
                eprintln!("Unknown argument: {other}");
                usage_and_exit();
            }
        }
        i += 1;
    }
    let width = 1920u32;
    let height = 1080u32;
    let memory_bytes = memory_mb << 20;
    let options = GdsOptions {
        workers: Some(workers),
        page_cache_bytes: None,
        read_policy: ReadPolicy::TapeoutCompat,
        ..Default::default()
    };
    let prepared = PreparedGds::prepare(gds_path, options, memory_bytes)?;
    let budget = Budget::new(
        Usage {
            limit: memory_bytes,
            ..Default::default()
        },
        None,
    )
    .map_err(|e| io::Error::other(format!("{e:?}")))?;
    let mut design = GdsDesign::from_prepared(&budget, prepared)?;
    let (layers, _, root_bounds) = extract_layers_bounds(&design);
    let full_box = [
        root_bounds.min[0],
        root_bounds.min[1],
        root_bounds.max[0],
        root_bounds.max[1],
    ];
    let passes = build_passes(&layers);

    let eng_ref = RgbaEngines::default();
    let req_ref = make_request_for_box(
        full_box,
        width,
        height,
        precision_px,
        EngineMode::Direct,
        passes.clone(),
        1,
        1,
    );
    let (sref, bref, ms_ref) =
        render_to_canvas(&mut design, &eng_ref, &req_ref, memory_bytes, 1, width, height)?;
    let href = blake3::hash(&bref).to_hex().to_string();

    let eng_c = RgbaEngines::default();
    let req_c = make_request_for_box(
        full_box,
        width,
        height,
        precision_px,
        EngineMode::Cached,
        passes.clone(),
        2,
        1,
    );
    let (sc, bufc, msc) =
        render_to_canvas(&mut design, &eng_c, &req_c, memory_bytes, workers, width, height)?;
    let hc = blake3::hash(&bufc).to_hex().to_string();
    let (c_dp, c_mc) = diff_canvases(&bref, &bufc);

    let mut hits = 0usize;
    let mut total_degraded = sref.degraded_layers.len() + sc.degraded_layers.len();
    let mut run_items = Vec::new();
    for r in 1..=iters {
        let eng = RgbaEngines::default();
        let req = make_request_for_box(
            full_box,
            width,
            height,
            precision_px,
            EngineMode::Direct,
            passes.clone(),
            10 + r as u64,
            1,
        );
        let (s, buf, ms) =
            render_to_canvas(&mut design, &eng, &req, memory_bytes, workers, width, height)?;
        let h = blake3::hash(&buf).to_hex().to_string();
        let (dp, mc) = diff_canvases(&bref, &buf);
        let deg = s.degraded_layers.len();
        total_degraded += deg;
        if dp > 0 || deg > 0 {
            hits += 1;
        }
        run_items.push(format!(
            r#"{{"run":{r},"ms":{ms:.2},"diff_pixels":{dp},"max_ch_diff":{mc},"degraded":{deg},"folded":{},"blake3":"{}"}}"#,
            s.folded_count,
            &h[..16]
        ));
    }

    let gate_pass = hits == 0 && c_dp == 0 && total_degraded == 0;
    println!(
        r#"BENCH_JSON={{"precision_px":{precision_px},"workers":{workers},"iters":{iters},"gate_pass":{gate_pass},"diff_hits":{hits},"total_degraded":{total_degraded},"ref_direct_1T":{{"ms":{ms_ref:.2},"degraded":{},"folded":{},"blake3":"{}"}},"cached_WT":{{"ms":{msc:.2},"degraded":{},"diff_pixels":{c_dp},"max_ch_diff":{c_mc},"blake3":"{}"}},"direct_WT_runs":[{}]}}"#,
        sref.degraded_layers.len(),
        sref.folded_count,
        &href[..16],
        sc.degraded_layers.len(),
        &hc[..16],
        run_items.join(",")
    );
    if !gate_pass {
        return Err(io::Error::other("race-check failed"));
    }
    Ok(())
}

fn main() {
    let args: Vec<String> = env::args().collect();
    if args.len() < 2 {
        usage_and_exit();
    }
    let res = match args[1].as_str() {
        "v2-render" => run_v2_render(&args[2..]),
        "pixel-parity" => run_pixel_parity(&args[2..]),
        "race-check" => run_race_check(&args[2..]),
        _ => usage_and_exit(),
    };
    if let Err(e) = res {
        eprintln!("ERROR: {e}");
        std::process::exit(1);
    }
}
