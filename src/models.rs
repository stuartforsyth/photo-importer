//! Plain data types shared by the core and the UI.

use std::path::PathBuf;

use chrono::NaiveDateTime;

/// What the metadata pass found for one file. `None` means "not found", and
/// rename tokens that need it resolve to `unknown`.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct PhotoMetadata {
    pub capture_dt: Option<NaiveDateTime>,
    pub camera_model: Option<String>,
}

/// One scanned file. Thumbnail state lives in the UI's list item, not here.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PhotoFile {
    pub path: PathBuf,
    pub metadata: PhotoMetadata,
    pub is_video: bool,
}

impl PhotoFile {
    pub fn new(path: impl Into<PathBuf>) -> Self {
        let path = path.into();
        let is_video = crate::core::scanner::is_video(&path);
        Self {
            path,
            metadata: PhotoMetadata::default(),
            is_video,
        }
    }

    pub fn with_metadata(mut self, metadata: PhotoMetadata) -> Self {
        self.metadata = metadata;
        self
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ImportConfig {
    pub destination: PathBuf,
    pub pattern: String,
    pub move_mode: bool,
    /// Optional separate destination folders for RAW / Video. `None` routes the
    /// stream to the main destination (see `core::conflicts::build_plan`). All
    /// streams always use the main `pattern`.
    pub raw_destination: Option<PathBuf>,
    pub video_destination: Option<PathBuf>,
}

impl ImportConfig {
    pub fn new(
        destination: impl Into<PathBuf>,
        pattern: impl Into<String>,
        move_mode: bool,
    ) -> Self {
        Self {
            destination: destination.into(),
            pattern: pattern.into(),
            move_mode,
            raw_destination: None,
            video_destination: None,
        }
    }
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct ImportResult {
    pub succeeded: Vec<PathBuf>,
    pub skipped: Vec<PathBuf>,
    pub failed: Vec<(PathBuf, String)>,
    pub total_bytes: u64,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum ConflictPolicy {
    OverwriteAll,
    SkipAll,
    KeepBoth,
    DecideEach,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum FileResolution {
    Overwrite,
    Skip,
    KeepBoth,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PlannedFile {
    pub photo: PhotoFile,
    pub dest: PathBuf,
    pub exists: bool,
    pub resolution: FileResolution,
}
