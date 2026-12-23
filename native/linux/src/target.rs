//! `--private NAME` to one app instance (pid plus /proc start time).
//!
//! Candidates are the processes that own a top-level window (X11) or an
//! AT-SPI application (both sessions). NAME matches the process name
//! (/proc/PID/comm), its executable's file name, its X11 WM_CLASS or its
//! AT-SPI application name, case-insensitively; `pid:N` names one process.
//! More than one instance is refused: the user must pick one.

use skydive_client_core::backend::FrontApp;
use skydive_client_core::never_touch::AppNames;
use skydive_client_core::privacy::TargetBinding;

#[derive(Debug, Clone, PartialEq)]
pub struct Candidate {
    pub binding: TargetBinding,
    pub names: Vec<String>,
}

/// The name a session reports for an app: its first name that is not blank
/// (process names come first: crate::proc::ordered_names).
fn app_name(names: &[String]) -> Option<String> {
    names
        .iter()
        .map(|n| n.trim())
        .find(|n| !n.is_empty())
        .map(str::to_string)
}

/// The app in front for `client.state`: the process of the active window
/// (`pid`, from `_NET_WM_PID`) with its names (process names, then
/// WM_CLASS), named as `--private` names it. No pid or no start time: no
/// instance, so it is never the Private-mode target.
pub fn front_app(pid: Option<u32>, names: Vec<String>, start_time: &dyn Fn(u32) -> Option<u64>) -> Option<FrontApp> {
    Some(FrontApp {
        name: app_name(&names)?,
        binding: pid.and_then(|pid| {
            Some(TargetBinding {
                pid,
                start_time: start_time(pid)?,
            })
        }),
        // Every name, for the never-touch list (a WM_CLASS names it too).
        names: AppNames { names, image: None },
        title: None,
    })
}

/// A window title from its `_NET_WM_NAME` (UTF-8, invalid bytes replaced),
/// for `client.state.window_title` (P-14); None when empty. The session
/// cleans it and sends it only as privacy::title_for_wire allows.
pub fn window_title(utf8: &[u8]) -> Option<String> {
    let text = String::from_utf8_lossy(utf8);
    let text = text.trim_end_matches('\0');
    (!text.is_empty()).then(|| text.to_string())
}

/// The instance `--private QUERY` names, with the app's name the session
/// reports as `target_app` (its first name, not the text typed: P-32).
pub fn resolve(query: &str, candidates: &[Candidate]) -> Result<(TargetBinding, String), String> {
    let q = query.trim();
    if q.is_empty() {
        return Err("--private needs an app name".into());
    }
    let mut hits: Vec<TargetBinding> = Vec::new();
    if let Some(pid) = q.strip_prefix("pid:") {
        let pid: u32 = pid.parse().map_err(|_| "pid:N needs a number")?;
        hits.extend(candidates.iter().filter(|c| c.binding.pid == pid).map(|c| c.binding));
    } else {
        let q = q.to_lowercase();
        hits.extend(
            candidates
                .iter()
                .filter(|c| c.names.iter().any(|n| n.trim().to_lowercase() == q))
                .map(|c| c.binding),
        );
    }
    hits.dedup();
    hits.sort_by_key(|b| (b.pid, b.start_time));
    hits.dedup();
    match hits.as_slice() {
        [one] => {
            let name = candidates
                .iter()
                .find(|c| c.binding == *one)
                .and_then(|c| app_name(&c.names))
                .unwrap_or_else(|| q.to_string());
            Ok((*one, name))
        }
        [] => Err(format!(
            "--private {q}: no app with a window or accessibility tree has that name"
        )),
        many => Err(format!(
            "--private {q}: {} running instances; pick one with --private pid:N ({})",
            many.len(),
            many.iter().map(|b| b.pid.to_string()).collect::<Vec<_>>().join(", ")
        )),
    }
}

/// Merge candidates of the same instance, keeping every name.
pub fn merge(mut list: Vec<Candidate>) -> Vec<Candidate> {
    let mut out: Vec<Candidate> = Vec::new();
    list.sort_by_key(|c| (c.binding.pid, c.binding.start_time));
    for c in list {
        match out.last_mut() {
            Some(last) if last.binding == c.binding => {
                for n in c.names {
                    if !last.names.contains(&n) {
                        last.names.push(n);
                    }
                }
            }
            _ => out.push(c),
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    fn c(pid: u32, names: &[&str]) -> Candidate {
        Candidate {
            binding: TargetBinding {
                pid,
                start_time: pid as u64 * 10,
            },
            names: names.iter().map(|s| s.to_string()).collect(),
        }
    }

    #[test]
    fn resolves_one_instance_and_refuses_ambiguity() {
        let list = merge(vec![
            c(10, &["gedit"]),
            c(10, &["org.gnome.gedit", "gedit"]),
            c(20, &["firefox"]),
            c(30, &["firefox"]),
        ]);
        assert_eq!(list.len(), 3);
        assert_eq!(list[0].names, vec!["gedit", "org.gnome.gedit"]);
        assert_eq!(
            resolve("GEdit", &list).map(|(b, _)| b),
            Ok(TargetBinding {
                pid: 10,
                start_time: 100
            })
        );
        assert_eq!(resolve("org.gnome.gedit", &list).unwrap().0.pid, 10);
        assert!(resolve("firefox", &list).unwrap_err().contains("2 running instances"));
        assert_eq!(resolve("pid:30", &list).unwrap().0.pid, 30);
        assert!(resolve("pid:99", &list).is_err());
        assert!(resolve("pid:x", &list).is_err());
        assert!(resolve("vim", &list).is_err());
        assert!(resolve(" ", &list).is_err());
    }

    /// P-32: the session reports the bound app by its first name (comm, or
    /// the exe file name: proc::ordered_names), whatever named it: a
    /// WM_CLASS, an AT-SPI name, other case or `pid:N`.
    #[test]
    fn the_target_is_named_by_its_process_name_whatever_was_typed() {
        let list = merge(vec![
            c(10, &["firefox", "firefox", "Navigator", "firefox"]),
            c(10, &["firefox", "Mozilla Firefox"]),
            c(20, &["gnome-terminal-server", "gnome-terminal-", "Gnome-terminal"]),
            c(30, &[" ", "Org.example.Tool"]),
        ]);
        for q in [
            "firefox",
            "FIREFOX",
            "Navigator",
            " navigator ",
            "Mozilla Firefox",
            "pid:10",
        ] {
            assert_eq!(resolve(q, &list).map(|(_, n)| n), Ok("firefox".to_string()), "{q:?}");
        }
        for q in ["gnome-terminal-", "Gnome-Terminal", "pid:20"] {
            assert_eq!(
                resolve(q, &list).map(|(_, n)| n),
                Ok("gnome-terminal-server".to_string()),
                "{q:?}"
            );
        }
        // No process name read: the first name it has.
        assert_eq!(resolve("pid:30", &list).unwrap().1, "Org.example.Tool");
        let nameless = [c(40, &[])];
        assert_eq!(
            resolve("pid:40", &nameless).unwrap().1,
            "pid:40",
            "nothing better known"
        );
    }

    /// The app in front (X11 `_NET_ACTIVE_WINDOW`) for `client.state`: its
    /// first name, as for `--private`.
    #[test]
    fn the_app_in_front_is_named_as_private_names_it() {
        let start = |pid: u32| (pid != 9).then_some(pid as u64 * 10);
        let names = |v: &[&str]| v.iter().map(|s| s.to_string()).collect::<Vec<_>>();
        assert_eq!(
            front_app(Some(7), names(&["gedit", "gedit", "org.gnome.gedit"]), &start),
            Some(FrontApp {
                binding: Some(TargetBinding { pid: 7, start_time: 70 }),
                name: "gedit".into(),
                // Every name goes along, for the never-touch list.
                names: AppNames {
                    names: names(&["gedit", "gedit", "org.gnome.gedit"]),
                    image: None
                },
                title: None,
            })
        );
        // No _NET_WM_PID: named by WM_CLASS, no instance (never the target).
        let xterm = front_app(None, names(&["", "xterm", "XTerm"]), &start).unwrap();
        assert_eq!((xterm.binding, xterm.name.as_str()), (None, "xterm"));
        assert_eq!(front_app(Some(9), names(&["vim"]), &start).unwrap().binding, None);
        assert_eq!(front_app(Some(7), names(&[" ", ""]), &start), None);
        assert_eq!(front_app(None, Vec::new(), &start), None);
    }

    /// P-14: the active window's `_NET_WM_NAME`.
    #[test]
    fn window_title_reads_net_wm_name() {
        assert_eq!(
            window_title("Anna Lee - Signal".as_bytes()).as_deref(),
            Some("Anna Lee - Signal")
        );
        assert_eq!(window_title(b"Zo\xc3\xab\0").as_deref(), Some("Zoë"), "a trailing NUL");
        assert_eq!(window_title(b"A\xffB").as_deref(), Some("A\u{FFFD}B"), "invalid UTF-8");
        assert_eq!(window_title(b""), None);
        assert_eq!(window_title(b"\0"), None);
    }

    /// spec/app-name-vectors.json, shared with `skydive run`'s reader of the
    /// app in front (engine/skydive/policy/front_app.py).
    fn vectors() -> serde_json::Value {
        let mut dir = std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR"));
        loop {
            let p = dir.join("spec/app-name-vectors.json");
            if p.is_file() {
                return serde_json::from_str(&std::fs::read_to_string(p).unwrap()).unwrap();
            }
            assert!(dir.pop(), "spec/app-name-vectors.json not found");
        }
    }

    #[test]
    fn names_apps_as_the_shared_vectors_say() {
        let apps = vectors()["linux"]["apps"].as_array().unwrap().clone();
        assert!(!apps.is_empty());
        let strs = |v: &serde_json::Value| -> Vec<String> {
            v.as_array()
                .unwrap()
                .iter()
                .map(|s| s.as_str().unwrap().to_string())
                .collect()
        };
        for app in apps {
            let names = strs(&app["names"]);
            let one = [Candidate {
                binding: TargetBinding {
                    pid: 4242,
                    start_time: 1,
                },
                names: names.clone(),
            }];
            for q in strs(&app["names_it"]) {
                assert_eq!(resolve(&q, &one).map(|(b, _)| b.pid), Ok(4242), "{q:?} names {names:?}");
            }
            for q in strs(&app["not"]) {
                assert!(resolve(&q, &one).is_err(), "{q:?} does not name {names:?}");
            }
        }
    }
}
