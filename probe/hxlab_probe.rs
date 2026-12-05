//! hxlab probe: a local log of crashes and command use for hxlab test builds.
//!
//! Added to the build by hxlab; it is not part of upstream Helix. Nothing leaves the machine: events are
//! appended as JSON lines to `$XDG_STATE_HOME/hxlab/log/YYYY-MM.jsonl`. `HXLAB_LOG` sets the level:
//! `off`, `crashes` (the default) or `usage`. No file contents or paths are recorded.

use std::collections::HashMap;
use std::fs::OpenOptions;
use std::io::Write;
use std::path::PathBuf;
use std::sync::{Mutex, OnceLock};
use std::time::{Instant, SystemTime, UNIX_EPOCH};

const FLUSH_SECS: u64 = 60;

#[derive(Clone, Copy, PartialEq, PartialOrd)]
enum Level {
    Off,
    Crashes,
    Usage,
}

struct Probe {
    level: Level,
    started: Instant,
    counts: Mutex<(HashMap<String, u32>, Instant)>,
}

static PROBE: OnceLock<Probe> = OnceLock::new();

fn level_from_env() -> Level {
    match std::env::var("HXLAB_LOG").as_deref() {
        Ok("off") => Level::Off,
        Ok("usage") => Level::Usage,
        _ => Level::Crashes,
    }
}

/// Start the probe: record the session start and install a panic hook that chains the existing one.
pub fn init() {
    let probe = PROBE.get_or_init(|| Probe {
        level: level_from_env(),
        started: Instant::now(),
        counts: Mutex::new((HashMap::new(), Instant::now())),
    });
    if probe.level == Level::Off {
        return;
    }
    let flag = std::env::args()
        .nth(1)
        .filter(|a| a.starts_with('-'))
        .unwrap_or_default();
    event(
        "start",
        &[
            ("flag", json_str(&flag)),
            ("version", json_str(env!("CARGO_PKG_VERSION"))),
        ],
    );
    let previous = std::panic::take_hook();
    std::panic::set_hook(Box::new(move |info| {
        let msg = info
            .payload()
            .downcast_ref::<&str>()
            .map(|s| s.to_string())
            .or_else(|| info.payload().downcast_ref::<String>().cloned())
            .unwrap_or_default();
        let loc = info
            .location()
            .map(|l| format!("{}:{}", l.file(), l.line()))
            .unwrap_or_default();
        let bt = std::backtrace::Backtrace::force_capture().to_string();
        let bt: String = bt.chars().take(8000).collect();
        flush_counts();
        event(
            "panic",
            &[
                ("msg", json_str(&msg)),
                ("loc", json_str(&loc)),
                ("bt", json_str(&bt)),
            ],
        );
        previous(info);
    }));
}

/// Record the end of the session.
pub fn finish(code: i32) {
    let Some(probe) = PROBE.get() else { return };
    if probe.level == Level::Off {
        return;
    }
    flush_counts();
    let secs = probe.started.elapsed().as_secs();
    event(
        "end",
        &[("code", code.to_string()), ("secs", secs.to_string())],
    );
}

/// Count one use of a command; counts are written at most once a minute and at exit.
pub fn record_command(name: &str) {
    let Some(probe) = PROBE.get() else { return };
    if probe.level < Level::Usage {
        return;
    }
    let due = {
        let Ok(mut guard) = probe.counts.lock() else { return };
        *guard.0.entry(name.to_string()).or_insert(0) += 1;
        guard.1.elapsed().as_secs() >= FLUSH_SECS
    };
    if due {
        flush_counts();
    }
}

fn flush_counts() {
    let Some(probe) = PROBE.get() else { return };
    let counts = {
        let Ok(mut guard) = probe.counts.lock() else { return };
        guard.1 = Instant::now();
        std::mem::take(&mut guard.0)
    };
    if counts.is_empty() {
        return;
    }
    let body = counts
        .iter()
        .map(|(k, v)| format!("{}:{}", json_str(k), v))
        .collect::<Vec<_>>()
        .join(",");
    event("cmds", &[("counts", format!("{{{body}}}"))]);
}

fn event(kind: &str, fields: &[(&str, String)]) {
    let now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);
    let mut line = format!(
        "{{\"t\":{now},\"ev\":{},\"ch\":{},\"b\":{},\"pid\":{}",
        json_str(kind),
        json_str(option_env!("HXLAB_CHANNEL").unwrap_or("")),
        json_str(option_env!("HXLAB_BUILD").unwrap_or("")),
        std::process::id()
    );
    for (k, v) in fields {
        line.push_str(&format!(",{}:{}", json_str(k), v));
    }
    line.push_str("}\n");
    let Some(path) = log_path(now) else { return };
    if let Some(dir) = path.parent() {
        let _ = std::fs::create_dir_all(dir);
    }
    if let Ok(mut f) = OpenOptions::new().create(true).append(true).open(path) {
        let _ = f.write_all(line.as_bytes()); // one write per line keeps concurrent sessions intact
    }
}

fn log_path(unix_secs: u64) -> Option<PathBuf> {
    let base = match std::env::var_os("XDG_STATE_HOME") {
        Some(dir) if !dir.is_empty() => PathBuf::from(dir),
        _ => PathBuf::from(std::env::var_os("HOME")?).join(".local/state"),
    };
    let (y, m) = year_month(unix_secs);
    Some(base.join("hxlab/log").join(format!("{y:04}-{m:02}.jsonl")))
}

/// Civil year and month from a Unix timestamp (Howard Hinnant's days-to-civil algorithm).
fn year_month(unix_secs: u64) -> (i64, u32) {
    let z = (unix_secs / 86_400) as i64 + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let m = if mp < 10 { mp + 3 } else { mp - 9 } as u32;
    let y = yoe + era * 400 + i64::from(m <= 2);
    (y, m)
}

fn json_str(s: &str) -> String {
    let mut out = String::with_capacity(s.len() + 2);
    out.push('"');
    for c in s.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out.push('"');
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn year_month_of_known_dates() {
        assert_eq!(year_month(0), (1970, 1));
        assert_eq!(year_month(1_764_892_800), (2025, 12)); // 2025-12-05
        assert_eq!(year_month(1_709_164_800), (2024, 2)); // 2024-02-29
    }

    #[test]
    fn json_strings_are_escaped() {
        assert_eq!(json_str("a\"b\\c\n"), "\"a\\\"b\\\\c\\n\"");
    }
}
