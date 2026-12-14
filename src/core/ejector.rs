//! Power off the source drive: mount point → block device (via /proc/mounts)
//! → `udisksctl power-off -b <device>`.

use std::collections::HashMap;
use std::io::Read;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

const MOUNTS_PATH: &str = "/proc/mounts";
const UDISKSCTL_TIMEOUT: Duration = Duration::from_secs(30);

/// /proc/mounts escapes space, tab, newline and backslash as `\ooo`.
fn decode_octal_escapes(s: &str) -> String {
    let bytes = s.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'\\'
            && i + 3 < bytes.len()
            && matches!(bytes[i + 1], b'0'..=b'3')
            && matches!(bytes[i + 2], b'0'..=b'7')
            && matches!(bytes[i + 3], b'0'..=b'7')
        {
            out.push(
                (bytes[i + 1] - b'0') * 64 + (bytes[i + 2] - b'0') * 8 + (bytes[i + 3] - b'0'),
            );
            i += 4;
        } else {
            out.push(bytes[i]);
            i += 1;
        }
    }
    String::from_utf8_lossy(&out).into_owned()
}

fn parse_mounts(content: &str) -> HashMap<PathBuf, String> {
    content
        .lines()
        .filter_map(|line| {
            let mut parts = line.split_whitespace();
            let device = parts.next()?;
            let mount_point = parts.next()?;
            Some((
                PathBuf::from(decode_octal_escapes(mount_point)),
                decode_octal_escapes(device),
            ))
        })
        .collect()
}

fn find_device_in(mounts_file: &Path, mount_point: &Path) -> Option<String> {
    match std::fs::read_to_string(mounts_file) {
        Ok(content) => parse_mounts(&content).remove(mount_point),
        Err(err) => {
            log::warn!("ejector: could not read {}: {err}", mounts_file.display());
            None
        }
    }
}

pub fn find_device(mount_point: &Path) -> Option<String> {
    find_device_in(Path::new(MOUNTS_PATH), mount_point)
}

/// Power off the drive mounted at `mount_point`. `Err` carries a message for
/// the user.
pub fn eject(mount_point: &Path) -> Result<(), String> {
    let device = find_device(mount_point)
        .ok_or_else(|| format!("No device found for mount point {}", mount_point.display()))?;
    run_power_off("udisksctl", &device, UDISKSCTL_TIMEOUT)
}

fn run_power_off(program: &str, device: &str, timeout: Duration) -> Result<(), String> {
    let mut child = Command::new(program)
        .args(["power-off", "-b", device])
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|e| match e.kind() {
            std::io::ErrorKind::NotFound => "udisksctl not available".to_string(),
            _ => format!("failed to invoke udisksctl: {e}"),
        })?;

    let deadline = Instant::now() + timeout;
    let status = loop {
        match child.try_wait() {
            Ok(Some(status)) => break status,
            Ok(None) if Instant::now() >= deadline => {
                let _ = child.kill();
                let _ = child.wait();
                return Err(format!("udisksctl timed out after {}s", timeout.as_secs()));
            }
            Ok(None) => std::thread::sleep(Duration::from_millis(50)),
            Err(e) => return Err(format!("failed to invoke udisksctl: {e}")),
        }
    };
    if status.success() {
        return Ok(());
    }
    let read = |r: Option<&mut dyn Read>| {
        let mut s = String::new();
        if let Some(r) = r {
            let _ = r.read_to_string(&mut s);
        }
        s.trim().to_string()
    };
    let stderr = read(child.stderr.as_mut().map(|r| r as &mut dyn Read));
    let stdout = read(child.stdout.as_mut().map(|r| r as &mut dyn Read));
    let msg = if !stderr.is_empty() { stderr } else { stdout };
    Err(if msg.is_empty() {
        format!(
            "udisksctl exited with status {}",
            status.code().unwrap_or(-1)
        )
    } else {
        msg
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::PermissionsExt;

    #[test]
    fn decodes_octal_escapes() {
        assert_eq!(decode_octal_escapes(r"/media/My\040Disk"), "/media/My Disk");
        assert_eq!(decode_octal_escapes(r"a\011b\134c"), "a\tb\\c");
        assert_eq!(decode_octal_escapes("/dev/sdb1"), "/dev/sdb1");
        assert_eq!(decode_octal_escapes(r"trailing\04"), r"trailing\04");
    }

    #[test]
    fn parses_mounts_and_skips_short_lines() {
        let content =
            "/dev/sda1 / ext4 rw 0 0\n\nshort\n/dev/sdb1 /run/media/u/My\\040SSD exfat rw 0 0\n";
        let m = parse_mounts(content);
        assert_eq!(m.len(), 2);
        assert_eq!(m[Path::new("/")], "/dev/sda1");
        assert_eq!(m[Path::new("/run/media/u/My SSD")], "/dev/sdb1");
    }

    #[test]
    fn find_device_known_unknown_and_unreadable() {
        let dir = tempfile::tempdir().unwrap();
        let mounts = dir.path().join("mounts");
        std::fs::write(&mounts, "/dev/sdb1 /media/ssd exfat rw 0 0\n").unwrap();
        assert_eq!(
            find_device_in(&mounts, Path::new("/media/ssd")).as_deref(),
            Some("/dev/sdb1")
        );
        assert_eq!(find_device_in(&mounts, Path::new("/media/other")), None);
        assert_eq!(
            find_device_in(&dir.path().join("nope"), Path::new("/media/ssd")),
            None
        );
    }

    /// A fake udisksctl script; returns its path.
    fn fake(dir: &Path, body: &str) -> String {
        let path = dir.join("udisksctl");
        std::fs::write(&path, format!("#!/bin/sh\n{body}\n")).unwrap();
        std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o755)).unwrap();
        path.to_string_lossy().into_owned()
    }

    #[test]
    fn power_off_outcomes() {
        let dir = tempfile::tempdir().unwrap();
        let t = Duration::from_secs(5);
        assert_eq!(
            run_power_off("/nonexistent/udisksctl", "/dev/x", t),
            Err("udisksctl not available".into())
        );
        assert_eq!(
            run_power_off(&fake(dir.path(), "exit 0"), "/dev/x", t),
            Ok(())
        );
        assert_eq!(
            run_power_off(
                &fake(dir.path(), "echo 'Device busy' >&2; exit 1"),
                "/dev/x",
                t
            ),
            Err("Device busy".into())
        );
        assert_eq!(
            run_power_off(&fake(dir.path(), "exit 3"), "/dev/x", t),
            Err("udisksctl exited with status 3".into())
        );
        let slow = fake(dir.path(), "exec sleep 10");
        assert_eq!(
            run_power_off(&slow, "/dev/x", Duration::from_millis(200)),
            Err("udisksctl timed out after 0s".into())
        );
    }

    #[test]
    fn eject_unknown_mount() {
        let err = eject(Path::new("/definitely/not/mounted")).unwrap_err();
        assert!(err.contains("No device found"));
    }
}
