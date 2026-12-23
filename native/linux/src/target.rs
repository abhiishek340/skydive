//! `--private NAME` to one app instance (pid plus /proc start time).
//!
//! Candidates are the processes that own a top-level window (X11) or an
//! AT-SPI application (both sessions). NAME matches the process name
//! (/proc/PID/comm), its executable's file name, its X11 WM_CLASS or its
//! AT-SPI application name, case-insensitively; `pid:N` names one process.
//! More than one instance is refused: the user must pick one.

use skydive_client_core::privacy::TargetBinding;

#[derive(Debug, Clone, PartialEq)]
pub struct Candidate {
    pub binding: TargetBinding,
    pub names: Vec<String>,
}

pub fn resolve(query: &str, candidates: &[Candidate]) -> Result<TargetBinding, String> {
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
        [one] => Ok(*one),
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
            resolve("GEdit", &list),
            Ok(TargetBinding {
                pid: 10,
                start_time: 100
            })
        );
        assert_eq!(resolve("org.gnome.gedit", &list).unwrap().pid, 10);
        assert!(resolve("firefox", &list).unwrap_err().contains("2 running instances"));
        assert_eq!(resolve("pid:30", &list).unwrap().pid, 30);
        assert!(resolve("pid:99", &list).is_err());
        assert!(resolve("pid:x", &list).is_err());
        assert!(resolve("vim", &list).is_err());
        assert!(resolve(" ", &list).is_err());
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
                assert_eq!(resolve(&q, &one).map(|b| b.pid), Ok(4242), "{q:?} names {names:?}");
            }
            for q in strs(&app["not"]) {
                assert!(resolve(&q, &one).is_err(), "{q:?} does not name {names:?}");
            }
        }
    }
}
