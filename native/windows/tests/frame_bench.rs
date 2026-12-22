//! Per-frame timing of the pure pixel path (D3D11 readback rows, the
//! full-screen crop, the Private-mode composite, downscaling, the 24-bit BGR
//! rows WIC encodes) on synthetic desktop frames. WIC itself runs on Windows
//! only, so JPEG is not timed here. Ignored by default; run in release on any OS:
//!
//! cargo test --release --locked --manifest-path native/Cargo.toml -p skydive-windows \
//!     --test frame_bench -- --ignored --nocapture --test-threads=1

use std::hint::black_box;
use std::time::Instant;

use skydive_windows::frame::{self, Bgra, Layer};

/// A desktop-like BGRA frame: a gradient, window rectangles and rows of
/// text-like strokes.
fn desktop(w: u32, h: u32) -> Bgra {
    let (w, h) = (w as usize, h as usize);
    let mut data = vec![0u8; w * h * 4];
    for y in 0..h {
        for x in 0..w {
            let p = (y * w + x) * 4;
            let glyph = (y % 18) < 11 && (x / 7 + y / 18) % 9 != 0 && ((x * 31 + y * 17) % 13) < 6;
            let px = if glyph {
                [30, 30, 30, 255]
            } else {
                [(x * 255 / w) as u8, (y * 255 / h) as u8, 200, 255]
            };
            data[p..p + 4].copy_from_slice(&px);
        }
    }
    Bgra {
        width: w as u32,
        height: h as u32,
        data,
    }
}

/// Mean time per call over `iters` calls, in five rounds after a warm-up:
/// the best round (least disturbed by other work on the machine) and the
/// median round.
fn time<T>(label: &str, iters: u32, mut f: impl FnMut() -> T) -> f64 {
    black_box(f());
    let mut rounds: Vec<f64> = (0..5)
        .map(|_| {
            let start = Instant::now();
            for _ in 0..iters {
                black_box(f());
            }
            start.elapsed().as_secs_f64() * 1000.0 / iters as f64
        })
        .collect();
    rounds.sort_by(f64::total_cmp);
    println!(
        "{label:<48} best {:>9.3} ms/op  median {:>9.3} ms/op  (5 x {iters} iters)",
        rounds[0], rounds[2]
    );
    rounds[0]
}

fn bench_size(w: u32, h: u32, iters: u32) {
    println!("-- {w}x{h} BGRA source, MAX_WIDTH {}", frame::MAX_WIDTH);
    let img = desktop(w, h);
    // A padded readback, as D3D11 maps it (rows 256-byte aligned).
    let pitch = (w as usize * 4).div_ceil(256) * 256 + 256;
    let mut mapped = vec![0u8; pitch * h as usize];
    for (y, row) in img.data.chunks_exact(w as usize * 4).enumerate() {
        mapped[y * pitch..y * pitch + row.len()].copy_from_slice(row);
    }
    time("from_rows (padded readback)", iters, || {
        Bgra::from_rows(w, h, pitch, &mapped).unwrap()
    });
    let region = [0.0, 0.0, w as f64, h as f64];
    time("crop (whole display)", iters, || {
        frame::crop(&img, [0.0, 0.0], region).unwrap()
    });
    let (ww, wh) = (w * 2 / 3, h * 2 / 3);
    let win_a = desktop(ww, wh);
    let win_b = desktop(ww / 2, wh / 2);
    let layers = [
        Layer {
            image: &win_a,
            origin: [100.0, 80.0],
            keep: [100.0, 80.0, ww as f64, wh as f64],
        },
        Layer {
            image: &win_b,
            origin: [w as f64 / 2.0, h as f64 / 2.0],
            keep: [w as f64 / 2.0, h as f64 / 2.0, (ww / 2) as f64, (wh / 2) as f64],
        },
    ];
    time("composite (two windows, Private mode)", iters, || {
        frame::composite(region, &layers)
    });
    time("clone only (what downscale below starts with)", iters, || img.clone());
    time("downscale (clone + box filter)", iters, || {
        frame::downscale(img.clone(), frame::MAX_WIDTH)
    });
    let small = frame::downscale(img.clone(), frame::MAX_WIDTH);
    time(&format!("to_bgr24 at {}x{}", small.width, small.height), iters, || {
        frame::to_bgr24(&small)
    });
    time("full-screen frame before WIC (crop..bgr24)", iters, || {
        let c = frame::crop(&img, [0.0, 0.0], region).unwrap();
        frame::to_bgr24(&frame::downscale(c, frame::MAX_WIDTH))
    });
    time("full-screen frame before WIC (crop_fit..bgr24)", iters, || {
        let c = frame::crop_fit(&img, [0.0, 0.0], region, frame::MAX_WIDTH).unwrap();
        frame::to_bgr24(&frame::downscale(c, frame::MAX_WIDTH))
    });
}

#[test]
#[ignore = "timing harness; run in release with --ignored --nocapture"]
fn frame_path_timings() {
    let iters = std::env::var("SKYDIVE_BENCH_ITERS")
        .ok()
        .and_then(|v| v.parse().ok())
        .unwrap_or(20);
    bench_size(2560, 1600, iters);
    bench_size(3840, 2160, iters);
}
