//! Per-command and per-frame timing of the OS-neutral planning: the capture
//! plan, the element table, a command line parsed and planned into input
//! events, and the frame change gate's sampling. Ignored by default; run in release on any OS:
//!
//! cargo test --release --locked --manifest-path native/Cargo.toml -p skydive-client-core \
//!     --test command_bench -- --ignored --nocapture --test-threads=1

use std::hint::black_box;
use std::time::Instant;

use skydive_client_core::lines;
use skydive_client_core::plan::{self, Mapping};
use skydive_client_core::privacy::{self, AxNode, CaptureScope, TargetBinding, WindowInfo};

const APP: TargetBinding = TargetBinding {
    pid: 42,
    start_time: 1000,
};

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
            start.elapsed().as_secs_f64() * 1000000.0 / iters as f64
        })
        .collect();
    rounds.sort_by(f64::total_cmp);
    println!(
        "{label:<48} best {:>9.3} us/op  median {:>9.3} us/op  (5 x {iters} iters)",
        rounds[0], rounds[2]
    );
    rounds[0]
}

/// A tree like a busy app window: `groups` groups of 20 mixed nodes.
fn tree(groups: i64) -> Vec<AxNode> {
    let roles = ["button", "text", "field", "group", "link", "image", "cell", "row"];
    let children = (0..groups)
        .map(|g| AxNode {
            role: "group".into(),
            owner: Some(APP),
            enabled: true,
            rect: [0, g * 40, 1200, 40],
            children: (0..20)
                .map(|i| AxNode {
                    role: roles[(i % 8) as usize].into(),
                    title: Some(format!("item {g}.{i}")),
                    enabled: i % 5 != 0,
                    secure: i == 13,
                    owner: Some(APP),
                    rect: [i * 60, g * 40, 50, 20],
                    ..Default::default()
                })
                .collect(),
            ..Default::default()
        })
        .collect();
    vec![AxNode {
        role: "window".into(),
        owner: Some(APP),
        enabled: true,
        rect: [0, 0, 1280, 800],
        children,
        ..Default::default()
    }]
}

#[test]
#[ignore = "timing harness; run in release with --ignored --nocapture"]
fn command_path_timings() {
    let roots = tree(50);
    time("element_table (1k nodes)", 2_000, || {
        privacy::element_table(&roots, APP, [1280, 800])
    });
    let roots = tree(250);
    time("element_table (5k nodes)", 500, || {
        privacy::element_table(&roots, APP, [1280, 800])
    });
    let scope = CaptureScope::Private {
        display: 1,
        binding: APP,
        name: "App".into(),
    };
    let windows: Vec<WindowInfo> = (0..40)
        .map(|i| WindowInfo {
            owner: if i % 3 == 0 {
                APP
            } else {
                TargetBinding { pid: i, start_time: 1 }
            },
            rect: [i as f64 * 20.0, i as f64 * 10.0, 800.0, 600.0],
            on_screen: true,
        })
        .collect();
    time("plan_capture (Private, 40 windows)", 100_000, || {
        privacy::plan_capture(&scope, [0.0, 0.0, 2560.0, 1600.0], &windows)
    });
    let map = Mapping {
        region: [0.0, 0.0, 2560.0, 1600.0],
        frame: [1280, 800],
    };
    let script = [
        "click 640 360",
        "drag 10 10 600 400",
        r#"type "hello \"you\"\n""#,
        "press ctrl+shift+t",
        "scroll 640 400 0 120",
        "press 12",
    ];
    time("parse + plan (6 command lines)", 100_000, || {
        script
            .iter()
            .map(|l| {
                lines::parse(l)
                    .and_then(|line| plan::plan(&line, Some(&map)))
                    .map(|v| v.len())
            })
            .collect::<Vec<_>>()
    });
}

#[test]
#[ignore = "timing harness; run in release with --ignored --nocapture"]
fn frame_gate_timings() {
    use skydive_client_core::frame_gate::{self, DeliveryGate, PixelLayout};
    // What a skipped frame costs after its grab: the 256 x 160 luma grid of
    // the largest frame the clients send, and the gate's comparison.
    let (w, h) = (1920usize, 1200usize);
    let rgb: Vec<u8> = (0..w * h * 3).map(|i| (i * 31 % 251) as u8).collect();
    let bgra: Vec<u8> = (0..w * h * 4).map(|i| (i * 31 % 251) as u8).collect();
    time("frame_gate grid, 1920x1200 RGB (Linux)", 2_000, || {
        frame_gate::grid(&rgb, w, h, w * 3, PixelLayout::Rgb24)
    });
    time("frame_gate grid, 1920x1200 BGRA (Windows)", 2_000, || {
        frame_gate::grid(&bgra, w, h, w * 4, PixelLayout::Bgra32)
    });
    let grid = frame_gate::grid(&rgb, w, h, w * 3, PixelLayout::Rgb24);
    let mut gate = DeliveryGate::new();
    gate.offer(&grid, w as u32, h as u32, false);
    time("delivery gate offer, unchanged frame", 20_000, || {
        gate.offer(&grid, w as u32, h as u32, false)
    });
}
