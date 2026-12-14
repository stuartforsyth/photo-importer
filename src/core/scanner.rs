//! Find supported media files under a source folder.

use std::fs;
use std::path::{Path, PathBuf};

const FOUND_REPORT_EVERY: usize = 25;

pub const RAW_EXTENSIONS: &[&str] = &[
    "cr2", "cr3", "nef", "nrw", "arw", "srf", "sr2", "dng", "orf", "rw2", "pef", "raf", "rwl",
    "mrw", "3fr", "fff", "x3f", "erf",
];
pub const STANDARD_EXTENSIONS: &[&str] = &["jpg", "jpeg", "tif", "tiff", "png"];
pub const VIDEO_EXTENSIONS: &[&str] = &["mp4", "mov", "mts", "m2ts", "avi", "mxf"];

fn extension_lower(path: &Path) -> Option<String> {
    path.extension()
        .and_then(|e| e.to_str())
        .map(str::to_ascii_lowercase)
}

fn has_extension_in(path: &Path, set: &[&str]) -> bool {
    extension_lower(path).is_some_and(|e| set.contains(&e.as_str()))
}

pub fn is_video(path: &Path) -> bool {
    has_extension_in(path, VIDEO_EXTENSIONS)
}

pub fn is_raw(path: &Path) -> bool {
    has_extension_in(path, RAW_EXTENSIONS)
}

pub fn is_supported(path: &Path) -> bool {
    is_raw(path) || is_video(path) || has_extension_in(path, STANDARD_EXTENSIONS)
}

/// Recursively list supported files as sorted absolute paths. `on_found(count)`
/// is called every few files during the walk, and once at the end, so callers
/// can show live progress. Unreadable folders are logged and skipped; symlinked
/// folders are not followed.
pub fn scan(source: &Path, mut on_found: impl FnMut(usize)) -> Vec<PathBuf> {
    if !source.is_dir() {
        return Vec::new();
    }
    let root = std::path::absolute(source).unwrap_or_else(|_| source.to_path_buf());
    let mut results = Vec::new();
    let mut pending = vec![root];
    while let Some(dir) = pending.pop() {
        let entries = match fs::read_dir(&dir) {
            Ok(entries) => entries,
            Err(err) => {
                log::warn!("scan: skipping {}: {err}", dir.display());
                continue;
            }
        };
        for entry in entries.flatten() {
            let path = entry.path();
            let Ok(file_type) = entry.file_type() else {
                continue;
            };
            if file_type.is_dir() {
                pending.push(path);
                continue;
            }
            // A symlink to a folder is not followed (as os.walk); one to a file counts.
            if file_type.is_symlink() && path.is_dir() {
                continue;
            }
            if is_supported(&path) {
                results.push(path);
                if results.len() % FOUND_REPORT_EVERY == 0 {
                    on_found(results.len());
                }
            }
        }
    }
    on_found(results.len());
    results.sort();
    results
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::PermissionsExt;

    fn touch(path: &Path) {
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(path, b"x").unwrap();
    }

    #[test]
    fn extension_sets_are_disjoint_and_classified() {
        for e in RAW_EXTENSIONS {
            let p = PathBuf::from(format!("a.{}", e.to_uppercase()));
            assert!(is_raw(&p) && !is_video(&p) && is_supported(&p), "{e}");
        }
        for e in VIDEO_EXTENSIONS {
            let p = PathBuf::from(format!("a.{e}"));
            assert!(is_video(&p) && !is_raw(&p) && is_supported(&p), "{e}");
        }
        for e in STANDARD_EXTENSIONS {
            let p = PathBuf::from(format!("a.{e}"));
            assert!(!is_video(&p) && !is_raw(&p) && is_supported(&p), "{e}");
        }
        assert!(!is_supported(Path::new("notes.txt")));
        assert!(!is_supported(Path::new("noext")));
    }

    #[test]
    fn nonexistent_or_file_source_returns_empty() {
        let dir = tempfile::tempdir().unwrap();
        assert!(scan(&dir.path().join("missing"), |_| {}).is_empty());
        let file = dir.path().join("a.jpg");
        touch(&file);
        assert!(scan(&file, |_| {}).is_empty());
    }

    #[test]
    fn finds_media_recursively_sorted_and_case_insensitive() {
        let dir = tempfile::tempdir().unwrap();
        let d = dir.path();
        for name in [
            "b.JPG",
            "a.cr2",
            "sub/c.MP4",
            "sub/deeper/d.Raf",
            "notes.txt",
            "sub/x.xmp",
        ] {
            touch(&d.join(name));
        }
        let found = scan(d, |_| {});
        let expected: Vec<PathBuf> = ["a.cr2", "b.JPG", "sub/c.MP4", "sub/deeper/d.Raf"]
            .iter()
            .map(|n| d.join(n))
            .collect();
        assert_eq!(found, expected);
        assert!(found.iter().all(|p| p.is_absolute()));
    }

    #[test]
    fn unreadable_folder_is_skipped() {
        let dir = tempfile::tempdir().unwrap();
        let d = dir.path();
        touch(&d.join("ok.jpg"));
        touch(&d.join("locked/hidden.jpg"));
        fs::set_permissions(d.join("locked"), fs::Permissions::from_mode(0o000)).unwrap();
        let found = scan(d, |_| {});
        fs::set_permissions(d.join("locked"), fs::Permissions::from_mode(0o755)).unwrap();
        // Root can read anything, so only assert the readable file is found.
        assert!(found.contains(&d.join("ok.jpg")));
    }

    #[test]
    fn reports_found_counts() {
        let dir = tempfile::tempdir().unwrap();
        for i in 0..60 {
            touch(&dir.path().join(format!("{i}.jpg")));
        }
        let mut counts = Vec::new();
        scan(dir.path(), |n| counts.push(n));
        assert_eq!(counts, [25, 50, 60]);
    }
}
