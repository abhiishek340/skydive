//! All displays in one frame (`--all-displays`, P-08) through a whole client
//! session against a scripted brain in memory, with fake displays
//! (`fakes::FakeScreens`). Nothing on this machine is captured or touched.

use std::time::Duration;

use serde_json::{Value, json};
use skydive_client_core::backend::Image;
use skydive_client_core::fakes::{self, FakeForeground, FakeHandles, FakeScreens, FakeWindows};
use skydive_client_core::frame_gate::PixelLayout;
use skydive_client_core::media;
use skydive_client_core::never_touch::{AppNames, AppWindow, REFUSAL};
use skydive_client_core::privacy::{CaptureScope, TargetBinding};
use skydive_client_core::protocol::*;
use skydive_client_core::transport::{Incoming, MemTransport, Transport, mem_pair};
use skydive_client_core::{Client, ClientConfig};

const T: Duration = Duration::from_millis(200);

struct Brain(MemTransport);

impl Brain {
    fn say(&mut self, kind: &str, data: Value) {
        let env = json!({"type": kind, "id": "evt_b", "session": "s_1", "ts": 1.0, "data": data});
        self.0.send_text(env.to_string()).unwrap();
    }
    fn next(&mut self) -> (String, Value) {
        match self.0.recv(T).unwrap().expect("client sent nothing") {
            Incoming::Text(t) => {
                let v: Value = serde_json::from_str(&t).unwrap();
                (v["type"].as_str().unwrap().to_string(), v["data"].clone())
            }
            Incoming::Binary(b) => {
                let (_, _, seq, _) = media::decode(&b).unwrap();
                ("media".into(), json!({ "seq": seq }))
            }
            Incoming::Closed => panic!("closed"),
        }
    }
    fn expect(&mut self, kind: &str) -> Value {
        let (k, d) = self.next();
        assert_eq!(k, kind, "{d}");
        d
    }
    /// The metadata of the frame the client just sent.
    fn frame(&mut self) -> Value {
        self.expect("media");
        self.expect("media.frame.meta")
    }
}

fn display(id: u32, x: f64, y: f64, w: f64, h: f64, scale: f64) -> DisplayInfo {
    DisplayInfo {
        id,
        width_pt: w,
        height_pt: h,
        scale,
        origin: [x, y],
    }
}

struct Run {
    c: Client<MemTransport>,
    brain: Brain,
    screens: FakeScreens,
    front: FakeForeground,
    h: FakeHandles,
}

/// A full-screen dry-run session over `displays`, all displays on unless
/// `all` is false; `windows`: a window list (never-touch) and its list.
fn run(displays: Vec<DisplayInfo>, all: bool, windows: Option<(FakeWindows, &[&str])>) -> Run {
    let (client_end, brain_end) = mem_pair();
    let (mut backends, h) = fakes::backends(None);
    let screens = FakeScreens::new(displays);
    backends.capture = Box::new(screens.clone());
    let front = FakeForeground::default();
    backends.front = Some(Box::new(front.clone()));
    let mut created = json!({"session": "s_1", "brain": "skydive/0.1"});
    if let Some((list, apps)) = windows {
        backends.windows = Some(Box::new(list));
        created["never_touch"] = json!(apps);
    }
    let mut cfg = ClientConfig::new("skydive-windows/0.1");
    cfg.all_displays = all;
    cfg.heartbeat = Duration::ZERO;
    let mut brain = Brain(brain_end);
    brain.say("session.created", created);
    let mut c = Client::new(cfg, client_end, backends);
    c.start(T).unwrap();
    brain.expect("session.create");
    Run {
        c,
        brain,
        screens,
        front,
        h,
    }
}

impl Run {
    fn command(&mut self, cmds: Value) -> Vec<Value> {
        self.brain.say("computer.commands", json!({ "cmds": cmds }));
        self.c.pump(T).unwrap();
        // A frame may go out before the results.
        loop {
            let (k, d) = self.brain.next();
            if k == "computer.command.results" {
                return d["results"].as_array().unwrap().clone();
            }
        }
    }

    fn click(&mut self, id: &str, x: i64, y: i64, seq: u64) -> Value {
        let line = format!("click {x} {y}");
        self.command(json!([{"cmd_id": id, "line": line, "frame_seq": seq, "mode": "dry-run"}]))
            .remove(0)
    }

    fn composed(&self) -> Image {
        self.screens
            .composed
            .borrow()
            .last()
            .cloned()
            .expect("a composed frame")
    }
}

fn px(img: &Image, x: u32, y: u32) -> [u8; 3] {
    assert_eq!(img.layout, PixelLayout::Bgra32);
    let o = (y as usize * img.width as usize + x as usize) * 4;
    [img.data[o + 2], img.data[o + 1], img.data[o]]
}

fn rects(meta: &Value) -> Vec<(u64, Vec<u64>)> {
    meta["displays"]
        .as_array()
        .unwrap()
        .iter()
        .map(|d| {
            let rect = d["rect"]
                .as_array()
                .unwrap()
                .iter()
                .map(|v| v.as_u64().unwrap())
                .collect();
            (d["id"].as_u64().unwrap(), rect)
        })
        .collect()
}

#[test]
fn two_displays_go_out_in_one_frame_with_their_places_and_map_back() {
    // Display 2 is left of the primary, 200 pt higher: a negative origin.
    let mut r = run(
        vec![
            display(1, 0.0, 0.0, 1280.0, 800.0, 1.0),
            display(2, -1024.0, -200.0, 1024.0, 768.0, 1.0),
        ],
        true,
        None,
    );
    r.screens
        .colours
        .borrow_mut()
        .extend([(1, [200, 0, 0]), (2, [0, 0, 200])]);
    *r.front.pointer.borrow_mut() = Some(Point { x: -10.0, y: 0.0 });
    assert!(r.c.capture_once().unwrap());
    let meta = r.brain.frame();
    assert_eq!(
        (meta["width"].as_u64(), meta["height"].as_u64()),
        (Some(2304), Some(1000))
    );
    assert_eq!(meta["region"], json!([-1024.0, -200.0, 2304.0, 1000.0]));
    assert_eq!(meta["scale"], json!(1.0));
    assert_eq!(meta["display"], json!(2), "the pointer's display");
    assert_eq!(
        meta["displays"],
        json!([
            {"id": 1, "rect": [1024, 200, 1280, 800], "pointer": false},
            {"id": 2, "rect": [0, 0, 1024, 768], "pointer": true},
        ])
    );
    let meta_typed: FrameMeta = serde_json::from_value(meta.clone()).unwrap();
    assert_eq!(meta_typed.displays.unwrap().len(), 2);
    assert_eq!(*r.screens.reads.borrow(), vec![1, 2], "each display read once");
    assert!(r.screens.grabs.borrow().is_empty(), "no single-display grab");
    let img = r.composed();
    assert_eq!((img.width, img.height), (2304, 1000));
    assert_eq!(px(&img, 1024 + 640, 200 + 400), [200, 0, 0]);
    assert_eq!(px(&img, 512, 384), [0, 0, 200]);
    assert_eq!(px(&img, 512, 900), [0, 0, 0], "below display 2: no display, black");

    // A click on each display lands on that display's own global point.
    let on_1 = r.click("a", 1024 + 100, 200 + 50, 1);
    assert_eq!(on_1["observed"]["planned"][0], "mouse_move 100.5 50.5", "{on_1}");
    let on_2 = r.click("b", 10, 20, 1);
    assert_eq!(on_2["observed"]["planned"][0], "mouse_move -1013.5 -179.5", "{on_2}");
    // A pixel in the black is on no display: refused, nothing planned.
    let gap = r.click("c", 512, 900, 1);
    assert_eq!(gap["ok"], json!(false));
    assert_eq!(gap["error"], json!("bad_command: point on no display"));
    assert!(r.h.posted.borrow().is_empty(), "dry run posts nothing");
}

#[test]
fn three_displays_of_mixed_dpi_share_one_frame_within_the_budget() {
    // A 2x laptop, a 1x monitor right of it and a 1.25x one above-left.
    let mut r = run(
        vec![
            display(1, 0.0, 0.0, 1512.0, 982.0, 2.0),
            display(2, 1512.0, 0.0, 1920.0, 1080.0, 1.0),
            display(3, -800.0, -900.0, 1600.0, 900.0, 1.25),
        ],
        true,
        None,
    );
    r.screens
        .colours
        .borrow_mut()
        .extend([(1, [250, 0, 0]), (2, [0, 250, 0]), (3, [0, 0, 250])]);
    assert!(r.c.capture_once().unwrap());
    let meta = r.brain.frame();
    // 4232 x 1980 pt at one pixel per point is over 2560: scaled down.
    assert_eq!(meta["width"], json!(2560));
    assert_eq!(meta["height"], json!((1980.0f64 * 2560.0 / 4232.0).round() as u64));
    assert_eq!(meta["region"], json!([-800.0, -900.0, 4232.0, 1980.0]));
    assert_eq!(meta["display"], json!(1), "pointer unknown: the scope's display");
    let shown = rects(&meta);
    assert_eq!(shown.iter().map(|(id, _)| *id).collect::<Vec<_>>(), vec![1, 2, 3]);
    assert!(
        meta["displays"]
            .as_array()
            .unwrap()
            .iter()
            .all(|d| d.get("pointer").is_none())
    );
    let img = r.composed();
    for (id, rect) in &shown {
        let colour = match id {
            1 => [250, 0, 0],
            2 => [0, 250, 0],
            _ => [0, 0, 250],
        };
        let (x, y) = ((rect[0] + rect[2] / 2) as u32, (rect[1] + rect[3] / 2) as u32);
        assert_eq!(px(&img, x, y), colour, "display {id} at {rect:?}");
        // The rect fits the frame, as the brain checks.
        assert!(rect[0] + rect[2] <= 2560 && rect[1] + rect[3] <= meta["height"].as_u64().unwrap());
    }
    // A click near display 1's centre maps to near its centre in points.
    let (_, r1) = &shown[0];
    let (cx, cy) = (r1[0] + r1[2] / 2, r1[1] + r1[3] / 2);
    let res = r.click("a", cx as i64, cy as i64, 1);
    let planned = res["observed"]["planned"][0].as_str().unwrap().to_string();
    let xy: Vec<f64> = planned
        .trim_start_matches("mouse_move ")
        .split(' ')
        .map(|v| v.parse().unwrap())
        .collect();
    assert!((xy[0] - 756.0).abs() < 3.0 && (xy[1] - 491.0).abs() < 3.0, "{planned}");
}

#[test]
fn an_unplugged_display_leaves_the_next_frame_and_stales_old_lines() {
    let mut r = run(
        vec![
            display(1, 0.0, 0.0, 1280.0, 800.0, 1.0),
            display(2, 1280.0, 0.0, 1280.0, 800.0, 1.0),
            display(3, -1280.0, 0.0, 1280.0, 800.0, 1.0),
        ],
        true,
        None,
    );
    assert!(r.c.capture_once().unwrap());
    let first = r.brain.frame();
    assert_eq!(first["displays"].as_array().unwrap().len(), 3);
    assert_eq!(first["region"], json!([-1280.0, 0.0, 3840.0, 800.0]));

    // Display 3 is unplugged. A line read from the frame that showed it
    // would land elsewhere now: stale, nothing planned.
    r.screens.displays.borrow_mut().retain(|d| d.id != 3);
    let stale = r.click("a", 100, 100, 1);
    assert_eq!(stale["error"], json!("stale_target"), "{stale}");
    // The next frame lays out the two displays left.
    assert!(r.c.capture_once().unwrap());
    let second = r.brain.frame();
    assert_eq!(second["region"], json!([0.0, 0.0, 2560.0, 800.0]));
    assert_eq!(
        rects(&second),
        vec![(1, vec![0, 0, 1280, 800]), (2, vec![1280, 0, 1280, 800])]
    );
    assert_eq!(
        second["changed_rect"],
        json!([0, 0, 2560, 800]),
        "a new layout is all change"
    );
    let fresh = r.click("b", 100, 100, 2);
    assert_eq!(fresh["observed"]["planned"][0], "mouse_move 100.5 100.5", "{fresh}");

    // A display that goes away between the listing and its read fails that
    // frame only: nothing half-composed goes out, and the run goes on.
    *r.screens.fail.borrow_mut() = Some(2);
    assert!(!r.c.capture_once().unwrap());
    assert!(
        r.c.log.iter().any(|l| l.contains("display 2 went away")),
        "{:?}",
        r.c.log
    );
    *r.screens.fail.borrow_mut() = None;

    // Down to one display: an ordinary one-display frame again.
    r.screens.displays.borrow_mut().retain(|d| d.id != 2);
    assert!(r.c.capture_once().unwrap());
    let single = r.brain.frame();
    assert!(single.get("displays").is_none(), "{single}");
    assert!(single.get("region").is_none(), "{single}");
    assert_eq!(single["display"], json!(1));
    assert_eq!(*r.screens.grabs.borrow(), vec![1]);
    assert!(r.c.log.iter().any(|l| l == "capture: display 1"), "{:?}", r.c.log);
}

#[test]
fn never_touch_is_blacked_out_across_a_display_seam_and_refused_on_both_sides() {
    let window = |id: u64, name: &str, rect: [f64; 4]| AppWindow {
        id,
        owner: None,
        pid: Some(id as u32 + 100),
        apps: vec![AppNames {
            names: vec![name.into()],
            image: None,
        }],
        rect,
        visible: true,
        opaque: true,
        click_through: false,
    };
    let list = FakeWindows::default();
    // 1Password straddles the seam between display 2 (left, 2x) and display 1.
    *list.stack.borrow_mut() = vec![
        window(1, "1password", [-300.0, 100.0, 700.0, 300.0]),
        window(2, "gedit", [-1000.0, 0.0, 2200.0, 800.0]),
    ];
    let mut r = run(
        vec![
            display(1, 0.0, 0.0, 1200.0, 800.0, 1.0),
            display(2, -1000.0, 0.0, 1000.0, 800.0, 2.0),
        ],
        true,
        Some((list.clone(), &["1Password"])),
    );
    r.screens
        .colours
        .borrow_mut()
        .extend([(1, [255, 255, 255]), (2, [255, 255, 255])]);
    assert!(r.c.capture_once().unwrap());
    let meta = r.brain.frame();
    assert_eq!(meta["width"], json!(2200));
    let img = r.composed();
    // Frame x = global x + 1000: the window is x 700..1400, y 100..400.
    for y in (100..400).step_by(3) {
        for x in (700..1400).step_by(3) {
            assert_eq!(px(&img, x, y), [0, 0, 0], "({x},{y})");
        }
    }
    assert_eq!(px(&img, 650, 250), [255, 255, 255], "left of the window");
    assert_eq!(px(&img, 1450, 250), [255, 255, 255], "right of the window");
    // Clicks on it, either side of the seam, are refused; beside it they plan.
    for (id, x) in [("l", 800), ("r", 1200)] {
        let res = r.click(id, x, 200, 1);
        assert_eq!(res["error"], json!(REFUSAL), "{id}: {res}");
    }
    let beside = r.click("ok", 1600, 200, 1);
    assert_eq!(beside["ok"], json!(true), "{beside}");
    assert!(r.h.posted.borrow().is_empty());
}

#[test]
fn one_display_frames_unless_asked_and_able() {
    let two = || {
        vec![
            display(1, 0.0, 0.0, 1280.0, 800.0, 1.0),
            display(2, 1280.0, 0.0, 1280.0, 800.0, 1.0),
        ]
    };
    // Off (the default): the scope's display alone.
    let mut off = run(two(), false, None);
    assert!(off.c.capture_once().unwrap());
    let meta = off.brain.frame();
    assert!(meta.get("displays").is_none());
    assert_eq!(meta["width"], json!(1280));
    assert!(off.screens.reads.borrow().is_empty());
    assert!(!ClientConfig::new("skydive-linux/0.1").all_displays, "off by default");

    // A backend that cannot read each display (the Wayland portal, the
    // plain fake) sends its one display, asked or not.
    let (client_end, brain_end) = mem_pair();
    let mut brain = Brain(brain_end);
    brain.say("session.created", json!({"session": "s_1", "brain": "skydive/0.1"}));
    let mut cfg = ClientConfig::new("skydive-linux/0.1");
    cfg.all_displays = true;
    let mut c = Client::new(cfg, client_end, fakes::backends(None).0);
    c.start(T).unwrap();
    brain.expect("session.create");
    assert!(c.capture_once().unwrap());
    assert!(brain.frame().get("displays").is_none());

    // Private mode shows one app's windows, never every display.
    let app = TargetBinding {
        pid: 4242,
        start_time: 1,
    };
    let (client_end, brain_end) = mem_pair();
    let mut brain = Brain(brain_end);
    brain.say("session.created", json!({"session": "s_1", "brain": "skydive/0.1"}));
    let (mut backends, _h) = fakes::backends(Some(app));
    let screens = FakeScreens::new(two());
    backends.capture = Box::new(screens.clone());
    let mut cfg = ClientConfig::new("skydive-windows/0.1");
    cfg.all_displays = true;
    cfg.scope = CaptureScope::Private {
        display: 1,
        binding: app,
        name: "FixtureApp".into(),
    };
    let mut c = Client::new(cfg, client_end, backends);
    c.start(T).unwrap();
    brain.expect("session.create");
    let _ = c.capture_once();
    assert!(screens.reads.borrow().is_empty(), "no display read in Private mode");
    assert!(screens.composed.borrow().is_empty());
}
