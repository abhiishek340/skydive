//! Shared core of the SkyDive Windows and Linux clients.
//!
//! Everything here is OS-neutral and runs on any machine: the wire protocol,
//! the session, the command grammar and event planning, the safety and
//! privacy rules, and fake OS backends. The `skydive-windows` and
//! `skydive-linux` crates add the real capture, accessibility and input
//! backends behind the traits in [`backend`].

pub mod auth;
pub mod backend;
pub mod cli;
pub mod displays;
pub mod fakes;
pub mod frame_gate;
pub mod interrupt;
pub mod lines;
pub mod media;
pub mod never_touch;
pub mod open;
pub mod overlay;
pub mod plan;
pub mod privacy;
pub mod protocol;
pub mod runner;
pub mod safety;
pub mod secure;
pub mod session;
pub mod transport;
pub mod wire;

pub use session::{Client, ClientConfig};
