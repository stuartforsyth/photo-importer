//! Persistent settings at `~/.config/photo-importer/settings.json` — the same
//! file and format the Python version uses, so either can read the other's.

use std::fs;
use std::io;
use std::path::{Path, PathBuf};

use serde_json::{Map, Value, json};

pub const DEFAULT_PATTERN: &str =
    "{year}/{month}-{day}/{year}{month}{day}_{hour}{minute}{second}_{original}";

/// Optional separate destination folder for one stream (RAW / Video). When
/// enabled, that stream goes to `destination` with the main rename pattern.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct StreamRoute {
    pub enabled: bool,
    pub destination: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AppSettings {
    pub destination: String,
    pub pattern: String,
    pub move_mode: bool,
    pub raw: StreamRoute,
    pub video: StreamRoute,
}

impl Default for AppSettings {
    fn default() -> Self {
        Self {
            destination: String::new(),
            pattern: DEFAULT_PATTERN.to_string(),
            move_mode: false,
            raw: StreamRoute::default(),
            video: StreamRoute::default(),
        }
    }
}

pub fn config_path() -> PathBuf {
    let home = std::env::var_os("HOME")
        .map(PathBuf::from)
        .unwrap_or_default();
    home.join(".config/photo-importer/settings.json")
}

pub fn load() -> AppSettings {
    load_from(&config_path())
}

pub fn save(settings: &AppSettings) -> io::Result<()> {
    save_to(&config_path(), settings)
}

/// Missing, unreadable or malformed files give defaults; a missing or
/// wrong-typed field falls back to its own default.
pub fn load_from(path: &Path) -> AppSettings {
    let text = match fs::read_to_string(path) {
        Ok(text) => text,
        Err(e) if e.kind() == io::ErrorKind::NotFound => return AppSettings::default(),
        Err(e) => {
            log::warn!(
                "settings: failed to load {}, using defaults: {e}",
                path.display()
            );
            return AppSettings::default();
        }
    };
    let data = match serde_json::from_str::<Value>(&text) {
        Ok(Value::Object(map)) => map,
        Ok(_) => {
            log::warn!(
                "settings: {} is not a JSON object, using defaults",
                path.display()
            );
            return AppSettings::default();
        }
        Err(e) => {
            log::warn!(
                "settings: failed to load {}, using defaults: {e}",
                path.display()
            );
            return AppSettings::default();
        }
    };
    let d = AppSettings::default();
    AppSettings {
        destination: string_or(&data, "destination", d.destination),
        pattern: string_or(&data, "pattern", d.pattern),
        move_mode: bool_or(&data, "move_mode", d.move_mode),
        raw: route(&data, "raw"),
        video: route(&data, "video"),
    }
}

/// Written to a `.tmp` sibling and renamed, so a crash never leaves a torn file.
pub fn save_to(path: &Path, settings: &AppSettings) -> io::Result<()> {
    let parent = path.parent().unwrap_or(Path::new("."));
    fs::create_dir_all(parent)?;
    let route = |r: &StreamRoute| json!({ "enabled": r.enabled, "destination": r.destination });
    let value = json!({
        "destination": settings.destination,
        "pattern": settings.pattern,
        "move_mode": settings.move_mode,
        "raw": route(&settings.raw),
        "video": route(&settings.video),
    });
    let mut tmp_name = path.file_name().unwrap_or_default().to_os_string();
    tmp_name.push(".tmp");
    let tmp = parent.join(tmp_name);
    fs::write(&tmp, serde_json::to_string_pretty(&value)?)?;
    fs::rename(&tmp, path)
}

fn string_or(data: &Map<String, Value>, key: &str, default: String) -> String {
    data.get(key)
        .and_then(Value::as_str)
        .map_or(default, str::to_string)
}

fn bool_or(data: &Map<String, Value>, key: &str, default: bool) -> bool {
    data.get(key).and_then(Value::as_bool).unwrap_or(default)
}

fn route(data: &Map<String, Value>, key: &str) -> StreamRoute {
    let Some(Value::Object(r)) = data.get(key) else {
        return StreamRoute::default();
    };
    StreamRoute {
        enabled: bool_or(r, "enabled", false),
        destination: string_or(r, "destination", String::new()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn path() -> (tempfile::TempDir, PathBuf) {
        let dir = tempfile::tempdir().unwrap();
        let p = dir.path().join("nested/photo-importer/settings.json");
        (dir, p)
    }

    fn sample() -> AppSettings {
        AppSettings {
            destination: "/home/u/Pictures".into(),
            pattern: "{year}/{original}".into(),
            move_mode: true,
            raw: StreamRoute {
                enabled: true,
                destination: "/archive/raw".into(),
            },
            video: StreamRoute {
                enabled: false,
                destination: "/media/video".into(),
            },
        }
    }

    #[test]
    fn defaults() {
        let d = AppSettings::default();
        assert_eq!(d.pattern, DEFAULT_PATTERN);
        assert!(!d.move_mode && !d.raw.enabled && !d.video.enabled);
        assert!(d.destination.is_empty());
    }

    #[test]
    fn missing_file_gives_defaults() {
        let (_d, p) = path();
        assert_eq!(load_from(&p), AppSettings::default());
    }

    #[test]
    fn roundtrip_creates_parents_and_leaves_no_tmp() {
        let (_d, p) = path();
        save_to(&p, &sample()).unwrap();
        assert_eq!(load_from(&p), sample());
        assert!(!p.with_file_name("settings.json.tmp").exists());
        let mut changed = sample();
        changed.move_mode = false;
        save_to(&p, &changed).unwrap();
        assert_eq!(load_from(&p), changed);
    }

    #[test]
    fn corrupt_or_non_object_gives_defaults() {
        let (_d, p) = path();
        fs::create_dir_all(p.parent().unwrap()).unwrap();
        for text in ["{not json", "[1, 2]", "\"str\""] {
            fs::write(&p, text).unwrap();
            assert_eq!(load_from(&p), AppSettings::default(), "{text}");
        }
    }

    #[test]
    fn partial_unknown_and_malformed_fields() {
        let (_d, p) = path();
        fs::create_dir_all(p.parent().unwrap()).unwrap();
        fs::write(&p, r#"{"destination": "/x", "extra": 1, "move_mode": "yes", "raw": "bad", "video": {"enabled": true}}"#).unwrap();
        let s = load_from(&p);
        assert_eq!(s.destination, "/x");
        assert_eq!(s.pattern, DEFAULT_PATTERN);
        assert!(!s.move_mode);
        assert_eq!(s.raw, StreamRoute::default());
        assert_eq!(
            s.video,
            StreamRoute {
                enabled: true,
                destination: String::new()
            }
        );
    }

    #[test]
    fn leftover_tmp_does_not_clobber_config() {
        let (_d, p) = path();
        save_to(&p, &sample()).unwrap();
        fs::write(p.with_file_name("settings.json.tmp"), "garbage").unwrap();
        assert_eq!(load_from(&p), sample());
    }

    #[test]
    fn reads_python_written_file() {
        let (_d, p) = path();
        fs::create_dir_all(p.parent().unwrap()).unwrap();
        fs::write(
            &p,
            r#"{
  "destination": "/d",
  "pattern": "{original}",
  "move_mode": false,
  "raw": {"enabled": false, "destination": ""},
  "video": {"enabled": true, "destination": "/v"}
}"#,
        )
        .unwrap();
        let s = load_from(&p);
        assert_eq!(
            s.video,
            StreamRoute {
                enabled: true,
                destination: "/v".into()
            }
        );
        assert_eq!(s.pattern, "{original}");
    }
}
