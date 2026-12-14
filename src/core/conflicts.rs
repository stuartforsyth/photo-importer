//! Pre-flight import plan: resolve every destination, flag existing files, and
//! apply the user's conflict policy before the import starts.

use std::collections::{HashMap, HashSet};
use std::path::{Path, PathBuf};

use crate::core::renamer::{self, EmptyPattern};
use crate::core::scanner;
use crate::models::{ConflictPolicy, FileResolution, ImportConfig, PhotoFile, PlannedFile};

const MAX_INTRA_BATCH_SUFFIX: u32 = 999;

/// Which destination root a file lands in. A file falls back to `Main`
/// whenever its stream has no separate destination, so the main folder stays
/// contiguous.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum Target {
    Main,
    Raw,
    Video,
}

/// Video takes precedence over RAW, so a file is never counted in both; a
/// stream only claims its override when that override is configured.
pub fn classify(path: &Path, config: &ImportConfig) -> Target {
    if config.video_destination.is_some() && scanner::is_video(path) {
        Target::Video
    } else if config.raw_destination.is_some() && scanner::is_raw(path) {
        Target::Raw
    } else {
        Target::Main
    }
}

/// All targets share the main rename pattern; only the root differs.
pub fn target_root(target: Target, config: &ImportConfig) -> &Path {
    match target {
        Target::Video => config.video_destination.as_deref(),
        Target::Raw => config.raw_destination.as_deref(),
        Target::Main => None,
    }
    .unwrap_or(&config.destination)
}

#[derive(Debug)]
pub enum PlanError {
    EmptyPattern,
    /// More than `MAX_INTRA_BATCH_SUFFIX` files in the batch map to one name.
    SuffixesExhausted(PathBuf),
}

impl std::fmt::Display for PlanError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::EmptyPattern => EmptyPattern.fmt(f),
            Self::SuffixesExhausted(dest) => write!(
                f,
                "intra-batch deduplication exhausted {MAX_INTRA_BATCH_SUFFIX} suffixes for {}",
                dest.display()
            ),
        }
    }
}

impl std::error::Error for PlanError {}

impl From<EmptyPattern> for PlanError {
    fn from(_: EmptyPattern) -> Self {
        Self::EmptyPattern
    }
}

/// Resolve a destination for every photo. Each target keeps its own
/// `{sequence}` counter (from 1); two files in the batch that map to the same
/// path get `_1`, `_2`… suffixes. Every entry starts as `Overwrite`.
pub fn build_plan(
    photos: &[PhotoFile],
    config: &ImportConfig,
) -> Result<Vec<PlannedFile>, PlanError> {
    let mut plan = Vec::with_capacity(photos.len());
    let mut used: HashSet<PathBuf> = HashSet::new();
    let mut counters: HashMap<Target, u32> = HashMap::new();

    for photo in photos {
        let target = classify(&photo.path, config);
        let sequence = counters.entry(target).or_default();
        *sequence += 1;

        let relative = renamer::expand(&config.pattern, photo, *sequence)?;
        let mut name = relative.file_name().unwrap_or_default().to_os_string();
        if let Some(ext) = photo.path.extension() {
            name.push(".");
            name.push(ext);
        }
        let mut dest = target_root(target, config)
            .join(&relative)
            .with_file_name(name);

        if used.contains(&dest) {
            dest = suffix_until_unique(&dest, &used)?;
        }
        used.insert(dest.clone());

        plan.push(PlannedFile {
            photo: photo.clone(),
            exists: dest.exists(),
            dest,
            resolution: FileResolution::Overwrite,
        });
    }
    Ok(plan)
}

pub fn conflicts(plan: &[PlannedFile]) -> Vec<&PlannedFile> {
    plan.iter().filter(|e| e.exists).collect()
}

#[derive(Debug, PartialEq, Eq)]
pub enum PolicyError {
    /// `DecideEach` was given no decision for this conflicting source file.
    MissingDecision(PathBuf),
}

impl std::fmt::Display for PolicyError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::MissingDecision(p) => write!(
                f,
                "no decision provided for conflicting file {}",
                p.display()
            ),
        }
    }
}

impl std::error::Error for PolicyError {}

/// Set the resolution of every conflicting entry. `DecideEach` takes the
/// per-source-file decisions; other policies ignore them.
pub fn apply_policy(
    plan: &mut [PlannedFile],
    policy: ConflictPolicy,
    decisions: &HashMap<PathBuf, FileResolution>,
) -> Result<(), PolicyError> {
    let uniform = match policy {
        ConflictPolicy::OverwriteAll => Some(FileResolution::Overwrite),
        ConflictPolicy::SkipAll => Some(FileResolution::Skip),
        ConflictPolicy::KeepBoth => Some(FileResolution::KeepBoth),
        ConflictPolicy::DecideEach => None,
    };
    if uniform.is_none() {
        // Check everything first so a missing decision leaves the plan untouched.
        if let Some(e) = plan
            .iter()
            .find(|e| e.exists && !decisions.contains_key(&e.photo.path))
        {
            return Err(PolicyError::MissingDecision(e.photo.path.clone()));
        }
    }
    for entry in plan.iter_mut().filter(|e| e.exists) {
        entry.resolution = uniform.unwrap_or_else(|| decisions[&entry.photo.path]);
    }
    Ok(())
}

/// `name_N.ext` for the first N in 1..=999 that is not already used.
pub(crate) fn numbered_candidates(dest: &Path) -> impl Iterator<Item = PathBuf> + '_ {
    let stem = dest
        .file_stem()
        .unwrap_or_default()
        .to_string_lossy()
        .into_owned();
    let ext = dest
        .extension()
        .map(|e| format!(".{}", e.to_string_lossy()))
        .unwrap_or_default();
    (1..=MAX_INTRA_BATCH_SUFFIX).map(move |i| dest.with_file_name(format!("{stem}_{i}{ext}")))
}

fn suffix_until_unique(dest: &Path, used: &HashSet<PathBuf>) -> Result<PathBuf, PlanError> {
    numbered_candidates(dest)
        .find(|c| !used.contains(c))
        .ok_or_else(|| PlanError::SuffixesExhausted(dest.to_path_buf()))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::models::PhotoMetadata;
    use chrono::NaiveDate;
    use std::fs;

    fn photo(name: &str) -> PhotoFile {
        photo_in("/src", name)
    }

    fn photo_in(dir: &str, name: &str) -> PhotoFile {
        PhotoFile::new(Path::new(dir).join(name))
    }

    fn dated(name: &str) -> PhotoFile {
        photo(name).with_metadata(PhotoMetadata {
            capture_dt: NaiveDate::from_ymd_opt(2024, 5, 31)
                .unwrap()
                .and_hms_opt(0, 0, 0),
            camera_model: None,
        })
    }

    fn config(dst: &Path, pattern: &str) -> ImportConfig {
        ImportConfig::new(dst, pattern, false)
    }

    fn routed(dst: &Path, raw: Option<&Path>, video: Option<&Path>, pattern: &str) -> ImportConfig {
        ImportConfig {
            raw_destination: raw.map(Path::to_path_buf),
            video_destination: video.map(Path::to_path_buf),
            ..config(dst, pattern)
        }
    }

    fn names(plan: &[PlannedFile]) -> Vec<String> {
        plan.iter()
            .map(|e| e.dest.file_name().unwrap().to_string_lossy().into_owned())
            .collect()
    }

    #[test]
    fn resolves_destination_and_keeps_source_extension() {
        let t = tempfile::tempdir().unwrap();
        let plan = build_plan(
            &[photo("A.JPG"), photo("B.CR2"), photo("C.jpeg")],
            &config(t.path(), "{original}"),
        )
        .unwrap();
        assert_eq!(plan[0].dest, t.path().join("A.JPG"));
        assert_eq!(plan[1].dest, t.path().join("B.CR2"));
        assert_eq!(plan[2].dest, t.path().join("C.jpeg"));
    }

    #[test]
    fn exists_reflects_filesystem_and_resolution_starts_overwrite() {
        let t = tempfile::tempdir().unwrap();
        fs::write(t.path().join("A.JPG"), b"x").unwrap();
        let plan = build_plan(
            &[photo("A.JPG"), photo("B.CR2")],
            &config(t.path(), "{original}"),
        )
        .unwrap();
        assert!(plan[0].exists);
        assert!(!plan[1].exists);
        assert!(
            plan.iter()
                .all(|e| e.resolution == FileResolution::Overwrite)
        );
    }

    #[test]
    fn pattern_subdirs_are_used() {
        let t = tempfile::tempdir().unwrap();
        let plan = build_plan(
            &[dated("IMG.CR2")],
            &config(t.path(), "{year}/{month}-{day}/{original}"),
        )
        .unwrap();
        assert_eq!(plan[0].dest, t.path().join("2024/05-31/IMG.CR2"));
    }

    #[test]
    fn sequence_is_one_indexed() {
        let t = tempfile::tempdir().unwrap();
        let photos: Vec<_> = (0..3).map(|i| photo(&format!("IMG_{i}.JPG"))).collect();
        let plan = build_plan(&photos, &config(t.path(), "{sequence}")).unwrap();
        assert_eq!(names(&plan), ["0001.JPG", "0002.JPG", "0003.JPG"]);
    }

    #[test]
    fn intra_batch_collisions_get_suffixes_regardless_of_disk() {
        let t = tempfile::tempdir().unwrap();
        fs::write(t.path().join("IMG.JPG"), b"x").unwrap();
        let photos: Vec<_> = (0..4)
            .map(|i| photo_in(&format!("/src{i}"), "IMG.JPG"))
            .collect();
        let plan = build_plan(&photos, &config(t.path(), "{original}")).unwrap();
        assert_eq!(
            names(&plan),
            ["IMG.JPG", "IMG_1.JPG", "IMG_2.JPG", "IMG_3.JPG"]
        );
        assert!(plan[0].exists);
        assert!(!plan[1].exists);
    }

    #[test]
    fn raw_and_video_route_to_their_destinations() {
        let t = tempfile::tempdir().unwrap();
        let (main, raw, media) = (
            t.path().join("main"),
            t.path().join("raw"),
            t.path().join("media"),
        );
        let plan = build_plan(
            &[photo("A.JPG"), photo("B.CR2"), photo("C.MP4")],
            &routed(&main, Some(&raw), Some(&media), "{original}"),
        )
        .unwrap();
        assert_eq!(plan[0].dest, main.join("A.JPG"));
        assert_eq!(plan[1].dest, raw.join("B.CR2"));
        assert_eq!(plan[2].dest, media.join("C.MP4"));
    }

    #[test]
    fn unrouted_streams_fall_back_to_main_and_video_is_never_raw() {
        let t = tempfile::tempdir().unwrap();
        let (main, raw) = (t.path().join("main"), t.path().join("raw"));
        let plan = build_plan(&[photo("B.CR2")], &routed(&main, None, None, "{original}")).unwrap();
        assert_eq!(plan[0].dest, main.join("B.CR2"));
        let plan = build_plan(
            &[photo("C.MP4")],
            &routed(&main, Some(&raw), None, "{original}"),
        )
        .unwrap();
        assert_eq!(plan[0].dest, main.join("C.MP4"));
    }

    #[test]
    fn raw_uses_main_pattern_under_its_own_root() {
        let t = tempfile::tempdir().unwrap();
        let (main, raw) = (t.path().join("main"), t.path().join("raw"));
        let plan = build_plan(
            &[dated("B.CR2")],
            &routed(&main, Some(&raw), None, "{year}/{month}/{original}"),
        )
        .unwrap();
        assert_eq!(plan[0].dest, raw.join("2024/05/B.CR2"));
    }

    #[test]
    fn sequence_counter_is_per_target() {
        let t = tempfile::tempdir().unwrap();
        let (main, raw) = (t.path().join("main"), t.path().join("raw"));
        let photos = [
            photo("A.JPG"),
            photo("B.CR2"),
            photo("C.JPG"),
            photo("D.CR2"),
        ];
        let plan = build_plan(&photos, &routed(&main, Some(&raw), None, "{sequence}")).unwrap();
        assert_eq!(plan[0].dest, main.join("0001.JPG"));
        assert_eq!(plan[1].dest, raw.join("0001.CR2"));
        assert_eq!(plan[2].dest, main.join("0002.JPG"));
        assert_eq!(plan[3].dest, raw.join("0002.CR2"));

        // Not separated: photo and video share the main counter.
        let plan = build_plan(
            &[photo("A.JPG"), photo("C.MP4"), photo("D.JPG")],
            &config(&main, "{sequence}"),
        )
        .unwrap();
        assert_eq!(names(&plan), ["0001.JPG", "0002.MP4", "0003.JPG"]);
    }

    #[test]
    fn detects_conflicts_in_raw_destination() {
        let t = tempfile::tempdir().unwrap();
        let (main, raw) = (t.path().join("main"), t.path().join("raw"));
        fs::create_dir(&raw).unwrap();
        fs::write(raw.join("B.CR2"), b"x").unwrap();
        let plan = build_plan(
            &[photo("A.JPG"), photo("B.CR2")],
            &routed(&main, Some(&raw), None, "{original}"),
        )
        .unwrap();
        assert!(!plan[0].exists);
        assert!(plan[1].exists);
    }

    #[test]
    fn conflicts_lists_only_existing() {
        let t = tempfile::tempdir().unwrap();
        fs::write(t.path().join("A.JPG"), b"x").unwrap();
        fs::write(t.path().join("C.JPG"), b"x").unwrap();
        let plan = build_plan(
            &[photo("A.JPG"), photo("B.JPG"), photo("C.JPG")],
            &config(t.path(), "{original}"),
        )
        .unwrap();
        let c: Vec<_> = conflicts(&plan).iter().map(|e| e.dest.clone()).collect();
        assert_eq!(c, [t.path().join("A.JPG"), t.path().join("C.JPG")]);
    }

    fn conflicting_plan(t: &Path) -> Vec<PlannedFile> {
        fs::write(t.join("A.JPG"), b"x").unwrap();
        fs::write(t.join("C.JPG"), b"x").unwrap();
        build_plan(
            &[photo("A.JPG"), photo("B.JPG"), photo("C.JPG")],
            &config(t, "{original}"),
        )
        .unwrap()
    }

    #[test]
    fn uniform_policies_touch_only_conflicts() {
        use FileResolution::*;
        for (policy, want) in [
            (ConflictPolicy::OverwriteAll, Overwrite),
            (ConflictPolicy::SkipAll, Skip),
            (ConflictPolicy::KeepBoth, KeepBoth),
        ] {
            let t = tempfile::tempdir().unwrap();
            let mut plan = conflicting_plan(t.path());
            apply_policy(&mut plan, policy, &HashMap::new()).unwrap();
            let got: Vec<_> = plan.iter().map(|e| e.resolution).collect();
            assert_eq!(got, [want, Overwrite, want], "{policy:?}");
        }
    }

    #[test]
    fn decide_each_uses_per_file_decisions() {
        let t = tempfile::tempdir().unwrap();
        let mut plan = conflicting_plan(t.path());
        let decisions = HashMap::from([
            (PathBuf::from("/src/A.JPG"), FileResolution::Skip),
            (PathBuf::from("/src/C.JPG"), FileResolution::KeepBoth),
        ]);
        apply_policy(&mut plan, ConflictPolicy::DecideEach, &decisions).unwrap();
        let got: Vec<_> = plan.iter().map(|e| e.resolution).collect();
        assert_eq!(
            got,
            [
                FileResolution::Skip,
                FileResolution::Overwrite,
                FileResolution::KeepBoth
            ]
        );
    }

    #[test]
    fn decide_each_missing_decision_errors_and_changes_nothing() {
        let t = tempfile::tempdir().unwrap();
        let mut plan = conflicting_plan(t.path());
        let decisions = HashMap::from([(PathBuf::from("/src/A.JPG"), FileResolution::Skip)]);
        let err = apply_policy(&mut plan, ConflictPolicy::DecideEach, &decisions).unwrap_err();
        assert_eq!(
            err,
            PolicyError::MissingDecision(PathBuf::from("/src/C.JPG"))
        );
        assert!(
            plan.iter()
                .all(|e| e.resolution == FileResolution::Overwrite)
        );
    }
}
