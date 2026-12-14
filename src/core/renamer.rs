//! Rename pattern engine: `{year}/{month}-{day}/{original}` → relative path.

use std::path::{Path, PathBuf};

use chrono::{Datelike, NaiveDateTime, Timelike};

use crate::models::PhotoFile;

const UNKNOWN: &str = "unknown";
const DATETIME_TOKENS: [&str; 6] = ["year", "month", "day", "hour", "minute", "second"];
const OTHER_TOKENS: [&str; 3] = ["camera", "original", "sequence"];

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct EmptyPattern;

impl std::fmt::Display for EmptyPattern {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("pattern must not be empty")
    }
}

impl std::error::Error for EmptyPattern {}

/// Expand `pattern` for one file. The result is relative and has no extension;
/// unrecognised tokens are left literal (`validate_pattern` reports them).
pub fn expand(pattern: &str, photo: &PhotoFile, sequence: u32) -> Result<PathBuf, EmptyPattern> {
    if pattern.is_empty() {
        return Err(EmptyPattern);
    }
    let dt = photo.metadata.capture_dt;
    let camera = photo.metadata.camera_model.as_deref();
    let out = substitute(pattern, |token| match token {
        t if DATETIME_TOKENS.contains(&t) => {
            Some(dt.map_or_else(|| UNKNOWN.to_string(), |dt| format_dt_token(t, &dt)))
        }
        "camera" => Some(match camera {
            Some(c) if !c.is_empty() => c.replace(' ', "_"),
            _ => UNKNOWN.to_string(),
        }),
        "original" => Some(stem(&photo.path)),
        "sequence" => Some(format!("{sequence:04}")),
        _ => None,
    });
    Ok(PathBuf::from(out))
}

/// One message per problem; empty means the pattern is valid.
pub fn validate_pattern(pattern: &str) -> Vec<String> {
    if pattern.is_empty() {
        return vec![EmptyPattern.to_string()];
    }
    let mut errors = Vec::new();
    substitute(pattern, |token| {
        if !DATETIME_TOKENS.contains(&token) && !OTHER_TOKENS.contains(&token) {
            errors.push(format!("unknown token: {{{token}}}"));
        }
        None
    });
    errors
}

fn stem(path: &Path) -> String {
    path.file_stem()
        .map(|s| s.to_string_lossy().into_owned())
        .unwrap_or_default()
}

fn format_dt_token(token: &str, dt: &NaiveDateTime) -> String {
    match token {
        "year" => format!("{:04}", dt.year()),
        "month" => format!("{:02}", dt.month()),
        "day" => format!("{:02}", dt.day()),
        "hour" => format!("{:02}", dt.hour()),
        "minute" => format!("{:02}", dt.minute()),
        "second" => format!("{:02}", dt.second()),
        _ => unreachable!("not a datetime token: {token}"),
    }
}

/// Replace each `{identifier}` with `replace(identifier)`, keeping the original
/// text where it returns `None`. Identifiers are `[A-Za-z_][A-Za-z0-9_]*`.
fn substitute(pattern: &str, mut replace: impl FnMut(&str) -> Option<String>) -> String {
    let mut out = String::with_capacity(pattern.len());
    let mut rest = pattern;
    while let Some(open) = rest.find('{') {
        out.push_str(&rest[..open]);
        let after = &rest[open + 1..];
        match token_at(after) {
            Some(token) => {
                let whole = &rest[open..open + token.len() + 2];
                out.push_str(&replace(token).unwrap_or_else(|| whole.to_string()));
                rest = &after[token.len() + 1..];
            }
            None => {
                out.push('{');
                rest = after;
            }
        }
    }
    out.push_str(rest);
    out
}

/// The identifier at the start of `s` if it is directly followed by `}`.
fn token_at(s: &str) -> Option<&str> {
    let mut chars = s.char_indices();
    let (_, first) = chars.next()?;
    if !(first.is_ascii_alphabetic() || first == '_') {
        return None;
    }
    for (i, c) in chars {
        if c == '}' {
            return Some(&s[..i]);
        }
        if !(c.is_ascii_alphanumeric() || c == '_') {
            return None;
        }
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::models::PhotoMetadata;
    use chrono::NaiveDate;

    fn dt(y: i32, mo: u32, d: u32, h: u32, mi: u32, s: u32) -> NaiveDateTime {
        NaiveDate::from_ymd_opt(y, mo, d)
            .unwrap()
            .and_hms_opt(h, mi, s)
            .unwrap()
    }

    fn photo(name: &str, dt: Option<NaiveDateTime>, camera: Option<&str>) -> PhotoFile {
        PhotoFile::new(Path::new("/src").join(name)).with_metadata(PhotoMetadata {
            capture_dt: dt,
            camera_model: camera.map(str::to_string),
        })
    }

    fn ex(pattern: &str, p: &PhotoFile, seq: u32) -> String {
        expand(pattern, p, seq)
            .unwrap()
            .to_string_lossy()
            .into_owned()
    }

    #[test]
    fn all_tokens_with_full_metadata() {
        let p = photo(
            "IMG_0042.CR2",
            Some(dt(2024, 5, 31, 14, 30, 22)),
            Some("Canon EOS R5"),
        );
        let pattern = "{year}/{month}-{day}/{year}{month}{day}_{hour}{minute}{second}_{camera}_{original}_{sequence}";
        assert_eq!(
            ex(pattern, &p, 42),
            "2024/05-31/20240531_143022_Canon_EOS_R5_IMG_0042_0042"
        );
    }

    #[test]
    fn missing_datetime_yields_unknown() {
        let p = photo("IMG_0042.CR2", None, Some("Canon"));
        assert_eq!(
            ex("{year}-{month}-{day}_{hour}{minute}{second}", &p, 0),
            "unknown-unknown-unknown_unknownunknownunknown"
        );
    }

    #[test]
    fn missing_or_empty_camera_yields_unknown() {
        assert_eq!(
            ex("{camera}/{original}", &photo("IMG_0042.CR2", None, None), 0),
            "unknown/IMG_0042"
        );
        assert_eq!(
            ex("{camera}", &photo("IMG_0042.CR2", None, Some("")), 0),
            "unknown"
        );
    }

    #[test]
    fn camera_spaces_become_underscores() {
        let p = photo("IMG_0042.CR2", None, Some("Canon EOS R5 Mark II"));
        assert_eq!(ex("{camera}", &p, 0), "Canon_EOS_R5_Mark_II");
    }

    #[test]
    fn sequence_zero_padded_to_four_digits() {
        let p = photo("IMG_0042.CR2", None, None);
        assert_eq!(ex("{sequence}", &p, 0), "0000");
        assert_eq!(ex("{sequence}", &p, 7), "0007");
        assert_eq!(ex("{sequence}", &p, 9999), "9999");
        assert_eq!(ex("{sequence}", &p, 12345), "12345");
    }

    #[test]
    fn slashes_produce_relative_subdirs() {
        let p = photo("IMG_0042.CR2", Some(dt(2024, 5, 31, 0, 0, 0)), None);
        let result = expand("{year}/{month}/{day}/{original}", &p, 0).unwrap();
        assert!(result.is_relative());
        let parts: Vec<_> = result.iter().map(|s| s.to_str().unwrap()).collect();
        assert_eq!(parts, ["2024", "05", "31", "IMG_0042"]);
    }

    #[test]
    fn original_is_stem_without_extension() {
        assert_eq!(
            ex("{original}", &photo("IMG_0042.jpeg", None, None), 0),
            "IMG_0042"
        );
    }

    #[test]
    fn empty_pattern_is_an_error() {
        assert_eq!(
            expand("", &photo("a.jpg", None, None), 0),
            Err(EmptyPattern)
        );
    }

    #[test]
    fn literal_text_passes_through() {
        assert_eq!(
            ex("just-a-name", &photo("a.jpg", None, None), 0),
            "just-a-name"
        );
    }

    #[test]
    fn single_digit_fields_are_zero_padded() {
        let p = photo("a.jpg", Some(dt(2024, 1, 5, 3, 7, 9)), None);
        assert_eq!(
            ex("{year}{month}{day}_{hour}{minute}{second}", &p, 0),
            "20240105_030709"
        );
    }

    #[test]
    fn unrecognised_token_left_literal() {
        let p = photo("a.jpg", Some(dt(2024, 1, 1, 0, 0, 0)), None);
        assert_eq!(ex("{year}/{bogus}", &p, 0), "2024/{bogus}");
    }

    #[test]
    fn stray_braces_left_alone() {
        let p = photo("a.jpg", Some(dt(2024, 1, 1, 0, 0, 0)), None);
        assert_eq!(ex("{{year}} {} {1x} {year", &p, 0), "{2024} {} {1x} {year");
    }

    #[test]
    fn validate_accepts_valid_patterns() {
        assert!(validate_pattern("{year}/{original}").is_empty());
        assert!(
            validate_pattern(
                "{year}{month}{day}_{hour}{minute}{second}_{camera}_{original}_{sequence}"
            )
            .is_empty()
        );
        assert!(validate_pattern("literal-text-no-tokens").is_empty());
        assert!(validate_pattern(crate::settings::DEFAULT_PATTERN).is_empty());
    }

    #[test]
    fn validate_reports_each_unknown_token() {
        let errors = validate_pattern("{foo}/{year}/{bar}/{baz}");
        assert_eq!(errors.len(), 3);
        let joined = errors.join(" ");
        assert!(joined.contains("foo") && joined.contains("bar") && joined.contains("baz"));
    }

    #[test]
    fn validate_rejects_empty() {
        assert_eq!(validate_pattern("").len(), 1);
    }
}
