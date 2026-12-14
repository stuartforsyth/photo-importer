//! UI decisions that need no GTK, kept here so they can be unit tested.

use std::collections::{HashMap, VecDeque};
use std::path::{Path, PathBuf};

use crate::core::conflicts::{Target, classify, target_root};
use crate::core::renamer;
use crate::models::{FileResolution, ImportConfig, ImportResult, PhotoFile};

/// Window states; the single source of truth for which controls are live.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum WindowState {
    Idle,
    Scanned,
    ReadyToImport,
    ConflictReview,
    Importing,
    Complete,
}

impl WindowState {
    /// Source/destination/pattern/selection controls are interactive.
    pub fn inputs_enabled(self) -> bool {
        matches!(self, Self::Idle | Self::Scanned | Self::ReadyToImport)
    }
}

/// Everything the Import button waits for.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct ImportGate {
    pub selected: usize,
    pub has_destination: bool,
    pub has_pattern: bool,
    pub streams_ready: bool,
    pub details_ready: bool,
    pub importing: bool,
}

impl ImportGate {
    pub fn ready(&self) -> bool {
        self.selected > 0
            && self.has_destination
            && self.has_pattern
            && self.streams_ready
            && self.details_ready
            && !self.importing
    }
}

pub fn import_button_label(selected: usize) -> String {
    if selected == 1 {
        "Import 1 File".into()
    } else {
        format!("Import {selected} Files")
    }
}

/// `1234567` → `1,234,567` (Python's `{:,}`).
pub fn thousands(n: usize) -> String {
    let digits = n.to_string();
    let mut out = String::with_capacity(digits.len() + digits.len() / 3);
    for (i, c) in digits.chars().enumerate() {
        if i > 0 && (digits.len() - i).is_multiple_of(3) {
            out.push(',');
        }
        out.push(c);
    }
    out
}

/// Decimal sizes like Python's `humanize.naturalsize`: `1 Byte`, `999 Bytes`, `1.5 kB`.
pub fn natural_size(bytes: u64) -> String {
    match bytes {
        1 => "1 Byte".into(),
        b if b < 1000 => format!("{b} Bytes"),
        b => {
            let mut value = b as f64;
            for unit in ["kB", "MB", "GB", "TB", "PB"] {
                value /= 1000.0;
                if value < 1000.0 || unit == "PB" {
                    return format!("{value:.1} {unit}");
                }
            }
            unreachable!()
        }
    }
}

/// Background-loading counters behind the status strip and the import gate.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct LoadProgress {
    pub found: usize,
    pub meta_done: usize,
    pub meta_total: usize,
    pub thumb_done: usize,
    pub thumb_total: usize,
}

impl LoadProgress {
    pub fn details_ready(&self) -> bool {
        self.meta_done >= self.meta_total
    }

    /// Status text and bar fraction, or `None` when nothing is pending.
    pub fn status(&self) -> Option<(String, f64)> {
        let details_pending = !self.details_ready();
        let thumbs_pending = self.thumb_done < self.thumb_total;
        if !details_pending && !thumbs_pending {
            return None;
        }
        let mut parts = vec![format!("{} files found", thousands(self.found))];
        if details_pending {
            parts.push(format!(
                "reading details {} / {}",
                thousands(self.meta_done),
                thousands(self.meta_total)
            ));
        }
        if thumbs_pending {
            parts.push(format!(
                "thumbnails {} / {}",
                thousands(self.thumb_done),
                thousands(self.thumb_total)
            ));
        }
        let total = self.meta_total + self.thumb_total;
        let done = self.meta_done + self.thumb_done;
        let fraction = if total == 0 {
            0.0
        } else {
            done as f64 / total as f64
        };
        Some((parts.join(" · "), fraction))
    }
}

pub const NO_PREVIEW: &str = "—";
pub const INVALID_PREVIEW: &str = "Invalid pattern";

/// The rename preview for the sample file, and whether the pattern is invalid.
pub fn rename_preview(pattern: &str, sample: Option<&PhotoFile>) -> (String, bool) {
    let errors = renamer::validate_pattern(pattern);
    let invalid = !errors.is_empty();
    let text = if pattern.is_empty() {
        NO_PREVIEW.to_string()
    } else if invalid {
        INVALID_PREVIEW.to_string()
    } else if let Some(sample) = sample {
        let relative = renamer::expand(pattern, sample, 1).expect("pattern is not empty");
        let ext = sample
            .path
            .extension()
            .map(|e| format!(".{}", e.to_string_lossy()))
            .unwrap_or_default();
        format!("{}{ext}", relative.display())
    } else {
        NO_PREVIEW.to_string()
    };
    (text, invalid)
}

/// The date line under a grid tile.
pub fn tile_caption(file: &PhotoFile) -> String {
    if file.is_video {
        "Video".into()
    } else {
        file.metadata
            .capture_dt
            .map_or_else(|| "No date".into(), |dt| dt.format("%Y-%m-%d").to_string())
    }
}

/// Heading and body for the import-complete dialog.
pub fn completion_text(result: &ImportResult, config: &ImportConfig) -> (String, String) {
    let mut lines = vec![format!(
        "{} files transferred ({})",
        result.succeeded.len(),
        natural_size(result.total_bytes)
    )];
    let breakdown = stream_breakdown(&result.succeeded, config);
    if !breakdown.is_empty() {
        lines.push(String::new());
        lines.extend(breakdown);
    }
    if !result.skipped.is_empty() {
        lines.push(format!(
            "{} files skipped (existing kept)",
            result.skipped.len()
        ));
    }
    let n = result.failed.len();
    if n > 0 {
        lines.push(format!(
            "⚠ {n} file{} failed:",
            if n == 1 { "" } else { "s" }
        ));
        for (path, err) in result.failed.iter().take(5) {
            let name = path.file_name().map_or_else(
                || path.display().to_string(),
                |n| n.to_string_lossy().into_owned(),
            );
            lines.push(format!("  {name} — {err}"));
        }
        if n > 5 {
            lines.push(format!("  …and {} more", n - 5));
        }
    }
    ("Import Complete".into(), lines.join("\n"))
}

/// Per-target `N stream → root` lines, only when a stream override is set.
fn stream_breakdown(succeeded: &[PathBuf], config: &ImportConfig) -> Vec<String> {
    if config.raw_destination.is_none() && config.video_destination.is_none() {
        return Vec::new();
    }
    let mut counts: HashMap<Target, usize> = HashMap::new();
    for source in succeeded {
        *counts.entry(classify(source, config)).or_default() += 1;
    }
    [
        (Target::Main, "standard"),
        (Target::Raw, "RAW"),
        (Target::Video, "video"),
    ]
    .into_iter()
    .filter_map(|(target, label)| {
        let n = *counts.get(&target)?;
        Some(format!(
            "{n} {label} → {}",
            target_root(target, config).display()
        ))
    })
    .collect()
}

/// A button in the per-file comparison dialog.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CompareDecision {
    Skip,
    Overwrite,
    SkipAllRemaining,
    OverwriteAllRemaining,
}

/// The Decide-each walk through conflicting source files.
#[derive(Debug, Default)]
pub struct CompareQueue {
    remaining: VecDeque<PathBuf>,
    total: usize,
    decisions: HashMap<PathBuf, FileResolution>,
}

impl CompareQueue {
    pub fn new(sources: impl IntoIterator<Item = PathBuf>) -> Self {
        let remaining: VecDeque<_> = sources.into_iter().collect();
        Self {
            total: remaining.len(),
            remaining,
            decisions: HashMap::new(),
        }
    }

    /// The file being decided and its 1-based position, if any are left.
    pub fn current(&self) -> Option<(&Path, usize)> {
        let index = self.total - self.remaining.len() + 1;
        self.remaining.front().map(|p| (p.as_path(), index))
    }

    pub fn total(&self) -> usize {
        self.total
    }

    /// Record a decision; returns true once every file is decided.
    pub fn decide(&mut self, decision: CompareDecision) -> bool {
        let Some(current) = self.remaining.pop_front() else {
            return true;
        };
        let (resolution, all) = match decision {
            CompareDecision::Skip => (FileResolution::Skip, false),
            CompareDecision::Overwrite => (FileResolution::Overwrite, false),
            CompareDecision::SkipAllRemaining => (FileResolution::Skip, true),
            CompareDecision::OverwriteAllRemaining => (FileResolution::Overwrite, true),
        };
        self.decisions.insert(current, resolution);
        if all {
            for rest in self.remaining.drain(..) {
                self.decisions.insert(rest, resolution);
            }
        }
        self.remaining.is_empty()
    }

    pub fn into_decisions(self) -> HashMap<PathBuf, FileResolution> {
        self.decisions
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::models::PhotoMetadata;
    use chrono::NaiveDate;

    #[test]
    fn gate_needs_everything() {
        let ok = ImportGate {
            selected: 3,
            has_destination: true,
            has_pattern: true,
            streams_ready: true,
            details_ready: true,
            importing: false,
        };
        assert!(ok.ready());
        assert!(!ImportGate { selected: 0, ..ok }.ready());
        assert!(
            !ImportGate {
                has_destination: false,
                ..ok
            }
            .ready()
        );
        assert!(
            !ImportGate {
                has_pattern: false,
                ..ok
            }
            .ready()
        );
        assert!(
            !ImportGate {
                streams_ready: false,
                ..ok
            }
            .ready()
        );
        assert!(
            !ImportGate {
                details_ready: false,
                ..ok
            }
            .ready()
        );
        assert!(
            !ImportGate {
                importing: true,
                ..ok
            }
            .ready()
        );
    }

    #[test]
    fn labels_and_numbers() {
        assert_eq!(import_button_label(0), "Import 0 Files");
        assert_eq!(import_button_label(1), "Import 1 File");
        assert_eq!(import_button_label(2), "Import 2 Files");
        assert_eq!(thousands(0), "0");
        assert_eq!(thousands(999), "999");
        assert_eq!(thousands(1000), "1,000");
        assert_eq!(thousands(1234567), "1,234,567");
    }

    #[test]
    fn natural_size_matches_humanize() {
        assert_eq!(natural_size(0), "0 Bytes");
        assert_eq!(natural_size(1), "1 Byte");
        assert_eq!(natural_size(999), "999 Bytes");
        assert_eq!(natural_size(1000), "1.0 kB");
        assert_eq!(natural_size(1_500), "1.5 kB");
        assert_eq!(natural_size(25_755_648), "25.8 MB");
        assert_eq!(natural_size(3_000_000_000), "3.0 GB");
    }

    #[test]
    fn status_strip() {
        assert_eq!(LoadProgress::default().status(), None);
        let p = LoadProgress {
            found: 1200,
            meta_done: 100,
            meta_total: 1000,
            thumb_done: 0,
            thumb_total: 1000,
        };
        let (text, fraction) = p.status().unwrap();
        assert_eq!(
            text,
            "1,200 files found · reading details 100 / 1,000 · thumbnails 0 / 1,000"
        );
        assert!((fraction - 0.05).abs() < 1e-9);
        assert!(!p.details_ready());
        let p = LoadProgress {
            meta_done: 1000,
            thumb_done: 500,
            ..p
        };
        assert_eq!(
            p.status().unwrap().0,
            "1,200 files found · thumbnails 500 / 1,000"
        );
        assert!(p.details_ready());
    }

    #[test]
    fn rename_preview_states() {
        let sample = PhotoFile::new("/src/IMG_1.CR2").with_metadata(PhotoMetadata {
            capture_dt: NaiveDate::from_ymd_opt(2024, 5, 31)
                .unwrap()
                .and_hms_opt(1, 2, 3),
            camera_model: None,
        });
        assert_eq!(rename_preview("", Some(&sample)), (NO_PREVIEW.into(), true));
        assert_eq!(
            rename_preview("{bad}", Some(&sample)),
            (INVALID_PREVIEW.into(), true)
        );
        assert_eq!(rename_preview("{year}", None), (NO_PREVIEW.into(), false));
        assert_eq!(
            rename_preview("{year}/{original}_{sequence}", Some(&sample)),
            ("2024/IMG_1_0001.CR2".into(), false)
        );
    }

    #[test]
    fn captions() {
        assert_eq!(tile_caption(&PhotoFile::new("/a.mov")), "Video");
        assert_eq!(tile_caption(&PhotoFile::new("/a.jpg")), "No date");
        let dated = PhotoFile::new("/a.jpg").with_metadata(PhotoMetadata {
            capture_dt: NaiveDate::from_ymd_opt(2016, 6, 18)
                .unwrap()
                .and_hms_opt(0, 0, 0),
            camera_model: None,
        });
        assert_eq!(tile_caption(&dated), "2016-06-18");
    }

    #[test]
    fn completion_text_variants() {
        let config = ImportConfig::new("/dst", "{original}", false);
        let result = ImportResult {
            succeeded: vec!["/s/a.jpg".into(), "/s/b.cr2".into()],
            skipped: vec!["/s/c.jpg".into()],
            failed: (0..7)
                .map(|i| (PathBuf::from(format!("/s/f{i}.jpg")), "boom".to_string()))
                .collect(),
            total_bytes: 1500,
        };
        let (heading, body) = completion_text(&result, &config);
        assert_eq!(heading, "Import Complete");
        let lines: Vec<_> = body.lines().collect();
        assert_eq!(lines[0], "2 files transferred (1.5 kB)");
        assert_eq!(lines[1], "1 files skipped (existing kept)");
        assert_eq!(lines[2], "⚠ 7 files failed:");
        assert_eq!(lines[3], "  f0.jpg — boom");
        assert_eq!(lines.last().unwrap(), &"  …and 2 more");

        let routed = ImportConfig {
            raw_destination: Some("/raw".into()),
            ..config
        };
        let ok = ImportResult {
            succeeded: vec!["/s/a.jpg".into(), "/s/b.cr2".into(), "/s/c.CR2".into()],
            ..Default::default()
        };
        let (_, body) = completion_text(&ok, &routed);
        assert_eq!(
            body,
            "3 files transferred (0 Bytes)\n\n1 standard → /dst\n2 RAW → /raw"
        );
        let (_, body) = completion_text(
            &ImportResult {
                failed: vec![("/x.jpg".into(), "e".into())],
                ..Default::default()
            },
            &routed,
        );
        assert!(body.contains("⚠ 1 file failed:"));
    }

    #[test]
    fn compare_queue_walk() {
        let paths = ["/a", "/b", "/c", "/d"].map(PathBuf::from);
        let mut q = CompareQueue::new(paths.clone());
        assert_eq!(q.total(), 4);
        assert_eq!(q.current(), Some((Path::new("/a"), 1)));
        assert!(!q.decide(CompareDecision::Skip));
        assert_eq!(q.current(), Some((Path::new("/b"), 2)));
        assert!(!q.decide(CompareDecision::Overwrite));
        assert!(q.decide(CompareDecision::SkipAllRemaining));
        assert_eq!(q.current(), None);
        let d = q.into_decisions();
        assert_eq!(d[&paths[0]], FileResolution::Skip);
        assert_eq!(d[&paths[1]], FileResolution::Overwrite);
        assert_eq!(d[&paths[2]], FileResolution::Skip);
        assert_eq!(d[&paths[3]], FileResolution::Skip);

        let mut q = CompareQueue::new(paths.clone());
        assert!(q.decide(CompareDecision::OverwriteAllRemaining));
        assert!(
            q.into_decisions()
                .values()
                .all(|r| *r == FileResolution::Overwrite)
        );
    }
}
