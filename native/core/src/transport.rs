//! The WebSocket to the brain, and an in-memory pair for tests.
//!
//! The skeleton speaks plain `ws://` to a brain on this machine only
//! (127.0.0.1, ::1 or localhost). A remote brain over `wss://` is a later,
//! opt-in step.

use std::io::ErrorKind;
use std::net::{SocketAddr, TcpStream, ToSocketAddrs};
use std::sync::mpsc::{Receiver, RecvTimeoutError, Sender, channel};
use std::time::Duration;

use tungstenite::{Message, WebSocket};

use crate::protocol::SESSION_PATH;

#[derive(Debug, Clone, PartialEq)]
pub enum Incoming {
    Text(String),
    Binary(Vec<u8>),
    Closed,
}

pub trait Transport {
    fn send_text(&mut self, text: String) -> Result<(), String>;
    fn send_binary(&mut self, bytes: Vec<u8>) -> Result<(), String>;
    /// None when nothing arrived within `timeout`.
    fn recv(&mut self, timeout: Duration) -> Result<Option<Incoming>, String>;
}

/// Parse `ws://HOST:PORT/v1/session` and refuse anything that is not loopback.
pub fn loopback_addr(url: &str) -> Result<SocketAddr, String> {
    let rest = url
        .strip_prefix("ws://")
        .ok_or("only ws:// to a local brain is supported")?;
    let (authority, path) = rest
        .split_once('/')
        .map(|(a, p)| (a, format!("/{p}")))
        .unwrap_or((rest, String::new()));
    if path != SESSION_PATH {
        return Err(format!("brain URL must end in {SESSION_PATH}"));
    }
    if authority.contains('@') {
        return Err("no credentials in the brain URL".into());
    }
    let addrs: Vec<SocketAddr> = authority
        .to_socket_addrs()
        .map_err(|e| format!("bad brain address: {e}"))?
        .collect();
    let addr = addrs.first().copied().ok_or("bad brain address")?;
    if !addrs.iter().all(|a| a.ip().is_loopback()) {
        return Err("the brain must be on this machine (loopback)".into());
    }
    Ok(addr)
}

pub struct WsTransport {
    ws: WebSocket<TcpStream>,
}

impl WsTransport {
    pub fn connect(url: &str, timeout: Duration) -> Result<Self, String> {
        let addr = loopback_addr(url)?;
        let stream = TcpStream::connect_timeout(&addr, timeout).map_err(|e| format!("cannot reach the brain: {e}"))?;
        stream.set_nodelay(true).ok();
        stream.set_read_timeout(Some(timeout)).map_err(|e| e.to_string())?;
        // A brain that stops reading (stuck, or a debugger) must not hang the
        // client in a write forever: the run ends with a clear error instead.
        stream
            .set_write_timeout(Some(WRITE_TIMEOUT))
            .map_err(|e| e.to_string())?;
        let (ws, _resp) = tungstenite::client::client(url, stream).map_err(|e| format!("handshake failed: {e}"))?;
        Ok(WsTransport { ws })
    }
}

/// How long one write to the brain may block before the run gives up.
pub const WRITE_TIMEOUT: Duration = Duration::from_secs(10);

/// A failed write, in words: a brain that went away or stopped reading.
fn send_error(e: tungstenite::Error) -> String {
    match e {
        tungstenite::Error::Io(e) if matches!(e.kind(), ErrorKind::WouldBlock | ErrorKind::TimedOut) => format!(
            "the brain stopped reading for {} s (busy or stuck)",
            WRITE_TIMEOUT.as_secs()
        ),
        e if peer_left(&e) => "the brain went away".into(),
        e => e.to_string(),
    }
}

impl Transport for WsTransport {
    fn send_text(&mut self, text: String) -> Result<(), String> {
        self.ws.send(Message::text(text)).map_err(send_error)
    }
    fn send_binary(&mut self, bytes: Vec<u8>) -> Result<(), String> {
        self.ws.send(Message::binary(bytes)).map_err(send_error)
    }
    fn recv(&mut self, timeout: Duration) -> Result<Option<Incoming>, String> {
        self.ws
            .get_mut()
            .set_read_timeout(Some(timeout.max(Duration::from_millis(1))))
            .map_err(|e| e.to_string())?;
        loop {
            return match self.ws.read() {
                Ok(Message::Text(t)) => Ok(Some(Incoming::Text(t.as_str().to_string()))),
                Ok(Message::Binary(b)) => Ok(Some(Incoming::Binary(b.to_vec()))),
                // The brain says why it refused a session (wrong proof, a
                // never-touch app): the user sees that, not a bare close.
                Ok(Message::Close(Some(f))) if !f.reason.trim().is_empty() => {
                    Err(format!("brain closed the session: {}", f.reason.trim()))
                }
                Ok(Message::Close(_)) => Ok(Some(Incoming::Closed)),
                Ok(_) => continue, // ping/pong: tungstenite answers on the next write
                Err(tungstenite::Error::Io(e)) if matches!(e.kind(), ErrorKind::WouldBlock | ErrorKind::TimedOut) => {
                    Ok(None)
                }
                Err(e) if peer_left(&e) => Ok(Some(Incoming::Closed)),
                // A brain that exits without a close frame: Windows reports the
                // socket as reset ("forcibly closed"), other systems as EOF.
                // Either way the brain went away; say so, not the socket error.
                Err(tungstenite::Error::Io(e)) if is_gone(e.kind()) => Ok(Some(Incoming::Closed)),
                Err(e) => Err(e.to_string()),
            };
        }
    }
}

/// One end of an in-memory connection.
pub struct MemTransport {
    tx: Sender<Incoming>,
    rx: Receiver<Incoming>,
}

/// (client end, brain end).
pub fn mem_pair() -> (MemTransport, MemTransport) {
    let (a_tx, a_rx) = channel();
    let (b_tx, b_rx) = channel();
    (MemTransport { tx: a_tx, rx: b_rx }, MemTransport { tx: b_tx, rx: a_rx })
}

impl Transport for MemTransport {
    fn send_text(&mut self, text: String) -> Result<(), String> {
        self.tx.send(Incoming::Text(text)).map_err(|_| "peer gone".into())
    }
    fn send_binary(&mut self, bytes: Vec<u8>) -> Result<(), String> {
        self.tx.send(Incoming::Binary(bytes)).map_err(|_| "peer gone".into())
    }
    fn recv(&mut self, timeout: Duration) -> Result<Option<Incoming>, String> {
        match self.rx.recv_timeout(timeout) {
            Ok(m) => Ok(Some(m)),
            Err(RecvTimeoutError::Timeout) => Ok(None),
            Err(RecvTimeoutError::Disconnected) => Ok(Some(Incoming::Closed)),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_loopback_brains() {
        assert!(loopback_addr("ws://127.0.0.1:8765/v1/session").is_ok());
        assert!(loopback_addr("ws://[::1]:8765/v1/session").is_ok());
        assert!(loopback_addr("ws://10.0.0.2:8765/v1/session").is_err());
        assert!(loopback_addr("ws://8.8.8.8:80/v1/session").is_err());
        assert!(loopback_addr("wss://127.0.0.1:8765/v1/session").is_err());
        assert!(loopback_addr("ws://127.0.0.1:8765/other").is_err());
        let with_credentials = format!("ws://user{}127.0.0.1:8765/v1/session", '@');
        assert!(loopback_addr(&with_credentials).is_err());
    }
}

/// The brain closed the connection or exited (with or without a close frame).
fn peer_left(e: &tungstenite::Error) -> bool {
    use tungstenite::error::ProtocolError;
    match e {
        tungstenite::Error::ConnectionClosed | tungstenite::Error::AlreadyClosed => true,
        tungstenite::Error::Protocol(ProtocolError::ResetWithoutClosingHandshake) => true,
        tungstenite::Error::Io(e) => is_gone(e.kind()),
        _ => false,
    }
}

/// The peer went away without a WebSocket close frame.
fn is_gone(kind: ErrorKind) -> bool {
    matches!(
        kind,
        ErrorKind::ConnectionReset | ErrorKind::ConnectionAborted | ErrorKind::BrokenPipe | ErrorKind::UnexpectedEof
    )
}

#[cfg(test)]
mod gone_tests {
    use super::*;

    #[test]
    fn a_reset_or_eof_means_the_brain_went_away() {
        for k in [
            ErrorKind::ConnectionReset,
            ErrorKind::ConnectionAborted,
            ErrorKind::BrokenPipe,
            ErrorKind::UnexpectedEof,
        ] {
            assert!(is_gone(k), "{k:?}");
        }
        for k in [ErrorKind::WouldBlock, ErrorKind::TimedOut, ErrorKind::PermissionDenied] {
            assert!(!is_gone(k), "{k:?}");
        }
    }

    #[test]
    fn a_failed_write_says_whether_the_brain_left_or_stalled() {
        let io = |k: ErrorKind| tungstenite::Error::Io(std::io::Error::from(k));
        assert_eq!(send_error(io(ErrorKind::BrokenPipe)), "the brain went away");
        assert_eq!(send_error(tungstenite::Error::ConnectionClosed), "the brain went away");
        let reset = tungstenite::error::ProtocolError::ResetWithoutClosingHandshake;
        assert_eq!(send_error(tungstenite::Error::Protocol(reset)), "the brain went away");
        assert_eq!(
            send_error(io(ErrorKind::WouldBlock)),
            "the brain stopped reading for 10 s (busy or stuck)"
        );
        assert_eq!(
            send_error(io(ErrorKind::TimedOut)),
            send_error(io(ErrorKind::WouldBlock))
        );
    }
}
