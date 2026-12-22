//! Per-frame timing of the pure pixel path (X11 or PipeWire rows to RGB, the
//! Private-mode canvas, downscaling, JPEG) on synthetic desktop frames.
//! Ignored by default; run in release on any OS:
//!
//! cargo test --release --locked --manifest-path native/Cargo.toml -p skydive-linux \
//!     --test frame_bench -- --ignored --nocapture --test-threads=1

use std::hint::black_box;
use std::time::Instant;

use skydive_linux::pixels::{self, Canvas, PixelFormat};

/// A desktop-like BGRX frame: a gradient, window rectangles and rows of
/// text-like strokes (JPEG cost depends on the content, so not noise).
fn desktop_bgrx(w: usize, h: usize) -> Vec<u8> {
    let mut data = vec![0u8; w * h * 4];
    let mut seed = 0x2545_f491_4f6c_dd1du64;
    let mut next = move || {
        seed ^= seed << 13;
        seed ^= seed >> 7;
        seed ^= seed << 17;
        seed
    };
    let windows: Vec<[usize; 4]> = (0..6)
        .map(|_| {
            let (x, y) = (next() as usize % (w * 3 / 4), next() as usize % (h * 3 / 4));
            [
                x,
                y,
                w / 4 + next() as usize % (w / 3),
                h / 4 + next() as usize % (h / 3),
            ]
        })
        .collect();
    for y in 0..h {
        for x in 0..w {
            let p = (y * w + x) * 4;
            let mut px = [(x * 255 / w) as u8, (y * 255 / h) as u8, 90, 255];
            for (i, r) in windows.iter().enumerate() {
                if x >= r[0] && x < r[0] + r[2] && y >= r[1] && y < r[1] + r[3] {
                    let (lx, ly) = (x - r[0], y - r[1]);
                    let shade = 235 - (i as u8) * 6;
                    px = if ly < 28 {
                        [60, 60, 70, 255] // title bar
                    } else if (ly % 18) < 11 && (lx / 7 + ly / 18) % 9 != 0 && ((lx * 31 + ly * 17) % 13) < 6 {
                        [30, 30, 30, 255] // glyph strokes
                    } else {
                        [shade, shade, shade, 255]
                    };
                }
            }
            data[p..p + 4].copy_from_slice(&px);
        }
    }
    data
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
    println!("-- {w}x{h} BGRX source, MAX_FRAME_WIDTH {}", pixels::MAX_FRAME_WIDTH);
    let bgrx = desktop_bgrx(w as usize, h as usize);
    let stride = w as usize * 4;
    time("to_rgb (BGRX, X11 root)", iters, || {
        pixels::to_rgb(&bgrx, w, h, stride, PixelFormat::BGRX).unwrap()
    });
    time("to_rgb (RGBX, PipeWire)", iters, || {
        pixels::to_rgb(&bgrx, w, h, stride, PixelFormat::RGBX).unwrap()
    });
    let rgb = pixels::to_rgb(&bgrx, w, h, stride, PixelFormat::BGRX).unwrap();
    time("black canvas + paste whole frame (portal)", iters, || {
        let mut c = Canvas::black(w, h);
        c.paste(&rgb, w, h, 0, 0, [0, 0, w as i64, h as i64]);
        c
    });
    let full = Canvas {
        width: w,
        height: h,
        rgb: rgb.clone(),
    };
    time("clone only (what fit_width below starts with)", iters, || full.clone());
    time("fit_width (clone + downscale)", iters, || {
        full.clone().fit_width(pixels::MAX_FRAME_WIDTH)
    });
    let small = full.clone().fit_width(pixels::MAX_FRAME_WIDTH);
    time(
        &format!("jpeg q{} at {}x{}", pixels::JPEG_QUALITY, small.width, small.height),
        iters,
        || small.jpeg(pixels::JPEG_QUALITY).unwrap(),
    );
    println!("   jpeg size {} bytes", small.jpeg(pixels::JPEG_QUALITY).unwrap().len());
    time("X11 full-screen frame (rgb, fit, jpeg)", iters, || {
        let rgb = pixels::to_rgb(&bgrx, w, h, stride, PixelFormat::BGRX).unwrap();
        let c = Canvas {
            width: w,
            height: h,
            rgb,
        }
        .fit_width(pixels::MAX_FRAME_WIDTH);
        c.jpeg(pixels::JPEG_QUALITY).unwrap()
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
