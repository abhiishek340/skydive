//! Planned events to Linux input operations, and the background-mode rule.
//!
//! Background mode never touches the pointer or the keyboard: on Linux it
//! acts only through AT-SPI on the bound target's elements (`press #N`,
//! `type #N`, `focus #N`), so coordinate input is refused there. Drive mode
//! posts system input through XTest (X11) or the RemoteDesktop portal
//! (Wayland); both use the operations below.

use skydive_client_core::backend::Input;
use skydive_client_core::lines::Button;
use skydive_client_core::plan::{Held, PlannedEvent};
use skydive_client_core::privacy::TargetBinding;
use skydive_client_core::protocol::Mode;

use crate::keysyms;

#[derive(Debug, Clone, PartialEq)]
pub enum Op {
    /// Absolute pointer position in global points (X11 root pixels).
    Motion {
        x: f64,
        y: f64,
    },
    Button {
        button: Button,
        press: bool,
    },
    /// X button 4 to 7, `count` clicks.
    Scroll {
        x_button: u8,
        count: u32,
    },
    Key {
        keysym: u32,
        press: bool,
    },
    Sleep {
        ms: u64,
    },
}

pub fn ops(events: &[PlannedEvent]) -> Result<Vec<Op>, String> {
    let mut out = Vec::new();
    for e in events {
        match e {
            PlannedEvent::MouseMove { x, y } => out.push(Op::Motion { x: *x, y: *y }),
            PlannedEvent::MouseDown { button } => out.push(Op::Button {
                button: *button,
                press: true,
            }),
            PlannedEvent::MouseUp { button } => out.push(Op::Button {
                button: *button,
                press: false,
            }),
            PlannedEvent::Scroll { dx, dy } => {
                for (b, n) in keysyms::scroll_buttons(*dx, *dy) {
                    out.push(Op::Scroll { x_button: b, count: n });
                }
            }
            PlannedEvent::KeyDown { key } => out.push(Op::Key {
                keysym: keysyms::keysym(key)?,
                press: true,
            }),
            PlannedEvent::KeyUp { key } => out.push(Op::Key {
                keysym: keysyms::keysym(key)?,
                press: false,
            }),
            PlannedEvent::Unicode { text } => {
                for c in text.chars() {
                    let keysym = keysyms::char_keysym(c).ok_or("bad_command: control character in text")?;
                    out.push(Op::Key { keysym, press: true });
                    out.push(Op::Key { keysym, press: false });
                }
            }
            PlannedEvent::Sleep { ms } => out.push(Op::Sleep { ms: *ms }),
        }
    }
    Ok(out)
}

/// Post `events` through `send` one at a time, keeping `held` up to date
/// (what XTest and the RemoteDesktop portal leave down). Every event is
/// converted first, so a line with an unknown key sends nothing. A key or
/// button going down counts as held before it is sent, so a post cut short
/// still lets go of it: on failure everything held is let go (as a stop
/// does) before the error is returned.
pub fn post_tracked(
    events: &[PlannedEvent],
    held: &mut Held,
    send: &mut dyn FnMut(&Op) -> Result<(), String>,
) -> Result<(), String> {
    let per_event = events
        .iter()
        .map(|e| ops(std::slice::from_ref(e)))
        .collect::<Result<Vec<_>, _>>()?;
    for (e, ops) in events.iter().zip(per_event) {
        let down = matches!(e, PlannedEvent::KeyDown { .. } | PlannedEvent::MouseDown { .. });
        if down {
            held.apply(e);
        }
        if let Err(err) = ops.iter().try_for_each(&mut *send) {
            return Err(match release_tracked(held, Held::let_go_events, send) {
                Ok(_) => err,
                Err(also) => format!("{err}; {also}"),
            });
        }
        if !down {
            held.apply(e);
        }
    }
    Ok(())
}

/// Let go of everything in `held` with the events `events_for` gives
/// (`Held::release_events` or `Held::let_go_events`). Returns the names let
/// go. `held` is cleared either way: retrying a blocked release only repeats.
pub fn release_tracked(
    held: &mut Held,
    events_for: fn(&Held) -> Vec<PlannedEvent>,
    send: &mut dyn FnMut(&Op) -> Result<(), String>,
) -> Result<Vec<String>, String> {
    if held.is_empty() {
        return Ok(Vec::new());
    }
    let names = held.names();
    let events = events_for(held);
    held.clear();
    ops(&events)?
        .iter()
        .try_for_each(send)
        .map_err(|e| format!("input: releasing {} failed: {e}", names.join(", ")))?;
    Ok(names)
}

pub const BACKGROUND_REFUSAL: &str = "bad_command: background mode on Linux acts on elements only (press #N, type #N, focus #N); pointer and keys need drive mode";

/// Background and dry-run input: posts nothing. Drive mode gets a real backend.
pub struct ElementsOnly;

impl Input for ElementsOnly {
    fn name(&self) -> &'static str {
        "at-spi"
    }
    fn post(
        &mut self,
        _events: &[PlannedEvent],
        mode: Mode,
        _target: Option<TargetBinding>,
    ) -> Result<&'static str, String> {
        match mode {
            Mode::Background => Err(BACKGROUND_REFUSAL.into()),
            Mode::Drive => Err("bad_command: drive mode was not set up for this session".into()),
            Mode::DryRun | Mode::Guide => Err("bad_command: this mode posts nothing".into()),
        }
    }
    // It never posts, so it never holds anything.
    fn held(&self) -> Vec<String> {
        Vec::new()
    }
    fn release_all(&mut self) -> Result<Vec<String>, String> {
        Ok(Vec::new())
    }
    fn let_go(&mut self) -> Result<Vec<String>, String> {
        Ok(Vec::new())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn events_to_ops() {
        let ev = vec![
            PlannedEvent::MouseMove { x: 10.5, y: 20.5 },
            PlannedEvent::MouseDown { button: Button::Left },
            PlannedEvent::MouseUp { button: Button::Left },
            PlannedEvent::Scroll { dx: 0, dy: 80 },
            PlannedEvent::KeyDown { key: "ctrl".into() },
            PlannedEvent::KeyUp { key: "ctrl".into() },
            PlannedEvent::Unicode { text: "é\n".into() },
            PlannedEvent::Sleep { ms: 5 },
        ];
        let o = ops(&ev).unwrap();
        assert_eq!(o[0], Op::Motion { x: 10.5, y: 20.5 });
        assert_eq!(o[3], Op::Scroll { x_button: 5, count: 2 });
        assert_eq!(
            o[4],
            Op::Key {
                keysym: 0xffe3,
                press: true
            }
        );
        assert_eq!(
            &o[6..10],
            &[
                Op::Key {
                    keysym: 0xe9,
                    press: true
                },
                Op::Key {
                    keysym: 0xe9,
                    press: false
                },
                Op::Key {
                    keysym: 0xff0d,
                    press: true
                },
                Op::Key {
                    keysym: 0xff0d,
                    press: false
                },
            ]
        );
        assert!(ops(&[PlannedEvent::KeyDown { key: "hyper".into() }]).is_err());
        assert!(ops(&[PlannedEvent::Unicode { text: "\u{7}".into() }]).is_err());
    }

    #[test]
    fn drive_backends_track_what_they_hold_and_let_go_of_it() {
        let mut held = Held::default();
        let mut sent = Vec::new();
        let mut ok = |op: &Op| {
            sent.push(op.clone());
            Ok(())
        };
        let hold = [
            PlannedEvent::KeyDown { key: "ctrl".into() },
            PlannedEvent::MouseMove { x: 5.0, y: 6.0 },
            PlannedEvent::MouseDown { button: Button::Left },
            PlannedEvent::MouseMove { x: 50.0, y: 60.0 },
        ];
        post_tracked(&hold, &mut held, &mut ok).unwrap();
        assert_eq!(held.names(), ["ctrl", "mouse_left"]);
        // A stop goes back to where the button went down, then lets go.
        assert_eq!(
            release_tracked(&mut held, Held::let_go_events, &mut ok).unwrap(),
            ["ctrl", "mouse_left"]
        );
        assert!(held.is_empty());
        assert!(
            release_tracked(&mut held, Held::release_events, &mut ok)
                .unwrap()
                .is_empty()
        );
        assert_eq!(
            sent[4..],
            [
                Op::Motion { x: 5.0, y: 6.0 },
                Op::Button {
                    button: Button::Left,
                    press: false
                },
                Op::Key {
                    keysym: 0xffe3,
                    press: false
                },
            ]
        );

        // An unknown key sends nothing at all.
        sent.clear();
        let bad = [
            PlannedEvent::KeyDown { key: "shift".into() },
            PlannedEvent::KeyDown { key: "hyper".into() },
        ];
        let mut ok = |op: &Op| {
            sent.push(op.clone());
            Ok(())
        };
        assert!(post_tracked(&bad, &mut held, &mut ok).is_err());
        assert!(sent.is_empty() && held.is_empty());

        // Cut short after the key went down: it is let go before the error.
        let mut sent = Vec::new();
        let mut cut = |op: &Op| {
            if matches!(op, Op::Button { press: true, .. }) {
                return Err("input: blocked (test)".to_string());
            }
            sent.push(op.clone());
            Ok(())
        };
        let r = post_tracked(
            &[
                PlannedEvent::KeyDown { key: "shift".into() },
                PlannedEvent::MouseDown { button: Button::Right },
            ],
            &mut held,
            &mut cut,
        );
        assert_eq!(r, Err("input: blocked (test)".into()));
        assert!(held.is_empty());
        assert!(sent.contains(&Op::Key {
            keysym: 0xffe1,
            press: false
        }));
    }

    #[test]
    fn elements_only_holds_nothing() {
        let mut i = ElementsOnly;
        assert!(i.held().is_empty());
        assert_eq!(i.release_all(), Ok(Vec::new()));
        assert_eq!(i.let_go(), Ok(Vec::new()));
    }

    #[test]
    fn background_never_posts_coordinates() {
        let mut i = ElementsOnly;
        let r = i.post(&[PlannedEvent::MouseMove { x: 1.0, y: 1.0 }], Mode::Background, None);
        assert_eq!(r, Err(BACKGROUND_REFUSAL.into()));
        assert!(i.post(&[], Mode::Guide, None).is_err());
    }
}
