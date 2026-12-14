//! Thumbnail decoding (GTK-free): a quick low-res preview from the EXIF
//! thumbnail near the start of the file, and the full thumbnail. Both return
//! a `THUMB_SIZE` square, centre-cropped and EXIF-oriented. The UI runs these
//! on worker threads and converts the result to a texture.

use std::fs::File;
use std::io::{self, Cursor, Read, Seek, SeekFrom};
use std::path::Path;

use exif::{In, Tag};
use image::imageops::FilterType;
use image::metadata::Orientation;
use image::{DynamicImage, GrayImage, RgbImage};

use crate::core::metadata::{raf_jpeg_location, read_exif};
use crate::core::scanner::is_raw;

pub const THUMB_SIZE: u32 = 200;
/// JPEGs decode at the smallest DCT scale (1/2, 1/4, 1/8) at least this big,
/// several times faster than a full decode; 2x keeps the downscale sharp.
const DRAFT_SIZE: u16 = (THUMB_SIZE * 2) as u16;
/// Camera files embed a small EXIF thumbnail near the start; reading this much
/// gives an instant preview while the full decode catches up.
const PREVIEW_READ_BYTES: u64 = 128 * 1024;

pub type Error = Box<dyn std::error::Error + Send + Sync>;

/// The final thumbnail.
pub fn generate(path: &Path) -> Result<RgbImage, Error> {
    let img = if is_raw(path) {
        open_raw(path)?
    } else {
        open_standard(path)?
    };
    Ok(fit(img))
}

/// Best-effort instant preview from the embedded EXIF thumbnail; `None` if
/// there is none in the first `PREVIEW_READ_BYTES` (RAF: of its JPEG).
pub fn quick_preview(path: &Path) -> Option<RgbImage> {
    let mut file = File::open(path).ok()?;
    let start = raf_jpeg_location(&mut file)
        .ok()
        .flatten()
        .map_or(0, |(offset, _)| offset);
    file.seek(SeekFrom::Start(start)).ok()?;
    let mut data = Vec::new();
    file.take(PREVIEW_READ_BYTES).read_to_end(&mut data).ok()?;

    let reader = exif::Reader::new();
    let exif = if data.starts_with(b"II*\0") || data.starts_with(b"MM\0*") {
        match reader.read_raw(data) {
            Ok(e) => e,
            Err(exif::Error::PartialResult(p)) => p.into_inner().0,
            Err(_) => return None,
        }
    } else {
        reader.read_from_container(&mut Cursor::new(data)).ok()?
    };
    let uint = |tag| {
        exif.get_field(tag, In::THUMBNAIL)
            .and_then(|f| f.value.get_uint(0))
    };
    let offset = uint(Tag::JPEGInterchangeFormat)? as usize;
    let length = uint(Tag::JPEGInterchangeFormatLength)? as usize;
    let thumb = exif.buf().get(offset..offset.checked_add(length)?)?;
    let img = decode_jpeg(thumb, None).ok()?;
    Some(fit(oriented(img, orientation_of(&exif))))
}

/// JPEG/TIFF/PNG. JPEGs use DCT-scaled decoding.
fn open_standard(path: &Path) -> Result<DynamicImage, Error> {
    let orientation = read_exif(path)
        .ok()
        .map_or(Orientation::NoTransforms, |e| orientation_of(&e));
    let mut magic = [0u8; 2];
    File::open(path)?.read_exact(&mut magic)?;
    let img = if magic == [0xFF, 0xD8] {
        decode_jpeg(&std::fs::read(path)?, Some(DRAFT_SIZE))?
    } else {
        image::ImageReader::open(path)?
            .with_guessed_format()?
            .decode()?
    };
    Ok(oriented(img, orientation))
}

/// The camera-embedded preview, far cheaper than demosaicing. RAF's embedded
/// JPEG is read straight from its header; other formats go through rawler.
fn open_raw(path: &Path) -> Result<DynamicImage, Error> {
    let mut file = File::open(path)?;
    if let Some((offset, length)) = raf_jpeg_location(&mut file)? {
        file.seek(SeekFrom::Start(offset))?;
        let mut data = Vec::new();
        file.take(length).read_to_end(&mut data)?;
        let orientation = exif::Reader::new()
            .read_from_container(&mut Cursor::new(&data))
            .map_or(Orientation::NoTransforms, |e| orientation_of(&e));
        return Ok(oriented(decode_jpeg(&data, Some(DRAFT_SIZE))?, orientation));
    }

    let source = rawler::rawsource::RawSource::new(path)?;
    let decoder = rawler::get_decoder(&source)?;
    let params = rawler::decoders::RawDecodeParams::default();
    let img = match decoder.preview_image(&source, &params)? {
        Some(img) => img,
        None => decoder
            .thumbnail_image(&source, &params)?
            .ok_or_else(|| io::Error::other("no embedded preview"))?,
    };
    let orientation = decoder
        .raw_metadata(&source, &params)
        .ok()
        .and_then(|m| m.exif.orientation)
        .and_then(|o| Orientation::from_exif(o as u8))
        .unwrap_or(Orientation::NoTransforms);
    Ok(oriented(img, orientation))
}

fn decode_jpeg(data: &[u8], scale_to: Option<u16>) -> Result<DynamicImage, Error> {
    let mut decoder = jpeg_decoder::Decoder::new(Cursor::new(data));
    if let Some(size) = scale_to {
        decoder.scale(size, size)?;
    }
    let pixels = decoder.decode()?;
    let info = decoder
        .info()
        .ok_or_else(|| io::Error::other("JPEG has no frame"))?;
    let (w, h) = (info.width as u32, info.height as u32);
    let bad = || io::Error::other("JPEG pixel buffer has the wrong size");
    use jpeg_decoder::PixelFormat::*;
    Ok(match info.pixel_format {
        RGB24 => DynamicImage::ImageRgb8(RgbImage::from_raw(w, h, pixels).ok_or_else(bad)?),
        L8 => DynamicImage::ImageLuma8(GrayImage::from_raw(w, h, pixels).ok_or_else(bad)?),
        L16 => {
            let bytes = pixels.as_chunks::<2>().0.iter().map(|p| p[0]).collect();
            DynamicImage::ImageLuma8(GrayImage::from_raw(w, h, bytes).ok_or_else(bad)?)
        }
        CMYK32 => {
            let rgb = pixels
                .as_chunks::<4>()
                .0
                .iter()
                .flat_map(|p| {
                    let k = 255 - p[3] as u32;
                    [p[0], p[1], p[2]].map(|c| ((255 - c as u32) * k / 255) as u8)
                })
                .collect();
            DynamicImage::ImageRgb8(RgbImage::from_raw(w, h, rgb).ok_or_else(bad)?)
        }
    })
}

fn orientation_of(exif: &exif::Exif) -> Orientation {
    exif.get_field(Tag::Orientation, In::PRIMARY)
        .and_then(|f| f.value.get_uint(0))
        .and_then(|v| Orientation::from_exif(v as u8))
        .unwrap_or(Orientation::NoTransforms)
}

fn oriented(mut img: DynamicImage, orientation: Orientation) -> DynamicImage {
    img.apply_orientation(orientation);
    img
}

/// Scale to cover `THUMB_SIZE` square and centre-crop (like PIL's `ImageOps.fit`).
fn fit(img: DynamicImage) -> RgbImage {
    img.resize_to_fill(THUMB_SIZE, THUMB_SIZE, FilterType::Triangle)
        .to_rgb8()
}

#[cfg(test)]
mod tests {
    use super::*;
    use image::{ImageFormat, Rgb};

    fn write(img: &DynamicImage, path: &Path, format: ImageFormat) {
        img.save_with_format(path, format).unwrap();
    }

    #[test]
    fn standard_formats_are_fitted_to_square() {
        let dir = tempfile::tempdir().unwrap();
        let wide = DynamicImage::ImageRgb8(RgbImage::from_pixel(800, 400, Rgb([200, 30, 30])));
        for (name, format) in [
            ("a.jpg", ImageFormat::Jpeg),
            ("a.png", ImageFormat::Png),
            ("a.tif", ImageFormat::Tiff),
        ] {
            let p = dir.path().join(name);
            write(&wide, &p, format);
            let t = generate(&p).unwrap();
            assert_eq!(t.dimensions(), (THUMB_SIZE, THUMB_SIZE), "{name}");
            let px = t.get_pixel(100, 100);
            assert!(px[0] > 150 && px[1] < 80, "{name}: {px:?}");
        }
    }

    #[test]
    fn grayscale_jpeg_decodes() {
        let dir = tempfile::tempdir().unwrap();
        let p = dir.path().join("g.jpg");
        write(
            &DynamicImage::ImageLuma8(GrayImage::from_pixel(300, 300, image::Luma([90]))),
            &p,
            ImageFormat::Jpeg,
        );
        assert_eq!(generate(&p).unwrap().dimensions(), (THUMB_SIZE, THUMB_SIZE));
    }

    #[test]
    fn broken_files_error_and_have_no_preview() {
        let dir = tempfile::tempdir().unwrap();
        for name in ["bad.jpg", "bad.cr2", "bad.png"] {
            let p = dir.path().join(name);
            std::fs::write(&p, b"definitely not an image").unwrap();
            assert!(generate(&p).is_err(), "{name}");
            assert!(quick_preview(&p).is_none(), "{name}");
        }
        assert!(generate(&dir.path().join("missing.jpg")).is_err());
    }

    /// Thumbnail every file in PHOTO_SAMPLES and write PNGs to
    /// PHOTO_SAMPLES_OUT (when set) for eyeballing orientation and crop.
    #[test]
    fn real_samples_produce_thumbnails() {
        let Some(dir) = std::env::var_os("PHOTO_SAMPLES") else {
            return;
        };
        let out = std::env::var_os("PHOTO_SAMPLES_OUT");
        let mut failures = Vec::new();
        for entry in std::fs::read_dir(dir).unwrap().flatten() {
            let p = entry.path();
            if !crate::core::scanner::is_supported(&p) || crate::core::scanner::is_video(&p) {
                continue;
            }
            let name = p.file_name().unwrap().to_string_lossy().into_owned();
            let t0 = std::time::Instant::now();
            let preview = quick_preview(&p);
            let t1 = t0.elapsed();
            match generate(&p) {
                Ok(img) => {
                    eprintln!(
                        "{name:40} preview {:>5}  {t1:>9.1?}  full {:>9.1?}",
                        preview.is_some(),
                        t0.elapsed() - t1
                    );
                    if let Some(out) = &out {
                        img.save(Path::new(out).join(format!("{name}.png")))
                            .unwrap();
                        if let Some(pv) = preview {
                            pv.save(Path::new(out).join(format!("{name}.preview.png")))
                                .unwrap();
                        }
                    }
                }
                Err(e) => failures.push(format!("{name}: {e}")),
            }
        }
        assert!(failures.is_empty(), "{}", failures.join("\n"));
    }
}
