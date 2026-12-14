//! Copy or move planned files with SHA-256 verification.
//!
//! Each file is written to `<dest>.part`, its hash compared with the source,
//! then atomically renamed over `<dest>`, so a failed transfer never corrupts
//! a pre-existing destination. In move mode the source is deleted only after
//! the verified rename, and never for entries resolved as Skip.

use std::fs::{self, File, FileTimes};
use std::io::{self, Read, Write};
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};

use sha2::{Digest, Sha256};

use crate::core::conflicts::numbered_candidates;
use crate::models::{FileResolution, ImportConfig, ImportResult, PlannedFile};

const PART_SUFFIX: &str = ".part";
const CHUNK_SIZE: usize = 1024 * 1024;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ProgressEvent {
    pub current: usize,
    pub total: usize,
    pub current_file: String,
}

/// Hex SHA-256 of a file's contents.
pub fn sha256(path: &Path) -> io::Result<String> {
    let mut hasher = Sha256::new();
    copy_hashing(&mut File::open(path)?, &mut io::sink(), &mut hasher)?;
    Ok(hex(&hasher.finalize()))
}

/// Run the plan in order, calling `on_progress` once per entry.
pub fn run_import(
    plan: &[PlannedFile],
    config: &ImportConfig,
    on_progress: impl FnMut(ProgressEvent),
) -> ImportResult {
    run_with(plan, config, on_progress, &RealOps)
}

/// The two steps tests need to make fail; everything else is real I/O.
trait Ops {
    fn hash_copy(&self, path: &Path) -> io::Result<String> {
        sha256(path)
    }
    fn remove_source(&self, path: &Path) -> io::Result<()> {
        fs::remove_file(path)
    }
}

struct RealOps;
impl Ops for RealOps {}

fn run_with(
    plan: &[PlannedFile],
    config: &ImportConfig,
    mut on_progress: impl FnMut(ProgressEvent),
    ops: &dyn Ops,
) -> ImportResult {
    let mut result = ImportResult::default();
    let total = plan.len();

    for (i, entry) in plan.iter().enumerate() {
        let source = &entry.photo.path;
        let event = ProgressEvent {
            current: i + 1,
            total,
            current_file: source
                .file_name()
                .unwrap_or_default()
                .to_string_lossy()
                .into_owned(),
        };

        let outcome = match entry.resolution {
            FileResolution::Skip => None,
            FileResolution::Overwrite => Some(Ok(entry.dest.clone())),
            FileResolution::KeepBoth => Some(
                next_free_path(&entry.dest)
                    .ok_or_else(|| "could not find free path within 999 attempts".to_string()),
            ),
        }
        .map(|dest| {
            let dest = dest?;
            transfer_one(source, &dest, config.move_mode, ops).map_err(|e| e.to_string())?;
            Ok::<_, String>(dest)
        });

        match outcome {
            None => result.skipped.push(source.clone()),
            Some(Ok(dest)) => {
                result.succeeded.push(source.clone());
                result.total_bytes += fs::metadata(&dest).map(|m| m.len()).unwrap_or(0);
            }
            Some(Err(err)) => {
                log::warn!("import: {} failed: {err}", source.display());
                result.failed.push((source.clone(), err));
            }
        }
        on_progress(event);
    }
    result
}

/// `dest` if free, else the first free `name_N.ext`.
fn next_free_path(dest: &Path) -> Option<PathBuf> {
    if !dest.exists() {
        return Some(dest.to_path_buf());
    }
    numbered_candidates(dest).find(|c| !c.exists())
}

fn transfer_one(source: &Path, dest: &Path, move_mode: bool, ops: &dyn Ops) -> io::Result<()> {
    // Importing a file onto itself (destination inside the source tree) would
    // replace it with a copy and, in move mode, then delete the only copy.
    if let (Ok(s), Ok(d)) = (fs::metadata(source), fs::metadata(dest))
        && s.dev() == d.dev()
        && s.ino() == d.ino()
    {
        return Err(io::Error::other("source and destination are the same file"));
    }

    let parent = dest.parent().unwrap_or(Path::new("."));
    fs::create_dir_all(parent)?;
    let mut part_name = dest.file_name().unwrap_or_default().to_os_string();
    part_name.push(PART_SUFFIX);
    let tmp = parent.join(part_name);

    if let Err(err) = copy_verified(source, &tmp, ops).and_then(|()| fs::rename(&tmp, dest)) {
        if tmp.exists()
            && let Err(cleanup) = fs::remove_file(&tmp)
        {
            log::warn!("import: could not remove {}: {cleanup}", tmp.display());
        }
        return Err(err);
    }

    if move_mode {
        ops.remove_source(source).map_err(|e| {
            io::Error::new(e.kind(), format!("failed to delete source after move: {e}"))
        })?;
    }
    Ok(())
}

/// Copy `source` to `tmp` (hashing the source as it streams), keep its
/// permissions and timestamps like `shutil.copy2`, then re-read `tmp` and
/// compare hashes.
fn copy_verified(source: &Path, tmp: &Path, ops: &dyn Ops) -> io::Result<()> {
    let mut input = File::open(source)?;
    let meta = input.metadata()?;
    let mut output = File::create(tmp)?;
    let mut hasher = Sha256::new();
    copy_hashing(&mut input, &mut output, &mut hasher)?;
    output.flush()?;
    output.set_permissions(meta.permissions())?;
    output.set_times(
        FileTimes::new()
            .set_accessed(meta.accessed()?)
            .set_modified(meta.modified()?),
    )?;
    drop(output);

    if hex(&hasher.finalize()) != ops.hash_copy(tmp)? {
        return Err(io::Error::other("SHA-256 checksum mismatch after copy"));
    }
    Ok(())
}

fn copy_hashing(
    input: &mut impl Read,
    output: &mut impl Write,
    hasher: &mut Sha256,
) -> io::Result<()> {
    let mut buf = vec![0u8; CHUNK_SIZE];
    loop {
        let n = match input.read(&mut buf) {
            Ok(0) => return Ok(()),
            Ok(n) => n,
            Err(e) if e.kind() == io::ErrorKind::Interrupted => continue,
            Err(e) => return Err(e),
        };
        hasher.update(&buf[..n]);
        output.write_all(&buf[..n])?;
    }
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::models::PhotoFile;
    use std::os::unix::fs::PermissionsExt;

    struct Fixture {
        _dir: tempfile::TempDir,
        src: PathBuf,
        dst: PathBuf,
    }

    fn fixture() -> Fixture {
        let dir = tempfile::tempdir().unwrap();
        let (src, dst) = (dir.path().join("src"), dir.path().join("dst"));
        fs::create_dir_all(&src).unwrap();
        fs::create_dir_all(&dst).unwrap();
        Fixture {
            _dir: dir,
            src,
            dst,
        }
    }

    fn entry(source: &Path, dest: &Path, resolution: FileResolution) -> PlannedFile {
        PlannedFile {
            photo: PhotoFile::new(source),
            dest: dest.to_path_buf(),
            exists: dest.exists(),
            resolution,
        }
    }

    fn cfg(f: &Fixture, move_mode: bool) -> ImportConfig {
        ImportConfig::new(&f.dst, "{original}", move_mode)
    }

    fn write(path: &Path, data: &[u8]) -> PathBuf {
        fs::write(path, data).unwrap();
        path.to_path_buf()
    }

    #[test]
    fn sha256_known_values() {
        let f = fixture();
        let empty = write(&f.src.join("e"), b"");
        assert_eq!(
            sha256(&empty).unwrap(),
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
        );
        let abc = write(&f.src.join("abc"), b"abc");
        assert_eq!(
            sha256(&abc).unwrap(),
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        );
        // Larger than one chunk.
        let big: Vec<u8> = (0..3 * CHUNK_SIZE + 7).map(|i| (i % 251) as u8).collect();
        let bigf = write(&f.src.join("big"), &big);
        assert_eq!(sha256(&bigf).unwrap(), hex(&Sha256::digest(&big)));
    }

    #[test]
    fn next_free_path_walks_suffixes() {
        let f = fixture();
        let dest = f.dst.join("IMG.JPG");
        assert_eq!(next_free_path(&dest), Some(dest.clone()));
        write(&dest, b"x");
        write(&f.dst.join("IMG_1.JPG"), b"x");
        assert_eq!(next_free_path(&dest), Some(f.dst.join("IMG_2.JPG")));
    }

    #[test]
    fn copy_creates_nested_dirs_and_preserves_source_and_mtime() {
        let f = fixture();
        let s = write(&f.src.join("A.JPG"), b"hello");
        let old = std::time::SystemTime::UNIX_EPOCH + std::time::Duration::from_secs(1_600_000_000);
        File::options()
            .write(true)
            .open(&s)
            .unwrap()
            .set_modified(old)
            .unwrap();
        let d = f.dst.join("2024/05/A.JPG");
        let r = run_import(
            &[entry(&s, &d, FileResolution::Overwrite)],
            &cfg(&f, false),
            |_| {},
        );
        assert_eq!(r.succeeded, std::slice::from_ref(&s));
        assert_eq!(fs::read(&d).unwrap(), b"hello");
        assert!(s.exists());
        assert_eq!(fs::metadata(&d).unwrap().modified().unwrap(), old);
        assert_eq!(r.total_bytes, 5);
        assert!(!f.dst.join("2024/05/A.JPG.part").exists());
    }

    #[test]
    fn overwrite_replaces_existing_dest() {
        let f = fixture();
        let s = write(&f.src.join("A.JPG"), b"new");
        let d = write(&f.dst.join("A.JPG"), b"old");
        run_import(
            &[entry(&s, &d, FileResolution::Overwrite)],
            &cfg(&f, false),
            |_| {},
        );
        assert_eq!(fs::read(&d).unwrap(), b"new");
    }

    #[test]
    fn keep_both_writes_next_free_suffix() {
        let f = fixture();
        let s = write(&f.src.join("A.JPG"), b"new");
        let d = write(&f.dst.join("A.JPG"), b"old");
        write(&f.dst.join("A_1.JPG"), b"old1");
        let r = run_import(
            &[entry(&s, &d, FileResolution::KeepBoth)],
            &cfg(&f, false),
            |_| {},
        );
        assert_eq!(r.succeeded.len(), 1);
        assert_eq!(fs::read(&d).unwrap(), b"old");
        assert_eq!(fs::read(f.dst.join("A_1.JPG")).unwrap(), b"old1");
        assert_eq!(fs::read(f.dst.join("A_2.JPG")).unwrap(), b"new");
    }

    #[test]
    fn keep_both_exhaustion_is_a_failure() {
        let f = fixture();
        let s = write(&f.src.join("A.JPG"), b"new");
        let d = write(&f.dst.join("A.JPG"), b"old");
        for i in 1..=999 {
            write(&f.dst.join(format!("A_{i}.JPG")), b"");
        }
        let r = run_import(
            &[entry(&s, &d, FileResolution::KeepBoth)],
            &cfg(&f, false),
            |_| {},
        );
        assert_eq!(r.failed.len(), 1);
        assert!(r.failed[0].1.contains("999"));
    }

    #[test]
    fn skip_keeps_both_files_even_in_move_mode() {
        let f = fixture();
        let s = write(&f.src.join("A.JPG"), b"new");
        let d = write(&f.dst.join("A.JPG"), b"old");
        let r = run_import(
            &[entry(&s, &d, FileResolution::Skip)],
            &cfg(&f, true),
            |_| {},
        );
        assert_eq!(r.skipped, std::slice::from_ref(&s));
        assert!(s.exists());
        assert_eq!(fs::read(&d).unwrap(), b"old");
        assert_eq!(r.total_bytes, 0);
    }

    #[test]
    fn move_deletes_only_transferred_sources() {
        let f = fixture();
        let a = write(&f.src.join("A.JPG"), b"a");
        let b = write(&f.src.join("B.JPG"), b"b");
        write(&f.dst.join("B.JPG"), b"old");
        let plan = [
            entry(&a, &f.dst.join("A.JPG"), FileResolution::Overwrite),
            entry(&b, &f.dst.join("B.JPG"), FileResolution::Skip),
        ];
        let r = run_import(&plan, &cfg(&f, true), |_| {});
        assert_eq!(r.succeeded, std::slice::from_ref(&a));
        assert!(!a.exists());
        assert!(b.exists());
    }

    #[test]
    fn move_onto_itself_fails_and_keeps_file() {
        let f = fixture();
        let a = write(&f.src.join("A.JPG"), b"only copy");
        let r = run_import(
            &[entry(&a, &a, FileResolution::Overwrite)],
            &cfg(&f, true),
            |_| {},
        );
        assert_eq!(r.failed.len(), 1);
        assert!(r.failed[0].1.contains("same file"));
        assert_eq!(fs::read(&a).unwrap(), b"only copy");
    }

    #[test]
    fn io_error_is_recorded_continues_and_leaves_existing_dest_alone() {
        let f = fixture();
        let missing = f.src.join("missing.JPG");
        let ok = write(&f.src.join("B.JPG"), b"b");
        let d = write(&f.dst.join("missing.JPG"), b"precious");
        let plan = [
            entry(&missing, &d, FileResolution::Overwrite),
            entry(&ok, &f.dst.join("B.JPG"), FileResolution::Overwrite),
        ];
        let r = run_import(&plan, &cfg(&f, false), |_| {});
        assert_eq!(r.failed.len(), 1);
        assert_eq!(r.succeeded, [ok]);
        assert_eq!(fs::read(&d).unwrap(), b"precious");
    }

    #[test]
    fn unreadable_source_fails() {
        let f = fixture();
        let s = write(&f.src.join("A.JPG"), b"x");
        fs::set_permissions(&s, fs::Permissions::from_mode(0o000)).unwrap();
        let r = run_import(
            &[entry(&s, &f.dst.join("A.JPG"), FileResolution::Overwrite)],
            &cfg(&f, false),
            |_| {},
        );
        fs::set_permissions(&s, fs::Permissions::from_mode(0o644)).unwrap();
        // Root can read anything; otherwise this must fail cleanly.
        if r.failed.len() == 1 {
            assert!(!f.dst.join("A.JPG").exists());
            assert!(!f.dst.join("A.JPG.part").exists());
        }
    }

    struct BadHash;
    impl Ops for BadHash {
        fn hash_copy(&self, _: &Path) -> io::Result<String> {
            Ok("0".repeat(64))
        }
    }

    #[test]
    fn checksum_mismatch_fails_cleans_up_and_keeps_old_dest_and_source() {
        let f = fixture();
        let s = write(&f.src.join("A.JPG"), b"new");
        let d = write(&f.dst.join("A.JPG"), b"old");
        let r = run_with(
            &[entry(&s, &d, FileResolution::Overwrite)],
            &cfg(&f, true),
            |_| {},
            &BadHash,
        );
        assert_eq!(r.failed.len(), 1);
        assert!(r.failed[0].1.contains("checksum"));
        assert_eq!(fs::read(&d).unwrap(), b"old");
        assert!(!f.dst.join("A.JPG.part").exists());
        assert!(s.exists());
    }

    struct CantDelete;
    impl Ops for CantDelete {
        fn remove_source(&self, _: &Path) -> io::Result<()> {
            Err(io::Error::from(io::ErrorKind::PermissionDenied))
        }
    }

    #[test]
    fn move_unlink_failure_is_recorded() {
        let f = fixture();
        let s = write(&f.src.join("A.JPG"), b"a");
        let d = f.dst.join("A.JPG");
        let r = run_with(
            &[entry(&s, &d, FileResolution::Overwrite)],
            &cfg(&f, true),
            |_| {},
            &CantDelete,
        );
        assert_eq!(r.failed.len(), 1);
        assert!(r.failed[0].1.contains("failed to delete source"));
        assert!(d.exists());
    }

    #[test]
    fn progress_once_per_entry() {
        let f = fixture();
        let a = write(&f.src.join("A.JPG"), b"a");
        let b = write(&f.src.join("B.JPG"), b"b");
        let plan = [
            entry(&a, &f.dst.join("A.JPG"), FileResolution::Overwrite),
            entry(&b, &f.dst.join("B.JPG"), FileResolution::Skip),
        ];
        let mut events = Vec::new();
        run_import(&plan, &cfg(&f, false), |e| events.push(e));
        assert_eq!(
            events,
            [
                ProgressEvent {
                    current: 1,
                    total: 2,
                    current_file: "A.JPG".into()
                },
                ProgressEvent {
                    current: 2,
                    total: 2,
                    current_file: "B.JPG".into()
                },
            ]
        );
    }
}
