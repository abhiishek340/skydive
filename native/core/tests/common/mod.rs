//! The real Python brain for client tests: `native/scripts/fake_brain.py`
//! with a scripted model, on a loopback port. No model, no key, no network.
//!
//! Runs when SKYDIVE_PYTHON points at a Python with the brain installed
//! (`make test-clients` sets it); `start` returns None otherwise and the
//! test skips.

#![allow(dead_code)] // each test binary uses a different part

use std::io::{BufRead, BufReader};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::{Duration, Instant};

pub struct FakeBrain {
    pub token: String,
    pub port: u16,
    pub url: String,
    child: Child,
    data: PathBuf,
}

impl FakeBrain {
    /// Stop the brain the way the app does (its stdin closes) and wait for it.
    pub fn stop(mut self) {
        self.shut_down();
    }

    fn shut_down(&mut self) {
        drop(self.child.stdin.take()); // the script exits when stdin closes
        let deadline = Instant::now() + Duration::from_secs(3);
        while Instant::now() < deadline && !matches!(self.child.try_wait(), Ok(Some(_))) {
            std::thread::sleep(Duration::from_millis(20));
        }
        if !matches!(self.child.try_wait(), Ok(Some(_))) {
            let _ = self.child.kill();
            let _ = self.child.wait();
        }
        let _ = std::fs::remove_dir_all(&self.data);
    }
}

impl Drop for FakeBrain {
    fn drop(&mut self) {
        self.shut_down();
    }
}

pub fn repo() -> PathBuf {
    // No canonicalize: on Windows it yields a \\?\ path some tools reject.
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("..").join("..")
}

/// How to start the brain. The default plays the first-run demo (`fake:demo`).
#[derive(Default, Clone)]
pub struct BrainOpts<'a> {
    /// The scripted model's replies, one per turn separated by a line `---`
    /// (the last repeats; every task starts from the first).
    pub script: Option<&'a str>,
    /// A provider other than the scripted one, e.g. one that needs a key.
    pub provider: Option<&'a str>,
    /// Apps no input may reach.
    pub never_touch: Vec<&'a str>,
    /// Apps whose per-app policy denies every input (`[app_policy.APP]`).
    pub deny_apps: Vec<&'a str>,
    /// Listen here (a restart on the port the client knows); 0: any free port.
    pub port: u16,
    /// Extra environment for the brain process.
    pub env: Vec<(&'a str, String)>,
}

static BRAINS: AtomicUsize = AtomicUsize::new(0);

/// The fake brain playing the demo.
pub fn brain() -> Option<FakeBrain> {
    start(BrainOpts::default())
}

/// The fake brain with the scripted model replying `script`.
pub fn scripted(script: &str) -> Option<FakeBrain> {
    start(BrainOpts {
        script: Some(script),
        ..Default::default()
    })
}

pub fn start(opts: BrainOpts) -> Option<FakeBrain> {
    let Ok(python) = std::env::var("SKYDIVE_PYTHON") else {
        eprintln!("skipped: set SKYDIVE_PYTHON to a Python with the brain installed");
        return None;
    };
    let root = repo();
    // One folder per brain: tests in one binary run in parallel.
    let n = BRAINS.fetch_add(1, Ordering::SeqCst);
    let data = root
        .join(".scratch/fake-brain")
        .join(format!("{}-{n}", std::process::id()));
    std::fs::create_dir_all(&data).unwrap();
    let mut cmd = Command::new(python);
    cmd.arg(root.join("native/scripts/fake_brain.py"))
        .arg("--data-dir")
        .arg(&data)
        .arg("--port")
        .arg(opts.port.to_string());
    if let Some(text) = opts.script {
        let path = data.join("script.txt");
        std::fs::write(&path, text).unwrap();
        cmd.arg("--provider")
            .arg("fake:scripted")
            .env("SKYDIVE_FAKE_SCRIPT_FILE", &path);
    }
    if let Some(provider) = opts.provider {
        cmd.arg("--provider").arg(provider);
    }
    for app in &opts.never_touch {
        cmd.arg("--never-touch").arg(app);
    }
    for app in &opts.deny_apps {
        cmd.arg("--deny-app").arg(app);
    }
    for (k, v) in &opts.env {
        cmd.env(k, v);
    }
    cmd.current_dir(&root)
        .env_remove("OPENAI_API_KEY")
        .env_remove("ANTHROPIC_API_KEY")
        .env_remove("CLAUDE_API_KEY")
        .env_remove("GEMINI_API_KEY")
        .env_remove("GOOGLE_API_KEY")
        .env_remove("OPENROUTER_API_KEY")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::inherit());
    // A restart on a fixed port may find it still held for a moment by the
    // brain that just exited: try again for up to 3 s.
    let mut tries = if opts.port == 0 { 1 } else { 30 };
    let (child, line) = loop {
        let mut child = cmd.spawn().expect("start the fake brain");
        let mut line = String::new();
        BufReader::new(child.stdout.take().unwrap())
            .read_line(&mut line)
            .unwrap();
        tries -= 1;
        if !line.is_empty() || tries == 0 {
            break (child, line);
        }
        let _ = child.wait();
        std::thread::sleep(Duration::from_millis(100));
    };
    let (port, token) = line
        .trim()
        .strip_prefix("PORT ")
        .and_then(|rest| rest.split_once(" TOKEN "))
        .unwrap_or_else(|| panic!("fake brain said {line:?}"));
    let port: u16 = port.parse().unwrap();
    Some(FakeBrain {
        token: token.to_string(),
        port,
        url: format!("ws://127.0.0.1:{port}/v1/session"),
        child,
        data,
    })
}
