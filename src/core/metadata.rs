//! Capture date and camera model for one file.
//!
//! Strategy (same as the Python version):
//! - video: nothing (date/camera tokens resolve to `unknown`);
//! - Fujifilm RAF: EXIF of the embedded JPEG, located from the fixed header
//!   (~60x cheaper than opening the 40MB+ file through a RAW decoder);
//! - JPEG/TIFF and TIFF-based RAW (CR2/NEF/ARW/DNG/PEF…): EXIF;
//! - any RAW still missing a field (CR3, ORF, RW2…): rawler.

use std::fs::File;
use std::io::{self, BufReader, Read, Seek, SeekFrom};
use std::path::Path;

use chrono::NaiveDateTime;
use exif::{Exif, In, Tag};

use crate::core::scanner::{is_raw, is_video};
use crate::models::PhotoMetadata;

const EXIF_DATETIME_FORMAT: &str = "%Y:%m:%d %H:%M:%S";
/// TIFF EXIF normally sits near the start; read this much before the whole file.
const TIFF_HEAD_BYTES: u64 = 1024 * 1024;
const RAF_EXIF_READ_BYTES: u64 = 64 * 1024;

pub(crate) const RAF_MAGIC: &[u8] = b"FUJIFILMCCD-RAW";
const RAF_HEADER_SIZE: usize = 160;

pub fn extract(path: &Path) -> PhotoMetadata {
    if is_video(path) {
        return PhotoMetadata::default();
    }
    let exif = if has_extension(path, "raf") {
        raf_preview_exif(path)
    } else {
        read_exif(path)
    };
    let mut meta = match exif {
        Ok(exif) => from_exif(&exif),
        Err(err) => {
            // Expected for CR3/ORF/RW2 (not TIFF/JPEG containers): rawler covers them.
            if !is_raw(path) {
                log::warn!("metadata: failed to read {}: {err}", path.display());
            }
            PhotoMetadata::default()
        }
    };
    if is_raw(path) && (meta.capture_dt.is_none() || meta.camera_model.is_none()) {
        fill_from_rawler(path, &mut meta);
    }
    meta
}

fn has_extension(path: &Path, ext: &str) -> bool {
    path.extension()
        .and_then(|e| e.to_str())
        .is_some_and(|e| e.eq_ignore_ascii_case(ext))
}

pub(crate) fn from_exif(exif: &Exif) -> PhotoMetadata {
    let capture_dt = [Tag::DateTimeOriginal, Tag::DateTime]
        .into_iter()
        .filter_map(|tag| ascii_field(exif, tag))
        .find_map(|s| parse_datetime(&s));
    let camera_model = ascii_field(exif, Tag::Model).filter(|s| !s.is_empty());
    PhotoMetadata {
        capture_dt,
        camera_model,
    }
}

fn ascii_field(exif: &Exif, tag: Tag) -> Option<String> {
    let field = exif.get_field(tag, In::PRIMARY)?;
    match &field.value {
        exif::Value::Ascii(parts) => {
            let bytes = parts.first()?;
            let s = String::from_utf8_lossy(bytes);
            Some(
                s.trim_matches(|c: char| c == '\0' || c.is_whitespace())
                    .to_string(),
            )
        }
        _ => None,
    }
}

pub(crate) fn parse_datetime(s: &str) -> Option<NaiveDateTime> {
    NaiveDateTime::parse_from_str(s.trim(), EXIF_DATETIME_FORMAT).ok()
}

/// EXIF from a JPEG (reads up to the APP1 segment) or TIFF-like file (first
/// MiB, falling back to the whole file if the IFDs lie further in).
pub(crate) fn read_exif(path: &Path) -> Result<Exif, exif::Error> {
    let mut file = File::open(path)?;
    let mut head = Vec::new();
    (&mut file).take(TIFF_HEAD_BYTES).read_to_end(&mut head)?;
    let reader = exif::Reader::new();
    if head.starts_with(b"II*\0") || head.starts_with(b"MM\0*") {
        let truncated = head.len() as u64 == TIFF_HEAD_BYTES;
        match reader.read_raw(head) {
            Ok(exif) => return Ok(exif),
            Err(err) if !truncated => return Err(err),
            Err(_) => {}
        }
        file.seek(SeekFrom::Start(0))?;
        let mut all = Vec::new();
        file.read_to_end(&mut all)?;
        return reader.read_raw(all);
    }
    file.seek(SeekFrom::Start(0))?;
    reader.read_from_container(&mut BufReader::new(file))
}

/// Offset and length of the full-size JPEG embedded in a Fujifilm RAF.
pub(crate) fn raf_jpeg_location(file: &mut File) -> io::Result<Option<(u64, u64)>> {
    let mut header = [0u8; RAF_HEADER_SIZE];
    file.seek(SeekFrom::Start(0))?;
    let n = file.read(&mut header)?;
    if n < 92 || !header.starts_with(RAF_MAGIC) {
        return Ok(None);
    }
    let offset = u32::from_be_bytes(header[84..88].try_into().unwrap()) as u64;
    let length = u32::from_be_bytes(header[88..92].try_into().unwrap()) as u64;
    Ok((offset > 0 && length > 0).then_some((offset, length)))
}

fn raf_preview_exif(path: &Path) -> Result<Exif, exif::Error> {
    let mut file = File::open(path)?;
    let (offset, length) =
        raf_jpeg_location(&mut file)?.ok_or(exif::Error::InvalidFormat("not a RAF file"))?;
    file.seek(SeekFrom::Start(offset))?;
    let mut data = Vec::new();
    file.take(length.min(RAF_EXIF_READ_BYTES))
        .read_to_end(&mut data)?;
    exif::Reader::new().read_from_container(&mut io::Cursor::new(data))
}

/// Backfill missing date/camera with rawler. Its model is the cleaned-up
/// name ("X100", not EXIF's "FinePix X100"), so it is only a fallback.
fn fill_from_rawler(path: &Path, meta: &mut PhotoMetadata) {
    let result = (|| -> Result<_, Box<dyn std::error::Error>> {
        let source = rawler::rawsource::RawSource::new(path)?;
        let decoder = rawler::get_decoder(&source)?;
        Ok(decoder.raw_metadata(&source, &rawler::decoders::RawDecodeParams::default())?)
    })();
    match result {
        Ok(raw) => {
            if meta.capture_dt.is_none() {
                meta.capture_dt = [&raw.exif.date_time_original, &raw.exif.create_date]
                    .into_iter()
                    .flatten()
                    .find_map(|s| parse_datetime(s));
            }
            if meta.camera_model.is_none() && !raw.model.is_empty() {
                meta.camera_model = Some(raw.model);
            }
        }
        Err(err) => log::warn!("metadata: rawler could not read {}: {err}", path.display()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use chrono::NaiveDate;

    #[test]
    fn parses_exif_datetime() {
        assert_eq!(
            parse_datetime("2016:06:18 17:32:25"),
            NaiveDate::from_ymd_opt(2016, 6, 18)
                .unwrap()
                .and_hms_opt(17, 32, 25)
        );
        assert_eq!(parse_datetime("0000:00:00 00:00:00"), None);
        assert_eq!(parse_datetime("garbage"), None);
    }

    #[test]
    fn video_and_unreadable_files_give_empty_metadata() {
        let dir = tempfile::tempdir().unwrap();
        let mov = dir.path().join("a.MOV");
        std::fs::write(&mov, b"not really a video").unwrap();
        assert_eq!(extract(&mov), PhotoMetadata::default());
        let jpg = dir.path().join("a.jpg");
        std::fs::write(&jpg, b"not a jpeg").unwrap();
        assert_eq!(extract(&jpg), PhotoMetadata::default());
        assert_eq!(
            extract(&dir.path().join("missing.cr2")),
            PhotoMetadata::default()
        );
    }

    #[test]
    fn raf_location_requires_magic() {
        let dir = tempfile::tempdir().unwrap();
        let p = dir.path().join("x.raf");
        let mut header = vec![0u8; 160];
        std::fs::write(&p, &header).unwrap();
        assert_eq!(
            raf_jpeg_location(&mut File::open(&p).unwrap()).unwrap(),
            None
        );
        header[..RAF_MAGIC.len()].copy_from_slice(RAF_MAGIC);
        header[84..88].copy_from_slice(&1000u32.to_be_bytes());
        header[88..92].copy_from_slice(&5000u32.to_be_bytes());
        std::fs::write(&p, &header).unwrap();
        assert_eq!(
            raf_jpeg_location(&mut File::open(&p).unwrap()).unwrap(),
            Some((1000, 5000))
        );
    }

    /// Compare against real camera files. Set PHOTO_SAMPLES to a folder of
    /// samples plus an `expected.tsv` (name, datetime|None, model|None).
    #[test]
    fn matches_expected_on_real_samples() {
        let Some(dir) = std::env::var_os("PHOTO_SAMPLES") else {
            return;
        };
        let dir = Path::new(&dir);
        let expected = std::fs::read_to_string(dir.join("expected.tsv")).unwrap();
        let mut mismatches = Vec::new();
        for line in expected.lines() {
            let cols: Vec<_> = line.split('\t').collect();
            let meta = extract(&dir.join(cols[0]));
            let dt = meta.capture_dt.map_or("None".into(), |d| d.to_string());
            let model = meta.camera_model.unwrap_or_else(|| "None".into());
            if dt != cols[1] || model != cols[2] {
                mismatches.push(format!(
                    "{}: got {dt} | {model}, want {} | {}",
                    cols[0], cols[1], cols[2]
                ));
            }
        }
        assert!(mismatches.is_empty(), "{}", mismatches.join("\n"));
    }
}
