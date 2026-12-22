//! Session authentication with the brain (the brain side is
//! `engine/skydive/gateway/auth.py`; the macOS client's is `SessionAuth.swift`).
//!
//! Every brain run has one random token. The brain writes it to
//! `~/.skydive/session-<port>.token` (owner-only). The client proves it knows
//! the token in `session.create`:
//!
//! ```text
//! auth = {nonce: N, proof: hex(HMAC-SHA256(token, "skydive-client:" + N))}
//! ```
//!
//! and the brain answers with `hex(HMAC-SHA256(token, "skydive-brain:" + N))`
//! in `session.created`. The client acts on nothing, and streams nothing,
//! until that proof checks out: a program that took the port first learns
//! nothing and cannot drive the client.

use hmac::{Hmac, KeyInit, Mac};
use sha2::Sha256;
use std::path::{Path, PathBuf};

pub const CLIENT_ROLE: &str = "skydive-client:";
pub const BRAIN_ROLE: &str = "skydive-brain:";

type HmacSha256 = Hmac<Sha256>;

/// 64 lowercase hex characters, as the brain makes them.
pub fn valid_token(token: &str) -> bool {
    token.len() == 64 && token.bytes().all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}

fn mac(token: &str, role: &str, nonce: &str) -> HmacSha256 {
    let mut m = HmacSha256::new_from_slice(token.as_bytes()).expect("HMAC takes a key of any length");
    m.update(role.as_bytes());
    m.update(nonce.as_bytes());
    m
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

fn unhex(s: &str) -> Option<Vec<u8>> {
    if s.len() % 2 != 0 || !s.bytes().all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b)) {
        return None;
    }
    (0..s.len())
        .step_by(2)
        .map(|i| u8::from_str_radix(&s[i..i + 2], 16).ok())
        .collect()
}

/// hex(HMAC-SHA256(token, role + nonce)).
pub fn proof(token: &str, role: &str, nonce: &str) -> String {
    hex(&mac(token, role, nonce).finalize().into_bytes())
}

/// Constant-time check of a proof from the other side.
pub fn verify(token: &str, role: &str, nonce: &str, presented: &str) -> bool {
    match unhex(presented) {
        Some(bytes) if bytes.len() == 32 => mac(token, role, nonce).verify_slice(&bytes).is_ok(),
        _ => false,
    }
}

/// 16 random bytes from the OS as 32 hex characters.
pub fn new_nonce() -> Result<String, String> {
    let mut buf = [0u8; 16];
    getrandom::fill(&mut buf).map_err(|e| format!("no randomness for the session nonce: {e}"))?;
    Ok(hex(&buf))
}

/// The user's home folder: `HOME`, or `USERPROFILE` on Windows.
fn home() -> Option<PathBuf> {
    let var = if cfg!(windows) { "USERPROFILE" } else { "HOME" };
    std::env::var_os(var).filter(|v| !v.is_empty()).map(PathBuf::from)
}

pub fn token_path(home: &Path, port: u16) -> PathBuf {
    home.join(".skydive").join(format!("session-{port}.token"))
}

/// The token the brain on `port` published, or None when the file is missing,
/// not a plain file, not a token, or (on Unix) a symlink, owned by someone
/// other than the owner of the home folder, or readable by others. On Windows
/// the user profile's permissions protect the folder, as for the control file.
pub fn read_token(home: &Path, port: u16) -> Option<String> {
    let path = token_path(home, port);
    let meta = std::fs::symlink_metadata(&path).ok()?;
    if !meta.file_type().is_file() || meta.len() > 200 {
        return None;
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        let dir = std::fs::symlink_metadata(path.parent()?).ok()?;
        let owner = std::fs::metadata(home).ok()?.uid();
        if !dir.is_dir() || dir.uid() != owner || dir.mode() & 0o077 != 0 {
            return None;
        }
        if meta.uid() != owner || meta.mode() & 0o077 != 0 {
            return None;
        }
    }
    let token = std::fs::read_to_string(&path).ok()?.trim().to_string();
    valid_token(&token).then_some(token)
}

/// The port of a brain URL on this machine (a loopback host), or None for a
/// brain elsewhere or a URL that is not ws:// or wss://.
fn loopback_port(url: &str) -> Option<u16> {
    let rest = url.strip_prefix("ws://").or_else(|| url.strip_prefix("wss://"))?;
    let authority = rest.split('/').next()?;
    let (host, port) = match authority.rsplit_once(':') {
        Some((h, p)) => (h, p.parse::<u16>().ok()?),
        None => (authority, 8765),
    };
    let host = host.trim_start_matches('[').trim_end_matches(']');
    let loopback = host == "localhost" || host.parse::<std::net::IpAddr>().is_ok_and(|ip| ip.is_loopback());
    loopback.then_some(port)
}

/// The token for a brain URL: read from the home folder when the brain is on
/// this machine (a loopback address); None for any other host.
pub fn token_for_url(url: &str) -> Option<String> {
    read_token(&home()?, loopback_port(url)?)
}

/// The token a session with the brain at `url` must prove it knows.
/// `explicit` (`--token-file`) wins. A brain elsewhere has no token here:
/// Ok(None), no handshake. A brain on this machine always publishes one, so
/// a loopback URL without a readable token is an error: whatever answers
/// that port is not known to be the brain, and nothing is sent to it.
pub fn session_token(url: &str, explicit: Option<&str>) -> Result<Option<String>, String> {
    session_token_in(home().as_deref(), url, explicit)
}

fn session_token_in(home: Option<&Path>, url: &str, explicit: Option<&str>) -> Result<Option<String>, String> {
    if let Some(token) = explicit {
        return Ok(Some(token.to_string()));
    }
    let Some(port) = loopback_port(url) else {
        return Ok(None);
    };
    home.and_then(|h| read_token(h, port))
        .map(Some)
        .ok_or_else(|| format!("no session token for {url}: is the brain running?"))
}

#[cfg(test)]
mod tests {
    use super::*;

    const TOKEN: &str = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    const NONCE: &str = "0123456789abcdef0123456789abcdef";

    #[test]
    fn proofs_match_the_python_brain_and_the_swift_client() {
        // Pinned in engine/tests/gateway/test_session_auth.py and SessionAuthTests.swift.
        assert_eq!(
            proof(TOKEN, CLIENT_ROLE, NONCE),
            "fee221d0d157ead54daacecd618a3286e7eea897ef3b5f6d62ab1d442ae2ff19"
        );
        assert_eq!(
            proof(TOKEN, BRAIN_ROLE, NONCE),
            "aa3317e0b88462c5c741a80e4d4eefbc6da3e7aa6ac64912451d96a11d491637"
        );
    }

    #[test]
    fn verify_accepts_only_the_right_proof_for_the_right_role() {
        let good = proof(TOKEN, BRAIN_ROLE, NONCE);
        assert!(verify(TOKEN, BRAIN_ROLE, NONCE, &good));
        assert!(!verify(TOKEN, CLIENT_ROLE, NONCE, &good)); // a reflected client proof
        assert!(!verify(&"b".repeat(64), BRAIN_ROLE, NONCE, &good));
        assert!(!verify(TOKEN, BRAIN_ROLE, &format!("{NONCE}00"), &good));
        assert!(!verify(TOKEN, BRAIN_ROLE, NONCE, &good.to_uppercase()));
        assert!(!verify(TOKEN, BRAIN_ROLE, NONCE, &good[..62]));
        assert!(!verify(TOKEN, BRAIN_ROLE, NONCE, ""));
    }

    #[test]
    fn nonces_are_fresh_hex() {
        let (a, b) = (new_nonce().unwrap(), new_nonce().unwrap());
        assert!(a != b && a.len() == 32 && a.bytes().all(|c| c.is_ascii_hexdigit() && !c.is_ascii_uppercase()));
    }

    #[test]
    fn only_loopback_urls_look_for_a_token() {
        assert_eq!(token_for_url("ws://brain.example.com:8765/v1/session"), None);
        assert_eq!(token_for_url("ws://192.168.1.4:8765/v1/session"), None);
        assert_eq!(token_for_url("http://127.0.0.1:8765/v1/session"), None);
    }

    #[test]
    fn a_loopback_brain_without_a_token_fails_closed() {
        let home = std::env::temp_dir().join(format!("skydive-auth-{}", new_nonce().unwrap()));
        let url = "ws://127.0.0.1:8765/v1/session";
        let err = session_token_in(Some(&home), url, None).unwrap_err();
        assert_eq!(err, format!("no session token for {url}: is the brain running?"));
        assert!(session_token_in(None, "ws://localhost:9/v1/session", None).is_err());
        assert!(session_token_in(Some(&home), "ws://[::1]:8765/v1/session", None).is_err());
        // An explicit token wins; a brain elsewhere has no token and no handshake.
        assert_eq!(
            session_token_in(Some(&home), url, Some(TOKEN)).unwrap().as_deref(),
            Some(TOKEN)
        );
        assert_eq!(
            session_token_in(Some(&home), "ws://brain.example.com:8765/v1/session", None).unwrap(),
            None
        );
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let dir = home.join(".skydive");
            std::fs::create_dir_all(&dir).unwrap();
            std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o700)).unwrap();
            std::fs::write(token_path(&home, 8765), TOKEN).unwrap();
            std::fs::set_permissions(token_path(&home, 8765), std::fs::Permissions::from_mode(0o600)).unwrap();
            assert_eq!(
                session_token_in(Some(&home), url, None).unwrap().as_deref(),
                Some(TOKEN)
            );
            std::fs::remove_dir_all(&home).unwrap();
        }
    }

    #[test]
    fn published_token_is_read_only_when_private() {
        let home = std::env::temp_dir().join(format!("skydive-auth-{}", new_nonce().unwrap()));
        let dir = home.join(".skydive");
        std::fs::create_dir_all(&dir).unwrap();
        assert_eq!(read_token(&home, 8765), None); // missing
        std::fs::write(token_path(&home, 8765), format!("{TOKEN}\n")).unwrap();
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let set = |p: &Path, mode: u32| std::fs::set_permissions(p, std::fs::Permissions::from_mode(mode)).unwrap();
            set(&dir, 0o700);
            set(&token_path(&home, 8765), 0o600);
            assert_eq!(read_token(&home, 8765).as_deref(), Some(TOKEN));
            set(&token_path(&home, 8765), 0o644);
            assert_eq!(read_token(&home, 8765), None); // readable by others
            set(&token_path(&home, 8765), 0o600);
            set(&dir, 0o755);
            assert_eq!(read_token(&home, 8765), None); // folder others can reach
            set(&dir, 0o700);
            std::fs::remove_file(token_path(&home, 8765)).unwrap();
            let real = dir.join("real.token");
            std::fs::write(&real, TOKEN).unwrap();
            set(&real, 0o600);
            std::os::unix::fs::symlink(&real, token_path(&home, 8765)).unwrap();
            assert_eq!(read_token(&home, 8765), None); // symlink
        }
        std::fs::write(dir.join("session-9000.token"), "not a token\n").unwrap();
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            std::fs::set_permissions(dir.join("session-9000.token"), std::fs::Permissions::from_mode(0o600)).unwrap();
        }
        assert_eq!(read_token(&home, 9000), None);
        std::fs::remove_dir_all(&home).unwrap();
    }
}
